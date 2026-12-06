"""Tests herméticos de Fase 6A: Biblioteca estilo Spotify en 3 columnas, accesos rápidos y fixes de Mix Studio."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


class TestPhase6ASpotifyLibraryAndFixes(unittest.TestCase):
    """Verificación estructural, CSS/JS sin regresiones e integración de rutas reutilizadas en Fase 6A."""

    def setUp(self) -> None:
        self.static_dir = PROJECT_ROOT / "src" / "web" / "static"
        self.html = (self.static_dir / "index.html").read_text(encoding="utf-8")
        self.css = (self.static_dir / "styles.css").read_text(encoding="utf-8")
        self.app_js = (self.static_dir / "app.js").read_text(encoding="utf-8")
        self.mix_js = (self.static_dir / "mix_studio.js").read_text(encoding="utf-8")
        self.visual_js = (self.static_dir / "mix_visual_editor.js").read_text(encoding="utf-8")
        self.setlist_js = (self.static_dir / "mix_setlist.js").read_text(encoding="utf-8")

    def test_1_spotify_3_column_library_and_player_quick_controls_in_html(self) -> None:
        # Estructura de 3 columnas dentro de la vista Biblioteca (#library-drawer)
        lib_match = re.search(
            r'<section\b[^>]*id="library-drawer"[^>]*>.*?</section>\s*<!-- Panel compacto DJUTA Wrapped Local -->',
            self.html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(lib_match, "Debe existir la sección principal de Biblioteca en 3 columnas")
        lib_html = lib_match.group(0)

        for col_id in ('id="lib-col-left"', 'id="lib-col-center"', 'id="lib-col-right"'):
            self.assertIn(col_id, lib_html)

        # Columna izquierda: Tu Biblioteca + filtros rápidos + Todas las pistas
        self.assertIn("Tu Biblioteca", lib_html)
        self.assertIn("Todas las pistas", lib_html)
        for nav_id in (
            'id="btn-lib-all-tracks"',
            'id="lib-filter-albums"',
            'id="lib-filter-artists"',
            'id="lib-filter-setlists"',
            'id="lib-filter-favorites"',
            'id="lib-sidebar-list"',
        ):
            self.assertIn(nav_id, lib_html)

        # Columna central: cabecera de entidad (▶ Reproducir / Abrir en Mix Studio) + listado
        self.assertIn('id="lib-entity-hero"', lib_html)
        self.assertIn("▶ Reproducir", lib_html)
        self.assertIn("Abrir en Mix Studio", lib_html)
        self.assertIn('id="drawer-list"', lib_html)

        # Columna derecha: Sonando ahora + vista previa de letra + A continuación
        self.assertIn("Sonando ahora", lib_html)
        self.assertIn('id="lib-np-lyrics-preview"', lib_html)
        self.assertIn("A continuación", lib_html)
        self.assertIn('id="lib-np-next-card"', lib_html)

        # Botón ⛶ Vista grande en la barra inferior fija (#zone-controls)
        footer_match = re.search(r'<footer\b[^>]*id="zone-controls"[^>]*>.*?</footer>', self.html, flags=re.DOTALL)
        self.assertIsNotNone(footer_match, "Debe existir el footer fijo #zone-controls")
        footer_html = footer_match.group(0)
        self.assertIn('id="btn-expand-player"', footer_html)
        self.assertIn("⛶ Vista grande", footer_html)

        # Botón ☰ Lista rápida en la parte izquierda de Reproductor (#zone-current / #stage-grid)
        stage_match = re.search(r'<main\b[^>]*id="stage-grid"[^>]*>.*?</main>', self.html, flags=re.DOTALL)
        self.assertIsNotNone(stage_match, "Debe existir #stage-grid del Reproductor")
        stage_html = stage_match.group(0)
        self.assertIn('id="btn-quick-queue"', stage_html)
        self.assertIn("☰ Lista rápida", stage_html)
        self.assertIn('id="quick-queue-panel"', self.html)
        self.assertIn('id="quick-queue-list"', self.html)

    def test_2_preserved_controls_tabs_autotag_and_filters(self) -> None:
        header_match = re.search(r"<header\b[^>]*>.*?</header>", self.html, flags=re.DOTALL)
        self.assertIsNotNone(header_match)
        header_html = header_match.group(0)

        for tab_id in ('id="btn-player"', 'id="btn-mix-studio"', 'id="btn-library"', 'id="btn-wrapped"'):
            self.assertIn(tab_id, header_html)

        for preserved_id in (
            'id="search-input"',
            'id="filter-artist"',
            'id="filter-album"',
            'id="filter-camelot"',
            'id="filter-language"',
            'id="filter-sort"',
            'id="genre-chips"',
            'id="chk-select-visible"',
            'id="btn-auto-tag-library"',
            'id="btn-auto-tag-settings"',
            'id="batch-genre-bar"',
            'id="select-batch-language"',
            'id="btn-batch-apply-language"',
        ):
            self.assertIn(preserved_id, self.html)

        self.assertIn("Auto-etiquetar géneros", self.html)
        self.assertIn("Aplicar idioma", self.html)

    def test_3_css_zero_blur_and_mix_studio_fixes(self) -> None:
        # Prohibición estricta de backdrop-filter y blur( (incluso en comentarios)
        self.assertNotIn("backdrop-filter", self.css)
        self.assertNotIn("blur(", self.css)

        # Cero CDNs externos
        for asset in (self.html, self.css, self.app_js, self.mix_js, self.visual_js, self.setlist_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

        # Contención del panel inferior de Mix Studio y scroll interno
        self.assertIn(".mix-bottom-panel", self.css)
        self.assertIn(".library-view", self.css)
        self.assertIn("overflow-y: auto", self.css)
        self.assertIn("min-height: 0", self.css)

        # Pastilla sólida de marcadores OUT e IN en mix_studio.js
        self.assertIn('"OUT"', self.mix_js)
        self.assertIn('"IN"', self.mix_js)
        self.assertIn("pillW", self.mix_js)
        self.assertIn("pillH", self.mix_js)
        self.assertIn("marginTop", self.mix_js)
        self.assertIn("marginSide", self.mix_js)

        # Sintaxis válida con node --check en los 4 módulos JS
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_name in ("app.js", "mix_studio.js", "mix_visual_editor.js", "mix_setlist.js"):
            js_path = self.static_dir / js_name
            proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=f"{js_name}: {proc.stderr.decode('utf-8', errors='replace')}")

    def test_4_reused_backend_endpoints_for_spotify_library_and_setlists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta_phase6a.db"
            media_root = tmp_dir / "library"
            covers_dir = tmp_dir / "data" / "covers"
            media_root.mkdir(parents=True, exist_ok=True)
            covers_dir.mkdir(parents=True, exist_ok=True)
            init_db(db_path)

            con = get_connection(db_path)
            try:
                with con:
                    cur_ar = con.execute("INSERT INTO artists (canonical_name) VALUES ('Artista 6A');")
                    ar_id = int(cur_ar.lastrowid)
                    cur_al = con.execute(
                        "INSERT INTO albums (album_title, primary_artist_id, album_type, release_year) VALUES ('Album 6A', ?, 'album', 2026);",
                        (ar_id,),
                    )
                    al_id = int(cur_al.lastrowid)
                    cur_tr = con.execute(
                        "INSERT INTO tracks (canonical_title, duration_ms_canonical, language) VALUES ('Pista Spotify 6A', 195000, 'es');"
                    )
                    tid = int(cur_tr.lastrowid)
                    con.execute(
                        "INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order) VALUES (?, ?, 'primary', 1);",
                        (tid, ar_id),
                    )
                    con.execute(
                        "INSERT INTO album_tracks (album_id, track_id, disc_number, track_number) VALUES (?, ?, 1, 1);",
                        (al_id, tid),
                    )
                    con.execute(
                        """
                        INSERT INTO audio_files (
                            track_id, album_id, storage_tier, relative_posix_path,
                            file_xxhash64, file_size_bytes, codec, sample_rate_hz, channels, duration_ms, is_available
                        )
                        VALUES (?, ?, 'opus_daily', 'opus_daily/a.opus', 'xxh_6a_1', 4096, 'opus', 48000, 2, 195000, 1);
                        """,
                        (tid, al_id),
                    )
                    cur_set = con.execute("INSERT INTO mix_sets (name) VALUES ('Setlist Biblioteca 6A');")
                    set_id = int(cur_set.lastrowid)
                    con.execute(
                        "INSERT INTO mix_set_items (set_id, position, track_id) VALUES (?, 1, ?);",
                        (set_id, tid),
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
                self.assertEqual(client.get("/").status_code, 200)
                r_lib = client.get("/api/library", params={"album_id": al_id, "playable_only": "true"})
                self.assertEqual(r_lib.status_code, 200)
                self.assertEqual(r_lib.json()["total"], 1)
                self.assertEqual(r_lib.json()["items"][0]["language"], "es")

                r_tracks = client.get("/api/tracks")
                self.assertEqual(r_tracks.status_code, 200)
                self.assertEqual(r_tracks.json()["total"], 1)

                r_sets = client.get("/api/mix/sets")
                self.assertEqual(r_sets.status_code, 200)
                self.assertEqual(r_sets.json()["total"], 1)

                r_set_detail = client.get(f"/api/mix/sets/{set_id}")
                self.assertEqual(r_set_detail.status_code, 200)
                self.assertEqual(r_set_detail.json()["name"], "Setlist Biblioteca 6A")
                self.assertEqual(len(r_set_detail.json()["items"]), 1)

            self.assertTrue(check_db(db_path)["ok"])


if __name__ == "__main__":
    unittest.main()
