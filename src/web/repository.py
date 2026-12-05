"""Repositorio SQLite 3FN para consultas del reproductor DJUTA.FM y telemetría."""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.importers.catalog_resolver import (
    compute_event_dedup_signature,
    get_or_create_device,
)
from src.importers.exclusions import evaluate_listening_mode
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
    """Devuelve contadores rápidos del estado de la biblioteca local."""
    tracks_count = int(con.execute("SELECT COUNT(*) FROM tracks;").fetchone()[0])
    playable_tracks_count = int(
        con.execute(
            "SELECT COUNT(DISTINCT track_id) FROM audio_files WHERE is_available = 1;"
        ).fetchone()[0]
    )
    albums_count = int(con.execute("SELECT COUNT(*) FROM albums;").fetchone()[0])
    macro_genres_count = int(con.execute("SELECT COUNT(*) FROM macro_genres;").fetchone()[0])
    play_events_count = int(con.execute("SELECT COUNT(*) FROM play_events;").fetchone()[0])
    return {
        "tracks_count": tracks_count,
        "playable_tracks_count": playable_tracks_count,
        "albums_count": albums_count,
        "macro_genres_count": macro_genres_count,
        "play_events_count": play_events_count,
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


def _fetch_track_genres_map(con: sqlite3.Connection, track_ids: list[int]) -> dict[int, list[str]]:
    if not track_ids:
        return {}
    placeholders = ",".join("?" for _ in track_ids)
    rows = con.execute(
        f"""
        SELECT tg.track_id, g.genre_name
        FROM track_genres tg
        JOIN genres g ON g.genre_id = tg.genre_id
        WHERE tg.track_id IN ({placeholders})
        ORDER BY tg.track_id ASC, g.genre_name ASC;
        """,
        track_ids,
    ).fetchall()
    result: dict[int, list[str]] = {}
    for row in rows:
        result.setdefault(int(row["track_id"]), []).append(str(row["genre_name"]))
    return result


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
    genres_map = _fetch_track_genres_map(con, track_ids)
    audio_map = _fetch_best_audio_map(con, track_ids, prefer_tier=prefer_tier)
    album_map = _fetch_canonical_album_map(con, track_ids)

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
                "media_kind": str(row["media_kind"]),
                "exclude_from_wrapped": bool(int(row["exclude_from_wrapped"])),
                "exclude_from_stats": bool(int(row["exclude_from_wrapped"])),
                "macro_genre_slug": row["macro_genre_slug"],
                "macro_genre_name": row["macro_genre_name"],
                "is_study_background": bool(int(row["is_study_background"] or 0)),
                "genres": genres_map.get(tid, []),
                "palette": _build_palette(row),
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
            t.language_code, t.cover_hash, t.macro_genre_slug, t.media_kind, t.exclude_from_wrapped,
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
    album_id: int | None = None,
    artist: str | None = None,
    album: str | None = None,
    camelot: str | None = None,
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
    if album_id is not None:
        where_clauses.append(
            "EXISTS (SELECT 1 FROM album_tracks at WHERE at.track_id = t.track_id AND at.album_id = ?)"
        )
        params.append(album_id)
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
        SELECT
            t.track_id, t.canonical_title, t.original_release_year, t.duration_ms_canonical,
            t.language_code, t.cover_hash, t.macro_genre_slug, t.media_kind, t.exclude_from_wrapped,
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
        LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
        LEFT JOIN cover_artworks ca ON ca.cover_hash = t.cover_hash
        LEFT JOIN track_audio_features taf ON taf.track_id = t.track_id
        LEFT JOIN camelot_keys ck ON ck.camelot_code = taf.camelot_code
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

    albums_where = (
        "WHERE EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = at.track_id AND af.is_available = 1)"
        if playable_only
        else ""
    )
    album_rows = con.execute(
        f"""
        SELECT DISTINCT al.album_title
        FROM album_tracks at
        JOIN albums al ON al.album_id = at.album_id
        {albums_where}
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

    return {
        "artists": [str(r["canonical_name"]) for r in artist_rows],
        "albums": [str(r["album_title"]) for r in album_rows],
        "camelot_keys": [str(r["camelot_code"]) for r in camelot_rows],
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
        """
        SELECT
            t.track_id, t.canonical_title, t.original_release_year, t.duration_ms_canonical,
            t.language_code, t.cover_hash, t.macro_genre_slug, t.media_kind, t.exclude_from_wrapped,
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
        LEFT JOIN macro_genres mg ON mg.macro_genre_slug = t.macro_genre_slug
        LEFT JOIN cover_artworks ca ON ca.cover_hash = t.cover_hash
        LEFT JOIN track_audio_features taf ON taf.track_id = t.track_id
        LEFT JOIN camelot_keys ck ON ck.camelot_code = taf.camelot_code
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
    """Lista álbumes con conteo de pistas disponibles y paleta asociada."""
    where_clauses: list[str] = ["1 = 1"]
    params: list[Any] = []

    if playable_only:
        where_clauses.append(
            """
            EXISTS (
                SELECT 1
                FROM album_tracks at
                JOIN audio_files af ON af.track_id = at.track_id AND af.is_available = 1
                WHERE at.album_id = al.album_id
            )
            """
        )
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
        SELECT
            al.album_id, al.album_title, al.album_type, al.release_year,
            al.cover_hash,
            ar.canonical_name AS primary_artist,
            ca.dominant_hex, ca.accent_hex, ca.bg_dark_hex, ca.text_contrast_hex,
            COUNT(DISTINCT at.track_id) AS track_count,
            COUNT(DISTINCT CASE WHEN af.is_available = 1 THEN at.track_id END) AS playable_track_count
        FROM albums al
        LEFT JOIN artists ar ON ar.artist_id = al.primary_artist_id
        LEFT JOIN cover_artworks ca ON ca.cover_hash = al.cover_hash
        LEFT JOIN album_tracks at ON at.album_id = al.album_id
        LEFT JOIN audio_files af ON af.track_id = at.track_id
        WHERE {where_sql}
        GROUP BY al.album_id
        ORDER BY lower(al.album_title) ASC, al.album_id ASC;
        """,
        params,
    ).fetchall()

    items = [
        {
            "album_id": int(r["album_id"]),
            "album_title": str(r["album_title"]),
            "album_type": str(r["album_type"]),
            "release_year": int(r["release_year"]) if r["release_year"] is not None else None,
            "primary_artist": str(r["primary_artist"] or "Unknown Artist"),
            "track_count": int(r["track_count"]),
            "playable_track_count": int(r["playable_track_count"]),
            "palette": _build_palette(r),
        }
        for r in rows
    ]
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
               replaygain_track_peak, normalized_gain_db, lrc_rel_posix_path, is_available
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
