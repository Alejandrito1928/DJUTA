"""Repositorio SQLite 3FN para consultas del reproductor DJUTA.FM y telemetría."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.analytics.genre_lookup import DEFAULT_BATCH_SIZE, auto_tag_tracks_genres
from src.analytics.language_detector import (
    LANGUAGE_BADGE_CODES,
    VALID_LANGUAGES_SET,
    detect_language_from_title_conservative,
    detect_track_language,
    normalize_language_code,
    try_normalize_language_code,
)
from src.core.db import active_local_track_sql
from src.analytics.wrapped_engine import compute_wrapped_stats
from src.analytics.genre_normalizer import (
    BASE_GENRES,
    classify_macro_genre,
    clean_raw_genres,
    ensure_base_genres_seeded,
    find_genre_synonym_target,
    normalize_genre_text,
    sanitize_manual_genre_name,
    slugify_genre,
    _match_text_to_macro_genre,
)
from src.analytics.mix_engine import (
    DEFAULT_WAVEFORM_BINS,
    VALID_OVERLAP_BARS,
    VALID_TRANSITION_PRESETS,
    bars_to_seconds,
    evaluate_setlist_link,
    evaluate_track_compatibility,
    optimize_setlist_order,
    parse_transition_curve,
    serialize_transition_curve,
)
from src.importers.catalog_resolver import (
    compute_event_dedup_signature,
    get_or_create_device,
)
from src.importers.exclusions import (
    evaluate_listening_mode,
    set_artist_excluded_by_id,
    set_track_excluded,
)
from src.player.audio_engine import EqProfileSpec, compute_effective_gain
from src.player.lrc import ParsedLyrics, parse_lrc_text
from src.web.security import PathTraversalError, resolve_safe_subpath

DEFAULT_PALETTE: dict[str, str] = {
    "dominant_hex": "#4A1821",
    "accent_hex": "#D46A7E",
    "bg_dark_hex": "#141014",
    "text_contrast_hex": "#F5F7FA",
}

_LRC_EXTENSIONS: frozenset[str] = frozenset({".lrc"})


def _build_palette(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    cover_hash = row["cover_hash"]
    if not cover_hash:
        return {
            "cover_hash": None,
            "url": None,
            **DEFAULT_PALETTE,
        }
    return {
        "cover_hash": str(cover_hash),
        "url": f"/api/covers/{cover_hash}.webp",
        "dominant_hex": str(row["dominant_hex"] or DEFAULT_PALETTE["dominant_hex"]),
        "accent_hex": str(row["accent_hex"] or DEFAULT_PALETTE["accent_hex"]),
        "bg_dark_hex": str(row["bg_dark_hex"] or DEFAULT_PALETTE["bg_dark_hex"]),
        "text_contrast_hex": str(row["text_contrast_hex"] or DEFAULT_PALETTE["text_contrast_hex"]),
    }


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_utc_iso(raw_ts: str | None) -> str:
    if not raw_ts or not raw_ts.strip():
        return _utc_now_iso()
    cleaned = raw_ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_library_summary(con: sqlite3.Connection) -> dict[str, int]:
    """Devuelve contadores rápidos del estado de la biblioteca local (separada del histórico)."""
    tracks_count = int(con.execute("SELECT COUNT(*) FROM tracks;").fetchone()[0])
    local_sql = active_local_track_sql("t")
    local_row = con.execute(
        f"""
        SELECT
            COUNT(*) AS playable_tracks_count,
            COALESCE(SUM(CASE WHEN NOT EXISTS (
                SELECT 1 FROM track_genres tg WHERE tg.track_id = t.track_id
            ) THEN 1 ELSE 0 END), 0) AS local_untagged_genres_count,
            COALESCE(SUM(CASE WHEN COALESCE(t.language, 'unknown') = 'unknown' THEN 1 ELSE 0 END), 0) AS local_unknown_language_count
        FROM tracks t
        WHERE {local_sql};
        """
    ).fetchone()
    playable_tracks_count = int(local_row["playable_tracks_count"] or 0)
    local_untagged_genres_count = int(local_row["local_untagged_genres_count"] or 0)
    local_unknown_language_count = int(local_row["local_unknown_language_count"] or 0)
    albums_count = int(con.execute("SELECT COUNT(*) FROM albums;").fetchone()[0])
    macro_genres_count = int(con.execute("SELECT COUNT(*) FROM macro_genres;").fetchone()[0])
    play_events_count = int(con.execute("SELECT COUNT(*) FROM play_events;").fetchone()[0])
    liked_tracks_count = int(con.execute("SELECT COUNT(*) FROM liked_tracks;").fetchone()[0])
    return {
        "tracks_count": tracks_count,
        "playable_tracks_count": playable_tracks_count,
        "historical_only_tracks_count": max(0, tracks_count - playable_tracks_count),
        "local_untagged_genres_count": local_untagged_genres_count,
        "local_unknown_language_count": local_unknown_language_count,
        "local_tagged_genres_count": max(0, playable_tracks_count - local_untagged_genres_count),
        "local_known_language_count": max(0, playable_tracks_count - local_unknown_language_count),
        "batch_size": DEFAULT_BATCH_SIZE,
        "albums_count": albums_count,
        "macro_genres_count": macro_genres_count,
        "play_events_count": play_events_count,
        "liked_tracks_count": liked_tracks_count,
    }


def get_local_maintenance_stats(con: sqlite3.Connection, *, batch_size: int = DEFAULT_BATCH_SIZE) -> dict[str, int]:
    """Devuelve contadores reales de mantenimiento operando únicamente sobre library/."""
    summary = get_library_summary(con)
    eff_batch = max(1, int(batch_size))
    missing_genre = int(summary["local_untagged_genres_count"])
    missing_lang = int(summary["local_unknown_language_count"])
    return {
        "local_tracks_total": int(summary["playable_tracks_count"]),
        "historical_only_tracks": int(summary["historical_only_tracks_count"]),
        "missing_genre_count": missing_genre,
        "missing_language_count": missing_lang,
        "tagged_genre_count": int(summary["local_tagged_genres_count"]),
        "known_language_count": int(summary["local_known_language_count"]),
        "batch_size": eff_batch,
        "missing_genre_batches": (missing_genre + eff_batch - 1) // eff_batch if missing_genre > 0 else 0,
        "missing_language_batches": (missing_lang + eff_batch - 1) // eff_batch if missing_lang > 0 else 0,
    }


def list_pending_local_track_ids(con: sqlite3.Connection, *, kind: str) -> dict[str, Any]:
    """Devuelve los track_id locales activos sin género o sin idioma asignado."""
    norm_kind = str(kind or "").strip().lower()
    local_sql = active_local_track_sql("t")
    if norm_kind == "missing_genre":
        cond = "NOT EXISTS (SELECT 1 FROM track_genres tg WHERE tg.track_id = t.track_id)"
    elif norm_kind == "missing_language":
        cond = "COALESCE(t.language, 'unknown') = 'unknown'"
    else:
        raise ValueError("kind debe ser 'missing_genre' o 'missing_language'.")

    rows = con.execute(
        f"""
        SELECT t.track_id
        FROM tracks t
        WHERE {local_sql}
          AND {cond}
        ORDER BY lower(t.canonical_title) ASC, t.track_id ASC;
        """
    ).fetchall()
    track_ids = [int(r[0]) for r in rows]
    return {
        "kind": norm_kind,
        "total": len(track_ids),
        "track_ids": track_ids,
    }


def _fetch_track_artists_map(con: sqlite3.Connection, track_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not track_ids:
        return {}
    placeholders = ",".join("?" for _ in track_ids)
    rows = con.execute(
        f"""
        SELECT ta.track_id, ar.artist_id, ar.canonical_name, ta.artist_role, ta.billing_order
        FROM track_artists ta
        JOIN artists ar ON ar.artist_id = ta.artist_id
        WHERE ta.track_id IN ({placeholders})
        ORDER BY ta.track_id ASC,
                 CASE ta.artist_role WHEN 'primary' THEN 0 WHEN 'host' THEN 1 ELSE 2 END,
                 ta.billing_order ASC,
                 ar.artist_id ASC;
        """,
        track_ids,
    ).fetchall()

    result: dict[int, dict[str, Any]] = {}
    for row in rows:
        tid = int(row["track_id"])
        entry = result.setdefault(
            tid,
            {
                "primary_artist_id": None,
                "primary_artist": "Unknown Artist",
                "featured_artists": [],
            },
        )
        role = str(row["artist_role"])
        name = str(row["canonical_name"])
        if role in ("primary", "host") and entry["primary_artist_id"] is None:
            entry["primary_artist_id"] = int(row["artist_id"])
            entry["primary_artist"] = name
        elif name != entry["primary_artist"] and name not in entry["featured_artists"]:
            entry["featured_artists"].append(name)
    return result


def _fetch_track_genre_items_map(
    con: sqlite3.Connection, track_ids: list[int]
) -> dict[int, list[dict[str, Any]]]:
    if not track_ids:
        return {}
    placeholders = ",".join("?" for _ in track_ids)
    rows = con.execute(
        f"""
        SELECT tg.track_id, g.genre_id, g.genre_slug, g.genre_name
        FROM track_genres tg
        JOIN genres g ON g.genre_id = tg.genre_id
        WHERE tg.track_id IN ({placeholders})
        ORDER BY tg.track_id ASC, lower(g.genre_name) ASC, g.genre_id ASC;
        """,
        track_ids,
    ).fetchall()
    result: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(int(row["track_id"]), []).append(
            {
                "genre_id": int(row["genre_id"]),
                "genre_slug": str(row["genre_slug"]),
                "genre_name": str(row["genre_name"]),
            }
        )
    return result


def _fetch_track_genres_map(con: sqlite3.Connection, track_ids: list[int]) -> dict[int, list[str]]:
    items_map = _fetch_track_genre_items_map(con, track_ids)
    return {tid: [item["genre_name"] for item in items] for tid, items in items_map.items()}


def _fetch_best_audio_map(
    con: sqlite3.Connection,
    track_ids: list[int],
    *,
    prefer_tier: str = "flac_archive",
) -> dict[int, sqlite3.Row]:
    if not track_ids:
        return {}
    placeholders = ",".join("?" for _ in track_ids)
    tier_priority = 0 if prefer_tier == "flac_archive" else 1
    rows = con.execute(
        f"""
        SELECT af.*
        FROM audio_files af
        WHERE af.track_id IN ({placeholders})
          AND af.is_available = 1
        ORDER BY af.track_id ASC,
                 CASE
                     WHEN ? = 0 AND af.storage_tier = 'flac_archive' THEN 0
                     WHEN ? = 1 AND af.storage_tier = 'opus_daily' THEN 0
                     ELSE 1
                 END ASC,
                 CASE af.codec
                     WHEN 'flac' THEN 0
                     WHEN 'opus' THEN 1
                     WHEN 'wav' THEN 2
                     WHEN 'aac' THEN 3
                     WHEN 'vorbis' THEN 4
                     ELSE 5
                 END ASC,
                 af.audio_file_id ASC;
        """,
        [*track_ids, tier_priority, tier_priority],
    ).fetchall()

    best: dict[int, sqlite3.Row] = {}
    for row in rows:
        tid = int(row["track_id"])
        if tid not in best:
            best[tid] = row
    return best


def _fetch_canonical_album_map(con: sqlite3.Connection, track_ids: list[int]) -> dict[int, sqlite3.Row]:
    if not track_ids:
        return {}
    placeholders = ",".join("?" for _ in track_ids)
    rows = con.execute(
        f"""
        SELECT at.track_id, al.album_id, al.album_title, al.release_year, al.album_type,
               al.cover_hash AS album_cover_hash
        FROM album_tracks at
        JOIN albums al ON al.album_id = at.album_id
        WHERE at.track_id IN ({placeholders})
        ORDER BY at.track_id ASC,
                 CASE
                     WHEN EXISTS (
                         SELECT 1 FROM audio_files af
                         WHERE af.track_id = at.track_id
                           AND af.is_available = 1
                           AND af.album_id = al.album_id
                     ) THEN 0
                     ELSE 1
                 END ASC,
                 CASE WHEN al.cover_hash IS NOT NULL THEN 0 ELSE 1 END ASC,
                 CASE al.album_type
                     WHEN 'album' THEN 1
                     WHEN 'ep' THEN 2
                     WHEN 'single' THEN 3
                     ELSE 4
                 END ASC,
                 COALESCE(al.release_year, 9999) ASC,
                 al.album_id ASC;
        """,
        track_ids,
    ).fetchall()

    best: dict[int, sqlite3.Row] = {}
    for row in rows:
        tid = int(row["track_id"])
        if tid not in best:
            best[tid] = row
    return best


def _hydrate_tracks(
    con: sqlite3.Connection,
    rows: list[sqlite3.Row],
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str,
) -> list[dict[str, Any]]:
    if not rows:
        return []

    track_ids = [int(r["track_id"]) for r in rows]
    artists_map = _fetch_track_artists_map(con, track_ids)
    genre_items_map = _fetch_track_genre_items_map(con, track_ids)
    audio_map = _fetch_best_audio_map(con, track_ids, prefer_tier=prefer_tier)
    album_map = _fetch_canonical_album_map(con, track_ids)

    missing_album_hashes = {
        str(album_map[int(r["track_id"])]["album_cover_hash"])
        for r in rows
        if not r["cover_hash"]
        and album_map.get(int(r["track_id"])) is not None
        and album_map[int(r["track_id"])]["album_cover_hash"]
    }
    extra_palettes: dict[str, sqlite3.Row] = {}
    if missing_album_hashes:
        ph_cov = ",".join("?" for _ in missing_album_hashes)
        cov_rows = con.execute(
            f"""
            SELECT cover_hash, dominant_hex, accent_hex, bg_dark_hex, text_contrast_hex
            FROM cover_artworks
            WHERE cover_hash IN ({ph_cov});
            """,
            sorted(missing_album_hashes),
        ).fetchall()
        extra_palettes = {str(cr["cover_hash"]): cr for cr in cov_rows}

    items: list[dict[str, Any]] = []
    for row in rows:
        tid = int(row["track_id"])
        artist_info = artists_map.get(
            tid,
            {
                "primary_artist_id": None,
                "primary_artist": "Unknown Artist",
                "featured_artists": [],
            },
        )
        album_row = album_map.get(tid)
        af_row = audio_map.get(tid)

        audio_payload: dict[str, Any] | None = None
        if af_row is not None:
            gain_spec = compute_effective_gain(
                codec=str(af_row["codec"]),
                r128_track_gain_db=af_row["r128_track_gain_db"],
                replaygain_track_gain_db=af_row["replaygain_track_gain_db"],
                normalized_gain_db=af_row["normalized_gain_db"],
                replaygain_track_peak=af_row["replaygain_track_peak"],
                lufs_integrated=af_row["lufs_integrated"],
                peak_db=af_row["peak_db"],
                loudness_method=af_row["loudness_method"],
                eq_preamp_db=active_eq.preamp_db,
                prevent_clipping=True,
            )
            af_id = int(af_row["audio_file_id"])
            audio_payload = {
                "audio_file_id": af_id,
                "stream_url": f"/api/audio/{af_id}",
                "storage_tier": str(af_row["storage_tier"]),
                "relative_posix_path": str(af_row["relative_posix_path"]),
                "codec": str(af_row["codec"]),
                "bitrate_kbps": int(af_row["bitrate_kbps"]) if af_row["bitrate_kbps"] is not None else None,
                "sample_rate_hz": int(af_row["sample_rate_hz"]),
                "bit_depth": int(af_row["bit_depth"]) if af_row["bit_depth"] is not None else None,
                "channels": int(af_row["channels"]),
                "duration_ms": int(af_row["duration_ms"]),
                "is_true_lossless_source": bool(int(af_row["is_true_lossless_source"])),
                "r128_track_gain_db": af_row["r128_track_gain_db"],
                "replaygain_track_gain_db": af_row["replaygain_track_gain_db"],
                "replaygain_track_peak": af_row["replaygain_track_peak"],
                "normalized_gain_db": af_row["normalized_gain_db"],
                "lufs_integrated": af_row["lufs_integrated"],
                "peak_db": af_row["peak_db"],
                "loudness_method": af_row["loudness_method"],
                "gain": gain_spec.to_dict(),
                "has_lrc": bool(af_row["lrc_rel_posix_path"] or row["has_synced_lrc"]),
                "lrc_rel_posix_path": af_row["lrc_rel_posix_path"],
            }

        release_year = row["original_release_year"]
        if release_year is None and album_row is not None:
            release_year = album_row["release_year"]

        duration_ms = (
            int(af_row["duration_ms"])
            if af_row is not None
            else (int(row["duration_ms_canonical"]) if row["duration_ms_canonical"] is not None else None)
        )

        track_genre_items = genre_items_map.get(tid, [])
        liked_at_utc = row["liked_at_utc"] if "liked_at_utc" in row.keys() else None
        if row["cover_hash"]:
            palette = _build_palette(row)
        elif album_row is not None and album_row["album_cover_hash"]:
            alb_cov_hash = str(album_row["album_cover_hash"])
            cov_row = extra_palettes.get(alb_cov_hash)
            palette = (
                _build_palette(cov_row)
                if cov_row is not None
                else _build_palette(
                    {
                        "cover_hash": alb_cov_hash,
                        "dominant_hex": None,
                        "accent_hex": None,
                        "bg_dark_hex": None,
                        "text_contrast_hex": None,
                    }
                )
            )
        else:
            palette = _build_palette(row)

        items.append(
            {
                "track_id": tid,
                "title": str(row["canonical_title"]),
                "primary_artist_id": artist_info["primary_artist_id"],
                "primary_artist": artist_info["primary_artist"],
                "featured_artists": artist_info["featured_artists"],
                "album_id": int(album_row["album_id"]) if album_row is not None else None,
                "album_title": str(album_row["album_title"]) if album_row is not None else None,
                "release_year": int(release_year) if release_year is not None else None,
                "duration_ms": duration_ms,
                "language_code": row["language_code"],
                "language": str(row["language"] or "unknown"),
                "media_kind": str(row["media_kind"]),
                "exclude_from_wrapped": bool(int(row["exclude_from_wrapped"])),
                "exclude_from_stats": bool(int(row["exclude_from_wrapped"])),
                "is_favorite": bool(liked_at_utc is not None),
                "liked_at_utc": str(liked_at_utc) if liked_at_utc is not None else None,
                "macro_genre_slug": (
                    None
                    if row["macro_genre_slug"] == "otro"
                    else row["macro_genre_slug"]
                ),
                "macro_genre_name": (
                    None
                    if (
                        row["macro_genre_slug"] == "otro"
                        or str(row["macro_genre_name"] or "").strip().lower() == "otro"
                    )
                    else row["macro_genre_name"]
                ),
                "is_study_background": bool(int(row["is_study_background"] or 0)),
                "genres": [g["genre_name"] for g in track_genre_items],
                "genre_items": track_genre_items,
                "cover_url": palette["url"],
                "palette": palette,
                "audio_features": {
                    "bpm": round(float(row["bpm"]), 1) if row["bpm"] is not None else None,
                    "bpm_confidence": row["bpm_confidence"],
                    "camelot_code": row["camelot_code"],
                    "musical_key_name": row["musical_key_name"],
                    "key_confidence": row["key_confidence"],
                    "energy_normalized": row["energy_normalized"],
                    "dynamic_range_lu": row["dynamic_range_lu"],
                },
                "has_lyrics": bool(row["has_any_lyrics"] or (audio_payload and audio_payload["has_lrc"])),
                "has_synced_lrc": bool(
                    row["has_synced_lrc"] or (af_row is not None and af_row["lrc_rel_posix_path"])
                ),
                "audio": audio_payload,
            }
        )

    return items


_TRACK_SELECT_PREFIX = """
        SELECT
            t.track_id, t.canonical_title, t.original_release_year, t.duration_ms_canonical,
            t.language_code, t.language, t.cover_hash, t.macro_genre_slug, t.media_kind, t.exclude_from_wrapped,
            lt.liked_at_utc,
            mg.display_name AS macro_genre_name,
            mg.is_study_background AS is_study_background,
            ca.dominant_hex, ca.accent_hex, ca.bg_dark_hex, ca.text_contrast_hex,
            taf.bpm, taf.bpm_confidence, taf.camelot_code, taf.key_confidence,
            taf.energy_normalized, taf.dynamic_range_lu,
            ck.musical_key_name,
            EXISTS(SELECT 1 FROM track_lyrics tl WHERE tl.track_id = t.track_id) AS has_any_lyrics,
            EXISTS(
                SELECT 1 FROM track_lyrics tl
                WHERE tl.track_id = t.track_id
                  AND (tl.is_synced_lrc = 1 OR tl.raw_lrc_text IS NOT NULL OR tl.plain_lyrics GLOB '*[[]*[0-9]:[0-9][0-9]*]*')
            ) AS has_synced_lrc
        FROM tracks t
        LEFT JOIN liked_tracks lt ON lt.track_id = t.track_id
        LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
        LEFT JOIN cover_artworks ca ON ca.cover_hash = t.cover_hash
        LEFT JOIN track_audio_features taf ON taf.track_id = t.track_id
        LEFT JOIN camelot_keys ck ON ck.camelot_code = taf.camelot_code
