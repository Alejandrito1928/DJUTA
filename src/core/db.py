"""Gestión de conexiones, inicialización idempotente y auditoría SQLite STRICT."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from src.core.config import default_project_root

MIN_SQLITE_VERSION = (3, 37, 0)

AUDITED_COUNT_TABLES: tuple[str, ...] = (
    "camelot_keys",
    "artists",
    "albums",
    "tracks",
    "track_external_ids",
    "devices",
    "import_batches",
    "play_events",
    "tags",
    "wrapped_exclusion_rules",
)


def default_schema_path() -> Path:
    """Ruta al DDL maestro en docs/schema_3fn.sql."""
    return default_project_root() / "docs" / "schema_3fn.sql"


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
    con.execute("PRAGMA busy_timeout = 5000;")
    if target != ":memory:":
        con.execute("PRAGMA journal_mode = WAL;")
        con.execute("PRAGMA synchronous = NORMAL;")
    return con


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
        con.executescript(ddl_sql)
        con.execute("PRAGMA foreign_keys = ON;")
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
