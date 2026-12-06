"""Tests herméticos de Fase 5C: Setlist Builder, Auto-Mix y Renderizado DSP en CPU."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from mutagen.oggopus import OggOpus

from src.analytics.mix_engine import evaluate_setlist_link, optimize_setlist_order
from src.analytics.mix_renderer import (
    TARGET_SAMPLE_RATE,
    mix_overlap_window,
    render_mix_set_from_db,
)
from src.cli import main as cli_main
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.importers.local_scanner import scan_library
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _synth_rich_tone(
    *,
    sr: int = 44100,
    duration_s: float = 4.0,
    bass_hz: float = 75.0,
    lead_hz: float = 440.0,
    amp: float = 0.45,
) -> np.ndarray:
    n = int(round(sr * duration_s))
    t = np.arange(n, dtype=np.float64) / float(sr)
    left = amp * np.sin(2.0 * math.pi * bass_hz * t) + (amp * 0.55) * np.sin(2.0 * math.pi * lead_hz * t)
    right = amp * np.sin(2.0 * math.pi * bass_hz * t + 0.1) + (amp * 0.55) * np.sin(2.0 * math.pi * (lead_hz * 1.01) * t)
    return np.column_stack((left, right)).astype(np.float32)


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
    tag["album"] = ["Setlist Test"]
    tag["genre"] = [genre]
    tag.save()


class TestPhase5CSetlistAndRender(unittest.TestCase):
    """Suite hermética de Fase 5C sobre TemporaryDirectory."""

    def _build_fixture(
        self,
        tmp_dir: Path,
        specs: list[dict[str, object]],
        *,
        use_wav: bool = False,
    ) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase5c.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        for idx, spec in enumerate(specs, start=1):
            dur = float(spec.get("duration_s", 4.0))
            wav_sig = _synth_rich_tone(
                sr=TARGET_SAMPLE_RATE,
                duration_s=dur,
                bass_hz=65.0 + idx * 10.0,
                lead_hz=330.0 + idx * 60.0,
                amp=float(spec.get("amp", 0.45)),
            )
            if use_wav:
                out_wav = media_root / "flac_archive" / str(spec["artist"]) / f"{spec['title']}.wav"
                out_wav.parent.mkdir(parents=True, exist_ok=True)
                sf.write(str(out_wav), wav_sig, TARGET_SAMPLE_RATE, subtype="PCM_16")
            else:
                tmp_wav = tmp_dir / f"tone_{idx}.wav"
                sf.write(str(tmp_wav), wav_sig, TARGET_SAMPLE_RATE, subtype="PCM_16")
                out_opus = media_root / "opus_daily" / str(spec["artist"]) / f"{spec['title']}.opus"
                _encode_opus(
                    tmp_wav,
                    out_opus,
                    title=str(spec["title"]),
                    artist=str(spec["artist"]),
                    genre=str(spec.get("genre", "Salsa")),
                )

        con = get_connection(db_path)
        title_to_id: dict[str, int] = {}
        try:
            if use_wav:
                with con:
                    for idx, spec in enumerate(specs, start=1):
                        artist_name = str(spec["artist"])
                        ar_row = con.execute(
                            "SELECT artist_id FROM artists WHERE canonical_name = ? LIMIT 1;",
                            (artist_name,),
                        ).fetchone()
                        if ar_row is None:
                            cur_ar = con.execute(
                                "INSERT INTO artists (canonical_name) VALUES (?);",
                                (artist_name,),
                            )
                            artist_id = int(cur_ar.lastrowid)
                        else:
                            artist_id = int(ar_row["artist_id"])

                        dur_ms = int(round(float(spec.get("duration_s", 4.0)) * 1000))
                        cur_tr = con.execute(
                            """
                            INSERT INTO tracks (canonical_title, duration_ms_canonical, language)
                            VALUES (?, ?, ?);
                            """,
                            (str(spec["title"]), dur_ms, str(spec.get("language", "es"))),
                        )
                        tid = int(cur_tr.lastrowid)
                        title_to_id[str(spec["title"])] = tid

                        con.execute(
                            "INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order) VALUES (?, ?, 'primary', 1);",
                            (tid, artist_id),
                        )

                        rel_posix = f"flac_archive/{artist_name}/{spec['title']}.wav"
                        wav_file = media_root / rel_posix
                        gain_db = float(spec.get("normalized_gain_db", -2.5))
                        con.execute(
                            """
                            INSERT INTO audio_files (
                                track_id, storage_tier, relative_posix_path, file_xxhash64,
                                file_size_bytes, codec, sample_rate_hz, bit_depth, channels,
                                duration_ms, is_true_lossless_source, normalized_gain_db,
                                lufs_integrated, peak_db, loudness_method, is_available
                            )
                            VALUES (?, 'flac_archive', ?, ?, ?, 'wav', ?, 16, 2, ?, 1, ?, -15.5, -1.2, 'lufs-18', 1);
                            """,
                            (tid, rel_posix, f"hash_{idx}", wav_file.stat().st_size, TARGET_SAMPLE_RATE, dur_ms, gain_db),
                        )
            else:
                scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
                for row in con.execute("SELECT track_id, canonical_title FROM tracks;").fetchall():
                    title_to_id[str(row["canonical_title"])] = int(row["track_id"])
                with con:
                    for spec in specs:
                        tid = title_to_id[str(spec["title"])]
                        con.execute(
                            "UPDATE tracks SET language = ? WHERE track_id = ?;",
                            (str(spec.get("language", "unknown")), tid),
                        )

            with con:
                for spec in specs:
                    tid = title_to_id[str(spec["title"])]
                    con.execute(
                        """
                        INSERT INTO track_audio_features (
                            track_id, bpm, bpm_confidence, camelot_code, key_confidence,
                            energy_normalized, analyzer_version
                        )
                        VALUES (?, ?, 0.95, ?, 0.92, 0.72, 'test-5c')
                        ON CONFLICT(track_id) DO UPDATE SET
                            bpm = excluded.bpm,
                            camelot_code = excluded.camelot_code;
                        """,
                        (tid, spec.get("bpm"), spec.get("camelot")),
                    )
        finally:
            con.close()

        cfg = DjutaConfig(
            project_root=tmp_dir,
            media_root=media_root,
            db_path=db_path,
            covers_dir=covers_dir,
            schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
            local_tz_offset_min=60,
            ollama_host="127.0.0.1:11434",
        )
        return cfg, title_to_id

    def test_1_idempotent_migration_of_setlist_tables_and_fks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "migrate_5c.db"
            init_db(db_path)

            con = get_connection(db_path)
            try:
                with con:
                    con.execute("INSERT INTO tracks (track_id, canonical_title) VALUES (1, 'Track Preserved');")
                    con.execute("DROP TABLE IF EXISTS mix_set_items;")
                    con.execute("DROP TABLE IF EXISTS mix_sets;")
            finally:
                con.close()

            init_db(db_path)
            init_db(db_path)

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)
            self.assertIn("mix_sets", report["counts"])
            self.assertIn("mix_set_items", report["counts"])

            con = get_connection(db_path)
            try:
                row = con.execute("SELECT canonical_title FROM tracks WHERE track_id = 1;").fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["canonical_title"], "Track Preserved")

                set_cols = {str(r[1]) for r in con.execute("PRAGMA table_info(mix_sets);").fetchall()}
                self.assertEqual(
                    set_cols,
                    {
                        "set_id",
                        "name",
                        "notes",
                        "default_overlap_bars",
                        "default_preset",
                        "default_bass_swap",
                        "created_at",
                        "updated_at",
                    },
                )
                item_cols = {str(r[1]) for r in con.execute("PRAGMA table_info(mix_set_items);").fetchall()}
                self.assertEqual(
                    item_cols,
                    {
                        "item_id",
                        "set_id",
                        "position",
                        "track_id",
                        "transition_id",
                        "out_point_sec",
                        "in_point_sec",
                        "crossfade_sec",
                        "overlap_bars",
                        "transition_preset",
                        "deck_a_curve_json",
                        "deck_b_curve_json",
                        "bass_swap",
                        "bpm_sync",
                    },
                )
            finally:
                con.close()

    def test_2_harmonic_setlist_optimizer_and_language_affinity(self) -> None:
        t_open = {
            "track_id": 1,
            "title": "Apertura 8A",
            "language": "es",
            "audio_features": {"camelot_code": "8A", "bpm": 100.0},
            "genres": ["Salsa"],
        }
        t_clash = {
            "track_id": 2,
            "title": "Salto Lejano 2B",
            "language": "en",
            "audio_features": {"camelot_code": "2B", "bpm": 135.0},
            "genres": ["Electrónica"],
        }
        t_match_es = {
            "track_id": 3,
            "title": "Puente 9A ES",
            "language": "es",
            "audio_features": {"camelot_code": "9A", "bpm": 102.0},
            "genres": ["Salsa"],
        }
        t_match_en = {
            "track_id": 4,
            "title": "Puente 9A EN",
            "language": "en",
            "audio_features": {"camelot_code": "9A", "bpm": 102.0},
            "genres": ["Salsa"],
        }

        link_same = evaluate_setlist_link(t_open, t_match_es)
        link_diff = evaluate_setlist_link(t_open, t_match_en)
        self.assertGreater(link_same["score"], link_diff["score"])
        self.assertTrue(link_same["same_language"])
        self.assertFalse(link_diff["same_language"])

        # Apertura fija (keep_first=True), la pista 3 (ES 9A) debe ir antes que el choque 2B
        res = optimize_setlist_order([t_open, t_clash, t_match_es, t_match_en], keep_first=True)
        ordered_ids = [t["track_id"] for t in res["ordered_tracks"]]
        self.assertEqual(ordered_ids[0], 1)
        self.assertEqual(ordered_ids[1], 3)
        self.assertEqual(ordered_ids[2], 4)
        self.assertEqual(ordered_ids[3], 2)
        self.assertEqual(len(res["links"]), 3)
        self.assertGreater(res["total_score"], 0.0)

    def test_3_cpu_dsp_render_with_curves_bass_swap_lufs_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            specs = [
                {
                    "title": "Intro WAV",
                    "artist": "DJ One",
                    "bpm": 120.0,
                    "camelot": "8A",
                    "language": "es",
                    "duration_s": 4.0,
                    "normalized_gain_db": -2.0,
                    "amp": 0.65,
                },
                {
                    "title": "Mid WAV",
                    "artist": "DJ Two",
                    "bpm": 122.0,
                    "camelot": "9A",
                    "language": "es",
                    "duration_s": 4.0,
                    "normalized_gain_db": -3.0,
                    "amp": 0.70,
                },
                {
                    "title": "Outro WAV",
                    "artist": "DJ Three",
                    "bpm": 124.0,
                    "camelot": "10A",
                    "language": "es",
                    "duration_s": 4.0,
                    "normalized_gain_db": -1.5,
                    "amp": 0.60,
                },
            ]
            cfg, ids = self._build_fixture(tmp_dir, specs, use_wav=True)

            # Verificar que Bass Swap atenúa la energía de graves en la ventana de solapamiento
            seg_a = _synth_rich_tone(sr=TARGET_SAMPLE_RATE, duration_s=2.0, bass_hz=60.0, lead_hz=1200.0, amp=0.5)
            seg_b = _synth_rich_tone(sr=TARGET_SAMPLE_RATE, duration_s=2.0, bass_hz=60.0, lead_hz=1200.0, amp=0.5)
            mix_no_swap = mix_overlap_window(
                seg_a,
                seg_b,
                curve_a=[[0.0, 1.0], [1.0, 0.0]],
                curve_b=[[0.0, 0.0], [1.0, 1.0]],
                preset_name="equal_power",
                bass_swap=False,
            )
            mix_with_swap = mix_overlap_window(
                seg_a,
                seg_b,
                curve_a=[[0.0, 1.0], [1.0, 0.0]],
                curve_b=[[0.0, 0.0], [1.0, 1.0]],
                preset_name="equal_power",
                bass_swap=True,
            )
            rms_no_swap = float(np.sqrt(np.mean(mix_no_swap**2)))
            rms_with_swap = float(np.sqrt(np.mean(mix_with_swap**2)))
            self.assertLess(rms_with_swap, rms_no_swap)

            con = get_connection(cfg.db_path)
            try:
                with con:
                    cur_set = con.execute(
                        "INSERT INTO mix_sets (name, default_overlap_bars, default_preset, default_bass_swap) VALUES (?, 4, 'late_vocal_cut', 1);",
                        ("Session DSP Test",),
                    )
                    set_id = int(cur_set.lastrowid)
                    curve_a_json = json.dumps([[0.0, 1.0], [0.7, 1.0], [0.85, 0.55], [1.0, 0.0]])
                    curve_b_json = json.dumps([[0.0, 0.0], [0.25, 0.55], [0.65, 0.85], [1.0, 1.0]])
                    con.execute(
                        """
                        INSERT INTO mix_set_items (
                            set_id, position, track_id, out_point_sec, in_point_sec, crossfade_sec,
                            overlap_bars, transition_preset, deck_a_curve_json, deck_b_curve_json, bass_swap, bpm_sync
                        )
                        VALUES (?, 1, ?, 2.5, 0.2, 1.5, 4, 'late_vocal_cut', ?, ?, 1, 0);
                        """,
                        (set_id, ids["Intro WAV"], curve_a_json, curve_b_json),
                    )
                    con.execute(
                        """
                        INSERT INTO mix_set_items (
                            set_id, position, track_id, out_point_sec, in_point_sec, crossfade_sec,
                            overlap_bars, transition_preset, bass_swap, bpm_sync
                        )
                        VALUES (?, 2, ?, 2.8, 0.3, 1.2, 4, 'equal_power', 1, 0);
                        """,
                        (set_id, ids["Mid WAV"]),
                    )
                    con.execute(
                        "INSERT INTO mix_set_items (set_id, position, track_id) VALUES (?, 3, ?);",
                        (set_id, ids["Outro WAV"]),
                    )

                out_dir = tmp_dir / "exports" / "mixes"
                res = render_mix_set_from_db(
                    con,
                    set_id=set_id,
                    media_root=cfg.media_root,
                    output_dir=out_dir,
                    fmt="wav",
                )
            finally:
                con.close()

            out_wav = Path(res["output_path"])
            self.assertTrue(out_wav.is_file())
            self.assertGreater(out_wav.stat().st_size, 10000)

            rendered, sr = sf.read(str(out_wav), dtype="float32", always_2d=True)
            self.assertEqual(sr, TARGET_SAMPLE_RATE)
            self.assertEqual(rendered.shape[1], 2)
            self.assertTrue(np.all(np.isfinite(rendered)))
            self.assertLessEqual(float(np.max(np.abs(rendered))), 0.95)
            self.assertGreater(float(np.sqrt(np.mean(rendered**2))), 0.05)

            # Duración esperada: 2.5 + 1.5 + (2.8 - 1.7) + 1.2 + (4.0 - 1.5) = 8.8s
            rendered_dur = rendered.shape[0] / float(sr)
            self.assertAlmostEqual(rendered_dur, 8.8, delta=0.15)
            self.assertAlmostEqual(res["duration_sec"], rendered_dur, delta=0.05)

            # Probar subcomando CLI export-set
            cli_out_dir = tmp_dir / "cli_exports"
            rc = cli_main(
                [
                    "--db",
                    str(cfg.db_path),
                    "export-set",
                    "--set-id",
                    str(set_id),
                    "--format",
                    "wav",
                    "--root",
                    str(cfg.media_root),
                    "--output-dir",
                    str(cli_out_dir),
                ]
            )
            self.assertEqual(rc, 0)
            cli_files = list(cli_out_dir.glob("*.wav"))
            self.assertEqual(len(cli_files), 1)

    def test_4_api_sets_crud_optimize_linking_and_async_export_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            specs = [
                {
                    "title": "Open ES 8A",
                    "artist": "Art A",
                    "bpm": 100.0,
                    "camelot": "8A",
                    "language": "es",
                    "duration_s": 3.5,
                },
                {
                    "title": "Clash EN 2B",
                    "artist": "Art B",
                    "bpm": 140.0,
                    "camelot": "2B",
                    "language": "en",
                    "duration_s": 3.5,
                },
                {
                    "title": "Harmonic ES 9A",
                    "artist": "Art C",
                    "bpm": 101.0,
                    "camelot": "9A",
                    "language": "es",
                    "duration_s": 3.5,
                },
            ]
            cfg, ids = self._build_fixture(tmp_dir, specs, use_wav=True)
            app = create_app(cfg)

            with TestClient(app) as client:
                # Crear transición guardada entre Open ES 8A -> Harmonic ES 9A
                r_tr = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": ids["Open ES 8A"],
                        "to_track_id": ids["Harmonic ES 9A"],
                        "out_point_sec": 2.0,
                        "in_point_sec": 0.2,
                        "crossfade_sec": 1.2,
                        "overlap_bars": 4,
                        "transition_preset": "late_vocal_cut",
                        "deck_a_curve_json": [[0.0, 1.0], [0.7, 1.0], [1.0, 0.0]],
                        "deck_b_curve_json": [[0.0, 0.0], [0.4, 0.7], [1.0, 1.0]],
                        "bass_swap": True,
                        "bpm_sync": True,
                    },
                )
                self.assertEqual(r_tr.status_code, 201, msg=r_tr.text)
                saved_tr_id = r_tr.json()["id"]

                # Crear Setlist en orden subóptimo (Open -> Clash -> Harmonic)
                r_create = client.post(
                    "/api/mix/sets",
                    json={
                        "name": "Noche Latina",
                        "items": [
                            {"track_id": ids["Open ES 8A"]},
                            {"track_id": ids["Clash EN 2B"]},
                            {"track_id": ids["Harmonic ES 9A"]},
                        ],
                    },
                )
                self.assertEqual(r_create.status_code, 201, msg=r_create.text)
                created_set = r_create.json()
                set_id = created_set["set_id"]
                self.assertEqual(created_set["item_count"], 3)

                r_list = client.get("/api/mix/sets")
                self.assertEqual(r_list.status_code, 200)
                self.assertEqual(r_list.json()["total"], 1)

                r_get = client.get(f"/api/mix/sets/{set_id}")
                self.assertEqual(r_get.status_code, 200)
                self.assertEqual(len(r_get.json()["links"]), 2)

                # Optimizar: debe mantener Open ES 8A primero, mover Harmonic ES 9A a posición 2 y vincular saved_tr_id
                r_opt = client.post(f"/api/mix/sets/{set_id}/optimize", json={"keep_first": True})
                self.assertEqual(r_opt.status_code, 200, msg=r_opt.text)
                opt_set = r_opt.json()
                opt_track_ids = [it["track_id"] for it in opt_set["items"]]
                self.assertEqual(
                    opt_track_ids,
                    [ids["Open ES 8A"], ids["Harmonic ES 9A"], ids["Clash EN 2B"]],
                )
                self.assertEqual(opt_set["items"][0]["transition_id"], saved_tr_id)
                self.assertEqual(opt_set["items"][0]["transition_preset"], "late_vocal_cut")
                self.assertTrue(opt_set["items"][0]["bass_swap"])
                self.assertAlmostEqual(opt_set["items"][0]["crossfade_sec"], 1.2, places=2)

                # Renombrar setlist vía PUT
                r_put = client.put(f"/api/mix/sets/{set_id}", json={"name": "Noche Latina Pro"})
                self.assertEqual(r_put.status_code, 200)
                self.assertEqual(r_put.json()["name"], "Noche Latina Pro")

                # Lanzar exportación asíncrona
                r_exp = client.post(f"/api/mix/sets/{set_id}/export", json={"format": "wav"})
                self.assertEqual(r_exp.status_code, 202, msg=r_exp.text)
                job_id = r_exp.json()["job_id"]

                final_job = None
                for _ in range(80):
                    r_poll = client.get(f"/api/mix/export-jobs/{job_id}")
                    self.assertEqual(r_poll.status_code, 200)
                    final_job = r_poll.json()
                    if final_job["status"] in ("done", "error"):
                        break
                    time.sleep(0.05)

                self.assertIsNotNone(final_job)
                self.assertEqual(final_job["status"], "done", msg=final_job)
                self.assertEqual(final_job["progress"], 100)
                self.assertTrue(final_job["download_url"].endswith(f"/api/mix/export-jobs/{job_id}/download"))

                # Descarga segura desde exports/mixes/
                r_dl = client.get(final_job["download_url"])
                self.assertEqual(r_dl.status_code, 200)
                self.assertGreater(len(r_dl.content), 10000)

                exported_file = tmp_dir / "exports" / "mixes" / final_job["filename"]
                self.assertTrue(exported_file.is_file())

                # Eliminar setlist
                r_del = client.delete(f"/api/mix/sets/{set_id}")
                self.assertEqual(r_del.status_code, 200)
                self.assertEqual(client.get(f"/api/mix/sets/{set_id}").status_code, 404)

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

    def test_5_frontend_phase5c_contracts_and_js_syntax(self) -> None:
        html_path = PROJECT_ROOT / "src" / "web" / "static" / "index.html"
        css_path = PROJECT_ROOT / "src" / "web" / "static" / "styles.css"
        app_js_path = PROJECT_ROOT / "src" / "web" / "static" / "app.js"
        mix_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_studio.js"
        visual_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_visual_editor.js"
        setlist_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_setlist.js"

        self.assertTrue(setlist_js_path.is_file(), "mix_setlist.js debe existir")

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_file in (app_js_path, mix_js_path, visual_js_path, setlist_js_path):
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

        html = html_path.read_text(encoding="utf-8")
        css = css_path.read_text(encoding="utf-8")
        app_js = app_js_path.read_text(encoding="utf-8")
        mix_js = mix_js_path.read_text(encoding="utf-8")
        visual_js = visual_js_path.read_text(encoding="utf-8")
        setlist_js = setlist_js_path.read_text(encoding="utf-8")

        for req_id in (
            'id="mix-tab-setlist"',
            'id="mix-panel-setlist"',
            'id="mix-setlist-select"',
            'id="mix-setlist-new"',
            'id="mix-setlist-optimize"',
            'id="mix-automix-play"',
            'id="mix-automix-stop"',
            'id="mix-export-format"',
            'id="mix-export-btn"',
            'id="mix-export-download"',
            'src="/static/mix_setlist.js"',
        ):
            self.assertIn(req_id, html)

        self.assertLess(
            html.index('src="/static/mix_studio.js"'),
            html.index('src="/static/mix_setlist.js"'),
        )
        self.assertIn("+ Al Set", mix_js)
        self.assertIn("+ Par al Set", mix_js)
        self.assertIn("/api/mix/sets", setlist_js)
        self.assertIn("/api/mix/export-jobs/", setlist_js)

        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, app_js, mix_js, visual_js, setlist_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)


if __name__ == "__main__":
    unittest.main()