"""


def list_all_playable_tracks(
    con: sqlite3.Connection,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> list[dict[str, Any]]:
    """Lista todas las pistas reproducibles del catálogo sin límite de paginación."""
    rows = con.execute(
        f"""
        {_TRACK_SELECT_PREFIX}
        WHERE EXISTS (
            SELECT 1 FROM audio_files af
            WHERE af.track_id = t.track_id AND af.is_available = 1
        )
        ORDER BY t.track_id ASC;
        """
    ).fetchall()
    return _hydrate_tracks(con, rows, active_eq=active_eq, prefer_tier=prefer_tier)


_TRACK_SORT_ORDER_BY: dict[str, str] = {
    "title": "lower(t.canonical_title) ASC, t.track_id ASC",
    "artist_album": """
        lower(COALESCE((
            SELECT ar.canonical_name FROM track_artists ta
            JOIN artists ar ON ar.artist_id = ta.artist_id
            WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
            ORDER BY ta.billing_order ASC, ar.artist_id ASC LIMIT 1
        ), 'zzz')) ASC,
        lower(COALESCE((
            SELECT al.album_title FROM album_tracks at
            JOIN albums al ON al.album_id = at.album_id
            WHERE at.track_id = t.track_id
            ORDER BY CASE al.album_type WHEN 'album' THEN 1 WHEN 'ep' THEN 2 WHEN 'single' THEN 3 ELSE 4 END ASC,
                     COALESCE(al.release_year, 9999) ASC, al.album_id ASC LIMIT 1
        ), 'zzz')) ASC,
        lower(t.canonical_title) ASC, t.track_id ASC
    """,
    "bpm_asc": "CASE WHEN taf.bpm IS NULL THEN 1 ELSE 0 END ASC, taf.bpm ASC, lower(t.canonical_title) ASC, t.track_id ASC",
    "bpm_desc": "CASE WHEN taf.bpm IS NULL THEN 1 ELSE 0 END ASC, taf.bpm DESC, lower(t.canonical_title) ASC, t.track_id ASC",
    "recent": "t.created_at_utc DESC, t.track_id DESC",
}


def list_tracks(
    con: sqlite3.Connection,
    *,
    active_eq: EqProfileSpec,
    q: str | None = None,
    macro_genre: str | None = None,
    genre_id: int | None = None,
    genre: str | None = None,
    untagged_only: bool = False,
    favorites_only: bool = False,
    album_id: int | None = None,
    artist: str | None = None,
    album: str | None = None,
    camelot: str | None = None,
    language: str | None = None,
    bpm_min: float | None = None,
    bpm_max: float | None = None,
    exclude_study: bool = False,
    sort: str = "title",
    playable_only: bool = True,
    prefer_tier: str = "flac_archive",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Lista pistas del catálogo con búsqueda, facetas, ordenación, paginación y paleta."""
    where_clauses: list[str] = ["1 = 1"]
    params: list[Any] = []

    if playable_only:
        where_clauses.append(
            "EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = t.track_id AND af.is_available = 1)"
        )
    if macro_genre and macro_genre.strip():
        where_clauses.append("t.macro_genre_slug = ?")
        params.append(macro_genre.strip())
    if genre_id is not None:
        where_clauses.append(
            "EXISTS (SELECT 1 FROM track_genres tg WHERE tg.track_id = t.track_id AND tg.genre_id = ?)"
        )
        params.append(int(genre_id))
    if genre and genre.strip():
        g_clean = genre.strip()
        if normalize_genre_text(g_clean) in ("untagged", "sin genero", "sin_genero"):
            where_clauses.append(
                "NOT EXISTS (SELECT 1 FROM track_genres tg WHERE tg.track_id = t.track_id)"
            )
        else:
            g_slug = slugify_genre(g_clean)
            where_clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM track_genres tg
                    JOIN genres g ON g.genre_id = tg.genre_id
                    WHERE tg.track_id = t.track_id
                      AND (g.genre_slug = ? OR lower(g.genre_name) = lower(?))
                )
                """
            )
            params.extend([g_slug, g_clean])
    if untagged_only:
        where_clauses.append(
            "NOT EXISTS (SELECT 1 FROM track_genres tg WHERE tg.track_id = t.track_id)"
        )
    if favorites_only:
        where_clauses.append(
            "EXISTS (SELECT 1 FROM liked_tracks lt2 WHERE lt2.track_id = t.track_id)"
        )
    if album_id is not None:
        where_clauses.append(
            """
            (
                EXISTS (SELECT 1 FROM album_tracks at WHERE at.track_id = t.track_id AND at.album_id = ?)
                OR EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = t.track_id AND af.is_available = 1 AND af.album_id = ?)
            )
            """
        )
        params.extend([album_id, album_id])
    if artist and artist.strip():
        where_clauses.append(
            """
            EXISTS (
                SELECT 1 FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND lower(ar.canonical_name) LIKE ?
            )
            """
        )
        params.append(f"%{artist.strip().lower()}%")
    if album and album.strip():
        where_clauses.append(
            """
            EXISTS (
                SELECT 1 FROM album_tracks at
                JOIN albums al ON al.album_id = at.album_id
                WHERE at.track_id = t.track_id AND lower(al.album_title) LIKE ?
            )
            """
        )
        params.append(f"%{album.strip().lower()}%")
    if camelot and camelot.strip():
        where_clauses.append("taf.camelot_code = ?")
        params.append(camelot.strip().upper())
    if language and language.strip():
        lang_norm = try_normalize_language_code(language)
        if lang_norm is not None:
            where_clauses.append("COALESCE(t.language, 'unknown') = ?")
            params.append(lang_norm)
    if bpm_min is not None:
        where_clauses.append("taf.bpm IS NOT NULL AND taf.bpm >= ?")
        params.append(float(bpm_min))
    if bpm_max is not None:
        where_clauses.append("taf.bpm IS NOT NULL AND taf.bpm <= ?")
        params.append(float(bpm_max))
    if exclude_study:
        where_clauses.append(
            "t.exclude_from_wrapped = 0 AND COALESCE(mg.is_study_background, 0) = 0 AND t.media_kind != 'ambient_noise'"
        )
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        where_clauses.append(
            """
            (
                lower(t.canonical_title) LIKE ?
                OR EXISTS (
                    SELECT 1 FROM track_artists ta
                    JOIN artists ar ON ar.artist_id = ta.artist_id
                    WHERE ta.track_id = t.track_id AND lower(ar.canonical_name) LIKE ?
                )
                OR EXISTS (
                    SELECT 1 FROM album_tracks at
                    JOIN albums al ON al.album_id = at.album_id
                    WHERE at.track_id = t.track_id AND lower(al.album_title) LIKE ?
                )
            )
            """
        )
        params.extend([like, like, like])

    where_sql = " AND ".join(where_clauses)
    total = int(
        con.execute(
            f"""
            SELECT COUNT(*)
            FROM tracks t
            LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
            LEFT JOIN track_audio_features taf ON taf.track_id = t.track_id
            WHERE {where_sql};
            """,
            params,
        ).fetchone()[0]
    )

    safe_limit = max(1, min(300, int(limit)))
    safe_offset = max(0, int(offset))
    order_sql = _TRACK_SORT_ORDER_BY.get(sort, _TRACK_SORT_ORDER_BY["title"])

    rows = con.execute(
        f"""
        {_TRACK_SELECT_PREFIX}
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT ? OFFSET ?;
        """,
        [*params, safe_limit, safe_offset],
    ).fetchall()

    items = _hydrate_tracks(con, rows, active_eq=active_eq, prefer_tier=prefer_tier)
    return {
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(items)) < total,
        "items": items,
    }


def get_library_facets(
    con: sqlite3.Connection,
    *,
    playable_only: bool = True,
) -> dict[str, Any]:
    """Devuelve facetas ordenadas desde SQLite (artistas, álbumes, Camelot y rango BPM)."""
    artists_where = (
        "WHERE EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = ta.track_id AND af.is_available = 1)"
        if playable_only
        else ""
    )
    artist_rows = con.execute(
        f"""
        SELECT DISTINCT ar.canonical_name
        FROM track_artists ta
        JOIN artists ar ON ar.artist_id = ta.artist_id
        {artists_where}
        ORDER BY lower(ar.canonical_name) ASC, ar.canonical_name ASC;
        """
    ).fetchall()

    if playable_only:
        album_rows = con.execute(
            """
            WITH local_track_albums AS (
                SELECT DISTINCT af.album_id, af.track_id
                FROM audio_files af
                WHERE af.is_available = 1 AND af.album_id IS NOT NULL
                UNION
                SELECT at1.album_id, at1.track_id
                FROM album_tracks at1
                WHERE EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = at1.track_id AND af.is_available = 1)
                  AND NOT EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = at1.track_id AND af.is_available = 1 AND af.album_id IS NOT NULL)
                  AND at1.album_id = (
                      SELECT at2.album_id
                      FROM album_tracks at2
                      JOIN albums al2 ON al2.album_id = at2.album_id
                      WHERE at2.track_id = at1.track_id
                      ORDER BY CASE WHEN al2.cover_hash IS NOT NULL THEN 0 ELSE 1 END ASC,
                               CASE al2.album_type WHEN 'album' THEN 1 WHEN 'ep' THEN 2 WHEN 'single' THEN 3 ELSE 4 END ASC,
                               COALESCE(al2.release_year, 9999) ASC,
                               al2.album_id ASC
                      LIMIT 1
                  )
            )
            SELECT DISTINCT al.album_title
            FROM local_track_albums lta
            JOIN albums al ON al.album_id = lta.album_id
            ORDER BY lower(al.album_title) ASC, al.album_title ASC;
            """
        ).fetchall()
    else:
        album_rows = con.execute(
            """
            SELECT DISTINCT al.album_title
            FROM album_tracks at
            JOIN albums al ON al.album_id = at.album_id
            ORDER BY lower(al.album_title) ASC, al.album_title ASC;
            """
        ).fetchall()

    features_where = (
        "WHERE EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = taf.track_id AND af.is_available = 1)"
        if playable_only
        else ""
    )
    camelot_rows = con.execute(
        f"""
        SELECT DISTINCT taf.camelot_code
        FROM track_audio_features taf
        JOIN camelot_keys ck ON ck.camelot_code = taf.camelot_code
        {features_where}
        ORDER BY ck.wheel_number ASC, ck.wheel_letter ASC;
        """
    ).fetchall()

    bpm_cond = "taf.bpm IS NOT NULL"
    if playable_only:
        bpm_cond += " AND EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = taf.track_id AND af.is_available = 1)"
    bpm_row = con.execute(
        f"""
        SELECT MIN(taf.bpm) AS min_bpm, MAX(taf.bpm) AS max_bpm
        FROM track_audio_features taf
        WHERE {bpm_cond};
        """
    ).fetchone()

    min_bpm = bpm_row["min_bpm"] if bpm_row is not None else None
    max_bpm = bpm_row["max_bpm"] if bpm_row is not None else None

    genres_where = (
        "WHERE EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = tg.track_id AND af.is_available = 1)"
        if playable_only
        else ""
    )
    genre_rows = con.execute(
        f"""
        SELECT DISTINCT g.genre_name
        FROM track_genres tg
        JOIN genres g ON g.genre_id = tg.genre_id
        {genres_where}
        ORDER BY lower(g.genre_name) ASC, g.genre_name ASC;
        """
    ).fetchall()

    return {
        "artists": [str(r["canonical_name"]) for r in artist_rows],
        "albums": [str(r["album_title"]) for r in album_rows],
        "camelot_keys": [str(r["camelot_code"]) for r in camelot_rows],
        "genres": [str(r["genre_name"]) for r in genre_rows],
        "bpm_range": {
            "min": round(float(min_bpm), 1) if min_bpm is not None else None,
            "max": round(float(max_bpm), 1) if max_bpm is not None else None,
        },
    }


def update_track_stats_policy(
    con: sqlite3.Connection,
    track_id: int,
    *,
    exclude_from_wrapped: bool,
) -> dict[str, Any] | None:
    """Marca o desmarca una pista concreta como excluida de estadísticas (Estudio/Piano)."""
    row = con.execute(
        """
        SELECT t.track_id, t.canonical_title, mg.is_study_background
        FROM tracks t
        LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
        WHERE t.track_id = ?
        LIMIT 1;
        """,
        (track_id,),
    ).fetchone()
    if row is None:
        return None

    flag_int = 1 if exclude_from_wrapped else 0
    with con:
        con.execute(
            "UPDATE tracks SET exclude_from_wrapped = ? WHERE track_id = ?;",
            (flag_int, track_id),
        )

    is_study_bg = bool(int(row["is_study_background"] or 0))
    return {
        "track_id": int(row["track_id"]),
        "title": str(row["canonical_title"]),
        "exclude_from_wrapped": bool(exclude_from_wrapped),
        "exclude_from_stats": bool(exclude_from_wrapped),
        "is_study_background": is_study_bg,
        "effective_excluded_from_stats": bool(exclude_from_wrapped) or is_study_bg,
    }


def get_track_detail(
    con: sqlite3.Connection,
    track_id: int,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any] | None:
    """Devuelve el detalle completo de una pista canónica por track_id."""
    row = con.execute(
        f"""
        {_TRACK_SELECT_PREFIX}
        WHERE t.track_id = ?
        LIMIT 1;
        """,
        (track_id,),
    ).fetchone()
    if row is None:
        return None
    items = _hydrate_tracks(con, [row], active_eq=active_eq, prefer_tier=prefer_tier)
    return items[0] if items else None


def list_albums(
    con: sqlite3.Connection,
    *,
    q: str | None = None,
    macro_genre: str | None = None,
    playable_only: bool = True,
) -> dict[str, Any]:
    """Lista álbumes con conteo de pistas disponibles, fallback de portada local y paleta asociada."""
    where_clauses: list[str] = ["1 = 1"]
    params: list[Any] = []

    if playable_only:
        if macro_genre and macro_genre.strip():
            where_clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM local_track_albums lta_mg
                    JOIN tracks t_mg ON t_mg.track_id = lta_mg.track_id
                    WHERE lta_mg.album_id = al.album_id AND t_mg.macro_genre_slug = ?
                )
                """
            )
            params.append(macro_genre.strip())
        if q and q.strip():
            like = f"%{q.strip().lower()}%"
            where_clauses.append(
                "(lower(al.album_title) LIKE ? OR lower(COALESCE(ar.canonical_name, '')) LIKE ?)"
            )
            params.extend([like, like])

        where_sql = " AND ".join(where_clauses)
        rows = con.execute(
            f"""
            WITH local_track_albums AS (
                SELECT DISTINCT af.album_id, af.track_id
                FROM audio_files af
                WHERE af.is_available = 1 AND af.album_id IS NOT NULL
                UNION
                SELECT at1.album_id, at1.track_id
                FROM album_tracks at1
                WHERE EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = at1.track_id AND af.is_available = 1)
                  AND NOT EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = at1.track_id AND af.is_available = 1 AND af.album_id IS NOT NULL)
                  AND at1.album_id = (
                      SELECT at2.album_id
                      FROM album_tracks at2
                      JOIN albums al2 ON al2.album_id = at2.album_id
                      WHERE at2.track_id = at1.track_id
                      ORDER BY CASE WHEN al2.cover_hash IS NOT NULL THEN 0 ELSE 1 END ASC,
                               CASE al2.album_type WHEN 'album' THEN 1 WHEN 'ep' THEN 2 WHEN 'single' THEN 3 ELSE 4 END ASC,
                               COALESCE(al2.release_year, 9999) ASC,
                               al2.album_id ASC
                      LIMIT 1
                  )
            ),
            album_base AS (
                SELECT
                    al.album_id,
                    al.album_title,
                    al.album_type,
                    al.release_year,
                    ar.canonical_name AS primary_artist,
                    COALESCE(
                        al.cover_hash,
                        (
                            SELECT t2.cover_hash
                            FROM local_track_albums lta2
                            JOIN tracks t2 ON t2.track_id = lta2.track_id
                            LEFT JOIN album_tracks at2 ON at2.album_id = lta2.album_id AND at2.track_id = lta2.track_id
                            WHERE lta2.album_id = al.album_id
                              AND t2.cover_hash IS NOT NULL
                            ORDER BY COALESCE(at2.disc_number, 1) ASC,
                                     COALESCE(at2.track_number, 9999) ASC,
                                     t2.track_id ASC
                            LIMIT 1
                        )
                    ) AS cover_hash,
                    MAX(
                        COUNT(DISTINCT lta.track_id),
                        COALESCE((SELECT COUNT(DISTINCT at_all.track_id) FROM album_tracks at_all WHERE at_all.album_id = al.album_id), 0)
                    ) AS track_count,
                    COUNT(DISTINCT lta.track_id) AS playable_track_count
                FROM albums al
                JOIN local_track_albums lta ON lta.album_id = al.album_id
                LEFT JOIN artists ar ON ar.artist_id = al.primary_artist_id
                WHERE {where_sql}
                GROUP BY al.album_id
            )
            SELECT
                ab.album_id, ab.album_title, ab.album_type, ab.release_year,
                ab.primary_artist, ab.cover_hash, ab.track_count, ab.playable_track_count,
                ca.dominant_hex, ca.accent_hex, ca.bg_dark_hex, ca.text_contrast_hex
            FROM album_base ab
            LEFT JOIN cover_artworks ca ON ca.cover_hash = ab.cover_hash
            ORDER BY lower(ab.album_title) ASC, ab.album_id ASC;
            """,
            params,
        ).fetchall()
    else:
        if macro_genre and macro_genre.strip():
            where_clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM album_tracks at
                    JOIN tracks t ON t.track_id = at.track_id
                    WHERE at.album_id = al.album_id AND t.macro_genre_slug = ?
                )
                """
            )
            params.append(macro_genre.strip())
        if q and q.strip():
            like = f"%{q.strip().lower()}%"
            where_clauses.append(
                "(lower(al.album_title) LIKE ? OR lower(COALESCE(ar.canonical_name, '')) LIKE ?)"
            )
            params.extend([like, like])

        where_sql = " AND ".join(where_clauses)
        rows = con.execute(
            f"""
            WITH album_base AS (
                SELECT
                    al.album_id,
                    al.album_title,
                    al.album_type,
                    al.release_year,
                    ar.canonical_name AS primary_artist,
                    COALESCE(
                        al.cover_hash,
                        (
                            SELECT t2.cover_hash
                            FROM album_tracks at2
                            JOIN tracks t2 ON t2.track_id = at2.track_id
                            JOIN audio_files af2 ON af2.track_id = t2.track_id AND af2.is_available = 1
                            WHERE at2.album_id = al.album_id AND t2.cover_hash IS NOT NULL
                            ORDER BY at2.disc_number ASC, at2.track_number ASC, t2.track_id ASC
                            LIMIT 1
                        ),
                        (
                            SELECT t3.cover_hash
                            FROM album_tracks at3
                            JOIN tracks t3 ON t3.track_id = at3.track_id
                            WHERE at3.album_id = al.album_id AND t3.cover_hash IS NOT NULL
                            ORDER BY at3.disc_number ASC, at3.track_number ASC, t3.track_id ASC
                            LIMIT 1
                        )
                    ) AS cover_hash,
                    COUNT(DISTINCT at.track_id) AS track_count,
                    COUNT(DISTINCT CASE WHEN af.is_available = 1 THEN at.track_id END) AS playable_track_count
                FROM albums al
                LEFT JOIN artists ar ON ar.artist_id = al.primary_artist_id
                LEFT JOIN album_tracks at ON at.album_id = al.album_id
                LEFT JOIN audio_files af ON af.track_id = at.track_id
                WHERE {where_sql}
                GROUP BY al.album_id
            )
            SELECT
                ab.album_id, ab.album_title, ab.album_type, ab.release_year,
                ab.primary_artist, ab.cover_hash, ab.track_count, ab.playable_track_count,
                ca.dominant_hex, ca.accent_hex, ca.bg_dark_hex, ca.text_contrast_hex
            FROM album_base ab
            LEFT JOIN cover_artworks ca ON ca.cover_hash = ab.cover_hash
            ORDER BY lower(ab.album_title) ASC, ab.album_id ASC;
            """,
            params,
        ).fetchall()

    items = []
    for r in rows:
        palette = _build_palette(r)
        items.append(
            {
                "album_id": int(r["album_id"]),
                "album_title": str(r["album_title"]),
                "album_type": str(r["album_type"]),
                "release_year": int(r["release_year"]) if r["release_year"] is not None else None,
                "primary_artist": str(r["primary_artist"] or "Unknown Artist"),
                "track_count": int(r["track_count"]),
                "playable_track_count": int(r["playable_track_count"]),
                "cover_hash": palette["cover_hash"],
                "cover_url": palette["url"],
                "palette": palette,
            }
        )
    return {"total": len(items), "items": items}


def list_macro_genres(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Lista macro-géneros canónicos con conteos de pistas totales y reproducibles."""
    rows = con.execute(
        """
        SELECT
            mg.macro_genre_slug,
            mg.display_name,
            mg.is_study_background,
            mg.sort_order,
            COUNT(DISTINCT t.track_id) AS track_count,
            COUNT(DISTINCT CASE WHEN af.is_available = 1 THEN t.track_id END) AS playable_track_count
        FROM macro_genres mg
        LEFT JOIN tracks t ON t.macro_genre_slug = mg.macro_genre_slug
        LEFT JOIN audio_files af ON af.track_id = t.track_id
        GROUP BY mg.macro_genre_slug
        ORDER BY mg.sort_order ASC, mg.macro_genre_slug ASC;
        """
    ).fetchall()
    return [
        {
            "macro_genre_slug": str(r["macro_genre_slug"]),
            "display_name": str(r["display_name"]),
            "is_study_background": bool(int(r["is_study_background"])),
            "sort_order": int(r["sort_order"]),
            "track_count": int(r["track_count"]),
            "playable_track_count": int(r["playable_track_count"]),
        }
        for r in rows
    ]


