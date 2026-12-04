"""Fábrica de aplicación FastAPI para el reproductor web local DJUTA.FM."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.core.config import DjutaConfig, load_config
from src.core.db import get_connection, init_db
from src.player.audio_engine import ensure_default_eq_profiles
from src.web.routes import router as api_router

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    config: DjutaConfig | None = None,
    *,
    init_database: bool = True,
) -> FastAPI:
    """Crea la instancia FastAPI de DJUTA.FM sirviendo API REST y PWA estática."""
    cfg = config or load_config()
    if init_database:
        init_db(cfg.db_path, cfg.schema_path)
        con = get_connection(cfg.db_path)
        try:
            ensure_default_eq_profiles(con)
        finally:
            con.close()

    app = FastAPI(
        title="DJUTA.FM",
        version="2.0.0",
        description="Reproductor Web Local Mobile-First y Motor de Audio (Fase 2)",
    )
    app.state.djuta_config = cfg
    app.include_router(api_router)

    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    return app
