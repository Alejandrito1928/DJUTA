"""Tests herméticos de Fase 6C-2: Pestaña Wrapped a pantalla completa, Podio Top 3, gráficos SVG nativos y gestor de exclusiones."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.core.config import DjutaConfig, default_project_root
from src.core.db import init_db
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


class TestPhase6C2WrappedFullscreenUi(unittest.TestCase):
    """Verificación estructural, CSS sin blur, sintaxis JS y servicio HTTP de wrapped.js."""

    def setUp(self) -> None:
        self.static_dir = PROJECT_ROOT / "src" / "web" / "static"
        self.html = (self.static_dir / "index.html").read_text(encoding="utf-8")
        self.css = (self.static_dir / "styles.css").read_text(encoding="utf-8")
        self.app_js = (self.static_dir / "app.js").read_text(encoding="utf-8")
        self.wrapped_js = (self.static_dir / "wrapped.js").read_text(encoding="utf-8")
        self.mix_js = (self.static_dir / "mix_studio.js").read_text(encoding="utf-8")
        self.visual_js = (self.static_dir / "mix_visual_editor.js").read_text(encoding="utf-8")
        self.setlist_js = (self.static_dir / "mix_setlist.js").read_text(encoding="utf-8")

    def test_1_wrapped_fullscreen_html_and_script_contracts(self) -> None:
        self.assertTrue((self.static_dir / "wrapped.js").is_file())
        self.assertIn('<script src="/static/wrapped.js" defer></script>', self.html)
        self.assertIn('class="wrapped-view hidden" id="wrapped-drawer"', self.html)

        required_ids = (
            'id="wrapped-view"',
            'id="wrapped-topbar"',
            'id="wrapped-subtitle"',
            'id="wrapped-year-filters"',
            'id="wrapped-scope-all"',
            'id="wrapped-scope-local"',
            'id="btn-wrapped-exclusions"',
            'id="btn-refresh-wrapped"',
            'id="wrapped-exclusions-panel"',
            'id="wrapped-excluded-artists"',
            'id="wrapped-excluded-tracks"',
            'id="wrapped-body"',
            'id="wrapped-kpi-grid"',
            'id="wrapped-donuts-grid"',
            'id="wrapped-tab-artists"',
            'id="wrapped-tab-tracks"',
            'id="wrapped-tab-albums"',
            'id="wrapped-podium"',
            'id="wrapped-top10-list"',
            'id="wrapped-chart-genres"',
            'id="wrapped-chart-languages"',
            'id="wrapped-act-monthly"',
            'id="wrapped-act-hourly"',
            'id="wrapped-chart-activity"',
            'id="wrapped-chart-weekday"',
            'id="wrapped-chart-bpm"',
            'id="wrapped-camelot-lufs"',
            'id="wrapped-rage-skips"',
            'id="wrapped-tooltip"',
        )
        for req_id in required_ids:
            self.assertIn(req_id, self.html, msg=f"Falta {req_id} en index.html")

    def test_2_wrapped_js_endpoints_native_svg_and_no_external_libs(self) -> None:
        self.assertIn("/api/wrapped?", self.wrapped_js)
        self.assertIn("/api/wrapped/exclusions", self.wrapped_js)
        self.assertIn('method: "POST"', self.wrapped_js)
        self.assertIn('method: "DELETE"', self.wrapped_js)
        self.assertIn("DJUTA_PLAYER.playTrackById", self.wrapped_js)
        self.assertIn("playTrackById(", self.app_js)

        # Gráficos 100 % SVG nativos (anillos, burbujas, arcos, curva Bezier, ecualizador, barras BPM)
        self.assertIn("<svg", self.wrapped_js)
        self.assertIn("stroke-dashoffset", self.wrapped_js)
        self.assertIn("catmullRomToBezierPath", self.wrapped_js)
        self.assertIn("renderGenreBubblesSvg", self.wrapped_js)
        self.assertIn("renderLanguageArcsSvg", self.wrapped_js)
        self.assertIn("renderActivityWaveSvg", self.wrapped_js)
        self.assertIn("renderWeekdayEqualizerSvg", self.wrapped_js)
        self.assertIn("renderBpmBarsSvg", self.wrapped_js)

        # Cero librerías externas o CDNs
        for forbidden in ("Chart(", "echarts", "d3.", "cdn.", "unpkg.com", "jsdelivr"):
            self.assertNotIn(forbidden, self.wrapped_js)
            self.assertNotIn(forbidden, self.html)

        # Cero backdrop-filter / blur( en CSS y cero URLs externas en todos los assets
        self.assertNotIn("backdrop-filter", self.css)
        self.assertNotIn("blur(", self.css)
        for asset in (
            self.html,
            self.css,
            self.app_js,
            self.wrapped_js,
            self.mix_js,
            self.visual_js,
            self.setlist_js,
        ):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

        # Sintaxis JS válida en los 5 scripts
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_name in (
            "wrapped.js",
            "app.js",
            "mix_studio.js",
            "mix_visual_editor.js",
            "mix_setlist.js",
        ):
            proc = subprocess.run(
                [node_bin, "--check", str(self.static_dir / js_name)],
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{js_name}: {proc.stderr.decode('utf-8', errors='replace')}")

    def test_3_http_serves_wrapped_static_and_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta_phase6c2.db"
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
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                r_index = client.get("/")
                self.assertEqual(r_index.status_code, 200)
                self.assertIn("/static/wrapped.js", r_index.text)

                r_js = client.get("/static/wrapped.js")
                self.assertEqual(r_js.status_code, 200)
                self.assertIn("DJUTA_WRAPPED", r_js.text)


if __name__ == "__main__":
    unittest.main()