def get_audio_file_record(con: sqlite3.Connection, audio_file_id: int) -> dict[str, Any] | None:
    """Obtiene los metadatos técnicos de un archivo de audio por audio_file_id."""
    row = con.execute(
        """
        SELECT audio_file_id, track_id, album_id, storage_tier, relative_posix_path,
               file_size_bytes, codec, bitrate_kbps, sample_rate_hz, bit_depth,
               channels, duration_ms, r128_track_gain_db, replaygain_track_gain_db,
               replaygain_track_peak, normalized_gain_db, lufs_integrated, peak_db,
               loudness_method, lrc_rel_posix_path, is_available
        FROM audio_files
        WHERE audio_file_id = ?
        LIMIT 1;
        """,
        (audio_file_id,),
    ).fetchone()
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def get_track_lyrics(
    con: sqlite3.Connection,
    track_id: int,
    *,
    media_root: Path,
) -> dict[str, Any] | None:
    """Obtiene y parsea el .lrc asociado en disco o desde track_lyrics en SQLite."""
    exists = con.execute(
        "SELECT track_id, canonical_title FROM tracks WHERE track_id = ? LIMIT 1;",
        (track_id,),
    ).fetchone()
    if exists is None:
        return None

    lrc_rows = con.execute(
        """
        SELECT lrc_rel_posix_path
        FROM audio_files
        WHERE track_id = ? AND is_available = 1 AND lrc_rel_posix_path IS NOT NULL
        ORDER BY CASE storage_tier WHEN 'flac_archive' THEN 0 ELSE 1 END ASC, audio_file_id ASC;
        """,
        (track_id,),
    ).fetchall()

    parsed: ParsedLyrics | None = None
    for lrc_row in lrc_rows:
        rel_lrc = str(lrc_row["lrc_rel_posix_path"])
        try:
            safe_lrc = resolve_safe_subpath(
                media_root,
                rel_lrc,
                allow_nested=True,
                allowed_extensions=_LRC_EXTENSIONS,
            )
        except PathTraversalError:
            continue
        if safe_lrc.is_file():
            raw_text = safe_lrc.read_text(encoding="utf-8", errors="replace")
            parsed = parse_lrc_text(raw_text, source="local_lrc_file")
            break

    if parsed is None:
        db_lyr = con.execute(
            """
            SELECT is_synced_lrc, plain_lyrics, raw_lrc_text, lyrics_source
            FROM track_lyrics
            WHERE track_id = ?
            ORDER BY is_synced_lrc DESC, updated_at_utc DESC
            LIMIT 1;
            """,
            (track_id,),
        ).fetchone()
        if db_lyr is not None:
            raw_lrc = db_lyr["raw_lrc_text"]
            plain_col = db_lyr["plain_lyrics"]
            src = str(db_lyr["lyrics_source"])
            if raw_lrc and str(raw_lrc).strip():
                parsed = parse_lrc_text(str(raw_lrc), source=src)
            elif plain_col and str(plain_col).strip():
                # Detecta automáticamente LRC incrustado incluso si aún reside en plain_lyrics
                parsed = parse_lrc_text(str(plain_col), source=src)

    if parsed is None:
        parsed = ParsedLyrics(
            has_lrc=False,
            is_synced=False,
            source="none",
            metadata={},
            lines=[],
            plain_lyrics=None,
        )

    payload = parsed.to_dict()
    payload["track_id"] = track_id
    payload["track_title"] = str(exists["canonical_title"])
    return payload


def _resolve_default_device_meta(telemetry_source: str) -> tuple[str, str, str, str]:
    if telemetry_source == "djuta_pwa":
        return ("djuta-web-pwa", "DJUTA.FM Móvil/PWA", "web_pwa", "mobile")
    plat = "linux" if sys.platform.startswith("linux") else ("windows" if sys.platform.startswith("win") else "other")
    return ("djuta-web-pc", "DJUTA.FM Web PC", plat, "laptop")


