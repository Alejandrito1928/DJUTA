"""Ventana nativa WebView2 (pywebview) sin parpadeo blanco para DJUTA Desktop."""

from __future__ import annotations

import ctypes
import importlib.metadata
import inspect
import os
import sys
import time
import traceback
from collections.abc import MutableMapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from src.core.config import DjutaConfig, load_config
from src.desktop.bridge import DesktopBridge
from src.desktop.icon_asset import ensure_djuta_icon
from src.desktop.server_runner import (
    DEFAULT_DESKTOP_HOST,
    DEFAULT_DESKTOP_PORT,
    INSTANCE_STATE_REL_PATH,
    EmbeddedUvicornServer,
    detect_running_instance,
)

WINDOW_TITLE = "DJUTA — Studio Local-First"
WINDOW_BG_COLOR = "#16080c"
DEFAULT_WIDTH = 1360
DEFAULT_HEIGHT = 860
MIN_WINDOW_SIZE = (1024, 680)
APP_USER_MODEL_ID = "DJUTA.Studio.LocalFirst"
DESKTOP_LOG_REL_PATH = Path("data/logs/desktop.log")
WEBVIEW2_BROWSER_ARGS_ENV = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
WEBVIEW2_AUTOPLAY_FLAG = "--autoplay-policy=no-user-gesture-required"


def _ensure_webview2_autoplay_arg(env: MutableMapping[str, str] | None = None) -> str:
    """Añade --autoplay-policy=no-user-gesture-required preservando flags previos sin duplicar."""
    target_env = os.environ if env is None else env
    existing = str(target_env.get(WEBVIEW2_BROWSER_ARGS_ENV, "") or "").strip()
    tokens = existing.split() if existing else []
    if WEBVIEW2_AUTOPLAY_FLAG not in tokens:
        tokens.append(WEBVIEW2_AUTOPLAY_FLAG)
    merged = " ".join(tokens)
    target_env[WEBVIEW2_BROWSER_ARGS_ENV] = merged
    return merged


