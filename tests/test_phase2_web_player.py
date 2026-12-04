"""Tests herméticos de Fase 2: API FastAPI DJUTA.FM, Range streaming, .lrc, seguridad, EQ y telemetría."""

from __future__ import annotations

import io
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from mutagen.flac import FLAC, Picture
from mutagen.oggopus import OggOpus
from PIL import Image

from src.analytics.audio_analyzer import analyze_pending_tracks
from src.cli import _build_parser
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.importers.local_scanner import scan_library
from src.player.audio_engine import (
    build_lavfi_eq_filter,
    compute_effective_gain,
    parse_autoeq_parametric_txt,
)
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _make_cover_png(rgb: tuple[int, int, int], accent: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (500, 500), rgb)
    for x in range(120, 380):
        for y in range(120, 380):
            img.putpixel((x, y), accent)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _synth_signal(*, sr: int = 22050, duration_s: float = 4.0, bpm: float = 118.0) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float64) / float(sr)
    beat_period = 60.0 / bpm
    env = np.exp(-np.mod(t, beat_period) * 16.0)
    tone = (
        0.35 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.25 * np.sin(2.0 * math.pi * 261.6256 * t)
        + 0.20 * np.sin(2.0 * math.pi * 329.6276 * t)
    )
    mix = (tone * (0.5 + 0.5 * env)) + (0.3 * env * np.sin(2.0 * math.pi * 110.0 * t))
    peak = float(np.max(np.abs(mix))) or 1.0
    return (0.75 * mix / peak).astype(np.float32)


def _encode_ffmpeg(wav_path: Path, out_path: Path, args: list[str]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(wav_path), *args, str(out_path)],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))


