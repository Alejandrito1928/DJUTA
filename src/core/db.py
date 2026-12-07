"""Gestión de conexiones, inicialización idempotente y auditoría SQLite STRICT."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from src.core.config import default_project_root
from src.player.lrc import parse_lrc_text

MIN_SQLITE_VERSION = (3, 37, 0)

AUDITED_COUNT_TABLES: tuple[str, ...] = (
    "camelot_keys",
    "macro_genres",
    "cover_artworks",
    "artists",
    "albums",
    "tracks",
    "audio_files",
    "track_audio_features",
    "track_external_ids",
    "devices",
    "import_batches",
    "play_events",
    "genres",
    "track_genres",
    "liked_tracks",
    "tags",
    "wrapped_exclusion_rules",
    "mix_transitions",
    "saved_transitions",
    "track_waveforms",
    "mix_sets",
    "mix_set_items",
)


def default_schema_path() -> Path:
    """Ruta al DDL maestro en docs/schema_3fn.sql."""
    return default_project_root() / "docs" / "schema_3fn.sql"


def active_local_track_sql(track_alias: str = "t") -> str:
    """Predicado SQL consistente para pistas locales activas en library/ (audio_files.is_available = 1)."""
    return (
        f"EXISTS (SELECT 1 FROM audio_files af "
        f"WHERE af.track_id = {track_alias}.track_id AND af.is_available = 1)"
    )


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Abre conexión SQLite con STRICT/WAL/FK garantizados."""
    if sqlite3.sqlite_version_info < MIN_SQLITE_VERSION:
        raise RuntimeError(
            f"SQLite >= 3.37.0 requerido para tablas STRICT; encontrado {sqlite3.sqlite_version}"
        )

    target = str(db_path)
    con = sqlite3.connect(target, timeout=10.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON;")
    con.execute("PRAGMA busy_timeout = 10000;")
    if target != ":memory:":
        con.execute("PRAGMA journal_mode = WAL;")
        con.execute("PRAGMA synchronous = NORMAL;")
    return con


@contextmanager
def open_db(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """Abre y cierra una conexión SQLite estrictamente dentro del mismo hilo llamante."""
    con = get_connection(db_path)
    try:
        yield con
    finally:
        con.close()


def _existing_tables(con: sqlite3.Connection) -> set[str]:
    rows = con.execute("PRAGMA table_list;").fetchall()
    return {str(r[1]) for r in rows if str(r[2]) == "table" and not str(r[1]).startswith("sqlite_")}


def _existing_columns(con: sqlite3.Connection, table_name: str) -> set[str]:
    rows = con.execute(f"PRAGMA table_info({table_name});").fetchall()
    return {str(r[1]) for r in rows}


def _apply_idempotent_migrations(con: sqlite3.Connection) -> None:
    """Aplica migraciones aditivas seguras sobre bases de Fase 0 antes del DDL completo."""
    tables = _existing_tables(con)
    if not tables:
        return

    # 1. Asegurar tablas STRICT referenciadas por nuevas FK antes de ALTER TABLE
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS cover_artworks (
            cover_hash              TEXT PRIMARY KEY,
            thumb_rel_path          TEXT NOT NULL UNIQUE,
            width_px                INTEGER NOT NULL CHECK (width_px > 0),
            height_px               INTEGER NOT NULL CHECK (height_px > 0),
            dominant_hex            TEXT NOT NULL CHECK (length(dominant_hex) = 7 AND substr(dominant_hex, 1, 1) = '#'),
            accent_hex              TEXT NOT NULL CHECK (length(accent_hex) = 7 AND substr(accent_hex, 1, 1) = '#'),
            bg_dark_hex             TEXT NOT NULL CHECK (length(bg_dark_hex) = 7 AND substr(bg_dark_hex, 1, 1) = '#'),
            text_contrast_hex       TEXT NOT NULL CHECK (length(text_contrast_hex) = 7 AND substr(text_contrast_hex, 1, 1) = '#'),
            created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;

        CREATE TABLE IF NOT EXISTS macro_genres (
            macro_genre_slug        TEXT PRIMARY KEY,
            display_name            TEXT NOT NULL UNIQUE,
            is_study_background     INTEGER NOT NULL DEFAULT 0 CHECK (is_study_background IN (0, 1)),
            sort_order              INTEGER NOT NULL DEFAULT 100,
            created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;
        """
    )

    if "tracks" in tables:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS mix_transitions (
                id                      INTEGER PRIMARY KEY,
                from_track_id           INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
                to_track_id             INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
                out_point_sec           REAL NOT NULL DEFAULT 0.0 CHECK (out_point_sec >= 0.0),
                in_point_sec            REAL NOT NULL DEFAULT 0.0 CHECK (in_point_sec >= 0.0),
                crossfade_sec           REAL NOT NULL DEFAULT 8.0 CHECK (crossfade_sec >= 0.0 AND crossfade_sec <= 60.0),
                curve_type              TEXT NOT NULL DEFAULT 'equal_power'
                                        CHECK (curve_type IN ('equal_power', 'linear', 'fast_cut')),
                overlap_bars            INTEGER NOT NULL DEFAULT 4 CHECK (overlap_bars IN (0, 2, 4, 8)),
                transition_preset       TEXT NOT NULL DEFAULT 'equal_power'
                                        CHECK (transition_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom')),
                deck_a_curve_json       TEXT,
                deck_b_curve_json       TEXT,
                vocal_curve_a_json      TEXT,
                vocal_curve_b_json      TEXT,
                bass_swap               INTEGER NOT NULL DEFAULT 0 CHECK (bass_swap IN (0, 1)),
                bpm_sync                INTEGER NOT NULL DEFAULT 0 CHECK (bpm_sync IN (0, 1)),
                compatibility_score     REAL CHECK (compatibility_score IS NULL OR (compatibility_score >= 0.0 AND compatibility_score <= 100.0)),
                notes                   TEXT,
                created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ) STRICT;

            CREATE TABLE IF NOT EXISTS track_waveforms (
                track_id                INTEGER PRIMARY KEY REFERENCES tracks(track_id) ON DELETE CASCADE,
                peaks_json              TEXT NOT NULL,
                bins                    INTEGER NOT NULL CHECK (bins > 0),
                updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ) STRICT;

            CREATE TABLE IF NOT EXISTS mix_sets (
                set_id                  INTEGER PRIMARY KEY,
                name                    TEXT NOT NULL,
                notes                   TEXT,
                default_overlap_bars    INTEGER NOT NULL DEFAULT 4 CHECK (default_overlap_bars IN (0, 2, 4, 8)),
                default_preset          TEXT NOT NULL DEFAULT 'equal_power'
                                        CHECK (default_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom')),
                default_bass_swap       INTEGER NOT NULL DEFAULT 0 CHECK (default_bass_swap IN (0, 1)),
                created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ) STRICT;

            CREATE TABLE IF NOT EXISTS mix_set_items (
                item_id                 INTEGER PRIMARY KEY,
                set_id                  INTEGER NOT NULL REFERENCES mix_sets(set_id) ON DELETE CASCADE,
                position                INTEGER NOT NULL CHECK (position >= 1),
                track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
                transition_id           INTEGER REFERENCES mix_transitions(id) ON DELETE SET NULL,
                out_point_sec           REAL CHECK (out_point_sec IS NULL OR out_point_sec >= 0.0),
                in_point_sec            REAL CHECK (in_point_sec IS NULL OR in_point_sec >= 0.0),
                crossfade_sec           REAL CHECK (crossfade_sec IS NULL OR (crossfade_sec >= 0.0 AND crossfade_sec <= 60.0)),
                overlap_bars            INTEGER CHECK (overlap_bars IS NULL OR overlap_bars IN (0, 2, 4, 8)),
                transition_preset       TEXT CHECK (transition_preset IS NULL OR transition_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom')),
                deck_a_curve_json       TEXT,
                deck_b_curve_json       TEXT,
                bass_swap               INTEGER CHECK (bass_swap IS NULL OR bass_swap IN (0, 1)),
                bpm_sync                INTEGER CHECK (bpm_sync IS NULL OR bpm_sync IN (0, 1)),
                UNIQUE (set_id, position)
            ) STRICT;

            CREATE INDEX IF NOT EXISTS idx_mix_set_items_set_pos
                ON mix_set_items (set_id, position);

            CREATE TABLE IF NOT EXISTS saved_transitions (
                transition_id           INTEGER PRIMARY KEY,
                from_track_id           INTEGER NOT NULL UNIQUE REFERENCES tracks(track_id) ON DELETE CASCADE,
                to_track_id             INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
                out_sec                 REAL NOT NULL DEFAULT 0.0 CHECK (out_sec >= 0.0),
                in_sec                  REAL NOT NULL DEFAULT 0.0 CHECK (in_sec >= 0.0),
                bars                    INTEGER NOT NULL DEFAULT 4 CHECK (bars IN (0, 2, 4, 8)),
                volume_curve_a_json     TEXT,
                volume_curve_b_json     TEXT,
                vocal_curve_a_json      TEXT,
                vocal_curve_b_json      TEXT,
                bass_swap               INTEGER NOT NULL DEFAULT 0 CHECK (bass_swap IN (0, 1)),
                updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ) STRICT;

            CREATE INDEX IF NOT EXISTS idx_saved_transitions_updated
                ON saved_transitions (updated_at DESC, transition_id DESC);
            """
        )

    # 2. Migraciones aditivas por tabla usando PRAGMA table_info
    column_migrations: dict[str, tuple[tuple[str, str], ...]] = {
        "albums": (
            ("cover_hash", "TEXT REFERENCES cover_artworks(cover_hash) ON DELETE SET NULL"),
        ),
        "tracks": (
            ("cover_hash", "TEXT REFERENCES cover_artworks(cover_hash) ON DELETE SET NULL"),
            ("macro_genre_slug", "TEXT REFERENCES macro_genres(macro_genre_slug) ON DELETE SET NULL"),
            ("language", "TEXT NOT NULL DEFAULT 'unknown' CHECK (language IN ('es', 'en', 'pt', 'ja', 'it', 'fr', 'multi', 'instrumental', 'unknown'))"),
        ),
        "genres": (
            ("macro_genre_slug", "TEXT REFERENCES macro_genres(macro_genre_slug) ON DELETE SET NULL"),
        ),
        "audio_files": (
            ("normalized_gain_db", "REAL"),
            ("lufs_integrated", "REAL"),
            ("peak_db", "REAL"),
            ("loudness_method", "TEXT"),
            ("lrc_rel_posix_path", "TEXT"),
            ("file_mtime_ns", "INTEGER"),
            ("is_available", "INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1))"),
        ),
        "mix_transitions": (
            ("overlap_bars", "INTEGER NOT NULL DEFAULT 4 CHECK (overlap_bars IN (0, 2, 4, 8))"),
            ("transition_preset", "TEXT NOT NULL DEFAULT 'equal_power' CHECK (transition_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom'))"),
            ("deck_a_curve_json", "TEXT"),
            ("deck_b_curve_json", "TEXT"),
            ("vocal_curve_a_json", "TEXT"),
            ("vocal_curve_b_json", "TEXT"),
        ),
    }

    for table_name, columns in column_migrations.items():
        if table_name not in tables:
            continue
        present = _existing_columns(con, table_name)
        for col_name, col_ddl in columns:
            if col_name not in present:
                con.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl};")

    _migrate_tracks_language_check(con)


def _migrate_tracks_language_check(con: sqlite3.Connection) -> None:
    """Amplía idempotente el CHECK de tracks.language para soportar it/fr/multi."""
    row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tracks';"
    ).fetchone()
    if row is None or not row[0]:
        return
    table_sql = str(row[0])
    present_cols = _existing_columns(con, "tracks")
    if "language" not in present_cols:
        return
    if all(f"'{code}'" in table_sql for code in ("it", "fr", "multi")):
        return

    index_sqls = [
        str(r[0])
        for r in con.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'tracks' AND sql IS NOT NULL;"
        ).fetchall()
        if r[0]
    ]
    target_cols = (
        "track_id",
        "canonical_title",
        "original_release_year",
        "duration_ms_canonical",
        "language_code",
        "language",
        "cover_hash",
        "macro_genre_slug",
        "is_instrumental",
        "is_explicit",
        "media_kind",
        "exclude_from_wrapped",
        "created_at_utc",
    )
    common_cols = [c for c in target_cols if c in present_cols]
    cols_csv = ", ".join(common_cols)

    con.commit()
    con.execute("PRAGMA foreign_keys = OFF;")
    con.execute("PRAGMA legacy_alter_table = ON;")
    try:
        con.execute("BEGIN IMMEDIATE;")
        con.execute("DROP TABLE IF EXISTS tracks_new;")
        con.execute(
            """
            CREATE TABLE tracks_new (
                track_id                INTEGER PRIMARY KEY,
                canonical_title         TEXT NOT NULL,
                original_release_year   INTEGER CHECK (original_release_year IS NULL OR (original_release_year BETWEEN 1500 AND 2100)),
                duration_ms_canonical   INTEGER CHECK (duration_ms_canonical IS NULL OR duration_ms_canonical > 0),
                language_code           TEXT,
                language                TEXT NOT NULL DEFAULT 'unknown'
                                        CHECK (language IN ('es', 'en', 'pt', 'ja', 'it', 'fr', 'multi', 'instrumental', 'unknown')),
                cover_hash              TEXT REFERENCES cover_artworks(cover_hash) ON DELETE SET NULL,
                macro_genre_slug        TEXT REFERENCES macro_genres(macro_genre_slug) ON DELETE SET NULL,
                is_instrumental         INTEGER NOT NULL DEFAULT 0 CHECK (is_instrumental IN (0, 1)),
                is_explicit             INTEGER NOT NULL DEFAULT 0 CHECK (is_explicit IN (0, 1)),
                media_kind              TEXT NOT NULL DEFAULT 'music'
                                        CHECK (media_kind IN ('music', 'podcast_episode', 'audiobook', 'ambient_noise')),
                exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
                created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ) STRICT;
            """
        )
        con.execute(f"INSERT INTO tracks_new ({cols_csv}) SELECT {cols_csv} FROM tracks;")
        con.execute("DROP TABLE tracks;")
        con.execute("ALTER TABLE tracks_new RENAME TO tracks;")
        for idx_sql in index_sqls:
            con.execute(idx_sql)
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    finally:
        con.execute("PRAGMA legacy_alter_table = OFF;")
        con.execute("PRAGMA foreign_keys = ON;")

    fk_errors = con.execute("PRAGMA foreign_key_check;").fetchall()
    if fk_errors:
        raise RuntimeError(f"Error de integridad referencial tras migrar tracks.language: {fk_errors}")


