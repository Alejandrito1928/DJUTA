"""Importador idempotente para registros locales de Pano Scrobbler (JSONL / CSV)."""

from __future__ import annotations

import csv
import json
import sqlite3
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
from src.importers.spotify_importer import ImportResult, normalize_utc_timestamp

DEFAULT_PANO_DURATION_MS = 180000


def _parse_pano_timestamp(raw_value: Any) -> str:
    if isinstance(raw_value, (int, float)):
        epoch = float(raw_value)
        if epoch > 10_000_000_000:
            epoch /= 1000.0
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    text = str(raw_value).strip()
    if text.isdigit():
        epoch = float(text)
        if epoch > 10_000_000_000:
            epoch /= 1000.0
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return normalize_utc_timestamp(text)


def _read_pano_rows(file_path: Path) -> list[dict[str, Any]]:
    suffix = file_path.suffix.lower()
    if suffix == ".jsonl":
        rows: list[dict[str, Any]] = []
        for line in file_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    rows.append(obj)
        return rows

    if suffix == ".csv":
        with file_path.open("r", encoding="utf-8", newline="") as fh:
            return [dict(row) for row in csv.DictReader(fh)]

    raise ValueError(f"Formato no soportado para Pano Scrobbler (usa .jsonl o .csv): {file_path}")


def _extract_ms_played(row: dict[str, Any]) -> int:
    if row.get("ms_played") not in (None, ""):
        return max(0, int(float(row["ms_played"])))
    if row.get("duration_ms") not in (None, ""):
        return max(0, int(float(row["duration_ms"])))
    if row.get("duration") not in (None, ""):
        raw = float(row["duration"])
        return max(0, int(raw if raw > 1000 else raw * 1000))
    return DEFAULT_PANO_DURATION_MS


def import_pano_file(
    con: sqlite3.Connection,
    file_path: Path,
    local_tz_offset_min: int = 60,
) -> ImportResult:
    """Importa scrobbles offline de Pano Scrobbler (.jsonl/.csv) sin duplicados."""
    file_sha256 = compute_file_sha256(file_path)
    existing = con.execute(
        "SELECT batch_id, rows_read FROM import_batches WHERE file_sha256 = ?;",
        (file_sha256,),
    ).fetchone()
    if existing is not None:
        rows_read = int(existing["rows_read"])
        return ImportResult(
            source_filename=file_path.name,
            batch_id=int(existing["batch_id"]),
            already_imported=True,
            rows_read=rows_read,
            rows_inserted=0,
            rows_deduplicated=rows_read,
            rows_skipped_invalid=0,
        )

    rows = _read_pano_rows(file_path)
    rows_read = len(rows)
    rows_inserted = 0
    rows_deduplicated = 0
    rows_skipped_invalid = 0

    with con:
        cur_batch = con.execute(
            """
            INSERT INTO import_batches (
                source_kind, source_filename, file_sha256, rows_read, rows_inserted, rows_deduplicated
            )
            VALUES ('pano_scrobbler', ?, ?, ?, 0, 0);
            """,
            (file_path.name, file_sha256, rows_read),
        )
        batch_id = int(cur_batch.lastrowid)

        device_id = get_or_create_device(
            con,
            device_slug="samsung-android",
            device_name="Samsung Galaxy Android",
            platform="android",
            device_kind="mobile",
        )

        for row in rows:
            raw_ts = row.get("ts") or row.get("timestamp") or row.get("time")
            artist = (row.get("artist") or row.get("artist_name") or "").strip()
            track = (row.get("track") or row.get("track_name") or row.get("title") or "").strip()
            album = (row.get("album") or row.get("album_name") or "").strip() or None

            if not raw_ts or not artist or not track:
                rows_skipped_invalid += 1
                continue

            played_at_utc = _parse_pano_timestamp(raw_ts)
            ms_played = _extract_ms_played(row)
            track_id = resolve_or_create_track(
                con,
                title=track,
                artist_name=artist,
                album_title=album,
                media_kind="music",
                duration_ms=ms_played if ms_played > 0 else None,
            )

            listening_mode = evaluate_listening_mode(
                con,
                artist_name=artist,
                album_title=album or "",
                track_title=track,
            )

            dedup_sig = compute_event_dedup_signature(
                played_at_utc,
                track_id,
                ms_played,
                "pano_scrobbler",
            )

            cur = con.execute(
                """
                INSERT OR IGNORE INTO play_events (
                    track_id, device_id, import_batch_id, played_at_utc,
                    local_tz_offset_min, ms_played, track_duration_ms_snapshot,
                    listening_mode, telemetry_source, reason_start, reason_end,
                    is_skipped, is_shuffle, is_offline, dedup_signature
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pano_scrobbler', 'trackdone', 'trackdone', 0, 0, 1, ?);
                """,
                (
                    track_id,
                    device_id,
                    batch_id,
                    played_at_utc,
                    local_tz_offset_min,
                    ms_played,
                    ms_played if ms_played > 0 else None,
                    listening_mode,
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
        source_filename=file_path.name,
        batch_id=batch_id,
        already_imported=False,
        rows_read=rows_read,
        rows_inserted=rows_inserted,
        rows_deduplicated=rows_deduplicated,
        rows_skipped_invalid=rows_skipped_invalid,
    )