class TestPhase2WebPlayer(unittest.TestCase):
    """Suite aislada de Fase 2 sobre TemporaryDirectory (sin tocar djuta.db real)."""

    def _build_fixture_env(self, tmp_dir: Path) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase2.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)

        init_db(db_path)

        wav_path = tmp_dir / "fixture.wav"
        sf.write(str(wav_path), _synth_signal(duration_s=4.0, bpm=118.0), 22050, subtype="PCM_16")

        # 1) Pista Opus con R128_TRACK_GAIN=-1280 (-5 dB -> 0 dB @ -18 LUFS), portada y .lrc
        opus_path = media_root / "opus_daily" / "M83" / "Midnight City.opus"
        _encode_ffmpeg(wav_path, opus_path, ["-c:a", "libopus", "-b:a", "96k"])
        opus_cover = _make_cover_png((45, 22, 70), (240, 100, 140))
        (opus_path.parent / "cover.png").write_bytes(opus_cover)

        o_tag = OggOpus(str(opus_path))
        o_tag["title"] = ["Midnight City"]
        o_tag["artist"] = ["M83"]
        o_tag["album"] = ["Hurry Up"]
        o_tag["date"] = ["2011"]
        o_tag["genre"] = ["Synthpop"]
        o_tag["R128_TRACK_GAIN"] = ["-1280"]
        o_tag.save()

        lrc_path = opus_path.with_suffix(".lrc")
        lrc_path.write_text(
            "[ti:Midnight City]\n"
            "[ar:M83]\n"
            "[offset:-500]\n"
            "[00:01.00][00:05.00]Waiting in a car\n"
            "[00:03.25]The city is my church\n",
            encoding="utf-8",
        )

        # 2) Pista FLAC con ReplayGain, portada incrustada, sin .lrc, género piano_estudio
        flac_path = media_root / "flac_archive" / "Atelier" / "Soft Nocturne.flac"
        _encode_ffmpeg(wav_path, flac_path, ["-c:a", "flac"])
        flac_cover = _make_cover_png((18, 82, 95), (255, 195, 90))
        pic = Picture()
        pic.type = 3
        pic.mime = "image/png"
        pic.data = flac_cover

        f_tag = FLAC(str(flac_path))
        f_tag["title"] = ["Soft Nocturne"]
        f_tag["artist"] = ["Atelier Piano"]
        f_tag["album"] = ["Focus Sessions"]
        f_tag["date"] = ["2024"]
        f_tag["genre"] = ["Solo Piano"]
        f_tag["REPLAYGAIN_TRACK_GAIN"] = ["-3.50 dB"]
        f_tag["REPLAYGAIN_TRACK_PEAK"] = ["0.95"]
        f_tag.add_picture(pic)
        f_tag.save()

        con = get_connection(db_path)
        try:
            scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
            analyze_pending_tracks(con, media_root, force=False)
            rows = con.execute(
                """
                SELECT t.track_id, t.canonical_title, af.audio_file_id
                FROM tracks t
                JOIN audio_files af ON af.track_id = t.track_id
                ORDER BY t.track_id ASC;
                """
            ).fetchall()
            ids: dict[str, int] = {}
            for r in rows:
                if r["canonical_title"] == "Midnight City":
                    ids["opus_track_id"] = int(r["track_id"])
                    ids["opus_af_id"] = int(r["audio_file_id"])
                else:
                    ids["flac_track_id"] = int(r["track_id"])
                    ids["flac_af_id"] = int(r["audio_file_id"])
        finally:
            con.close()

        cfg = DjutaConfig(
            project_root=PROJECT_ROOT,
            media_root=media_root,
            db_path=db_path,
            covers_dir=covers_dir,
            schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
            local_tz_offset_min=60,
            ollama_host="127.0.0.1:11434",
        )
        return cfg, ids

    def test_1_library_endpoints_tracks_albums_macro_genres_and_palette(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                health = client.get("/api/health")
                self.assertEqual(health.status_code, 200)
                h_data = health.json()
                self.assertEqual(h_data["app"], "DJUTA.FM")
                self.assertEqual(h_data["library"]["playable_tracks_count"], 2)

                tracks_res = client.get("/api/tracks")
                self.assertEqual(tracks_res.status_code, 200)
                t_payload = tracks_res.json()
                self.assertEqual(t_payload["total"], 2)

                by_title = {item["title"]: item for item in t_payload["items"]}
                opus_item = by_title["Midnight City"]
                self.assertEqual(opus_item["macro_genre_slug"], "pop_clasico")
                self.assertIsNotNone(opus_item["audio_features"]["bpm"])
                self.assertIsNotNone(opus_item["audio_features"]["camelot_code"])
                self.assertAlmostEqual(opus_item["audio"]["gain"]["track_gain_db"], 0.0, places=3)
                self.assertEqual(opus_item["palette"]["dominant_hex"][0], "#")
                self.assertEqual(opus_item["palette"]["accent_hex"][0], "#")
                self.assertEqual(opus_item["palette"]["bg_dark_hex"][0], "#")
                self.assertTrue(opus_item["has_synced_lrc"])

                # Filtro por query y macro-género
                q_res = client.get("/api/tracks", params={"q": "Nocturne"})
                self.assertEqual(q_res.status_code, 200)
                self.assertEqual(q_res.json()["total"], 1)

                mg_filter = client.get("/api/tracks", params={"macro_genre": "piano_estudio"})
                self.assertEqual(mg_filter.status_code, 200)
                self.assertEqual(mg_filter.json()["total"], 1)
                self.assertEqual(mg_filter.json()["items"][0]["track_id"], ids["flac_track_id"])

                detail_res = client.get(f"/api/tracks/{ids['flac_track_id']}")
                self.assertEqual(detail_res.status_code, 200)
                self.assertEqual(detail_res.json()["title"], "Soft Nocturne")

                alb_res = client.get("/api/albums")
                self.assertEqual(alb_res.status_code, 200)
                self.assertEqual(alb_res.json()["total"], 2)

                mg_res = client.get("/api/macro-genres")
                self.assertEqual(mg_res.status_code, 200)
                slugs = {item["macro_genre_slug"]: item for item in mg_res.json()["items"]}
                self.assertEqual(slugs["piano_estudio"]["playable_track_count"], 1)
                self.assertEqual(slugs["pop_clasico"]["playable_track_count"], 1)

    def test_2_cover_serving_audio_range_streaming_and_lrc_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                detail = client.get(f"/api/tracks/{ids['opus_track_id']}").json()
                cover_url = detail["palette"]["url"]
                self.assertTrue(cover_url.startswith("/api/covers/"))

                cov_res = client.get(cover_url)
                self.assertEqual(cov_res.status_code, 200)
                self.assertEqual(cov_res.headers["content-type"], "image/webp")
                self.assertGreater(len(cov_res.content), 100)

                # Streaming completo (200)
                full_res = client.get(f"/api/audio/{ids['opus_af_id']}")
                self.assertEqual(full_res.status_code, 200)
                self.assertEqual(full_res.headers.get("accept-ranges"), "bytes")
                full_bytes = full_res.content
                self.assertGreater(len(full_bytes), 500)

                # Streaming parcial HTTP Range (206)
                part_res = client.get(
                    f"/api/audio/{ids['opus_af_id']}",
                    headers={"Range": "bytes=0-255"},
                )
                self.assertEqual(part_res.status_code, 206)
                self.assertEqual(len(part_res.content), 256)
                self.assertEqual(part_res.content, full_bytes[:256])
                self.assertIn("bytes 0-255/", part_res.headers["content-range"])

                # .lrc multi-timestamp + [offset:-500] ordenado por tiempo
                lrc_res = client.get(f"/api/tracks/{ids['opus_track_id']}/lyrics")
                self.assertEqual(lrc_res.status_code, 200)
                lrc_data = lrc_res.json()
                self.assertTrue(lrc_data["has_lrc"])
                self.assertTrue(lrc_data["is_synced"])
                lines = lrc_data["lines"]
                self.assertEqual(len(lines), 3)
                self.assertEqual([l["time_ms"] for l in lines], [500, 2750, 4500])
                self.assertEqual(lines[0]["text"], "Waiting in a car")
                self.assertEqual(lines[1]["text"], "The city is my church")
                self.assertEqual(lines[2]["text"], "Waiting in a car")

                # Pista sin .lrc -> respuesta limpia
                no_lrc = client.get(f"/api/tracks/{ids['flac_track_id']}/lyrics")
                self.assertEqual(no_lrc.status_code, 200)
                self.assertFalse(no_lrc.json()["has_lrc"])
                self.assertEqual(no_lrc.json()["lines"], [])

    def test_3_path_traversal_blocked_on_audio_and_covers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg, _ = self._build_fixture_env(tmp_dir)

            # Archivos sensibles fuera de MEDIA_ROOT y covers_dir
            (tmp_dir / "secret.opus").write_bytes(b"SECRET_AUDIO")
            (tmp_dir / "secret.txt").write_bytes(b"SECRET_TEXT")
            (cfg.covers_dir / "nested").mkdir(parents=True, exist_ok=True)
            (cfg.covers_dir / "nested" / "bad.webp").write_bytes(b"NESTED")

            # Registro manipulado en audio_files con traversal
            con = get_connection(cfg.db_path)
            try:
                tid = int(con.execute("SELECT track_id FROM tracks LIMIT 1;").fetchone()[0])
                with con:
                    cur = con.execute(
                        """
                        INSERT INTO audio_files (
                            track_id, storage_tier, relative_posix_path, file_xxhash64,
                            file_size_bytes, codec, sample_rate_hz, channels, duration_ms, is_available
                        )
                        VALUES (?, 'opus_daily', '../secret.opus', 'deadbeef', 12, 'opus', 48000, 2, 1000, 1);
                        """,
                        (tid,),
                    )
                    evil_af_id = int(cur.lastrowid)
            finally:
                con.close()

            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                bad_audio_paths = [
                    "../secret.opus",
                    "..\\secret.opus",
                    "opus_daily/../../secret.opus",
                    "/etc/passwd",
                    "C:/Windows/win.ini",
                    "opus_daily/M83/Midnight City.lrc",  # extensión no permitida como audio
                ]
                for p in bad_audio_paths:
                    with self.subTest(bad_audio_path=p):
                        res = client.get("/api/audio/by-path", params={"path": p})
                        self.assertEqual(res.status_code, 403)

                evil_id_res = client.get(f"/api/audio/{evil_af_id}")
                self.assertEqual(evil_id_res.status_code, 403)

                bad_cover_paths = [
                    "../secret.txt",
                    "..\\secret.txt",
                    "nested/bad.webp",
                    "C:/secret.webp",
                ]
                for cp in bad_cover_paths:
                    with self.subTest(bad_cover_query=cp):
                        res_q = client.get("/api/covers/by-path", params={"path": cp})
                        self.assertEqual(res_q.status_code, 403)

                self.assertEqual(client.get("/api/covers/..%2Fsecret.txt").status_code, 403)
                self.assertEqual(client.get("/api/covers/..%5Csecret.txt").status_code, 403)

    def test_4_normalization_r128_vs_replaygain_clipping_and_eq_profiles(self) -> None:
        # Cálculo determinista de ganancia + anti-clipping
        g_opus = compute_effective_gain(
            codec="opus",
            r128_track_gain_db=-5.0,
            eq_preamp_db=-3.2,
        )
        self.assertAlmostEqual(g_opus.track_gain_db, 0.0, places=4)
        self.assertAlmostEqual(g_opus.applied_gain_db, -3.2, places=4)
        self.assertEqual(g_opus.source, "r128_opus_plus_5db")

        g_clip = compute_effective_gain(
            codec="flac",
            replaygain_track_gain_db=4.0,
            replaygain_track_peak=0.95,
            eq_preamp_db=0.0,
            prevent_clipping=True,
        )
        self.assertTrue(g_clip.clipping_prevented)
        self.assertLessEqual(g_clip.linear_gain * 0.95, 1.0 + 1e-6)

        preamp, bands = parse_autoeq_parametric_txt(
            "Preamp: -4.5 dB\n"
            "Filter 1: ON LSC Fc 105 Hz Gain 3.2 dB Q 0.71\n"
            "Filter 2: ON PK Fc 2500 Hz Gain -2.0 dB Q 1.41\n"
        )
        self.assertAlmostEqual(preamp, -4.5, places=3)
        self.assertEqual(len(bands), 2)
        lavfi = build_lavfi_eq_filter(preamp, bands)
        self.assertIn("volume=-4.50dB", lavfi)
        self.assertIn("lowshelf=", lavfi)
        self.assertIn("anequalizer=", lavfi)

        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                eq_res = client.get("/api/eq/profiles")
                self.assertEqual(eq_res.status_code, 200)
                eq_data = eq_res.json()
                self.assertEqual(eq_data["active_profile_slug"], "flat")
                self.assertGreaterEqual(len(eq_data["profiles"]), 4)

                # Activar harman_ie (-3.2 dB preamp)
                act_res = client.post("/api/eq/active", json={"profile_slug": "harman_ie"})
                self.assertEqual(act_res.status_code, 200)
                self.assertEqual(act_res.json()["active_profile_slug"], "harman_ie")

                # Verificar ganancia combinada en el FLAC (-3.50 + (-3.20) = -6.70 dB)
                gain_res = client.get(f"/api/audio/{ids['flac_af_id']}/gain")
                self.assertEqual(gain_res.status_code, 200)
                g_json = gain_res.json()
                self.assertEqual(g_json["eq_profile_slug"], "harman_ie")
                self.assertAlmostEqual(g_json["gain"]["applied_gain_db"], -6.7, places=3)

                # Verificar exactamente 1 perfil activo en SQLite
                con = get_connection(cfg.db_path)
                try:
                    active_count = int(
                        con.execute("SELECT COUNT(*) FROM eq_profiles WHERE is_active_pc = 1;").fetchone()[0]
                    )
                    self.assertEqual(active_count, 1)
                finally:
                    con.close()

    def test_5_play_events_deduplication_and_wrapped_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                payload_opus = {
                    "track_id": ids["opus_track_id"],
                    "audio_file_id": ids["opus_af_id"],
                    "ms_played": 45000,
                    "played_at_utc": "2026-11-20T21:15:00Z",
                    "telemetry_source": "djuta_pc",
                    "reason_start": "clickrow",
                    "reason_end": "trackdone",
                    "is_skipped": False,
                }
                r1 = client.post("/api/play-events", json=payload_opus)
                self.assertEqual(r1.status_code, 201)
                self.assertTrue(r1.json()["inserted"])
                self.assertFalse(r1.json()["deduplicated"])
                self.assertEqual(r1.json()["listening_mode"], "normal")

                # Reenviar exactamente el mismo evento -> deduplicado sin insertar duplicado
                r2 = client.post("/api/play-events", json=payload_opus)
                self.assertEqual(r2.status_code, 200)
                self.assertFalse(r2.json()["inserted"])
                self.assertTrue(r2.json()["deduplicated"])
                self.assertEqual(r2.json()["event_id"], r1.json()["event_id"])

                # Pista de piano_estudio sin listening_mode explícito -> study_bg y excluida de Wrapped
                payload_piano = {
                    "track_id": ids["flac_track_id"],
                    "audio_file_id": ids["flac_af_id"],
                    "ms_played": 60000,
                    "played_at_utc": "2026-11-20T21:20:00Z",
                    "telemetry_source": "djuta_pwa",
                }
                r3 = client.post("/api/play-events", json=payload_piano)
                self.assertEqual(r3.status_code, 201)
                self.assertEqual(r3.json()["listening_mode"], "study_bg")

                recent = client.get("/api/play-events/recent")
                self.assertEqual(recent.status_code, 200)
                self.assertEqual(len(recent.json()["items"]), 2)

            con = get_connection(cfg.db_path)
            try:
                total_events = int(con.execute("SELECT COUNT(*) FROM play_events;").fetchone()[0])
                self.assertEqual(total_events, 2)
                wrapped_flags = {
                    int(r["track_id"]): int(r["include_in_wrapped"])
                    for r in con.execute("SELECT track_id, include_in_wrapped FROM v_play_events_enriched;").fetchall()
                }
                self.assertEqual(wrapped_flags[ids["opus_track_id"]], 1)
                self.assertEqual(wrapped_flags[ids["flac_track_id"]], 0)
            finally:
                con.close()

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)

    def test_6_cli_serve_and_static_ui_constraints(self) -> None:
        parser = _build_parser()
        args = parser.parse_args(["serve", "--host", "0.0.0.0", "--port", "8420", "--lan"])
        self.assertEqual(args.command, "serve")
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 8420)
        self.assertTrue(args.lan)

        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                idx_res = client.get("/")
                css_res = client.get("/static/styles.css")
                js_res = client.get("/static/app.js")
                man_res = client.get("/static/manifest.json")

                for res in (idx_res, css_res, js_res, man_res):
                    self.assertEqual(res.status_code, 200)

                html = idx_res.text
                css = css_res.text
                js = js_res.text

                self.assertIn("DJUTA.FM", html)
                self.assertIn("zone-current", html)
                self.assertIn("zone-lyrics", html)
                self.assertIn("zone-incoming", html)
                self.assertIn("zone-controls", html)

                # Cabecera rojo vino y cero backdrop-filter pesado
                self.assertIn("#7A1F2B", css)
                self.assertIn("#5C1620", css)
                self.assertNotIn("backdrop-filter", css)

                # Lógica de los 10 segundos y fusión de colores
                self.assertIn("remaining <= 10.0", js)
                self.assertIn("applyBackgroundPalette", js)

                # 100 % local-first: cero CDNs externos
                for asset_text in (html, css, js):
                    self.assertNotIn("https://", asset_text)
                    self.assertNotIn("http://", asset_text)


if __name__ == "__main__":
    unittest.main()
