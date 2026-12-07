"""CLI de Fase 0 para DJUTA (inicialización SQLite, check, semilla sintética e importadores)."""

from __future__ import annotations

import argparse
import os
import socket
import sys
from pathlib import Path
from typing import Any

from src.core.config import load_config
from src.core.db import check_db, get_connection, init_db


def _print_import_result(res: Any) -> None:
    status = "YA_IMPORTADO" if res.already_imported else "IMPORTADO"
    print(
        f"[{status}] {res.source_filename} | batch={res.batch_id} "
        f"| leidos={res.rows_read} | insertados={res.rows_inserted} "
        f"| deduplicados={res.rows_deduplicated} | invalidos={res.rows_skipped_invalid}"
    )


class _TrackExplicitPortAction(argparse.Action):
    """Guarda el puerto elegido y marca si el usuario pasó --port explícitamente."""

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        setattr(namespace, self.dest, int(values))
        setattr(namespace, "port_explicit", True)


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
        description="DJUTA CLI (Fase 0-2: Base de datos STRICT, escáner local, cerebro musical y servidor DJUTA.FM).",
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

    p_scan = sub.add_parser(
        "scan-library",
        parents=[common],
        help="Escanea recursivamente MEDIA_ROOT (o una subcarpeta) extrayendo metadatos, carátulas, LRC y macro-géneros.",
    )
    p_scan.add_argument(
        "--root",
        default=None,
        help="Carpeta raíz o subcarpeta dentro de MEDIA_ROOT a escanear (por defecto MEDIA_ROOT).",
    )
    p_scan.add_argument(
        "--covers-dir",
        default=None,
        help="Carpeta destino para miniaturas WebP deduplicadas (por defecto data/covers).",
    )
    scan_analysis_group = p_scan.add_mutually_exclusive_group()
    scan_analysis_group.add_argument(
        "--analyze-audio",
        action="store_true",
        help="Ejecuta también análisis CPU de BPM y clave Camelot sobre pistas nuevas/pendientes.",
    )
    scan_analysis_group.add_argument(
        "--skip-analysis",
        action="store_true",
        help="Solo indexa archivos y metadatos sin análisis acústico pesado (comportamiento por defecto).",
    )

    p_analyze = sub.add_parser(
        "analyze-audio",
        parents=[common],
        help="Calcula en CPU (0 MB VRAM) BPM y clave Camelot Krumhansl-Schmuckler de forma incremental.",
    )
    p_analyze.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Máximo de pistas pendientes a analizar en esta ejecución.",
    )
    p_analyze.add_argument(
        "--force",
        action="store_true",
        help="Recalcula incluso pistas que ya tienen BPM y Camelot.",
    )
    p_analyze.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT desde la cual resolver relative_posix_path.",
    )

    p_lufs = sub.add_parser(
        "analyze-lufs",
        parents=[common],
        help="Calcula o recalcula sonoridad ITU-R BS.1770-4 (-18 LUFS) y anti-clipping en CPU.",
    )
    p_lufs.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Máximo de archivos a procesar en esta ejecución.",
    )
    p_lufs.add_argument(
        "--force",
        action="store_true",
        help="Recalcula incluso archivos que ya tienen métricas lufs-18.",
    )
    p_lufs.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT desde la cual resolver relative_posix_path.",
    )

    p_cleanup = sub.add_parser(
        "cleanup-orphans",
        parents=[common],
        help="Limpia registros huérfanos en SQLite cuyos archivos ya no existen en disco.",
    )
    p_cleanup.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo audita los registros huérfanos sin borrar filas de la BD.",
    )
    p_cleanup.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT contra la cual verificar archivos en disco.",
    )

    p_autotag = sub.add_parser(
        "auto-tag-genres",
        parents=[common],
        help="Auto-etiqueta géneros en lotes de 50 bajo demanda con MusicBrainz e iTunes Search (opt-in).",
    )
    p_autotag.add_argument(
        "--only-untagged",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Procesar solo pistas Sin género (por defecto activo; usar --no-only-untagged para todas).",
    )
    p_autotag.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Tamaño del lote por tanda (por defecto 50).",
    )
    p_autotag.add_argument(
        "--all-batches",
        action="store_true",
        help="Procesa todos los lotes pendientes de 50 en 50 con pausa entre tandas.",
    )
    p_autotag.add_argument(
        "--force",
        action="store_true",
        help="Forzar re-consulta incluso en pistas que ya tienen género asignado.",
    )
    p_autotag.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Máximo de pistas a consultar en esta ejecución.",
    )

    p_detect_lang = sub.add_parser(
        "detect-languages",
        parents=[common],
        help="Detecta idiomas 100 %% offline en lotes de 50 sobre pistas locales activas pendientes.",
    )
    p_detect_lang.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Tamaño del lote por tanda (por defecto 50).",
    )
    p_detect_lang.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Máximo de pistas locales a procesar.",
    )
    p_detect_lang.add_argument(
        "--force",
        action="store_true",
        help="Reevalúa incluso pistas locales que ya tienen idioma asignado.",
    )
    p_detect_lang.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT desde la cual leer archivos .lrc.",
    )

    p_backfill_hist = sub.add_parser(
        "backfill-history-languages",
        parents=[common],
        help="Clasifica 100 %% offline pistas históricas sin idioma (artista dominante + heurística de título).",
    )
    p_backfill_hist.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula la clasificación sin escribir cambios en la base de datos.",
    )

    p_enrich = sub.add_parser(
        "enrich-library",
        parents=[common],
        help="Flujo integrado post-escaneo: detecta idiomas offline y auto-etiqueta géneros en lotes de 50.",
    )
    p_enrich.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Tamaño de lote para idiomas y géneros (por defecto 50).",
    )
    p_enrich.add_argument(
        "--all-batches",
        action="store_true",
        help="Procesa todas las tandas pendientes de 50 en 50 (por defecto procesa 1 lote de géneros).",
    )
    p_enrich.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Máximo de pistas a procesar.",
    )
    p_enrich.add_argument(
        "--force",
        action="store_true",
        help="Forzar re-evaluación incluso en pistas que ya tienen idioma o género.",
    )
    p_enrich.add_argument(
        "--skip-languages",
        action="store_true",
        help="Omite la detección offline de idiomas.",
    )
    p_enrich.add_argument(
        "--skip-genres",
        action="store_true",
        help="Omite la consulta externa de géneros.",
    )
    p_enrich.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT desde la cual leer archivos .lrc.",
    )

    sub.add_parser(
        "library-stats",
        parents=[common],
        help="Muestra estadísticas de pistas escaneadas, códecs, portadas, BPM/Camelot, LRC y macro-géneros.",
    )

    p_serve = sub.add_parser(
        "serve",
        parents=[common],
        help="Arranca el servidor web local FastAPI de DJUTA.FM (PC y móvil LAN).",
    )
    p_serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="Dirección de escucha (por defecto 127.0.0.1).",
    )
    p_serve.add_argument(
        "--port",
        type=int,
        default=8420,
        help="Puerto HTTP local (por defecto 8420).",
    )
    p_serve.add_argument(
        "--lan",
        action="store_true",
        help="Habilita acceso en red local Wi-Fi (escucha en 0.0.0.0).",
    )
    p_serve.add_argument(
        "--root",
        default=None,
        help="Carpeta MEDIA_ROOT personalizada.",
    )
    p_serve.add_argument(
        "--covers-dir",
        default=None,
        help="Carpeta de miniaturas de carátulas (por defecto data/covers).",
    )

    p_desktop = sub.add_parser(
        "desktop",
        parents=[common],
        help="Inicia la aplicación nativa de escritorio DJUTA (pywebview + Edge WebView2).",
    )
    p_desktop.add_argument(
        "--port",
        type=int,
        default=8420,
        action=_TrackExplicitPortAction,
        help="Puerto HTTP loopback preferido en 127.0.0.1 (por defecto 8420, con fallback automático si está ocupado).",
    )
    p_desktop.add_argument(
        "--width",
        type=int,
        default=1360,
        help="Ancho inicial de la ventana nativa (por defecto 1360).",
    )
    p_desktop.add_argument(
        "--height",
        type=int,
        default=860,
        help="Alto inicial de la ventana nativa (por defecto 860).",
    )
    p_desktop.add_argument(
        "--debug",
        action="store_true",
        help="Activa DevTools de WebView2 para depuración.",
    )
    p_desktop.add_argument(
        "--allow-multiple",
        action="store_true",
        help="Permite abrir una nueva ventana aunque ya exista una instancia viva.",
    )
    p_desktop.add_argument(
        "--root",
        default=None,
        help="Carpeta MEDIA_ROOT personalizada.",
    )
    p_desktop.add_argument(
        "--covers-dir",
        default=None,
        help="Carpeta de miniaturas de carátulas (por defecto data/covers).",
    )
    p_desktop.add_argument(
        "--self-test",
        action="store_true",
        default=False,
        help="Prueba real controlada: verifica carga DOM y cierra la ventana automáticamente.",
    )

    p_shortcut = sub.add_parser(
        "install-shortcut",
        parents=[common],
        help="Genera djuta.ico e instala un acceso directo nativo de Windows (.lnk) apuntando a DJUTA.pyw.",
    )
    p_shortcut.add_argument(
        "--name",
        default="DJUTA",
        help="Nombre del acceso directo .lnk (por defecto DJUTA).",
    )
    p_shortcut.add_argument(
        "--desktop",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Crear el acceso directo en el Escritorio real de Windows (activo por defecto).",
    )

    p_export = sub.add_parser(
        "export-mix",
        parents=[common],
        help="Exporta una mezcla continua offline con ffmpeg (acrossfade equal-power) y tracklist.",
    )
    p_export.add_argument(
        "--output",
        required=True,
        help="Ruta del archivo de audio de salida (también genera .txt y .cue hermanos).",
    )
    p_export.add_argument(
        "--tracks",
        default=None,
        help="Lista ordenada de track_id separados por comas (ej. 1,2,3).",
    )
    p_export.add_argument(
        "--seed",
        type=int,
        default=None,
        help="track_id inicial para planificar automáticamente con Auto-DJ.",
    )
    p_export.add_argument(
        "--count",
        type=int,
        default=5,
        help="Cantidad de pistas a planificar si no se pasa --tracks (por defecto 5).",
    )
    p_export.add_argument(
        "--mode",
        default="autodj",
        choices=["normal", "autodj", "study_bg", "sleep"],
        help="Modo de selección Auto-DJ (por defecto autodj).",
    )
    p_export.add_argument(
        "--crossfade",
        type=float,
        default=10.0,
        help="Duración deseada del crossfade en segundos (por defecto 10.0).",
    )
    p_export.add_argument(
        "--format",
        default="opus",
        choices=["opus", "flac", "mp3"],
        help="Formato de exportación (opus, flac o mp3; por defecto opus).",
    )
    p_export.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT personalizada.",
    )

    p_export_set = sub.add_parser(
        "export-set",
        parents=[common],
        help="Renderiza en CPU un setlist guardado (mix_sets) aplicando curvas, Bass Swap y -18 LUFS.",
    )
    p_export_set.add_argument(
        "--set-id",
        type=int,
        required=True,
        help="ID del setlist en mix_sets.",
    )
    p_export_set.add_argument(
        "--format",
        default="wav",
        choices=["wav", "flac", "mp3"],
        help="Formato de exportación (wav, flac o mp3; por defecto wav).",
    )
    p_export_set.add_argument(
        "--output-dir",
        default=None,
        help="Carpeta destino (por defecto exports/mixes).",
    )
    p_export_set.add_argument(
        "--root",
        default=None,
        help="Ruta base MEDIA_ROOT personalizada.",
    )

    return parser


