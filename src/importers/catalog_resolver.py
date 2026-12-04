"""Resolución de entidades canónicas (artistas, álbumes, tracks, dispositivos) en 3FN."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

_EDITION_SUFFIX_RE = re.compile(
    r"""
    (?:\s*[-–—]\s*|\s*[\(\[]\s*)
    (?:
        \d{4}\s+remaster(?:ed)?
        |remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?
        |deluxe(?:\s+edition)?
        |expanded(?:\s+edition)?
        |anniversary(?:\s+edition)?
        |special(?:\s+edition)?
        |single\s+version
        |album\s+version
        |radio\s+edit
        |mono(?:\s+version)?
        |stereo(?:\s+version)?
    )
    \s*[\)\]]?
    \s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)

_WHITESPACE_RE = re.compile(r"\s+")


def compute_file_sha256(file_path: Path) -> str:
    """Calcula SHA-256 en lectura por bloques para deduplicación de lotes."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def compute_event_dedup_signature(
    played_at_utc: str,
    track_id: int,
    ms_played: int,
    telemetry_source: str,
) -> str:
    """Genera firma SHA-256 determinista única por evento de reproducción."""
    payload = f"{played_at_utc}|{track_id}|{ms_played}|{telemetry_source}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_text(raw: str) -> str:
    """Normaliza espacios y minúsculas para emparejamiento canónico."""
    return _WHITESPACE_RE.sub(" ", raw.strip()).lower()


def canonicalize_title(raw_title: str) -> str:
    """Elimina sufijos de reedición/remaster al final del título conservando el original."""
    cleaned = _WHITESPACE_RE.sub(" ", raw_title.strip())
    while True:
        candidate = _EDITION_SUFFIX_RE.sub("", cleaned).strip(" -–—")
        if not candidate or candidate == cleaned:
            break
        cleaned = candidate
    return cleaned or raw_title.strip()


def build_pano_signature(artist_name: str, track_title: str) -> str:
    """Construye clave estable artista::titulo_canonico para cruzar Spotify y móvil."""
    norm_artist = normalize_text(artist_name)
    norm_title = normalize_text(canonicalize_title(track_title))
    return f"{norm_artist}::{norm_title}"


def get_or_create_device(
    con: sqlite3.Connection,
    *,
    device_slug: str,
    device_name: str,
    platform: str,
    device_kind: str,
) -> int:
    """Obtiene o registra un dispositivo de forma idempotente y segura ante concurrencia."""
    row = con.execute(
        "SELECT device_id FROM devices WHERE device_slug = ?;",
        (device_slug,),
    ).fetchone()
    if row is not None:
        return int(row[0])

    con.execute(
        """
        INSERT OR IGNORE INTO devices (device_slug, device_name, platform, device_kind)
        VALUES (?, ?, ?, ?);
        """,
        (device_slug, device_name, platform, device_kind),
    )
    created = con.execute(
        "SELECT device_id FROM devices WHERE device_slug = ?;",
        (device_slug,),
    ).fetchone()
    if created is None:
        raise RuntimeError(f"No se pudo resolver ni crear el dispositivo: {device_slug}")
    return int(created[0])


def get_or_create_artist(
    con: sqlite3.Connection,
    canonical_name: str,
    *,
    is_podcast_show: int = 0,
) -> int:
    """Obtiene o inserta un artista canónico (búsqueda insensible a mayúsculas)."""
    clean_name = _WHITESPACE_RE.sub(" ", canonical_name.strip()) or "Unknown Artist"
    row = con.execute(
        "SELECT artist_id FROM artists WHERE lower(canonical_name) = lower(?) LIMIT 1;",
        (clean_name,),
    ).fetchone()
    if row is not None:
        return int(row[0])

    cur = con.execute(
        """
        INSERT INTO artists (canonical_name, is_podcast_show)
        VALUES (?, ?);
        """,
        (clean_name, is_podcast_show),
    )
    return int(cur.lastrowid)


def get_or_create_album(
    con: sqlite3.Connection,
    album_title: str,
    primary_artist_id: int | None,
    *,
    album_type: str = "album",
) -> int:
    """Obtiene o inserta un álbum asociado a un artista primario."""
    clean_title = _WHITESPACE_RE.sub(" ", album_title.strip())
    if primary_artist_id is None:
        row = con.execute(
            """
            SELECT album_id FROM albums
            WHERE lower(album_title) = lower(?) AND primary_artist_id IS NULL
            LIMIT 1;
            """,
            (clean_title,),
        ).fetchone()
    else:
        row = con.execute(
            """
            SELECT album_id FROM albums
            WHERE lower(album_title) = lower(?) AND primary_artist_id = ?
            LIMIT 1;
            """,
            (clean_title, primary_artist_id),
        ).fetchone()

    if row is not None:
        return int(row[0])

    cur = con.execute(
        """
        INSERT INTO albums (album_title, primary_artist_id, album_type)
        VALUES (?, ?, ?);
        """,
        (clean_title, primary_artist_id, album_type),
    )
    return int(cur.lastrowid)


def link_album_track(con: sqlite3.Connection, album_id: int, track_id: int) -> None:
    """Vincula un track a un álbum asignando track_number correlativo sin colisiones."""
    exists = con.execute(
        "SELECT 1 FROM album_tracks WHERE album_id = ? AND track_id = ? LIMIT 1;",
        (album_id, track_id),
    ).fetchone()
    if exists is not None:
        return

    next_num_row = con.execute(
        """
        SELECT COALESCE(MAX(track_number), 0) + 1
        FROM album_tracks
        WHERE album_id = ? AND disc_number = 1;
        """,
        (album_id,),
    ).fetchone()
    next_num = int(next_num_row[0])

    con.execute(
        """
        INSERT INTO album_tracks (album_id, track_id, disc_number, track_number)
        VALUES (?, ?, 1, ?);
        """,
        (album_id, track_id, next_num),
    )


def _ensure_album_link(
    con: sqlite3.Connection,
    *,
    track_id: int,
    artist_name: str,
    album_title: str | None,
    media_kind: str,
) -> None:
    if not album_title or not album_title.strip():
        return
    is_podcast = 1 if media_kind == "podcast_episode" else 0
    album_type = "podcast_series" if media_kind == "podcast_episode" else "album"
    artist_id = get_or_create_artist(con, artist_name, is_podcast_show=is_podcast)
    album_id = get_or_create_album(con, album_title, artist_id, album_type=album_type)
    link_album_track(con, album_id, track_id)


def resolve_or_create_track(
    con: sqlite3.Connection,
    *,
    title: str,
    artist_name: str,
    album_title: str | None = None,
    spotify_uri: str | None = None,
    media_kind: str = "music",
    duration_ms: int | None = None,
) -> int:
    """Resuelve un track canónico unificando múltiples URIs y firmas cross-fuente."""
    clean_uri = spotify_uri.strip() if spotify_uri else None
    clean_album = album_title.strip() if album_title else None
    valid_duration = duration_ms if (duration_ms is not None and duration_ms > 0) else None

    # 1. Búsqueda directa por spotify_uri
    if clean_uri:
        row = con.execute(
            """
            SELECT track_id FROM track_external_ids
            WHERE provider = 'spotify_uri' AND external_key = ?
            LIMIT 1;
            """,
            (clean_uri,),
        ).fetchone()
        if row is not None:
            track_id = int(row[0])
            _ensure_album_link(
                con,
                track_id=track_id,
                artist_name=artist_name,
                album_title=clean_album,
                media_kind=media_kind,
            )
            return track_id

    # 2. Búsqueda por firma canónica artista::titulo (cruza remasters y Pano Scrobbler)
    pano_sig = build_pano_signature(artist_name, title)
    sig_row = con.execute(
        """
        SELECT track_id FROM track_external_ids
        WHERE provider = 'pano_signature' AND external_key = ?
        LIMIT 1;
        """,
        (pano_sig,),
    ).fetchone()
    if sig_row is not None:
        track_id = int(sig_row[0])
        if clean_uri:
            con.execute(
                """
                INSERT OR IGNORE INTO track_external_ids (provider, external_key, track_id)
                VALUES ('spotify_uri', ?, ?);
                """,
                (clean_uri, track_id),
            )
        if valid_duration is not None:
            con.execute(
                """
                UPDATE tracks
                SET duration_ms_canonical = COALESCE(duration_ms_canonical, ?)
                WHERE track_id = ?;
                """,
                (valid_duration, track_id),
            )
        _ensure_album_link(
            con,
            track_id=track_id,
            artist_name=artist_name,
            album_title=clean_album,
            media_kind=media_kind,
        )
        return track_id

    # 3. Creación de nuevo track canónico + artista primario + álbum + identificadores
    is_podcast = 1 if media_kind == "podcast_episode" else 0
    artist_id = get_or_create_artist(con, artist_name, is_podcast_show=is_podcast)
    canon_title = canonicalize_title(title)

    cur = con.execute(
        """
        INSERT INTO tracks (canonical_title, duration_ms_canonical, media_kind)
        VALUES (?, ?, ?);
        """,
        (canon_title, valid_duration, media_kind),
    )
    track_id = int(cur.lastrowid)

    primary_role = "host" if media_kind == "podcast_episode" else "primary"
    con.execute(
        """
        INSERT OR IGNORE INTO track_artists (track_id, artist_id, artist_role, billing_order)
        VALUES (?, ?, ?, 1);
        """,
        (track_id, artist_id, primary_role),
    )

    # Si es podcast también insertamos rol 'primary' para que v_play_events_enriched resuelva artista
    if primary_role != "primary":
        con.execute(
            """
            INSERT OR IGNORE INTO track_artists (track_id, artist_id, artist_role, billing_order)
            VALUES (?, ?, 'primary', 1);
            """,
            (track_id, artist_id),
        )

    con.execute(
        """
        INSERT OR IGNORE INTO track_external_ids (provider, external_key, track_id)
        VALUES ('pano_signature', ?, ?);
        """,
        (pano_sig, track_id),
    )
    if clean_uri:
        con.execute(
            """
            INSERT OR IGNORE INTO track_external_ids (provider, external_key, track_id)
            VALUES ('spotify_uri', ?, ?);
            """,
            (clean_uri, track_id),
        )

    _ensure_album_link(
        con,
        track_id=track_id,
        artist_name=artist_name,
        album_title=clean_album,
        media_kind=media_kind,
    )
    return track_id
