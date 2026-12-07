"""Rutas REST y streaming seguro HTTP Range para DJUTA.FM (Fase 2)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from fastapi import APIRouter, HTTPException, Header, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from src.analytics.audio_analyzer import recalculate_lufs_library
from src.analytics.mix_engine import (
    DEFAULT_BARS_FALLBACK_SEC,
    DEFAULT_WAVEFORM_BINS,
    compute_waveform_peaks,
    fallback_waveform_peaks,
    get_transition_curve_presets,
)
from src.analytics.mix_renderer import MixExportJobManager
from src.core.config import DjutaConfig
from src.core.db import open_db
from src.desktop.icon_asset import build_djuta_ico_bytes
from src.dj.autodj import build_dj_plan, recommend_next_track
from src.dj.mix_exporter import (
    ensure_ffmpeg_available,
    export_mix_entries,
    resolve_mix_entries_from_db,
)
from src.importers.local_scanner import SUPPORTED_AUDIO_EXTENSIONS, cleanup_orphan_records
from src.player.audio_engine import (
    compute_effective_gain,
    get_active_eq_profile,
    get_eq_profile_by_slug,
    list_eq_profiles,
    set_active_eq_profile,
)
from src.web import repository
from src.web.security import PathTraversalError, resolve_safe_subpath

router = APIRouter(prefix="/api", tags=["djuta-phase2"])
root_router = APIRouter(tags=["djuta-root"])

_FAVICON_ICO_BYTES: bytes = build_djuta_ico_bytes()


@root_router.get("/favicon.ico", include_in_schema=False)
def serve_favicon() -> Response:
    """Sirve el favicon local desde memoria para evitar 404 en navegadores."""
    return Response(
        content=_FAVICON_ICO_BYTES,
        media_type="image/x-icon",
        headers={"Cache-Control": "public, max-age=86400"},
    )

ALLOWED_AUDIO_EXTENSIONS: frozenset[str] = SUPPORTED_AUDIO_EXTENSIONS | frozenset({".ogg", ".wav"})
ALLOWED_COVER_EXTENSIONS: frozenset[str] = frozenset({".webp", ".jpg", ".jpeg", ".png"})

AUDIO_MIME_TYPES: dict[str, str] = {
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
}

COVER_MIME_TYPES: dict[str, str] = {
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}

_SHA256_HEX_RE = re.compile(r"^[a-fA-F0-9]{64}$")
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$", re.IGNORECASE)
_STREAM_CHUNK_SIZE = 65536


class ActiveEqRequest(BaseModel):
    """Petición para activar un perfil AutoEQ en SQLite."""

    profile_slug: str = Field(..., min_length=1, max_length=120)


class PlayEventCreate(BaseModel):
    """Payload de telemetría de reproducción desde DJUTA.FM."""

    track_id: int = Field(..., gt=0)
    audio_file_id: int | None = Field(default=None, gt=0)
    ms_played: int = Field(..., ge=0)
    played_at_utc: str | None = None
    local_tz_offset_min: int | None = Field(default=None, ge=-720, le=840)
    track_duration_ms_snapshot: int | None = Field(default=None, gt=0)
    listening_mode: Literal["normal", "study_bg", "sleep", "vocal_practice"] | None = None
    telemetry_source: Literal["djuta_pc", "djuta_pwa"] = "djuta_pc"
    device_slug: str | None = Field(default=None, max_length=80)
    device_name: str | None = Field(default=None, max_length=120)
    reason_start: str | None = Field(default=None, max_length=40)
    reason_end: str | None = Field(default=None, max_length=40)
    is_skipped: bool = False
    is_shuffle: bool = False
    is_offline: bool = True
    exclude_from_stats: bool | None = None
    wrapped_override: Literal[0, 1] | None = None


class TrackStatsPolicyUpdate(BaseModel):
    """Actualiza la política de exclusión de estadísticas/Wrapped de una pista."""

    exclude_from_stats: bool | None = None
    exclude_from_wrapped: bool | None = None


class AnalyzeLufsRequest(BaseModel):
    """Parámetros para recalcular sonoridad -18 LUFS sobre la biblioteca."""

    force: bool = False
    limit: int | None = Field(default=None, ge=1, le=5000)
    track_ids: list[int] | None = None


class CleanupOrphansRequest(BaseModel):
    """Parámetros para limpiar registros huérfanos en SQLite respecto al disco."""

    dry_run: bool = False


class GenreCreateRequest(BaseModel):
    """Crea o devuelve un género personalizado."""

    name: str = Field(..., min_length=1, max_length=60)
    force_literal: bool = False


class BatchTrackGenresRequest(BaseModel):
    """Asigna o quita múltiples géneros en lote sobre pistas seleccionadas."""

    track_ids: list[int] = Field(..., min_length=1, max_length=1000)
    add_genre_ids: list[int] = Field(default_factory=list)
    remove_genre_ids: list[int] = Field(default_factory=list)
    add_genre_names: list[str] = Field(default_factory=list)
    remove_genre_names: list[str] = Field(default_factory=list)


class FavoriteToggleRequest(BaseModel):
    """Permite fijar explícitamente el estado de favorita (o alternar si se omite)."""

    is_favorite: bool | None = None


class AutoTagGenresRequest(BaseModel):
    """Parámetros para auto-etiquetado bajo demanda en lotes de 50 vía MusicBrainz + iTunes."""

    track_ids: list[int] | None = None
    only_untagged: bool | None = None
    only_missing: bool | None = None
    force: bool = False
    batch_size: int = Field(default=50, ge=1, le=500)
    limit: int | None = Field(default=None, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    process_all_batches: bool = False


class DetectLanguagesRequest(BaseModel):
    """Parámetros para detección offline de idiomas en pistas locales activas."""

    track_ids: list[int] | None = None
    only_missing: bool = True
    force: bool = False
    batch_size: int = Field(default=50, ge=1, le=500)
    limit: int | None = Field(default=None, ge=1, le=5000)
    process_all_batches: bool = True


class BatchTrackLanguageRequest(BaseModel):
    """Asigna manualmente el idioma a un lote de pistas."""

    track_ids: list[int] = Field(..., min_length=1, max_length=1000)
    language: str = Field(..., min_length=1, max_length=24)


class TrackRestoreSnapshotItem(BaseModel):
    """Snapshot previo de idioma y/o géneros de una pista para Deshacer."""

    track_id: int = Field(..., gt=0)
    language: str | None = Field(default=None, max_length=24)
    genre_ids: list[int] | None = None


class BatchTrackRestoreRequest(BaseModel):
    """Restaura un lote de pistas a su estado previo en SQLite."""

    items: list[TrackRestoreSnapshotItem] = Field(..., min_length=1, max_length=1000)


class BackfillHistoryLanguagesRequest(BaseModel):
    """Parámetros para clasificación offline de pistas históricas sin idioma."""

    dry_run: bool = False


class WrappedExclusionRequest(BaseModel):
    """Payload para excluir o restaurar un artista o pista en Wrapped."""

    type: str
    id: int
    excluded: bool = True


class DjPlanRequest(BaseModel):
    """Parámetros para planificar una sesión Auto-DJ armónica."""

    seed_track_id: int | None = Field(default=None, gt=0)
    count: int = Field(default=5, ge=1, le=100)
    mode: Literal["normal", "autodj", "study_bg", "sleep"] = "autodj"
    crossfade_s: float = Field(default=10.0, ge=0.0, le=30.0)
    prefer_tier: Literal["flac_archive", "opus_daily"] = "flac_archive"
    prefer_same_language: bool = True


class DjExportMixRequest(BaseModel):
    """Parámetros seguros para exportar una mezcla continua dentro de data/exports/."""

    filename: str | None = Field(default=None, max_length=160)
    output: str | None = Field(default=None, max_length=160)
    track_ids: list[int] | None = None
    seed_track_id: int | None = Field(default=None, gt=0)
    count: int = Field(default=5, ge=1, le=100)
    mode: Literal["normal", "autodj", "study_bg", "sleep"] = "autodj"
    crossfade_s: float = Field(default=10.0, ge=0.0, le=30.0)
    format: Literal["opus", "flac", "mp3"] = "opus"
    prefer_tier: Literal["flac_archive", "opus_daily"] = "flac_archive"


class MixTransitionCreate(BaseModel):
    """Payload para guardar una transición en Mix Studio (SQLite 3FN)."""

    from_track_id: int = Field(..., gt=0)
    to_track_id: int = Field(..., gt=0)
    out_point_sec: float = Field(default=0.0, ge=0.0)
    in_point_sec: float = Field(default=0.0, ge=0.0)
    out_sec: float | None = Field(default=None, ge=0.0)
    in_sec: float | None = Field(default=None, ge=0.0)
    crossfade_sec: float | None = Field(default=None, ge=0.0, le=60.0)
    curve_type: Literal["equal_power", "linear", "fast_cut"] = "equal_power"
    overlap_bars: Literal[0, 2, 4, 8] = 4
    bars: Literal[0, 2, 4, 8] | None = None
    transition_preset: Literal["late_vocal_cut", "equal_power", "drop_swap", "smooth_in", "custom"] = "equal_power"
    deck_a_curve_json: str | list[list[float]] | None = None
    deck_b_curve_json: str | list[list[float]] | None = None
    volume_curve_a_json: str | list[list[float]] | None = None
    volume_curve_b_json: str | list[list[float]] | None = None
    vocal_curve_a_json: str | list[list[float]] | None = None
    vocal_curve_b_json: str | list[list[float]] | None = None
    bass_swap: bool = False
    bpm_sync: bool = False
    compatibility_score: float | None = Field(default=None, ge=0.0, le=100.0)
    notes: str | None = Field(default=None, max_length=500)


class MixSetItemInput(BaseModel):
    """Ítem ordenado dentro de un setlist de Mix Studio."""

    track_id: int = Field(..., gt=0)
    transition_id: int | None = Field(default=None, gt=0)
    out_point_sec: float | None = Field(default=None, ge=0.0)
    in_point_sec: float | None = Field(default=None, ge=0.0)
    crossfade_sec: float | None = Field(default=None, ge=0.0, le=60.0)
    overlap_bars: Literal[0, 2, 4, 8] | None = None
    transition_preset: Literal["late_vocal_cut", "equal_power", "drop_swap", "smooth_in", "custom"] | None = None
    deck_a_curve_json: str | list[list[float]] | None = None
    deck_b_curve_json: str | list[list[float]] | None = None
    bass_swap: bool | None = None
    bpm_sync: bool | None = None


class MixSetCreateRequest(BaseModel):
    """Payload para crear un nuevo setlist en SQLite 3FN."""

    name: str = Field(..., min_length=1, max_length=140)
    notes: str | None = Field(default=None, max_length=500)
    default_overlap_bars: Literal[0, 2, 4, 8] = 4
    default_preset: Literal["late_vocal_cut", "equal_power", "drop_swap", "smooth_in", "custom"] = "equal_power"
    default_bass_swap: bool = False
    items: list[MixSetItemInput] = Field(default_factory=list)


class MixSetUpdateRequest(BaseModel):
    """Payload para actualizar nombre/ajustes o reemplazar ítems de un setlist."""

    name: str | None = Field(default=None, min_length=1, max_length=140)
    notes: str | None = Field(default=None, max_length=500)
    default_overlap_bars: Literal[0, 2, 4, 8] | None = None
    default_preset: Literal["late_vocal_cut", "equal_power", "drop_swap", "smooth_in", "custom"] | None = None
    default_bass_swap: bool | None = None
    items: list[MixSetItemInput] | None = None


class MixSetOptimizeRequest(BaseModel):
    """Opciones para optimización armónica de un setlist."""

    keep_first: bool = True


class MixSetExportRequest(BaseModel):
    """Opciones para lanzar una exportación de audio en segundo plano."""

    format: Literal["wav", "flac", "mp3"] = "wav"
    prefer_tier: Literal["flac_archive", "opus_daily"] = "flac_archive"


def _get_config(request: Request) -> DjutaConfig:
    return request.app.state.djuta_config


def _iter_file_range(file_path: Path, start: int, end: int) -> Iterator[bytes]:
    remaining = end - start + 1
    with file_path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(_STREAM_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _stream_file_with_range(
    file_path: Path,
    media_type: str,
    range_header: str | None,
    *,
    head_only: bool = False,
) -> Response:
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Archivo de audio no encontrado.")

    file_size = file_path.stat().st_size
    if file_size <= 0:
        raise HTTPException(status_code=404, detail="Archivo de audio vacío.")

    if not range_header:
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
            "Cache-Control": "no-transform",
        }
        if head_only:
            return Response(status_code=200, media_type=media_type, headers=headers)
        return StreamingResponse(
            _iter_file_range(file_path, 0, file_size - 1),
            status_code=200,
            media_type=media_type,
            headers=headers,
        )

    invalid_range_headers = {
        "Accept-Ranges": "bytes",
        "Content-Range": f"bytes */{file_size}",
    }
    match = _RANGE_RE.match(range_header.strip())
    if not match:
        return Response(status_code=416, headers=invalid_range_headers)

    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        return Response(status_code=416, headers=invalid_range_headers)

    if not start_str:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return Response(status_code=416, headers=invalid_range_headers)
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1
        if start >= file_size or end < start:
            return Response(status_code=416, headers=invalid_range_headers)
        end = min(end, file_size - 1)

    content_length = end - start + 1
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Content-Length": str(content_length),
        "Cache-Control": "no-transform",
    }
    if head_only:
        return Response(status_code=206, media_type=media_type, headers=headers)
    return StreamingResponse(
        _iter_file_range(file_path, start, end),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )


def _normalize_cover_filename(cover_ref: str) -> str:
    clean = cover_ref.strip()
    if _SHA256_HEX_RE.match(clean):
        return f"{clean.lower()}.webp"
    return clean


@router.get("/health")
def api_health(request: Request) -> JSONResponse:
    """Estado del servidor local, EQ activo y resumen de biblioteca."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        summary = repository.get_library_summary(con)
    return JSONResponse(
        content={
            "status": "ok",
            "app": "DJUTA.FM",
            "phase": 2,
            "local_tz_offset_min": cfg.local_tz_offset_min,
            "active_eq_slug": active_eq.profile_slug,
            "library": summary,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/tracks")
@router.get("/library")
def api_list_tracks(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    macro_genre: str | None = Query(default=None, max_length=80),
    genre_id: int | None = Query(default=None, ge=1),
    genre: str | None = Query(default=None, max_length=80),
    untagged_only: bool = Query(default=False),
    favorites_only: bool = Query(default=False),
    album_id: int | None = Query(default=None, ge=1),
    artist: str | None = Query(default=None, max_length=200),
    album: str | None = Query(default=None, max_length=200),
    camelot: str | None = Query(default=None, max_length=8),
    language: str | None = Query(default=None, max_length=24),
    bpm_min: float | None = Query(default=None, ge=0.0, le=400.0),
    bpm_max: float | None = Query(default=None, ge=0.0, le=400.0),
    exclude_study: bool = Query(default=False),
    sort: Literal["title", "artist_album", "bpm_asc", "bpm_desc", "recent"] = Query(default="title"),
    playable_only: bool = Query(default=True),
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
    limit: int = Query(default=50, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Lista pistas reproducibles o completas con filtros, facetas, paginación y paleta HSL."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        return repository.list_tracks(
            con,
            active_eq=active_eq,
            q=q,
            macro_genre=macro_genre,
            genre_id=genre_id,
            genre=genre,
            untagged_only=untagged_only,
            favorites_only=favorites_only,
            album_id=album_id,
            artist=artist,
            album=album,
            camelot=camelot,
            language=language,
            bpm_min=bpm_min,
            bpm_max=bpm_max,
            exclude_study=exclude_study,
            sort=sort,
            playable_only=playable_only,
            prefer_tier=prefer_tier,
            limit=limit,
            offset=offset,
        )


@router.get("/library/facets")
def api_library_facets(
    request: Request,
    playable_only: bool = Query(default=True),
) -> dict[str, Any]:
    """Devuelve artistas, álbumes, claves Camelot y rango BPM ordenados desde SQLite."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.get_library_facets(con, playable_only=playable_only)


@router.get("/tracks/{track_id}")
def api_get_track(
    track_id: int,
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> dict[str, Any]:
    """Devuelve el detalle completo de una pista canónica."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        detail = repository.get_track_detail(
            con,
            track_id,
            active_eq=active_eq,
            prefer_tier=prefer_tier,
        )
    if detail is None:
        raise HTTPException(status_code=404, detail="Pista no encontrada.")
    return detail


@router.get("/tracks/{track_id}/lyrics")
def api_get_track_lyrics(
    track_id: int,
    request: Request,
) -> dict[str, Any]:
    """Lee y parsea las letras .lrc asociadas a la pista o su respaldo en SQLite."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        lyrics = repository.get_track_lyrics(con, track_id, media_root=cfg.media_root)
    if lyrics is None:
        raise HTTPException(status_code=404, detail="Pista no encontrada.")
    return lyrics


@router.patch("/tracks/{track_id}/stats-policy")
def api_update_track_stats_policy(
    track_id: int,
    body: TrackStatsPolicyUpdate,
    request: Request,
) -> dict[str, Any]:
    """Marca o desmarca una pista como excluida de estadísticas (Estudio/Piano)."""
    if body.exclude_from_stats is None and body.exclude_from_wrapped is None:
        raise HTTPException(
            status_code=400,
            detail="Debes indicar exclude_from_stats o exclude_from_wrapped.",
        )
    if (
        body.exclude_from_stats is not None
        and body.exclude_from_wrapped is not None
        and body.exclude_from_stats != body.exclude_from_wrapped
    ):
        raise HTTPException(
            status_code=400,
            detail="exclude_from_stats y exclude_from_wrapped no pueden contradecirse.",
        )

    target_flag = (
        bool(body.exclude_from_stats)
        if body.exclude_from_stats is not None
        else bool(body.exclude_from_wrapped)
    )
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        updated = repository.update_track_stats_policy(
            con,
            track_id,
            exclude_from_wrapped=target_flag,
        )
    if updated is None:
        raise HTTPException(status_code=404, detail="Pista no encontrada.")
    return updated


@router.get("/albums")
@router.get("/library/albums")
def api_list_albums(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    macro_genre: str | None = Query(default=None, max_length=80),
    playable_only: bool = Query(default=True),
) -> dict[str, Any]:
    """Lista álbumes del catálogo con carátula y paleta segura."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.list_albums(
            con,
            q=q,
            macro_genre=macro_genre,
            playable_only=playable_only,
        )


@router.get("/macro-genres")
def api_list_macro_genres(request: Request) -> dict[str, Any]:
    """Lista macro-géneros canónicos y sus conteos."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        items = repository.list_macro_genres(con)
    return {"items": items}


@router.get("/genres")
def api_list_genres(request: Request) -> dict[str, Any]:
    """Lista los géneros multi-etiqueta (3FN) con conteo real de pistas y Sin género."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.list_genres(con)


@router.post("/genres")
def api_create_genre(
    body: GenreCreateRequest,
    request: Request,
) -> JSONResponse:
    """Crea o devuelve un género personalizado validando etiquetas limpias."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            res = repository.create_genre(con, body.name, force_literal=body.force_literal)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=res, status_code=201 if res["created"] else 200)


@router.post("/tracks/batch-genres")
def api_batch_update_track_genres(
    body: BatchTrackGenresRequest,
    request: Request,
) -> dict[str, Any]:
    """Añade y/o elimina uno o varios géneros simultáneamente sobre un lote de pistas."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            return repository.batch_update_track_genres(
                con,
                track_ids=body.track_ids,
                add_genre_ids=body.add_genre_ids,
                remove_genre_ids=body.remove_genre_ids,
                add_genre_names=body.add_genre_names,
                remove_genre_names=body.remove_genre_names,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/tracks/{track_id}/favorite")
def api_toggle_track_favorite(
    track_id: int,
    request: Request,
    body: FavoriteToggleRequest | None = None,
) -> dict[str, Any]:
    """Marca, desmarca o alterna una pista como favorita (Liked Songs)."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        res = repository.set_track_favorite(
            con,
            track_id,
            is_favorite=body.is_favorite if body is not None else None,
        )
    if res is None:
        raise HTTPException(status_code=404, detail="Pista no encontrada.")
    return res


@router.post("/library/analyze-lufs")
def api_analyze_library_lufs(
    request: Request,
    body: AnalyzeLufsRequest | None = None,
) -> dict[str, Any]:
    """Recalcula ITU-R BS.1770-4 (-18 LUFS) sobre archivos existentes en CPU sin duplicar filas."""
    cfg = _get_config(request)
    req = body or AnalyzeLufsRequest()
    with open_db(cfg.db_path) as con:
        batch = recalculate_lufs_library(
            con,
            cfg.media_root,
            force=req.force,
            limit=req.limit,
            track_ids=req.track_ids,
        )
    return {
        "status": "ok",
        "method": "lufs-18",
        "target_lufs": -18.0,
        **batch.to_dict(),
    }


@router.post("/library/cleanup-orphans")
def api_cleanup_orphan_records(
    request: Request,
    body: CleanupOrphansRequest | None = None,
) -> dict[str, Any]:
    """Elimina de SQLite únicamente registros huérfanos cuyo audio ya no existe en disco."""
    cfg = _get_config(request)
    req = body or CleanupOrphansRequest()
    with open_db(cfg.db_path) as con:
        summary = cleanup_orphan_records(con, cfg.media_root, dry_run=req.dry_run)
    return {"status": "ok", **summary}


@router.get("/library/maintenance-stats")
def api_library_maintenance_stats(request: Request) -> dict[str, int]:
    """Devuelve contadores reales de mantenimiento sobre pistas locales activas de library/."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.get_local_maintenance_stats(con)


@router.get("/library/filter-ids")
def api_library_filter_ids(
    request: Request,
    kind: Literal["missing_genre", "missing_language"] = Query(...),
) -> dict[str, Any]:
    """Devuelve todos los track_id locales activos pendientes de género o idioma."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.list_pending_local_track_ids(con, kind=kind)


@router.post("/library/auto-tag-genres")
def api_auto_tag_genres(
    request: Request,
    body: AutoTagGenresRequest | None = None,
) -> dict[str, Any]:
    """Auto-etiqueta géneros en lotes de 50 bajo demanda consultando MusicBrainz e iTunes Search."""
    cfg = _get_config(request)
    req = body or AutoTagGenresRequest()
    with open_db(cfg.db_path) as con:
        return repository.auto_tag_genres(
            con,
            track_ids=req.track_ids,
            only_untagged=req.only_untagged,
            only_missing=req.only_missing,
            force=req.force,
            batch_size=req.batch_size,
            limit=req.limit,
            offset=req.offset,
            process_all_batches=req.process_all_batches,
        )


@router.post("/library/detect-languages")
def api_detect_library_languages(
    request: Request,
    body: DetectLanguagesRequest | None = None,
) -> dict[str, Any]:
    """Detecta idiomas 100 % offline en pistas locales activas con language='unknown'."""
    cfg = _get_config(request)
    req = body or DetectLanguagesRequest()
    with open_db(cfg.db_path) as con:
        summary = repository.detect_library_languages(
            con,
            media_root=cfg.media_root,
            only_local=True,
            only_missing=req.only_missing,
            force=req.force,
            batch_size=req.batch_size,
            limit=req.limit,
            track_ids=req.track_ids,
            process_all_batches=req.process_all_batches,
        )
    return {"status": "ok", **summary}


@router.post("/library/language")
def api_batch_update_language(
    body: BatchTrackLanguageRequest,
    request: Request,
) -> dict[str, Any]:
    """Asigna manualmente un idioma a un lote de pistas."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            return repository.batch_update_track_language(
                con,
                track_ids=body.track_ids,
                language=body.language,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/library/batch-restore")
def api_batch_restore_tracks(
    body: BatchTrackRestoreRequest,
    request: Request,
) -> dict[str, Any]:
    """Restaura en SQLite el estado previo de géneros y/o idioma tras un cambio en lote."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            return repository.restore_tracks_batch_state(
                con,
                items=[item.model_dump() for item in body.items],
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/wrapped/backfill-history-languages")
def api_backfill_history_languages(
    request: Request,
    body: BackfillHistoryLanguagesRequest | None = None,
) -> dict[str, Any]:
    """Clasifica offline pistas históricas sin idioma sin modificar pistas locales ni hacer HTTP."""
    cfg = _get_config(request)
    req = body or BackfillHistoryLanguagesRequest()
    with open_db(cfg.db_path) as con:
        return repository.backfill_history_languages(con, dry_run=req.dry_run)


@router.get("/wrapped")
def api_get_wrapped(
    request: Request,
    year: str = Query(default="all", max_length=16),
    scope: str = Query(default="all", max_length=16),
) -> dict[str, Any]:
    """Devuelve estadísticas completas de DJUTA Wrapped filtrables por año y alcance."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            return repository.get_wrapped_stats(con, year=year, scope=scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/wrapped/exclusions")
