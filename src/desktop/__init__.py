"""Paquete de escritorio nativo (Fase 7) para DJUTA — Studio Local-First.

No importa pywebview al cargar el paquete para mantener el modo navegador
(`python -m src.cli serve`) 100 % independiente de dependencias GUI.
"""

from __future__ import annotations

from src.desktop.icon_asset import (
    DEFAULT_ICON_REL_PATH,
    ICON_SIZES,
    build_djuta_ico_bytes,
    ensure_djuta_icon,
)

__all__ = [
    "DEFAULT_ICON_REL_PATH",
    "ICON_SIZES",
    "build_djuta_ico_bytes",
    "ensure_djuta_icon",
]
