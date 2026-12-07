"""Lanzador nativo sin consola (.pyw) para DJUTA — Studio Local-First."""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "data" / "logs" / "desktop.log"


def _ensure_stdio_for_pythonw(log_path: Path) -> None:
    """En pythonw.exe stdout/stderr pueden ser None; redirige de forma segura."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def _append_launcher_log(log_path: Path, event: str, detail: str = "") -> None:
    """Registra hitos del lanzador .pyw en data/logs/desktop.log."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    suffix = f" | {detail}" if detail else ""
    entry = f"[{timestamp}] [PID={os.getpid()}] {event}{suffix}\n"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(entry)
            fh.flush()
    except OSError:
        pass


def _log_fatal_error(log_path: Path, exc: BaseException) -> None:
    """Registra cualquier error fatal de arranque en data/logs/desktop.log."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    entry = f"[{timestamp}] ERROR FATAL AL INICIAR DJUTA DESKTOP\n{tb_text}\n"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(entry)
    except OSError:
        pass


def _show_windows_error_box(title: str, message: str) -> None:
    """Muestra cuadro nativo Win32 para evitar fallos silenciosos en .pyw."""
    if os.name != "nt":
        return
    try:
        MB_ICONERROR = 0x00000010
        ctypes.windll.user32.MessageBoxW(0, str(message), str(title), MB_ICONERROR)
    except Exception:
        pass


def main() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    _ensure_stdio_for_pythonw(LOG_PATH)
    _append_launcher_log(LOG_PATH, "pyw_launcher_start", f"root={ROOT}")

    try:
        from src.core.config import load_config
        from src.desktop.app_window import launch_desktop_app

        cfg = load_config(project_root=ROOT)
        rc = int(launch_desktop_app(cfg))
        _append_launcher_log(LOG_PATH, "pyw_launcher_exit", f"rc={rc}")
        return rc
    except BaseException as exc:
        _log_fatal_error(LOG_PATH, exc)
        _append_launcher_log(LOG_PATH, "pyw_launcher_exit", "rc=1")
        detail = (
            "No se pudo iniciar DJUTA Desktop.\n\n"
            f"Detalle: {exc}\n\n"
            "Comprueba que pywebview y Microsoft Edge WebView2 Runtime estén disponibles.\n"
            f"Log guardado en:\n{LOG_PATH}"
        )
        _show_windows_error_box("DJUTA — Error de inicio", detail)
        return 1


if __name__ == "__main__":
    rc = main()
    try:
        if sys.stdout is not None:
            sys.stdout.flush()
        if sys.stderr is not None:
            sys.stderr.flush()
    except Exception:
        pass
    if os.name == "nt" and "pythonnet" in sys.modules:
        os._exit(int(rc))
    raise SystemExit(rc)