def api_list_wrapped_exclusions(request: Request) -> dict[str, Any]:
    """Lista artistas y pistas excluidas de Wrapped junto con sus reproducciones omitidas."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.list_wrapped_exclusions(con)


@router.post("/wrapped/exclusions")
def api_create_wrapped_exclusion(
    body: WrappedExclusionRequest,
    request: Request,
) -> dict[str, Any]:
    """Excluye o restaura un artista o pista del Wrapped de forma reversible."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            return repository.set_wrapped_exclusion(
                con,
                item_type=body.type,
                item_id=body.id,
                excluded=body.excluded,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/wrapped/exclusions/{item_type}/{item_id}")
def api_delete_wrapped_exclusion(
    item_type: str,
    item_id: int,
    request: Request,
) -> dict[str, Any]:
    """Restaura un artista o pista excluida para que vuelva a contar en Wrapped."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            return repository.set_wrapped_exclusion(
                con,
                item_type=item_type,
                item_id=item_id,
                excluded=False,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.api_route("/audio/by-path", methods=["GET", "HEAD"])
def api_stream_audio_by_path(
    request: Request,
    path: str = Query(..., min_length=1),
    range_header: str | None = Header(default=None, alias="Range"),
) -> Response:
    """Sirve un archivo de audio por ruta POSIX relativa validando estrictamente MEDIA_ROOT."""
    cfg = _get_config(request)
    try:
        safe_path = resolve_safe_subpath(
            cfg.media_root,
            path,
            allow_nested=True,
            allowed_extensions=ALLOWED_AUDIO_EXTENSIONS,
        )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    media_type = AUDIO_MIME_TYPES.get(safe_path.suffix.lower(), "application/octet-stream")
    return _stream_file_with_range(
        safe_path,
        media_type,
        range_header,
        head_only=(request.method == "HEAD"),
    )


@router.api_route("/audio/{audio_file_id}", methods=["GET", "HEAD"])
def api_stream_audio_by_id(
    audio_file_id: int,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
) -> Response:
    """Sirve un archivo de audio indexado cerrando SQLite antes de iniciar el streaming."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        record = repository.get_audio_file_record(con, audio_file_id)

    if record is None or int(record["is_available"]) != 1:
        raise HTTPException(status_code=404, detail="Archivo de audio no disponible.")

    try:
        safe_path = resolve_safe_subpath(
            cfg.media_root,
            str(record["relative_posix_path"]),
            allow_nested=True,
            allowed_extensions=ALLOWED_AUDIO_EXTENSIONS,
        )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    media_type = AUDIO_MIME_TYPES.get(safe_path.suffix.lower(), "application/octet-stream")
    return _stream_file_with_range(
        safe_path,
        media_type,
        range_header,
        head_only=(request.method == "HEAD"),
    )