def _upgrade_embedded_synced_lyrics(con: sqlite3.Connection) -> None:
    """Normaliza filas heredadas en track_lyrics cuyo plain_lyrics contiene marcas LRC [mm:ss.xx]."""
    if "track_lyrics" not in _existing_tables(con):
        return
    rows = con.execute(
        """
        SELECT lyrics_id, plain_lyrics, lyrics_source
        FROM track_lyrics
        WHERE (is_synced_lrc = 0 OR raw_lrc_text IS NULL)
          AND plain_lyrics LIKE '%[%:%]%';
        """
    ).fetchall()
    for row in rows:
        raw_candidate = str(row["plain_lyrics"] or "").strip()
        parsed = parse_lrc_text(raw_candidate, source=str(row["lyrics_source"]))
        if parsed.is_synced and parsed.lines:
            clean_plain = parsed.plain_lyrics or "\n".join(line.text for line in parsed.lines)
            con.execute(
                """
                UPDATE track_lyrics
                SET is_synced_lrc = 1,
                    raw_lrc_text = ?,
                    plain_lyrics = ?,
                    updated_at_utc = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                WHERE lyrics_id = ?;
                """,
                (raw_candidate, clean_plain, int(row["lyrics_id"])),
            )


def _clear_legacy_otro_macro_genre(con: sqlite3.Connection) -> None:
    """Limpia 'otro' heredado en pistas sin géneros reales en track_genres."""
    tables = _existing_tables(con)
    if "tracks" not in tables or "macro_genre_slug" not in _existing_columns(con, "tracks"):
        return
    if "track_genres" in tables:
        con.execute(
            """
            UPDATE tracks
            SET macro_genre_slug = NULL
            WHERE macro_genre_slug = 'otro'
              AND NOT EXISTS (SELECT 1 FROM track_genres tg WHERE tg.track_id = tracks.track_id);
            """
        )


