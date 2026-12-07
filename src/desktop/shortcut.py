"""Instalador del acceso directo nativo de Windows (.lnk) para DJUTA Desktop."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from src.core.config import default_project_root
from src.desktop.icon_asset import ensure_djuta_icon


def _ps_quote(value: str) -> str:
    """Escapa comillas simples para incrustar rutas con seguridad en PowerShell."""
    return value.replace("'", "''")


def resolve_pythonw_executable(python_exe: str | Path | None = None) -> Path:
    """Resuelve pythonw.exe junto al intérprete Python activo para lanzamiento sin consola."""
    current = Path(python_exe) if python_exe is not None else Path(sys.executable)
    if current.name.lower() == "pythonw.exe":
        return current
    sibling = current.with_name("pythonw.exe")
    if sibling.is_file():
        return sibling
    return current


def build_shortcut_powershell_script(
    shortcut_name: str,
    target_exe: Path,
    arguments: str,
    working_dir: Path,
    icon_path: Path,
    output_dir: Path | None = None,
) -> str:
    """Construye el script PowerShell WScript.Shell para generar el acceso directo .lnk."""
    clean_name = shortcut_name.strip() or "DJUTA"
    if clean_name.lower().endswith(".lnk"):
        clean_name = clean_name[:-4]

    if output_dir is None:
        dir_expr = "[Environment]::GetFolderPath('Desktop')"
    else:
        dir_expr = f"'{_ps_quote(str(output_dir.resolve()))}'"

    lines = [
        "$ErrorActionPreference = 'Stop'",
        f"$targetDir = {dir_expr}",
        "if (-not (Test-Path -LiteralPath $targetDir)) { New-Item -ItemType Directory -Path $targetDir -Force | Out-Null }",
        f"$lnkPath = Join-Path $targetDir '{_ps_quote(clean_name + '.lnk')}'",
        "$shell = New-Object -ComObject WScript.Shell",
        "$shortcut = $shell.CreateShortcut($lnkPath)",
        f"$shortcut.TargetPath = '{_ps_quote(str(target_exe))}'",
        f"$shortcut.Arguments = '{_ps_quote(arguments)}'",
        f"$shortcut.WorkingDirectory = '{_ps_quote(str(working_dir))}'",
        f"$shortcut.IconLocation = '{_ps_quote(str(icon_path) + ',0')}'",
        "$shortcut.Description = 'DJUTA — Studio Local-First'",
        "$shortcut.Save()",
        "Write-Output $lnkPath",
    ]
    return "\n".join(lines)


def install_windows_shortcut(
    *,
    project_root: Path | None = None,
    name: str = "DJUTA",
    desktop: bool = True,
    output_dir: Path | None = None,
    runner: Any = subprocess.run,
) -> dict[str, Any]:
    """Genera djuta.ico y crea el acceso directo .lnk apuntando a pythonw.exe + DJUTA.pyw."""
    root = (project_root or default_project_root()).resolve()
    launcher_path = (root / "DJUTA.pyw").resolve()
    if not launcher_path.is_file():
        raise FileNotFoundError(f"No se encontró el lanzador raíz DJUTA.pyw en: {launcher_path}")

    icon_path = ensure_djuta_icon((root / "data" / "assets" / "djuta.ico").resolve())
    pythonw_exe = resolve_pythonw_executable()
    arguments = f'"{launcher_path}"'

    resolved_output_dir = output_dir
    if not desktop and resolved_output_dir is None:
        resolved_output_dir = root

    ps_script = build_shortcut_powershell_script(
        shortcut_name=name,
        target_exe=pythonw_exe,
        arguments=arguments,
        working_dir=root,
        icon_path=icon_path,
        output_dir=resolved_output_dir,
    )

    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        ps_script,
    ]
    proc = runner(cmd, capture_output=True, text=True, check=False)
    if getattr(proc, "returncode", 1) != 0:
        err_msg = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
        raise RuntimeError(f"Error al crear el acceso directo Windows: {err_msg}")

    stdout_lines = [ln.strip() for ln in (getattr(proc, "stdout", "") or "").splitlines() if ln.strip()]
    shortcut_path = stdout_lines[-1] if stdout_lines else ""

    return {
        "ok": True,
        "shortcut_path": shortcut_path,
        "target_exe": str(pythonw_exe),
        "arguments": arguments,
        "launcher": str(launcher_path),
        "icon_path": str(icon_path),
        "working_dir": str(root),
    }