@router.get("/audio/{audio_file_id}/gain")
def api_get_audio_gain(
    audio_file_id: int,
    request: Request,
    eq_profile: str | None = Query(default=None, max_length=120),
) -> dict[str, Any]:
    """Devuelve la ganancia normalizada (-18 LUFS) combinada con el perfil EQ."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        record = repository.get_audio_file_record(con, audio_file_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Archivo de audio no encontrado.")

        if eq_profile:
            profile = get_eq_profile_by_slug(con, eq_profile)
            if profile is None:
                raise HTTPException(status_code=404, detail="Perfil EQ no encontrado.")
        else:
            profile = get_active_eq_profile(con)

    gain_spec = compute_effective_gain(
        codec=str(record["codec"]),
        r128_track_gain_db=record["r128_track_gain_db"],
        replaygain_track_gain_db=record["replaygain_track_gain_db"],
        normalized_gain_db=record["normalized_gain_db"],
        replaygain_track_peak=record["replaygain_track_peak"],
        lufs_integrated=record.get("lufs_integrated"),
        peak_db=record.get("peak_db"),
        loudness_method=record.get("loudness_method"),
        eq_preamp_db=profile.preamp_db,
        prevent_clipping=True,
    )
    return {
        "audio_file_id": audio_file_id,
        "codec": str(record["codec"]),
        "eq_profile_slug": profile.profile_slug,
        "gain": gain_spec.to_dict(),
    }


@router.get("/covers/by-path")
def api_get_cover_by_path(
    request: Request,
    path: str = Query(..., min_length=1),
) -> FileResponse:
    """Sirve una miniatura de carátula validando contención plana dentro de covers_dir."""
    cfg = _get_config(request)
    filename = _normalize_cover_filename(path)
    try:
        safe_path = resolve_safe_subpath(
            cfg.covers_dir,
            filename,
            allow_nested=False,
            allowed_extensions=ALLOWED_COVER_EXTENSIONS,
        )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not safe_path.is_file():
        raise HTTPException(status_code=404, detail="Carátula no encontrada.")

    media_type = COVER_MIME_TYPES.get(safe_path.suffix.lower(), "image/webp")
    return FileResponse(
        safe_path,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/covers/{cover_ref:path}")
def api_get_cover(
    cover_ref: str,
    request: Request,
) -> FileResponse:
    """Sirve carátula deduplicada por hash o nombre de archivo plano dentro de covers_dir."""
    cfg = _get_config(request)
    filename = _normalize_cover_filename(cover_ref)
    try:
        safe_path = resolve_safe_subpath(
            cfg.covers_dir,
            filename,
            allow_nested=False,
            allowed_extensions=ALLOWED_COVER_EXTENSIONS,
        )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not safe_path.is_file():
        raise HTTPException(status_code=404, detail="Carátula no encontrada.")

    media_type = COVER_MIME_TYPES.get(safe_path.suffix.lower(), "image/webp")
    return FileResponse(
        safe_path,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/eq/profiles")
def api_list_eq_profiles(request: Request) -> dict[str, Any]:
    """Lista los perfiles paramétricos AutoEQ disponibles y el activo."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        profiles = list_eq_profiles(con)
    active_slug = next((p.profile_slug for p in profiles if p.is_active_pc), "flat")
    return {
        "active_profile_slug": active_slug,
        "profiles": [p.to_dict() for p in profiles],
    }


