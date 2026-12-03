"""CLI de Fase 0 para DJUTA (inicialización SQLite, check, semilla sintética e importadores)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.core.config import load_config
from src.core.db import check_db, get_connection, init_db
from src.importers.exclusions import (
    add_exclusion_rule,
    set_artist_excluded,
    tag_tracks_for_exclusion,
)
from src.importers.pano_importer import import_pano_file
from src.importers.spotify_importer import (
    ImportResult,
    import_spotify_extended_dir,
    import_spotify_extended_file,
)
from src.importers.synthetic_seed import generate_synthetic_dataset


def _print_import_result(res: ImportResult) -> None:
    status = "YA_IMPORTADO" if res.already_imported else "IMPORTADO"
    print(
        f"[{status}] {res.source_filename} | batch={res.batch_id} "
        f"| leidos={res.rows_read} | insertados={res.rows_inserted} "
        f"| deduplicados={res.rows_deduplicated} | invalidos={res.rows_skipped_invalid}"
    )


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--db",
        dest="db_override",
        default=argparse.SUPPRESS,
        help="Ruta opcional al archivo SQLite (sobrescribe DJUTA_DB_PATH).",
    )

    parser = argparse.ArgumentParser(
        prog="djuta",
        description="DJUTA CLI (Fase 0: Base de datos STRICT, semilla sintética e importadores).",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", parents=[common], help="Inicializa o migra djuta.db de forma idempotente.")

    p_check = sub.add_parser(
        "check",
        parents=[common],
        help="Verifica integridad, modo WAL, tablas STRICT, vistas y conteos.",
    )
    p_check.add_argument(
        "--no-init",
        action="store_true",
        help="No inicializar automáticamente si la BD aún no existe.",
    )

    p_seed = sub.add_parser(
        "seed-synthetic",
        parents=[common],
        help="Genera JSON de Spotify Extended History y logs Pano sintéticos.",
    )
    p_seed.add_argument("--out", required=True, help="Directorio destino para los archivos sintéticos.")

    p_spot = sub.add_parser(
        "import-spotify",
        parents=[common],
        help="Importa un archivo JSON o directorio de Spotify Extended Streaming History.",
    )
    p_spot.add_argument("path", help="Ruta al archivo .json o directorio.")

    p_pano = sub.add_parser(
        "import-pano",
        parents=[common],
        help="Importa un archivo .jsonl/.csv o directorio de Pano Scrobbler.",
    )
    p_pano.add_argument("path", help="Ruta al archivo .jsonl/.csv o directorio.")

    p_ex_art = sub.add_parser(
        "exclude-artist",
        parents=[common],
        help="Marca o desmarca un artista como excluido del Wrapped.",
    )
    p_ex_art.add_argument("artist_name", help="Nombre canónico del artista.")
    p_ex_art.add_argument("--undo", action="store_true", help="Revierte la exclusión.")

    p_ex_tag = sub.add_parser(
        "exclude-tag",
        parents=[common],
        help="Etiqueta canciones como excluidas del Wrapped (ej. piano_estudio).",
    )
    p_ex_tag.add_argument("--tag-slug", required=True, help="Identificador único del tag.")
    p_ex_tag.add_argument("--tag-name", required=True, help="Nombre visible del tag.")
    target_group = p_ex_tag.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--artist", help="Aplicar a todos los tracks del artista.")
    target_group.add_argument("--title-contains", help="Aplicar a tracks cuyo título contenga texto.")
    target_group.add_argument("--track-id", type=int, help="Aplicar a un track_id concreto.")

    p_rule = sub.add_parser(
        "add-exclusion-rule",
        parents=[common],
        help="Crea una regla declarativa en wrapped_exclusion_rules.",
    )
    p_rule.add_argument("--name", required=True, help="Nombre único de la regla.")
    p_rule.add_argument(
        "--target",
        required=True,
        choices=["artist_name", "album_title", "track_title", "playlist_name", "folder_prefix"],
        help="Campo objetivo de la regla.",
    )
    p_rule.add_argument("--pattern", required=True, help="Patrón a comparar.")
    p_rule.add_argument(
        "--operator",
        default="contains_ci",
        choices=["equals_ci", "contains_ci", "starts_with_ci", "glob"],
        help="Operador de coincidencia.",
    )
    p_rule.add_argument(
        "--mode",
        default="study_bg",
        choices=["study_bg", "sleep"],
        help="listening_mode asignado al coincidir.",
    )
    p_rule.add_argument(
        "--retroactive",
        action="store_true",
        help="Aplica la regla también a play_events ya existentes.",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    db_override = getattr(args, "db_override", None)
    cfg = load_config(db_path_override=db_override)

    if args.command == "init":
        db_path = init_db(cfg.db_path, cfg.schema_path)
        print(f"OK: Base de datos inicializada en {db_path}")
        return 0

    if args.command == "check":
        if not args.no_init:
            init_db(cfg.db_path, cfg.schema_path)
        report = check_db(cfg.db_path)
        status_label = "OK" if report["ok"] else "ERROR"
        print(f"DJUTA DB Check [{status_label}]")
        print(f"  Ruta          : {report['db_path']}")
        print(f"  SQLite        : {report['sqlite_version']}")
        print(f"  Journal / FK  : {report['journal_mode']} / foreign_keys={report['foreign_keys_on']}")
        print(f"  Integridad    : {report['integrity']} (FK errors={report['fk_error_count']})")
        print(
            f"  Tablas STRICT : {report['user_table_count']} "
            f"(no-STRICT={len(report['non_strict_tables'])})"
        )
        print(f"  Vistas        : {report['view_count']} ({', '.join(report['views'])})")
        counts_str = ", ".join(f"{k}={v}" for k, v in report["counts"].items())
        print(f"  Conteos       : {counts_str}")
        return 0 if report["ok"] else 1

    if args.command == "seed-synthetic":
        created = generate_synthetic_dataset(Path(args.out))
        for key, path in created.items():
            print(f"  {key}: {path}")
        return 0

    init_db(cfg.db_path, cfg.schema_path)
    con = get_connection(cfg.db_path)
    try:
        if args.command == "import-spotify":
            target = Path(args.path)
            if target.is_dir():
                results = import_spotify_extended_dir(
                    con, target, local_tz_offset_min=cfg.local_tz_offset_min
                )
                for res in results:
                    _print_import_result(res)
            else:
                res = import_spotify_extended_file(
                    con, target, local_tz_offset_min=cfg.local_tz_offset_min
                )
                _print_import_result(res)
            return 0

        if args.command == "import-pano":
            target = Path(args.path)
            if target.is_dir():
                files = sorted(
                    list(target.glob("*.jsonl")) + list(target.glob("*.csv"))
                )
                for fp in files:
                    _print_import_result(
                        import_pano_file(con, fp, local_tz_offset_min=cfg.local_tz_offset_min)
                    )
            else:
                _print_import_result(
                    import_pano_file(con, target, local_tz_offset_min=cfg.local_tz_offset_min)
                )
            return 0

        if args.command == "exclude-artist":
            with con:
                updated = set_artist_excluded(con, args.artist_name, excluded=not args.undo)
            print(f"Artistas actualizados: {updated}")
            return 0

        if args.command == "exclude-tag":
            with con:
                tagged = tag_tracks_for_exclusion(
                    con,
                    tag_slug=args.tag_slug,
                    tag_name=args.tag_name,
                    artist_name=args.artist,
                    track_title_contains=args.title_contains,
                    track_id=args.track_id,
                )
            print(f"Tracks etiquetados con '{args.tag_slug}': {tagged}")
            return 0

        if args.command == "add-exclusion-rule":
            with con:
                rule_id = add_exclusion_rule(
                    con,
                    rule_name=args.name,
                    match_target=args.target,
                    match_pattern=args.pattern,
                    match_operator=args.operator,
                    assign_listening_mode=args.mode,
                    apply_retroactively=args.retroactive,
                )
            print(f"Regla guardada (rule_id={rule_id})")
            return 0
    finally:
        con.close()

    return 1


if __name__ == "__main__":
    sys.exit(main())