def _detect_lan_ip() -> str | None:
    """Obtiene la IP LAN local sin enviar paquetes por red."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = str(sock.getsockname()[0])
        return ip if ip and not ip.startswith("127.") else None
    except OSError:
        return None
    finally:
        sock.close()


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
        from src.importers.synthetic_seed import generate_synthetic_dataset

        created = generate_synthetic_dataset(Path(args.out))
        for key, path in created.items():
            print(f"  {key}: {path}")
        return 0

    if args.command == "serve":
        import uvicorn
        from src.web.app import create_app

        media_override = args.root if args.root else None
        covers_override = args.covers_dir if args.covers_dir else None
        serve_cfg = load_config(
            db_path_override=db_override,
            media_root_override=media_override,
            covers_dir_override=covers_override,
        )
        bind_host = "0.0.0.0" if args.lan else str(args.host)
        app = create_app(serve_cfg, init_database=True)

        print(f"DJUTA.FM listo en http://127.0.0.1:{args.port}")
        if bind_host == "0.0.0.0":
            lan_ip = _detect_lan_ip()
            if lan_ip:
                print(f"Acceso LAN (móvil Wi-Fi): http://{lan_ip}:{args.port}")
        print(f"  BD         : {serve_cfg.db_path}")
        print(f"  MEDIA_ROOT : {serve_cfg.media_root}")
        print(f"  Carátulas  : {serve_cfg.covers_dir}")

        uvicorn.run(
            app,
            host=bind_host,
            port=int(args.port),
            log_level="info",
            timeout_graceful_shutdown=2,
        )
        return 0

    if args.command == "desktop":
        from src.desktop.app_window import launch_desktop_app

        media_override = args.root if args.root else None
        covers_override = args.covers_dir if args.covers_dir else None
        desktop_cfg = load_config(
            db_path_override=db_override,
            media_root_override=media_override,
            covers_dir_override=covers_override,
        )
        return int(
            launch_desktop_app(
                desktop_cfg,
                port=int(args.port),
                width=int(args.width),
                height=int(args.height),
                debug=bool(args.debug),
                allow_multiple=bool(args.allow_multiple),
                explicit_port=bool(getattr(args, "port_explicit", False)),
                auto_close_on_load=bool(args.self_test),
            )
        )

    if args.command == "install-shortcut":
        from src.desktop.shortcut import install_windows_shortcut

        res = install_windows_shortcut(
            project_root=cfg.project_root,
            name=str(args.name),
            desktop=bool(args.desktop),
        )
        print(f"OK: Acceso directo creado en {res['shortcut_path']}")
        print(f"  Ejecutable : {res['target_exe']}")
        print(f"  Lanzador   : {res['launcher']}")
        print(f"  Icono      : {res['icon_path']}")
        return 0

    init_db(cfg.db_path, cfg.schema_path)
    con = get_connection(cfg.db_path)
    try:
        if args.command == "import-spotify":
            from src.importers.spotify_importer import (
                import_spotify_extended_dir,
                import_spotify_extended_file,
            )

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
            from src.importers.pano_importer import import_pano_file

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
            from src.importers.exclusions import set_artist_excluded

            with con:
                updated = set_artist_excluded(con, args.artist_name, excluded=not args.undo)
            print(f"Artistas actualizados: {updated}")
            return 0

        if args.command == "exclude-tag":
            from src.importers.exclusions import tag_tracks_for_exclusion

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
            from src.importers.exclusions import add_exclusion_rule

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

        if args.command == "scan-library":
            from src.importers.local_scanner import scan_library
            media_root = cfg.media_root.resolve()
            if args.root:
                candidate = Path(args.root)
                target_root = (
                    candidate.resolve()
                    if candidate.is_absolute()
                    else (cfg.project_root / candidate).resolve()
                )
                try:
                    target_root.relative_to(media_root)
                    scan_root = target_root
                except ValueError:
                    media_root = target_root
                    scan_root = target_root
            else:
                scan_root = media_root

            if args.covers_dir:
                c_path = Path(args.covers_dir)
                covers_dir = (
                    c_path.resolve()
                    if c_path.is_absolute()
                    else (cfg.project_root / c_path).resolve()
                )
            else:
                covers_dir = cfg.covers_dir

            res = scan_library(
                con,
                media_root=media_root,
                scan_root=scan_root,
                covers_dir=covers_dir,
                analyze_audio=bool(args.analyze_audio and not args.skip_analysis),
            )
            print(
                f"SCAN OK | root={res.scan_root} | descubiertos={res.files_discovered} "
                f"| insertados={res.files_inserted} | actualizados={res.files_updated} "
                f"| movidos={res.files_moved} | sin_cambios={res.files_unchanged} "
                f"| no_disponibles={res.files_marked_unavailable} | fallos={res.files_failed} "
                f"| portadas={res.covers_processed} | lrc={res.lrc_linked}"
            )
            if res.analysis_batch is not None:
                ab = res.analysis_batch
                print(
                    f"ANALISIS OK | cola={ab.tracks_queued} | analizados={ab.tracks_analyzed} "
                    f"| fallos={ab.tracks_failed}"
                )
            return 0

        if args.command == "analyze-audio":
            from src.analytics.audio_analyzer import analyze_pending_tracks
            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            ab = analyze_pending_tracks(
                con,
                media_root,
                limit=args.limit,
                force=bool(args.force),
            )
            print(
                f"ANALISIS CPU OK | cola={ab.tracks_queued} | analizados={ab.tracks_analyzed} "
                f"| fallos={ab.tracks_failed}"
            )
            return 0

        if args.command == "analyze-lufs":
            from src.analytics.audio_analyzer import recalculate_lufs_library
            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            res_lufs = recalculate_lufs_library(
                con,
                media_root,
                force=bool(args.force),
                limit=args.limit,
            )
            print(
                f"LUFS -18 OK | cola={res_lufs.files_queued} | analizados={res_lufs.files_analyzed} "
                f"| omitidos={res_lufs.files_skipped} | fallos={res_lufs.files_failed}"
            )
            return 0

        if args.command == "cleanup-orphans":
            from src.importers.local_scanner import cleanup_orphan_records
            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            summary = cleanup_orphan_records(con, media_root, dry_run=bool(args.dry_run))
            mode_lbl = "DRY-RUN" if summary["dry_run"] else "LIMPIEZA OK"
            print(
                f"{mode_lbl} | disco={summary['disk_files_count']} "
                f"| audio_files={summary['audio_files_before']}->{summary['audio_files_after']} "
                f"| tracks={summary['tracks_before']}->{summary['tracks_after']} "
                f"| huerfanos_af={summary['orphan_audio_files_removed']} "
                f"| huerfanos_tracks={summary['orphan_tracks_removed']}"
            )
            return 0

        if args.command == "auto-tag-genres":
            from src.analytics.genre_lookup import auto_tag_tracks_genres
            res_tag = auto_tag_tracks_genres(
                con,
                only_untagged=bool(args.only_untagged),
                only_missing=bool(args.only_untagged) and not bool(args.force),
                force=bool(args.force),
                batch_size=max(1, int(args.batch_size)),
                limit=args.limit,
                process_all_batches=bool(args.all_batches),
            )
            print(
                f"AUTO-TAG OK | lotes={res_tag['batches_executed']} "
                f"| procesadas={res_tag['processed']} "
                f"| etiquetadas={res_tag['tagged']} "
                f"| sin_coincidencia={res_tag['skipped_no_match']} "
                f"| errores_red={res_tag['network_errors']} "
                f"| pendientes_restantes={res_tag['remaining_pending']}"
            )
            return 0

        if args.command == "detect-languages":
            from src.web.repository import detect_library_languages

            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            res_lang = detect_library_languages(
                con,
                media_root=media_root,
                only_local=True,
                only_missing=not bool(args.force),
                force=bool(args.force),
                batch_size=max(1, int(args.batch_size)),
                limit=args.limit,
                process_all_batches=True,
            )
            print(
                f"IDIOMAS OK | locales_total={res_lang['total_local_tracks']} "
                f"| lotes={res_lang['batches_executed']} "
                f"| procesadas={res_lang['processed']} "
                f"| detectadas={res_lang['updated']} "
                f"| instrumental={res_lang['instrumental_detected']} "
                f"| pendientes_restantes={res_lang['remaining_pending']}"
            )
            return 0

        if args.command == "backfill-history-languages":
            from src.web.repository import backfill_history_languages

            res_hist = backfill_history_languages(con, dry_run=bool(args.dry_run))
            mode_lbl = "BACKFILL-HISTORIA DRY-RUN" if res_hist["dry_run"] else "BACKFILL-HISTORIA OK"
            langs_str = ", ".join(f"{k}={v}" for k, v in res_hist["by_language"].items()) or "ninguno"
            lm = res_hist["local_maintenance"]
            print(
                f"{mode_lbl} | pendientes={res_hist['historical_unknown_before']} "
                f"| clasificadas={res_hist['updated']} "
                f"(artista={res_hist['updated_by_artist']}, titulo={res_hist['updated_by_title']}) "
                f"| sin_clasificar={res_hist['still_unknown']} "
                f"| idiomas=[{langs_str}] "
                f"| library_pendientes_idioma={lm['missing_language_count']}/{lm['local_tracks_total']}"
            )
            return 0

        if args.command == "enrich-library":
            from src.analytics.genre_lookup import auto_tag_tracks_genres
            from src.web.repository import detect_library_languages

            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            batch_sz = max(1, int(args.batch_size))
            if not args.skip_languages:
                res_lang = detect_library_languages(
                    con,
                    media_root=media_root,
                    only_local=True,
                    only_missing=not bool(args.force),
                    force=bool(args.force),
                    batch_size=batch_sz,
                    limit=args.limit,
                    process_all_batches=True,
                )
                print(
                    f"IDIOMAS OK | lotes={res_lang['batches_executed']} "
                    f"| procesadas={res_lang['processed']} "
                    f"| detectadas={res_lang['updated']} "
                    f"| instrumental={res_lang['instrumental_detected']} "
                    f"| pendientes_restantes={res_lang['remaining_pending']}"
                )

            if not args.skip_genres:
                res_tag = auto_tag_tracks_genres(
                    con,
                    only_missing=not bool(args.force),
                    force=bool(args.force),
                    batch_size=batch_sz,
                    limit=args.limit,
                    process_all_batches=bool(args.all_batches),
                )
                print(
                    f"GENEROS OK | lotes={res_tag['batches_executed']} "
                    f"| procesadas={res_tag['processed']} "
                    f"| etiquetadas={res_tag['tagged']} "
                    f"| sin_coincidencia={res_tag['skipped_no_match']} "
                    f"| errores_red={res_tag['network_errors']} "
                    f"| pendientes_restantes={res_tag['remaining_pending']}"
                )
            return 0

        if args.command == "library-stats":
            total_files = int(con.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0])
            avail_files = int(
                con.execute("SELECT COUNT(*) FROM audio_files WHERE is_available = 1;").fetchone()[0]
            )
            unavail_files = total_files - avail_files
            local_tracks = int(
                con.execute(
                    "SELECT COUNT(DISTINCT track_id) FROM audio_files WHERE is_available = 1;"
                ).fetchone()[0]
            )
            tracks_with_cover = int(
                con.execute("SELECT COUNT(*) FROM tracks WHERE cover_hash IS NOT NULL;").fetchone()[0]
            )
            cover_count = int(con.execute("SELECT COUNT(*) FROM cover_artworks;").fetchone()[0])
            tracks_with_bpm = int(
                con.execute(
                    "SELECT COUNT(*) FROM track_audio_features WHERE bpm IS NOT NULL;"
                ).fetchone()[0]
            )
            tracks_with_camelot = int(
                con.execute(
                    "SELECT COUNT(*) FROM track_audio_features WHERE camelot_code IS NOT NULL;"
                ).fetchone()[0]
            )
            files_with_lrc = int(
                con.execute(
                    "SELECT COUNT(*) FROM audio_files WHERE lrc_rel_posix_path IS NOT NULL AND is_available = 1;"
                ).fetchone()[0]
            )
            tracks_with_lyrics = int(
                con.execute("SELECT COUNT(DISTINCT track_id) FROM track_lyrics;").fetchone()[0]
            )
            codec_rows = con.execute(
                """
                SELECT codec, storage_tier, COUNT(*) AS cnt
                FROM audio_files
                WHERE is_available = 1
                GROUP BY codec, storage_tier
                ORDER BY cnt DESC, codec ASC;
                """
            ).fetchall()
            macro_rows = con.execute(
                """
                SELECT COALESCE(mg.macro_genre_slug, 'sin_clasificar') AS slug, COUNT(*) AS cnt
                FROM tracks t
                LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
                GROUP BY slug
                ORDER BY cnt DESC, slug ASC;
                """
            ).fetchall()

            print("DJUTA Library Stats")
            print(
                f"  Archivos locales : {avail_files} disponibles / {unavail_files} no disponibles "
                f"(tracks locales únicos={local_tracks})"
            )
            codecs_str = ", ".join(
                f"{r['codec']}[{r['storage_tier']}]={r['cnt']}" for r in codec_rows
            ) or "ninguno"
            print(f"  Códecs / Tier    : {codecs_str}")
            print(
                f"  Portadas/Paletas : {tracks_with_cover} tracks con portada "
                f"(carátulas únicas={cover_count})"
            )
            print(
                f"  Audio Brain      : {tracks_with_bpm} con BPM, {tracks_with_camelot} con Camelot"
            )
            print(
                f"  Letras / .lrc    : {files_with_lrc} archivos con .lrc hermano, "
                f"{tracks_with_lyrics} tracks en track_lyrics"
            )
            macro_str = ", ".join(f"{r['slug']}={r['cnt']}" for r in macro_rows) or "ninguno"
            print(f"  Macro-géneros    : {macro_str}")
            return 0

        if args.command == "export-mix":
            from src.dj.mix_exporter import export_mix_from_db
            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            out_raw = Path(args.output)
            out_path = out_raw if out_raw.is_absolute() else (cfg.project_root / out_raw).resolve()

            parsed_tracks: list[int] | None = None
            if args.tracks:
                parsed_tracks = []
                for token in str(args.tracks).split(","):
                    cleaned = token.strip()
                    if not cleaned:
                        continue
                    try:
                        tid = int(cleaned)
                    except ValueError:
                        print(f"ERROR: track_id inválido en --tracks: '{cleaned}'", file=sys.stderr)
                        return 2
                    if tid <= 0:
                        print(f"ERROR: track_id debe ser > 0: '{cleaned}'", file=sys.stderr)
                        return 2
                    parsed_tracks.append(tid)

            try:
                res = export_mix_from_db(
                    con,
                    media_root=media_root,
                    output_path=out_path,
                    track_ids=parsed_tracks,
                    seed_track_id=args.seed,
                    count=int(args.count),
                    mode=args.mode,
                    crossfade_s=float(args.crossfade),
                    fmt=args.format,
                )
            except (RuntimeError, LookupError, ValueError, FileNotFoundError) as exc:
                print(f"ERROR export-mix: {exc}", file=sys.stderr)
                return 1

            print(
                f"MIX EXPORTADO OK | audio={res.audio_path} | formato={res.format} "
                f"| pistas={len(res.tracks)} | duracion={res.total_duration_s:.2f}s"
            )
            print(f"  Tracklist (.txt): {res.tracklist_txt_path}")
            print(f"  Cue sheet (.cue): {res.cue_path}")
            for tr in res.tracks:
                print(f"    {tr.position:02d}. [{tr.start_timestamp}] {tr.artist} - {tr.title}")
            return 0

        if args.command == "export-set":
            from src.analytics.mix_renderer import render_mix_set_from_db
            if args.root:
                r_path = Path(args.root)
                media_root = (
                    r_path.resolve()
                    if r_path.is_absolute()
                    else (cfg.project_root / r_path).resolve()
                )
            else:
                media_root = cfg.media_root.resolve()

            if args.output_dir:
                o_path = Path(args.output_dir)
                output_dir = (
                    o_path.resolve()
                    if o_path.is_absolute()
                    else (cfg.project_root / o_path).resolve()
                )
            else:
                output_dir = (cfg.project_root / "exports" / "mixes").resolve()

            try:
                res_set = render_mix_set_from_db(
                    con,
                    set_id=int(args.set_id),
                    media_root=media_root,
                    output_dir=output_dir,
                    fmt=args.format,
                )
            except (RuntimeError, LookupError, ValueError, FileNotFoundError) as exc:
                print(f"ERROR export-set: {exc}", file=sys.stderr)
                return 1

            print(
                f"SETLIST EXPORTADO OK | set_id={res_set['set_id']} | archivo={res_set['output_path']} "
                f"| formato={res_set['format']} | pistas={res_set['track_count']} "
                f"| duracion={res_set['duration_sec']:.2f}s"
            )
            return 0
    finally:
        con.close()

    return 1


if __name__ == "__main__":
    rc = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    if os.name == "nt" and "pythonnet" in sys.modules:
        os._exit(int(rc))
    sys.exit(rc)
