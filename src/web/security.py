"""Validación estricta anti-path-traversal para rutas POSIX relativas."""

from __future__ import annotations

from pathlib import Path, PurePosixPath


class PathTraversalError(ValueError):
    """Error lanzado cuando una ruta intenta escapar de su directorio raíz permitido."""


def resolve_safe_subpath(
    base_dir: Path,
    raw_rel_path: str,
    *,
    allow_nested: bool = True,
    allowed_extensions: frozenset[str] | None = None,
) -> Path:
    """Resuelve una ruta POSIX relativa garantizando contención estricta dentro de base_dir."""
    if not isinstance(raw_rel_path, str):
        raise PathTraversalError("La ruta debe ser una cadena de texto.")

    candidate_str = raw_rel_path.strip()
    if not candidate_str:
        raise PathTraversalError("La ruta relativa está vacía.")

    if "\x00" in candidate_str:
        raise PathTraversalError("Carácter nulo prohibido en la ruta.")

    if "\\" in candidate_str:
        raise PathTraversalError("Separador backslash prohibido; se requieren rutas POSIX.")

    if candidate_str.startswith("/"):
        raise PathTraversalError("Se prohíben rutas absolutas.")

    if ":" in candidate_str:
        raise PathTraversalError("Se prohíben prefijos de unidad o esquema en la ruta.")

    if not allow_nested and "/" in candidate_str:
        raise PathTraversalError("No se permiten subdirectorios en este recurso.")

    parts = candidate_str.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise PathTraversalError(f"Segmento de ruta inválido: '{part}'.")

    base_resolved = base_dir.resolve()
    posix_rel = PurePosixPath(*parts)
    resolved_target = (base_resolved / posix_rel).resolve()

    if not resolved_target.is_relative_to(base_resolved) or resolved_target == base_resolved:
        raise PathTraversalError("La ruta resuelta escapa del directorio permitido.")

    if allowed_extensions is not None:
        ext = resolved_target.suffix.lower()
        if ext not in allowed_extensions:
            raise PathTraversalError(f"Extensión de archivo no permitida: '{ext or '<sin_ext>'}'.")

    return resolved_target