def record_play_event(
    con: sqlite3.Connection,
    *,
    payload: dict[str, Any],
    default_tz_offset_min: int,
) -> dict[str, Any]:
    """Registra una reproducción en play_events garantizando idempotencia por dedup_signature."""
    track_id = int(payload["track_id"])
    track_row = con.execute(
        """
        SELECT
            t.track_id,
            t.canonical_title,
            t.duration_ms_canonical,
            t.exclude_from_wrapped,
            mg.is_study_background,
            (
                SELECT ar.canonical_name
                FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC
                LIMIT 1
            ) AS artist_name,
            (
                SELECT al.album_title
                FROM album_tracks at
                JOIN albums al ON al.album_id = at.album_id
                WHERE at.track_id = t.track_id
                ORDER BY at.album_id ASC
                LIMIT 1
            ) AS album_title
        FROM tracks t
        LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
        WHERE t.track_id = ?
        LIMIT 1;
        """,
        (track_id,),
    ).fetchone()
    if track_row is None:
        raise LookupError(f"Track no encontrado: track_id={track_id}")

    audio_file_id = payload.get("audio_file_id")
    folder_prefix = ""
    af_duration_ms = None
    if audio_file_id is not None:
        af_row = con.execute(
            """
            SELECT audio_file_id, track_id, relative_posix_path, duration_ms
            FROM audio_files
            WHERE audio_file_id = ?
            LIMIT 1;
            """,
            (int(audio_file_id),),
        ).fetchone()
        if af_row is None:
            raise LookupError(f"audio_file_id no encontrado: {audio_file_id}")
        if int(af_row["track_id"]) != track_id:
            raise ValueError("audio_file_id no pertenece al track_id indicado.")
        folder_prefix = str(af_row["relative_posix_path"])
        af_duration_ms = int(af_row["duration_ms"])

    telemetry_source = str(payload.get("telemetry_source") or "djuta_pc")
    played_at_utc = _normalize_utc_iso(payload.get("played_at_utc"))
    ms_played = max(0, int(payload["ms_played"]))

    tz_raw = payload.get("local_tz_offset_min")
    local_tz_offset_min = int(tz_raw) if tz_raw is not None else int(default_tz_offset_min)
    local_tz_offset_min = max(-720, min(840, local_tz_offset_min))

    snap_raw = payload.get("track_duration_ms_snapshot")
    duration_snap = int(snap_raw) if (snap_raw is not None and int(snap_raw) > 0) else (
        af_duration_ms or (int(track_row["duration_ms_canonical"]) if track_row["duration_ms_canonical"] else None)
    )

    requested_mode = payload.get("listening_mode")
    if requested_mode is not None:
        listening_mode = str(requested_mode)
    else:
        listening_mode = evaluate_listening_mode(
            con,
            artist_name=str(track_row["artist_name"] or ""),
            album_title=str(track_row["album_title"] or ""),
            track_title=str(track_row["canonical_title"] or ""),
            folder_prefix=folder_prefix,
        )
        if listening_mode == "normal" and int(track_row["is_study_background"] or 0) == 1:
            listening_mode = "study_bg"

    default_slug, default_name, default_platform, default_kind = _resolve_default_device_meta(telemetry_source)
    device_slug = str(payload.get("device_slug") or default_slug).strip() or default_slug
    device_name = str(payload.get("device_name") or default_name).strip() or default_name

    dedup_signature = compute_event_dedup_signature(
        played_at_utc=played_at_utc,
        track_id=track_id,
        ms_played=ms_played,
        telemetry_source=telemetry_source,
    )

    is_skipped = 1 if payload.get("is_skipped") else 0
    is_shuffle = 1 if payload.get("is_shuffle") else 0
    is_offline = 1 if payload.get("is_offline", True) else 0
    reason_start = payload.get("reason_start")
    reason_end = payload.get("reason_end")

    wrapped_override: int | None
    if payload.get("wrapped_override") is not None:
        wrapped_override = 1 if int(payload["wrapped_override"]) == 1 else 0
    elif payload.get("exclude_from_stats") is True:
        wrapped_override = 0
    else:
        wrapped_override = None

    with con:
        device_id = get_or_create_device(
            con,
            device_slug=device_slug,
            device_name=device_name,
            platform=default_platform,
            device_kind=default_kind,
        )
        cur = con.execute(
            """
            INSERT OR IGNORE INTO play_events (
                track_id, audio_file_id, device_id, playlist_id, import_batch_id,
                played_at_utc, local_tz_offset_min, ms_played, track_duration_ms_snapshot,
                listening_mode, telemetry_source, reason_start, reason_end,
                is_skipped, is_shuffle, is_offline, wrapped_override, dedup_signature
            )
            VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                track_id,
                int(audio_file_id) if audio_file_id is not None else None,
                device_id,
                played_at_utc,
                local_tz_offset_min,
                ms_played,
                duration_snap,
                listening_mode,
                telemetry_source,
                reason_start,
                reason_end,
                is_skipped,
                is_shuffle,
                is_offline,
                wrapped_override,
                dedup_signature,
            ),
        )
        inserted = cur.rowcount == 1
        if inserted:
            event_id = int(cur.lastrowid)
        else:
            existing = con.execute(
                "SELECT event_id, listening_mode, wrapped_override FROM play_events WHERE dedup_signature = ? LIMIT 1;",
                (dedup_signature,),
            ).fetchone()
            event_id = int(existing["event_id"])
            listening_mode = str(existing["listening_mode"])
            wrapped_override = (
                int(existing["wrapped_override"])
                if existing["wrapped_override"] is not None
                else None
            )

    enriched = con.execute(
        "SELECT include_in_wrapped FROM v_play_events_enriched WHERE event_id = ? LIMIT 1;",
        (event_id,),
    ).fetchone()
    include_in_wrapped = (
        bool(int(enriched["include_in_wrapped"]))
        if enriched is not None
        else (listening_mode == "normal" and int(track_row["exclude_from_wrapped"] or 0) == 0)
    )

    return {
        "inserted": inserted,
        "deduplicated": not inserted,
        "event_id": event_id,
        "dedup_signature": dedup_signature,
        "played_at_utc": played_at_utc,
        "listening_mode": listening_mode,
        "wrapped_override": wrapped_override,
        "include_in_wrapped": include_in_wrapped,
        "excluded_from_stats": not include_in_wrapped,
    }


def list_recent_play_events(con: sqlite3.Connection, *, limit: int = 20) -> list[dict[str, Any]]:
    """Lista las últimas reproducciones enriquecidas desde v_play_events_enriched."""
    safe_limit = max(1, min(200, int(limit)))
    rows = con.execute(
        """
        SELECT event_id, track_id, track_title, primary_artist_name,
               played_at_utc, played_at_local, ms_played, listening_mode,
               telemetry_source, is_skipped, include_in_wrapped
        FROM v_play_events_enriched
        ORDER BY played_at_utc DESC, event_id DESC
        LIMIT ?;
        """,
        (safe_limit,),
    ).fetchall()
    return [
        {
            "event_id": int(r["event_id"]),
            "track_id": int(r["track_id"]),
            "track_title": str(r["track_title"]),
            "primary_artist": str(r["primary_artist_name"]),
            "played_at_utc": str(r["played_at_utc"]),
            "played_at_local": str(r["played_at_local"]),
            "ms_played": int(r["ms_played"]),
            "listening_mode": str(r["listening_mode"]),
            "telemetry_source": str(r["telemetry_source"]),
            "is_skipped": bool(int(r["is_skipped"])),
            "include_in_wrapped": bool(int(r["include_in_wrapped"])),
        }
        for r in rows
    ]


_BASE_GENRE_SLUGS: frozenset[str] = frozenset(slug for slug, _, _ in BASE_GENRES)


def list_genres(con: sqlite3.Connection) -> dict[str, Any]:
    """Lista géneros 3NF con conteos reales de pistas y pistas Sin género."""
    existing_slugs = {
        str(r[0]) for r in con.execute("SELECT genre_slug FROM genres;").fetchall()
    }
    if not _BASE_GENRE_SLUGS.issubset(existing_slugs):
        with con:
            ensure_base_genres_seeded(con)

    rows = con.execute(
        """
        SELECT
            g.genre_id,
            g.genre_slug,
            g.genre_name,
            g.macro_genre_slug,
            COUNT(DISTINCT tg.track_id) AS track_count,
            COUNT(
                DISTINCT CASE
                    WHEN EXISTS (
                        SELECT 1 FROM audio_files af
                        WHERE af.track_id = tg.track_id AND af.is_available = 1
                    ) THEN tg.track_id
                END
            ) AS playable_track_count
        FROM genres g
        LEFT JOIN track_genres tg ON tg.genre_id = g.genre_id
        GROUP BY g.genre_id
        ORDER BY playable_track_count DESC, lower(g.genre_name) ASC, g.genre_id ASC;
        """
    ).fetchall()

    untagged_playable_count = int(
        con.execute(
            f"""
            SELECT COUNT(DISTINCT t.track_id)
            FROM tracks t
            WHERE {active_local_track_sql('t')}
              AND NOT EXISTS (
                SELECT 1 FROM track_genres tg
                WHERE tg.track_id = t.track_id
            );
            """
        ).fetchone()[0]
    )

    playable_tracks_count = int(
        con.execute(
            f"""
            SELECT COUNT(DISTINCT t.track_id)
            FROM tracks t
            WHERE {active_local_track_sql('t')};
            """
        ).fetchone()[0]
    )

    unknown_language_playable_count = int(
        con.execute(
            f"""
            SELECT COUNT(DISTINCT t.track_id)
            FROM tracks t
            WHERE {active_local_track_sql('t')}
              AND COALESCE(t.language, 'unknown') = 'unknown';
            """
        ).fetchone()[0]
    )

    favorites_playable_count = int(
        con.execute(
            """
            SELECT COUNT(DISTINCT lt.track_id)
            FROM liked_tracks lt
            WHERE EXISTS (
                SELECT 1 FROM audio_files af
                WHERE af.track_id = lt.track_id AND af.is_available = 1
            );
            """
        ).fetchone()[0]
    )

    return {
        "items": [
            {
                "genre_id": int(r["genre_id"]),
                "genre_slug": str(r["genre_slug"]),
                "genre_name": str(r["genre_name"]),
                "macro_genre_slug": r["macro_genre_slug"],
                "track_count": int(r["track_count"]),
                "playable_track_count": int(r["playable_track_count"]),
            }
            for r in rows
        ],
        "playable_tracks_count": playable_tracks_count,
        "untagged_playable_count": untagged_playable_count,
        "unknown_language_playable_count": unknown_language_playable_count,
        "favorites_playable_count": favorites_playable_count,
    }


def create_genre(
    con: sqlite3.Connection,
    name: str,
    *,
    force_literal: bool = False,
) -> dict[str, Any]:
    """Crea un género literal o avisa ante duplicado exacto / sinónimo conocido."""
    literal_name = sanitize_manual_genre_name(name)
    norm_input = normalize_genre_text(literal_name)
    slug = slugify_genre(literal_name)

    all_rows = con.execute(
        """
        SELECT genre_id, genre_slug, genre_name, macro_genre_slug
        FROM genres
        ORDER BY genre_id ASC;
        """
    ).fetchall()
    for existing in all_rows:
        if (
            normalize_genre_text(str(existing["genre_name"])) == norm_input
            or str(existing["genre_slug"]) == slug
        ):
            return {
                "genre_id": int(existing["genre_id"]),
                "genre_slug": str(existing["genre_slug"]),
                "genre_name": str(existing["genre_name"]),
                "macro_genre_slug": existing["macro_genre_slug"],
                "created": False,
                "exact_duplicate": True,
                "needs_confirmation": False,
            }

    if not force_literal:
        synonym_target = find_genre_synonym_target(literal_name)
        if synonym_target is not None:
            syn_norm = normalize_genre_text(synonym_target)
            syn_slug = slugify_genre(synonym_target)
            suggested_row = next(
                (
                    row
                    for row in all_rows
                    if normalize_genre_text(str(row["genre_name"])) == syn_norm
                    or str(row["genre_slug"]) == syn_slug
                ),
                None,
            )
            syn_id = int(suggested_row["genre_id"]) if suggested_row is not None else None
            syn_name = str(suggested_row["genre_name"]) if suggested_row is not None else synonym_target
            syn_slug_out = str(suggested_row["genre_slug"]) if suggested_row is not None else syn_slug
            syn_macro = (
                suggested_row["macro_genre_slug"]
                if suggested_row is not None
                else _match_text_to_macro_genre(syn_norm)
            )
            return {
                "genre_id": syn_id,
                "genre_slug": syn_slug_out,
                "genre_name": syn_name,
                "macro_genre_slug": syn_macro,
                "created": False,
                "exact_duplicate": False,
                "needs_confirmation": True,
                "requested_name": literal_name,
                "suggested_genre_name": syn_name,
                "suggested_genre_id": syn_id,
                "warning": (
                    f'"{literal_name}" suele agruparse en "{syn_name}". '
                    f'¿Crear "{literal_name}" de todas formas?'
                ),
            }

    inferred_macro = _match_text_to_macro_genre(norm_input)
    with con:
        cur = con.execute(
            """
            INSERT INTO genres (genre_slug, genre_name, macro_genre_slug)
            VALUES (?, ?, ?);
            """,
            (slug, literal_name, inferred_macro),
        )
        genre_id = int(cur.lastrowid)

    return {
        "genre_id": genre_id,
        "genre_slug": slug,
        "genre_name": literal_name,
        "macro_genre_slug": inferred_macro,
        "created": True,
        "exact_duplicate": False,
        "needs_confirmation": False,
    }


def batch_update_track_genres(
    con: sqlite3.Connection,
    *,
    track_ids: list[int],
    add_genre_ids: list[int] | None = None,
    remove_genre_ids: list[int] | None = None,
    add_genre_names: list[str] | None = None,
    remove_genre_names: list[str] | None = None,
) -> dict[str, Any]:
    """Asigna o retira múltiples géneros a la vez sobre un lote de pistas en 3FN."""
    unique_tids = sorted({int(t) for t in track_ids if int(t) > 0})
    if not unique_tids:
        raise ValueError("Debes seleccionar al menos una pista válida.")

    placeholders = ",".join("?" for _ in unique_tids)
    existing_tids = {
        int(r[0])
        for r in con.execute(
            f"SELECT track_id FROM tracks WHERE track_id IN ({placeholders});",
            unique_tids,
        ).fetchall()
    }
    missing = [tid for tid in unique_tids if tid not in existing_tids]
    if missing:
        raise LookupError(f"Pistas no encontradas: {missing}")

    resolved_add_ids: set[int] = {int(g) for g in (add_genre_ids or []) if int(g) > 0}
    resolved_remove_ids: set[int] = {int(g) for g in (remove_genre_ids or []) if int(g) > 0}

    for g_name in add_genre_names or []:
        if str(g_name).strip():
            created = create_genre(con, str(g_name), force_literal=True)
            resolved_add_ids.add(int(created["genre_id"]))

    for g_name in remove_genre_names or []:
        cleaned = str(g_name).strip()
        if not cleaned:
            continue
        slug = slugify_genre(cleaned)
        row = con.execute(
            "SELECT genre_id FROM genres WHERE genre_slug = ? OR lower(genre_name) = lower(?) LIMIT 1;",
            (slug, cleaned),
        ).fetchone()
        if row is not None:
            resolved_remove_ids.add(int(row["genre_id"]))

    if resolved_add_ids:
        add_ph = ",".join("?" for _ in resolved_add_ids)
        found_add = {
            int(r[0])
            for r in con.execute(
                f"SELECT genre_id FROM genres WHERE genre_id IN ({add_ph});",
                sorted(resolved_add_ids),
            ).fetchall()
        }
        if len(found_add) != len(resolved_add_ids):
            raise LookupError("Alguno de los géneros a añadir no existe.")

    # Snapshot previo exacto para permitir Deshacer atómico sin recargar
    prev_genre_map = _fetch_track_genre_items_map(con, unique_tids)
    previous_state = [
        {
            "track_id": tid,
            "genre_ids": [int(item["genre_id"]) for item in prev_genre_map.get(tid, [])],
        }
        for tid in unique_tids
    ]

    # Si un género está en ambos conjuntos, la eliminación explícita no choca; priorizar añadir si no se pide quitar
    effective_remove_ids = sorted(resolved_remove_ids - resolved_add_ids)
    effective_add_ids = sorted(resolved_add_ids)

    added_links = 0
    removed_links = 0

    with con:
        for tid in unique_tids:
            for gid in effective_add_ids:
                cur = con.execute(
                    "INSERT OR IGNORE INTO track_genres (track_id, genre_id) VALUES (?, ?);",
                    (tid, gid),
                )
                added_links += int(cur.rowcount)
            for gid in effective_remove_ids:
                cur = con.execute(
                    "DELETE FROM track_genres WHERE track_id = ? AND genre_id = ?;",
                    (tid, gid),
                )
                removed_links += int(cur.rowcount)

            # Sincronizar macro_genre_slug con los géneros vigentes de la pista
            rem_names = [
                str(r[0])
                for r in con.execute(
                    """
                    SELECT g.genre_name
                    FROM track_genres tg
                    JOIN genres g ON g.genre_id = tg.genre_id
                    WHERE tg.track_id = ?
                    ORDER BY g.genre_id ASC;
                    """,
                    (tid,),
                ).fetchall()
            ]
            if rem_names:
                macro = classify_macro_genre(rem_names, con=con)
                con.execute(
                    "UPDATE tracks SET macro_genre_slug = ? WHERE track_id = ?;",
                    (macro if macro != "otro" else None, tid),
                )
            else:
                con.execute(
                    "UPDATE tracks SET macro_genre_slug = NULL WHERE track_id = ?;",
                    (tid,),
                )

    updated_map = _fetch_track_genre_items_map(con, unique_tids)
    return {
        "tracks_affected": len(unique_tids),
        "added_links": added_links,
        "removed_links": removed_links,
        "previous_state": previous_state,
        "updated_tracks": [
            {
                "track_id": tid,
                "genres": [item["genre_name"] for item in updated_map.get(tid, [])],
                "genre_items": updated_map.get(tid, []),
            }
            for tid in unique_tids
        ],
    }


def set_track_favorite(
    con: sqlite3.Connection,
    track_id: int,
    *,
    is_favorite: bool | None = None,
) -> dict[str, Any] | None:
    """Marca, desmarca o alterna una pista en liked_tracks de forma persistente."""
    row = con.execute(
        """
        SELECT t.track_id, t.canonical_title, lt.liked_at_utc
        FROM tracks t
        LEFT JOIN liked_tracks lt ON lt.track_id = t.track_id
        WHERE t.track_id = ?
        LIMIT 1;
        """,
        (track_id,),
    ).fetchone()
    if row is None:
        return None

    currently_fav = row["liked_at_utc"] is not None
    target_fav = (not currently_fav) if is_favorite is None else bool(is_favorite)

    with con:
        if target_fav:
            con.execute(
                """
                INSERT INTO liked_tracks (track_id, liked_at_utc)
                VALUES (?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                ON CONFLICT(track_id) DO NOTHING;
                """,
                (track_id,),
            )
        else:
            con.execute("DELETE FROM liked_tracks WHERE track_id = ?;", (track_id,))

    after_row = con.execute(
        "SELECT liked_at_utc FROM liked_tracks WHERE track_id = ? LIMIT 1;",
        (track_id,),
    ).fetchone()
    favorites_count = int(con.execute("SELECT COUNT(*) FROM liked_tracks;").fetchone()[0])

    return {
        "track_id": int(row["track_id"]),
        "title": str(row["canonical_title"]),
        "is_favorite": after_row is not None,
        "liked_at_utc": str(after_row["liked_at_utc"]) if after_row is not None else None,
        "favorites_count": favorites_count,
    }


def list_wrapped_exclusions(con: sqlite3.Connection) -> dict[str, Any]:
    """Lista artistas y pistas excluidas del Wrapped junto con sus reproducciones omitidas."""
    artist_rows = con.execute(
        """
        WITH primary_artist AS (
            SELECT track_id, artist_id
            FROM (
                SELECT ta.track_id, ta.artist_id,
                       ROW_NUMBER() OVER (PARTITION BY ta.track_id ORDER BY ta.billing_order ASC, ta.artist_id ASC) AS rn
                FROM track_artists ta
                WHERE ta.artist_role = 'primary'
            )
            WHERE rn = 1
        )
        SELECT
            ar.artist_id,
            ar.canonical_name AS name,
            COUNT(DISTINCT pa.track_id) AS track_count,
            COUNT(pe.event_id) AS excluded_plays,
            ROUND(COALESCE(SUM(pe.ms_played), 0) / 60000.0, 1) AS excluded_minutes
        FROM artists ar
        LEFT JOIN primary_artist pa ON pa.artist_id = ar.artist_id
        LEFT JOIN play_events pe ON pe.track_id = pa.track_id
        WHERE ar.exclude_from_wrapped = 1
        GROUP BY ar.artist_id
        ORDER BY excluded_plays DESC, lower(ar.canonical_name) ASC, ar.artist_id ASC;
        """
    ).fetchall()

    track_rows = con.execute(
        """
        WITH primary_artist AS (
            SELECT track_id, artist_id
            FROM (
                SELECT ta.track_id, ta.artist_id,
                       ROW_NUMBER() OVER (PARTITION BY ta.track_id ORDER BY ta.billing_order ASC, ta.artist_id ASC) AS rn
                FROM track_artists ta
                WHERE ta.artist_role = 'primary'
            )
            WHERE rn = 1
        )
        SELECT
            t.track_id,
            t.canonical_title AS title,
            pa.artist_id,
            COALESCE(ar.canonical_name, 'Unknown Artist') AS artist,
            COUNT(pe.event_id) AS excluded_plays,
            ROUND(COALESCE(SUM(pe.ms_played), 0) / 60000.0, 1) AS excluded_minutes
        FROM tracks t
        LEFT JOIN primary_artist pa ON pa.track_id = t.track_id
        LEFT JOIN artists ar ON ar.artist_id = pa.artist_id
        LEFT JOIN play_events pe ON pe.track_id = t.track_id
        WHERE t.exclude_from_wrapped = 1
        GROUP BY t.track_id
        ORDER BY excluded_plays DESC, lower(t.canonical_title) ASC, t.track_id ASC;
        """
    ).fetchall()

    artists = [
        {
            "id": int(r["artist_id"]),
            "artist_id": int(r["artist_id"]),
            "name": str(r["name"]),
            "track_count": int(r["track_count"] or 0),
            "excluded_plays": int(r["excluded_plays"] or 0),
            "excluded_minutes": float(r["excluded_minutes"] or 0.0),
        }
        for r in artist_rows
    ]
    tracks = [
        {
            "id": int(r["track_id"]),
            "track_id": int(r["track_id"]),
            "title": str(r["title"]),
            "name": str(r["title"]),
            "artist": str(r["artist"]),
            "artist_id": int(r["artist_id"]) if r["artist_id"] is not None else None,
            "excluded_plays": int(r["excluded_plays"] or 0),
            "excluded_minutes": float(r["excluded_minutes"] or 0.0),
        }
        for r in track_rows
    ]
    return {
        "artists": artists,
        "tracks": tracks,
        "total": len(artists) + len(tracks),
    }


def set_wrapped_exclusion(
    con: sqlite3.Connection,
    *,
    item_type: str,
    item_id: int,
    excluded: bool = True,
) -> dict[str, Any]:
    """Marca o restaura un artista o pista en las exclusiones persistentes de Wrapped."""
    norm_type = str(item_type or "").strip().lower()
    if norm_type not in ("artist", "track"):
        raise ValueError("type debe ser 'artist' o 'track'.")
    target_id = int(item_id)
    if target_id <= 0:
        raise ValueError("id debe ser un entero positivo (> 0).")

    if norm_type == "artist":
        row = con.execute(
            "SELECT artist_id, canonical_name FROM artists WHERE artist_id = ? LIMIT 1;",
            (target_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"Artista no encontrado: artist_id={target_id}")
        with con:
            set_artist_excluded_by_id(con, target_id, excluded=bool(excluded))
        stats_row = con.execute(
            """
            WITH primary_artist AS (
                SELECT track_id, artist_id
                FROM (
                    SELECT ta.track_id, ta.artist_id,
                           ROW_NUMBER() OVER (PARTITION BY ta.track_id ORDER BY ta.billing_order ASC, ta.artist_id ASC) AS rn
                    FROM track_artists ta
                    WHERE ta.artist_role = 'primary'
                )
                WHERE rn = 1
            )
            SELECT
                COUNT(pe.event_id) AS plays,
                ROUND(COALESCE(SUM(pe.ms_played), 0) / 60000.0, 1) AS minutes
            FROM primary_artist pa
            LEFT JOIN play_events pe ON pe.track_id = pa.track_id
            WHERE pa.artist_id = ?;
            """,
            (target_id,),
        ).fetchone()
        return {
            "status": "ok",
            "type": "artist",
            "id": target_id,
            "artist_id": target_id,
            "name": str(row["canonical_name"]),
            "excluded": bool(excluded),
            "excluded_plays": int(stats_row["plays"] or 0) if stats_row is not None else 0,
            "excluded_minutes": float(stats_row["minutes"] or 0.0) if stats_row is not None else 0.0,
        }

    row = con.execute(
        """
        SELECT
            t.track_id,
            t.canonical_title,
            (
                SELECT ar.artist_id
                FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC, ar.artist_id ASC
                LIMIT 1
            ) AS artist_id,
            COALESCE((
                SELECT ar.canonical_name
                FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC, ar.artist_id ASC
                LIMIT 1
            ), 'Unknown Artist') AS artist_name
        FROM tracks t
        WHERE t.track_id = ?
        LIMIT 1;
        """,
        (target_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"Pista no encontrada: track_id={target_id}")
    with con:
        set_track_excluded(con, target_id, excluded=bool(excluded))
    stats_row = con.execute(
        """
        SELECT
            COUNT(event_id) AS plays,
            ROUND(COALESCE(SUM(ms_played), 0) / 60000.0, 1) AS minutes
        FROM play_events
        WHERE track_id = ?;
        """,
        (target_id,),
    ).fetchone()
    return {
        "status": "ok",
        "type": "track",
        "id": target_id,
        "track_id": target_id,
        "title": str(row["canonical_title"]),
        "name": str(row["canonical_title"]),
        "artist": str(row["artist_name"]),
        "artist_id": int(row["artist_id"]) if row["artist_id"] is not None else None,
        "excluded": bool(excluded),
        "excluded_plays": int(stats_row["plays"] or 0) if stats_row is not None else 0,
        "excluded_minutes": float(stats_row["minutes"] or 0.0) if stats_row is not None else 0.0,
    }


def get_wrapped_stats(
    con: sqlite3.Connection,
    *,
    year: str = "all",
    scope: str = "all",
) -> dict[str, Any]:
    """Calcula métricas completas para DJUTA Wrapped desde SQLite (historial + local)."""
    return compute_wrapped_stats(con, year=year, scope=scope)


def auto_tag_genres(
    con: sqlite3.Connection,
    *,
    track_ids: list[int] | None = None,
    only_untagged: bool | None = None,
    only_missing: bool | None = None,
    force: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: int | None = None,
    offset: int = 0,
    process_all_batches: bool = False,
) -> dict[str, Any]:
    """Ejecuta auto-etiquetado bajo demanda en lotes de 50 con MusicBrainz + fallback iTunes Search."""
    return auto_tag_tracks_genres(
        con,
        track_ids=track_ids,
        only_untagged=only_untagged,
        only_missing=only_missing,
        force=force,
        batch_size=batch_size,
        limit=limit,
        offset=offset,
        process_all_batches=process_all_batches,
    )


# ----------------------------------------------------------------------------
# MIX STUDIO CORE (COMPATIBILIDAD, ONDAS CACHEADAS Y TRANSICIONES GUARDADAS)
# ----------------------------------------------------------------------------


def _filter_real_genres(raw_genres: list[str] | None) -> list[str]:
    if not raw_genres:
        return []
    return [g for g in raw_genres if g and g.strip().lower() != "otro"]


def list_compatible_tracks(
    con: sqlite3.Connection,
    source_track_id: int,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
    q: str | None = None,
    genre: str | None = None,
    camelot: str | None = None,
    language: str | None = None,
    limit: int = 200,
) -> dict[str, Any] | None:
    """Lista pistas reproducibles ordenadas por compatibilidad Camelot/BPM/género con source_track_id."""
    source_track = get_track_detail(
        con,
        int(source_track_id),
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    if source_track is None:
        return None

    candidates = list_all_playable_tracks(
        con,
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )

    q_norm = q.strip().lower() if q and q.strip() else ""
    genre_norm = genre.strip().lower() if genre and genre.strip() else ""
    camelot_norm = camelot.strip().upper() if camelot and camelot.strip() else ""
    lang_norm = try_normalize_language_code(language) or ""

    evaluated: list[tuple[Any, dict[str, Any]]] = []
    for cand in candidates:
        if int(cand["track_id"]) == int(source_track_id):
            continue

        if q_norm:
            haystack = " ".join(
                [
                    str(cand.get("title") or ""),
                    str(cand.get("primary_artist") or ""),
                    str(cand.get("album_title") or ""),
                ]
            ).lower()
            if q_norm not in haystack:
                continue

        cand_genres = _filter_real_genres(cand.get("genres"))
        if genre_norm:
            if genre_norm in ("__untagged__", "untagged", "sin genero", "sin_genero"):
                if cand_genres:
                    continue
            else:
                slugs = {
                    str(item.get("genre_slug") or "").lower()
                    for item in (cand.get("genre_items") or [])
                }
                names = {g.lower() for g in cand_genres}
                if genre_norm not in slugs and genre_norm not in names:
                    continue

        cand_camelot = str((cand.get("audio_features") or {}).get("camelot_code") or "").upper()
        if camelot_norm and cand_camelot != camelot_norm:
            continue

        if lang_norm and str(cand.get("language") or "unknown").lower() != lang_norm:
            continue

        ev = evaluate_track_compatibility(source_track, cand)
        evaluated.append((ev, cand))

    evaluated.sort(
        key=lambda pair: (
            -pair[0].score,
            -pair[0].camelot_score,
            -pair[0].bpm_score,
            int(pair[1]["track_id"]),
        )
    )

    safe_limit = max(1, min(500, int(limit)))
    sliced = evaluated[:safe_limit]

    items: list[dict[str, Any]] = []
    for ev, cand in sliced:
        real_genres = _filter_real_genres(cand.get("genres"))
        items.append(
            {
                "track_id": int(cand["track_id"]),
                "track": cand,
                "score": ev.score,
                "delta_bpm": ev.delta_bpm,
                "delta_bpm_pct": ev.delta_bpm_pct,
                "tempo_relation": ev.tempo_relation,
                "recommended_rate": ev.recommended_rate,
                "camelot_score": ev.camelot_score,
                "bpm_score": ev.bpm_score,
                "genre_score": ev.genre_score,
                "harmonic_relation": ev.harmonic_relation,
                "harmonic_label": ev.harmonic_label,
                "harmonic_tier": ev.harmonic_tier,
                "reason": ev.reason,
                "genres": real_genres,
                "shared_genres": list(ev.shared_genres),
            }
        )

    return {
        "source_track_id": int(source_track_id),
        "source_track": source_track,
        "total": len(evaluated),
        "items": items,
    }


def get_cached_waveform_and_audio_info(
    con: sqlite3.Connection,
    track_id: int,
    *,
    bins: int = DEFAULT_WAVEFORM_BINS,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any] | None:
    """Consulta la caché de ondas y la ruta de audio disponible para una pista."""
    tid = int(track_id)
    exists = con.execute(
        "SELECT duration_ms_canonical FROM tracks WHERE track_id = ? LIMIT 1;",
        (tid,),
    ).fetchone()
    if exists is None:
        return None

    audio_map = _fetch_best_audio_map(con, [tid], prefer_tier=prefer_tier)
    af_row = audio_map.get(tid)
    duration_ms = (
        int(af_row["duration_ms"])
        if af_row is not None
        else (int(exists["duration_ms_canonical"]) if exists["duration_ms_canonical"] is not None else None)
    )

    wf_row = con.execute(
        "SELECT peaks_json, bins, updated_at FROM track_waveforms WHERE track_id = ? LIMIT 1;",
        (tid,),
    ).fetchone()

    cached_peaks: list[float] | None = None
    updated_at: str | None = None
    if wf_row is not None and int(wf_row["bins"]) == int(bins):
        try:
            parsed = json.loads(str(wf_row["peaks_json"]))
            if isinstance(parsed, list) and len(parsed) == int(bins):
                cached_peaks = [max(0.0, min(1.0, float(v))) for v in parsed]
                updated_at = str(wf_row["updated_at"])
        except Exception:
            cached_peaks = None

    return {
        "track_id": tid,
        "cached_peaks": cached_peaks,
        "updated_at": updated_at,
        "relative_posix_path": str(af_row["relative_posix_path"]) if af_row is not None else None,
        "duration_ms": duration_ms,
    }


def save_track_waveform(
    con: sqlite3.Connection,
    track_id: int,
    peaks: list[float],
    bins: int,
) -> str:
    """Guarda o actualiza la forma de onda normalizada en track_waveforms."""
    tid = int(track_id)
    peaks_json = json.dumps([round(max(0.0, min(1.0, float(v))), 4) for v in peaks])
    now_iso = _utc_now_iso()
    with con:
        con.execute(
            """
            INSERT INTO track_waveforms (track_id, peaks_json, bins, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(track_id) DO UPDATE SET
                peaks_json = excluded.peaks_json,
                bins = excluded.bins,
                updated_at = excluded.updated_at;
            """,
            (tid, peaks_json, int(bins), now_iso),
        )
    return now_iso


def _hydrate_tracks_by_ids(
    con: sqlite3.Connection,
    track_ids: list[int],
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[int, dict[str, Any]]:
    unique_ids = sorted({int(tid) for tid in track_ids if tid is not None})
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    rows = con.execute(
        f"""
        {_TRACK_SELECT_PREFIX}
        WHERE t.track_id IN ({placeholders});
        """,
        unique_ids,
    ).fetchall()
    hydrated = _hydrate_tracks(con, rows, active_eq=active_eq, prefer_tier=prefer_tier)
    return {int(item["track_id"]): item for item in hydrated}


def _format_saved_transition_row(
    row: sqlite3.Row,
    tracks_by_id: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    from_id = int(row["from_track_id"])
    to_id = int(row["to_track_id"])
    from_track = tracks_by_id.get(from_id)
    to_track = tracks_by_id.get(to_id)
    from_bpm = (from_track.get("audio_features") or {}).get("bpm") if from_track else None
    bars = int(row["bars"])
    crossfade_sec = bars_to_seconds(from_bpm, bars)
    vol_a_json = row["volume_curve_a_json"]
    vol_b_json = row["volume_curve_b_json"]
    voc_a_json = row["vocal_curve_a_json"]
    voc_b_json = row["vocal_curve_b_json"]
    vol_a = parse_transition_curve(vol_a_json)
    vol_b = parse_transition_curve(vol_b_json)
    voc_a = parse_transition_curve(voc_a_json)
    voc_b = parse_transition_curve(voc_b_json)
    return {
        "transition_id": int(row["transition_id"]),
        "id": int(row["transition_id"]),
        "from_track_id": from_id,
        "to_track_id": to_id,
        "out_sec": float(row["out_sec"]),
        "in_sec": float(row["in_sec"]),
        "out_point_sec": float(row["out_sec"]),
        "in_point_sec": float(row["in_sec"]),
        "bars": bars,
        "overlap_bars": bars,
        "crossfade_sec": crossfade_sec,
        "volume_curve_a_json": vol_a_json,
        "volume_curve_b_json": vol_b_json,
        "vocal_curve_a_json": voc_a_json,
        "vocal_curve_b_json": voc_b_json,
        "volume_curve_a": vol_a,
        "volume_curve_b": vol_b,
        "vocal_curve_a": voc_a,
        "vocal_curve_b": voc_b,
        "deck_a_curve_json": vol_a_json,
        "deck_b_curve_json": vol_b_json,
        "deck_a_curve": vol_a,
        "deck_b_curve": vol_b,
        "bass_swap": bool(int(row["bass_swap"])),
        "updated_at": str(row["updated_at"]),
        "from_track": from_track,
        "to_track": to_track,
    }


def _format_mix_transition_row(
    row: sqlite3.Row,
    tracks_by_id: dict[int, dict[str, Any]],
    *,
    saved_transition_id: int | None = None,
) -> dict[str, Any]:
    from_id = int(row["from_track_id"])
    to_id = int(row["to_track_id"])
    row_keys = set(row.keys())
    overlap_bars = int(row["overlap_bars"]) if "overlap_bars" in row_keys and row["overlap_bars"] is not None else 4
    transition_preset = (
        str(row["transition_preset"])
        if "transition_preset" in row_keys and row["transition_preset"]
        else "equal_power"
    )
    deck_a_json = row["deck_a_curve_json"] if "deck_a_curve_json" in row_keys else None
    deck_b_json = row["deck_b_curve_json"] if "deck_b_curve_json" in row_keys else None
    vocal_a_json = row["vocal_curve_a_json"] if "vocal_curve_a_json" in row_keys else None
    vocal_b_json = row["vocal_curve_b_json"] if "vocal_curve_b_json" in row_keys else None
    vol_a = parse_transition_curve(deck_a_json)
    vol_b = parse_transition_curve(deck_b_json)
    voc_a = parse_transition_curve(vocal_a_json)
    voc_b = parse_transition_curve(vocal_b_json)
    out_sec = float(row["out_point_sec"])
    in_sec = float(row["in_point_sec"])
    row_id = int(row["id"])
    return {
        "id": row_id,
        "transition_id": saved_transition_id if saved_transition_id is not None else row_id,
        "saved_transition_id": saved_transition_id,
        "from_track_id": from_id,
        "to_track_id": to_id,
        "out_point_sec": out_sec,
        "in_point_sec": in_sec,
        "out_sec": out_sec,
        "in_sec": in_sec,
        "crossfade_sec": float(row["crossfade_sec"]),
        "curve_type": str(row["curve_type"]),
        "overlap_bars": overlap_bars,
        "bars": overlap_bars,
        "transition_preset": transition_preset,
        "deck_a_curve_json": deck_a_json,
        "deck_b_curve_json": deck_b_json,
        "volume_curve_a_json": deck_a_json,
        "volume_curve_b_json": deck_b_json,
        "vocal_curve_a_json": vocal_a_json,
        "vocal_curve_b_json": vocal_b_json,
        "deck_a_curve": vol_a,
        "deck_b_curve": vol_b,
        "volume_curve_a": vol_a,
        "volume_curve_b": vol_b,
        "vocal_curve_a": voc_a,
        "vocal_curve_b": voc_b,
        "bass_swap": bool(int(row["bass_swap"])),
        "bpm_sync": bool(int(row["bpm_sync"])),
        "compatibility_score": float(row["compatibility_score"]) if row["compatibility_score"] is not None else None,
        "notes": row["notes"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "from_track": tracks_by_id.get(from_id),
        "to_track": tracks_by_id.get(to_id),
    }


def upsert_saved_transition(
    con: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any]:
    """Crea o actualiza la transición guardada para from_track_id en saved_transitions (STRICT)."""
    from_id = int(payload["from_track_id"])
    to_id = int(payload["to_track_id"])

    tracks_by_id = _hydrate_tracks_by_ids(
        con,
        [from_id, to_id],
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    if tracks_by_id.get(from_id) is None:
        raise LookupError(f"Pista origen no encontrada: track_id={from_id}")
    if tracks_by_id.get(to_id) is None:
        raise LookupError(f"Pista destino no encontrada: track_id={to_id}")

    raw_bars = payload.get("bars") if payload.get("bars") is not None else payload.get("overlap_bars")
    bars = 4 if raw_bars is None else int(raw_bars)
    if isinstance(raw_bars, bool) or bars not in VALID_OVERLAP_BARS:
        raise ValueError(f"bars inválido: {raw_bars}. Valores permitidos: 0, 2, 4, 8.")

    raw_out = payload.get("out_sec") if payload.get("out_sec") is not None else payload.get("out_point_sec", 0.0)
    raw_in = payload.get("in_sec") if payload.get("in_sec") is not None else payload.get("in_point_sec", 0.0)
    out_sec = max(0.0, float(raw_out or 0.0))
    in_sec = max(0.0, float(raw_in or 0.0))

    vol_a_json = serialize_transition_curve(
        payload.get("volume_curve_a_json")
        if payload.get("volume_curve_a_json") is not None
        else payload.get("deck_a_curve_json")
    )
    vol_b_json = serialize_transition_curve(
        payload.get("volume_curve_b_json")
        if payload.get("volume_curve_b_json") is not None
        else payload.get("deck_b_curve_json")
    )
    voc_a_json = serialize_transition_curve(payload.get("vocal_curve_a_json"))
    voc_b_json = serialize_transition_curve(payload.get("vocal_curve_b_json"))
    bass_swap_int = 1 if payload.get("bass_swap") else 0
    now_iso = _utc_now_iso()

    with con:
        con.execute(
            """
            INSERT INTO saved_transitions (
                from_track_id, to_track_id, out_sec, in_sec, bars,
                volume_curve_a_json, volume_curve_b_json,
                vocal_curve_a_json, vocal_curve_b_json,
                bass_swap, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(from_track_id) DO UPDATE SET
                to_track_id = excluded.to_track_id,
                out_sec = excluded.out_sec,
                in_sec = excluded.in_sec,
                bars = excluded.bars,
                volume_curve_a_json = excluded.volume_curve_a_json,
                volume_curve_b_json = excluded.volume_curve_b_json,
                vocal_curve_a_json = excluded.vocal_curve_a_json,
                vocal_curve_b_json = excluded.vocal_curve_b_json,
                bass_swap = excluded.bass_swap,
                updated_at = excluded.updated_at;
            """,
            (
                from_id,
                to_id,
                out_sec,
                in_sec,
                bars,
                vol_a_json,
                vol_b_json,
                voc_a_json,
                voc_b_json,
                bass_swap_int,
                now_iso,
            ),
        )

    row = con.execute(
        """
        SELECT
            transition_id, from_track_id, to_track_id, out_sec, in_sec, bars,
            volume_curve_a_json, volume_curve_b_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, updated_at
        FROM saved_transitions
        WHERE from_track_id = ?
        LIMIT 1;
        """,
        (from_id,),
    ).fetchone()
    assert row is not None
    return _format_saved_transition_row(row, tracks_by_id)


def list_saved_transitions(
    con: sqlite3.Connection,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
    limit: int = 200,
) -> dict[str, Any]:
    """Lista las transiciones guardadas en saved_transitions hidratadas."""
    safe_limit = max(1, min(500, int(limit)))
    rows = con.execute(
        """
        SELECT
            transition_id, from_track_id, to_track_id, out_sec, in_sec, bars,
            volume_curve_a_json, volume_curve_b_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, updated_at
        FROM saved_transitions
        ORDER BY updated_at DESC, transition_id DESC
        LIMIT ?;
        """,
        (safe_limit,),
    ).fetchall()
    needed_ids = [int(r["from_track_id"]) for r in rows] + [int(r["to_track_id"]) for r in rows]
    tracks_by_id = _hydrate_tracks_by_ids(
        con,
        needed_ids,
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    items = [_format_saved_transition_row(r, tracks_by_id) for r in rows]
    return {"total": len(items), "items": items}


def get_saved_transition_by_track(
    con: sqlite3.Connection,
    track_id: int,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any] | None:
    """Obtiene la transición guardada asociada a from_track_id si existe."""
    row = con.execute(
        """
        SELECT
            transition_id, from_track_id, to_track_id, out_sec, in_sec, bars,
            volume_curve_a_json, volume_curve_b_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, updated_at
        FROM saved_transitions
        WHERE from_track_id = ?
        LIMIT 1;
        """,
        (int(track_id),),
    ).fetchone()
    if row is None:
        return None
    tracks_by_id = _hydrate_tracks_by_ids(
        con,
        [int(row["from_track_id"]), int(row["to_track_id"])],
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    return _format_saved_transition_row(row, tracks_by_id)


def delete_saved_transition(con: sqlite3.Connection, transition_id: int) -> bool:
    """Elimina una transición de saved_transitions por transition_id."""
    with con:
        cur = con.execute(
            "DELETE FROM saved_transitions WHERE transition_id = ?;",
            (int(transition_id),),
        )
    return cur.rowcount > 0


def list_mix_transitions(
    con: sqlite3.Connection,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
    limit: int = 200,
) -> dict[str, Any]:
    """Lista las transiciones guardadas en SQLite hidratadas con ambas pistas."""
    safe_limit = max(1, min(500, int(limit)))
    rows = con.execute(
        """
        SELECT
            id, from_track_id, to_track_id, out_point_sec, in_point_sec,
            crossfade_sec, curve_type, overlap_bars, transition_preset,
            deck_a_curve_json, deck_b_curve_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, bpm_sync, compatibility_score, notes, created_at, updated_at
        FROM mix_transitions
        ORDER BY updated_at DESC, id DESC
        LIMIT ?;
        """,
        (safe_limit,),
    ).fetchall()

    saved_rows = con.execute(
        """
        SELECT
            transition_id, from_track_id, to_track_id, out_sec, in_sec, bars,
            volume_curve_a_json, volume_curve_b_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, updated_at
        FROM saved_transitions
        ORDER BY updated_at DESC, transition_id DESC
        LIMIT ?;
        """,
        (safe_limit,),
    ).fetchall()

    needed_ids: list[int] = []
    for r in rows:
        needed_ids.append(int(r["from_track_id"]))
        needed_ids.append(int(r["to_track_id"]))
    for sr in saved_rows:
        needed_ids.append(int(sr["from_track_id"]))
        needed_ids.append(int(sr["to_track_id"]))

    tracks_by_id = _hydrate_tracks_by_ids(
        con,
        needed_ids,
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    saved_by_pair: dict[tuple[int, int], int] = {
        (int(sr["from_track_id"]), int(sr["to_track_id"])): int(sr["transition_id"])
        for sr in saved_rows
    }
    items = [
        _format_mix_transition_row(
            r,
            tracks_by_id,
            saved_transition_id=saved_by_pair.get((int(r["from_track_id"]), int(r["to_track_id"]))),
        )
        for r in rows
    ]
    saved_items = [_format_saved_transition_row(sr, tracks_by_id) for sr in saved_rows]
    if not items and saved_items:
        items = saved_items
    return {
        "total": len(items),
        "items": items,
        "saved_transitions": saved_items,
    }


_MIX_TRANSITION_TIME_TOLERANCE_SEC = 0.05


def _normalize_mix_notes(raw: Any) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    return cleaned if cleaned else None


def _is_exact_duplicate_mix_transition(
    row: sqlite3.Row,
    *,
    out_point_sec: float,
    in_point_sec: float,
    crossfade_sec: float,
    curve_type: str,
    overlap_bars: int,
    transition_preset: str,
    deck_a_curve_json: str | None,
    deck_b_curve_json: str | None,
    vocal_curve_a_json: str | None,
    vocal_curve_b_json: str | None,
    bass_swap: bool,
    bpm_sync: bool,
    notes: str | None,
) -> bool:
    row_keys = set(row.keys())
    row_bars = int(row["overlap_bars"]) if "overlap_bars" in row_keys and row["overlap_bars"] is not None else 4
    row_preset = (
        str(row["transition_preset"])
        if "transition_preset" in row_keys and row["transition_preset"]
        else "equal_power"
    )
    row_curve_a = serialize_transition_curve(row["deck_a_curve_json"] if "deck_a_curve_json" in row_keys else None)
    row_curve_b = serialize_transition_curve(row["deck_b_curve_json"] if "deck_b_curve_json" in row_keys else None)
    row_vocal_a = serialize_transition_curve(row["vocal_curve_a_json"] if "vocal_curve_a_json" in row_keys else None)
    row_vocal_b = serialize_transition_curve(row["vocal_curve_b_json"] if "vocal_curve_b_json" in row_keys else None)
    return (
        abs(float(row["out_point_sec"]) - out_point_sec) <= _MIX_TRANSITION_TIME_TOLERANCE_SEC
        and abs(float(row["in_point_sec"]) - in_point_sec) <= _MIX_TRANSITION_TIME_TOLERANCE_SEC
        and abs(float(row["crossfade_sec"]) - crossfade_sec) <= _MIX_TRANSITION_TIME_TOLERANCE_SEC
        and row_bars == overlap_bars
        and str(row["curve_type"]) == curve_type
        and row_preset == transition_preset
        and row_curve_a == deck_a_curve_json
        and row_curve_b == deck_b_curve_json
        and row_vocal_a == vocal_curve_a_json
        and row_vocal_b == vocal_curve_b_json
        and bool(int(row["bass_swap"])) == bool(bass_swap)
        and bool(int(row["bpm_sync"])) == bool(bpm_sync)
        and _normalize_mix_notes(row["notes"]) == notes
    )


def create_mix_transition(
    con: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any]:
    """Guarda transición en saved_transitions (upsert por from_track_id) y mix_transitions."""
    from_id = int(payload["from_track_id"])
    to_id = int(payload["to_track_id"])

    tracks_by_id = _hydrate_tracks_by_ids(
        con,
        [from_id, to_id],
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    from_track = tracks_by_id.get(from_id)
    if from_track is None:
        raise LookupError(f"Pista origen no encontrada: track_id={from_id}")
    to_track = tracks_by_id.get(to_id)
    if to_track is None:
        raise LookupError(f"Pista destino no encontrada: track_id={to_id}")

    raw_bars = payload.get("bars") if payload.get("bars") is not None else payload.get("overlap_bars")
    overlap_bars = 4 if raw_bars is None else int(raw_bars)
    if isinstance(raw_bars, bool) or overlap_bars not in VALID_OVERLAP_BARS:
        raise ValueError(f"overlap_bars inválido: {raw_bars}. Valores permitidos: 0, 2, 4, 8.")

    raw_preset = payload.get("transition_preset")
    transition_preset = "equal_power" if raw_preset is None else str(raw_preset).strip()
    if transition_preset not in VALID_TRANSITION_PRESETS:
        raise ValueError(f"transition_preset inválido: {transition_preset}.")

    deck_a_curve_json = serialize_transition_curve(
        payload.get("volume_curve_a_json")
        if payload.get("volume_curve_a_json") is not None
        else payload.get("deck_a_curve_json")
    )
    deck_b_curve_json = serialize_transition_curve(
        payload.get("volume_curve_b_json")
        if payload.get("volume_curve_b_json") is not None
        else payload.get("deck_b_curve_json")
    )
    vocal_curve_a_json = serialize_transition_curve(payload.get("vocal_curve_a_json"))
    vocal_curve_b_json = serialize_transition_curve(payload.get("vocal_curve_b_json"))

    raw_out = payload.get("out_sec") if payload.get("out_sec") is not None else payload.get("out_point_sec", 0.0)
    raw_in = payload.get("in_sec") if payload.get("in_sec") is not None else payload.get("in_point_sec", 0.0)
    out_point_sec = max(0.0, float(raw_out or 0.0))
    in_point_sec = max(0.0, float(raw_in or 0.0))
    if payload.get("crossfade_sec") is not None:
        crossfade_sec = max(0.0, min(60.0, float(payload["crossfade_sec"])))
    else:
        from_bpm = (from_track.get("audio_features") or {}).get("bpm")
        crossfade_sec = bars_to_seconds(from_bpm, overlap_bars)
    curve_type = str(payload.get("curve_type", "equal_power"))
    bass_swap_flag = bool(payload.get("bass_swap"))
    bpm_sync_flag = bool(payload.get("bpm_sync"))
    notes = _normalize_mix_notes(payload.get("notes"))

    saved_rec = upsert_saved_transition(
        con,
        {
            "from_track_id": from_id,
            "to_track_id": to_id,
            "out_sec": out_point_sec,
            "in_sec": in_point_sec,
            "bars": overlap_bars,
            "volume_curve_a_json": deck_a_curve_json,
            "volume_curve_b_json": deck_b_curve_json,
            "vocal_curve_a_json": vocal_curve_a_json,
            "vocal_curve_b_json": vocal_curve_b_json,
            "bass_swap": bass_swap_flag,
        },
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )
    saved_tr_id = int(saved_rec["transition_id"])

    existing_rows = con.execute(
        """
        SELECT
            id, from_track_id, to_track_id, out_point_sec, in_point_sec,
            crossfade_sec, curve_type, overlap_bars, transition_preset,
            deck_a_curve_json, deck_b_curve_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, bpm_sync, compatibility_score, notes, created_at, updated_at
        FROM mix_transitions
        WHERE from_track_id = ? AND to_track_id = ?
        ORDER BY updated_at DESC, id DESC;
        """,
        (from_id, to_id),
    ).fetchall()

    for existing in existing_rows:
        if _is_exact_duplicate_mix_transition(
            existing,
            out_point_sec=out_point_sec,
            in_point_sec=in_point_sec,
            crossfade_sec=crossfade_sec,
            curve_type=curve_type,
            overlap_bars=overlap_bars,
            transition_preset=transition_preset,
            deck_a_curve_json=deck_a_curve_json,
            deck_b_curve_json=deck_b_curve_json,
            vocal_curve_a_json=vocal_curve_a_json,
            vocal_curve_b_json=vocal_curve_b_json,
            bass_swap=bass_swap_flag,
            bpm_sync=bpm_sync_flag,
            notes=notes,
        ):
            formatted = _format_mix_transition_row(
                existing,
                tracks_by_id,
                saved_transition_id=saved_tr_id,
            )
            formatted["duplicate"] = True
            return formatted

    compat_score = payload.get("compatibility_score")
    if compat_score is None:
        compat_score = evaluate_track_compatibility(from_track, to_track).score
    else:
        compat_score = round(max(0.0, min(100.0, float(compat_score))), 1)

    now_iso = _utc_now_iso()

    with con:
        cur = con.execute(
            """
            INSERT INTO mix_transitions (
                from_track_id, to_track_id, out_point_sec, in_point_sec,
                crossfade_sec, curve_type, overlap_bars, transition_preset,
                deck_a_curve_json, deck_b_curve_json,
                vocal_curve_a_json, vocal_curve_b_json,
                bass_swap, bpm_sync, compatibility_score, notes, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                from_id,
                to_id,
                out_point_sec,
                in_point_sec,
                crossfade_sec,
                curve_type,
                overlap_bars,
                transition_preset,
                deck_a_curve_json,
                deck_b_curve_json,
                vocal_curve_a_json,
                vocal_curve_b_json,
                1 if bass_swap_flag else 0,
                1 if bpm_sync_flag else 0,
                compat_score,
                notes,
                now_iso,
                now_iso,
            ),
        )
        new_id = int(cur.lastrowid)

    row = con.execute(
        """
        SELECT
            id, from_track_id, to_track_id, out_point_sec, in_point_sec,
            crossfade_sec, curve_type, overlap_bars, transition_preset,
            deck_a_curve_json, deck_b_curve_json,
            vocal_curve_a_json, vocal_curve_b_json,
            bass_swap, bpm_sync, compatibility_score, notes, created_at, updated_at
        FROM mix_transitions
        WHERE id = ?
        LIMIT 1;
        """,
        (new_id,),
    ).fetchone()
    formatted = _format_mix_transition_row(
        row,
        tracks_by_id,
        saved_transition_id=saved_tr_id,
    )
    formatted["duplicate"] = False
    return formatted


def delete_mix_transition(
    con: sqlite3.Connection,
    transition_id: int,
    *,
    scope: str = "auto",
) -> bool:
    """Elimina una transición guardada por ID evitando borrados cruzados entre IDs divergentes."""
    tid = int(transition_id)
    normalized_scope = scope if scope in ("auto", "saved", "mix") else "auto"
    with con:
        saved_row = con.execute(
            "SELECT transition_id, from_track_id, to_track_id FROM saved_transitions WHERE transition_id = ? LIMIT 1;",
            (tid,),
        ).fetchone()
        mix_row = con.execute(
            "SELECT id, from_track_id, to_track_id FROM mix_transitions WHERE id = ? LIMIT 1;",
            (tid,),
        ).fetchone()

        deleted_any = False

        if normalized_scope == "saved":
            if saved_row is not None:
                cur_saved = con.execute(
                    "DELETE FROM saved_transitions WHERE transition_id = ?;",
                    (tid,),
                )
                deleted_any = deleted_any or (cur_saved.rowcount > 0)
            return deleted_any

        if normalized_scope == "mix":
            if mix_row is not None:
                cur_mix = con.execute(
                    "DELETE FROM mix_transitions WHERE id = ?;",
                    (tid,),
                )
                deleted_any = deleted_any or (cur_mix.rowcount > 0)
                con.execute(
                    "DELETE FROM saved_transitions WHERE from_track_id = ? AND to_track_id = ?;",
                    (int(mix_row["from_track_id"]), int(mix_row["to_track_id"])),
                )
            return deleted_any

        # scope == "auto":
        if saved_row is not None and mix_row is not None:
            same_source_track = int(saved_row["from_track_id"]) == int(mix_row["from_track_id"])
            cur_saved = con.execute(
                "DELETE FROM saved_transitions WHERE transition_id = ?;",
                (tid,),
            )
            deleted_any = deleted_any or (cur_saved.rowcount > 0)
            if same_source_track:
                cur_mix = con.execute(
                    "DELETE FROM mix_transitions WHERE id = ?;",
                    (tid,),
                )
                deleted_any = deleted_any or (cur_mix.rowcount > 0)
            return deleted_any

        if saved_row is not None:
            cur_saved = con.execute(
                "DELETE FROM saved_transitions WHERE transition_id = ?;",
                (tid,),
            )
            deleted_any = deleted_any or (cur_saved.rowcount > 0)
            return deleted_any

        if mix_row is not None:
            cur_mix = con.execute(
                "DELETE FROM mix_transitions WHERE id = ?;",
                (tid,),
            )
            deleted_any = deleted_any or (cur_mix.rowcount > 0)
            con.execute(
                "DELETE FROM saved_transitions WHERE from_track_id = ? AND to_track_id = ?;",
                (int(mix_row["from_track_id"]), int(mix_row["to_track_id"])),
            )
            return deleted_any

    return deleted_any


def detect_library_languages(
    con: sqlite3.Connection,
    *,
    media_root: Path,
    only_local: bool = True,
    only_missing: bool = True,
    force: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: int | None = None,
    track_ids: list[int] | None = None,
    process_all_batches: bool = True,
) -> dict[str, Any]:
    """Detecta idiomas 100 % offline en lotes de 50 solo sobre pistas locales activas pendientes."""
    local_sql = active_local_track_sql("t")
    total_local_tracks = int(
        con.execute(f"SELECT COUNT(*) FROM tracks t WHERE {local_sql};").fetchone()[0]
    )

    explicit_ids = sorted({int(tid) for tid in track_ids if int(tid) > 0}) if track_ids else []
    use_only_missing = (not force) and bool(only_missing)

    where_clauses: list[str] = []
    params: list[Any] = []
    if only_local:
        where_clauses.append(local_sql)
    if explicit_ids:
        placeholders = ",".join("?" for _ in explicit_ids)
        where_clauses.append(f"t.track_id IN ({placeholders})")
        params.extend(explicit_ids)
    if use_only_missing:
        where_clauses.append("COALESCE(t.language, 'unknown') = 'unknown'")

    where_sql = " AND ".join(where_clauses) if where_clauses else "1 = 1"
    pending_before = int(
        con.execute(
            f"SELECT COUNT(*) FROM tracks t WHERE {where_sql};",
            tuple(params),
        ).fetchone()[0]
    )

    effective_batch_size = max(1, int(batch_size))
    query_params: list[Any] = list(params)
    limit_sql = ""
    if not process_all_batches:
        fetch_limit = (
            min(int(limit), effective_batch_size)
            if (limit is not None and int(limit) > 0)
            else effective_batch_size
        )
        limit_sql = "LIMIT ?"
        query_params.append(fetch_limit)
    elif limit is not None and int(limit) > 0:
        limit_sql = "LIMIT ?"
        query_params.append(int(limit))

    rows = con.execute(
        f"""
        SELECT
            t.track_id,
            t.canonical_title,
            t.is_instrumental,
            t.macro_genre_slug,
            (
                SELECT ar.canonical_name
                FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC, ar.artist_id ASC
                LIMIT 1
            ) AS artist_name
        FROM tracks t
        WHERE {where_sql}
        ORDER BY t.track_id ASC
        {limit_sql};
        """,
        tuple(query_params),
    ).fetchall()

    selected_tids = [int(r["track_id"]) for r in rows]
    genres_map = _fetch_track_genres_map(con, selected_tids) if selected_tids else {}

    processed = len(rows)
    updated = 0
    instrumental_detected = 0
    batches_executed = 0

    for idx in range(0, len(rows), effective_batch_size):
        chunk = rows[idx : idx + effective_batch_size]
        batches_executed += 1
        updates: list[tuple[str, int]] = []
        for row in chunk:
            tid = int(row["track_id"])
            lyr_payload = get_track_lyrics(con, tid, media_root=media_root)
            lyrics_text = ""
            lrc_lang_meta: str | None = None
            if lyr_payload:
                meta = lyr_payload.get("metadata")
                if isinstance(meta, dict):
                    lrc_lang_meta = meta.get("la")
                if lyr_payload.get("plain_lyrics"):
                    lyrics_text = str(lyr_payload["plain_lyrics"])
                elif isinstance(lyr_payload.get("lines"), list) and lyr_payload["lines"]:
                    lyrics_text = "\n".join(str(ln.get("text") or "") for ln in lyr_payload["lines"])

            is_inst_hint = bool(int(row["is_instrumental"] or 0)) or (
                str(row["macro_genre_slug"] or "") in ("piano_estudio", "instrumental_fondo")
            )
            detected = detect_track_language(
                lyrics_text,
                title=str(row["canonical_title"] or ""),
                artist=str(row["artist_name"] or ""),
                is_instrumental_hint=is_inst_hint,
                genres=genres_map.get(tid),
                lrc_lang_meta=lrc_lang_meta,
            )
            if detected != "unknown":
                updates.append((detected, tid))
                if detected == "instrumental":
                    instrumental_detected += 1

        if updates:
            with con:
                if use_only_missing:
                    con.executemany(
                        "UPDATE tracks SET language = ? WHERE track_id = ? AND COALESCE(language, 'unknown') = 'unknown';",
                        updates,
                    )
                else:
                    con.executemany(
                        "UPDATE tracks SET language = ? WHERE track_id = ?;",
                        updates,
                    )
            updated += len(updates)

    remaining_pending = int(
        con.execute(
            f"""
            SELECT COUNT(*)
            FROM tracks t
            WHERE {local_sql}
              AND COALESCE(t.language, 'unknown') = 'unknown';
            """
        ).fetchone()[0]
    )

    return {
        "processed": processed,
        "updated": updated,
        "unknown": processed - updated,
        "instrumental_detected": instrumental_detected,
        "pending_before": pending_before,
        "remaining_pending": remaining_pending,
        "total_local_tracks": total_local_tracks,
        "batch_size": effective_batch_size,
        "batches_executed": batches_executed,
        "has_more": remaining_pending > 0,
    }


def batch_update_track_language(
    con: sqlite3.Connection,
    *,
    track_ids: list[int],
    language: str,
) -> dict[str, Any]:
    """Asigna manualmente un idioma a un lote de pistas sin afectar otros campos."""
    lang = normalize_language_code(language)

    clean_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in track_ids:
        tid = int(raw_id)
        if tid > 0 and tid not in seen:
            seen.add(tid)
            clean_ids.append(tid)
    if not clean_ids:
        raise ValueError("Debes seleccionar al menos una pista válida.")

    placeholders = ",".join("?" for _ in clean_ids)
    prev_rows = con.execute(
        f"SELECT track_id, COALESCE(language, 'unknown') AS language FROM tracks WHERE track_id IN ({placeholders});",
        clean_ids,
    ).fetchall()
    prev_lang_map = {int(r["track_id"]): str(r["language"] or "unknown") for r in prev_rows}
    previous_state = [
        {"track_id": tid, "language": prev_lang_map.get(tid, "unknown")}
        for tid in clean_ids
        if tid in prev_lang_map
    ]

    with con:
        cur = con.execute(
            f"UPDATE tracks SET language = ? WHERE track_id IN ({placeholders});",
            [lang, *clean_ids],
        )
    return {
        "language": lang,
        "language_code": LANGUAGE_BADGE_CODES.get(lang, lang.upper()),
        "updated_count": int(cur.rowcount),
        "track_ids": clean_ids,
        "previous_state": previous_state,
    }


def restore_tracks_batch_state(
    con: sqlite3.Connection,
    *,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Restaura atómicamente idioma y/o géneros previos en SQLite (soporte Deshacer)."""
    if not items:
        raise ValueError("Debes indicar al menos una pista en items para restaurar.")

    normalized_items: list[tuple[int, str | None, list[int] | None]] = []
    seen_ids: set[int] = set()
    ordered_tids: list[int] = []
    all_genre_ids: set[int] = set()

    for raw in items:
        tid = int(raw.get("track_id") or 0)
        if tid <= 0:
            raise ValueError("track_id inválido en la restauración.")
        raw_lang = raw.get("language")
        norm_lang = normalize_language_code(raw_lang) if raw_lang is not None else None

        raw_gids = raw.get("genre_ids")
        norm_gids: list[int] | None = None
        if raw_gids is not None:
            norm_gids = sorted({int(gid) for gid in raw_gids if int(gid) > 0})
            all_genre_ids.update(norm_gids)

        if norm_lang is None and norm_gids is None:
            continue

        normalized_items.append((tid, norm_lang, norm_gids))
        if tid not in seen_ids:
            seen_ids.add(tid)
            ordered_tids.append(tid)

    if not ordered_tids:
        raise ValueError("No hay cambios válidos para restaurar.")

    placeholders = ",".join("?" for _ in ordered_tids)
    existing_tids = {
        int(r[0])
        for r in con.execute(
            f"SELECT track_id FROM tracks WHERE track_id IN ({placeholders});",
            ordered_tids,
        ).fetchall()
    }
    missing = [tid for tid in ordered_tids if tid not in existing_tids]
    if missing:
        raise LookupError(f"Pistas no encontradas para restaurar: {missing}")

    valid_genre_ids: set[int] = set()
    if all_genre_ids:
        g_ph = ",".join("?" for _ in all_genre_ids)
        valid_genre_ids = {
            int(r[0])
            for r in con.execute(
                f"SELECT genre_id FROM genres WHERE genre_id IN ({g_ph});",
                sorted(all_genre_ids),
            ).fetchall()
        }

    with con:
        for tid, norm_lang, norm_gids in normalized_items:
            if norm_lang is not None:
                con.execute(
                    "UPDATE tracks SET language = ? WHERE track_id = ?;",
                    (norm_lang, tid),
                )
            if norm_gids is not None:
                con.execute("DELETE FROM track_genres WHERE track_id = ?;", (tid,))
                for gid in norm_gids:
                    if gid in valid_genre_ids:
                        con.execute(
                            "INSERT OR IGNORE INTO track_genres (track_id, genre_id) VALUES (?, ?);",
                            (tid, gid),
                        )
                rem_names = [
                    str(r[0])
                    for r in con.execute(
                        """
                        SELECT g.genre_name
                        FROM track_genres tg
                        JOIN genres g ON g.genre_id = tg.genre_id
                        WHERE tg.track_id = ?
                        ORDER BY g.genre_id ASC;
                        """,
                        (tid,),
                    ).fetchall()
                ]
                if rem_names:
                    macro = classify_macro_genre(rem_names, con=con)
                    con.execute(
                        "UPDATE tracks SET macro_genre_slug = ? WHERE track_id = ?;",
                        (macro if macro != "otro" else None, tid),
                    )
                else:
                    con.execute(
                        "UPDATE tracks SET macro_genre_slug = NULL WHERE track_id = ?;",
                        (tid,),
                    )

    lang_rows = con.execute(
        f"SELECT track_id, COALESCE(language, 'unknown') AS language FROM tracks WHERE track_id IN ({placeholders});",
        ordered_tids,
    ).fetchall()
    lang_map = {int(r["track_id"]): str(r["language"] or "unknown") for r in lang_rows}
    genre_items_map = _fetch_track_genre_items_map(con, ordered_tids)

    return {
        "status": "ok",
        "tracks_restored": len(ordered_tids),
        "updated_tracks": [
            {
                "track_id": tid,
                "language": lang_map.get(tid, "unknown"),
                "genres": [item["genre_name"] for item in genre_items_map.get(tid, [])],
                "genre_items": genre_items_map.get(tid, []),
            }
            for tid in ordered_tids
        ],
    }


def backfill_history_languages(
    con: sqlite3.Connection,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Clasifica offline solo pistas históricas sin idioma (artista dominante + título conservador)."""
    local_sql = active_local_track_sql("t")

    # 1. Calcular idioma dominante por artista primario priorizando pistas locales ya etiquetadas
    artist_lang_rows = con.execute(
        f"""
        SELECT
            ta.artist_id,
            COALESCE(t.language, 'unknown') AS language,
            CASE WHEN {local_sql} THEN 1 ELSE 0 END AS is_local,
            COUNT(DISTINCT t.track_id) AS cnt
        FROM track_artists ta
        JOIN tracks t ON t.track_id = ta.track_id
        WHERE ta.artist_role = 'primary'
          AND COALESCE(t.language, 'unknown') != 'unknown'
        GROUP BY ta.artist_id, COALESCE(t.language, 'unknown'), is_local;
        """
    ).fetchall()

    local_counts_by_artist: dict[int, dict[str, int]] = {}
    hist_counts_by_artist: dict[int, dict[str, int]] = {}
    for row in artist_lang_rows:
        aid = int(row["artist_id"])
        lg = str(row["language"])
        cnt = int(row["cnt"] or 0)
        if cnt <= 0:
            continue
        target_map = local_counts_by_artist if int(row["is_local"]) == 1 else hist_counts_by_artist
        bucket = target_map.setdefault(aid, {})
        bucket[lg] = bucket.get(lg, 0) + cnt

    def _pick_dominant(counts: dict[str, int]) -> str | None:
        if not counts:
            return None
        total = sum(counts.values())
        if total <= 0:
            return None
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        top_lang, top_cnt = ranked[0]
        second_cnt = ranked[1][1] if len(ranked) > 1 else 0
        if top_cnt <= second_cnt:
            return None
        if (top_cnt / float(total)) < 0.60:
            return None
        return top_lang

    dominant_artist_lang: dict[int, str] = {}
    all_artist_ids = set(local_counts_by_artist.keys()) | set(hist_counts_by_artist.keys())
    for aid in all_artist_ids:
        chosen = None
        if aid in local_counts_by_artist:
            chosen = _pick_dominant(local_counts_by_artist[aid])
        if chosen is None and aid in hist_counts_by_artist:
            chosen = _pick_dominant(hist_counts_by_artist[aid])
        if chosen is not None:
            dominant_artist_lang[aid] = chosen

    # 2. Seleccionar estrictamente pistas históricas con language = 'unknown'
    pending_rows = con.execute(
        f"""
        SELECT
            t.track_id,
            t.canonical_title,
            (
                SELECT ta.artist_id
                FROM track_artists ta
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC, ta.artist_id ASC
                LIMIT 1
            ) AS primary_artist_id
        FROM tracks t
        WHERE NOT ({local_sql})
          AND COALESCE(t.language, 'unknown') = 'unknown'
        ORDER BY t.track_id ASC;
        """
    ).fetchall()

    historical_unknown_before = len(pending_rows)
    updates: list[tuple[str, int]] = []
    updated_by_artist = 0
    updated_by_title = 0
    by_language: dict[str, int] = {}

    for row in pending_rows:
        tid = int(row["track_id"])
        aid_raw = row["primary_artist_id"]
        aid = int(aid_raw) if aid_raw is not None else None
        detected = "unknown"
        source = ""

        if aid is not None and aid in dominant_artist_lang:
            detected = dominant_artist_lang[aid]
            source = "artist_propagation"
        else:
            title_lang = detect_language_from_title_conservative(str(row["canonical_title"] or ""))
            if title_lang != "unknown":
                detected = title_lang
                source = "title_heuristic"

        if detected != "unknown":
            updates.append((detected, tid))
            by_language[detected] = by_language.get(detected, 0) + 1
            if source == "artist_propagation":
                updated_by_artist += 1
            else:
                updated_by_title += 1

    if not dry_run and updates:
        with con:
            con.executemany(
                """
                UPDATE tracks
                SET language = ?
                WHERE track_id = ?
                  AND COALESCE(language, 'unknown') = 'unknown'
                  AND NOT EXISTS (
                      SELECT 1 FROM audio_files af
                      WHERE af.track_id = tracks.track_id AND af.is_available = 1
                  );
                """,
                updates,
            )

    still_unknown = max(0, historical_unknown_before - len(updates))
    return {
        "status": "ok",
        "dry_run": bool(dry_run),
        "historical_unknown_before": historical_unknown_before,
        "processed": historical_unknown_before,
        "updated": len(updates),
        "updated_by_artist": updated_by_artist,
        "updated_by_title": updated_by_title,
        "still_unknown": still_unknown,
        "by_language": dict(sorted(by_language.items(), key=lambda kv: (-kv[1], kv[0]))),
        "local_maintenance": get_local_maintenance_stats(con),
    }


def _find_latest_transition_for_pair(
    con: sqlite3.Connection,
    from_track_id: int,
    to_track_id: int,
) -> sqlite3.Row | None:
    return con.execute(
        """
        SELECT
            id, from_track_id, to_track_id, out_point_sec, in_point_sec,
            crossfade_sec, overlap_bars, transition_preset,
            deck_a_curve_json, deck_b_curve_json, bass_swap, bpm_sync
        FROM mix_transitions
        WHERE from_track_id = ? AND to_track_id = ?
        ORDER BY updated_at DESC, id DESC
        LIMIT 1;
        """,
        (int(from_track_id), int(to_track_id)),
    ).fetchone()


def _validate_set_defaults(payload: dict[str, Any]) -> tuple[int, str, int]:
    raw_bars = payload.get("default_overlap_bars", 4)
    if isinstance(raw_bars, bool):
        raise ValueError("default_overlap_bars inválido.")
    overlap_bars = 4 if raw_bars is None else int(raw_bars)
    if overlap_bars not in VALID_OVERLAP_BARS:
        raise ValueError(f"default_overlap_bars inválido: {raw_bars}.")

    raw_preset = payload.get("default_preset", "equal_power")
    preset = "equal_power" if raw_preset is None else str(raw_preset).strip()
    if preset not in VALID_TRANSITION_PRESETS:
        raise ValueError(f"default_preset inválido: {preset}.")

    bass_swap = 1 if payload.get("default_bass_swap") else 0
    return overlap_bars, preset, bass_swap


def _validate_set_item_payload(item: dict[str, Any]) -> dict[str, Any]:
    track_id = int(item["track_id"])
    if track_id <= 0:
        raise ValueError("track_id inválido en mix_set_items.")

    transition_id = item.get("transition_id")
    clean_transition_id = int(transition_id) if transition_id is not None else None
    if clean_transition_id is not None and clean_transition_id <= 0:
        clean_transition_id = None

    def _opt_nonneg_float(key: str, *, max_val: float | None = None) -> float | None:
        raw = item.get(key)
        if raw is None:
            return None
        if isinstance(raw, bool):
            raise ValueError(f"{key} inválido.")
        val = max(0.0, float(raw))
        if max_val is not None:
            val = min(max_val, val)
        return val

    out_point_sec = _opt_nonneg_float("out_point_sec")
    in_point_sec = _opt_nonneg_float("in_point_sec")
    crossfade_sec = _opt_nonneg_float("crossfade_sec", max_val=60.0)

    raw_bars = item.get("overlap_bars")
    if raw_bars is None:
        overlap_bars = None
    elif isinstance(raw_bars, bool) or int(raw_bars) not in VALID_OVERLAP_BARS:
        raise ValueError(f"overlap_bars inválido: {raw_bars}.")
    else:
        overlap_bars = int(raw_bars)

    raw_preset = item.get("transition_preset")
    if raw_preset is None or str(raw_preset).strip() == "":
        transition_preset = None
    else:
        transition_preset = str(raw_preset).strip()
        if transition_preset not in VALID_TRANSITION_PRESETS:
            raise ValueError(f"transition_preset inválido: {transition_preset}.")

    deck_a_curve_json = serialize_transition_curve(
        item.get("deck_a_curve_json") if item.get("deck_a_curve_json") is not None else item.get("deck_a_curve")
    )
    deck_b_curve_json = serialize_transition_curve(
        item.get("deck_b_curve_json") if item.get("deck_b_curve_json") is not None else item.get("deck_b_curve")
    )

    raw_bass = item.get("bass_swap")
    bass_swap = None if raw_bass is None else (1 if raw_bass else 0)

    raw_sync = item.get("bpm_sync")
    bpm_sync = None if raw_sync is None else (1 if raw_sync else 0)

    return {
        "track_id": track_id,
        "transition_id": clean_transition_id,
        "out_point_sec": out_point_sec,
        "in_point_sec": in_point_sec,
        "crossfade_sec": crossfade_sec,
        "overlap_bars": overlap_bars,
        "transition_preset": transition_preset,
        "deck_a_curve_json": deck_a_curve_json,
        "deck_b_curve_json": deck_b_curve_json,
        "bass_swap": bass_swap,
        "bpm_sync": bpm_sync,
    }


def _replace_set_items(
    con: sqlite3.Connection,
    set_id: int,
    raw_items: list[dict[str, Any]],
) -> None:
    cleaned = [_validate_set_item_payload(it) for it in raw_items]
    needed_track_ids = sorted({it["track_id"] for it in cleaned})
    if needed_track_ids:
        placeholders = ",".join("?" for _ in needed_track_ids)
        found_rows = con.execute(
            f"SELECT track_id FROM tracks WHERE track_id IN ({placeholders});",
            needed_track_ids,
        ).fetchall()
        found_ids = {int(r["track_id"]) for r in found_rows}
        missing = [tid for tid in needed_track_ids if tid not in found_ids]
        if missing:
            raise LookupError(f"Pistas no encontradas para el setlist: {missing}")

    needed_tr_ids = sorted({it["transition_id"] for it in cleaned if it["transition_id"] is not None})
    valid_tr_ids: set[int] = set()
    if needed_tr_ids:
        placeholders = ",".join("?" for _ in needed_tr_ids)
        tr_rows = con.execute(
            f"SELECT id FROM mix_transitions WHERE id IN ({placeholders});",
            needed_tr_ids,
        ).fetchall()
        valid_tr_ids = {int(r["id"]) for r in tr_rows}

    con.execute("DELETE FROM mix_set_items WHERE set_id = ?;", (int(set_id),))
    rows_to_insert: list[tuple[Any, ...]] = []
    for pos, it in enumerate(cleaned, start=1):
        tr_id = it["transition_id"] if it["transition_id"] in valid_tr_ids else None
        rows_to_insert.append(
            (
                int(set_id),
                pos,
                it["track_id"],
                tr_id,
                it["out_point_sec"],
                it["in_point_sec"],
                it["crossfade_sec"],
                it["overlap_bars"],
                it["transition_preset"],
                it["deck_a_curve_json"],
                it["deck_b_curve_json"],
                it["bass_swap"],
                it["bpm_sync"],
            )
        )
    if rows_to_insert:
        con.executemany(
            """
            INSERT INTO mix_set_items (
                set_id, position, track_id, transition_id,
                out_point_sec, in_point_sec, crossfade_sec,
                overlap_bars, transition_preset,
                deck_a_curve_json, deck_b_curve_json,
                bass_swap, bpm_sync
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            rows_to_insert,
        )


def _format_mix_set_detail(
    con: sqlite3.Connection,
    set_row: sqlite3.Row,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any]:
    set_id = int(set_row["set_id"])
    item_rows = con.execute(
        """
        SELECT
            item_id, set_id, position, track_id, transition_id,
            out_point_sec, in_point_sec, crossfade_sec,
            overlap_bars, transition_preset,
            deck_a_curve_json, deck_b_curve_json,
            bass_swap, bpm_sync
        FROM mix_set_items
        WHERE set_id = ?
        ORDER BY position ASC, item_id ASC;
        """,
        (set_id,),
    ).fetchall()

    track_ids = [int(r["track_id"]) for r in item_rows]
    tracks_by_id = _hydrate_tracks_by_ids(
        con,
        track_ids,
        active_eq=active_eq,
        prefer_tier=prefer_tier,
    )

    items: list[dict[str, Any]] = []
    for r in item_rows:
        tid = int(r["track_id"])
        deck_a_json = r["deck_a_curve_json"]
        deck_b_json = r["deck_b_curve_json"]
        items.append(
            {
                "item_id": int(r["item_id"]),
                "set_id": set_id,
                "position": int(r["position"]),
                "track_id": tid,
                "transition_id": int(r["transition_id"]) if r["transition_id"] is not None else None,
                "out_point_sec": float(r["out_point_sec"]) if r["out_point_sec"] is not None else None,
                "in_point_sec": float(r["in_point_sec"]) if r["in_point_sec"] is not None else None,
                "crossfade_sec": float(r["crossfade_sec"]) if r["crossfade_sec"] is not None else None,
                "overlap_bars": int(r["overlap_bars"]) if r["overlap_bars"] is not None else None,
                "transition_preset": str(r["transition_preset"]) if r["transition_preset"] else None,
                "deck_a_curve_json": deck_a_json,
                "deck_b_curve_json": deck_b_json,
                "deck_a_curve": parse_transition_curve(deck_a_json),
                "deck_b_curve": parse_transition_curve(deck_b_json),
                "bass_swap": bool(int(r["bass_swap"])) if r["bass_swap"] is not None else None,
                "bpm_sync": bool(int(r["bpm_sync"])) if r["bpm_sync"] is not None else None,
                "track": tracks_by_id.get(tid),
            }
        )

    links: list[dict[str, Any]] = []
    for idx in range(len(items) - 1):
        it_a = items[idx]
        it_b = items[idx + 1]
        tr_a = it_a.get("track") or {"track_id": it_a["track_id"], "audio_features": {}}
        tr_b = it_b.get("track") or {"track_id": it_b["track_id"], "audio_features": {}}
        ev = evaluate_setlist_link(tr_a, tr_b)
        ev["from_position"] = it_a["position"]
        ev["to_position"] = it_b["position"]
        ev["transition_id"] = it_a["transition_id"]
        ev["out_point_sec"] = it_a["out_point_sec"]
        ev["in_point_sec"] = it_a["in_point_sec"]
        ev["crossfade_sec"] = it_a["crossfade_sec"]
        ev["overlap_bars"] = it_a["overlap_bars"]
        ev["transition_preset"] = it_a["transition_preset"]
        ev["bass_swap"] = it_a["bass_swap"]
        ev["bpm_sync"] = it_a["bpm_sync"]
        links.append(ev)

    total_score = round(sum(float(lnk["score"]) for lnk in links), 1)
    average_score = round(total_score / len(links), 1) if links else 0.0

    return {
        "set_id": set_id,
        "name": str(set_row["name"]),
        "notes": set_row["notes"],
        "default_overlap_bars": int(set_row["default_overlap_bars"]),
        "default_preset": str(set_row["default_preset"]),
        "default_bass_swap": bool(int(set_row["default_bass_swap"])),
        "created_at": str(set_row["created_at"]),
        "updated_at": str(set_row["updated_at"]),
        "item_count": len(items),
        "items": items,
        "links": links,
        "total_score": total_score,
        "average_score": average_score,
    }


def list_mix_sets(con: sqlite3.Connection) -> dict[str, Any]:
    """Lista los setlists guardados en mix_sets con conteo de pistas."""
    rows = con.execute(
        """
        SELECT
            ms.set_id, ms.name, ms.notes,
            ms.default_overlap_bars, ms.default_preset, ms.default_bass_swap,
            ms.created_at, ms.updated_at,
            COUNT(msi.item_id) AS item_count
        FROM mix_sets ms
        LEFT JOIN mix_set_items msi ON msi.set_id = ms.set_id
        GROUP BY ms.set_id
        ORDER BY ms.updated_at DESC, ms.set_id DESC;
        """
    ).fetchall()
    items = [
        {
            "set_id": int(r["set_id"]),
            "name": str(r["name"]),
            "notes": r["notes"],
            "default_overlap_bars": int(r["default_overlap_bars"]),
            "default_preset": str(r["default_preset"]),
            "default_bass_swap": bool(int(r["default_bass_swap"])),
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
            "item_count": int(r["item_count"]),
        }
        for r in rows
    ]
    return {"total": len(items), "items": items}


def get_mix_set(
    con: sqlite3.Connection,
    set_id: int,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any] | None:
    """Obtiene el detalle completo de un setlist con pistas hidratadas y enlaces calculados."""
    set_row = con.execute(
        """
        SELECT
            set_id, name, notes, default_overlap_bars, default_preset,
            default_bass_swap, created_at, updated_at
        FROM mix_sets
        WHERE set_id = ?
        LIMIT 1;
        """,
        (int(set_id),),
    ).fetchone()
    if set_row is None:
        return None
    return _format_mix_set_detail(con, set_row, active_eq=active_eq, prefer_tier=prefer_tier)


def create_mix_set(
    con: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any]:
    """Crea un setlist y sus ítems iniciales en SQLite 3FN."""
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("El nombre del setlist no puede estar vacío.")

    overlap_bars, preset, bass_swap = _validate_set_defaults(payload)
    notes_raw = payload.get("notes")
    notes = str(notes_raw).strip() if notes_raw is not None and str(notes_raw).strip() else None
    raw_items = list(payload.get("items") or [])
    now_iso = _utc_now_iso()

    with con:
        cur = con.execute(
            """
            INSERT INTO mix_sets (
                name, notes, default_overlap_bars, default_preset,
                default_bass_swap, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (name, notes, overlap_bars, preset, bass_swap, now_iso, now_iso),
        )
        new_set_id = int(cur.lastrowid)
        if raw_items:
            _replace_set_items(con, new_set_id, raw_items)

    created = get_mix_set(con, new_set_id, active_eq=active_eq, prefer_tier=prefer_tier)
    assert created is not None
    return created


def update_mix_set(
    con: sqlite3.Connection,
    set_id: int,
    payload: dict[str, Any],
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
) -> dict[str, Any] | None:
    """Actualiza metadatos y/o la secuencia completa de ítems de un setlist."""
    existing = con.execute(
        """
        SELECT
            set_id, name, notes, default_overlap_bars, default_preset,
            default_bass_swap, created_at, updated_at
        FROM mix_sets
        WHERE set_id = ?
        LIMIT 1;
        """,
        (int(set_id),),
    ).fetchone()
    if existing is None:
        return None

    name = str(payload.get("name") if payload.get("name") is not None else existing["name"]).strip()
    if not name:
        raise ValueError("El nombre del setlist no puede estar vacío.")

    merged_defaults = {
        "default_overlap_bars": (
            payload.get("default_overlap_bars")
            if payload.get("default_overlap_bars") is not None
            else existing["default_overlap_bars"]
        ),
        "default_preset": (
            payload.get("default_preset")
            if payload.get("default_preset") is not None
            else existing["default_preset"]
        ),
        "default_bass_swap": (
            payload.get("default_bass_swap")
            if payload.get("default_bass_swap") is not None
            else bool(int(existing["default_bass_swap"]))
        ),
    }
    overlap_bars, preset, bass_swap = _validate_set_defaults(merged_defaults)

    if "notes" in payload:
        notes_raw = payload.get("notes")
        notes = str(notes_raw).strip() if notes_raw is not None and str(notes_raw).strip() else None
    else:
        notes = existing["notes"]

    now_iso = _utc_now_iso()
    with con:
        con.execute(
            """
            UPDATE mix_sets
            SET name = ?,
                notes = ?,
                default_overlap_bars = ?,
                default_preset = ?,
                default_bass_swap = ?,
                updated_at = ?
            WHERE set_id = ?;
            """,
            (name, notes, overlap_bars, preset, bass_swap, now_iso, int(set_id)),
        )
        if "items" in payload and payload.get("items") is not None:
            _replace_set_items(con, int(set_id), list(payload["items"]))

    return get_mix_set(con, int(set_id), active_eq=active_eq, prefer_tier=prefer_tier)


def delete_mix_set(con: sqlite3.Connection, set_id: int) -> bool:
    """Elimina un setlist por ID (mix_set_items cae por ON DELETE CASCADE)."""
    with con:
        cur = con.execute("DELETE FROM mix_sets WHERE set_id = ?;", (int(set_id),))
    return cur.rowcount > 0


def optimize_mix_set(
    con: sqlite3.Connection,
    set_id: int,
    *,
    active_eq: EqProfileSpec,
    prefer_tier: str = "flac_archive",
    keep_first: bool = True,
) -> dict[str, Any] | None:
    """Reordena armónicamente un setlist y enlaza automáticamente transiciones guardadas."""
    current = get_mix_set(con, int(set_id), active_eq=active_eq, prefer_tier=prefer_tier)
    if current is None:
        return None

    items = list(current["items"])
    if not items:
        return current

    tracks_seq = [
        it.get("track") or {"track_id": it["track_id"], "audio_features": {}, "language": "unknown"}
        for it in items
    ]
    opt = optimize_setlist_order(tracks_seq, keep_first=keep_first)
    ordered_indices: list[int] = opt["ordered_indices"]
    reordered_items = [dict(items[idx]) for idx in ordered_indices]

    updated_payload_items: list[dict[str, Any]] = []
    for idx, item in enumerate(reordered_items):
        entry = {
            "track_id": item["track_id"],
            "transition_id": None,
            "out_point_sec": None,
            "in_point_sec": None,
            "crossfade_sec": None,
            "overlap_bars": None,
            "transition_preset": None,
            "deck_a_curve_json": None,
            "deck_b_curve_json": None,
            "bass_swap": None,
            "bpm_sync": None,
        }
        if idx < len(reordered_items) - 1:
            next_item = reordered_items[idx + 1]
            tr_row = _find_latest_transition_for_pair(
                con,
                int(item["track_id"]),
                int(next_item["track_id"]),
            )
            if tr_row is not None:
                entry.update(
                    {
                        "transition_id": int(tr_row["id"]),
                        "out_point_sec": float(tr_row["out_point_sec"]),
                        "in_point_sec": float(tr_row["in_point_sec"]),
                        "crossfade_sec": float(tr_row["crossfade_sec"]),
                        "overlap_bars": int(tr_row["overlap_bars"]),
                        "transition_preset": str(tr_row["transition_preset"]),
                        "deck_a_curve_json": tr_row["deck_a_curve_json"],
                        "deck_b_curve_json": tr_row["deck_b_curve_json"],
                        "bass_swap": bool(int(tr_row["bass_swap"])),
                        "bpm_sync": bool(int(tr_row["bpm_sync"])),
                    }
                )
        updated_payload_items.append(entry)

    now_iso = _utc_now_iso()
    with con:
        _replace_set_items(con, int(set_id), updated_payload_items)
        con.execute(
            "UPDATE mix_sets SET updated_at = ? WHERE set_id = ?;",
            (now_iso, int(set_id)),
        )

    return get_mix_set(con, int(set_id), active_eq=active_eq, prefer_tier=prefer_tier)
