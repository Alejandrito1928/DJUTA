"""Tests herméticos de Fase 5B.5: Navegación unificada + Mix Studio compacto + Detección offline de idioma."""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from mutagen.oggopus import OggOpus

from src.analytics.language_detector import detect_track_language
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.dj.autodj import recommend_next_track
from src.importers.local_scanner import scan_library
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _synth_tone(*, sr: int = 22050, duration_s: float = 2.0, freq_hz: float = 220.0) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float64) / float(sr)
    sig = 0.5 * np.sin(2.0 * math.pi * freq_hz * t) + 0.12 * np.sin(2.0 * math.pi * (freq_hz * 1.5) * t)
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
    tag["album"] = ["Language Test Album"]
    tag["genre"] = [genre]
    tag.save()


class TestPhase5B5UxAndLanguage(unittest.TestCase):
    """Suite hermética de Fase 5B.5 sobre TemporaryDirectory."""

    def _build_fixture(
        self,
        tmp_dir: Path,
        specs: list[dict[str, object]],
    ) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase5b5.db"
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
                genre=str(spec.get("genre", "Pop")),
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
                        VALUES (?, ?, 0.95, ?, 0.92, 0.70, 'test-5b5')
                        ON CONFLICT(track_id) DO UPDATE SET
                            bpm = excluded.bpm,
                            camelot_code = excluded.camelot_code;
                        """,
                        (tid, spec.get("bpm"), spec.get("camelot")),
                    )
                    if spec.get("lyrics"):
                        con.execute(
                            """
                            INSERT INTO track_lyrics (track_id, language_code, is_synced_lrc, plain_lyrics, lyrics_source)
                            VALUES (?, 'other', 0, ?, 'manual_entry');
                            """,
                            (tid, str(spec["lyrics"])),
                        )
                    if spec.get("language"):
                        con.execute(
                            "UPDATE tracks SET language = ? WHERE track_id = ?;",
                            (str(spec["language"]), tid),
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

    def test_1_idempotent_language_column_migration_preserves_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "migrate_5b5.db"
            init_db(db_path)

            con = get_connection(db_path)
            try:
                with con:
                    # Simular BD heredada sin la columna tracks.language (SQLite valida todas las vistas en DROP COLUMN)
                    view_names = [
                        str(r[0])
                        for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'view';").fetchall()
                    ]
                    for vname in view_names:
                        con.execute(f"DROP VIEW IF EXISTS {vname};")
                    con.execute("DROP INDEX IF EXISTS idx_tracks_language;")
                    con.execute("ALTER TABLE tracks DROP COLUMN language;")
                    con.execute(
                        "INSERT INTO tracks (track_id, canonical_title) VALUES (1, 'Legacy Song Preserved');"
                    )
            finally:
                con.close()

            init_db(db_path)
            init_db(db_path)

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)

            con = get_connection(db_path)
            try:
                cols = {str(r[1]) for r in con.execute("PRAGMA table_info(tracks);").fetchall()}
                self.assertIn("language", cols)
                row = con.execute("SELECT canonical_title, language FROM tracks WHERE track_id = 1;").fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["canonical_title"], "Legacy Song Preserved")
                self.assertEqual(row["language"], "unknown")
            finally:
                con.close()

    def test_2_offline_language_detector_accuracy_and_no_false_positives(self) -> None:
        es_lrc = """
        [00:10.00] Yo te quiero decir que esta noche es para ti
        [00:15.50] Porque siempre estás en mi corazón y en mi vida
        [00:20.00] Cuando vamos juntos por aquí todo es más real contigo
        """
        en_lyrics = (
            "I know that you are waiting for the night with me "
            "and we could feel the heart inside this room when you don't go away"
        )
        pt_lyrics = (
            "Você não sabe o quanto eu tenho saudade da minha vida com você "
            "porque tudo aqui é tão bonito pra nós e também não tem jeito"
        )
        ja_lyrics = "[00:05.00] 君の名前を呼ぶだけで 夜空の星が光るから ずっとここにいてね"

        self.assertEqual(detect_track_language(es_lrc, title="Noche"), "es")
        self.assertEqual(detect_track_language(en_lyrics, title="Waiting"), "en")
        self.assertEqual(detect_track_language(pt_lyrics, title="Saudade"), "pt")
        self.assertEqual(detect_track_language(ja_lyrics, title="Hoshi"), "ja")
        self.assertEqual(detect_track_language("", title="夜に駆ける"), "ja")
        self.assertEqual(detect_track_language("", title="Midnight Theme (Instrumental)"), "instrumental")

        # Sin falsos positivos cuando no hay letra suficiente o es texto ambiguo
        self.assertEqual(detect_track_language("", title="América"), "unknown")
        self.assertEqual(detect_track_language("La la la oh yeah", title="Track 1"), "unknown")
        self.assertEqual(detect_track_language(None, title="Mi Amor", artist="Artista"), "unknown")

    def test_3_language_api_endpoints_and_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            specs = [
                {
                    "title": "Cancion ES",
                    "artist": "Artista ES",
                    "bpm": 100.0,
                    "camelot": "8A",
                    "lyrics": "Yo te quiero decir que esta noche es para ti porque siempre estás en mi corazón contigo y conmigo",
                },
                {
                    "title": "Song EN",
                    "artist": "Artist EN",
                    "bpm": 102.0,
                    "camelot": "9A",
                    "lyrics": "I know that you are waiting for the night with me and we would feel your heart when you don't leave",
                },
                {
                    "title": "Musica PT",
                    "artist": "Artista PT",
                    "bpm": 101.0,
                    "camelot": "8A",
                    "lyrics": "Você não sabe o quanto eu tenho saudade da minha vida com você porque tudo aqui pra nós também é amor",
                },
                {
                    "title": "Manual Locked",
                    "artist": "Manual Artist",
                    "bpm": 100.0,
                    "camelot": "8A",
                    "language": "ja",
                    "lyrics": "Yo te quiero decir que esta noche es para ti porque siempre estás en mi corazón contigo",
                },
                {
                    "title": "Sin Letra",
                    "artist": "Unknown Artist",
                    "bpm": 105.0,
                    "camelot": "10A",
                },
            ]
            cfg, ids = self._build_fixture(Path(tmp), specs)
            app = create_app(cfg)

            with TestClient(app) as client:
                r_detect = client.post("/api/library/detect-languages")
                self.assertEqual(r_detect.status_code, 200, msg=r_detect.text)
                det = r_detect.json()
                self.assertEqual(det["processed"], 4)
                self.assertEqual(det["updated"], 3)
                self.assertEqual(det["unknown"], 1)

                # Manual Locked ('ja') no debe sobrescribirse con 'es'
                r_manual = client.get(f"/api/tracks/{ids['Manual Locked']}")
                self.assertEqual(r_manual.status_code, 200)
                self.assertEqual(r_manual.json()["language"], "ja")

                # Filtro ?language= en /api/library y /api/tracks
                r_lib_es = client.get("/api/library", params={"language": "es"})
                self.assertEqual(r_lib_es.status_code, 200)
                self.assertEqual([t["title"] for t in r_lib_es.json()["items"]], ["Cancion ES"])

                r_tracks_pt = client.get("/api/tracks", params={"language": "pt"})
                self.assertEqual(r_tracks_pt.status_code, 200)
                self.assertEqual([t["title"] for t in r_tracks_pt.json()["items"]], ["Musica PT"])

                # Filtro ?language= en /api/mix/compatible/{track_id}
                r_comp_en = client.get(f"/api/mix/compatible/{ids['Cancion ES']}", params={"language": "en"})
                self.assertEqual(r_comp_en.status_code, 200)
                self.assertEqual([it["track"]["title"] for it in r_comp_en.json()["items"]], ["Song EN"])

                # Asignación manual en lote POST /api/library/language
                r_batch = client.post(
                    "/api/library/language",
                    json={"track_ids": [ids["Sin Letra"]], "language": "instrumental"},
                )
                self.assertEqual(r_batch.status_code, 200, msg=r_batch.text)
                self.assertEqual(r_batch.json()["updated_count"], 1)

                r_inst = client.get("/api/library", params={"language": "instrumental"})
                self.assertEqual([t["title"] for t in r_inst.json()["items"]], ["Sin Letra"])

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

    def test_4_autodj_prefer_same_language_and_non_blocking_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            specs = [
                {"title": "Origen ES", "artist": "A", "bpm": 100.0, "camelot": "8A", "genre": "Pop", "language": "es"},
                {"title": "Candidata EN", "artist": "B", "bpm": 100.0, "camelot": "8A", "genre": "Pop", "language": "en"},
                {"title": "Candidata ES", "artist": "C", "bpm": 100.0, "camelot": "8A", "genre": "Pop", "language": "es"},
            ]
            cfg, ids = self._build_fixture(Path(tmp), specs)

            con = get_connection(cfg.db_path)
            try:
                # Con prefer_same_language=True debe ganar Candidata ES frente a Candidata EN con igual Camelot/BPM
                rec_same = recommend_next_track(
                    con,
                    current_track_id=ids["Origen ES"],
                    mode="autodj",
                    prefer_same_language=True,
                )
                self.assertIsNotNone(rec_same)
                self.assertEqual(rec_same.track["title"], "Candidata ES")
                self.assertIn("Mismo idioma", rec_same.reason)

                # Si excluimos Candidata ES, NO debe bloquearse: debe recomendar Candidata EN
                rec_fallback = recommend_next_track(
                    con,
                    current_track_id=ids["Origen ES"],
                    mode="autodj",
                    exclude_ids=[ids["Candidata ES"]],
                    prefer_same_language=True,
                )
                self.assertIsNotNone(rec_fallback)
                self.assertEqual(rec_fallback.track["title"], "Candidata EN")
            finally:
                con.close()

    def test_5_frontend_phase5b5_contracts_and_js_syntax(self) -> None:
        html_path = PROJECT_ROOT / "src" / "web" / "static" / "index.html"
        css_path = PROJECT_ROOT / "src" / "web" / "static" / "styles.css"
        app_js_path = PROJECT_ROOT / "src" / "web" / "static" / "app.js"
        mix_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_studio.js"
        visual_js_path = PROJECT_ROOT / "src" / "web" / "static" / "mix_visual_editor.js"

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

        header_match = re.search(r"<header\b[^>]*>.*?</header>", html, flags=re.DOTALL)
        self.assertIsNotNone(header_match)
        header_html = header_match.group(0)

        # Pestañas fijas en header
        for tab_id in ('id="btn-player"', 'id="btn-mix-studio"', 'id="btn-library"', 'id="btn-wrapped"'):
            self.assertIn(tab_id, header_html)

        # Layout unificado sin duplicaciones
        for removed_id in ('id="mix-curve-select"', 'id="mix-duration-select"', 'id="mix-visual-summary"', 'id="mix-visual-preview-btn"'):
            self.assertNotIn(removed_id, html)
        self.assertEqual(html.count('id="mix-btn-preview"'), 1)

        # Controles de idioma en Biblioteca, Mix Studio y Ajustes
        for req_id in (
            'id="filter-language"',
            'id="mix-catalog-language"',
            'id="btn-detect-languages"',
            'id="toggle-autodj-same-lang"',
            'id="select-batch-language"',
            'id="btn-batch-apply-language"',
            'id="mix-a-lang"',
            'id="mix-b-lang"',
        ):
            self.assertIn(req_id, html)

        self.assertIn("/api/library/detect-languages", app_js)
        self.assertIn("/api/library/language", app_js)
        self.assertIn("prefer_same_language", app_js)
        self.assertIn("syncTopNavTabs", mix_js)
        self.assertIn("OUT / IN", visual_js)

        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, app_js, mix_js, visual_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)


if __name__ == "__main__":
    unittest.main()