@router.post("/eq/active")
def api_set_active_eq(
    body: ActiveEqRequest,
    request: Request,
) -> dict[str, Any]:
    """Selecciona el perfil AutoEQ activo en SQLite."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            active = set_active_eq_profile(con, body.profile_slug)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "active_profile_slug": active.profile_slug,
        "profile": active.to_dict(),
    }


@router.post("/play-events")
def api_record_play_event(
    body: PlayEventCreate,
    request: Request,
) -> JSONResponse:
    """Registra una reproducción en play_events sin duplicados (dedup_signature)."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            result = repository.record_play_event(
                con,
                payload=body.model_dump(),
                default_tz_offset_min=cfg.local_tz_offset_min,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    status_code = 201 if result["inserted"] else 200
    return JSONResponse(content=result, status_code=status_code)


@router.get("/play-events/recent")
def api_recent_play_events(
    request: Request,
    limit: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    """Lista las reproducciones más recientes registradas en play_events."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        items = repository.list_recent_play_events(con, limit=limit)
    return {"items": items}


def _parse_exclude_ids(raw: str | None) -> list[int]:
    if not raw or not raw.strip():
        return []
    ids: list[int] = []
    for token in raw.split(","):
        cleaned = token.strip()
        if not cleaned:
            continue
        try:
            val = int(cleaned)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"exclude_ids inválido: '{cleaned}'.") from exc
        if val <= 0:
            raise HTTPException(status_code=400, detail=f"exclude_ids debe contener enteros > 0: '{cleaned}'.")
        ids.append(val)
    return ids


def _resolve_exports_dir(cfg: DjutaConfig) -> Path:
    if cfg.covers_dir.name == "covers":
        return (cfg.covers_dir.parent / "exports").resolve()
    return (cfg.project_root / "data" / "exports").resolve()


@router.get("/dj/next")
def api_dj_next(
    request: Request,
    current_track_id: int | None = Query(default=None, ge=1),
    mode: Literal["normal", "autodj", "study_bg", "sleep"] = Query(default="autodj"),
    exclude_ids: str | None = Query(default=None, max_length=1000),
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
    prefer_same_language: bool = Query(default=True),
) -> dict[str, Any]:
    """Devuelve la siguiente pista recomendada por el motor Auto-DJ armónico."""
    cfg = _get_config(request)
    parsed_excludes = _parse_exclude_ids(exclude_ids)
    try:
        with open_db(cfg.db_path) as con:
            rec = recommend_next_track(
                con,
                current_track_id=current_track_id,
                mode=mode,
                exclude_ids=parsed_excludes,
                prefer_tier=prefer_tier,
                prefer_same_language=prefer_same_language,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if rec is None:
        return {
            "track": None,
            "score": 0.0,
            "compatibility_label": "Sin candidatas",
            "reason": "No hay otra pista reproducible disponible",
            "recommended_crossfade_s": 0.0,
            "camelot_score": 0.0,
            "bpm_score": 0.0,
        }
    return rec.to_dict()


@router.post("/dj/plan")
def api_dj_plan(
    body: DjPlanRequest,
    request: Request,
) -> dict[str, Any]:
    """Planifica una sesión ordenada de pistas con métricas de compatibilidad."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            plan = build_dj_plan(
                con,
                seed_track_id=body.seed_track_id,
                count=body.count,
                mode=body.mode,
                crossfade_s=body.crossfade_s,
                prefer_tier=body.prefer_tier,
                prefer_same_language=body.prefer_same_language,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return plan.to_dict()


@router.post("/dj/export-mix")
def api_dj_export_mix(
    body: DjExportMixRequest,
    request: Request,
) -> JSONResponse:
    """Exporta una mezcla continua con ffmpeg exclusivamente dentro de data/exports/."""
    cfg = _get_config(request)
    exports_dir = _resolve_exports_dir(cfg)
    raw_name = body.filename if body.filename is not None else body.output

    if raw_name is not None:
        candidate_name = raw_name.strip()
        if (
            candidate_name
            and "/" not in candidate_name
            and "\\" not in candidate_name
            and "." not in candidate_name
        ):
            candidate_name = f"{candidate_name}.{body.format}"
    else:
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        candidate_name = f"djuta_mix_{ts_tag}.{body.format}"

    try:
        safe_out_path = resolve_safe_subpath(
            exports_dir,
            candidate_name,
            allow_nested=False,
            allowed_extensions=frozenset({f".{body.format}"}),
        )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        ensure_ffmpeg_available()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        with open_db(cfg.db_path) as con:
            entries = resolve_mix_entries_from_db(
                con,
                media_root=cfg.media_root,
                track_ids=body.track_ids,
                seed_track_id=body.seed_track_id,
                count=body.count,
                mode=body.mode,
                crossfade_s=body.crossfade_s,
                prefer_tier=body.prefer_tier,
            )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        result = export_mix_entries(
            entries,
            safe_out_path,
            crossfade_s=body.crossfade_s,
            fmt=body.format,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    payload = result.to_dict()
    payload["exports_dir"] = str(exports_dir)
    return JSONResponse(content=payload, status_code=201)


@router.get("/mix/compatible/{track_id}")
def api_mix_compatible_tracks(
    track_id: int,
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    genre: str | None = Query(default=None, max_length=80),
    camelot: str | None = Query(default=None, max_length=8),
    language: str | None = Query(default=None, max_length=24),
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    """Lista pistas ordenadas por compatibilidad Camelot/BPM/género respecto a track_id."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        result = repository.list_compatible_tracks(
            con,
            track_id,
            active_eq=active_eq,
            prefer_tier=prefer_tier,
            q=q,
            genre=genre,
            camelot=camelot,
            language=language,
            limit=limit,
        )
    if result is None:
        raise HTTPException(status_code=404, detail="Pista no encontrada.")
    return result


@router.get("/mix/waveform/{track_id}")
def api_mix_waveform(
    track_id: int,
    request: Request,
    bins: int = Query(default=DEFAULT_WAVEFORM_BINS, ge=16, le=1024),
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> dict[str, Any]:
    """Devuelve barras normalizadas de forma de onda cacheadas en track_waveforms o calculadas en CPU."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        info = repository.get_cached_waveform_and_audio_info(
            con,
            track_id,
            bins=bins,
            prefer_tier=prefer_tier,
        )

    if info is None:
        raise HTTPException(status_code=404, detail="Pista no encontrada.")

    if info["cached_peaks"] is not None:
        return {
            "track_id": info["track_id"],
            "bins": bins,
            "peaks": info["cached_peaks"],
            "duration_ms": info["duration_ms"],
            "cached": True,
            "is_fallback": False,
            "updated_at": info["updated_at"],
        }

    safe_audio_path: Path | None = None
    if info["relative_posix_path"]:
        try:
            safe_audio_path = resolve_safe_subpath(
                cfg.media_root,
                str(info["relative_posix_path"]),
                allow_nested=True,
                allowed_extensions=ALLOWED_AUDIO_EXTENSIONS,
            )
        except PathTraversalError:
            safe_audio_path = None

    try:
        peaks, is_fallback = compute_waveform_peaks(safe_audio_path, bins=bins)
    except Exception:
        peaks, is_fallback = fallback_waveform_peaks(bins), True

    updated_at: str | None = None
    if not is_fallback:
        with open_db(cfg.db_path) as con:
            updated_at = repository.save_track_waveform(con, track_id, peaks, bins)

    return {
        "track_id": info["track_id"],
        "bins": len(peaks),
        "peaks": peaks,
        "duration_ms": info["duration_ms"],
        "cached": False,
        "is_fallback": is_fallback,
        "updated_at": updated_at,
    }


@router.get("/mix/presets")
def api_mix_presets() -> dict[str, Any]:
    """Devuelve los presets de curvas de transición normalizadas y configuración de compases."""
    return {
        "presets": get_transition_curve_presets(),
        "default_preset": "equal_power",
        "valid_bars": [2, 4, 8],
        "fallback_sec": DEFAULT_BARS_FALLBACK_SEC,
    }


@router.get("/mix/transitions")
def api_list_mix_transitions(
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    """Lista las transiciones guardadas en SQLite con metadatos de ambas pistas."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        return repository.list_mix_transitions(
            con,
            active_eq=active_eq,
            prefer_tier=prefer_tier,
            limit=limit,
        )


@router.post("/mix/transitions")
def api_create_mix_transition(
    body: MixTransitionCreate,
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> JSONResponse:
    """Guarda una transición A → B en mix_transitions."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            active_eq = get_active_eq_profile(con)
            created = repository.create_mix_transition(
                con,
                body.model_dump(),
                active_eq=active_eq,
                prefer_tier=prefer_tier,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    status_code = 200 if created.get("duplicate") else 201
    return JSONResponse(content=created, status_code=status_code)


@router.get("/mix/transitions/by-track/{track_id}")
def api_get_mix_transition_by_track(
    track_id: int,
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> dict[str, Any]:
    """Devuelve la transición guardada para from_track_id si existe."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        saved = repository.get_saved_transition_by_track(
            con,
            track_id,
            active_eq=active_eq,
            prefer_tier=prefer_tier,
        )
    if saved is None:
        return {
            "found": False,
            "from_track_id": track_id,
            "transition": None,
        }
    return {
        "found": True,
        "transition": saved,
        **saved,
    }


@router.delete("/mix/transitions/{transition_id}")
def api_delete_mix_transition(
    transition_id: int,
    request: Request,
    scope: Literal["auto", "saved", "mix"] = Query(default="auto"),
) -> dict[str, Any]:
    """Elimina una transición guardada por ID."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        deleted = repository.delete_mix_transition(con, transition_id, scope=scope)
    if not deleted:
        raise HTTPException(status_code=404, detail="Transición no encontrada.")
    return {"status": "deleted", "id": transition_id, "transition_id": transition_id, "scope": scope}


def _resolve_mix_exports_dir(cfg: DjutaConfig) -> Path:
    return (cfg.project_root / "exports" / "mixes").resolve()


def _get_export_job_manager(request: Request) -> MixExportJobManager:
    manager = getattr(request.app.state, "mix_export_jobs", None)
    if manager is None:
        manager = MixExportJobManager()
        request.app.state.mix_export_jobs = manager
    return manager


@router.get("/mix/sets")
def api_list_mix_sets(request: Request) -> dict[str, Any]:
    """Lista los setlists guardados en Mix Studio."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        return repository.list_mix_sets(con)


@router.post("/mix/sets")
def api_create_mix_set(
    body: MixSetCreateRequest,
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> JSONResponse:
    """Crea un setlist y devuelve el detalle hidratado con puntuaciones."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            active_eq = get_active_eq_profile(con)
            created = repository.create_mix_set(
                con,
                body.model_dump(),
                active_eq=active_eq,
                prefer_tier=prefer_tier,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    status_code = 200 if created.get("duplicate") else 201
    return JSONResponse(content=created, status_code=status_code)


@router.get("/mix/sets/{set_id}")
def api_get_mix_set(
    set_id: int,
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> dict[str, Any]:
    """Devuelve el detalle completo de un setlist con enlaces y curvas."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        detail = repository.get_mix_set(
            con,
            set_id,
            active_eq=active_eq,
            prefer_tier=prefer_tier,
        )
    if detail is None:
        raise HTTPException(status_code=404, detail="Setlist no encontrado.")
    return detail


@router.put("/mix/sets/{set_id}")
def api_update_mix_set(
    set_id: int,
    body: MixSetUpdateRequest,
    request: Request,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> dict[str, Any]:
    """Actualiza un setlist existente y/o su secuencia de pistas."""
    cfg = _get_config(request)
    try:
        with open_db(cfg.db_path) as con:
            active_eq = get_active_eq_profile(con)
            updated = repository.update_mix_set(
                con,
                set_id,
                body.model_dump(exclude_unset=True),
                active_eq=active_eq,
                prefer_tier=prefer_tier,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Setlist no encontrado.")
    return updated


@router.delete("/mix/sets/{set_id}")
def api_delete_mix_set(
    set_id: int,
    request: Request,
) -> dict[str, Any]:
    """Elimina un setlist por ID."""
    cfg = _get_config(request)
    with open_db(cfg.db_path) as con:
        deleted = repository.delete_mix_set(con, set_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Setlist no encontrado.")
    return {"status": "deleted", "set_id": set_id}


@router.post("/mix/sets/{set_id}/optimize")
def api_optimize_mix_set(
    set_id: int,
    request: Request,
    body: MixSetOptimizeRequest | None = None,
    prefer_tier: Literal["flac_archive", "opus_daily"] = Query(default="flac_archive"),
) -> dict[str, Any]:
    """Reordena armónicamente el setlist (Camelot + BPM + Idioma) y vincula transiciones guardadas."""
    cfg = _get_config(request)
    req = body or MixSetOptimizeRequest()
    with open_db(cfg.db_path) as con:
        active_eq = get_active_eq_profile(con)
        optimized = repository.optimize_mix_set(
            con,
            set_id,
            active_eq=active_eq,
            prefer_tier=prefer_tier,
            keep_first=bool(req.keep_first),
        )
    if optimized is None:
        raise HTTPException(status_code=404, detail="Setlist no encontrado.")
    return optimized


@router.post("/mix/sets/{set_id}/export")
def api_export_mix_set(
    set_id: int,
    request: Request,
    body: MixSetExportRequest | None = None,
) -> JSONResponse:
    """Lanza la exportación DSP en segundo plano dentro de exports/mixes/."""
    cfg = _get_config(request)
    req = body or MixSetExportRequest()
    manager = _get_export_job_manager(request)
    exports_dir = _resolve_mix_exports_dir(cfg)
    try:
        job = manager.start_job(
            cfg,
            set_id=set_id,
            fmt=req.format,
            exports_dir=exports_dir,
            prefer_tier=req.prefer_tier,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return JSONResponse(content=job, status_code=202)


@router.get("/mix/export-jobs/{job_id}")
def api_get_mix_export_job(
    job_id: str,
    request: Request,
) -> dict[str, Any]:
    """Consulta el estado y progreso en memoria de una exportación de setlist."""
    manager = _get_export_job_manager(request)
    job = manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Trabajo de exportación no encontrado.")
    return job


@router.get("/mix/export-jobs/{job_id}/download")
def api_download_mix_export_job(
    job_id: str,
    request: Request,
) -> FileResponse:
    """Descarga el archivo exportado validando estrictamente contención dentro de exports/mixes/."""
    cfg = _get_config(request)
    manager = _get_export_job_manager(request)
    job = manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Trabajo de exportación no encontrado.")
    if job.get("status") != "done" or not job.get("filename"):
        raise HTTPException(status_code=409, detail="La exportación aún no está lista.")

    exports_dir = _resolve_mix_exports_dir(cfg)
    try:
        safe_path = resolve_safe_subpath(
            exports_dir,
            str(job["filename"]),
            allow_nested=False,
            allowed_extensions=frozenset({".wav", ".flac", ".mp3"}),
        )
    except PathTraversalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not safe_path.is_file():
        raise HTTPException(status_code=404, detail="Archivo exportado no encontrado.")

    media_type = AUDIO_MIME_TYPES.get(safe_path.suffix.lower(), "application/octet-stream")
    return FileResponse(
        safe_path,
        media_type=media_type,
        filename=safe_path.name,
    )