def init_db(db_path: Path, schema_path: Path | None = None) -> Path:
    """Inicializa o migra de forma idempotente djuta.db sin borrar datos existentes."""
    resolved_schema = (schema_path or default_schema_path()).resolve()
    if not resolved_schema.is_file():
        raise FileNotFoundError(f"No se encontró el esquema SQL en: {resolved_schema}")

    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)

    ddl_sql = resolved_schema.read_text(encoding="utf-8")
    con = get_connection(db_path)
    try:
        _apply_idempotent_migrations(con)
        con.executescript(ddl_sql)
        con.execute("PRAGMA foreign_keys = ON;")
        _upgrade_embedded_synced_lyrics(con)
        _clear_legacy_otro_macro_genre(con)
        con.commit()
    finally:
        con.close()

    return db_path


def check_db(db_path: Path) -> dict[str, Any]:
    """Verifica integridad, modo WAL, claves foráneas, tablas STRICT, vistas y conteos."""
    if str(db_path) != ":memory:" and not db_path.is_file():
        raise FileNotFoundError(f"Base de datos no encontrada: {db_path}")

    con = get_connection(db_path)
    try:
        integrity_rows = [r[0] for r in con.execute("PRAGMA integrity_check;").fetchall()]
        integrity = integrity_rows[0] if len(integrity_rows) == 1 else "; ".join(integrity_rows)

        fk_errors = [tuple(r) for r in con.execute("PRAGMA foreign_key_check;").fetchall()]
        journal_mode = str(con.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
        foreign_keys_on = int(con.execute("PRAGMA foreign_keys;").fetchone()[0])

        # PRAGMA table_list devuelve: (schema, name, type, ncol, wr, strict)
        table_list = con.execute("PRAGMA table_list;").fetchall()
        user_tables: list[str] = []
        non_strict_tables: list[str] = []
        views: list[str] = []

        for row in table_list:
            name = str(row[1])
            obj_type = str(row[2])
            is_strict = int(row[5])
            if name.startswith("sqlite_"):
                continue
            if obj_type == "table":
                user_tables.append(name)
                if is_strict != 1:
                    non_strict_tables.append(name)
            elif obj_type == "view":
                views.append(name)

        counts: dict[str, int] = {}
        user_table_set = set(user_tables)
        for tbl in AUDITED_COUNT_TABLES:
            if tbl in user_table_set:
                counts[tbl] = int(con.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()[0])

        is_memory = str(db_path) == ":memory:"
        wal_ok = True if is_memory else (journal_mode == "wal")
        ok = (
            integrity == "ok"
            and len(fk_errors) == 0
            and len(non_strict_tables) == 0
            and foreign_keys_on == 1
            and wal_ok
            and counts.get("camelot_keys", 0) == 24
            and len(views) >= 6
        )

        return {
            "ok": ok,
            "db_path": str(db_path),
            "sqlite_version": sqlite3.sqlite_version,
            "journal_mode": journal_mode,
            "foreign_keys_on": foreign_keys_on,
            "integrity": integrity,
            "fk_error_count": len(fk_errors),
            "fk_errors": fk_errors,
            "user_table_count": len(user_tables),
            "non_strict_tables": sorted(non_strict_tables),
            "view_count": len(views),
            "views": sorted(views),
            "counts": counts,
        }
    finally:
        con.close()


def backup_db(db_path: Path, dest_path: Path) -> Path:
    """Crea una copia de seguridad atómica usando SQLite Online Backup API."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Base de datos origen no encontrada: {db_path}")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src_con = get_connection(db_path)
    dst_con = sqlite3.connect(str(dest_path))
    try:
        src_con.backup(dst_con)
        dst_con.commit()
    finally:
        dst_con.close()
        src_con.close()
    return dest_path
