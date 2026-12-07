"""Puente ligero JS <-> Python (js_api) para la ventana nativa de DJUTA."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from src.core.config import DjutaConfig


def _default_open_directory(path: Path) -> None:
    """Abre un directorio existente en el explorador nativo del sistema."""
    resolved = path.resolve()
    if os.name == "nt":
        os.startfile(str(resolved))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(resolved)])
    else:
        subprocess.Popen(["xdg-open", str(resolved)])


class DesktopBridge:
    """API expuesta a window.pywebview.api sin atributos públicos no serializables."""

    def __init__(
        self,
        config: DjutaConfig,
        *,
        port: int,
        version: str = "2.0.0",
        pywebview_version: str = "unknown",
        logs_dir: Path | None = None,
        opener: Callable[[Path], None] | None = None,
    ) -> None:
        self._config = config
        self._port = int(port)
        self._version = str(version)
        self._pywebview_version = str(pywebview_version)
        self._logs_dir = (
            logs_dir.resolve()
            if logs_dir is not None
            else (config.project_root / "data" / "logs").resolve()
        )
        self._opener = opener or _default_open_directory
        self._window: Any = None
        self._is_fullscreen: bool = False

    def _attach_window(self, window: Any) -> None:
        """Asocia la ventana activa de pywebview (prefijo '_' para ocultarla de JS)."""
        self._window = window

    def get_desktop_info(self) -> dict[str, Any]:
        """Devuelve metadatos seguros de la sesión de escritorio para el frontend."""
        return {
            "is_desktop": True,
            "version": self._version,
            "pywebview_version": self._pywebview_version,
            "port": self._port,
            "platform": sys.platform,
            "media_root": str(self._config.media_root.resolve()),
        }

    def toggle_fullscreen(self) -> dict[str, Any]:
        """Alterna pantalla completa nativa en la ventana de escritorio."""
        if self._window is None or not hasattr(self._window, "toggle_fullscreen"):
            return {
                "ok": False,
                "error": "window_not_ready",
                "fullscreen": self._is_fullscreen,
            }
        self._window.toggle_fullscreen()
        self._is_fullscreen = not self._is_fullscreen
        return {
            "ok": True,
            "fullscreen": self._is_fullscreen,
        }

    def open_music_folder(self) -> dict[str, Any]:
        """Abre MEDIA_ROOT en el Explorador tras validar que el directorio exista."""
        target = self._config.media_root.resolve()
        if not target.exists() or not target.is_dir():
            return {
                "ok": False,
                "error": "directory_not_found",
                "path": str(target),
            }
        self._opener(target)
        return {
            "ok": True,
            "path": str(target),
        }

    def open_logs_folder(self) -> dict[str, Any]:
        """Crea (si hace falta) y abre data/logs en el Explorador de archivos."""
        target = self._logs_dir.resolve()
        target.mkdir(parents=True, exist_ok=True)
        if not target.is_dir():
            return {
                "ok": False,
                "error": "directory_not_found",
                "path": str(target),
            }
        self._opener(target)
        return {
            "ok": True,
            "path": str(target),
        }
