"""Tests herméticos de Fase 1: migración 3FN, escáner POSIX, R128/RG, carátulas HSL, BPM/Camelot y macro-géneros."""

from __future__ import annotations

import base64
import io
import json
import math
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, COMM, TALB, TBPM, TCON, TDRC, TIT2, TKEY, TPE1, TXXX, USLT
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from PIL import Image

from src.analytics.audio_analyzer import (
    ANALYZER_VERSION,
    analyze_audio_file,
    analyze_pending_tracks,
    parse_initial_key_to_camelot,
)
from src.analytics.cover_colors import (
    compute_safe_dark_palette,
    contrast_ratio,
    process_and_store_cover,
)
from src.analytics.genre_normalizer import assign_track_genres, classify_macro_genre
from src.core.db import check_db, get_connection, init_db
from src.importers.local_scanner import (
    compute_normalized_gain_db,
    parse_r128_q78_to_db,
    parse_replaygain_db,
    scan_library,
)
from src.importers.spotify_importer import import_spotify_extended_file
from src.importers.synthetic_seed import generate_synthetic_dataset

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_cover_png_bytes(rgb: tuple[int, int, int], size: tuple[int, int] = (700, 700)) -> bytes:
    img = Image.new("RGB", size, rgb)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_two_tone_png_bytes(
    bg_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int],
    size: tuple[int, int] = (640, 640),
) -> bytes:
    img = Image.new("RGB", size, bg_rgb)
    for x in range(size[0] // 4, (3 * size[0]) // 4):
        for y in range(size[1] // 4, (3 * size[1]) // 4):
            img.putpixel((x, y), accent_rgb)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _synthesize_musical_signal(
    *,
    sr: int = 22050,
    duration_s: float = 8.0,
    bpm: float = 102.0,
    chord_freqs_hz: tuple[float, ...] = (220.0, 261.6256, 329.6276),
) -> np.ndarray:
    """Genera señal armónica con pulsos rítmicos exactos a `bpm` y acorde conocido."""
    t = np.arange(int(sr * duration_s), dtype=np.float64) / float(sr)
    beat_period = 60.0 / bpm

    # Envolvente de pulsos percusivos en cada negra
    phase = np.mod(t, beat_period)
    pulse_env = np.exp(-phase * 18.0)

    # Acorde sostenido + golpe rítmico suave de bombo/clic
    harmonic = np.zeros_like(t)
    for idx, freq in enumerate(chord_freqs_hz):
        harmonic += (0.28 / (idx + 1)) * np.sin(2.0 * math.pi * freq * t)
        harmonic += (0.08 / (idx + 1)) * np.sin(2.0 * math.pi * (freq * 2.0) * t)

    perc = 0.45 * pulse_env * np.sin(2.0 * math.pi * 110.0 * t)
    mix = (0.55 * harmonic * (0.45 + 0.55 * pulse_env)) + perc
    peak = float(np.max(np.abs(mix))) or 1.0
    return (0.8 * mix / peak).astype(np.float32)


def _encode_with_ffmpeg(wav_path: Path, out_path: Path, codec_args: list[str]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(wav_path), *codec_args, str(out_path)]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg falló generando {out_path}: {proc.stderr.decode('utf-8', errors='replace')}"
        )


def _create_phase0_legacy_db(db_path: Path) -> None:
    """Crea una BD simulada exactamente con el esquema de Fase 0 (sin columnas/tablas Fase 1)."""
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        PRAGMA foreign_keys = ON;
        PRAGMA journal_mode = WAL;
        CREATE TABLE camelot_keys (
            camelot_code TEXT PRIMARY KEY,
            wheel_number INTEGER NOT NULL CHECK (wheel_number BETWEEN 1 AND 12),
            wheel_letter TEXT NOT NULL CHECK (wheel_letter IN ('A', 'B')),
            musical_key_name TEXT NOT NULL UNIQUE,
            pitch_class INTEGER NOT NULL CHECK (pitch_class BETWEEN 0 AND 11),
            tonality_mode TEXT NOT NULL CHECK (tonality_mode IN ('minor', 'major'))
        ) STRICT;
        INSERT INTO camelot_keys VALUES ('8A', 8, 'A', 'A minor', 9, 'minor');
        INSERT INTO camelot_keys VALUES ('8B', 8, 'B', 'C major', 0, 'major');

        CREATE TABLE artists (
            artist_id INTEGER PRIMARY KEY,
            canonical_name TEXT NOT NULL,
            sort_name TEXT,
            country_code TEXT,
            is_podcast_show INTEGER NOT NULL DEFAULT 0 CHECK (is_podcast_show IN (0, 1)),
            exclude_from_wrapped INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
            created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;

        CREATE TABLE albums (
            album_id INTEGER PRIMARY KEY,
            album_title TEXT NOT NULL,
            primary_artist_id INTEGER REFERENCES artists(artist_id) ON DELETE SET NULL,
            album_type TEXT NOT NULL DEFAULT 'album',
            release_year INTEGER,
            release_date_iso TEXT,
            cover_rel_path TEXT,
            exclude_from_wrapped INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
            created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;

        CREATE TABLE tracks (
            track_id INTEGER PRIMARY KEY,
            canonical_title TEXT NOT NULL,
            original_release_year INTEGER,
            duration_ms_canonical INTEGER,
            language_code TEXT,
            is_instrumental INTEGER NOT NULL DEFAULT 0 CHECK (is_instrumental IN (0, 1)),
            is_explicit INTEGER NOT NULL DEFAULT 0 CHECK (is_explicit IN (0, 1)),
            media_kind TEXT NOT NULL DEFAULT 'music',
            exclude_from_wrapped INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
            created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;

        CREATE TABLE genres (
            genre_id INTEGER PRIMARY KEY,
            genre_slug TEXT NOT NULL UNIQUE,
            genre_name TEXT NOT NULL UNIQUE,
            parent_genre_id INTEGER REFERENCES genres(genre_id) ON DELETE SET NULL
        ) STRICT;

        CREATE TABLE audio_files (
            audio_file_id INTEGER PRIMARY KEY,
            track_id INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
            album_id INTEGER REFERENCES albums(album_id) ON DELETE SET NULL,
            storage_tier TEXT NOT NULL CHECK (storage_tier IN ('opus_daily', 'flac_archive')),
            relative_posix_path TEXT NOT NULL UNIQUE,
            file_xxhash64 TEXT NOT NULL,
            file_size_bytes INTEGER NOT NULL CHECK (file_size_bytes > 0),
            codec TEXT NOT NULL CHECK (codec IN ('opus', 'flac', 'mp3', 'aac', 'vorbis', 'wav')),
            bitrate_kbps INTEGER,
            sample_rate_hz INTEGER NOT NULL CHECK (sample_rate_hz > 0),
            bit_depth INTEGER,
            channels INTEGER NOT NULL DEFAULT 2 CHECK (channels >= 1),
            duration_ms INTEGER NOT NULL CHECK (duration_ms > 0),
            is_true_lossless_source INTEGER NOT NULL DEFAULT 0 CHECK (is_true_lossless_source IN (0, 1)),
            derived_from_file_id INTEGER REFERENCES audio_files(audio_file_id) ON DELETE SET NULL,
            r128_track_gain_db REAL,
            replaygain_track_gain_db REAL,
            replaygain_track_peak REAL,
            is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
            indexed_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;

        INSERT INTO artists (artist_id, canonical_name) VALUES (1, 'Legacy Artist');
        INSERT INTO albums (album_id, album_title, primary_artist_id) VALUES (1, 'Legacy Album', 1);
        INSERT INTO tracks (track_id, canonical_title) VALUES (1, 'Legacy Track');
        INSERT INTO genres (genre_id, genre_slug, genre_name) VALUES (1, 'synthwave', 'Synthwave');
        """
    )
    con.commit()
    con.close()


class TestPhase1ScannerAndAnalyzer(unittest.TestCase):
    """Suite aislada de Fase 1 sobre TemporaryDirectory (0 efectos colaterales)."""

    def test_1_idempotent_schema_migration_from_phase0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy_phase0.db"
            _create_phase0_legacy_db(db_path)

            # Migrar dos veces seguidas debe ser 100 % idempotente
            init_db(db_path)
            init_db(db_path)

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)
            self.assertEqual(report["counts"]["camelot_keys"], 24)
            self.assertGreaterEqual(report["counts"]["macro_genres"], 10)
            self.assertGreaterEqual(report["view_count"], 6)

            con = get_connection(db_path)
            try:
                # Datos previos intactos y columnas nuevas presentes
                artist_name = con.execute(
                    "SELECT canonical_name FROM artists WHERE artist_id = 1;"
                ).fetchone()[0]
                self.assertEqual(artist_name, "Legacy Artist")

                af_cols = {
                    r[1] for r in con.execute("PRAGMA table_info(audio_files);").fetchall()
                }
                self.assertIn("normalized_gain_db", af_cols)
                self.assertIn("lrc_rel_posix_path", af_cols)
                self.assertIn("file_mtime_ns", af_cols)
                self.assertIn("is_available", af_cols)
            finally:
                con.close()

    def test_2_posix_scan_lrc_idempotency_move_and_unavailable_keeps_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "data" / "covers"
            init_db(db_path)

            wav_src = tmp_dir / "tone.wav"
            sig = _synthesize_musical_signal(duration_s=3.0, bpm=120.0)
            sf.write(str(wav_src), sig, 22050, subtype="PCM_16")

            opus_path = media_root / "opus_daily" / "M83" / "Hurry Up" / "01 Midnight City.opus"
            _encode_with_ffmpeg(wav_src, opus_path, ["-c:a", "libopus", "-b:a", "96k"])

            opus_tag = OggOpus(str(opus_path))
            opus_tag["title"] = ["Midnight City"]
            opus_tag["artist"] = ["M83"]
            opus_tag["album"] = ["Hurry Up, We're Dreaming"]
            opus_tag["date"] = ["2011"]
            opus_tag["genre"] = ["Synth-pop"]
            opus_tag.save()

            lrc_path = opus_path.with_suffix(".lrc")
            lrc_path.write_text(
                "[ti:Midnight City]\n[00:01.00]Waiting in a car\n[00:04.50]Waiting for a ride in the dark\n",
                encoding="utf-8",
            )

            con = get_connection(db_path)
            try:
                res1 = scan_library(con, media_root=media_root, covers_dir=covers_dir)
                self.assertEqual(res1.files_discovered, 1)
                self.assertEqual(res1.files_inserted, 1)
                self.assertEqual(res1.lrc_linked, 1)

                row = con.execute(
                    "SELECT audio_file_id, track_id, relative_posix_path, lrc_rel_posix_path, is_available FROM audio_files;"
                ).fetchone()
                self.assertIsNotNone(row)
                af_id = int(row["audio_file_id"])
                track_id = int(row["track_id"])
                self.assertEqual(
                    row["relative_posix_path"],
                    "opus_daily/M83/Hurry Up/01 Midnight City.opus",
                )
                self.assertEqual(
                    row["lrc_rel_posix_path"],
                    "opus_daily/M83/Hurry Up/01 Midnight City.lrc",
                )
                self.assertNotIn("\\", str(row["relative_posix_path"]))
                self.assertNotIn(":", str(row["relative_posix_path"]))
                self.assertEqual(int(row["is_available"]), 1)

                lyr = con.execute(
                    "SELECT is_synced_lrc, plain_lyrics, lyrics_source FROM track_lyrics WHERE track_id = ?;",
                    (track_id,),
                ).fetchone()
                self.assertEqual(int(lyr["is_synced_lrc"]), 1)
                self.assertEqual(lyr["lyrics_source"], "local_lrc_file")
                self.assertIn("Waiting in a car", str(lyr["plain_lyrics"]))

                # Registrar un play_event asociado para verificar preservación al borrar archivo
                with con:
                    con.execute(
                        "INSERT INTO devices (device_slug, device_name, platform, device_kind) VALUES ('pc', 'PC', 'windows', 'laptop');"
                    )
                    dev_id = int(con.execute("SELECT device_id FROM devices WHERE device_slug='pc';").fetchone()[0])
                    con.execute(
                        """
                        INSERT INTO play_events (
                            track_id, audio_file_id, device_id, played_at_utc,
                            ms_played, telemetry_source, dedup_signature
                        )
                        VALUES (?, ?, ?, '2026-11-01T20:00:00Z', 180000, 'djuta_pc', 'sig-phase1-keep');
                        """,
                        (track_id, af_id, dev_id),
                    )

                # Re-escanear sin cambios -> 0 duplicados, sin_cambios = 1
                res2 = scan_library(con, media_root=media_root, covers_dir=covers_dir)
                self.assertEqual(res2.files_inserted, 0)
                self.assertEqual(res2.files_unchanged, 1)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0], 1)

                # Mover/renombrar archivo y .lrc -> conserva audio_file_id
                moved_opus = media_root / "opus_daily" / "M83" / "Midnight_City_Renamed.opus"
                moved_lrc = moved_opus.with_suffix(".lrc")
                shutil.move(str(opus_path), str(moved_opus))
                shutil.move(str(lrc_path), str(moved_lrc))

                res3 = scan_library(con, media_root=media_root, covers_dir=covers_dir)
                self.assertEqual(res3.files_moved, 1)
                self.assertEqual(res3.files_inserted, 0)
                moved_row = con.execute(
                    "SELECT audio_file_id, relative_posix_path, lrc_rel_posix_path FROM audio_files;"
                ).fetchone()
                self.assertEqual(int(moved_row["audio_file_id"]), af_id)
                self.assertEqual(
                    moved_row["relative_posix_path"],
                    "opus_daily/M83/Midnight_City_Renamed.opus",
                )
                self.assertEqual(
                    moved_row["lrc_rel_posix_path"],
                    "opus_daily/M83/Midnight_City_Renamed.lrc",
                )

                # Borrar archivo del disco -> is_available = 0 pero play_events intacto
                moved_opus.unlink()
                res4 = scan_library(con, media_root=media_root, covers_dir=covers_dir)
                self.assertEqual(res4.files_marked_unavailable, 1)

                gone_row = con.execute(
                    "SELECT is_available FROM audio_files WHERE audio_file_id = ?;",
                    (af_id,),
                ).fetchone()
                self.assertEqual(int(gone_row["is_available"]), 0)
                self.assertEqual(
                    con.execute("SELECT COUNT(*) FROM play_events WHERE track_id = ?;", (track_id,)).fetchone()[0],
                    1,
                )
            finally:
                con.close()

    def test_3_loudness_r128_opus_vs_replaygain_flac_5db_compensation(self) -> None:
        self.assertAlmostEqual(parse_r128_q78_to_db("-1280") or 0.0, -5.0, places=4)
        self.assertAlmostEqual(parse_replaygain_db("-3.50 dB") or 0.0, -3.5, places=4)
        self.assertAlmostEqual(
            compute_normalized_gain_db(
                codec="opus", r128_track_gain_db=-5.0, replaygain_track_gain_db=None
            )
            or 0.0,
            0.0,
            places=4,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            wav_src = tmp_dir / "tone.wav"
            sf.write(str(wav_src), _synthesize_musical_signal(duration_s=2.0), 22050, subtype="PCM_16")

            opus_a = media_root / "opus_daily" / "track_a.opus"
            opus_b = media_root / "opus_daily" / "track_b.opus"
            flac_a = media_root / "flac_archive" / "track_a.flac"
            _encode_with_ffmpeg(wav_src, opus_a, ["-c:a", "libopus", "-b:a", "128k"])
            _encode_with_ffmpeg(wav_src, opus_b, ["-c:a", "libopus", "-b:a", "128k"])
            _encode_with_ffmpeg(wav_src, flac_a, ["-c:a", "flac"])

            t_oa = OggOpus(str(opus_a))
            t_oa["title"] = ["Loudness Parity"]
            t_oa["artist"] = ["Tester"]
            t_oa["R128_TRACK_GAIN"] = ["-1280"]  # -5.0 dB @ -23 LUFS -> 0.0 dB @ -18 LUFS
            t_oa.save()

            t_ob = OggOpus(str(opus_b))
            t_ob["title"] = ["Loudness Offset"]
            t_ob["artist"] = ["Tester"]
            t_ob["R128_TRACK_GAIN"] = ["-512"]  # -2.0 dB @ -23 LUFS -> +3.0 dB @ -18 LUFS
            t_ob.save()

            t_fa = FLAC(str(flac_a))
            t_fa["title"] = ["Loudness Parity"]
            t_fa["artist"] = ["Tester"]
            t_fa["REPLAYGAIN_TRACK_GAIN"] = ["0.00 dB"]
            t_fa["REPLAYGAIN_TRACK_PEAK"] = ["0.912"]
            t_fa.save()

            con = get_connection(db_path)
            try:
                scan_library(con, media_root=media_root, covers_dir=covers_dir)
                rows = {
                    r["relative_posix_path"]: r
                    for r in con.execute(
                        """
                        SELECT relative_posix_path, r128_track_gain_db,
                               replaygain_track_gain_db, normalized_gain_db
                        FROM audio_files;
                        """
                    ).fetchall()
                }
                self.assertAlmostEqual(float(rows["opus_daily/track_a.opus"]["r128_track_gain_db"]), -5.0, places=4)
                self.assertAlmostEqual(float(rows["opus_daily/track_a.opus"]["normalized_gain_db"]), 0.0, places=4)
                self.assertAlmostEqual(float(rows["flac_archive/track_a.flac"]["replaygain_track_gain_db"]), 0.0, places=4)
                self.assertAlmostEqual(float(rows["flac_archive/track_a.flac"]["normalized_gain_db"]), 0.0, places=4)
                self.assertAlmostEqual(float(rows["opus_daily/track_b.opus"]["normalized_gain_db"]), 3.0, places=4)
            finally:
                con.close()

    def test_4_cover_extraction_dedup_webp_and_wcag_hsl_palette(self) -> None:
        # Casos extremos de paleta HSL: blanco puro, negro puro, amarillo neón y bitono
        extremes = {
            "white": _make_cover_png_bytes((250, 250, 250)),
            "black": _make_cover_png_bytes((5, 5, 5)),
            "neon_yellow": _make_cover_png_bytes((255, 255, 0)),
            "coral_teal": _make_two_tone_png_bytes((22, 160, 145), (255, 95, 70)),
        }
        for label, png_bytes in extremes.items():
            with self.subTest(palette_case=label):
                with Image.open(io.BytesIO(png_bytes)) as img:
                    pal = compute_safe_dark_palette(img)
                c_text_bg = contrast_ratio(pal["text_contrast_hex"], pal["bg_dark_hex"])
                c_text_dom = contrast_ratio(pal["text_contrast_hex"], pal["dominant_hex"])
                c_acc_bg = contrast_ratio(pal["accent_hex"], pal["bg_dark_hex"])
                self.assertGreaterEqual(c_text_bg, 7.0, msg=f"{label}: {pal}")
                self.assertGreaterEqual(c_text_dom, 4.5, msg=f"{label}: {pal}")
                self.assertGreaterEqual(c_acc_bg, 4.5, msg=f"{label}: {pal}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "data" / "covers"
            init_db(db_path)

            wav_src = tmp_dir / "tone.wav"
            sf.write(str(wav_src), _synthesize_musical_signal(duration_s=2.0), 22050, subtype="PCM_16")

            # FLAC con portada incrustada (700x700 -> debe reducirse a <= 512x512 WebP)
            flac_path = media_root / "flac_archive" / "AlbumOne" / "01_embedded.flac"
            _encode_with_ffmpeg(wav_src, flac_path, ["-c:a", "flac"])
            cover_bytes = extremes["coral_teal"]
            pic = Picture()
            pic.type = 3
            pic.mime = "image/png"
            pic.data = cover_bytes
            f_tag = FLAC(str(flac_path))
            f_tag["title"] = ["Embedded Cover Song"]
            f_tag["artist"] = ["Cover Artist"]
            f_tag["album"] = ["Album One"]
            f_tag.add_picture(pic)
            f_tag.save()

            # MP3 en carpeta con cover.png idéntico -> debe deduplicarse al mismo cover_hash
            mp3_dir = media_root / "opus_daily" / "AlbumFolder"
            mp3_path = mp3_dir / "01_folder.mp3"
            _encode_with_ffmpeg(wav_src, mp3_path, ["-c:a", "libmp3lame", "-b:a", "128k"])
            (mp3_dir / "cover.png").write_bytes(cover_bytes)
            m_tag = MP3(str(mp3_path))
            if m_tag.tags is None:
                m_tag.add_tags()
            m_tag.tags.add(TIT2(encoding=3, text="Folder Cover Song"))
            m_tag.tags.add(TPE1(encoding=3, text="Folder Artist"))
            m_tag.tags.add(TALB(encoding=3, text="Album Folder"))
            m_tag.save()

            con = get_connection(db_path)
            try:
                scan_library(con, media_root=media_root, covers_dir=covers_dir)
                covers = con.execute("SELECT * FROM cover_artworks;").fetchall()
                self.assertEqual(len(covers), 1)
                c = covers[0]
                self.assertLessEqual(int(c["width_px"]), 512)
                self.assertLessEqual(int(c["height_px"]), 512)
                self.assertTrue(str(c["thumb_rel_path"]).startswith("data/covers/"))
                self.assertTrue(str(c["thumb_rel_path"]).endswith(".webp"))
                webp_files = list(covers_dir.glob("*.webp"))
                self.assertEqual(len(webp_files), 1)

                # Ambos tracks apuntan al mismo cover_hash deduplicado
                hashes = [
                    r[0]
                    for r in con.execute("SELECT cover_hash FROM tracks ORDER BY track_id;").fetchall()
                ]
                self.assertEqual(len(hashes), 2)
                self.assertEqual(hashes[0], hashes[1])
            finally:
                con.close()

    def test_5_krumhansl_camelot_bpm_detection_and_incremental_analysis(self) -> None:
        self.assertEqual(parse_initial_key_to_camelot("Am"), "8A")
        self.assertEqual(parse_initial_key_to_camelot("C major"), "8B")
        self.assertEqual(parse_initial_key_to_camelot("f#m"), "11A")
        self.assertEqual(parse_initial_key_to_camelot("12a"), "12A")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            # 1) Señal FLAC en La menor (A3=220, C4=261.63, E4=329.63) a 102 BPM -> 8A
            wav_am = tmp_dir / "am_102.wav"
            sf.write(
                str(wav_am),
                _synthesize_musical_signal(
                    duration_s=8.0,
                    bpm=102.0,
                    chord_freqs_hz=(220.0, 261.6256, 329.6276),
                ),
                22050,
                subtype="PCM_16",
            )
            flac_am = media_root / "flac_archive" / "am_102.flac"
            _encode_with_ffmpeg(wav_am, flac_am, ["-c:a", "flac"])
            t1 = FLAC(str(flac_am))
            t1["title"] = ["Minor Pulse 102"]
            t1["artist"] = ["Synth Lab"]
            t1.save()

            # 2) Señal M4A/AAC en Do mayor (C4=261.63, E4=329.63, G4=392.00) a 124 BPM -> 8B (prueba fallback ffmpeg)
            wav_cmaj = tmp_dir / "cmaj_124.wav"
            sf.write(
                str(wav_cmaj),
                _synthesize_musical_signal(
                    duration_s=8.0,
                    bpm=124.0,
                    chord_freqs_hz=(261.6256, 329.6276, 391.9954),
                ),
                22050,
                subtype="PCM_16",
            )
            m4a_cmaj = media_root / "opus_daily" / "cmaj_124.m4a"
            _encode_with_ffmpeg(wav_cmaj, m4a_cmaj, ["-c:a", "aac", "-b:a", "128k"])
            t2 = MP4(str(m4a_cmaj))
            t2["\xa9nam"] = ["Major Pulse 124"]
            t2["\xa9ART"] = ["Synth Lab"]
            t2.save()

            res_am = analyze_audio_file(flac_am)
            self.assertEqual(res_am.camelot_code, "8A")
            self.assertIsNotNone(res_am.bpm)
            self.assertLessEqual(abs(float(res_am.bpm) - 102.0), 2.5, msg=f"BPM={res_am.bpm}")

            res_cm = analyze_audio_file(m4a_cmaj)
            self.assertEqual(res_cm.camelot_code, "8B")
            self.assertIsNotNone(res_cm.bpm)
            self.assertLessEqual(abs(float(res_cm.bpm) - 124.0), 2.5, msg=f"BPM={res_cm.bpm}")

            con = get_connection(db_path)
            try:
                # Escaneo sin análisis primero (--skip-analysis equivalente)
                scan_res = scan_library(
                    con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False
                )
                self.assertEqual(scan_res.files_inserted, 2)
                self.assertIsNone(scan_res.analysis_batch)
                self.assertEqual(
                    con.execute("SELECT COUNT(*) FROM track_audio_features;").fetchone()[0], 0
                )

                # Primera ejecución incremental con limit=1
                b1 = analyze_pending_tracks(con, media_root, limit=1, force=False)
                self.assertEqual(b1.tracks_queued, 1)
                self.assertEqual(b1.tracks_analyzed, 1)

                # Segunda ejecución sin limit analiza solo la pista restante
                b2 = analyze_pending_tracks(con, media_root, force=False)
                self.assertEqual(b2.tracks_queued, 1)
                self.assertEqual(b2.tracks_analyzed, 1)

                # Tercera ejecución sin force -> 0 en cola (reanudable/idempotente)
                b3 = analyze_pending_tracks(con, media_root, force=False)
                self.assertEqual(b3.tracks_queued, 0)

                # Todos los camelot_code existen en camelot_keys
                valid_codes = {
                    r[0] for r in con.execute("SELECT camelot_code FROM camelot_keys;").fetchall()
                }
                feat_rows = con.execute(
                    "SELECT camelot_code, key_confidence, bpm, analyzer_version FROM track_audio_features;"
                ).fetchall()
                self.assertEqual(len(feat_rows), 2)
                for fr in feat_rows:
                    self.assertIn(fr["camelot_code"], valid_codes)
                    self.assertGreaterEqual(float(fr["key_confidence"]), 0.0)
                    self.assertLessEqual(float(fr["key_confidence"]), 1.0)
                    self.assertEqual(fr["analyzer_version"], ANALYZER_VERSION)
            finally:
                con.close()

    def test_6_macro_genres_spotify_unification_and_cli_commands(self) -> None:
        self.assertEqual(classify_macro_genre(["Latin Urban", "Reggaetón"]), "reggaeton_urbano")
        self.assertEqual(classify_macro_genre(["Salsa"]), "salsa_latina")
        self.assertEqual(classify_macro_genre(["Baile Funk"]), "funk_br")
        self.assertEqual(classify_macro_genre(["Neo-Soul", "R&B"]), "rnb_soul")
        self.assertEqual(classify_macro_genre(["City Pop"]), "jpop_citypop")
        self.assertEqual(classify_macro_genre(["Solo Piano"]), "piano_estudio")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            # Importar semilla sintética de Spotify (contiene "Midnight City" de "M83")
            seed_paths = generate_synthetic_dataset(tmp_dir / "seed")
            con = get_connection(db_path)
            try:
                import_spotify_extended_file(con, seed_paths["spotify_json"])
                spotify_track_id = int(
                    con.execute(
                        "SELECT track_id FROM tracks WHERE canonical_title = 'Midnight City';"
                    ).fetchone()[0]
                )

                # Crear archivos locales: uno que unifica con Spotify M83 y otro de piano de estudio
                wav_src = tmp_dir / "tone.wav"
                sf.write(str(wav_src), _synthesize_musical_signal(duration_s=2.0), 22050, subtype="PCM_16")

                m83_opus = media_root / "opus_daily" / "M83 - Midnight City.opus"
                piano_flac = media_root / "flac_archive" / "Focus" / "Nocturne.flac"
                _encode_with_ffmpeg(wav_src, m83_opus, ["-c:a", "libopus", "-b:a", "96k"])
                _encode_with_ffmpeg(wav_src, piano_flac, ["-c:a", "flac"])

                t_m83 = OggOpus(str(m83_opus))
                t_m83["title"] = ["Midnight City (2021 Remaster)"]
                t_m83["artist"] = ["M83"]
                t_m83["genre"] = ["Synthpop; Electronic"]
                t_m83.save()

                t_piano = FLAC(str(piano_flac))
                t_piano["title"] = ["Soft Rain Study"]
                t_piano["artist"] = ["Atelier Piano"]
                t_piano["genre"] = ["Solo Piano"]
                t_piano.save()
            finally:
                con.close()

            # Ejecutar CLI scan-library, analyze-audio, library-stats y check
            p_scan = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.cli",
                    "--db",
                    str(db_path),
                    "scan-library",
                    "--root",
                    str(media_root),
                    "--covers-dir",
                    str(covers_dir),
                    "--skip-analysis",
                ],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_scan.returncode, 0, msg=p_scan.stderr or p_scan.stdout)
            self.assertIn("SCAN OK", p_scan.stdout)

            p_an = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.cli",
                    "--db",
                    str(db_path),
                    "analyze-audio",
                    "--root",
                    str(media_root),
                ],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_an.returncode, 0, msg=p_an.stderr or p_an.stdout)
            self.assertIn("analizados=2", p_an.stdout)

            p_stats = subprocess.run(
                [sys.executable, "-m", "src.cli", "--db", str(db_path), "library-stats"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_stats.returncode, 0, msg=p_stats.stderr or p_stats.stdout)
            self.assertIn("DJUTA Library Stats", p_stats.stdout)
            self.assertIn("2 disponibles", p_stats.stdout)

            p_check = subprocess.run(
                [sys.executable, "-m", "src.cli", "--db", str(db_path), "check"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_check.returncode, 0, msg=p_check.stderr or p_check.stdout)
            self.assertIn("no-STRICT=0", p_check.stdout)
            self.assertIn("FK errors=0", p_check.stdout)

            con = get_connection(db_path)
            try:
                # Verificar enlace canónico: M83 local apunta al mismo track_id de Spotify
                local_m83_tid = int(
                    con.execute(
                        """
                        SELECT track_id FROM audio_files
                        WHERE relative_posix_path = 'opus_daily/M83 - Midnight City.opus';
                        """
                    ).fetchone()[0]
                )
                self.assertEqual(local_m83_tid, spotify_track_id)

                # Verificar géneros crudos intactos + macro-género normalizado
                raw_names = {
                    r[0]
                    for r in con.execute(
                        """
                        SELECT g.genre_name
                        FROM track_genres tg
                        JOIN genres g ON g.genre_id = tg.genre_id
                        WHERE tg.track_id = ?;
                        """,
                        (spotify_track_id,),
                    ).fetchall()
                }
                self.assertEqual(raw_names, {"Synthpop", "Electronic"})
                m83_macro = con.execute(
                    "SELECT macro_genre_slug FROM tracks WHERE track_id = ?;",
                    (spotify_track_id,),
                ).fetchone()[0]
                self.assertEqual(m83_macro, "pop_clasico")

                # Verificar coherencia de piano_estudio con exclusión Wrapped
                piano_row = con.execute(
                    """
                    SELECT t.track_id, t.macro_genre_slug
                    FROM tracks t
                    WHERE t.canonical_title = 'Soft Rain Study';
                    """
                ).fetchone()
                self.assertEqual(piano_row["macro_genre_slug"], "piano_estudio")
                piano_excl_tags = con.execute(
                    """
                    SELECT tg.tag_slug, tg.exclude_from_wrapped
                    FROM track_tags tt
                    JOIN tags tg ON tg.tag_id = tt.tag_id
                    WHERE tt.track_id = ? AND tg.exclude_from_wrapped = 1;
                    """,
                    (int(piano_row["track_id"]),),
                ).fetchall()
                self.assertGreaterEqual(len(piano_excl_tags), 1)
            finally:
                con.close()


if __name__ == "__main__":
    unittest.main()
