"""Tests herméticos de Fase 5A: Mix Studio Core (SQLite 3FN, Camelot/BPM, ondas CPU, API y UI)."""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from mutagen.oggopus import OggOpus

from src.analytics.mix_engine import (
    DEFAULT_WAVEFORM_BINS,
    compute_waveform_peaks,
    evaluate_bpm_compatibility,
    evaluate_camelot_compatibility,
    evaluate_track_compatibility,
)
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.importers.local_scanner import scan_library
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _synth_tone(*, sr: int = 22050, duration_s: float = 2.0, freq_hz: float = 220.0) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float64) / float(sr)
    sig = 0.55 * np.sin(2.0 * math.pi * freq_hz * t) + 0.15 * np.sin(2.0 * math.pi * (freq_hz * 1.5) * t)
    return sig.astype(np.float32)


def _encode_opus(wav_path: Path, out_path: Path, *, title: str, artist: str, genre: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(wav_path), "-c:a", "libopus", "-b:a", "96k", str(out_path)],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    tag = OggOpus(str(out_path))
    tag["title"] = [title]
    tag["artist"] = [artist]
    tag["album"] = ["Mix Studio Test"]
    tag["genre"] = [genre]
    tag.save()


class TestPhase5AMixStudio(unittest.TestCase):
    """Suite hermética de Fase 5A sobre TemporaryDirectory."""

    def _build_fixture(
        self,
        tmp_dir: Path,
        specs: list[dict[str, object]],
    ) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase5a.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        for idx, spec in enumerate(specs, start=1):
            wav_path = tmp_dir / f"tone_{idx}.wav"
            sf.write(str(wav_path), _synth_tone(freq_hz=180.0 + idx * 40.0), 22050, subtype="PCM_16")
            out_opus = media_root / "opus_daily" / str(spec["artist"]) / f"{spec['title']}.opus"
            _encode_opus(
                wav_path,
                out_opus,
                title=str(spec["title"]),
                artist=str(spec["artist"]),
                genre=str(spec.get("genre", "Salsa")),
            )

        con = get_connection(db_path)
        title_to_id: dict[str, int] = {}
        try:
            scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
            for row in con.execute("SELECT track_id, canonical_title FROM tracks;").fetchall():
                title_to_id[str(row["canonical_title"])] = int(row["track_id"])

            with con:
                for spec in specs:
                    tid = title_to_id[str(spec["title"])]
                    con.execute(
                        """
                        INSERT INTO track_audio_features (
                            track_id, bpm, bpm_confidence, camelot_code, key_confidence,
                            energy_normalized, analyzer_version
                        )
                        VALUES (?, ?, 0.95, ?, 0.92, 0.7, 'test-5a')
                        ON CONFLICT(track_id) DO UPDATE SET
                            bpm = excluded.bpm,
                            camelot_code = excluded.camelot_code;
                        """,
                        (tid, spec.get("bpm"), spec.get("camelot")),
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

    def test_1_idempotent_migration_and_strict_tables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "migrate_5a.db"
            init_db(db_path)

            con = get_connection(db_path)
            try:
                with con:
                    con.execute(
                        "INSERT INTO tracks (track_id, canonical_title) VALUES (1, 'Track Preserved');"
                    )
                    # Simular BD heredada previa a Fase 5A eliminando las dos nuevas tablas
                    con.execute("DROP TABLE IF EXISTS mix_transitions;")
                    con.execute("DROP TABLE IF EXISTS track_waveforms;")
            finally:
                con.close()

            # Ejecutar init_db dos veces seguidas (migración idempotente)
            init_db(db_path)
            init_db(db_path)

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)
            self.assertIn("mix_transitions", report["counts"])
            self.assertIn("track_waveforms", report["counts"])

            con = get_connection(db_path)
            try:
                row = con.execute(
                    "SELECT canonical_title FROM tracks WHERE track_id = 1;"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["canonical_title"], "Track Preserved")

                mix_cols = {
                    str(r[1])
                    for r in con.execute("PRAGMA table_info(mix_transitions);").fetchall()
                }
                self.assertEqual(
                    mix_cols,
                    {
                        "id",
                        "from_track_id",
                        "to_track_id",
                        "out_point_sec",
                        "in_point_sec",
                        "crossfade_sec",
                        "curve_type",
                        "bass_swap",
                        "bpm_sync",
                        "compatibility_score",
                        "notes",
                        "created_at",
                        "updated_at",
                    },
                )
                wf_cols = {
                    str(r[1])
                    for r in con.execute("PRAGMA table_info(track_waveforms);").fetchall()
                }
                self.assertEqual(wf_cols, {"track_id", "peaks_json", "bins", "updated_at"})
            finally:
                con.close()

    def test_2_camelot_bpm_and_multigenre_compatibility_logic(self) -> None:
        # Misma clave
        c_same = evaluate_camelot_compatibility("12A", "12A")
        self.assertEqual(c_same.score, 100.0)
        self.assertEqual(c_same.relation, "exact_match")

        # Adyacente ±1 incluyendo wrap circular (12A -> 11A y 12A -> 1A)
        c_minus1 = evaluate_camelot_compatibility("12A", "11A")
        self.assertGreaterEqual(c_minus1.score, 90.0)
        self.assertEqual(c_minus1.relation, "adjacent_fifth")

        c_wrap = evaluate_camelot_compatibility("12A", "1A")
        self.assertGreaterEqual(c_wrap.score, 90.0)
        self.assertEqual(c_wrap.relation, "adjacent_fifth")

        # Relativo mayor/menor (12A <-> 12B)
        c_rel = evaluate_camelot_compatibility("12A", "12B")
        self.assertGreaterEqual(c_rel.score, 90.0)
        self.assertEqual(c_rel.relation, "relative_mode")

        # Salto energético (+2 y +7)
        c_plus2 = evaluate_camelot_compatibility("12A", "2A")
        self.assertEqual(c_plus2.relation, "energy_boost")
        self.assertGreaterEqual(c_plus2.score, 74.0)

        c_plus7 = evaluate_camelot_compatibility("12A", "7A")
        self.assertEqual(c_plus7.relation, "energy_boost")
        self.assertGreaterEqual(c_plus7.score, 74.0)

        # Baja compatibilidad / advertencia armónica
        c_low = evaluate_camelot_compatibility("12A", "6B")
        self.assertEqual(c_low.relation, "harmonic_warning")
        self.assertLess(c_low.score, 35.0)

        # BPM: directo, doble tempo y mitad tempo dentro de ±8 %, vs fuera de ±8 %
        b_half = evaluate_bpm_compatibility(140.0, 70.0)
        self.assertEqual(b_half.relation, "double_time")
        self.assertGreaterEqual(b_half.score, 95.0)

        b_double = evaluate_bpm_compatibility(70.0, 140.0)
        self.assertEqual(b_double.relation, "half_time")
        self.assertGreaterEqual(b_double.score, 95.0)

        b_tol = evaluate_bpm_compatibility(128.0, 65.0)  # 65*2 = 130 -> +1.56% (dentro de ±8%)
        self.assertEqual(b_tol.relation, "double_time")
        self.assertGreaterEqual(b_tol.score, 90.0)

        b_out = evaluate_bpm_compatibility(140.0, 60.0)  # 60*2 = 120 -> -14.3% (fuera de ±8%)
        self.assertEqual(b_out.relation, "direct")
        self.assertLess(b_out.score, 30.0)

        # Compatibilidad compuesta con multi-género y razón legible en español
        track_a = {
            "audio_features": {"camelot_code": "12A", "bpm": 100.0},
            "genres": ["Salsa", "Latin R&B"],
            "macro_genre_slug": "salsa_latina",
        }
        track_b_best = {
            "audio_features": {"camelot_code": "11A", "bpm": 103.0},
            "genres": ["Salsa"],
            "macro_genre_slug": "salsa_latina",
        }
        track_b_clash = {
            "audio_features": {"camelot_code": "6B", "bpm": 148.0},
            "genres": ["Electrónica"],
            "macro_genre_slug": "electronica",
        }

        ev_best = evaluate_track_compatibility(track_a, track_b_best)
        ev_clash = evaluate_track_compatibility(track_a, track_b_clash)
        self.assertGreater(ev_best.score, ev_clash.score)
        self.assertIn("12A → 11A", ev_best.reason)
        self.assertIn("Δ 3 BPM", ev_best.reason)
        self.assertIn("Salsa", ev_best.shared_genres)

    def test_3_mix_endpoints_compatible_waveform_cache_fallback_and_transitions_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            specs = [
                {"title": "Origen 12A", "artist": "DJ A", "bpm": 100.0, "camelot": "12A", "genre": "Salsa"},
                {"title": "Match 11A", "artist": "DJ B", "bpm": 102.0, "camelot": "11A", "genre": "Salsa"},
                {"title": "Clash 6B", "artist": "DJ C", "bpm": 145.0, "camelot": "6B", "genre": "Electrónica"},
            ]
            cfg, ids = self._build_fixture(Path(tmp), specs)
            app = create_app(cfg)

            with TestClient(app) as client:
                # 1. Compatibilidad
                r_comp = client.get(f"/api/mix/compatible/{ids['Origen 12A']}")
                self.assertEqual(r_comp.status_code, 200, msg=r_comp.text)
                comp_data = r_comp.json()
                self.assertEqual(comp_data["source_track_id"], ids["Origen 12A"])
                self.assertEqual(len(comp_data["items"]), 2)
                self.assertEqual(comp_data["items"][0]["track_id"], ids["Match 11A"])
                self.assertGreater(comp_data["items"][0]["score"], comp_data["items"][1]["score"])
                self.assertIn("harmonic_label", comp_data["items"][0])
                self.assertIn("reason", comp_data["items"][0])
                self.assertIn("Salsa", comp_data["items"][0]["genres"])
                self.assertNotIn("Otro", comp_data["items"][0]["genres"])

                self.assertEqual(client.get("/api/mix/compatible/999999").status_code, 404)

                # 2. Waveform en CPU + caché persistente en track_waveforms
                r_wf1 = client.get(f"/api/mix/waveform/{ids['Origen 12A']}")
                self.assertEqual(r_wf1.status_code, 200, msg=r_wf1.text)
                wf1 = r_wf1.json()
                self.assertEqual(wf1["bins"], DEFAULT_WAVEFORM_BINS)
                self.assertEqual(len(wf1["peaks"]), DEFAULT_WAVEFORM_BINS)
                self.assertFalse(wf1["cached"])
                self.assertFalse(wf1["is_fallback"])
                self.assertTrue(all(0.0 <= float(v) <= 1.0 for v in wf1["peaks"]))
                self.assertGreater(max(wf1["peaks"]), 0.2)

                r_wf2 = client.get(f"/api/mix/waveform/{ids['Origen 12A']}")
                self.assertEqual(r_wf2.status_code, 200)
                wf2 = r_wf2.json()
                self.assertTrue(wf2["cached"])
                self.assertEqual(wf2["peaks"], wf1["peaks"])

                # Fallback seguro si el archivo no puede decodificarse (sin 500)
                broken_path = cfg.media_root / "opus_daily" / "DJ C" / "Clash 6B.opus"
                broken_path.write_bytes(b"corrupt-audio-bytes")
                r_wf_bad = client.get(f"/api/mix/waveform/{ids['Clash 6B']}")
                self.assertEqual(r_wf_bad.status_code, 200)
                wf_bad = r_wf_bad.json()
                self.assertTrue(wf_bad["is_fallback"])
                self.assertEqual(len(wf_bad["peaks"]), DEFAULT_WAVEFORM_BINS)
                self.assertEqual(client.get("/api/mix/waveform/999999").status_code, 404)

                # Verificar fallback directo de compute_waveform_peaks ante ruta inexistente
                fb_peaks, fb_flag = compute_waveform_peaks(Path(tmp) / "no_existe.opus", bins=240)
                self.assertTrue(fb_flag)
                self.assertEqual(len(fb_peaks), 240)

                # 3. CRUD /api/mix/transitions
                r_post = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": ids["Origen 12A"],
                        "to_track_id": ids["Match 11A"],
                        "out_point_sec": 92.5,
                        "in_point_sec": 4.0,
                        "crossfade_sec": 8.0,
                        "curve_type": "equal_power",
                        "bass_swap": True,
                        "bpm_sync": True,
                        "notes": "Cruce armónico con Bass Swap",
                    },
                )
                self.assertEqual(r_post.status_code, 201, msg=r_post.text)
                created = r_post.json()
                tr_id = created["id"]
                self.assertTrue(created["bass_swap"])
                self.assertTrue(created["bpm_sync"])
                self.assertIsNotNone(created["compatibility_score"])
                self.assertEqual(created["from_track"]["title"], "Origen 12A")
                self.assertEqual(created["to_track"]["title"], "Match 11A")

                r_list = client.get("/api/mix/transitions")
                self.assertEqual(r_list.status_code, 200)
                list_data = r_list.json()
                self.assertEqual(list_data["total"], 1)
                self.assertEqual(list_data["items"][0]["id"], tr_id)

                r_del = client.delete(f"/api/mix/transitions/{tr_id}")
                self.assertEqual(r_del.status_code, 200)
                self.assertEqual(client.delete(f"/api/mix/transitions/{tr_id}").status_code, 404)
                self.assertEqual(client.get("/api/mix/transitions").json()["total"], 0)

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

    def test_4_frontend_mix_studio_js_syntax_and_contracts(self) -> None:
        html_path = PROJECT_ROOT / "src" / "web" / "static" / "index.html"
        css_path = PROJECT_ROOT / "src" / "web" / "static" / "styles.css"
        app_js_path = PROJECT_ROOT / "src" / "web" / "static" / "app.js"
        mix_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_studio.js"

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_file in (app_js_path, mix_js_path):
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

        html = html_path.read_text(encoding="utf-8")
        css = css_path.read_text(encoding="utf-8")
        app_js = app_js_path.read_text(encoding="utf-8")
        mix_js = mix_js_path.read_text(encoding="utf-8")

        for req_id in (
            'id="btn-mix-studio"',
            'id="mix-studio-view"',
            'id="mix-a-waveform"',
            'id="mix-b-waveform"',
            'id="mix-b-sync-btn"',
            'id="mix-crossfader"',
            'id="mix-bass-swap"',
            'id="mix-btn-preview"',
            'id="mix-btn-save"',
            'id="mix-audio-a"',
            'id="mix-audio-b"',
            'src="/static/mix_studio.js"',
        ):
            self.assertIn(req_id, html)

        self.assertIn("createBiquadFilter", mix_js)
        self.assertIn("/api/mix/compatible/", mix_js)
        self.assertIn("/api/mix/waveform/", mix_js)
        self.assertIn("/api/mix/transitions", mix_js)

        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, app_js, mix_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)


if __name__ == "__main__":
    unittest.main()
