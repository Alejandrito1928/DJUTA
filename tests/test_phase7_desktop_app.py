"""Tests herméticos y 100 % headless de Fase 7: DJUTA Desktop (pywebview + .pyw + acceso directo)."""

from __future__ import annotations

import asyncio
import json
import os
import py_compile
import socket
import struct
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.cli import _build_parser
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, init_db
from src.desktop.app_window import (
    WEBVIEW2_AUTOPLAY_FLAG,
    WEBVIEW2_BROWSER_ARGS_ENV,
    _apply_windows_window_icon,
    _ensure_webview2_autoplay_arg,
    _filter_supported_kwargs,
    launch_desktop_app,
)
from src.desktop.bridge import DesktopBridge
from src.desktop.icon_asset import ICON_SIZES, build_djuta_ico_bytes, ensure_djuta_icon
from src.desktop.server_runner import (
    EmbeddedUvicornServer,
    detect_running_instance,
    find_free_port,
    install_desktop_loop_exception_handler,
)
from src.desktop.shortcut import (
    install_windows_shortcut,
    resolve_pythonw_executable,
)
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


class TestPhase7DesktopApp(unittest.TestCase):
    """Pruebas headless para servidor embebido, icono .ico, puente JS, CLI y lanzador."""

    def _make_config(self, tmp_dir: Path) -> DjutaConfig:
        db_path = tmp_dir / "data" / "db" / "djuta_phase7.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)
        return DjutaConfig(
            project_root=tmp_dir,
            media_root=media_root,
            db_path=db_path,
            covers_dir=covers_dir,
            schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
            local_tz_offset_min=60,
            ollama_host="127.0.0.1:11434",
        )

    def test_1_embedded_uvicorn_lifecycle_port_fallback_and_clean_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = self._make_config(tmp_dir)
            state_file = tmp_dir / "data" / "logs" / "desktop_instance.json"

            # Seguridad: prohibido enlazar a 0.0.0.0 en modo escritorio
            with self.assertRaises(ValueError):
                EmbeddedUvicornServer(cfg, host="0.0.0.0")

            # Ocupar un puerto en 127.0.0.1 para probar fallback automático
            blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            blocker.bind(("127.0.0.1", 0))
            blocker.listen(1)
            occupied_port = int(blocker.getsockname()[1])

            server = EmbeddedUvicornServer(
                cfg,
                preferred_port=occupied_port,
                allow_port_fallback=True,
                state_file=state_file,
                write_state_file=True,
            )
            try:
                url = server.start(ready_timeout=10.0)
                self.assertTrue(url.startswith("http://127.0.0.1:"))
                self.assertNotEqual(server.port, occupied_port)
                self.assertTrue(server.is_running)
                self.assertTrue(state_file.is_file())

                state_payload = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(state_payload["port"], server.port)

                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f"{url}/api/health", timeout=3.0) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(data["status"], "ok")
                    self.assertEqual(data["app"], "DJUTA.FM")

                detected = detect_running_instance(
                    server.port,
                    state_file=state_file,
                    host="127.0.0.1",
                )
                self.assertIsNotNone(detected)
                self.assertEqual(detected["port"], server.port)
            finally:
                blocker.close()
                t0 = time.monotonic()
                server.stop(timeout=3.0)
                elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 3.0)
            self.assertFalse(server.is_running)
            self.assertFalse(state_file.exists(), "desktop_instance.json debe limpiarse al cerrar")
            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)

    def test_2_stale_instance_file_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state_file = tmp_dir / "data" / "logs" / "desktop_instance.json"
            state_file.parent.mkdir(parents=True, exist_ok=True)
            unused_port = find_free_port(0)
            state_file.write_text(
                json.dumps({"pid": 99999999, "port": unused_port}),
                encoding="utf-8",
            )
            detected = detect_running_instance(unused_port, state_file=state_file)
            self.assertIsNone(detected)
            self.assertFalse(state_file.exists(), "Debe limpiar archivos obsoletos de PID muerto")

    def test_3_icon_asset_multiresolution_and_favicon_route(self) -> None:
        ico_bytes = build_djuta_ico_bytes()
        self.assertTrue(ico_bytes.startswith(b"\x00\x00\x01\x00"))
        _reserved, ico_type, count = struct.unpack("<HHH", ico_bytes[:6])
        self.assertEqual(ico_type, 1)
        self.assertEqual(count, len(ICON_SIZES))

        # La última entrada (256x256) usa width=0, height=0 y payload PNG embebido
        entry_offset = 6 + 16 * (count - 1)
        w, h, _cc, _res, _planes, bpp, size, img_offset = struct.unpack(
            "<BBBBHHII",
            ico_bytes[entry_offset : entry_offset + 16],
        )
        self.assertEqual((w, h, bpp), (0, 0, 32))
        png_slice = ico_bytes[img_offset : img_offset + size]
        self.assertTrue(png_slice.startswith(b"\x89PNG\r\n\x1a\n"))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            written = ensure_djuta_icon(tmp_dir / "data" / "assets" / "djuta.ico")
            self.assertTrue(written.is_file())
            self.assertEqual(written.read_bytes(), ico_bytes)

            cfg = self._make_config(tmp_dir)
            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                res = client.get("/favicon.ico")
                self.assertEqual(res.status_code, 200)
                self.assertIn("image/x-icon", res.headers.get("content-type", "").lower())
                self.assertTrue(res.content.startswith(b"\x00\x00\x01\x00"))
                self.assertEqual(res.content, ico_bytes)

    def test_4_desktop_bridge_and_signature_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = self._make_config(tmp_dir)
            opened_paths: list[Path] = []
            bridge = DesktopBridge(
                cfg,
                port=8420,
                version="2.0.0",
                pywebview_version="6.2.1",
                logs_dir=tmp_dir / "data" / "logs",
                opener=lambda p: opened_paths.append(p),
            )

            # Ningún atributo público no serializable en DesktopBridge
            public_non_callable = [
                name
                for name in vars(bridge)
                if not name.startswith("_")
            ]
            self.assertEqual(public_non_callable, [])

            info = bridge.get_desktop_info()
            self.assertTrue(info["is_desktop"])
            self.assertEqual(info["port"], 8420)
            self.assertEqual(info["pywebview_version"], "6.2.1")

            # Sin ventana adjunta responde de forma segura
            fs_missing = bridge.toggle_fullscreen()
            self.assertFalse(fs_missing["ok"])

            # Con mock de ventana alterna pantalla completa
            class _FakeWindow:
                def __init__(self) -> None:
                    self.calls = 0

                def toggle_fullscreen(self) -> None:
                    self.calls += 1

            fake_win = _FakeWindow()
            bridge._attach_window(fake_win)
            fs_on = bridge.toggle_fullscreen()
            self.assertTrue(fs_on["ok"])
            self.assertTrue(fs_on["fullscreen"])
            fs_off = bridge.toggle_fullscreen()
            self.assertTrue(fs_off["ok"])
            self.assertFalse(fs_off["fullscreen"])
            self.assertEqual(fake_win.calls, 2)

            # Carpeta de música existente
            res_music = bridge.open_music_folder()
            self.assertTrue(res_music["ok"])
            self.assertEqual(opened_paths[-1], cfg.media_root.resolve())

            # Carpeta de música inexistente
            cfg.media_root.rmdir()
            res_missing = bridge.open_music_folder()
            self.assertFalse(res_missing["ok"])
            self.assertEqual(res_missing["error"], "directory_not_found")
            self.assertEqual(len(opened_paths), 1)

            # Carpeta de logs se crea y se abre
            res_logs = bridge.open_logs_folder()
            self.assertTrue(res_logs["ok"])
            self.assertTrue((tmp_dir / "data" / "logs").is_dir())
            self.assertEqual(opened_paths[-1], (tmp_dir / "data" / "logs").resolve())

        # Filtrado seguro de kwargs entre versiones 4.x/5.x/6.x de pywebview
        def _v4_start(gui=None, debug=False) -> None:  # noqa: ARG001
            return None

        def _v6_start(gui=None, debug=False, private_mode=True, storage_path=None, icon=None) -> None:  # noqa: ARG001
            return None

        candidate = {
            "gui": "edgechromium",
            "debug": False,
            "private_mode": False,
            "storage_path": "data/webview_cache",
            "icon": "data/assets/djuta.ico",
        }
        self.assertEqual(_filter_supported_kwargs(_v4_start, candidate), {"gui": "edgechromium", "debug": False})
        self.assertEqual(_filter_supported_kwargs(_v6_start, candidate), candidate)

    def test_5_cli_launcher_shortcut_gitignore_and_frontend_contracts(self) -> None:
        parser = _build_parser()
        ns_desktop = parser.parse_args(
            ["desktop", "--port", "9001", "--width", "1280", "--height", "720", "--debug", "--allow-multiple"]
        )
        self.assertEqual(ns_desktop.command, "desktop")
        self.assertEqual(ns_desktop.port, 9001)
        self.assertTrue(ns_desktop.port_explicit)
        self.assertEqual(ns_desktop.width, 1280)
        self.assertEqual(ns_desktop.height, 720)
        self.assertTrue(ns_desktop.debug)
        self.assertTrue(ns_desktop.allow_multiple)

        ns_default = parser.parse_args(["desktop"])
        self.assertEqual(ns_default.port, 8420)
        self.assertFalse(getattr(ns_default, "port_explicit", False))

        ns_shortcut = parser.parse_args(["install-shortcut", "--name", "DJUTA", "--desktop"])
        self.assertEqual(ns_shortcut.command, "install-shortcut")
        self.assertEqual(ns_shortcut.name, "DJUTA")
        self.assertTrue(ns_shortcut.desktop)

        # DJUTA.pyw existe y compila limpio
        launcher = PROJECT_ROOT / "DJUTA.pyw"
        self.assertTrue(launcher.is_file())
        py_compile.compile(str(launcher), doraise=True)

        # Mock de PowerShell para install-shortcut
        captured_cmds: list[list[str]] = []

        def _fake_runner(cmd, **kwargs):  # noqa: ARG001
            captured_cmds.append(list(cmd))
            return SimpleNamespace(returncode=0, stdout="C:\\Users\\Demo\\Desktop\\DJUTA.lnk\n", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp) / "Espacio En Ruta" / "DJUTA"
            tmp_root.mkdir(parents=True, exist_ok=True)
            (tmp_root / "DJUTA.pyw").write_text("print('ok')\n", encoding="utf-8")

            res = install_windows_shortcut(
                project_root=tmp_root,
                name="DJUTA",
                desktop=True,
                runner=_fake_runner,
            )
            self.assertTrue(res["ok"])
            self.assertTrue((tmp_root / "data" / "assets" / "djuta.ico").is_file())
            self.assertEqual(len(captured_cmds), 1)
            ps_script = captured_cmds[0][-1]
            self.assertIn("[Environment]::GetFolderPath('Desktop')", ps_script)
            self.assertIn("WScript.Shell", ps_script)
            self.assertIn(f'"{(tmp_root / "DJUTA.pyw").resolve()}"', ps_script)
            self.assertIn("djuta.ico,0", ps_script)
            pyw = resolve_pythonw_executable("C:\\Python314\\python.exe")
            self.assertEqual(pyw.name.lower(), "python.exe" if not pyw.is_file() else "pythonw.exe")

        # .gitignore cubre caché WebView2, logs y djuta.ico
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("data/webview_cache/", gitignore)
        self.assertIn("data/logs/", gitignore)
        self.assertIn("data/assets/djuta.ico", gitignore)

        # Contratos frontend y prohibiciones estrictas
        static_dir = PROJECT_ROOT / "src" / "web" / "static"
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        css = (static_dir / "styles.css").read_text(encoding="utf-8")
        app_js = (static_dir / "app.js").read_text(encoding="utf-8")
        wrapped_js = (static_dir / "wrapped.js").read_text(encoding="utf-8")

        self.assertIn('id="desktop-settings-section"', html)
        self.assertIn('id="btn-open-music-folder"', html)
        self.assertIn("window.pywebview", app_js)
        self.assertIn("toggle_fullscreen", app_js)
        self.assertIn("open_music_folder", app_js)
        self.assertIn("F11", app_js)

        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, app_js, wrapped_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

    def test_6_launch_desktop_app_avoids_shown_icon_deadlock_and_logs_milestones(self) -> None:
        class _FakeEvent:
            def __init__(self) -> None:
                self.handlers: list = []

            def __iadd__(self, cb):
                self.handlers.append(cb)
                return self

            def fire(self) -> None:
                for cb in list(self.handlers):
                    cb()

        class _FakeWindow:
            def __init__(self) -> None:
                self.events = SimpleNamespace(
                    before_show=_FakeEvent(),
                    shown=_FakeEvent(),
                    loaded=_FakeEvent(),
                    closed=_FakeEvent(),
                )
                self.native = SimpleNamespace(InvokeRequired=False, Icon=object())
                self.destroy_called = False

            def evaluate_js(self, script: str):
                if "btn-wrapped" in script:
                    return True
                if "document.title" in script:
                    return "DJUTA.FM — Reproductor Local"
                return None

            def destroy(self) -> None:
                self.destroy_called = True

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = self._make_config(tmp_dir)
            fake_window = _FakeWindow()
            captured: dict[str, object] = {}

            fake_webview = ModuleType("webview")
            fake_webview.__version__ = "6.2.1"

            def _fake_create_window(
                title,
                url=None,
                html=None,
                js_api=None,
                width=800,
                height=600,
                min_size=(200, 100),
                resizable=True,
                background_color="#FFFFFF",
            ):
                captured["create_kwargs"] = {
                    "title": title,
                    "url": url,
                    "js_api": js_api,
                    "width": width,
                    "height": height,
                    "min_size": min_size,
                    "resizable": resizable,
                    "background_color": background_color,
                }
                return fake_window

            def _fake_start(gui=None, debug=False, private_mode=True, storage_path=None, icon=None):
                captured["start_kwargs"] = {
                    "gui": gui,
                    "debug": debug,
                    "private_mode": private_mode,
                    "storage_path": storage_path,
                    "icon": icon,
                }
                fake_window.events.before_show.fire()
                fake_window.events.loaded.fire()
                fake_window.events.closed.fire()

            fake_webview.create_window = _fake_create_window  # type: ignore[attr-defined]
            fake_webview.start = _fake_start  # type: ignore[attr-defined]

            with patch.dict(sys.modules, {"webview": fake_webview}):
                rc = launch_desktop_app(
                    cfg,
                    port=0,
                    allow_multiple=True,
                    auto_close_on_load=True,
                )

            self.assertEqual(rc, 0)
            self.assertEqual(
                len(fake_window.events.shown.handlers),
                0,
                "No debe registrarse ningún hook en window.events.shown (deadlock WinForms STA)",
            )
            self.assertTrue(fake_window.destroy_called)

            start_kw = captured["start_kwargs"]
            assert isinstance(start_kw, dict)
            self.assertEqual(start_kw["private_mode"], False)
            self.assertEqual(start_kw["icon"], str((tmp_dir / "data" / "assets" / "djuta.ico").resolve()))
            self.assertEqual(start_kw["storage_path"], str((tmp_dir / "data" / "webview_cache").resolve()))

            create_kw = captured["create_kwargs"]
            assert isinstance(create_kw, dict)
            bridge = create_kw["js_api"]
            self.assertEqual([n for n in vars(bridge) if not n.startswith("_")], [])
            self.assertIsNone(bridge._window)

            log_path = tmp_dir / "data" / "logs" / "desktop.log"
            self.assertTrue(log_path.is_file())
            log_text = log_path.read_text(encoding="utf-8")
            for milestone in (
                "startup_begin",
                "server_ready",
                "window_created",
                "webview_before_show",
                "webview_loaded",
                "self_test_dom_ok",
                "window_closed",
                "shutdown_complete",
            ):
                self.assertIn(milestone, log_text)
            self.assertFalse((tmp_dir / "data" / "logs" / "desktop_instance.json").exists())

    def test_7_apply_windows_window_icon_thread_safety_and_error_logging(self) -> None:
        parser = _build_parser()
        ns_selftest = parser.parse_args(["desktop", "--self-test"])
        self.assertTrue(ns_selftest.self_test)
        ns_default = parser.parse_args(["desktop"])
        self.assertFalse(ns_default.self_test)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = self._make_config(tmp_dir)
            ico_path = ensure_djuta_icon(tmp_dir / "data" / "assets" / "djuta.ico")

            class _CrossThreadForm:
                InvokeRequired = True

                @property
                def Icon(self):
                    return None

                @Icon.setter
                def Icon(self, value) -> None:  # noqa: ARG002
                    raise AssertionError("No debe mutar Form.Icon desde otro hilo")

            cross_win = SimpleNamespace(native=_CrossThreadForm())
            self.assertFalse(_apply_windows_window_icon(cross_win, ico_path))

            class _UiThreadFormWithIcon:
                InvokeRequired = False

                def __init__(self) -> None:
                    self._icon = object()
                    self.set_calls = 0

                @property
                def Icon(self):
                    return self._icon

                @Icon.setter
                def Icon(self, value) -> None:
                    self.set_calls += 1
                    self._icon = value

            ready_form = _UiThreadFormWithIcon()
            ready_win = SimpleNamespace(native=ready_form)
            applied = _apply_windows_window_icon(ready_win, ico_path)
            if sys.platform.startswith("win"):
                self.assertTrue(applied)
            self.assertEqual(ready_form.set_calls, 0)

            fake_webview = ModuleType("webview")
            fake_webview.__version__ = "6.2.1"
            fake_window = SimpleNamespace(
                events=SimpleNamespace(
                    before_show=[],
                    shown=[],
                    loaded=[],
                    closed=[],
                )
            )
            fake_webview.create_window = lambda **kwargs: fake_window  # type: ignore[attr-defined]

            def _boom(**kwargs):  # noqa: ARG001
                raise RuntimeError("boom_webview_start")

            fake_webview.start = _boom  # type: ignore[attr-defined]

            with patch.dict(sys.modules, {"webview": fake_webview}):
                with self.assertRaisesRegex(RuntimeError, "boom_webview_start"):
                    launch_desktop_app(cfg, port=0, allow_multiple=True)

            log_text = (tmp_dir / "data" / "logs" / "desktop.log").read_text(encoding="utf-8")
            self.assertIn("desktop_error", log_text)
            self.assertIn("boom_webview_start", log_text)
            self.assertIn("shutdown_complete", log_text)
            self.assertFalse((tmp_dir / "data" / "logs" / "desktop_instance.json").exists())

    def test_8_webview2_autoplay_env_non_destructive_and_idempotent(self) -> None:
        env_empty: dict[str, str] = {}
        merged_empty = _ensure_webview2_autoplay_arg(env_empty)
        self.assertEqual(merged_empty, WEBVIEW2_AUTOPLAY_FLAG)
        self.assertEqual(env_empty[WEBVIEW2_BROWSER_ARGS_ENV], WEBVIEW2_AUTOPLAY_FLAG)

        env_existing = {WEBVIEW2_BROWSER_ARGS_ENV: "--disable-gpu-vsync --lang=es"}
        merged_existing = _ensure_webview2_autoplay_arg(env_existing)
        self.assertEqual(
            merged_existing,
            f"--disable-gpu-vsync --lang=es {WEBVIEW2_AUTOPLAY_FLAG}",
        )
        # Idempotencia: una segunda llamada no duplica el flag
        merged_again = _ensure_webview2_autoplay_arg(env_existing)
        self.assertEqual(merged_again.split().count(WEBVIEW2_AUTOPLAY_FLAG), 1)
        self.assertEqual(merged_again, merged_existing)

        # Verifica que launch_desktop_app inyecta el flag en Windows antes de webview.start()
        class _FakeEvent:
            def __init__(self) -> None:
                self.handlers: list = []

            def __iadd__(self, cb):
                self.handlers.append(cb)
                return self

            def fire(self) -> None:
                for cb in list(self.handlers):
                    cb()

        class _FakeWindow:
            def __init__(self) -> None:
                self.events = SimpleNamespace(
                    before_show=_FakeEvent(),
                    loaded=_FakeEvent(),
                    closed=_FakeEvent(),
                )
                self.native = SimpleNamespace(InvokeRequired=False, Icon=object())

            def evaluate_js(self, script: str):
                if "btn-wrapped" in script:
                    return True
                return "DJUTA.FM"

            def destroy(self) -> None:
                return None

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = self._make_config(tmp_dir)
            fake_window = _FakeWindow()
            observed_env_at_start: dict[str, str] = {}

            fake_webview = ModuleType("webview")
            fake_webview.__version__ = "6.2.1"
            fake_webview.create_window = lambda **kwargs: fake_window  # type: ignore[attr-defined]

            def _fake_start(**kwargs):  # noqa: ARG001
                observed_env_at_start["val"] = os.environ.get(WEBVIEW2_BROWSER_ARGS_ENV, "")
                fake_window.events.before_show.fire()
                fake_window.events.loaded.fire()
                fake_window.events.closed.fire()

            fake_webview.start = _fake_start  # type: ignore[attr-defined]

            with (
                patch.dict(sys.modules, {"webview": fake_webview}),
                patch.dict(os.environ, {WEBVIEW2_BROWSER_ARGS_ENV: "--enable-features=AudioServiceOutOfProcess"}),
                patch("src.desktop.app_window.sys.platform", "win32"),
            ):
                rc = launch_desktop_app(
                    cfg,
                    port=0,
                    allow_multiple=True,
                    auto_close_on_load=True,
                )

            self.assertEqual(rc, 0)
            tokens = observed_env_at_start["val"].split()
            self.assertIn("--enable-features=AudioServiceOutOfProcess", tokens)
            self.assertEqual(tokens.count(WEBVIEW2_AUTOPLAY_FLAG), 1)

    def test_9_server_runner_ignores_winerror_10054_and_propagates_other_errors(self) -> None:
        loop = asyncio.new_event_loop()
        propagated: list[dict[str, object]] = []
        try:
            loop.set_exception_handler(lambda _lp, ctx: propagated.append(dict(ctx)))
            install_desktop_loop_exception_handler(loop)

            loop.call_exception_handler(
                {
                    "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost()",
                    "exception": ConnectionResetError(10054, "An existing connection was forcibly closed"),
                }
            )
            os_10054 = OSError("socket reset")
            os_10054.winerror = 10054  # type: ignore[attr-defined]
            loop.call_exception_handler(
                {
                    "message": "WinError 10054",
                    "exception": os_10054,
                }
            )
            self.assertEqual(len(propagated), 0)

            real_err = RuntimeError("real_server_error")
            os_10048 = OSError("address in use")
            os_10048.winerror = 10048  # type: ignore[attr-defined]
            loop.call_exception_handler({"message": "real", "exception": real_err})
            loop.call_exception_handler({"message": "other_os", "exception": os_10048})

            self.assertEqual(len(propagated), 2)
            self.assertIs(propagated[0]["exception"], real_err)
            self.assertIs(propagated[1]["exception"], os_10048)
        finally:
            loop.close()

    def test_10_frontend_audio_unlock_and_resilient_playback_contracts(self) -> None:
        static_dir = PROJECT_ROOT / "src" / "web" / "static"
        app_js = (static_dir / "app.js").read_text(encoding="utf-8")
        css = (static_dir / "styles.css").read_text(encoding="utf-8")

        self.assertIn("function ensureAudioContext()", app_js)
        self.assertIn("function resolveTrackStreamUrl(", app_js)
        self.assertIn("function waitForAudioCanPlay(", app_js)
        self.assertIn("async function playAudioWithRetry(", app_js)
        self.assertIn("async function togglePlay()", app_js)
        self.assertIn('el.btnPlay.addEventListener("click", togglePlay)', app_js)

        # Desbloqueo síncrono antes de await fetch en Inicio / Reproductor / Lista rápida / Wrapped
        album_quick_start = app_js.index("async function playAlbumQuick(alb)")
        album_quick_end = app_js.index("function renderHomeCenter()", album_quick_start)
        album_quick_body = app_js[album_quick_start:album_quick_end]
        self.assertLess(album_quick_body.index("ensureAudioContext()"), album_quick_body.index("await fetch("))

        play_by_id_start = app_js.index("async playTrackById(trackId)")
        play_by_id_end = app_js.index("refreshHomeWrappedArtists()", play_by_id_start)
        play_by_id_body = app_js[play_by_id_start:play_by_id_end]
        self.assertLess(play_by_id_body.index("ensureAudioContext()"), play_by_id_body.index("await fetch("))

        skip_start = app_js.index("async function triggerSkipToIncoming()")
        skip_end = app_js.index("function hasActiveLibraryFilters()", skip_start)
        skip_body = app_js[skip_start:skip_end]
        self.assertLess(skip_body.index("ensureAudioContext()"), skip_body.index("await fetchAndPreloadNextTrack("))

        toggle_start = app_js.index("async function togglePlay()")
        toggle_end = app_js.index('el.btnPlay.addEventListener("click", togglePlay)', toggle_start)
        toggle_body = app_js[toggle_start:toggle_end]
        self.assertIn("ensureAudioContext()", toggle_body)
        self.assertIn('preload = "auto"', toggle_body)
        self.assertIn("playAudioWithRetry(", toggle_body)

        self.assertIn("AbortError", app_js)
        self.assertIn("NotAllowedError", app_js)
        self.assertIn("canplay", app_js)
        self.assertIn("console.warn(", app_js)
        self.assertIn("console.error(", app_js)

        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        self.assertNotIn("http://", app_js)
        self.assertNotIn("https://", app_js)


if __name__ == "__main__":
    unittest.main()
