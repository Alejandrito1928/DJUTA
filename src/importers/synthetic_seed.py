"""Generador de datos sintéticos idénticos al formato oficial de Spotify y Pano Scrobbler."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _spotify_entry(
    *,
    ts: str,
    ms_played: int,
    track_name: str | None = None,
    artist_name: str | None = None,
    album_name: str | None = None,
    track_uri: str | None = None,
    episode_name: str | None = None,
    episode_show_name: str | None = None,
    episode_uri: str | None = None,
    platform: str = "android",
    reason_start: str = "trackdone",
    reason_end: str = "trackdone",
    shuffle: bool = False,
    skipped: bool = False,
    offline: bool = False,
) -> dict[str, Any]:
    return {
        "ts": ts,
        "platform": platform,
        "ms_played": ms_played,
        "conn_country": "ES",
        "master_metadata_track_name": track_name,
        "master_metadata_album_artist_name": artist_name,
        "master_metadata_album_album_name": album_name,
        "spotify_track_uri": track_uri,
        "episode_name": episode_name,
        "episode_show_name": episode_show_name,
        "spotify_episode_uri": episode_uri,
        "reason_start": reason_start,
        "reason_end": reason_end,
        "shuffle": shuffle,
        "skipped": skipped,
        "offline": offline,
    }


def generate_synthetic_dataset(output_dir: Path) -> dict[str, Path]:
    """Genera archivos JSON de Spotify Extended History y CSV/JSONL de Pano Scrobbler."""
    output_dir.mkdir(parents=True, exist_ok=True)
    events: list[dict[str, Any]] = []
    base_dt = datetime(2026, 10, 1, 10, 0, 0, tzinfo=timezone.utc)
    offset_min = 0

    def next_ts(step_minutes: int = 10) -> str:
        nonlocal offset_min
        dt = base_dt + timedelta(minutes=offset_min)
        offset_min += step_minutes
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Unificación multi-URI: "Midnight City" en álbum original y edición remasterizada (4 * 240000 = 960000 ms)
    for _ in range(2):
        events.append(
            _spotify_entry(
                ts=next_ts(),
                ms_played=240000,
                track_name="Midnight City",
                artist_name="M83",
                album_name="Hurry Up, We're Dreaming",
                track_uri="spotify:track:SYNTHM83ORIG0000000001",
                platform="windows",
            )
        )
    for _ in range(2):
        events.append(
            _spotify_entry(
                ts=next_ts(),
                ms_played=240000,
                track_name="Midnight City - Remastered 2021",
                artist_name="M83",
                album_name="Hurry Up, We're Dreaming (Deluxe)",
                track_uri="spotify:track:SYNTHM83RMST0000000002",
                platform="android",
            )
        )

    # 2. Música normal adicional: Daft Punk (900000 + 540000 = 1440000 ms)
    for _ in range(3):
        events.append(
            _spotify_entry(
                ts=next_ts(),
                ms_played=300000,
                track_name="Digital Love",
                artist_name="Daft Punk",
                album_name="Discovery",
                track_uri="spotify:track:SYNTHDPDL0000000000001",
                platform="windows",
            )
        )
    for _ in range(2):
        events.append(
            _spotify_entry(
                ts=next_ts(),
                ms_played=270000,
                track_name="Instant Crush",
                artist_name="Daft Punk",
                album_name="Random Access Memories",
                track_uri="spotify:track:SYNTHDPIC0000000000002",
                platform="android",
            )
        )

    # 3. Rage skips (<15s) + 1 escucha completa para superar umbral HAVING COUNT(*) >= 5
    # Suma = 3000+4500+6000+7500+9000 + 180000 = 210000 ms
    for ms in (3000, 4500, 6000, 7500, 9000):
        events.append(
            _spotify_entry(
                ts=next_ts(2),
                ms_played=ms,
                track_name="Skip Me Fast",
                artist_name="Noise Poppers",
                album_name="Static Rush",
                track_uri="spotify:track:SYNTHSKIP0000000000001",
                platform="android",
                reason_start="fwdbtn",
                reason_end="fwdbtn",
                shuffle=True,
                skipped=True,
            )
        )
    events.append(
        _spotify_entry(
            ts=next_ts(10),
            ms_played=180000,
            track_name="Skip Me Fast",
            artist_name="Noise Poppers",
            album_name="Static Rush",
            track_uri="spotify:track:SYNTHSKIP0000000000001",
            platform="windows",
            reason_start="clickrow",
            reason_end="trackdone",
            skipped=False,
        )
    )

    # 4. Piano de estudio para probar exclusión del Wrapped: 15 * 240000 = 3600000 ms (1.00 h)
    for _ in range(8):
        events.append(
            _spotify_entry(
                ts=next_ts(15),
                ms_played=240000,
                track_name="Nocturne for Study",
                artist_name="Calm Piano Studio",
                album_name="Deep Focus Study Piano",
                track_uri="spotify:track:SYNTHPIANO000000000001",
                platform="windows",
                offline=True,
            )
        )
    for _ in range(7):
        events.append(
            _spotify_entry(
                ts=next_ts(15),
                ms_played=240000,
                track_name="Soft Keys Focus",
                artist_name="Calm Piano Studio",
                album_name="Deep Focus Study Piano",
                track_uri="spotify:track:SYNTHPIANO000000000002",
                platform="windows",
                offline=True,
            )
        )

    # 5. Episodio de pódcast (600000 ms)
    events.append(
        _spotify_entry(
            ts=next_ts(30),
            ms_played=600000,
            episode_name="SQL 3FN en la vida real",
            episode_show_name="ASIR Cast",
            episode_uri="spotify:episode:SYNTHPOD000000000001",
            platform="android",
        )
    )

    spotify_json_path = output_dir / "Streaming_History_Audio_2026_0.json"
    spotify_json_path.write_text(
        json.dumps(events, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 6. Scrobbles de ejemplo de Pano Scrobbler (JSONL y CSV equivalentes)
    pano_rows = [
        {
            "ts": "2026-10-20T14:00:00Z",
            "artist": "M83",
            "track": "Midnight City",
            "album": "Hurry Up, We're Dreaming",
            "duration_ms": 240000,
        },
        {
            "ts": "2026-10-20T14:05:00Z",
            "artist": "Kavinsky",
            "track": "Nightcall",
            "album": "OutRun",
            "duration_ms": 258000,
        },
        {
            "ts": "2026-10-20T15:00:00Z",
            "artist": "Calm Piano Studio",
            "track": "Nocturne for Study",
            "album": "Deep Focus Study Piano",
            "duration_ms": 240000,
        },
    ]

    pano_jsonl_path = output_dir / "pano_scrobbles_2026.jsonl"
    pano_jsonl_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in pano_rows) + "\n",
        encoding="utf-8",
    )

    pano_csv_path = output_dir / "pano_scrobbles_2026.csv"
    with pano_csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["ts", "artist", "track", "album", "duration_ms"],
        )
        writer.writeheader()
        writer.writerows(pano_rows)

    return {
        "spotify_json": spotify_json_path,
        "pano_jsonl": pano_jsonl_path,
        "pano_csv": pano_csv_path,
    }
