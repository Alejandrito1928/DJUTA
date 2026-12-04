"""Carga de configuración portable desde entorno y archivo .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MEDIA_ROOT = "library"
DEFAULT_DB_PATH = "data/db/djuta.db"
DEFAULT_COVERS_DIR = "data/covers"
DEFAULT_LOCAL_TZ_OFFSET_MIN = 60
DEFAULT_OLLAMA_HOST = "127.0.0.1:11434"


@dataclass(frozen=True)
class DjutaConfig:
    """Configuración inmutable de rutas y parámetros locales de DJUTA."""

    project_root: Path
    media_root: Path
    db_path: Path
    covers_dir: Path
    schema_path: Path
    local_tz_offset_min: int
    ollama_host: str


def _parse_dotenv(env_path: Path) -> dict[str, str]:
    """Lee pares KEY=VALUE desde .env sin dependencias externas."""
    if not env_path.is_file():
        return {}

    values: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _resolve_relative(root: Path, raw_path: Path | str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else (root / path).resolve()


def default_project_root() -> Path:
    """Devuelve la raíz del proyecto DJUTA a partir de src/core/config.py."""
    return Path(__file__).resolve().parents[2]


def load_config(
    project_root: Path | None = None,
    db_path_override: Path | str | None = None,
    media_root_override: Path | str | None = None,
    covers_dir_override: Path | str | None = None,
) -> DjutaConfig:
    """Carga configuración priorizando override > os.environ > .env > defaults."""
    root = (project_root or default_project_root()).resolve()
    dotenv_vals = _parse_dotenv(root / ".env")

    def pick(name: str, default: str) -> str:
        if name in os.environ and os.environ[name].strip():
            return os.environ[name].strip()
        return dotenv_vals.get(name, default).strip() or default

    if media_root_override is not None:
        media_root = _resolve_relative(root, str(media_root_override))
    else:
        media_root = _resolve_relative(root, pick("MEDIA_ROOT", DEFAULT_MEDIA_ROOT))

    if db_path_override is not None:
        raw_db = str(db_path_override)
        db_path = Path(raw_db) if raw_db == ":memory:" else _resolve_relative(root, raw_db)
    else:
        db_path = _resolve_relative(root, pick("DJUTA_DB_PATH", DEFAULT_DB_PATH))

    if covers_dir_override is not None:
        covers_dir = _resolve_relative(root, str(covers_dir_override))
    else:
        covers_dir = _resolve_relative(root, pick("DJUTA_COVERS_DIR", DEFAULT_COVERS_DIR))

    tz_raw = pick("DJUTA_LOCAL_TZ_OFFSET_MIN", str(DEFAULT_LOCAL_TZ_OFFSET_MIN))
    local_tz_offset_min = int(tz_raw)
    ollama_host = pick("OLLAMA_HOST", DEFAULT_OLLAMA_HOST)
    schema_path = (root / "docs" / "schema_3fn.sql").resolve()

    return DjutaConfig(
        project_root=root,
        media_root=media_root,
        db_path=db_path,
        covers_dir=covers_dir,
        schema_path=schema_path,
        local_tz_offset_min=local_tz_offset_min,
        ollama_host=ollama_host,
    )
