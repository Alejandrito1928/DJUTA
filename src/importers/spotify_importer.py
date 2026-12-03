"""Importador idempotente para Spotify Extended Streaming History."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.importers.catalog_resolver import (
    compute_event_dedup_signature,
    compute_file_sha256,
    get_or_create_device,
    resolve_or_create_track,
)
from src.importers.exclusions import evaluate_listening_mode


@dataclass(frozen=True)
class ImportResult:
    """Resumen auditable de un lote de importación."""

    source_filename: str
    batch_id: int | None
    already_imported: bool
    rows_read: int
    rows_inserted: int
    rows_deduplicated: int
    rows_skipped_invalid: int


def normalize_utc_timestamp(raw_ts: str) -> str:
    """Normaliza timestamps ISO-8601 a formato canónico YYYY-MM-DDTHH:MM:SSZ."""
    cleaned = raw_ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _map_spotify_device(con: sqlite3.Connection, raw_platform: str | None) -> int:
    plat = (raw_platform or "").strip().lower()
    if "android" in plat:
        return get_or_create_device(
            con,
            device_slug="spotify-android",
            device_name="Spotify Android",
            platform="android",
            device_kind="mobile",
        )
    if "windows" in plat:
        return get_or_create_device(
            con,
            device_slug="spotify-windows",
            device_name="Spotify Windows",
            platform="windows",
            device_kind="laptop",
        )
    if "linux" in plat:
        return get_or_create_device(
            con,
            device_slug="spotify-linux",
            device_name="Spotify Linux",
            platform="linux",
            device_kind="laptop",
        )
    if "ios" in plat or "iphone" in plat or "ipad" in plat:
        kind = "tablet" if "ipad" in plat else "mobile"
        return get_or_create_device(
            con,
            device_slug=f"spotify-{kind}",
            device_name=f"Spotify iOS ({kind})",
            platform="other",
            device_kind=kind,
        )
    return get_or_create_device(
        con,
        device_slug="spotify-legacy",
        device_name="Spotify Legacy Client",
        platform="spotify_legacy",
        device_kind="unknown",
    )


def import_spotify_extended_file(
    con: sqlite3.Connection,
    json_path: Path,
    local_tz_offset_min: int = 60,
) -> ImportResult:
    """Importa un archivo Streaming_History_Audio_*.json de forma transaccional e idempotente."""
    file_sha256 = compute_file_sha256(json_path)
    existing = con.execute(
        "SELECT batch_id, rows_read FROM import_batches WHERE file_sha256 = ?;",
        (file_sha256,),
    ).fetchone()
    if existing is not None:
        rows_read = int(existing["rows_read"])
        return ImportResult(
            source_filename=json_path.name,
            batch_id=int(existing["batch_id"]),
            already_imported=True,
            rows_read=rows_read,
            rows_inserted=0,
            rows_deduplicated=rows_read,
            rows_skipped_invalid=0,
        )

    payload: Any = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"El JSON de Spotify debe contener una lista de eventos: {json_path}")

    rows_read = len(payload)
    rows_inserted = 0
    rows_deduplicated = 0
    rows_skipped_invalid = 0

    with con:
        cur_batch = con.execute(
            """
            INSERT INTO import_batches (
                source_kind, source_filename, file_sha256, rows_read, rows_inserted, rows_deduplicated
            )
            VALUES ('spotify_extended_history', ?, ?, ?, 0, 0);
            """,
            (json_path.name, file_sha256, rows_read),
        )
        batch_id = int(cur_batch.lastrowid)

        for entry in payload:
            if not isinstance(entry, dict) or not entry.get("ts"):
                rows_skipped_invalid += 1
                continue

            track_name = entry.get("master_metadata_track_name")
            artist_name = entry.get("master_metadata_album_artist_name")
            album_name = entry.get("master_metadata_album_album_name")
            track_uri = entry.get("spotify_track_uri")

            episode_name = entry.get("episode_name")
            episode_show = entry.get("episode_show_name")
            episode_uri = entry.get("spotify_episode_uri")

            if track_name and artist_name:
                media_kind = "music"
                title = str(track_name)
                artist = str(artist_name)
                album = str(album_name) if album_name else None
                ext_uri = str(track_uri) if track_uri else None
            elif episode_name and episode_show:
                media_kind = "podcast_episode"
                title = str(episode_name)
                artist = str(episode_show)
                album = str(episode_show)
                ext_uri = str(episode_uri) if episode_uri else None
            else:
                rows_skipped_invalid += 1
                continue

            played_at_utc = normalize_utc_timestamp(str(entry["ts"]))
            ms_played = max(0, int(entry.get("ms_played") or 0))
            device_id = _map_spotify_device(con, entry.get("platform"))
            track_id = resolve_or_create_track(
                con,
                title=title,
                artist_name=artist,
                album_title=album,
                spotify_uri=ext_uri,
                media_kind=media_kind,
            )

            listening_mode = (
                evaluate_listening_mode(
                    con,
                    artist_name=artist,
                    album_title=album or "",
                    track_title=title,
                )
                if media_kind == "music"
                else "normal"
            )

            dedup_sig = compute_event_dedup_signature(
                played_at_utc,
                track_id,
                ms_played,
                "spotify_extended",
            )

            cur = con.execute(
                """
                INSERT OR IGNORE INTO play_events (
                    track_id, device_id, import_batch_id, played_at_utc,
                    local_tz_offset_min, ms_played, listening_mode,
                    telemetry_source, reason_start, reason_end,
                    is_skipped, is_shuffle, is_offline, dedup_signature
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'spotify_extended', ?, ?, ?, ?, ?, ?);
                """,
                (
                    track_id,
                    device_id,
                    batch_id,
                    played_at_utc,
                    local_tz_offset_min,
                    ms_played,
                    listening_mode,
                    entry.get("reason_start"),
                    entry.get("reason_end"),
                    1 if entry.get("skipped") else 0,
                    1 if entry.get("shuffle") else 0,
                    1 if entry.get("offline") else 0,
                    dedup_sig,
                ),
            )
            if cur.rowcount == 1:
                rows_inserted += 1
            else:
                rows_deduplicated += 1

        con.execute(
            """
            UPDATE import_batches
            SET rows_inserted = ?, rows_deduplicated = ?
            WHERE batch_id = ?;
            """,
            (rows_inserted, rows_deduplicated, batch_id),
        )

    return ImportResult(
        source_filename=json_path.name,
        batch_id=batch_id,
        already_imported=False,
        rows_read=rows_read,
        rows_inserted=rows_inserted,
        rows_deduplicated=rows_deduplicated,
        rows_skipped_invalid=rows_skipped_invalid,
    )


def import_spotify_extended_dir(
    con: sqlite3.Connection,
    dir_path: Path,
    local_tz_offset_min: int = 60,
) -> list[ImportResult]:
    """Importa todos los JSON de historial ampliado en un directorio ordenados por nombre."""
    results: list[ImportResult] = []
    for json_path in sorted(dir_path.glob("*.json")):
        results.append(
            import_spotify_extended_file(
                con,
                json_path,
                local_tz_offset_min=local_tz_offset_min,
            )
        )
    return results
