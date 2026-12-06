"""Escáner local idempotente con rutas POSIX, ReplayGain/R128, carátulas, LRC y macro-géneros."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import mutagen
import xxhash

from src.analytics.audio_analyzer import (
    ANALYZER_VERSION,
    AudioAnalysisResult,
    AnalyzeBatchResult,
    analyze_pending_tracks,
    parse_initial_key_to_camelot,
    upsert_track_audio_features,
)
from src.analytics.cover_colors import (
    extract_embedded_cover_bytes,
    find_folder_cover_bytes,
    process_and_store_cover,
)
from src.analytics.genre_normalizer import assign_track_genres, split_raw_genres
from src.importers.catalog_resolver import get_or_create_artist, resolve_or_create_track
from src.player.lrc import has_lrc_timestamps, parse_lrc_text, strip_lrc_tags

SUPPORTED_AUDIO_EXTENSIONS: frozenset[str] = frozenset({".opus", ".flac", ".mp3", ".m4a"})

_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2}|2100)\b")
_FLOAT_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}:\d{2}(?:[.:]\d{1,3})?)\]")
_LRC_META_TAG_RE = re.compile(r"^\[[a-zA-Z]{1,6}:[^\]]*\]$")
_FEATURED_SPLIT_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring|with)\s+|\s*[;,&]\s*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LocalScanResult:
    """Resumen auditable de un escaneo incremental de biblioteca local."""

    scan_root: str
    media_root: str
    files_discovered: int
    files_inserted: int
    files_updated: int
    files_moved: int
    files_unchanged: int
    files_marked_unavailable: int
    files_failed: int
    covers_processed: int
    lrc_linked: int
    analysis_batch: AnalyzeBatchResult | None = None


@dataclass(frozen=True)
class ExtractedAudioMetadata:
    """Metadatos normalizados extraídos de un archivo de audio con mutagen."""

    title: str
    primary_artist: str
    featured_artists: tuple[str, ...]
    album_title: str | None
    release_year: int | None
    disc_number: int | None
    track_number: int | None
    duration_ms: int
    codec: str
    bitrate_kbps: int | None
    sample_rate_hz: int
    bit_depth: int | None
    channels: int
    is_true_lossless_source: int
    raw_genres: tuple[str, ...]
    bpm_tag: float | None
    camelot_tag: str | None
    embedded_lyrics: str | None
    r128_track_gain_db: float | None
    replaygain_track_gain_db: float | None
    replaygain_track_peak: float | None
    normalized_gain_db: float | None


def compute_file_xxhash64(file_path: Path) -> str:
    """Calcula huella rápida xxHash64 hexadecimal en lectura por bloques."""
    hasher = xxhash.xxh64()
    with file_path.open("rb") as fh:
        while chunk := fh.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def to_relative_posix(file_path: Path, media_root: Path) -> str:
    """Convierte cualquier ruta del SO a ruta POSIX estrictamente relativa a MEDIA_ROOT."""
    rel = file_path.resolve().relative_to(media_root.resolve())
    return PurePosixPath(*rel.parts).as_posix()


def parse_r128_q78_to_db(raw_value: Any) -> float | None:
    """Convierte R128_TRACK_GAIN (entero Q7.8 de RFC 7845, ref -23 LUFS) a decibelios."""
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if not text:
        return None
    try:
        q78 = int(float(text))
    except ValueError:
        return None
    return round(q78 / 256.0, 4)


def parse_replaygain_db(raw_value: Any) -> float | None:
    """Extrae ganancia en dB desde etiquetas REPLAYGAIN_TRACK_GAIN (ej. '-4.25 dB')."""
    if raw_value is None:
        return None
    match = _FLOAT_RE.search(str(raw_value))
    if not match:
        return None
    try:
        return round(float(match.group(0)), 4)
    except ValueError:
        return None


def parse_replaygain_peak(raw_value: Any) -> float | None:
    """Extrae pico positivo desde REPLAYGAIN_TRACK_PEAK (respetando CHECK > 0.0)."""
    if raw_value is None:
        return None
    match = _FLOAT_RE.search(str(raw_value))
    if not match:
        return None
    try:
        val = float(match.group(0))
        return round(val, 6) if val > 0.0 else None
    except ValueError:
        return None


def compute_normalized_gain_db(
    *,
    codec: str,
    r128_track_gain_db: float | None,
    replaygain_track_gain_db: float | None,
) -> float | None:
    """Unifica ganancia objetivo a -18 LUFS (+5.0 dB sobre RFC 7845 R128 -23 LUFS)."""
    if codec == "opus" and r128_track_gain_db is not None:
        return round(r128_track_gain_db + 5.0, 4)
    if replaygain_track_gain_db is not None:
        return round(replaygain_track_gain_db, 4)
    if r128_track_gain_db is not None:
        return round(r128_track_gain_db + 5.0, 4)
    return None


def _first_tag_values(tags: Any, keys: tuple[str, ...]) -> list[str]:
    if not tags:
        return []
    lower_map: dict[str, Any] = {}
    if hasattr(tags, "keys"):
        for k in tags.keys():
            lower_map[str(k).lower()] = tags[k]

    collected: list[str] = []
    for key in keys:
        val = lower_map.get(key.lower())
        if val is None:
            continue
        items = val if isinstance(val, (list, tuple)) else [val]
        for item in items:
            if hasattr(item, "text"):
                sub = item.text if isinstance(item.text, (list, tuple)) else [item.text]
                for s in sub:
                    txt = str(s).strip()
                    if txt:
                        collected.append(txt)
            else:
                txt = str(item).strip()
                if txt:
                    collected.append(txt)
        if collected:
            return collected
    return collected


def _first_tag_str(tags: Any, keys: tuple[str, ...]) -> str | None:
    vals = _first_tag_values(tags, keys)
    return vals[0] if vals else None


def _parse_int_pair_item(raw: str | None) -> int | None:
    if not raw:
        return None
    head = raw.strip().split("/")[0].strip()
    if head.isdigit():
        val = int(head)
        return val if val >= 1 else None
    return None


def _parse_year(raw: str | None) -> int | None:
    if not raw:
        return None
    match = _YEAR_RE.search(raw)
    if not match:
        return None
    year = int(match.group(1))
    return year if 1500 <= year <= 2100 else None


def _parse_bpm_tag(raw: str | None) -> float | None:
    if not raw:
        return None
    match = _FLOAT_RE.search(raw)
    if not match:
        return None
    try:
        val = float(match.group(0))
    except ValueError:
        return None
    return round(val, 2) if 30.0 <= val <= 300.0 else None


def _split_artists(raw_artists: list[str]) -> tuple[str, tuple[str, ...]]:
    if not raw_artists:
        return "Unknown Artist", ()
    tokens: list[str] = []
    seen: set[str] = set()
    for entry in raw_artists:
        for part in _FEATURED_SPLIT_RE.split(entry):
            cleaned = " ".join(part.strip().split())
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                tokens.append(cleaned)
    if not tokens:
        return "Unknown Artist", ()
    return tokens[0], tuple(tokens[1:])


def _detect_codec(audio_path: Path, audio_obj: Any) -> str:
    ext = audio_path.suffix.lower()
    cls_name = type(audio_obj).__name__.lower() if audio_obj is not None else ""
    if "opus" in cls_name or ext == ".opus":
        return "opus"
    if "flac" in cls_name or ext == ".flac":
        return "flac"
    if "mp3" in cls_name or ext == ".mp3":
        return "mp3"
    if "mp4" in cls_name or ext == ".m4a":
        return "aac"
    if "vorbis" in cls_name or ext == ".ogg":
        return "vorbis"
    return "opus"


def _format_sylt_ms_to_lrc(entries: Any) -> str | None:
    if not isinstance(entries, (list, tuple)):
        return None
    formatted: list[str] = []
    for item in entries:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        txt = str(item[0] or "").strip()
        if not txt:
            continue
        try:
            ms = max(0, int(item[1]))
        except (TypeError, ValueError):
            continue
        mins, rem_ms = divmod(ms, 60000)
        secs, millis = divmod(rem_ms, 1000)
        formatted.append(f"[{mins:02d}:{secs:02d}.{millis:03d}] {txt}")
    return "\n".join(formatted).strip() or None


def _extract_embedded_lyrics(tags: Any) -> str | None:
    if not tags:
        return None
    # ID3 frames (SYLT, TXXX:SYNCEDLYRICS/LYRICS, USLT)
    if hasattr(tags, "getall"):
        for key in list(tags.keys()):
            upper_key = str(key).upper()
            if upper_key.startswith("SYLT"):
                sylt_txt = _format_sylt_ms_to_lrc(getattr(tags[key], "text", None))
                if sylt_txt:
                    return sylt_txt

        txxx_candidates: list[str] = []
        uslt_candidates: list[str] = []
        for key in list(tags.keys()):
            upper_key = str(key).upper()
            if upper_key in ("TXXX:SYNCEDLYRICS", "TXXX:LYRICS"):
                vals = getattr(tags[key], "text", None) or []
                joined = "\n".join(str(v).strip() for v in vals if str(v).strip()).strip()
                if joined:
                    txxx_candidates.append(joined)
            elif upper_key.startswith("USLT"):
                txt = str(getattr(tags[key], "text", "") or "").strip()
                if txt:
                    uslt_candidates.append(txt)

        for cand in (*txxx_candidates, *uslt_candidates):
            if has_lrc_timestamps(cand):
                return cand
        for cand in (*txxx_candidates, *uslt_candidates):
            if cand:
                return cand

    # Vorbis / FLAC / Opus / MP4: priorizar etiquetas sincronizadas si existen
    candidates = _first_tag_values(
        tags,
        ("syncedlyrics", "lyrics", "unsyncedlyrics", "©lyr", "\xa9lyr"),
    )
    for cand in candidates:
        if has_lrc_timestamps(cand):
            return cand
    return candidates[0] if candidates else None


def extract_audio_metadata(audio_path: Path) -> tuple[ExtractedAudioMetadata, Any]:
    """Lee metadatos técnicos, etiquetas de volumen, géneros y letra con mutagen."""
    audio_obj = mutagen.File(str(audio_path), easy=False)
    if audio_obj is None:
        raise ValueError(f"Mutagen no pudo abrir el archivo de audio: {audio_path}")

    info = getattr(audio_obj, "info", None)
    tags = getattr(audio_obj, "tags", None)
    codec = _detect_codec(audio_path, audio_obj)

    length_s = float(getattr(info, "length", 0.0) or 0.0)
    duration_ms = max(1, int(round(length_s * 1000.0)))

    sample_rate_hz = int(getattr(info, "sample_rate", 0) or 0)
    if sample_rate_hz <= 0:
        sample_rate_hz = 48000 if codec == "opus" else 44100

    raw_bitrate = int(getattr(info, "bitrate", 0) or 0)
    bitrate_kbps = max(1, raw_bitrate // 1000) if raw_bitrate > 0 else None

    raw_bps = getattr(info, "bits_per_sample", None)
    bit_depth = int(raw_bps) if raw_bps in (16, 24, 32) else None

    channels = max(1, int(getattr(info, "channels", 2) or 2))
    is_lossless = 1 if codec in ("flac", "wav") else 0

    title = (
        _first_tag_str(tags, ("title", "tit2", "©nam", "\xa9nam"))
        or audio_path.stem
    )
    raw_artist_vals = _first_tag_values(
        tags, ("artist", "tpe1", "©art", "\xa9art", "albumartist", "tpe2", "aart")
    )
    primary_artist, featured_artists = _split_artists(raw_artist_vals)

    album_title = _first_tag_str(tags, ("album", "talb", "©alb", "\xa9alb"))
    release_year = _parse_year(_first_tag_str(tags, ("date", "year", "tdrc", "tyer", "©day", "\xa9day")))

    # MP4 trkn/disk pueden venir como tuplas [(track, total)]
    track_number: int | None = None
    disc_number: int | None = None
    if tags and "trkn" in tags and tags["trkn"]:
        first_trkn = tags["trkn"][0]
        if isinstance(first_trkn, (tuple, list)) and first_trkn and int(first_trkn[0]) >= 1:
            track_number = int(first_trkn[0])
    if track_number is None:
        track_number = _parse_int_pair_item(_first_tag_str(tags, ("tracknumber", "trck")))

    if tags and "disk" in tags and tags["disk"]:
        first_disk = tags["disk"][0]
        if isinstance(first_disk, (tuple, list)) and first_disk and int(first_disk[0]) >= 1:
            disc_number = int(first_disk[0])
    if disc_number is None:
        disc_number = _parse_int_pair_item(_first_tag_str(tags, ("discnumber", "tpos")))

    raw_genre_vals = _first_tag_values(tags, ("genre", "tcon", "©gen", "\xa9gen"))
    raw_genres = tuple(split_raw_genres(raw_genre_vals))

    bpm_tag = _parse_bpm_tag(_first_tag_str(tags, ("bpm", "tbpm", "tmpo")))
    camelot_tag = parse_initial_key_to_camelot(
        _first_tag_str(tags, ("initialkey", "tkey", "key"))
    )
    embedded_lyrics = _extract_embedded_lyrics(tags)

    r128_db = parse_r128_q78_to_db(_first_tag_str(tags, ("r128_track_gain",)))
    rg_db = parse_replaygain_db(
        _first_tag_str(tags, ("replaygain_track_gain", "txxx:replaygain_track_gain"))
    )
    # En ID3 TXXX los frames se indexan como 'TXXX:REPLAYGAIN_TRACK_GAIN'
    if rg_db is None and tags and hasattr(tags, "get"):
        for k in tags.keys():
            if str(k).lower().endswith("replaygain_track_gain"):
                rg_db = parse_replaygain_db(tags[k])
                if rg_db is not None:
                    break

    rg_peak = parse_replaygain_peak(
        _first_tag_str(tags, ("replaygain_track_peak", "txxx:replaygain_track_peak"))
    )
    if rg_peak is None and tags and hasattr(tags, "get"):
        for k in tags.keys():
            if str(k).lower().endswith("replaygain_track_peak"):
                rg_peak = parse_replaygain_peak(tags[k])
                if rg_peak is not None:
                    break

    norm_gain_db = compute_normalized_gain_db(
        codec=codec,
        r128_track_gain_db=r128_db,
        replaygain_track_gain_db=rg_db,
    )

    meta = ExtractedAudioMetadata(
        title=title,
        primary_artist=primary_artist,
        featured_artists=featured_artists,
        album_title=album_title,
        release_year=release_year,
        disc_number=disc_number,
        track_number=track_number,
        duration_ms=duration_ms,
        codec=codec,
        bitrate_kbps=bitrate_kbps,
        sample_rate_hz=sample_rate_hz,
        bit_depth=bit_depth,
        channels=channels,
        is_true_lossless_source=is_lossless,
        raw_genres=raw_genres,
        bpm_tag=bpm_tag,
        camelot_tag=camelot_tag,
        embedded_lyrics=embedded_lyrics,
        r128_track_gain_db=r128_db,
        replaygain_track_gain_db=rg_db,
        replaygain_track_peak=rg_peak,
        normalized_gain_db=norm_gain_db,
    )
    return meta, audio_obj


def _parse_lrc_to_plain(raw_lrc: str) -> str:
    return strip_lrc_tags(raw_lrc) or raw_lrc.strip()


def _upsert_track_lyrics(
    con: sqlite3.Connection,
    *,
    track_id: int,
    language_code: str,
    plain_lyrics: str,
    raw_lrc_text: str | None,
    lyrics_source: str,
) -> None:
    lang = language_code if language_code in ("en", "es", "other") else "other"
    is_synced = 1 if raw_lrc_text else 0
    con.execute(
        """
        INSERT INTO track_lyrics (
            track_id, language_code, is_synced_lrc, plain_lyrics,
            raw_lrc_text, lyrics_source, updated_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ON CONFLICT(track_id, language_code) DO UPDATE SET
            is_synced_lrc = CASE
                WHEN excluded.is_synced_lrc = 1 THEN 1
                ELSE track_lyrics.is_synced_lrc
            END,
            plain_lyrics = CASE
                WHEN excluded.is_synced_lrc = 1 OR track_lyrics.lyrics_source != 'manual_entry'
                THEN excluded.plain_lyrics
                ELSE track_lyrics.plain_lyrics
            END,
            raw_lrc_text = COALESCE(excluded.raw_lrc_text, track_lyrics.raw_lrc_text),
            lyrics_source = CASE
                WHEN track_lyrics.lyrics_source = 'manual_entry' THEN 'manual_entry'
                WHEN excluded.lyrics_source = 'local_lrc_file' THEN 'local_lrc_file'
                ELSE excluded.lyrics_source
            END,
            updated_at_utc = excluded.updated_at_utc;
        """,
        (track_id, lang, is_synced, plain_lyrics, raw_lrc_text, lyrics_source),
    )


def _infer_storage_tier(rel_posix_path: str, codec: str) -> str:
    if rel_posix_path.startswith("flac_archive/") or codec == "flac":
        return "flac_archive"
    return "opus_daily"


def _sync_sibling_lrc(
    con: sqlite3.Connection,
    *,
    audio_path: Path,
    media_root: Path,
    track_id: int,
    embedded_lyrics: str | None,
) -> tuple[str | None, bool]:
    lrc_path = audio_path.with_suffix(".lrc")
    if lrc_path.is_file():
        lrc_rel = to_relative_posix(lrc_path, media_root)
        raw_lrc = lrc_path.read_text(encoding="utf-8", errors="replace").strip()
        if raw_lrc:
            parsed = parse_lrc_text(raw_lrc, source="local_lrc_file")
            plain = parsed.plain_lyrics or _parse_lrc_to_plain(raw_lrc)
            _upsert_track_lyrics(
                con,
                track_id=track_id,
                language_code="other",
                plain_lyrics=plain,
                raw_lrc_text=raw_lrc if parsed.is_synced else None,
                lyrics_source="local_lrc_file",
            )
        return lrc_rel, True

    if embedded_lyrics and embedded_lyrics.strip():
        clean_embedded = embedded_lyrics.strip()
        parsed_emb = parse_lrc_text(clean_embedded, source="local_tag")
        if parsed_emb.is_synced and parsed_emb.lines:
            plain_emb = parsed_emb.plain_lyrics or _parse_lrc_to_plain(clean_embedded)
            _upsert_track_lyrics(
                con,
                track_id=track_id,
                language_code="other",
                plain_lyrics=plain_emb,
                raw_lrc_text=clean_embedded,
                lyrics_source="local_tag",
            )
            return None, True

        plain_unsynced = parsed_emb.plain_lyrics or clean_embedded
        if plain_unsynced:
            _upsert_track_lyrics(
                con,
                track_id=track_id,
                language_code="other",
                plain_lyrics=plain_unsynced,
                raw_lrc_text=None,
                lyrics_source="local_tag",
            )
    return None, False


def _sync_cover_and_album_links(
    con: sqlite3.Connection,
    *,
    audio_path: Path,
    audio_obj: Any,
    track_id: int,
    album_id: int | None,
    meta: ExtractedAudioMetadata,
    covers_dir: Path,
    covers_rel_prefix: str,
) -> bool:
    # Afinar año de lanzamiento si se conoce
    if meta.release_year is not None:
        con.execute(
            """
            UPDATE tracks
            SET original_release_year = COALESCE(original_release_year, ?)
            WHERE track_id = ?;
            """,
            (meta.release_year, track_id),
        )
        if album_id is not None:
            con.execute(
                """
                UPDATE albums
                SET release_year = COALESCE(release_year, ?)
                WHERE album_id = ?;
                """,
                (meta.release_year, album_id),
            )

    # Artistas invitados (featured)
    for idx, feat_name in enumerate(meta.featured_artists, start=2):
        feat_id = get_or_create_artist(con, feat_name)
        con.execute(
            """
            INSERT OR IGNORE INTO track_artists (track_id, artist_id, artist_role, billing_order)
            VALUES (?, ?, 'featured', ?);
            """,
            (track_id, feat_id, idx),
        )

    # Carátula incrustada -> fallback cover.jpg / folder.jpg en carpeta
    raw_cover = extract_embedded_cover_bytes(audio_obj) or find_folder_cover_bytes(audio_path)
    if not raw_cover:
        return False

    palette = process_and_store_cover(
        con,
        raw_cover,
        covers_dir,
        rel_prefix=covers_rel_prefix,
    )
    if palette is None:
        return False

    con.execute(
        """
        UPDATE tracks
        SET cover_hash = COALESCE(cover_hash, ?)
        WHERE track_id = ?;
        """,
        (palette.cover_hash, track_id),
    )
    if album_id is not None:
        con.execute(
            """
            UPDATE albums
            SET cover_hash = COALESCE(cover_hash, ?),
                cover_rel_path = COALESCE(cover_rel_path, ?)
            WHERE album_id = ?;
            """,
            (palette.cover_hash, palette.thumb_rel_path, album_id),
        )
    return True


def _resolve_album_id(con: sqlite3.Connection, track_id: int, album_title: str | None) -> int | None:
    if not album_title:
        return None
    row = con.execute(
        """
        SELECT at.album_id
        FROM album_tracks at
        JOIN albums al ON al.album_id = at.album_id
        WHERE at.track_id = ? AND lower(al.album_title) = lower(?)
        LIMIT 1;
        """,
        (track_id, album_title.strip()),
    ).fetchone()
    return int(row[0]) if row is not None else None


def scan_library(
    con: sqlite3.Connection,
    *,
    media_root: Path,
    scan_root: Path | None = None,
    covers_dir: Path | None = None,
    covers_rel_prefix: str = "data/covers",
    analyze_audio: bool = False,
) -> LocalScanResult:
    """Escanea recursivamente MEDIA_ROOT (o subcarpeta) de forma idempotente con rutas POSIX."""
    resolved_media_root = media_root.resolve()
    resolved_scan_root = (scan_root or resolved_media_root).resolve()
    resolved_covers_dir = (covers_dir or (resolved_media_root.parent / "data" / "covers")).resolve()

    try:
        scope_rel = resolved_scan_root.relative_to(resolved_media_root)
        scope_prefix = PurePosixPath(*scope_rel.parts).as_posix()
        if scope_prefix == ".":
            scope_prefix = ""
    except ValueError as exc:
        raise ValueError(
            f"scan_root ({resolved_scan_root}) debe estar dentro de media_root ({resolved_media_root})"
        ) from exc

    if not resolved_scan_root.exists():
        return LocalScanResult(
            scan_root=str(resolved_scan_root),
            media_root=str(resolved_media_root),
            files_discovered=0,
            files_inserted=0,
            files_updated=0,
            files_moved=0,
            files_unchanged=0,
            files_marked_unavailable=0,
            files_failed=0,
            covers_processed=0,
            lrc_linked=0,
            analysis_batch=None,
        )

    audio_paths = sorted(
        p
        for p in resolved_scan_root.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS
    )

    files_inserted = 0
    files_updated = 0
    files_moved = 0
    files_unchanged = 0
    files_failed = 0
    covers_processed = 0
    lrc_linked = 0
    seen_rel_paths: set[str] = set()
    touched_track_ids: list[int] = []

    for audio_path in audio_paths:
        rel_posix = to_relative_posix(audio_path, resolved_media_root)
        seen_rel_paths.add(rel_posix)

        try:
            stat = audio_path.stat()
            file_size = int(stat.st_size)
            mtime_ns = int(stat.st_mtime_ns)
            if file_size <= 0:
                files_failed += 1
                continue

            existing_by_path = con.execute(
                """
                SELECT audio_file_id, track_id, file_xxhash64, file_size_bytes,
                       file_mtime_ns, is_available, lrc_rel_posix_path
                FROM audio_files
                WHERE relative_posix_path = ?
                LIMIT 1;
                """,
                (rel_posix,),
            ).fetchone()

            # Atajo rápido: misma ruta, tamaño y mtime_ns -> sin cambios
            if (
                existing_by_path is not None
                and int(existing_by_path["file_size_bytes"]) == file_size
                and existing_by_path["file_mtime_ns"] is not None
                and int(existing_by_path["file_mtime_ns"]) == mtime_ns
                and int(existing_by_path["is_available"]) == 1
            ):
                tid = int(existing_by_path["track_id"])
                lrc_path = audio_path.with_suffix(".lrc")
                expected_lrc = to_relative_posix(lrc_path, resolved_media_root) if lrc_path.is_file() else None
                if expected_lrc != existing_by_path["lrc_rel_posix_path"]:
                    with con:
                        lrc_rel, has_lrc = _sync_sibling_lrc(
                            con,
                            audio_path=audio_path,
                            media_root=resolved_media_root,
                            track_id=tid,
                            embedded_lyrics=None,
                        )
                        con.execute(
                            "UPDATE audio_files SET lrc_rel_posix_path = ? WHERE audio_file_id = ?;",
                            (lrc_rel, int(existing_by_path["audio_file_id"])),
                        )
                        if has_lrc:
                            lrc_linked += 1
                elif expected_lrc is not None:
                    lrc_linked += 1
                files_unchanged += 1
                touched_track_ids.append(tid)
                continue

            file_hash = compute_file_xxhash64(audio_path)

            # Detectar renombre / movimiento por (xxhash64, size) cuyo path anterior desapareció
            if existing_by_path is None:
                moved_candidates = con.execute(
                    """
                    SELECT audio_file_id, track_id, relative_posix_path, codec
                    FROM audio_files
                    WHERE file_xxhash64 = ? AND file_size_bytes = ?
                    ORDER BY audio_file_id ASC;
                    """,
                    (file_hash, file_size),
                ).fetchall()
                moved_row = None
                for cand in moved_candidates:
                    old_rel = str(cand["relative_posix_path"])
                    old_abs = resolved_media_root / Path(*old_rel.split("/"))
                    if not old_abs.is_file():
                        moved_row = cand
                        break

                if moved_row is not None:
                    tid = int(moved_row["track_id"])
                    af_id = int(moved_row["audio_file_id"])
                    new_tier = _infer_storage_tier(rel_posix, str(moved_row["codec"]))
                    with con:
                        lrc_rel, has_lrc = _sync_sibling_lrc(
                            con,
                            audio_path=audio_path,
                            media_root=resolved_media_root,
                            track_id=tid,
                            embedded_lyrics=None,
                        )
                        con.execute(
                            """
                            UPDATE audio_files
                            SET relative_posix_path = ?,
                                storage_tier = ?,
                                file_mtime_ns = ?,
                                lrc_rel_posix_path = ?,
                                is_available = 1,
                                indexed_at_utc = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                            WHERE audio_file_id = ?;
                            """,
                            (rel_posix, new_tier, mtime_ns, lrc_rel, af_id),
                        )
                    if has_lrc:
                        lrc_linked += 1
                    files_moved += 1
                    touched_track_ids.append(tid)
                    continue

            meta, audio_obj = extract_audio_metadata(audio_path)
            storage_tier = _infer_storage_tier(rel_posix, meta.codec)

            with con:
                track_id = resolve_or_create_track(
                    con,
                    title=meta.title,
                    artist_name=meta.primary_artist,
                    album_title=meta.album_title,
                    media_kind="music",
                    duration_ms=meta.duration_ms,
                )
                album_id = _resolve_album_id(con, track_id, meta.album_title)

                if _sync_cover_and_album_links(
                    con,
                    audio_path=audio_path,
                    audio_obj=audio_obj,
                    track_id=track_id,
                    album_id=album_id,
                    meta=meta,
                    covers_dir=resolved_covers_dir,
                    covers_rel_prefix=covers_rel_prefix,
                ):
                    covers_processed += 1

                assign_track_genres(
                    con,
                    track_id,
                    list(meta.raw_genres),
                    relative_posix_path=rel_posix,
                    artist_name=meta.primary_artist,
                    track_title=meta.title,
                )

                lrc_rel, has_lrc = _sync_sibling_lrc(
                    con,
                    audio_path=audio_path,
                    media_root=resolved_media_root,
                    track_id=track_id,
                    embedded_lyrics=meta.embedded_lyrics,
                )
                if has_lrc:
                    lrc_linked += 1

                if existing_by_path is not None:
                    af_id = int(existing_by_path["audio_file_id"])
                    con.execute(
                        """
                        UPDATE audio_files
                        SET track_id = ?,
                            album_id = ?,
                            storage_tier = ?,
                            file_xxhash64 = ?,
                            file_size_bytes = ?,
                            file_mtime_ns = ?,
                            codec = ?,
                            bitrate_kbps = ?,
                            sample_rate_hz = ?,
                            bit_depth = ?,
                            channels = ?,
                            duration_ms = ?,
                            is_true_lossless_source = ?,
                            r128_track_gain_db = ?,
                            replaygain_track_gain_db = ?,
                            replaygain_track_peak = ?,
                            normalized_gain_db = ?,
                            lrc_rel_posix_path = ?,
                            is_available = 1,
                            indexed_at_utc = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                        WHERE audio_file_id = ?;
                        """,
                        (
                            track_id,
                            album_id,
                            storage_tier,
                            file_hash,
                            file_size,
                            mtime_ns,
                            meta.codec,
                            meta.bitrate_kbps,
                            meta.sample_rate_hz,
                            meta.bit_depth,
                            meta.channels,
                            meta.duration_ms,
                            meta.is_true_lossless_source,
                            meta.r128_track_gain_db,
                            meta.replaygain_track_gain_db,
                            meta.replaygain_track_peak,
                            meta.normalized_gain_db,
                            lrc_rel,
                            af_id,
                        ),
                    )
                    files_updated += 1
                else:
                    cur = con.execute(
                        """
                        INSERT INTO audio_files (
                            track_id, album_id, storage_tier, relative_posix_path,
                            file_xxhash64, file_size_bytes, file_mtime_ns,
                            codec, bitrate_kbps, sample_rate_hz, bit_depth, channels,
                            duration_ms, is_true_lossless_source,
                            r128_track_gain_db, replaygain_track_gain_db,
                            replaygain_track_peak, normalized_gain_db,
                            lrc_rel_posix_path, is_available
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1);
                        """,
                        (
                            track_id,
                            album_id,
                            storage_tier,
                            rel_posix,
                            file_hash,
                            file_size,
                            mtime_ns,
                            meta.codec,
                            meta.bitrate_kbps,
                            meta.sample_rate_hz,
                            meta.bit_depth,
                            meta.channels,
                            meta.duration_ms,
                            meta.is_true_lossless_source,
                            meta.r128_track_gain_db,
                            meta.replaygain_track_gain_db,
                            meta.replaygain_track_peak,
                            meta.normalized_gain_db,
                            lrc_rel,
                        ),
                    )
                    af_id = int(cur.lastrowid)
                    files_inserted += 1

                # Sembrar BPM/INITIALKEY desde etiquetas si existen (sin pisar análisis scipy previo)
                if meta.bpm_tag is not None or meta.camelot_tag is not None:
                    existing_feat = con.execute(
                        "SELECT analyzer_version FROM track_audio_features WHERE track_id = ?;",
                        (track_id,),
                    ).fetchone()
                    if existing_feat is None or str(existing_feat["analyzer_version"]) != ANALYZER_VERSION:
                        upsert_track_audio_features(
                            con,
                            track_id=track_id,
                            audio_file_id=af_id,
                            result=AudioAnalysisResult(
                                bpm=meta.bpm_tag,
                                bpm_confidence=0.85 if meta.bpm_tag is not None else None,
                                camelot_code=meta.camelot_tag,
                                key_confidence=0.85 if meta.camelot_tag is not None else None,
                                rms_energy=0.0,
                                energy_normalized=0.0,
                                dynamic_range_lu=None,
                                spectral_centroid_hz=None,
                                onset_strength_mean=None,
                            ),
                            analyzer_version="tag-metadata-v1",
                        )

                touched_track_ids.append(track_id)
        except Exception:
            files_failed += 1

    # Marcar como no disponibles (is_available = 0) los archivos del alcance que faltan en disco
    files_marked_unavailable = 0
    with con:
        if scope_prefix:
            scoped_rows = con.execute(
                """
                SELECT audio_file_id, relative_posix_path
                FROM audio_files
                WHERE is_available = 1
                  AND (relative_posix_path = ? OR relative_posix_path LIKE ?);
                """,
                (scope_prefix, f"{scope_prefix}/%"),
            ).fetchall()
        else:
            scoped_rows = con.execute(
                "SELECT audio_file_id, relative_posix_path FROM audio_files WHERE is_available = 1;"
            ).fetchall()

        missing_ids = [
            (int(r["audio_file_id"]),)
            for r in scoped_rows
            if str(r["relative_posix_path"]) not in seen_rel_paths
        ]
        if missing_ids:
            con.executemany(
                "UPDATE audio_files SET is_available = 0 WHERE audio_file_id = ?;",
                missing_ids,
            )
            files_marked_unavailable = len(missing_ids)

    analysis_batch: AnalyzeBatchResult | None = None
    if analyze_audio and touched_track_ids:
        unique_tids = sorted(set(touched_track_ids))
        analysis_batch = analyze_pending_tracks(
            con,
            resolved_media_root,
            track_ids=unique_tids,
        )

    return LocalScanResult(
        scan_root=str(resolved_scan_root),
        media_root=str(resolved_media_root),
        files_discovered=len(audio_paths),
        files_inserted=files_inserted,
        files_updated=files_updated,
        files_moved=files_moved,
        files_unchanged=files_unchanged,
        files_marked_unavailable=files_marked_unavailable,
        files_failed=files_failed,
        covers_processed=covers_processed,
        lrc_linked=lrc_linked,
        analysis_batch=analysis_batch,
    )


def cleanup_orphan_records(
    con: sqlite3.Connection,
    media_root: Path,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compara registros de audio_files contra disco y limpia solo huérfanos sin tocar archivos reales."""
    resolved_root = media_root.resolve()
    disk_files_count = 0
    if resolved_root.exists():
        disk_files_count = sum(
            1
            for p in resolved_root.rglob("*")
            if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS
        )

    audio_rows = con.execute(
        """
        SELECT audio_file_id, track_id, relative_posix_path
        FROM audio_files
        ORDER BY audio_file_id ASC;
        """
    ).fetchall()

    audio_files_before = len(audio_rows)
    tracks_before = int(con.execute("SELECT COUNT(*) FROM tracks;").fetchone()[0])

    orphan_af_ids: list[int] = []
    removed_paths: list[str] = []
    surviving_af_by_track: dict[int, int] = {}
    affected_track_ids: set[int] = set()

    for row in audio_rows:
        af_id = int(row["audio_file_id"])
        tid = int(row["track_id"])
        rel_posix = str(row["relative_posix_path"] or "").strip()
        is_valid_on_disk = False
        if rel_posix and not rel_posix.startswith("/") and "\\" not in rel_posix:
            candidate = (resolved_root / Path(*rel_posix.split("/"))).resolve()
            try:
                candidate.relative_to(resolved_root)
                is_valid_on_disk = candidate.is_file()
            except ValueError:
                is_valid_on_disk = False

        if is_valid_on_disk:
            surviving_af_by_track[tid] = surviving_af_by_track.get(tid, 0) + 1
        else:
            orphan_af_ids.append(af_id)
            removed_paths.append(rel_posix)
            affected_track_ids.add(tid)

    # También revisar tracks sin ningún audio_file asociado
    tracks_without_af_rows = con.execute(
        """
        SELECT t.track_id
        FROM tracks t
        WHERE NOT EXISTS (SELECT 1 FROM audio_files af WHERE af.track_id = t.track_id);
        """
    ).fetchall()
    for row in tracks_without_af_rows:
        affected_track_ids.add(int(row["track_id"]))

    orphan_track_ids: list[int] = []
    tracks_kept_for_history = 0
    for tid in sorted(affected_track_ids):
        if surviving_af_by_track.get(tid, 0) > 0:
            continue
        has_history = (
            con.execute("SELECT 1 FROM play_events WHERE track_id = ? LIMIT 1;", (tid,)).fetchone()
            is not None
        )
        has_ext = (
            con.execute(
                "SELECT 1 FROM track_external_ids WHERE track_id = ? AND provider != 'pano_signature' LIMIT 1;",
                (tid,),
            ).fetchone()
            is not None
        )
        if has_history or has_ext:
            tracks_kept_for_history += 1
        else:
            orphan_track_ids.append(tid)

    if not dry_run and (orphan_af_ids or orphan_track_ids):
        with con:
            if orphan_af_ids:
                con.executemany(
                    "DELETE FROM audio_files WHERE audio_file_id = ?;",
                    [(af_id,) for af_id in orphan_af_ids],
                )
            if orphan_track_ids:
                con.executemany(
                    "DELETE FROM tracks WHERE track_id = ?;",
                    [(tid,) for tid in orphan_track_ids],
                )

    audio_files_after = (
        audio_files_before - len(orphan_af_ids)
        if dry_run
        else int(con.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0])
    )
    tracks_after = (
        tracks_before - len(orphan_track_ids)
        if dry_run
        else int(con.execute("SELECT COUNT(*) FROM tracks;").fetchone()[0])
    )

    return {
        "dry_run": bool(dry_run),
        "media_root": str(resolved_root),
        "disk_files_count": disk_files_count,
        "audio_files_before": audio_files_before,
        "audio_files_after": audio_files_after,
        "tracks_before": tracks_before,
        "tracks_after": tracks_after,
        "orphan_audio_files_removed": len(orphan_af_ids),
        "orphan_tracks_removed": len(orphan_track_ids),
        "tracks_kept_for_history": tracks_kept_for_history,
        "removed_paths": removed_paths,
    }
