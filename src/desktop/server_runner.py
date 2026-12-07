"""Ciclo de vida controlado de uvicorn embebido en 127.0.0.1 para DJUTA Desktop."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import uvicorn

from src.core.config import DjutaConfig, load_config

DEFAULT_DESKTOP_HOST = "127.0.0.1"
DEFAULT_DESKTOP_PORT = 8420
INSTANCE_STATE_REL_PATH = Path("data/logs/desktop_instance.json")
WINERROR_CONNECTION_RESET = 10054


def _is_benign_windows_socket_reset(context: dict[str, Any]) -> bool:
    """Identifica desconexiones benignas WinError 10054 al cancelar HTTP Range en Windows."""
    exc = context.get("exception")
    if exc is None:
        return False
    if isinstance(exc, ConnectionResetError):
        return True
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) == WINERROR_CONNECTION_RESET


def install_desktop_loop_exception_handler(loop: asyncio.AbstractEventLoop) -> None:
    """Instala un manejador en el loop que ignora solo ConnectionResetError/WinError 10054."""
    previous_handler = loop.get_exception_handler()

    def _handler(active_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        if _is_benign_windows_socket_reset(context):
            return
        if previous_handler is not None:
            previous_handler(active_loop, context)
            return
        active_loop.default_exception_handler(context)

    loop.set_exception_handler(_handler)


def _is_pid_alive(pid: int) -> bool:
    """Comprueba de forma segura si un PID sigue activo en Windows o POSIX."""
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def probe_djuta_health(
    port: int,
    *,
    host: str = DEFAULT_DESKTOP_HOST,
    timeout: float = 0.75,
) -> dict[str, Any] | None:
    """Sondea GET /api/health en 127.0.0.1:<port> sin usar proxy del sistema."""
    if port <= 0 or port > 65535:
        return None
    url = f"http://{host}:{int(port)}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            if int(getattr(resp, "status", 0)) != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return None

    if not isinstance(data, dict):
        return None
    app_name = str(data.get("app", "")).upper()
    if data.get("status") != "ok" or not app_name.startswith("DJUTA"):
        return None
    return data


def is_port_available(port: int, *, host: str = DEFAULT_DESKTOP_HOST) -> bool:
    """Verifica disponibilidad real del puerto TCP sin SO_REUSEADDR (evita falsos positivos en Windows)."""
    if port <= 0 or port > 65535:
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def find_free_port(
    preferred_port: int = DEFAULT_DESKTOP_PORT,
    *,
    host: str = DEFAULT_DESKTOP_HOST,
) -> int:
    """Devuelve preferred_port si está libre; si no, asigna un puerto efímero libre en loopback."""
    if preferred_port > 0 and is_port_available(preferred_port, host=host):
        return int(preferred_port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def detect_running_instance(
    preferred_port: int = DEFAULT_DESKTOP_PORT,
    *,
    state_file: Path,
    host: str = DEFAULT_DESKTOP_HOST,
) -> dict[str, Any] | None:
    """Detecta si ya hay una instancia viva de DJUTA Desktop o servidor en el puerto preferido."""
    if state_file.is_file():
        try:
            payload = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None

        if isinstance(payload, dict):
            pid = int(payload.get("pid") or 0)
            recorded_port = int(payload.get("port") or 0)
            if pid > 0 and pid != os.getpid() and _is_pid_alive(pid) and recorded_port > 0:
                if probe_djuta_health(recorded_port, host=host, timeout=0.6) is not None:
                    return {
                        "source": "state_file",
                        "pid": pid,
                        "port": recorded_port,
                        "url": f"http://{host}:{recorded_port}",
                    }
            # Archivo obsoleto de una sesión anterior caída o ya cerrada
            if pid != os.getpid():
                _safe_unlink(state_file)
        else:
            _safe_unlink(state_file)

    if preferred_port > 0 and probe_djuta_health(preferred_port, host=host, timeout=0.6) is not None:
        return {
            "source": "health_probe",
            "pid": None,
            "port": int(preferred_port),
            "url": f"http://{host}:{int(preferred_port)}",
        }

    return None


class EmbeddedUvicornServer:
    """Ejecuta FastAPI/uvicorn embebido en 127.0.0.1 en un hilo controlado."""

    def __init__(
        self,
        config: DjutaConfig | None = None,
        *,
        preferred_port: int = DEFAULT_DESKTOP_PORT,
        host: str = DEFAULT_DESKTOP_HOST,
        allow_port_fallback: bool = True,
        state_file: Path | None = None,
        write_state_file: bool = True,
        log_level: str = "warning",
    ) -> None:
        if host != DEFAULT_DESKTOP_HOST:
            raise ValueError(
                f"El servidor embebido de escritorio solo puede enlazar a {DEFAULT_DESKTOP_HOST}, recibido: {host}"
            )
        self.config: DjutaConfig = config or load_config()
        self.host = host
        self.preferred_port = int(preferred_port)
        self.allow_port_fallback = bool(allow_port_fallback)
        self.state_file = (
            state_file.resolve()
            if state_file is not None
            else (self.config.project_root / INSTANCE_STATE_REL_PATH).resolve()
        )
        self.write_state_file = bool(write_state_file)
        self.log_level = log_level

        self.port: int = 0
        self.url: str = ""
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._startup_error: BaseException | None = None
        self._wrote_state: bool = False
        self._stopped: bool = False

    def _run_server(self) -> None:
        try:
            assert self._server is not None
            server = self._server

            async def _serve_with_handler() -> None:
                install_desktop_loop_exception_handler(asyncio.get_running_loop())
                await server.serve()

            loop_factory: Callable[[], asyncio.AbstractEventLoop] | None = None
            get_loop_factory = getattr(server.config, "get_loop_factory", None)
            if callable(get_loop_factory):
                loop_factory = get_loop_factory()

            try:
                asyncio.run(_serve_with_handler(), loop_factory=loop_factory)
            except TypeError:
                asyncio.run(_serve_with_handler())
        except BaseException as exc:  # pragma: no cover - capturado en hilo secundario
            self._startup_error = exc

    def _write_instance_state(self) -> None:
        if not self.write_state_file:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": os.getpid(),
            "host": self.host,
            "port": self.port,
            "url": self.url,
            "started_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        self.state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._wrote_state = True

    def _cleanup_instance_state(self) -> None:
        if not self._wrote_state:
            return
        try:
            if self.state_file.is_file():
                try:
                    data = json.loads(self.state_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = {}
                if not data or int(data.get("pid") or 0) == os.getpid():
                    _safe_unlink(self.state_file)
        finally:
            self._wrote_state = False

    def _checkpoint_sqlite_wal(self) -> None:
        db_path = self.config.db_path
        if str(db_path) == ":memory:" or not db_path.is_file():
            return
        con: sqlite3.Connection | None = None
        try:
            con = sqlite3.connect(str(db_path), timeout=2.0)
            con.execute("PRAGMA wal_checkpoint(PASSIVE);")
        except sqlite3.Error:
            pass
        finally:
            if con is not None:
                try:
                    con.close()
                except sqlite3.Error:
                    pass

    def start(self, *, ready_timeout: float = 10.0) -> str:
        """Arranca uvicorn en hilo secundario y espera hasta que /api/health responda 200 OK."""
        if self._thread is not None and self._thread.is_alive():
            return self.url

        self._stopped = False
        self._startup_error = None

        if self.allow_port_fallback:
            chosen_port = find_free_port(self.preferred_port, host=self.host)
        else:
            if not is_port_available(self.preferred_port, host=self.host):
                raise RuntimeError(f"Puerto {self.preferred_port} ocupado en {self.host}")
            chosen_port = self.preferred_port

        self.port = chosen_port
        self.url = f"http://{self.host}:{self.port}"

        from src.web.app import create_app

        app = create_app(self.config, init_database=True)
        uv_cfg = uvicorn.Config(
            app,
            host=self.host,
            port=self.port,
            log_level=self.log_level,
            access_log=False,
            timeout_graceful_shutdown=1,
        )
        server = uvicorn.Server(uv_cfg)
        # Uvicorn no puede registrar manejadores de señal fuera del hilo principal
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._server = server

        thread = threading.Thread(
            target=self._run_server,
            name="djuta-uvicorn",
            daemon=True,
        )
        self._thread = thread
        thread.start()

        deadline = time.monotonic() + float(ready_timeout)
        while time.monotonic() < deadline:
            if self._startup_error is not None:
                err = self._startup_error
                self.stop(timeout=1.5)
                raise RuntimeError(f"Fallo al arrancar uvicorn embebido: {err}") from err
            if not thread.is_alive():
                self.stop(timeout=1.5)
                raise RuntimeError("El hilo de uvicorn terminó inesperadamente antes de responder /api/health")
            if probe_djuta_health(self.port, host=self.host, timeout=0.5) is not None:
                self._write_instance_state()
                return self.url
            time.sleep(0.05)

        self.stop(timeout=1.5)
        raise RuntimeError(
            f"Timeout ({ready_timeout:.1f}s) esperando disponibilidad de {self.url}/api/health"
        )

    def stop(self, *, timeout: float = 3.0) -> None:
        """Detiene el servidor embebido limpiamente, hace checkpoint WAL y limpia estado temporal."""
        if self._stopped and (self._thread is None or not self._thread.is_alive()):
            self._cleanup_instance_state()
            return

        self._stopped = True
        server = self._server
        thread = self._thread

        if server is not None:
            server.should_exit = True

        if thread is not None and thread.is_alive():
            thread.join(timeout=float(timeout))
            if thread.is_alive() and server is not None:
                server.force_exit = True
                thread.join(timeout=0.5)

        self._checkpoint_sqlite_wal()
        self._cleanup_instance_state()
        self._server = None
        if thread is not None and not thread.is_alive():
            self._thread = None

    @property
    def is_running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())
