"""Tests herméticos de Fase 5B: Editor Visual de Transiciones + Escucha Inteligente de Decks."""

from __future__ import annotations

import json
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
    DEFAULT_BARS_FALLBACK_SEC,
    bars_to_seconds,
    get_transition_curve_presets,
    sanitize_transition_curve,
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
    tag["album"] = ["Visual Mix Test"]
    tag["genre"] = [genre]
    tag.save()


class TestPhase5BVisualTransition(unittest.TestCase):
    """Suite hermética de Fase 5B sobre TemporaryDirectory."""

    def _build_fixture(
        self,
        tmp_dir: Path,
        specs: list[dict[str, object]],
    ) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase5b.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        for idx, spec in enumerate(specs, start=1):
            wav_path = tmp_dir / f"tone_{idx}.wav"
            sf.write(str(wav_path), _synth_tone(freq_hz=180.0 + idx * 45.0), 22050, subtype="PCM_16")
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
                        VALUES (?, ?, 0.95, ?, 0.92, 0.72, 'test-5b')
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

    def test_1_idempotent_migration_from_phase5a_preserves_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "migrate_5b.db"
            init_db(db_path)

            con = get_connection(db_path)
            try:
                with con:
                    con.execute("INSERT INTO tracks (track_id, canonical_title) VALUES (1, 'Track A');")
                    con.execute("INSERT INTO tracks (track_id, canonical_title) VALUES (2, 'Track B');")
                    # Reemplazar mix_transitions con el esquema exacto de Fase 5A (13 columnas) + fila existente
                    con.execute("DROP TABLE mix_transitions;")
                    con.executescript(
                        """
                        CREATE TABLE mix_transitions (
                            id                      INTEGER PRIMARY KEY,
                            from_track_id           INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
                            to_track_id             INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
                            out_point_sec           REAL NOT NULL DEFAULT 0.0 CHECK (out_point_sec >= 0.0),
                            in_point_sec            REAL NOT NULL DEFAULT 0.0 CHECK (in_point_sec >= 0.0),
                            crossfade_sec           REAL NOT NULL DEFAULT 8.0 CHECK (crossfade_sec >= 0.0 AND crossfade_sec <= 60.0),
                            curve_type              TEXT NOT NULL DEFAULT 'equal_power'
                                                    CHECK (curve_type IN ('equal_power', 'linear', 'fast_cut')),
                            bass_swap               INTEGER NOT NULL DEFAULT 0 CHECK (bass_swap IN (0, 1)),
                            bpm_sync                INTEGER NOT NULL DEFAULT 0 CHECK (bpm_sync IN (0, 1)),
                            compatibility_score     REAL CHECK (compatibility_score IS NULL OR (compatibility_score >= 0.0 AND compatibility_score <= 100.0)),
                            notes                   TEXT,
                            created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                            updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                        ) STRICT;
                        """
                    )
                    con.execute(
                        """
                        INSERT INTO mix_transitions (
                            from_track_id, to_track_id, out_point_sec, in_point_sec,
                            crossfade_sec, curve_type, bass_swap, bpm_sync, compatibility_score, notes
                        )
                        VALUES (1, 2, 85.5, 4.0, 8.0, 'equal_power', 1, 0, 91.5, 'Legacy 5A row');
                        """
                    )
            finally:
                con.close()

            # Ejecutar init_db dos veces seguidas -> migración aditiva e idempotente
            init_db(db_path)
            init_db(db_path)

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)

            con = get_connection(db_path)
            try:
                cols = {str(r[1]) for r in con.execute("PRAGMA table_info(mix_transitions);").fetchall()}
                self.assertTrue(
                    {"overlap_bars", "transition_preset", "deck_a_curve_json", "deck_b_curve_json"}.issubset(cols)
                )

                row = con.execute("SELECT * FROM mix_transitions WHERE notes = 'Legacy 5A row';").fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(float(row["out_point_sec"]), 85.5)
                self.assertEqual(int(row["overlap_bars"]), 4)
                self.assertEqual(str(row["transition_preset"]), "equal_power")
                self.assertIsNone(row["deck_a_curve_json"])
                self.assertIsNone(row["deck_b_curve_json"])
            finally:
                con.close()

    def test_2_bars_to_seconds_and_curve_presets(self) -> None:
        self.assertAlmostEqual(bars_to_seconds(102.0, 4), 9.41, places=2)
        self.assertAlmostEqual(bars_to_seconds(120.0, 2), 4.0, places=2)
        self.assertAlmostEqual(bars_to_seconds(120.0, 8), 16.0, places=2)
        self.assertEqual(bars_to_seconds(None, 4), DEFAULT_BARS_FALLBACK_SEC)
        self.assertEqual(bars_to_seconds(0.0, 4), DEFAULT_BARS_FALLBACK_SEC)
        self.assertEqual(bars_to_seconds(-95.0, 4), DEFAULT_BARS_FALLBACK_SEC)

        presets = get_transition_curve_presets()
        self.assertEqual(set(presets.keys()), {"late_vocal_cut", "equal_power", "drop_swap", "smooth_in"})

        for key, spec in presets.items():
            self.assertIn("label", spec)
            self.assertIn("curve_type", spec)
            for lane_key in ("deck_a", "deck_b"):
                pts = spec[lane_key]
                self.assertGreaterEqual(len(pts), 4, msg=f"{key}.{lane_key}")
                prev_t = -1.0
                for t_val, g_val in pts:
                    self.assertGreaterEqual(t_val, 0.0)
                    self.assertLessEqual(t_val, 1.0)
                    self.assertGreaterEqual(g_val, 0.0)
                    self.assertLessEqual(g_val, 1.0)
                    self.assertGreaterEqual(t_val, prev_t)
                    prev_t = t_val

        # late_vocal_cut mantiene Deck A al 100% hasta al menos el 70% de la caja
        late_a = presets["late_vocal_cut"]["deck_a"]
        self.assertTrue(any(t >= 0.70 and g == 1.0 for t, g in late_a))

        # Sanitización de curvas: clamp + ordenación y rechazo ante entrada corrupta
        cleaned = sanitize_transition_curve([[1.2, 1.5], [0.0, -0.2], [0.5, 0.8]])
        self.assertEqual(cleaned, [[0.0, 0.0], [0.5, 0.8], [1.0, 1.0]])
        with self.assertRaises(ValueError):
            sanitize_transition_curve("no-es-json")
        with self.assertRaises(ValueError):
            sanitize_transition_curve([[0.0, 1.0]])  # menos de 2 puntos

    def test_3_api_presets_and_transitions_curves_backcompat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            specs = [
                {"title": "Vocal Track A", "artist": "Artista A", "bpm": 102.0, "camelot": "8A", "genre": "Reguetón"},
                {"title": "Groove Track B", "artist": "Artista B", "bpm": 102.0, "camelot": "9A", "genre": "Reguetón"},
            ]
            cfg, ids = self._build_fixture(Path(tmp), specs)
            app = create_app(cfg)

            with TestClient(app) as client:
                r_presets = client.get("/api/mix/presets")
                self.assertEqual(r_presets.status_code, 200, msg=r_presets.text)
                p_data = r_presets.json()
                self.assertEqual(p_data["default_preset"], "equal_power")
                self.assertEqual(p_data["valid_bars"], [2, 4, 8])
                self.assertIn("late_vocal_cut", p_data["presets"])

                curve_a = [[0.0, 1.0], [0.7, 1.0], [0.85, 0.55], [1.0, 0.0]]
                curve_b = [[0.0, 0.0], [0.25, 0.55], [0.65, 0.85], [1.0, 1.0]]

                # Guardado completo Fase 5B
                r_post_5b = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": ids["Vocal Track A"],
                        "to_track_id": ids["Groove Track B"],
                        "out_point_sec": 74.2,
                        "in_point_sec": 8.0,
                        "crossfade_sec": 9.41,
                        "curve_type": "equal_power",
                        "overlap_bars": 4,
                        "transition_preset": "late_vocal_cut",
                        "deck_a_curve_json": json.dumps(curve_a),
                        "deck_b_curve_json": curve_b,
                        "bass_swap": True,
                        "bpm_sync": True,
                        "notes": "Corte tardío de voz en 4 barras",
                    },
                )
                self.assertEqual(r_post_5b.status_code, 201, msg=r_post_5b.text)
                created_5b = r_post_5b.json()
                self.assertEqual(created_5b["overlap_bars"], 4)
                self.assertEqual(created_5b["transition_preset"], "late_vocal_cut")
                self.assertEqual(created_5b["deck_a_curve"], curve_a)
                self.assertEqual(created_5b["deck_b_curve"], curve_b)
                self.assertEqual(json.loads(created_5b["deck_a_curve_json"]), curve_a)
                self.assertEqual(json.loads(created_5b["deck_b_curve_json"]), curve_b)

                # Retrocompatibilidad con payload antiguo Fase 5A (sin los nuevos campos)
                r_post_5a = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": ids["Vocal Track A"],
                        "to_track_id": ids["Groove Track B"],
                        "out_point_sec": 60.0,
                        "in_point_sec": 2.0,
                        "crossfade_sec": 8.0,
                        "curve_type": "linear",
                        "bass_swap": False,
                        "bpm_sync": False,
                    },
                )
                self.assertEqual(r_post_5a.status_code, 201, msg=r_post_5a.text)
                created_5a = r_post_5a.json()
                self.assertEqual(created_5a["overlap_bars"], 4)
                self.assertEqual(created_5a["transition_preset"], "equal_power")
                self.assertIsNone(created_5a["deck_a_curve_json"])
                self.assertIsNone(created_5a["deck_b_curve_json"])

                # Validación de curva inválida -> 400
                r_bad = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": ids["Vocal Track A"],
                        "to_track_id": ids["Groove Track B"],
                        "deck_a_curve_json": "curva-corrupta",
                    },
                )
                self.assertEqual(r_bad.status_code, 400)

                r_list = client.get("/api/mix/transitions")
                self.assertEqual(r_list.status_code, 200)
                items = r_list.json()["items"]
                self.assertEqual(len(items), 2)
                by_id = {item["id"]: item for item in items}
                self.assertEqual(by_id[created_5b["id"]]["transition_preset"], "late_vocal_cut")
                self.assertEqual(by_id[created_5b["id"]]["deck_a_curve"], curve_a)

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

    def test_4_frontend_phase5b_contracts_and_js_syntax(self) -> None:
        html_path = PROJECT_ROOT / "src" / "web" / "static" / "index.html"
        css_path = PROJECT_ROOT / "src" / "web" / "static" / "styles.css"
        app_js_path = PROJECT_ROOT / "src" / "web" / "static" / "app.js"
        mix_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_studio.js"
        visual_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_visual_editor.js"

        self.assertTrue(visual_js_path.is_file(), "mix_visual_editor.js debe existir")

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_file in (app_js_path, mix_js_path, visual_js_path):
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

        html = html_path.read_text(encoding="utf-8")
        css = css_path.read_text(encoding="utf-8")
        app_js = app_js_path.read_text(encoding="utf-8")
        mix_js = mix_js_path.read_text(encoding="utf-8")
        visual_js = visual_js_path.read_text(encoding="utf-8")

        for req_fragment in (
            'src="/static/mix_visual_editor.js"',
            'id="mix-visual-panel"',
            'id="mix-visual-canvas"',
            'id="mix-bars-group"',
            'id="mix-presets-group"',
            'data-preset="late_vocal_cut"',
            'id="mix-monitor-badge"',
            'id="mix-nudge-a-beat-minus"',
            'id="mix-nudge-b-beat-plus"',
        ):
            self.assertIn(req_fragment, html)

        self.assertLess(
            html.index('src="/static/mix_visual_editor.js"'),
            html.index('src="/static/mix_studio.js"'),
        )

        # Escucha inteligente + integración de curvas en mix_studio.js
        self.assertIn("Escuchando Deck B", mix_js)
        self.assertIn("Escuchando Deck A", mix_js)
        self.assertIn("DjutaVisualTransitionEditor", mix_js)
        self.assertIn("/api/mix/presets", mix_js)
        self.assertIn("applyCurveMixerGains", mix_js)

        # Editor visual interactivo en mix_visual_editor.js
        self.assertIn("pointerdown", visual_js)
        self.assertIn("pointermove", visual_js)
        self.assertIn("pointerup", visual_js)
        self.assertIn("late_vocal_cut", visual_js)

        # Reglas estrictas CSS y local-first
        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, app_js, mix_js, visual_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)


if __name__ == "__main__":
    unittest.main()
