"""Tests herméticos de Fase 9: creación literal de géneros, curva de 3-10 puntos / DSP vocal y saved_transitions."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.analytics.genre_normalizer import map_external_tags_to_djuta_genres
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


class TestPhase9MixTransitionsAndGenreCreate(unittest.TestCase):
    """Suite hermética para Bloques 1, 2 y 3 de Fase 9 sobre TemporaryDirectory."""

    def setUp(self) -> None:
        self.static_dir = PROJECT_ROOT / "src" / "web" / "static"
        self.html = (self.static_dir / "index.html").read_text(encoding="utf-8")
        self.css = (self.static_dir / "styles.css").read_text(encoding="utf-8")
        self.app_js = (self.static_dir / "app.js").read_text(encoding="utf-8")
        self.mix_js = (self.static_dir / "mix_studio.js").read_text(encoding="utf-8")
        self.visual_js = (self.static_dir / "mix_visual_editor.js").read_text(encoding="utf-8")
        self.setlist_js = (self.static_dir / "mix_setlist.js").read_text(encoding="utf-8")
        self.wrapped_js = (self.static_dir / "wrapped.js").read_text(encoding="utf-8")

    def _make_app(self, tmp_dir: Path) -> tuple[DjutaConfig, object]:
        db_path = tmp_dir / "djuta_phase9.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)
        cfg = DjutaConfig(
            project_root=PROJECT_ROOT,
            media_root=media_root,
            db_path=db_path,
            covers_dir=covers_dir,
            schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
            local_tz_offset_min=60,
            ollama_host="127.0.0.1:11434",
        )
        return cfg, create_app(cfg, init_database=True)

    def _seed_playable_tracks(self, db_path: Path, count: int = 3) -> None:
        con = get_connection(db_path)
        try:
            with con:
                for idx in range(1, count + 1):
                    con.execute(
                        """
                        INSERT INTO tracks (track_id, canonical_title, duration_ms_canonical, language)
                        VALUES (?, ?, ?, 'es');
                        """,
                        (idx, f"Phase 9 Track {idx}", 180000 + idx * 10000),
                    )
                    con.execute(
                        """
                        INSERT INTO audio_files (
                            audio_file_id, track_id, storage_tier, relative_posix_path,
                            file_xxhash64, file_size_bytes, codec, sample_rate_hz,
                            channels, duration_ms, is_available
                        )
                        VALUES (?, ?, 'opus_daily', ?, ?, 204800, 'opus', 48000, 2, ?, 1);
                        """,
                        (
                            idx,
                            idx,
                            f"opus_daily/test/track_{idx}.opus",
                            f"hash_{idx:08d}",
                            180000 + idx * 10000,
                        ),
                    )
                    con.execute(
                        """
                        INSERT INTO track_audio_features (
                            track_id, bpm, camelot_code, analyzer_version
                        )
                        VALUES (?, ?, ?, 'test-phase9');
                        """,
                        (idx, 120.0 + idx * 2.0, f"{7 + idx}A"),
                    )
        finally:
            con.close()

    def test_1_manual_genre_literal_vs_synonym_confirmation_and_exact_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, app = self._make_app(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    con.execute(
                        "INSERT OR IGNORE INTO genres (genre_name, genre_slug) VALUES ('Pop', 'pop');"
                    )
                    con.execute(
                        "INSERT OR IGNORE INTO genres (genre_name, genre_slug) VALUES ('Funk Brasileño', 'funk-brasileno');"
                    )
                initial_count = int(con.execute("SELECT COUNT(*) FROM genres;").fetchone()[0])
            finally:
                con.close()

            with TestClient(app) as client:
                # 1. Duplicado exacto ignorando mayúsculas, tildes y espacios
                r_dup = client.post("/api/genres", json={"name": "  póp  "})
                self.assertEqual(r_dup.status_code, 200)
                d_dup = r_dup.json()
                self.assertFalse(d_dup["created"])
                self.assertTrue(d_dup.get("exact_duplicate"))
                self.assertEqual(d_dup["genre_name"], "Pop")

                con = get_connection(cfg.db_path)
                try:
                    self.assertEqual(
                        int(con.execute("SELECT COUNT(*) FROM genres;").fetchone()[0]),
                        initial_count,
                    )
                finally:
                    con.close()

                # 2. Sinónimo conocido sin force_literal -> devuelve aviso para confirmar
                r_warn = client.post("/api/genres", json={"name": "Baile Funk"})
                self.assertEqual(r_warn.status_code, 200)
                d_warn = r_warn.json()
                self.assertFalse(d_warn["created"])
                self.assertTrue(d_warn.get("needs_confirmation"))
                self.assertEqual(d_warn.get("suggested_genre_name"), "Funk Brasileño")
                self.assertEqual(d_warn.get("requested_name"), "Baile Funk")
                self.assertIn("warning", d_warn)

                # Todavía NO se ha insertado en genres
                con = get_connection(cfg.db_path)
                try:
                    row_missing = con.execute(
                        "SELECT 1 FROM genres WHERE genre_name = 'Baile Funk';"
                    ).fetchone()
                    self.assertIsNone(row_missing)
                finally:
                    con.close()

                # 3. Con force_literal=True -> crea exactamente "Baile Funk" coexistiendo con "Funk Brasileño"
                r_force = client.post(
                    "/api/genres",
                    json={"name": "Baile Funk", "force_literal": True},
                )
                self.assertEqual(r_force.status_code, 201)
                d_force = r_force.json()
                self.assertTrue(d_force["created"])
                self.assertEqual(d_force["genre_name"], "Baile Funk")

                # 4. Otro duplicado exacto ahora apunta al literal "Baile Funk" recién creado
                r_dup_baile = client.post(
                    "/api/genres",
                    json={"name": "  baíle   FUNK ", "force_literal": True},
                )
                self.assertEqual(r_dup_baile.status_code, 200)
                d_dup_baile = r_dup_baile.json()
                self.assertFalse(d_dup_baile["created"])
                self.assertTrue(d_dup_baile.get("exact_duplicate"))
                self.assertEqual(d_dup_baile["genre_name"], "Baile Funk")

            # 5. El auto-etiquetado externo conserva intacto el diccionario de sinónimos
            mapped = map_external_tags_to_djuta_genres(["baile funk"])
            self.assertEqual(mapped, ["Funk Brasileño"])

    def test_2_saved_transitions_strict_migration_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, app = self._make_app(Path(tmp))

            # Verificar STRICT 3NF en BD fresca
            diag_fresh = check_db(cfg.db_path)
            self.assertTrue(diag_fresh["ok"], diag_fresh)
            self.assertEqual(diag_fresh["non_strict_tables"], [])
            self.assertEqual(diag_fresh["fk_errors"], [])

            # Simular migración idempotente desde esquema previo sin saved_transitions
            con = get_connection(cfg.db_path)
            try:
                with con:
                    con.execute("DROP TABLE saved_transitions;")
            finally:
                con.close()

            init_db(cfg.db_path)
            diag_migrated = check_db(cfg.db_path)
            self.assertTrue(diag_migrated["ok"], diag_migrated)
            self.assertIn("saved_transitions", diag_migrated["counts"])
            self.assertEqual(diag_migrated["non_strict_tables"], [])

            # Comprobar constraint UNIQUE sobre from_track_id en saved_transitions
            self._seed_playable_tracks(cfg.db_path, count=3)
            con = get_connection(cfg.db_path)
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    with con:
                        con.execute(
                            """
                            INSERT INTO saved_transitions (
                                from_track_id, to_track_id, out_sec, in_sec, bars,
                                volume_curve_a_json, volume_curve_b_json,
                                vocal_curve_a_json, vocal_curve_b_json, bass_swap
                            )
                            VALUES
                                (1, 2, 100.0, 4.0, 4, '[]', '[]', '[]', '[]', 1),
                                (1, 3, 110.0, 8.0, 8, '[]', '[]', '[]', '[]', 0);
                            """
                        )
            finally:
                con.close()

            vol_a_6 = [[0.0, 1.0], [0.2, 0.96], [0.45, 0.85], [0.65, 0.6], [0.85, 0.2], [1.0, 0.0]]
            vol_b_5 = [[0.0, 0.0], [0.25, 0.35], [0.55, 0.72], [0.8, 0.94], [1.0, 1.0]]
            voc_a_4 = [[0.0, 1.0], [0.35, 0.2], [0.75, 0.1], [1.0, 1.0]]
            voc_b_4 = [[0.0, 0.15], [0.4, 0.4], [0.7, 0.9], [1.0, 1.0]]

            with TestClient(app) as client:
                # Create 1 -> 2
                r_create = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": 1,
                        "to_track_id": 2,
                        "out_sec": 120.5,
                        "in_sec": 14.2,
                        "bars": 8,
                        "volume_curve_a_json": json.dumps(vol_a_6),
                        "volume_curve_b_json": json.dumps(vol_b_5),
                        "vocal_curve_a_json": json.dumps(voc_a_4),
                        "vocal_curve_b_json": json.dumps(voc_b_4),
                        "bass_swap": True,
                        "notes": "Entrada instrumental",
                    },
                )
                self.assertEqual(r_create.status_code, 201)
                d_create = r_create.json()
                self.assertFalse(d_create["duplicate"])
                self.assertIsNotNone(d_create.get("transition_id"))
                self.assertAlmostEqual(d_create["out_sec"], 120.5, places=2)
                self.assertAlmostEqual(d_create["in_sec"], 14.2, places=2)
                self.assertEqual(d_create["bars"], 8)

                # GET list
                r_list = client.get("/api/mix/transitions")
                self.assertEqual(r_list.status_code, 200)
                self.assertGreaterEqual(r_list.json()["total"], 1)

                # Upsert 1 -> 3 actualiza el registro UNIQUE en saved_transitions sin duplicar from_track_id=1
                r_upsert = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": 1,
                        "to_track_id": 3,
                        "out_sec": 135.0,
                        "in_sec": 8.0,
                        "bars": 4,
                        "volume_curve_a_json": json.dumps(vol_a_6[:3]),
                        "volume_curve_b_json": json.dumps(vol_b_5[:3]),
                        "vocal_curve_a_json": json.dumps(voc_a_4[:3]),
                        "vocal_curve_b_json": json.dumps(voc_b_4[:3]),
                        "bass_swap": False,
                    },
                )
                self.assertEqual(r_upsert.status_code, 201)
                tid_1 = int(r_upsert.json()["transition_id"])

                # Guardar también 2 -> 3 y comprobar aislamiento en borrado
                r_second = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": 2,
                        "to_track_id": 3,
                        "out_sec": 95.0,
                        "in_sec": 5.0,
                        "bars": 4,
                        "volume_curve_a_json": json.dumps(vol_a_6[:3]),
                        "volume_curve_b_json": json.dumps(vol_b_5[:3]),
                        "vocal_curve_a_json": json.dumps(voc_a_4[:3]),
                        "vocal_curve_b_json": json.dumps(voc_b_4[:3]),
                        "bass_swap": True,
                    },
                )
                self.assertEqual(r_second.status_code, 201)
                tid_2 = int(r_second.json()["transition_id"])

                con = get_connection(cfg.db_path)
                try:
                    rows_t1 = con.execute(
                        "SELECT transition_id, to_track_id, out_sec, bars, bass_swap FROM saved_transitions WHERE from_track_id = 1;"
                    ).fetchall()
                    self.assertEqual(len(rows_t1), 1)
                    self.assertEqual(int(rows_t1[0]["to_track_id"]), 3)
                    self.assertAlmostEqual(float(rows_t1[0]["out_sec"]), 135.0, places=2)
                    self.assertEqual(int(rows_t1[0]["bars"]), 4)
                    self.assertEqual(int(rows_t1[0]["bass_swap"]), 0)
                finally:
                    con.close()

                # Borrar tid_2 no toca la transición de track 1 aunque existan múltiples filas en mix_transitions
                r_del_2 = client.delete(f"/api/mix/transitions/{tid_2}", params={"scope": "saved"})
                self.assertEqual(r_del_2.status_code, 200)
                r_check_1 = client.get("/api/mix/transitions/by-track/1")
                self.assertTrue(r_check_1.json()["found"])
                self.assertEqual(r_check_1.json()["transition"]["to_track_id"], 3)

                # Borrar tid_1 y verificar 404 al repetir
                r_del_1 = client.delete(f"/api/mix/transitions/{tid_1}")
                self.assertEqual(r_del_1.status_code, 200)
                r_del_missing = client.delete(f"/api/mix/transitions/{tid_1}", params={"scope": "saved"})
                self.assertEqual(r_del_missing.status_code, 404)

    def test_3_get_transition_by_track_returns_curves_and_autodj_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, app = self._make_app(Path(tmp))
            self._seed_playable_tracks(cfg.db_path, count=2)

            vol_a_7 = [
                [0.0, 1.0],
                [0.15, 0.95],
                [0.32, 0.85],
                [0.5, 0.7],
                [0.7, 0.45],
                [0.88, 0.15],
                [1.0, 0.0],
            ]
            vol_b_4 = [[0.0, 0.0], [0.25, 0.5], [0.7, 0.9], [1.0, 1.0]]
            voc_a_5 = [[0.0, 1.0], [0.2, 0.4], [0.5, 0.1], [0.85, 0.3], [1.0, 1.0]]
            voc_b_3 = [[0.0, 0.25], [0.55, 0.75], [1.0, 1.0]]

            with TestClient(app) as client:
                r_empty = client.get("/api/mix/transitions/by-track/1")
                self.assertEqual(r_empty.status_code, 200)
                self.assertFalse(r_empty.json()["found"])
                self.assertIsNone(r_empty.json()["transition"])

                r_post = client.post(
                    "/api/mix/transitions",
                    json={
                        "from_track_id": 1,
                        "to_track_id": 2,
                        "out_sec": 112.4,
                        "in_sec": 18.6,
                        "bars": 8,
                        "volume_curve_a_json": json.dumps(vol_a_7),
                        "volume_curve_b_json": json.dumps(vol_b_4),
                        "vocal_curve_a_json": json.dumps(voc_a_5),
                        "vocal_curve_b_json": json.dumps(voc_b_3),
                        "bass_swap": True,
                    },
                )
                self.assertEqual(r_post.status_code, 201)
                tid = int(r_post.json()["transition_id"])

                r_by = client.get("/api/mix/transitions/by-track/1")
                self.assertEqual(r_by.status_code, 200)
                payload = r_by.json()
                self.assertTrue(payload["found"])
                tr = payload["transition"]
                self.assertEqual(tr["transition_id"], tid)
                self.assertEqual(tr["from_track_id"], 1)
                self.assertEqual(tr["to_track_id"], 2)
                self.assertAlmostEqual(tr["out_sec"], 112.4, places=2)
                self.assertAlmostEqual(tr["in_sec"], 18.6, places=2)
                self.assertEqual(tr["bars"], 8)
                self.assertTrue(tr["bass_swap"])

                self.assertEqual(len(tr["volume_curve_a"]), 7)
                self.assertEqual(len(tr["volume_curve_b"]), 4)
                self.assertEqual(len(tr["vocal_curve_a"]), 5)
                self.assertEqual(len(tr["vocal_curve_b"]), 3)
                self.assertEqual(json.loads(tr["volume_curve_a_json"])[3], [0.5, 0.7])
                self.assertEqual(json.loads(tr["vocal_curve_a_json"])[2], [0.5, 0.1])

                self.assertIsNotNone(tr["to_track"])
                self.assertEqual(tr["to_track"]["track_id"], 2)
                self.assertIn("/api/audio/2", tr["to_track"]["audio"]["stream_url"])

                # Tras eliminar la transición, by-track vuelve a found=False
                r_del = client.delete(f"/api/mix/transitions/{tid}", params={"scope": "saved"})
                self.assertEqual(r_del.status_code, 200)
                r_after = client.get("/api/mix/transitions/by-track/1")
                self.assertEqual(r_after.status_code, 200)
                self.assertFalse(r_after.json()["found"])

    def test_4_frontend_phase9_contracts_syntax_and_zero_blur(self) -> None:
        # HTML & CSS contratos Fase 9 sin backdrop-filter, blur() ni URLs externas
        for token in (
            'id="genre-create-confirm"',
            'id="mix-layer-volume"',
            'id="mix-layer-vocal"',
            'id="mix-btn-remove-point"',
            'id="mix-points-badge"',
            'id="mix-btn-delete-saved"',
        ):
            self.assertIn(token, self.html)

        for asset in (
            self.html,
            self.css,
            self.app_js,
            self.mix_js,
            self.visual_js,
            self.setlist_js,
            self.wrapped_js,
        ):
            self.assertNotIn("backdrop-filter", asset)
            self.assertNotIn("blur(", asset)
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

        # Bloque 2 contratos en mix_visual_editor.js y mix_studio.js
        for token in (
            "MIN_CURVE_POINTS = 3",
            "MAX_CURVE_POINTS = 10",
            "dblclick",
            "contextmenu",
            "removeSelectedNode",
            "vocalBins",
        ):
            self.assertIn(token, self.visual_js)

        for token in (
            "createChannelSplitter",
            "createChannelMerger",
            "computeMidBandVocalBinsFromBuffer",
            "fetchVocalActivityForDeck",
            "setActiveVisualLayer",
        ):
            self.assertIn(token, self.mix_js)

        # Bloque 3 Auto-DJ + conservación estricta Fase 7 AudioContext / retry
        for token in (
            "/api/mix/transitions/by-track/",
            "force_literal",
            "createChannelSplitter",
            "createChannelMerger",
            "ensureAudioContext()",
            "playAudioWithRetry(",
        ):
            self.assertIn(token, self.app_js)
