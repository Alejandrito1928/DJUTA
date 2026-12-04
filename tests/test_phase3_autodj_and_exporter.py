"""Tests herméticos de Fase 3: Auto-DJ armónico, Mix Exporter ffmpeg, Dual-Deck UI y pulido."""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from mutagen.oggopus import OggOpus

from src.cli import _build_parser, main as cli_main
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.dj.autodj import (
    build_dj_plan,
    recommend_next_track,
    score_bpm_compatibility,
    score_camelot_compatibility,
)
from src.dj.mix_exporter import (
    compute_safe_crossfades,
    compute_track_start_timestamps,
    ensure_ffmpeg_available,
    probe_audio_duration_s,
)
from src.importers.local_scanner import scan_library
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _synth_tone(*, sr: int = 22050, duration_s: float = 2.4, freq_hz: float = 220.0) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float64) / float(sr)
    sig = 0.5 * np.sin(2.0 * math.pi * freq_hz * t) + 0.2 * np.sin(2.0 * math.pi * (freq_hz * 1.5) * t)
    return sig.astype(np.float32)


def _encode_ffmpeg(wav_path: Path, out_path: Path, args: list[str]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(wav_path), *args, str(out_path)],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))


class TestPhase3AutoDjAndExporter(unittest.TestCase):
    """Suite aislada de Fase 3 sobre TemporaryDirectory."""

    def _build_fixture_library(
        self,
        tmp_dir: Path,
        *,
        track_specs: list[dict[str, object]],
    ) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase3.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        for idx, spec in enumerate(track_specs, start=1):
            wav_path = tmp_dir / f"src_{idx}.wav"
            dur_s = float(spec.get("duration_s", 2.4))
            freq = float(spec.get("freq_hz", 220.0 + idx * 35.0))
            sf.write(str(wav_path), _synth_tone(duration_s=dur_s, freq_hz=freq), 22050, subtype="PCM_16")

            fmt = str(spec.get("codec", "opus"))
            title = str(spec["title"])
            artist = str(spec["artist"])
            genre = str(spec.get("genre", "Synthpop"))

            if fmt == "flac":
                out_file = media_root / "flac_archive" / artist / f"{title}.flac"
                _encode_ffmpeg(wav_path, out_file, ["-c:a", "flac"])
                tag = FLAC(str(out_file))
                tag["title"] = [title]
                tag["artist"] = [artist]
                tag["album"] = [str(spec.get("album", "DJUTA Mixes"))]
                tag["genre"] = [genre]
                if spec.get("rg_gain") is not None:
                    tag["REPLAYGAIN_TRACK_GAIN"] = [str(spec["rg_gain"])]
                tag.save()
            else:
                out_file = media_root / "opus_daily" / artist / f"{title}.opus"
                _encode_ffmpeg(wav_path, out_file, ["-c:a", "libopus", "-b:a", "96k"])
                tag = OggOpus(str(out_file))
                tag["title"] = [title]
                tag["artist"] = [artist]
                tag["album"] = [str(spec.get("album", "DJUTA Mixes"))]
                tag["genre"] = [genre]
                if spec.get("r128_gain") is not None:
                    tag["R128_TRACK_GAIN"] = [str(spec["r128_gain"])]
                tag.save()

        con = get_connection(db_path)
        title_to_id: dict[str, int] = {}
        try:
            scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
            rows = con.execute("SELECT track_id, canonical_title FROM tracks;").fetchall()
            for r in rows:
                title_to_id[str(r["canonical_title"])] = int(r["track_id"])

            with con:
                for spec in track_specs:
                    tid = title_to_id[str(spec["title"])]
                    con.execute(
                        """
                        INSERT INTO track_audio_features (
                            track_id, bpm, bpm_confidence, camelot_code, key_confidence,
                            energy_normalized, analyzer_version
                        )
                        VALUES (?, ?, 0.95, ?, 0.9, ?, 'test-fixture')
                        ON CONFLICT(track_id) DO UPDATE SET
                            bpm = excluded.bpm,
                            camelot_code = excluded.camelot_code,
                            energy_normalized = excluded.energy_normalized;
                        """,
                        (
                            tid,
                            spec.get("bpm"),
                            spec.get("camelot"),
                            spec.get("energy", 0.65),
                        ),
                    )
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
        return cfg, title_to_id

    def test_1_camelot_wheel_and_bpm_compatibility_rules(self) -> None:
        # Reglas Camelot: misma clave, +-1 con wrap circular 12<->1, relativo A<->B, energía y distante
        s_exact, r_exact, l_exact = score_camelot_compatibility("8A", "8A")
        self.assertEqual(s_exact, 100.0)
        self.assertEqual(r_exact, "exact_match")
        self.assertEqual(l_exact, "Armónico")

        s_wrap, r_wrap, l_wrap = score_camelot_compatibility("12A", "1A")
        self.assertGreaterEqual(s_wrap, 90.0)
        self.assertEqual(r_wrap, "adjacent_fifth")
        self.assertEqual(l_wrap, "Armónico")

        s_rel, r_rel, l_rel = score_camelot_compatibility("8A", "8B")
        self.assertGreaterEqual(s_rel, 88.0)
        self.assertEqual(r_rel, "relative_mode")
        self.assertEqual(l_rel, "Armónico")

        s_energy, r_energy, l_energy = score_camelot_compatibility("8A", "10A")
        self.assertEqual(r_energy, "energy_shift")
        self.assertEqual(l_energy, "Cambio de energía")
        self.assertGreater(s_energy, 65.0)

        s_dist, r_dist, l_dist = score_camelot_compatibility("8A", "2B")
        self.assertEqual(r_dist, "distant_key")
        self.assertEqual(l_dist, "Transición libre")
        self.assertLess(s_dist, 40.0)

        s_miss, r_miss, l_miss = score_camelot_compatibility("8A", None)
        self.assertEqual(r_miss, "unknown_key")
        self.assertEqual(l_miss, "Transición libre")
        self.assertEqual(s_miss, 50.0)

        # Reglas BPM: directa y doble/mitad de tempo (90 <-> 180)
        bpm_exact, d_exact, rel_exact = score_bpm_compatibility(120.0, 120.0)
        self.assertEqual(bpm_exact, 100.0)
        self.assertEqual(d_exact, 0.0)
        self.assertEqual(rel_exact, "direct")

        bpm_double, d_double, rel_double = score_bpm_compatibility(180.0, 90.0)
        self.assertGreaterEqual(bpm_double, 95.0)
        self.assertEqual(d_double, 0.0)
        self.assertEqual(rel_double, "double_time")

        bpm_half, d_half, rel_half = score_bpm_compatibility(90.0, 180.0)
        self.assertGreaterEqual(bpm_half, 95.0)
        self.assertEqual(d_half, 0.0)
        self.assertEqual(rel_half, "half_time")

        bpm_far, _, _ = score_bpm_compatibility(90.0, 128.0)
        self.assertLess(bpm_far, 45.0)

    def test_2_autodj_anti_repetition_and_two_track_edge_case(self) -> None:
        # A) Selección armónica + anti-repetición con 4 pistas
        with tempfile.TemporaryDirectory() as tmp:
            specs = [
                {"title": "Seed Track", "artist": "Art A", "bpm": 122.0, "camelot": "8A", "genre": "Synthpop"},
                {"title": "Harmonic Match", "artist": "Art B", "bpm": 124.0, "camelot": "9A", "genre": "Synthpop"},
                {"title": "Relative HalfTempo", "artist": "Art C", "bpm": 61.0, "camelot": "8B", "genre": "Synthpop"},
                {"title": "Distant Clash", "artist": "Art D", "bpm": 145.0, "camelot": "2B", "genre": "Solo Piano"},
            ]
            cfg, ids = self._build_fixture_library(Path(tmp), track_specs=specs)

            con = get_connection(cfg.db_path)
            try:
                rec1 = recommend_next_track(con, current_track_id=ids["Seed Track"], mode="autodj")
                self.assertIsNotNone(rec1)
                assert rec1 is not None
                self.assertEqual(rec1.track["track_id"], ids["Harmonic Match"])
                self.assertEqual(rec1.compatibility_label, "Armónico")
                self.assertIn("8A → 9A", rec1.reason)
                self.assertIn("ΔBPM", rec1.reason)

                # Excluir Harmonic Match -> debe elegir Relative HalfTempo antes que Distant Clash
                rec2 = recommend_next_track(
                    con,
                    current_track_id=ids["Seed Track"],
                    mode="autodj",
                    exclude_ids=[ids["Harmonic Match"]],
                )
                self.assertIsNotNone(rec2)
                assert rec2 is not None
                self.assertEqual(rec2.track["track_id"], ids["Relative HalfTempo"])
            finally:
                con.close()

        # B) Caso borde obligatorio: biblioteca con exactamente 2 canciones (alternancia limpia)
        with tempfile.TemporaryDirectory() as tmp2:
            two_specs = [
                {"title": "Track Uno", "artist": "Duo", "bpm": 120.0, "camelot": "8A", "genre": "Synthpop"},
                {"title": "Track Dos", "artist": "Duo", "bpm": 122.0, "camelot": "9A", "genre": "Synthpop"},
            ]
            cfg2, ids2 = self._build_fixture_library(Path(tmp2), track_specs=two_specs)
            t1, t2 = ids2["Track Uno"], ids2["Track Dos"]

            con = get_connection(cfg2.db_path)
            try:
                # Incluso si el historial reciente incluye t2, debe alternar a t2 y nunca repetir t1 ni devolver None
                r_from_1 = recommend_next_track(con, current_track_id=t1, exclude_ids=[t2])
                self.assertIsNotNone(r_from_1)
                assert r_from_1 is not None
                self.assertEqual(r_from_1.track["track_id"], t2)

                r_from_2 = recommend_next_track(con, current_track_id=t2, exclude_ids=[t1])
                self.assertIsNotNone(r_from_2)
                assert r_from_2 is not None
                self.assertEqual(r_from_2.track["track_id"], t1)

                plan = build_dj_plan(con, seed_track_id=t1, count=5, mode="autodj", crossfade_s=10.0)
                self.assertEqual([t["track_id"] for t in plan.tracks], [t1, t2])
                self.assertEqual(len(plan.transitions), 1)
            finally:
                con.close()

    def test_3_dj_api_endpoints_and_concurrency_no_sqlite_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            specs = [
                {"title": "Alpha", "artist": "A", "bpm": 120.0, "camelot": "8A", "genre": "House"},
                {"title": "Beta", "artist": "B", "bpm": 122.0, "camelot": "9A", "genre": "House"},
                {"title": "Gamma", "artist": "C", "bpm": 124.0, "camelot": "10A", "genre": "House"},
            ]
            cfg, ids = self._build_fixture_library(Path(tmp), track_specs=specs)
            app = create_app(cfg, init_database=True)

            with TestClient(app, raise_server_exceptions=False) as client:
                nxt = client.get("/api/dj/next", params={"current_track_id": ids["Alpha"], "mode": "autodj"})
                self.assertEqual(nxt.status_code, 200)
                nxt_json = nxt.json()
                self.assertEqual(nxt_json["track"]["track_id"], ids["Beta"])
                self.assertGreater(nxt_json["score"], 75.0)
                self.assertIn("recommended_crossfade_s", nxt_json)

                plan_res = client.post(
                    "/api/dj/plan",
                    json={"seed_track_id": ids["Alpha"], "count": 3, "mode": "autodj", "crossfade_s": 8.0},
                )
                self.assertEqual(plan_res.status_code, 200)
                plan_json = plan_res.json()
                self.assertEqual([t["track_id"] for t in plan_json["tracks"]], [ids["Alpha"], ids["Beta"], ids["Gamma"]])
                self.assertEqual(len(plan_json["transitions"]), 2)

                # Llamadas concurrentes para validar blindaje SQLite same-thread
                def _call_next(_: int) -> int:
                    return client.get("/api/dj/next", params={"current_track_id": ids["Alpha"]}).status_code

                def _call_plan(_: int) -> int:
                    return client.post("/api/dj/plan", json={"seed_track_id": ids["Alpha"], "count": 3}).status_code

                with ThreadPoolExecutor(max_workers=10) as pool:
                    next_codes = list(pool.map(_call_next, range(10)))
                    plan_codes = list(pool.map(_call_plan, range(8)))

                self.assertTrue(all(c == 200 for c in next_codes), msg=next_codes)
                self.assertTrue(all(c == 200 for c in plan_codes), msg=plan_codes)

    def test_4_mix_exporter_ffmpeg_short_tracks_tracklist_cli_and_path_traversal(self) -> None:
        # Cálculo determinista de recorte seguro en pistas cortas y timestamps
        safe_cfs = compute_safe_crossfades([2.2, 2.2, 2.2], requested_crossfade_s=10.0)
        self.assertEqual(len(safe_cfs), 2)
        for cf in safe_cfs:
            self.assertGreater(cf, 0.0)
            self.assertLessEqual(cf, 0.85 + 1e-6)
        starts = compute_track_start_timestamps([2.2, 2.2, 2.2], safe_cfs)
        self.assertEqual(starts[0], 0.0)
        self.assertAlmostEqual(starts[1], 2.2 - safe_cfs[0], places=3)
        self.assertAlmostEqual(starts[2], starts[1] + 2.2 - safe_cfs[1], places=3)

        # Error claro si falta ffmpeg
        with patch("src.dj.mix_exporter.shutil.which", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                ensure_ffmpeg_available()
            self.assertIn("ffmpeg", str(ctx.exception).lower())

        self.assertIsNotNone(shutil.which("ffmpeg"), "ffmpeg es obligatorio para probar exportación real")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            specs = [
                {
                    "title": "Short One",
                    "artist": "DJ A",
                    "bpm": 120.0,
                    "camelot": "8A",
                    "duration_s": 2.2,
                    "codec": "opus",
                    "r128_gain": "-1280",
                },
                {
                    "title": "Short Two",
                    "artist": "DJ B",
                    "bpm": 122.0,
                    "camelot": "9A",
                    "duration_s": 2.2,
                    "codec": "flac",
                    "rg_gain": "-2.50 dB",
                },
                {
                    "title": "Short Three",
                    "artist": "DJ C",
                    "bpm": 124.0,
                    "camelot": "10A",
                    "duration_s": 2.2,
                    "codec": "opus",
                },
            ]
            cfg, ids = self._build_fixture_library(tmp_dir, track_specs=specs)
            out_opus = tmp_dir / "cli_out" / "sesion_corta.opus"

            # Exportación vía CLI con --crossfade 10 sobre pistas de 2.2s (recorte seguro automático)
            rc = cli_main(
                [
                    "--db",
                    str(cfg.db_path),
                    "export-mix",
                    "--root",
                    str(cfg.media_root),
                    "--output",
                    str(out_opus),
                    "--tracks",
                    f"{ids['Short One']},{ids['Short Two']},{ids['Short Three']}",
                    "--crossfade",
                    "10",
                    "--format",
                    "opus",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_opus.is_file())
            self.assertGreater(out_opus.stat().st_size, 1000)

            exported_dur = probe_audio_duration_s(out_opus)
            self.assertGreater(exported_dur, 4.0)
            self.assertLess(exported_dur, 6.8)

            txt_path = out_opus.with_suffix(".txt")
            cue_path = out_opus.with_suffix(".cue")
            self.assertTrue(txt_path.is_file())
            self.assertTrue(cue_path.is_file())
            txt_body = txt_path.read_text(encoding="utf-8")
            cue_body = cue_path.read_text(encoding="utf-8")
            self.assertIn("Short One", txt_body)
            self.assertIn("Short Two", txt_body)
            self.assertIn("Short Three", txt_body)
            self.assertIn("01. [00:00]", txt_body)
            self.assertIn('TRACK 03 AUDIO', cue_body)

            # Endpoint /api/dj/export-mix: protección path traversal + exportación controlada en data/exports/
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                for bad_name in ("../escape.opus", "..\\escape.opus", "sub/nested.opus", "C:/evil.opus", "evil.sh"):
                    with self.subTest(bad_name=bad_name):
                        bad_res = client.post(
                            "/api/dj/export-mix",
                            json={"filename": bad_name, "seed_track_id": ids["Short One"], "count": 2},
                        )
                        self.assertEqual(bad_res.status_code, 403)

                ok_res = client.post(
                    "/api/dj/export-mix",
                    json={
                        "filename": "api_mix.opus",
                        "seed_track_id": ids["Short One"],
                        "count": 2,
                        "crossfade_s": 10.0,
                        "format": "opus",
                    },
                )
                self.assertEqual(ok_res.status_code, 201, msg=ok_res.text)
                ok_json = ok_res.json()
                expected_audio = tmp_dir / "data" / "exports" / "api_mix.opus"
                self.assertEqual(Path(ok_json["audio_path"]).resolve(), expected_audio.resolve())
                self.assertTrue(expected_audio.is_file())
                self.assertTrue(expected_audio.with_suffix(".txt").is_file())
                self.assertTrue(expected_audio.with_suffix(".cue").is_file())

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

    def test_5_frontend_js_syntax_and_phase3_ui_contracts(self) -> None:
        js_path = PROJECT_ROOT / "src" / "web" / "static" / "app.js"
        html_path = PROJECT_ROOT / "src" / "web" / "static" / "index.html"
        css_path = PROJECT_ROOT / "src" / "web" / "static" / "styles.css"
        cli_path = PROJECT_ROOT / "src" / "cli.py"

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

        html = html_path.read_text(encoding="utf-8")
        css = css_path.read_text(encoding="utf-8")
        js = js_path.read_text(encoding="utf-8")
        cli_src = cli_path.read_text(encoding="utf-8")

        # Dual-Deck permanente + selector Auto-DJ / crossfade + badge compatibilidad
        self.assertIn("audio-deck-a", html)
        self.assertIn("audio-deck-b", html)
        self.assertIn("select-crossfade", html)
        self.assertIn("incoming-compat-badge", html)
        self.assertIn("createMediaElementSource", js)
        self.assertIn("/api/dj/next", js)
        self.assertIn("Math.cos", js)
        self.assertIn("Math.sin", js)
        self.assertIn("clearIncomingCardState", js)
        self.assertIn("cancelActiveCrossfade", js)

        # Pulido visual Fase 2: letras con color portada, scrollbars oscuros, cero blur/backdrop-filter
        self.assertIn("--lyric-active-bg", css)
        self.assertIn("--lyric-active-glow", css)
        self.assertIn("::-webkit-scrollbar", css)
        self.assertIn("scrollbar-width: thin", css)
        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)

        # Cierre rápido uvicorn con Ctrl+C en Windows
        self.assertIn("timeout_graceful_shutdown=2", cli_src)

        # Parser CLI export-mix
        parser = _build_parser()
        args = parser.parse_args(
            ["export-mix", "--output", "mix.opus", "--seed", "1", "--count", "4", "--crossfade", "8", "--format", "flac"]
        )
        self.assertEqual(args.command, "export-mix")
        self.assertEqual(args.format, "flac")
        self.assertEqual(args.crossfade, 8.0)


if __name__ == "__main__":
    unittest.main()
