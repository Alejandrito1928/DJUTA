"""Tests herméticos de Fase 6B: 5 pestañas + Inicio estilo Spotify + Biblioteca 2 cols + HiDPI Mix Studio + Auto-géneros por idioma."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.analytics.genre_lookup import LookupNetworkError, auto_tag_tracks_genres
from src.analytics.genre_normalizer import map_external_tags_to_djuta_genres
from src.core.config import default_project_root
from src.core.db import check_db, get_connection, init_db

PROJECT_ROOT = default_project_root()


class TestPhase6BHomeLibraryAndHiDpi(unittest.TestCase):
    """Suite de Fase 6B sin dependencias externas ni llamadas HTTP reales."""

    def setUp(self) -> None:
        self.static_dir = PROJECT_ROOT / "src" / "web" / "static"
        self.html = (self.static_dir / "index.html").read_text(encoding="utf-8")
        self.css = (self.static_dir / "styles.css").read_text(encoding="utf-8")
        self.app_js = (self.static_dir / "app.js").read_text(encoding="utf-8")
        self.mix_js = (self.static_dir / "mix_studio.js").read_text(encoding="utf-8")
        self.visual_js = (self.static_dir / "mix_visual_editor.js").read_text(encoding="utf-8")
        self.setlist_js = (self.static_dir / "mix_setlist.js").read_text(encoding="utf-8")

    def test_1_five_tabs_home_3cols_and_library_2cols_in_html(self) -> None:
        header_match = re.search(r"<header\b[^>]*>.*?</header>", self.html, flags=re.DOTALL)
        self.assertIsNotNone(header_match)
        header_html = header_match.group(0)

        for tab_id, label in (
            ('id="btn-home"', "Inicio"),
            ('id="btn-player"', "Reproductor"),
            ('id="btn-mix-studio"', "Mix Studio"),
            ('id="btn-library"', "Biblioteca"),
            ('id="btn-wrapped"', "Wrapped"),
        ):
            self.assertIn(tab_id, header_html)
            self.assertIn(label, header_html)

        # Vista Inicio (3 columnas: Tu Biblioteca + tablero/entidad + Sonando ahora)
        self.assertIn('id="home-view"', self.html)
        self.assertIn('id="btn-home-overview"', self.html)
        self.assertIn('id="home-col-center"', self.html)
        self.assertIn('id="home-dashboard"', self.html)
        self.assertIn('id="home-top-artists-grid"', self.html)
        self.assertIn('id="home-albums-grid"', self.html)
        self.assertIn('id="home-setlists-grid"', self.html)
        self.assertIn('id="home-entity-view"', self.html)
        self.assertIn('id="home-entity-list"', self.html)

        # Vista Biblioteca dedicada (2 columnas: catálogo filtrable + inspector lateral fijo)
        self.assertIn('id="library-manage-view"', self.html)
        self.assertIn('id="lib-inspector-col"', self.html)
        self.assertIn('id="batch-empty-hint"', self.html)
        self.assertIn('id="batch-editor-controls"', self.html)
        self.assertIn('class="batch-genre-bar lib-inspector-panel" id="batch-genre-bar"', self.html)
        self.assertIn('id="btn-auto-tag-library"', self.html)

        # Alternancia inteligente de botón inferior derecho
        self.assertIn('id="btn-expand-player"', self.html)
        self.assertIn("⛶ Vista grande", self.html)
        self.assertIn("⊞ Volver a Inicio", self.app_js)
        self.assertIn("⊞ Volver a Biblioteca", self.app_js)

    def test_2_hidpi_canvas_in_mix_studio_and_zero_blur_css(self) -> None:
        # HiDPI en mix_studio.js para ondas y etiquetas OUT / IN
        self.assertIn("devicePixelRatio", self.mix_js)
        self.assertIn("setTransform", self.mix_js)
        self.assertIn("getBoundingClientRect", self.mix_js)
        self.assertIn("ResizeObserver", self.mix_js)
        self.assertIn("syncDeckCanvasResolution", self.mix_js)

        # Prohibido backdrop-filter y blur(
        self.assertNotIn("backdrop-filter", self.css)
        self.assertNotIn("blur(", self.css)
        self.assertIn(".home-view", self.css)
        self.assertIn(".library-manage-view", self.css)
        self.assertIn(".lib-inspector-col", self.css)
        self.assertIn(".lib-catalog-col", self.css)

        # Cero URLs externas
        for asset in (self.html, self.css, self.app_js, self.mix_js, self.visual_js, self.setlist_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_name in ("app.js", "mix_studio.js", "mix_visual_editor.js", "mix_setlist.js"):
            js_path = self.static_dir / js_name
            proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=f"{js_name}: {proc.stderr.decode('utf-8', errors='replace')}")

    def test_3_genre_normalizer_language_separation_and_hiphop(self) -> None:
        # Pista en inglés con R&B / Neo-Soul / Hip-Hop NO debe caer en Latin R&B
        en_rnb = map_external_tags_to_djuta_genres(["R&B", "Contemporary R&B", "Soul"], language="en")
        self.assertEqual(en_rnb, ["R&B / Soul"])
        self.assertNotIn("Latin R&B", en_rnb)

        en_neosoul = map_external_tags_to_djuta_genres(["Neo-Soul", "Hip-Hop", "Rap"], language="en")
        self.assertEqual(en_neosoul, ["Neo-Soul", "Hip-Hop / Rap"])
        self.assertNotIn("Latin R&B", en_neosoul)

        # Pista en español o portugués con R&B sí mapea a Latin R&B
        es_rnb = map_external_tags_to_djuta_genres(["R&B", "Soul"], language="es")
        self.assertEqual(es_rnb, ["Latin R&B"])

        pt_rnb = map_external_tags_to_djuta_genres(["R&B"], language="pt")
        self.assertEqual(pt_rnb, ["Latin R&B"])

        # Latin trap / Urbano latino conserva Reguetón sin ser capturado por Hip-Hop / Rap
        latin_urban = map_external_tags_to_djuta_genres(["Urbano Latino", "Latin Trap"], language="es")
        self.assertEqual(latin_urban, ["Reguetón"])

    def test_4_auto_tag_tracks_genres_reads_language_and_retries_transient_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "djuta_phase6b.db"
            init_db(db_path)

            con = get_connection(db_path)
            tids: dict[str, int] = {}
            try:
                with con:
                    specs = [
                        ("like_him", "Like Him", "Tyler, the Creator", "en"),
                        ("latin_rnb", "Noche Suave", "Artista Latino", "es"),
                        ("retry_hiphop", "Street Dreams", "MC Retry", "en"),
                    ]
                    for idx, (key, title, artist, lang) in enumerate(specs, start=1):
                        ar_id = int(con.execute("INSERT INTO artists (canonical_name) VALUES (?);", (artist,)).lastrowid)
                        tid = int(
                            con.execute(
                                """
                                INSERT INTO tracks (canonical_title, duration_ms_canonical, language, media_kind)
                                VALUES (?, 210000, ?, 'music');
                                """,
                                (title, lang),
                            ).lastrowid
                        )
                        tids[key] = tid
                        con.execute(
                            "INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order) VALUES (?, ?, 'primary', 1);",
                            (tid, ar_id),
                        )
                        con.execute(
                            """
                            INSERT INTO audio_files (
                                track_id, storage_tier, relative_posix_path, file_xxhash64,
                                file_size_bytes, codec, sample_rate_hz, channels, duration_ms, is_available
                            )
                            VALUES (?, 'opus_daily', ?, ?, 4096, 'opus', 48000, 2, 210000, 1);
                            """,
                            (tid, f"opus_daily/t{idx}.opus", f"xxh_6b_{idx}"),
                        )

                retry_attempts = {"count": 0}
                sleep_calls: list[float] = []

                def fake_http(url: str, *, headers=None, timeout_s=7.0):
                    if "Like+Him" in url and "musicbrainz.org" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Like Him",
                                    "score": 100,
                                    "artist-credit": [{"name": "Tyler, the Creator"}],
                                    "tags": [
                                        {"name": "neo-soul", "count": 8},
                                        {"name": "r&b", "count": 6},
                                    ],
                                }
                            ]
                        }
                    if "Noche+Suave" in url and "musicbrainz.org" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Noche Suave",
                                    "score": 100,
                                    "artist-credit": [{"name": "Artista Latino"}],
                                    "tags": [{"name": "contemporary r&b", "count": 5}],
                                }
                            ]
                        }
                    if "Street+Dreams" in url and "musicbrainz.org" in url:
                        retry_attempts["count"] += 1
                        if retry_attempts["count"] == 1:
                            raise LookupNetworkError("HTTP 429: Too Many Requests")
                        return {
                            "recordings": [
                                {
                                    "title": "Street Dreams",
                                    "score": 99,
                                    "artist-credit": [{"name": "MC Retry"}],
                                    "tags": [{"name": "hip-hop", "count": 10}],
                                }
                            ]
                        }
                    return {"recordings": [], "results": []}

                res = auto_tag_tracks_genres(
                    con,
                    only_untagged=True,
                    http_get_json=fake_http,
                    sleep_fn=sleep_calls.append,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                    retry_backoff_s=0.01,
                    max_retries=1,
                )
                self.assertEqual(res["processed"], 3)
                self.assertEqual(res["tagged"], 3)
                self.assertEqual(res["network_errors"], 0)
                self.assertEqual(retry_attempts["count"], 2)
                self.assertEqual(sleep_calls, [0.01])

                by_tid = {it["track_id"]: it for it in res["updated_tracks"]}
                self.assertEqual(set(by_tid[tids["like_him"]]["genres"]), {"Neo-Soul", "R&B / Soul"})
                self.assertNotIn("Latin R&B", by_tid[tids["like_him"]]["genres"])
                self.assertEqual(by_tid[tids["latin_rnb"]]["genres"], ["Latin R&B"])
                self.assertEqual(by_tid[tids["retry_hiphop"]]["genres"], ["Hip-Hop / Rap"])
            finally:
                con.close()

            report = check_db(db_path)
            self.assertTrue(report["ok"], msg=report)


if __name__ == "__main__":
    unittest.main()
