"""Tests herméticos de Fase 6C-3: Visibilidad Wrapped + caché, /favicon.ico 200 y deduplicación Mix Studio."""

from __future__ import annotations

import json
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


class TestPhase6C3Hotfix(unittest.TestCase):
    """Suite hermética para los 3 fallos reales de navegador (Fase 6C-3)."""

    def setUp(self) -> None:
        self.static_dir = PROJECT_ROOT / "src" / "web" / "static"
        self.html = (self.static_dir / "index.html").read_text(encoding="utf-8")
        self.css = (self.static_dir / "styles.css").read_text(encoding="utf-8")
        self.app_js = (self.static_dir / "app.js").read_text(encoding="utf-8")
        self.wrapped_js = (self.static_dir / "wrapped.js").read_text(encoding="utf-8")
        self.mix_js = (self.static_dir / "mix_studio.js").read_text(encoding="utf-8")
        self.visual_js = (self.static_dir / "mix_visual_editor.js").read_text(encoding="utf-8")
        self.setlist_js = (self.static_dir / "mix_setlist.js").read_text(encoding="utf-8")

    def _make_app(self, tmp_dir: Path) -> tuple[DjutaConfig, object]:
        db_path = tmp_dir / "djuta_phase6c3.db"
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

    def test_1_wrapped_visibility_contracts_css_html_js_and_cache_headers(self) -> None:
        # HTML conserva el contrato exacto esperado por Fase 6C-2
        self.assertIn('class="wrapped-view hidden" id="wrapped-drawer"', self.html)
        self.assertIn('id="btn-wrapped"', self.html)
        self.assertIn('<script src="/static/wrapped.js" defer></script>', self.html)

        # CSS define estado visible explícito para #wrapped-drawer sin ocultar ni colapsar
        m_active = re.search(
            r"#wrapped-drawer\.wrapped-view:not\(\.hidden\)\s*\{([^}]*)\}",
            self.css,
            re.DOTALL,
        )
        self.assertIsNotNone(m_active, "Falta regla CSS explícita #wrapped-drawer.wrapped-view:not(.hidden)")
        active_block = m_active.group(1)
        for expected in (
            "display: block",
            "visibility: visible",
            "opacity: 1",
            "transform: none",
            "position: fixed",
            "top: var(--header-h)",
            "bottom: var(--footer-h)",
            "z-index: 22",
            "overflow-y: auto",
        ):
            self.assertIn(expected, active_block)
        self.assertNotIn("translateX(100%)", self.css)
        self.assertNotIn("backdrop-filter", self.css)
        self.assertNotIn("blur(", self.css)

        # Activación + renderizado seguro + estados de carga/error en app.js y wrapped.js
        self.assertIn("DJUTA_WRAPPED.open", self.app_js)
        self.assertIn("syncTopNavTabs", self.app_js)
        self.assertIn("renderLoadingState", self.wrapped_js)
        self.assertIn("renderErrorState", self.wrapped_js)
        self.assertIn("ensureVisibleLayoutFallback", self.wrapped_js)
        self.assertIn("data-wrapped-retry", self.wrapped_js)

        # Cero http:// o https:// literales en todos los assets estáticos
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

        # Sintaxis JS válida en todos los módulos
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        for js_name in (
            "app.js",
            "wrapped.js",
            "mix_studio.js",
            "mix_visual_editor.js",
            "mix_setlist.js",
        ):
            proc = subprocess.run(
                [node_bin, "--check", str(self.static_dir / js_name)],
                capture_output=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"{js_name}: {proc.stderr.decode('utf-8', errors='replace')}",
            )

        # Cabeceras HTTP revalidables para evitar desfase de caché CSS/JS en navegador
        with tempfile.TemporaryDirectory() as tmp:
            _, app = self._make_app(Path(tmp))
            with TestClient(app) as client:
                for path in ("/", "/static/styles.css", "/static/app.js", "/static/wrapped.js", "/static/mix_studio.js"):
                    res = client.get(path)
                    self.assertEqual(res.status_code, 200, msg=path)
                    self.assertIn("no-cache", res.headers.get("cache-control", "").lower(), msg=path)
                res_health = client.get("/api/health")
                self.assertEqual(res_health.status_code, 200)
                self.assertEqual(res_health.headers.get("cache-control"), "no-store")

    def test_2_favicon_ico_returns_200_without_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, app = self._make_app(Path(tmp))
            with TestClient(app) as client:
                res = client.get("/favicon.ico")
                self.assertEqual(res.status_code, 200)
                self.assertIn("image/x-icon", res.headers.get("content-type", "").lower())
                self.assertTrue(res.headers.get("cache-control"))
                self.assertTrue(res.content.startswith(b"\x00\x00\x01\x00"))
                self.assertGreater(len(res.content), 22)

    def test_3_mix_transition_deduplication_option_a_and_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, app = self._make_app(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    con.execute(
                        "INSERT INTO tracks (track_id, canonical_title, duration_ms_canonical, language) VALUES (1, 'Track A', 180000, 'es');"
                    )
                    con.execute(
                        "INSERT INTO tracks (track_id, canonical_title, duration_ms_canonical, language) VALUES (2, 'Track B', 190000, 'es');"
                    )
                    con.execute(
                        "INSERT INTO track_audio_features (track_id, bpm, camelot_code, analyzer_version) VALUES (1, 120.0, '8A', 'test-6c3');"
                    )
                    con.execute(
                        "INSERT INTO track_audio_features (track_id, bpm, camelot_code, analyzer_version) VALUES (2, 122.0, '9A', 'test-6c3');"
                    )
            finally:
                con.close()

            curve_a = [[0.0, 1.0], [0.7, 0.8], [1.0, 0.0]]
            curve_b = [[0.0, 0.0], [0.3, 0.65], [1.0, 1.0]]
            base_payload = {
                "from_track_id": 1,
                "to_track_id": 2,
                "out_point_sec": 85.4,
                "in_point_sec": 6.2,
                "crossfade_sec": 8.0,
                "curve_type": "equal_power",
                "overlap_bars": 4,
                "transition_preset": "late_vocal_cut",
                "deck_a_curve_json": json.dumps(curve_a),
                "deck_b_curve_json": json.dumps(curve_b),
                "bass_swap": True,
                "bpm_sync": False,
                "notes": "Corte en estribillo",
            }

            with TestClient(app) as client:
                # 1ª llamada: crea fila nueva
                r1 = client.post("/api/mix/transitions", json=base_payload)
                self.assertEqual(r1.status_code, 201)
                d1 = r1.json()
                self.assertFalse(d1["duplicate"])

                # 2ª llamada idéntica: devuelve existente con duplicate=true sin insertar fila
                r2 = client.post("/api/mix/transitions", json=base_payload)
                self.assertEqual(r2.status_code, 200)
                d2 = r2.json()
                self.assertTrue(d2["duplicate"])
                self.assertEqual(d2["id"], d1["id"])

                # 3ª llamada dentro de tolerancia <= 0.05s y nota con espacios: también deduplica
                near_payload = dict(base_payload)
                near_payload["out_point_sec"] = 85.43
                near_payload["in_point_sec"] = 6.18
                near_payload["notes"] = "  Corte en estribillo  "
                near_payload["deck_a_curve_json"] = curve_a  # lista en lugar de str
                r3 = client.post("/api/mix/transitions", json=near_payload)
                self.assertEqual(r3.status_code, 200)
                d3 = r3.json()
                self.assertTrue(d3["duplicate"])
                self.assertEqual(d3["id"], d1["id"])

                # Variante 1: distinto out_point_sec (> 0.05s) -> sí crea nueva transición
                var_out = dict(base_payload, out_point_sec=87.0)
                r4 = client.post("/api/mix/transitions", json=var_out)
                self.assertEqual(r4.status_code, 201)
                d4 = r4.json()
                self.assertFalse(d4["duplicate"])
                self.assertNotEqual(d4["id"], d1["id"])

                # Variante 2: distinta nota -> sí crea nueva transición
                var_note = dict(base_payload, notes="Segunda toma")
                r5 = client.post("/api/mix/transitions", json=var_note)
                self.assertEqual(r5.status_code, 201)
                self.assertFalse(r5.json()["duplicate"])

                # Variante 3: distinto bass_swap -> sí crea nueva transición
                var_bass = dict(base_payload, bass_swap=False)
                r6 = client.post("/api/mix/transitions", json=var_bass)
                self.assertEqual(r6.status_code, 201)
                self.assertFalse(r6.json()["duplicate"])

                r_list = client.get("/api/mix/transitions")
                self.assertEqual(r_list.status_code, 200)
                self.assertEqual(r_list.json()["total"], 4)

            con_check = get_connection(cfg.db_path)
            try:
                count_db = int(con_check.execute("SELECT COUNT(*) FROM mix_transitions;").fetchone()[0])
                self.assertEqual(count_db, 4)
            finally:
                con_check.close()

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

            # Contrato frontend de bloqueo en vuelo y huella anti-duplicados
            self.assertIn("savingTransition", self.mix_js)
            self.assertIn("Guardando...", self.mix_js)
            self.assertIn("Ya guardada (sin cambios)", self.mix_js)
            self.assertIn("isSameTransitionSnapshot", self.mix_js)


if __name__ == "__main__":
    unittest.main()