def append_desktop_log(log_path: Path, event: str, detail: str = "") -> None:
    """Registra hitos de ciclo de vida y errores de escritorio en data/logs/desktop.log."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    suffix = f" | {detail}" if detail else ""
    line = f"[{timestamp}] [PID={os.getpid()}] {event}{suffix}\n"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
    except OSError:
        pass


def _resolve_pywebview_version(webview_mod: Any) -> str:
    direct = getattr(webview_mod, "__version__", None)
    if direct:
        return str(direct)
    try:
        return importlib.metadata.version("pywebview")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _filter_supported_kwargs(func: Any, candidate: dict[str, Any]) -> dict[str, Any]:
    """Filtra argumentos contra la firma real de pywebview para compatibilidad 4.x/5.x/6.x."""
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return dict(candidate)

    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if accepts_var_kw:
        return {k: v for k, v in candidate.items() if v is not None}

    return {
        k: v
        for k, v in candidate.items()
        if k in params and v is not None
    }


def _set_windows_app_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Asigna AppUserModelID en Windows para agrupar e iconizar la app en la barra de tareas."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
    except Exception:
        pass


def _focus_existing_window(title: str = WINDOW_TITLE) -> bool:
    """Trae al frente una ventana de DJUTA ya abierta si existe en Windows."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, str(title))
        if not hwnd:
            return False
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _apply_windows_window_icon(window: Any, icon_path: Path) -> bool:
    """Aplica el icono rojo vino solo desde el hilo UI STA de WinForms (nunca cross-thread)."""
    if os.name != "nt" or not icon_path.is_file():
        return False

    native_form = getattr(window, "native", None)
    if native_form is None:
        return False

    # Prohibido mutar un Form de WinForms o usar SendMessageW desde otro hilo (deadlock STA).
    if getattr(native_form, "InvokeRequired", False):
        return False

    if getattr(native_form, "Icon", None) is not None:
        return True

    try:
        import clr  # type: ignore[import-not-found]  # noqa: F401
        from System.Drawing import Icon as DotNetIcon  # type: ignore[import-not-found]

        native_form.Icon = DotNetIcon(str(icon_path))
        return True
    except Exception:
        pass

    try:
        hwnd_obj = getattr(native_form, "Handle", None)
        hwnd = int(hwnd_obj.ToInt64()) if hwnd_obj is not None and hasattr(hwnd_obj, "ToInt64") else 0
        if hwnd:
            user32 = ctypes.windll.user32
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            LR_DEFAULTSIZE = 0x0040
            WM_SETICON = 0x0080
            ICON_SMALL = 0
            ICON_BIG = 1
            hicon = user32.LoadImageW(
                None,
                str(icon_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if hicon:
                user32.PostMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon)
                user32.PostMessageW(hwnd, WM_SETICON, ICON_BIG, hicon)
                return True
    except Exception:
        pass

    return False


def launch_desktop_app(
    config: DjutaConfig | None = None,
    *,
    port: int = DEFAULT_DESKTOP_PORT,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    debug: bool = False,
    allow_multiple: bool = False,
    explicit_port: bool = False,
    auto_close_on_load: bool = False,
    on_loaded_callback: Callable[[Any], None] | None = None,
) -> int:
    """Inicia uvicorn embebido + ventana nativa Edge WebView2 y garantiza cierre limpio."""
    launch_t0 = time.monotonic()
    cfg = config or load_config()
    logs_dir = (cfg.project_root / "data" / "logs").resolve()
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = (cfg.project_root / DESKTOP_LOG_REL_PATH).resolve()
    state_file = (cfg.project_root / INSTANCE_STATE_REL_PATH).resolve()

    append_desktop_log(
        log_path,
        "startup_begin",
        f"port={int(port)} debug={bool(debug)} allow_multiple={bool(allow_multiple)} auto_close={bool(auto_close_on_load)}",
    )

    if not allow_multiple and not explicit_port:
        existing = detect_running_instance(
            int(port),
            state_file=state_file,
            host=DEFAULT_DESKTOP_HOST,
        )
        if existing is not None:
            _focus_existing_window(WINDOW_TITLE)
            pid_info = f" (PID {existing['pid']})" if existing.get("pid") else ""
            append_desktop_log(
                log_path,
                "existing_instance_detected",
                f"url={existing['url']} pid={existing.get('pid')}",
            )
            print(
                f"DJUTA ya está ejecutándose en {existing['url']}{pid_info}. "
                "Usa --allow-multiple o --port <puerto> para abrir una segunda instancia."
            )
            return 0

    server: EmbeddedUvicornServer | None = None
    bridge: DesktopBridge | None = None
    loaded_state: dict[str, bool] = {"fired": False, "dom_ok": True}

    try:
        try:
            import webview
        except ImportError as exc:
            raise RuntimeError(
                "pywebview no está instalado en el entorno Python activo. "
                "Ejecuta: pip install pywebview"
            ) from exc

        icon_path = ensure_djuta_icon((cfg.project_root / "data" / "assets" / "djuta.ico").resolve())
        storage_dir = (cfg.project_root / "data" / "webview_cache").resolve()
        storage_dir.mkdir(parents=True, exist_ok=True)

        server = EmbeddedUvicornServer(
            cfg,
            preferred_port=int(port),
            host=DEFAULT_DESKTOP_HOST,
            allow_port_fallback=True,
            state_file=state_file,
            write_state_file=True,
        )
        url = server.start(ready_timeout=10.0)
        append_desktop_log(
            log_path,
            "server_ready",
            f"url={url} port={server.port} elapsed={time.monotonic() - launch_t0:.2f}s",
        )

        pywebview_ver = _resolve_pywebview_version(webview)
        bridge = DesktopBridge(
            cfg,
            port=server.port,
            version="2.0.0",
            pywebview_version=pywebview_ver,
            logs_dir=logs_dir,
        )

        _set_windows_app_id(APP_USER_MODEL_ID)

        create_kwargs = _filter_supported_kwargs(
            webview.create_window,
            {
                "title": WINDOW_TITLE,
                "url": url,
                "js_api": bridge,
                "width": int(width),
                "height": int(height),
                "min_size": MIN_WINDOW_SIZE,
                "resizable": True,
                "background_color": WINDOW_BG_COLOR,
                "icon": str(icon_path),
            },
        )
        window = webview.create_window(**create_kwargs)
        bridge._attach_window(window)
        append_desktop_log(
            log_path,
            "window_created",
            f"title={WINDOW_TITLE!r} width={int(width)} height={int(height)} "
            f"storage_path={storage_dir} pywebview={pywebview_ver} icon={icon_path}",
        )

        webview_start_t0 = 0.0

        def _on_before_show() -> None:
            _apply_windows_window_icon(window, icon_path)
            append_desktop_log(log_path, "webview_before_show")

        def _on_loaded() -> None:
            loaded_state["fired"] = True
            now = time.monotonic()
            wv_elapsed = now - webview_start_t0 if webview_start_t0 > 0 else 0.0
            total_elapsed = now - launch_t0
            append_desktop_log(
                log_path,
                "webview_loaded",
                f"webview_elapsed={wv_elapsed:.2f}s total_elapsed={total_elapsed:.2f}s",
            )
            if on_loaded_callback is not None:
                on_loaded_callback(window)
            if auto_close_on_load:
                dom_ok = False
                has_wrapped: Any = None
                doc_title = ""
                try:
                    if hasattr(window, "evaluate_js"):
                        has_wrapped = window.evaluate_js("Boolean(document.getElementById('btn-wrapped'))")
                        doc_title = str(window.evaluate_js("document.title || ''") or "")
                        dom_ok = bool(has_wrapped) or ("DJUTA" in doc_title.upper())
                    else:
                        dom_ok = True
                except Exception as dom_exc:
                    append_desktop_log(log_path, "self_test_dom_failed", f"error={dom_exc!r}")
                    dom_ok = False
                loaded_state["dom_ok"] = dom_ok
                if dom_ok:
                    append_desktop_log(
                        log_path,
                        "self_test_dom_ok",
                        f"has_wrapped={has_wrapped} title={doc_title!r}",
                    )
                else:
                    append_desktop_log(
                        log_path,
                        "self_test_dom_failed",
                        f"has_wrapped={has_wrapped} title={doc_title!r}",
                    )
                if hasattr(window, "destroy"):
                    window.destroy()

        def _on_closed() -> None:
            append_desktop_log(log_path, "window_closed")

        if window is not None and hasattr(window, "events"):
            try:
                if hasattr(window.events, "before_show"):
                    window.events.before_show += _on_before_show
            except Exception:
                pass
            try:
                if hasattr(window.events, "loaded"):
                    window.events.loaded += _on_loaded
            except Exception:
                pass
            try:
                if hasattr(window.events, "closed"):
                    window.events.closed += _on_closed
            except Exception:
                pass

        if sys.platform.startswith("win"):
            _ensure_webview2_autoplay_arg()

        preferred_gui = "edgechromium" if sys.platform.startswith("win") else None
        start_kwargs = _filter_supported_kwargs(
            webview.start,
            {
                "gui": preferred_gui,
                "debug": bool(debug),
                "private_mode": False,
                "storage_path": str(storage_dir),
                "icon": str(icon_path),
            },
        )
        webview_start_t0 = time.monotonic()
        webview.start(**start_kwargs)
    except BaseException as exc:
        tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
        append_desktop_log(log_path, "desktop_error", f"{exc!r}\n{tb_text}")
        raise
    finally:
        if bridge is not None:
            bridge._attach_window(None)
        stopped_port = server.port if server is not None else int(port)
        if server is not None:
            server.stop(timeout=3.0)
        append_desktop_log(
            log_path,
            "shutdown_complete",
            f"port={stopped_port} elapsed={time.monotonic() - launch_t0:.2f}s",
        )

    if auto_close_on_load:
        return 0 if (loaded_state["fired"] and loaded_state["dom_ok"]) else 1
    return 0
