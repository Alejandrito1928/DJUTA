"""Tests herméticos de Fase 4B: -18 LUFS (BS.1770-4), multi-géneros 3NF, favoritas, limpieza de huérfanos y Wrapped."""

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
from mutagen.flac import FLAC

from src.analytics.audio_analyzer import (
    LOUDNESS_METHOD_LUFS18,
    TARGET_LUFS,
    TRUE_PEAK_CEILING_DBFS,
    compute_lufs_gain_db,
    measure_loudness_bs1770,
    recalculate_lufs_library,
)
from src.analytics.genre_normalizer import BASE_GENRES
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.importers.local_scanner import cleanup_orphan_records, scan_library
from src.player.audio_engine import compute_effective_gain
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _encode_ffmpeg(wav_path: Path, out_path: Path, args: list[str]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(wav_path), *args, str(out_path)],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))


def _make_sine_wav(
    path: Path,
    *,
    amplitude: float,
    freq_hz: float = 997.0,
    sr: int = 48000,
    duration_s: float = 2.5,
) -> None:
    t = np.arange(int(sr * duration_s), dtype=np.float64) / float(sr)
    sig = (amplitude * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr, subtype="FLOAT")


class TestPhase4BLufsGenresWrapped(unittest.TestCase):
    """Suite hermética de Fase 4B sobre TemporaryDirectory."""

    def test_1_bs1770_lufs_measurement_gain_and_anticlipping(self) -> None:
        sr = 48000
        t = np.arange(int(sr * 3.0), dtype=np.float64) / float(sr)
        sine_mono = np.sin(2.0 * math.pi * 997.0 * t)
        sine_stereo = np.column_stack([sine_mono, sine_mono])

        # Señal 0 dBFS stereo 997 Hz -> ~0.00 LUFS en ITU-R BS.1770-4
        res_stereo = measure_loudness_bs1770(sine_stereo, sr)
        self.assertIsNotNone(res_stereo.lufs_integrated)
        self.assertAlmostEqual(float(res_stereo.lufs_integrated), 0.0, delta=0.25)
        self.assertIsNotNone(res_stereo.peak_db)
        self.assertAlmostEqual(float(res_stereo.peak_db), 0.0, delta=0.2)
        self.assertAlmostEqual(res_stereo.gain_db, -18.0, delta=0.35)
        self.assertLessEqual(float(res_stereo.peak_db) + res_stereo.gain_db, TRUE_PEAK_CEILING_DBFS + 1e-4)

        # Señal 0 dBFS mono 997 Hz -> ~-3.01 LUFS
        res_mono = measure_loudness_bs1770(sine_mono, sr)
        self.assertIsNotNone(res_mono.lufs_integrated)
        self.assertAlmostEqual(float(res_mono.lufs_integrated), -3.01, delta=0.25)

        # Señal silenciosa con transitorio pico alto -> ganancia positiva debe limitarse a peak_db + gain_db <= -1.0 dBFS
        high_crest = np.zeros((sr * 3, 2), dtype=np.float64)
        high_crest += 0.015 * sine_stereo  # muy suave (-36 dBFS aprox)
        high_crest[sr, :] = 0.85  # transitorio fuerte (~-1.41 dBFS)
        res_crest = measure_loudness_bs1770(high_crest, sr)
        self.assertIsNotNone(res_crest.lufs_integrated)
        self.assertIsNotNone(res_crest.peak_db)
        self.assertTrue(res_crest.clipping_prevented)
        self.assertLessEqual(float(res_crest.peak_db) + res_crest.gain_db, TRUE_PEAK_CEILING_DBFS + 1e-4)

        # Verificación directa de compute_lufs_gain_db y compute_effective_gain con método lufs-18
        gain_db, clipped = compute_lufs_gain_db(-26.0, -2.5)
        self.assertTrue(clipped)
        self.assertAlmostEqual(gain_db, 1.5, places=4)
        self.assertLessEqual(-2.5 + gain_db, -1.0 + 1e-6)

        eff = compute_effective_gain(
            codec="flac",
            normalized_gain_db=gain_db,
            lufs_integrated=-26.0,
            peak_db=-2.5,
            loudness_method=LOUDNESS_METHOD_LUFS18,
            eq_preamp_db=0.0,
            prevent_clipping=True,
        )
        self.assertEqual(eff.source, "lufs-18")
        self.assertAlmostEqual(eff.applied_gain_db, 1.5, places=4)
        self.assertAlmostEqual(eff.linear_gain, 10.0 ** (1.5 / 20.0), places=5)

        # End-to-end: escanear archivo FLAC real sin tags ReplayGain -> recalcular LUFS vía API sin duplicar filas
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta_lufs.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            wav_loud = tmp_dir / "loud.wav"
            _make_sine_wav(wav_loud, amplitude=0.70, sr=48000, duration_s=2.0)
            flac_loud = media_root / "flac_archive" / "Test" / "Loud Track.flac"
            _encode_ffmpeg(wav_loud, flac_loud, ["-c:a", "flac"])
            tag = FLAC(str(flac_loud))
            tag["title"] = ["Loud Track"]
            tag["artist"] = ["DSP Artist"]
            tag.save()

            con = get_connection(db_path)
            try:
                scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
                before_af_count = int(con.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0])
                self.assertEqual(before_af_count, 1)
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
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                recalc = client.post("/api/library/analyze-lufs", json={"force": False})
                self.assertEqual(recalc.status_code, 200)
                r_data = recalc.json()
                self.assertEqual(r_data["files_analyzed"], 1)
                self.assertEqual(r_data["files_failed"], 0)
                self.assertEqual(r_data["method"], "lufs-18")

                # Re-ejecutar sin force no recalcula ni duplica
                recalc2 = client.post("/api/library/analyze-lufs", json={"force": False})
                self.assertEqual(recalc2.status_code, 200)
                self.assertEqual(recalc2.json()["files_queued"], 0)

                tracks_res = client.get("/api/tracks").json()
                self.assertEqual(tracks_res["total"], 1)
                audio = tracks_res["items"][0]["audio"]
                self.assertEqual(audio["loudness_method"], "lufs-18")
                self.assertIsNotNone(audio["lufs_integrated"])
                self.assertIsNotNone(audio["peak_db"])
                self.assertEqual(audio["gain"]["source"], "lufs-18")
                self.assertLess(audio["gain"]["applied_gain_db"], -5.0)
                self.assertAlmostEqual(
                    audio["gain"]["linear_gain"],
                    10.0 ** (audio["gain"]["applied_gain_db"] / 20.0),
                    places=5,
                )

            con = get_connection(db_path)
            try:
                self.assertEqual(int(con.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0]), 1)
            finally:
                con.close()

    def test_2_multigenre_3nf_smart_cleaning_and_batch_tagging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta_genres.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            wav_src = tmp_dir / "tone.wav"
            _make_sine_wav(wav_src, amplitude=0.3, sr=44100, duration_s=1.8)

            # Pista 1 con etiqueta sucia "Otro" -> debe quedar Sin género (0 filas en track_genres)
            f1 = media_root / "flac_archive" / "ArtA" / "Hibrida.flac"
            _encode_ffmpeg(wav_src, f1, ["-c:a", "flac"])
            t1 = FLAC(str(f1))
            t1["title"] = ["Pista Hibrida"]
            t1["artist"] = ["Artista Uno"]
            t1["genre"] = ["Otro"]
            t1.save()

            # Pista 2 sin etiqueta -> también Sin género
            f2 = media_root / "flac_archive" / "ArtB" / "Sola.flac"
            _encode_ffmpeg(wav_src, f2, ["-c:a", "flac"])
            t2 = FLAC(str(f2))
            t2["title"] = ["Pista Sola"]
            t2["artist"] = ["Artista Dos"]
            t2.save()

            # Pista 3 con etiqueta válida sucia "reggaeton" -> mapeada limpiamente a "Reguetón"
            f3 = media_root / "flac_archive" / "ArtC" / "Perreo.flac"
            _encode_ffmpeg(wav_src, f3, ["-c:a", "flac"])
            t3 = FLAC(str(f3))
            t3["title"] = ["Pista Perreo"]
            t3["artist"] = ["Artista Tres"]
            t3["genre"] = ["reggaeton"]
            t3.save()

            con = get_connection(db_path)
            try:
                scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
                # Confirmar géneros base pre-cargados y cero contaminación de "Otro"
                genre_names = {r[0] for r in con.execute("SELECT genre_name FROM genres;").fetchall()}
                for _, base_name, _ in BASE_GENRES:
                    self.assertIn(base_name, genre_names)
                self.assertNotIn("Otro", genre_names)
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
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                all_tracks = {t["title"]: t for t in client.get("/api/tracks").json()["items"]}
                self.assertEqual(all_tracks["Pista Hibrida"]["genres"], [])
                self.assertEqual(all_tracks["Pista Sola"]["genres"], [])
                self.assertEqual(all_tracks["Pista Perreo"]["genres"], ["Reguetón"])

                # Filtro untagged_only -> solo Pista Hibrida y Pista Sola
                untagged = client.get("/api/tracks", params={"untagged_only": "true"}).json()
                self.assertEqual({t["title"] for t in untagged["items"]}, {"Pista Hibrida", "Pista Sola"})

                # Obtener IDs de Salsa y Reguetón
                genres_data = client.get("/api/genres").json()
                by_slug = {g["genre_slug"]: g for g in genres_data["items"]}
                salsa_id = by_slug["salsa"]["genre_id"]
                reg_id = by_slug["regueton"]["genre_id"]

                # Crear género personalizado "Bolero"
                custom_res = client.post("/api/genres", json={"name": "Bolero"})
                self.assertEqual(custom_res.status_code, 201)
                bolero_id = custom_res.json()["genre_id"]

                # Asignar en lote Salsa + Reguetón a Pista Hibrida y Pista Sola simultáneamente
                tid_hib = all_tracks["Pista Hibrida"]["track_id"]
                tid_sola = all_tracks["Pista Sola"]["track_id"]
                batch_add = client.post(
                    "/api/tracks/batch-genres",
                    json={
                        "track_ids": [tid_hib, tid_sola],
                        "add_genre_ids": [salsa_id, reg_id, bolero_id],
                    },
                )
                self.assertEqual(batch_add.status_code, 200)
                self.assertEqual(batch_add.json()["tracks_affected"], 2)

                # Filtrar por Salsa -> aparece Pista Hibrida aunque tenga 3 géneros
                salsa_list = client.get("/api/tracks", params={"genre": "salsa"}).json()
                self.assertEqual({t["title"] for t in salsa_list["items"]}, {"Pista Hibrida", "Pista Sola"})

                # Filtrar por Reguetón -> aparecen las 3 pistas
                reg_list = client.get("/api/tracks", params={"genre": "regueton"}).json()
                self.assertEqual(
                    {t["title"] for t in reg_list["items"]},
                    {"Pista Hibrida", "Pista Sola", "Pista Perreo"},
                )

                # Eliminar parcialmente Salsa y Bolero de Pista Hibrida -> queda solo Reguetón
                batch_rm = client.post(
                    "/api/tracks/batch-genres",
                    json={
                        "track_ids": [tid_hib],
                        "remove_genre_ids": [salsa_id, bolero_id],
                    },
                )
                self.assertEqual(batch_rm.status_code, 200)
                hib_detail = client.get(f"/api/tracks/{tid_hib}").json()
                self.assertEqual(hib_detail["genres"], ["Reguetón"])

                # Filtrar por Salsa ahora solo devuelve Pista Sola
                salsa_after = client.get("/api/tracks", params={"genre": "salsa"}).json()
                self.assertEqual([t["title"] for t in salsa_after["items"]], ["Pista Sola"])

    def test_3_liked_songs_and_safe_orphan_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta_orphans.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            wav_src = tmp_dir / "tone.wav"
            _make_sine_wav(wav_src, amplitude=0.35, sr=44100, duration_s=1.5)

            real_1 = media_root / "flac_archive" / "Valid1.flac"
            real_2 = media_root / "flac_archive" / "Valid2.flac"
            ghost_no_hist = media_root / "flac_archive" / "GhostNoHistory.flac"
            ghost_with_hist = media_root / "flac_archive" / "GhostWithHistory.flac"

            for p, title in (
                (real_1, "Valid Song 1"),
                (real_2, "Valid Song 2"),
                (ghost_no_hist, "Ghost Track A"),
                (ghost_with_hist, "Ghost Track B"),
            ):
                _encode_ffmpeg(wav_src, p, ["-c:a", "flac"])
                t = FLAC(str(p))
                t["title"] = [title]
                t["artist"] = ["Tester"]
                t.save()

            con = get_connection(db_path)
            try:
                scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
                self.assertEqual(int(con.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0]), 4)
                self.assertEqual(int(con.execute("SELECT COUNT(*) FROM tracks;").fetchone()[0]), 4)

                ghost_hist_tid = int(
                    con.execute(
                        "SELECT track_id FROM tracks WHERE canonical_title = 'Ghost Track B';"
                    ).fetchone()[0]
                )
                valid1_tid = int(
                    con.execute(
                        "SELECT track_id FROM tracks WHERE canonical_title = 'Valid Song 1';"
                    ).fetchone()[0]
                )
                # Simular historial previo sobre Ghost Track B
                with con:
                    con.execute(
                        "INSERT INTO devices (device_slug, device_name, platform, device_kind) VALUES ('pc', 'PC', 'windows', 'laptop');"
                    )
                    dev_id = int(con.execute("SELECT device_id FROM devices WHERE device_slug = 'pc';").fetchone()[0])
                    con.execute(
                        """
                        INSERT INTO play_events (
                            track_id, device_id, played_at_utc, ms_played, telemetry_source, dedup_signature
                        )
                        VALUES (?, ?, '2026-12-01T12:00:00Z', 90000, 'djuta_pc', 'sig-ghost-hist');
                        """,
                        (ghost_hist_tid, dev_id),
                    )
            finally:
                con.close()

            # Borrar 2 archivos del disco (simulando desfase 2 reales vs 4 filas en BD)
            ghost_no_hist.unlink()
            ghost_with_hist.unlink()

            cfg = DjutaConfig(
                project_root=PROJECT_ROOT,
                media_root=media_root,
                db_path=db_path,
                covers_dir=covers_dir,
                schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
                local_tz_offset_min=60,
                ollama_host="127.0.0.1:11434",
            )
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                # 1) Favoritas (Liked Songs): marcar y filtrar
                fav_on = client.post(f"/api/tracks/{valid1_tid}/favorite", json={"is_favorite": True})
                self.assertEqual(fav_on.status_code, 200)
                self.assertTrue(fav_on.json()["is_favorite"])
                self.assertEqual(fav_on.json()["favorites_count"], 1)

                fav_list = client.get("/api/tracks", params={"favorites_only": "true"}).json()
                self.assertEqual([t["track_id"] for t in fav_list["items"]], [valid1_tid])

                # Toggle desmarca
                fav_off = client.post(f"/api/tracks/{valid1_tid}/favorite", json={})
                self.assertEqual(fav_off.status_code, 200)
                self.assertFalse(fav_off.json()["is_favorite"])
                # Volver a marcar para comprobar que sigue intacta tras limpieza
                client.post(f"/api/tracks/{valid1_tid}/favorite", json={"is_favorite": True})

                # 2) Dry-run proyecta la limpieza pero NO borra filas de la BD
                dry = client.post("/api/library/cleanup-orphans", json={"dry_run": True}).json()
                self.assertEqual(dry["disk_files_count"], 2)
                self.assertEqual(dry["orphan_audio_files_removed"], 2)
                self.assertEqual(dry["audio_files_after"], 2)
                con_check = get_connection(db_path)
                try:
                    self.assertEqual(int(con_check.execute("SELECT COUNT(*) FROM audio_files;").fetchone()[0]), 4)
                finally:
                    con_check.close()

                # 3) Limpieza real elimina los 2 huérfanos en audio_files, borra el track sin historial y conserva el que tiene historial
                clean = client.post("/api/library/cleanup-orphans", json={"dry_run": False}).json()
                self.assertEqual(clean["disk_files_count"], 2)
                self.assertEqual(clean["audio_files_before"], 4)
                self.assertEqual(clean["audio_files_after"], 2)
                self.assertEqual(clean["orphan_audio_files_removed"], 2)
                self.assertEqual(clean["orphan_tracks_removed"], 1)
                self.assertEqual(clean["tracks_kept_for_history"], 1)

                # Archivos reales en disco intactos y reproducibles en /api/tracks
                self.assertTrue(real_1.is_file())
                self.assertTrue(real_2.is_file())
                playable = client.get("/api/tracks").json()
                self.assertEqual({t["title"] for t in playable["items"]}, {"Valid Song 1", "Valid Song 2"})

                # Favorita preservada
                fav_after = client.get("/api/tracks", params={"favorites_only": "true"}).json()
                self.assertEqual([t["track_id"] for t in fav_after["items"]], [valid1_tid])

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["fk_error_count"], 0)
            self.assertEqual(report["non_strict_tables"], [])

    def test_4_wrapped_aggregation_and_frontend_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta_wrapped.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "covers"
            init_db(db_path)

            wav_src = tmp_dir / "tone.wav"
            _make_sine_wav(wav_src, amplitude=0.5, sr=48000, duration_s=1.8)

            f1 = media_root / "flac_archive" / "Bad Bunny" / "Baile.flac"
            f2 = media_root / "flac_archive" / "Daft Punk" / "Pulse.flac"
            f3 = media_root / "flac_archive" / "Study" / "Piano.flac"

            for fp, title, artist, genre in (
                (f1, "Baile", "Bad Bunny", "Salsa; Reguetón"),
                (f2, "Pulse", "Daft Punk", "Electrónica"),
                (f3, "Piano", "Study Piano", ""),
            ):
                _encode_ffmpeg(wav_src, fp, ["-c:a", "flac"])
                t = FLAC(str(fp))
                t["title"] = [title]
                t["artist"] = [artist]
                if genre:
                    t["genre"] = [genre]
                t.save()

            con = get_connection(db_path)
            try:
                scan_library(con, media_root=media_root, covers_dir=covers_dir, analyze_audio=False)
                recalculate_lufs_library(con, media_root, force=True)
                tids = {
                    str(r["canonical_title"]): int(r["track_id"])
                    for r in con.execute("SELECT track_id, canonical_title FROM tracks;").fetchall()
                }
                with con:
                    con.execute(
                        """
                        INSERT INTO track_audio_features (track_id, bpm, camelot_code, analyzer_version)
                        VALUES (?, 112.0, '8A', 'test'),
                               (?, 126.0, '8B', 'test'),
                               (?, 76.0, '5A', 'test');
                        """,
                        (tids["Baile"], tids["Pulse"], tids["Piano"]),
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
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                client.post(f"/api/tracks/{tids['Baile']}/favorite", json={"is_favorite": True})
                client.post(
                    "/api/play-events",
                    json={
                        "track_id": tids["Baile"],
                        "ms_played": 120000,
                        "played_at_utc": "2026-12-06T09:00:00Z",
                        "listening_mode": "normal",
                    },
                )
                client.post(
                    "/api/play-events",
                    json={
                        "track_id": tids["Baile"],
                        "ms_played": 60000,
                        "played_at_utc": "2026-12-06T09:05:00Z",
                        "listening_mode": "normal",
                    },
                )
                # Reproducción en modo estudio -> no debe inflar total_plays válidos
                client.post(
                    "/api/play-events",
                    json={
                        "track_id": tids["Piano"],
                        "ms_played": 180000,
                        "played_at_utc": "2026-12-06T09:10:00Z",
                        "listening_mode": "study_bg",
                    },
                )

                w_res = client.get("/api/wrapped")
                self.assertEqual(w_res.status_code, 200)
                w = w_res.json()

                ov = w["overview"]
                self.assertEqual(ov["total_tracks"], 3)
                self.assertEqual(ov["lufs_analyzed_tracks"], 3)
                self.assertEqual(ov["lufs_coverage_pct"], 100.0)
                self.assertEqual(ov["favorites_count"], 1)
                self.assertEqual(ov["total_plays"], 2)
                self.assertEqual(ov["total_listening_minutes"], 3.0)
                self.assertEqual(ov["excluded_study_minutes"], 3.0)

                self.assertEqual(w["top_artists"][0]["artist_name"], "Bad Bunny")
                self.assertEqual(w["top_artists"][0]["play_count"], 2)

                # Multi-género: Baile tiene Salsa y Reguetón -> ambos deben contar track_count=1 y play_count=2
                g_map = {g["genre_name"]: g for g in w["genre_distribution"]}
                self.assertEqual(g_map["Salsa"]["track_count"], 1)
                self.assertEqual(g_map["Salsa"]["play_count"], 2)
                self.assertEqual(g_map["Reguetón"]["track_count"], 1)
                self.assertEqual(g_map["Reguetón"]["play_count"], 2)
                self.assertEqual(g_map["Electrónica"]["track_count"], 1)
                self.assertEqual(w["multi_genre_tracks_count"], 1)
                self.assertEqual(w["untagged_tracks_count"], 1)

                # BPM y Camelot
                self.assertEqual(w["bpm_distribution"]["analyzed_count"], 3)
                self.assertAlmostEqual(w["bpm_distribution"]["avg_bpm"], 104.7, places=1)
                cam_map = {c["camelot_code"]: c["track_count"] for c in w["camelot_distribution"]}
                self.assertEqual(cam_map, {"8A": 1, "8B": 1, "5A": 1})

            # Validar contratos de frontend Fase 4B
            html = (PROJECT_ROOT / "src" / "web" / "static" / "index.html").read_text(encoding="utf-8")
            css = (PROJECT_ROOT / "src" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
            js = (PROJECT_ROOT / "src" / "web" / "static" / "app.js").read_text(encoding="utf-8")

            node_bin = shutil.which("node")
            self.assertIsNotNone(node_bin)
            proc = subprocess.run(
                [node_bin, "--check", str(PROJECT_ROOT / "src" / "web" / "static" / "app.js")],
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

            for req_id in (
                'id="toggle-lufs-norm"',
                'id="btn-recalc-lufs"',
                'id="btn-cleanup-orphans"',
                'id="btn-favorite-current"',
                'id="chk-select-visible"',
                'id="batch-genre-bar"',
                'id="btn-wrapped"',
                'id="wrapped-drawer"',
            ):
                self.assertIn(req_id, html)

            self.assertNotIn("backdrop-filter", css)
            self.assertNotIn("blur(", css)
            for asset in (html, css, js):
                self.assertNotIn("http://", asset)
                self.assertNotIn("https://", asset)


if __name__ == "__main__":
    unittest.main()
