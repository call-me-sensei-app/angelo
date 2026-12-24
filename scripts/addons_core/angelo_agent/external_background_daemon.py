# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform warm worker daemon for standalone ``angelo --file`` CLI calls (macOS, Windows, Linux).

Eliminates per-invocation Blender cold boots when coding agents issue repeated or parallel
``angelo --file <path.blend> call|batch`` commands:
* Keeps a bounded pool of pre-booted ``Angelo --background`` workers warm on private scratch files.
* Reuses Angelo's exact cross-platform private IPC (Unix domain socket on macOS/Linux, owner-only
  named pipe on Windows via ``cli_pipe_windows``), peer UID/SID verification, and HMAC-SHA256
  challenge/response token handshake — published at ``<state_dir>/cli/bg-daemon.json`` so it never
  conflicts with Angelo GUI's ``endpoint.json``.
* Runs every forwarded request through ``external_background_cli.run_cli`` with a pooled
  ``worker_factory`` adapter (``switch_part`` on checkout, ``reset_idle`` before publish/return to
  drop file handles cleanly on Windows), preserving 100% of staging, path hardening, policy checks,
  live revocation, and atomic publish invariants.
* Automatically shuts down after ``idle_seconds`` of inactivity (default 120s).

Pure standard library + pure-Python Angelo modules; no ``bpy``.
"""

import atexit
import hashlib
import os
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

from . import cli_pipe_windows, external_build, owned_paths
from . import external_cli_protocol as protocol
from .external_background_pool import (  # noqa: F401 - re-exported for callers/tests.
    MAX_WORKERS,
    MIN_WORKERS,
    RESET_TIMEOUT,
    SWITCH_TIMEOUT,
    WarmWorkerPool,
    _PooledWorkerHandle,
    clamp_workers,
    default_worker_count,
)
from .external_cli_files import (
    RUNTIME_NAME,
    TransportUnavailable,
    create_private_directory,
    default_runtime_directory,
    process_alive,
    socket_accepts,
    write_endpoint,
)
from .external_cli_peer import peer_credentials, this_user

DAEMON_ENDPOINT_FILE = "bg-daemon.json"
DEFAULT_IDLE_SECONDS = 120.0
SUN_PATH_LIMIT = 103
MAX_HELLO_BYTES = 16 * 1024
CONNECT_TIMEOUT = 3.0


def endpoint_path_for(state_directory):
    return Path(state_directory) / "cli" / DAEMON_ENDPOINT_FILE


class BackgroundDaemon:
    """Private local IPC daemon serving ``angelo --file`` calls from a ``WarmWorkerPool``."""

    def __init__(self, state_directory, *, workers=None, idle_seconds=DEFAULT_IDLE_SECONDS,
                 runtime_directory=None, environ=None, worker_factory=None):
        self.state_directory = Path(state_directory)
        self.runtime_directory = Path(runtime_directory) if runtime_directory else None
        self.environ = dict(os.environ if environ is None else environ)
        self.idle_seconds = max(0.0, float(idle_seconds))
        self.pool = WarmWorkerPool(target_warm=workers, environ=self.environ, worker_factory=worker_factory)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._listener = self._thread = None
        self._connections, self._serving = set(), set()
        self._slots = threading.BoundedSemaphore(max(16, self.pool.max_workers * 2))
        self.token = self.instance = self.socket_path = self.pipe_name = self.endpoint_path = None
        self._last_activity = time.monotonic()
        self._active_requests = self._requests_served = 0

    def start(self):
        if sys.platform == "win32":
            self._start_windows()
        else:
            self._start_unix()
        atexit.register(self._remove_files)
        self._thread = threading.Thread(target=self._accept_loop, daemon=True, name="AngeloBgDaemon")
        self._thread.start()
        return self.endpoint_path

    def _clear_stale(self, endpoint, socket_path):
        owned_paths.require_writable(endpoint)
        existing = None
        try:
            existing = protocol.read_endpoint(endpoint)
        except (FileNotFoundError, protocol.UnsafePath):
            pass
        if existing is not None:
            pid = existing.get("pid")
            if isinstance(pid, int) and pid != os.getpid() and process_alive(pid):
                raise TransportUnavailable(f"Background daemon is already running (pid {pid})")
            try:
                owned_paths.require_writable(endpoint).unlink()
            except OSError:
                pass
        if socket_path is None:
            return
        owned_paths.require_writable(socket_path)
        try:
            info = os.lstat(socket_path)
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise TransportUnavailable(f"Refusing non-owned socket path {socket_path}")
        if existing is None and socket_accepts(socket_path):
            raise TransportUnavailable("Background daemon socket is already in use")
        owned_paths.require_writable(socket_path).unlink()

    @staticmethod
    def _endpoint_record(token, instance, **addr):
        return {"cli_protocol": protocol.CLI_PROTOCOL, **addr, "pid": os.getpid(),
                "instance": instance, "token": token.hex(), "created": time.time(), **external_build.identity()}

    def _start_unix(self):
        runtime = create_private_directory(self.runtime_directory or default_runtime_directory(self.environ))
        owned_paths.require_writable(self.state_directory).mkdir(parents=True, exist_ok=True, mode=0o700)
        cli_dir = create_private_directory(self.state_directory / "cli")
        scope = hashlib.sha256(os.fsencode(self.state_directory.resolve())).hexdigest()[:16]
        sock_path = runtime / f"{RUNTIME_NAME}-bg-{scope}.sock"
        if len(os.fsencode(sock_path)) > SUN_PATH_LIMIT:
            raise TransportUnavailable(f"Socket path exceeds {SUN_PATH_LIMIT} bytes: {sock_path}")
        endpoint = cli_dir / DAEMON_ENDPOINT_FILE
        self._clear_stale(endpoint, sock_path)
        token, instance = secrets.token_bytes(32), secrets.token_hex(16)
        from . import addon_servers
        listener = addon_servers.permit(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))   # Angelo's own server.
        prev_umask = os.umask(0o077)
        try:
            listener.bind(str(sock_path))
        except OSError as error:
            listener.close()
            raise TransportUnavailable(f"Cannot bind daemon socket: {error}") from error
        finally:
            os.umask(prev_umask)
        owned_paths.own(sock_path)
        try:
            os.chmod(owned_paths.require_writable(sock_path), 0o600)
            listener.listen(16)
            listener.settimeout(0.25)
            write_endpoint(endpoint, self._endpoint_record(token, instance, socket=str(sock_path)))
            owned_paths.own(endpoint)
        except OSError as error:
            listener.close()
            self._unlink_socket(sock_path)
            raise TransportUnavailable(f"Cannot publish daemon endpoint: {error}") from error
        self.token, self.instance, self.socket_path, self.endpoint_path = token, instance, sock_path, endpoint
        self._listener = listener

    def _start_windows(self):
        owned_paths.require_writable(self.state_directory).mkdir(parents=True, exist_ok=True)
        cli_dir = create_private_directory(self.state_directory / "cli")
        endpoint = cli_dir / DAEMON_ENDPOINT_FILE
        self._clear_stale(endpoint, None)
        token, instance = secrets.token_bytes(32), secrets.token_hex(16)
        name = cli_pipe_windows.new_name()
        listener = cli_pipe_windows.PipeListener(name, 32)
        try:
            listener.open()
        except OSError as error:
            raise TransportUnavailable(f"Cannot open Windows daemon pipe: {error}") from error
        try:
            write_endpoint(endpoint, self._endpoint_record(token, instance, pipe=name))
            owned_paths.own(endpoint)
        except OSError as error:
            listener.close()
            raise TransportUnavailable(f"Cannot publish daemon endpoint: {error}") from error
        self.token, self.instance, self.pipe_name, self.endpoint_path = token, instance, name, endpoint
        self._listener = listener

    @staticmethod
    def _unlink_socket(path):
        try:
            info = os.lstat(path)
            if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid():
                owned_paths.unlink(path)
        except OSError:
            pass

    def _remove_files(self):
        if self.endpoint_path is not None:
            try:
                if protocol.read_endpoint(self.endpoint_path).get("instance") == self.instance:
                    owned_paths.unlink(self.endpoint_path)
            except (OSError, protocol.UnsafePath):
                pass
        if self.socket_path is not None:
            self._unlink_socket(self.socket_path)

    def serve_forever(self):
        try:
            while not self._stop.is_set():
                if self.idle_seconds > 0:
                    with self._lock:
                        idle = (self._active_requests == 0
                                and (time.monotonic() - self._last_activity) >= self.idle_seconds)
                    if idle:
                        break
                self._stop.wait(timeout=0.5)
        finally:
            self.stop()

    def stop(self):
        self._stop.set()
        atexit.unregister(self._remove_files)
        self._remove_files()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        with self._lock:
            conns = list(self._connections)
        for conn in conns:
            try:
                conn.close()
            except OSError:
                pass
        self.pool.close()

    def _accept_loop(self):
        listener = self._listener
        while not self._stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.05)
                continue
            if not self._slots.acquire(blocking=False):
                try:
                    protocol.send_frame(conn, {"type": "error", "envelope": protocol.envelope("busy", protocol.BUSY)},
                                        64 * 1024, timeout=0.5)
                except (OSError, protocol.FrameError):
                    pass
                conn.close()
                continue
            t = threading.Thread(target=self._serve_conn, args=(conn,), daemon=True, name="AngeloBgDaemonReq")
            with self._lock:
                self._serving.add(t)
            t.start()

    def _serve_conn(self, conn):
        with self._lock:
            self._connections.add(conn)
            self._active_requests += 1
            self._last_activity = time.monotonic()
        stop_after = False
        try:
            conn.settimeout(protocol.FRAME_TIMEOUT)
            peer = peer_credentials(conn)
            if peer.uid is not None and peer.uid != this_user():
                return
            token = self.token
            if token is None or self._stop.is_set():
                return
            server_nonce = secrets.token_hex(32)
            protocol.send_frame(conn, {"type": "challenge", "cli_protocol": protocol.CLI_PROTOCOL,
                                       "server_nonce": server_nonce}, 4096, protocol.FRAME_TIMEOUT)
            hello = protocol.recv_frame(conn, MAX_HELLO_BYTES, protocol.FRAME_TIMEOUT)
            if (hello.get("type") != "hello"
                    or hello.get("cli_protocol") != protocol.CLI_PROTOCOL
                    or not protocol.valid_nonce(hello.get("client_nonce"))
                    or not protocol.proof_matches(
                        protocol.client_proof(token, server_nonce, hello["client_nonce"]),
                        hello.get("proof"))):
                protocol.send_frame(conn, {"type": "error", "envelope": protocol.envelope("unavailable", protocol.AUTH_FAILED)},
                                    64 * 1024, protocol.FRAME_TIMEOUT)
                return
            welcome = {
                "type": "welcome",
                "cli_protocol": protocol.CLI_PROTOCOL,
                "server_proof": protocol.server_proof(token, server_nonce, hello["client_nonce"]),
                **external_build.identity(),
            }
            protocol.send_frame(conn, welcome, 64 * 1024, protocol.FRAME_TIMEOUT)
            req = protocol.recv_frame(conn, protocol.MAX_REQUEST_BYTES, protocol.FRAME_TIMEOUT)
            envelope, stop_after = self._dispatch(req)
            protocol.send_frame(conn, {"type": "response", "envelope": envelope},
                                protocol.MAX_RESPONSE_BYTES, protocol.FRAME_TIMEOUT)
        except (OSError, protocol.FrameError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._lock:
                self._connections.discard(conn)
                self._serving.discard(threading.current_thread())
                self._active_requests = max(0, self._active_requests - 1)
                self._last_activity = time.monotonic()
            self._slots.release()
            if stop_after:
                self._stop.set()

    def _dispatch(self, req):
        op = req.get("op")
        if op == "status":
            with self._lock:
                served = self._requests_served
            return protocol.envelope("ok", "Background worker daemon running", result={
                "running": True,
                "pid": os.getpid(),
                "idle_seconds": self.idle_seconds,
                "requests_served": served,
                **self.pool.stats(),
            }), False
        if op == "stop":
            return protocol.envelope("ok", "Stopping background worker daemon", result={"stopping": True, "pid": os.getpid()}), True
        if op == "run_file":
            from . import external_background
            opts_dict = req.get("options")
            cli_request = req.get("request")
            client = req.get("client")
            if not isinstance(opts_dict, dict) or not isinstance(cli_request, dict):
                return protocol.envelope("invalid", "Malformed daemon run_file request"), False
            options = types.SimpleNamespace(
                blend_file=opts_dict.get("blend_file"),
                output=opts_dict.get("output"),
                in_place=bool(opts_dict.get("in_place", False)),
            )

            def pooled_factory(path, environ=None):
                return _PooledWorkerHandle(self.pool, path, environ=environ)

            saved_stdout = sys.stdout
            sys.stdout = sys.stderr
            try:
                env = dict(self.environ)
                envelope = external_background.run_cli(
                    options, cli_request, self.state_directory, env,
                    worker_factory=pooled_factory, client=client,
                )
            finally:
                sys.stdout = saved_stdout
            with self._lock:
                self._requests_served += 1
            return envelope, False
        return protocol.envelope("invalid", f"Unknown daemon operation {op!r}"), False


def _open_daemon_socket(record):
    if record.get("pipe") is not None:
        sock = cli_pipe_windows.connect(record["pipe"], record["pid"], CONNECT_TIMEOUT)
        sock.settimeout(CONNECT_TIMEOUT)
        return sock
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(CONNECT_TIMEOUT)
    try:
        sock.connect(record["socket"])
    except OSError:
        sock.close()
        raise
    return sock


def request_daemon(state_directory, payload, *, response_timeout=300.0):
    """Authenticate to the running background daemon and send ``payload``; returns envelope dict or ``None`` if absent."""
    endpoint = endpoint_path_for(state_directory)
    try:
        protocol.check_private_directory(endpoint.parent)
        record = protocol.read_endpoint(endpoint)
    except (FileNotFoundError, protocol.UnsafePath):
        return None
    if record.get("cli_protocol") != protocol.CLI_PROTOCOL:
        return None
    if record.get("agent_protocol") != external_build.AGENT_PROTOCOL:
        return None
    if record.get("pipe") is None:
        try:
            protocol.check_private_directory(Path(record["socket"]).parent)
        except (protocol.UnsafePath, FileNotFoundError):
            return None
    elif sys.platform != "win32":
        return None
    try:
        sock = _open_daemon_socket(record)
    except OSError:
        return None
    try:
        challenge = protocol.recv_frame(sock, 64 * 1024, CONNECT_TIMEOUT)
        if challenge.get("type") != "challenge" or not protocol.valid_nonce(challenge.get("server_nonce")):
            return None
        token = bytes.fromhex(record["token"])
        nonce = secrets.token_hex(32)
        protocol.send_frame(sock, {
            "type": "hello", "cli_protocol": protocol.CLI_PROTOCOL, "client": "bg-cli", "client_nonce": nonce,
            "proof": protocol.client_proof(token, challenge["server_nonce"], nonce),
            "agent_protocol": external_build.AGENT_PROTOCOL,
        }, 16 * 1024, CONNECT_TIMEOUT)
        welcome = protocol.recv_frame(sock, 64 * 1024, CONNECT_TIMEOUT)
        expected = protocol.server_proof(token, challenge["server_nonce"], nonce)
        if (welcome.get("type") != "welcome"
                or not protocol.proof_matches(expected, welcome.get("server_proof"))
                or welcome.get("agent_protocol") != external_build.AGENT_PROTOCOL):
            return None
        protocol.send_frame(sock, payload, protocol.MAX_REQUEST_BYTES, CONNECT_TIMEOUT)
        reply = protocol.recv_frame(sock, protocol.MAX_RESPONSE_BYTES, response_timeout)
        env = reply.get("envelope")
        return env if isinstance(env, dict) else None
    except (OSError, protocol.FrameError):
        return None
    finally:
        sock.close()


def daemon_status(state_directory):
    env = request_daemon(state_directory, {"op": "status"}, response_timeout=5.0)
    if env is not None:
        return env
    return protocol.envelope("ok", "Background worker daemon is not running", result={"running": False})


def daemon_stop(state_directory):
    env = request_daemon(state_directory, {"op": "stop"}, response_timeout=5.0)
    if env is None:
        return protocol.envelope("ok", "Background worker daemon is not running", result={"running": False, "stopped": False})
    return env


def ensure_daemon_started(state_directory, environ=None, *, workers=None, idle_seconds=DEFAULT_IDLE_SECONDS, wait_seconds=6.0):
    """Ensure a background daemon is running for ``state_directory``, launching one detached if needed."""
    existing = request_daemon(state_directory, {"op": "status"}, response_timeout=3.0)
    if existing is not None and existing.get("ok"):
        return existing
    env = dict(os.environ if environ is None else environ)
    cli_script = Path(__file__).resolve().parents[2] / "angelo" / "angelo_cli.py"
    cmd = [sys.executable, "-I", str(cli_script), "--state-dir", str(state_directory), "daemon", "serve",
           "--workers", str(clamp_workers(workers)), "--idle-seconds", str(max(0.0, float(idle_seconds)))]
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
    except OSError as error:
        return protocol.envelope("unavailable", f"Could not start background daemon: {error}")
    deadline = time.monotonic() + max(0.5, float(wait_seconds))
    while time.monotonic() < deadline:
        ans = request_daemon(state_directory, {"op": "status"}, response_timeout=2.0)
        if ans is not None and ans.get("ok"):
            return ans
        time.sleep(0.05)
    return protocol.envelope("unavailable", "Background worker daemon did not become ready in time")


def try_forward_cli(options, request, state_directory, *, client=None, auto_start=False, environ=None):
    """Forward a standalone ``--file`` ``call``/``batch`` request to the warm daemon if running (or ``auto_start``)."""
    if request.get("command") not in ("call", "batch"):
        return None
    if auto_start:
        started = ensure_daemon_started(state_directory, environ=environ)
        if not started.get("ok"):
            return None
    elif not endpoint_path_for(state_directory).exists():
        return None
    # Normalize relative paths against the caller's CWD before crossing to the daemon process.
    blend_abs = os.path.abspath(options.blend_file) if options.blend_file else None
    output_abs = os.path.abspath(options.output) if getattr(options, "output", None) else None
    payload = {
        "op": "run_file",
        "options": {"blend_file": blend_abs, "output": output_abs, "in_place": bool(getattr(options, "in_place", False))},
        "request": request, "client": client,
    }
    wait_s = 360.0
    if request.get("command") == "call":
        wait_s = max(90.0, float(request.get("args", {}).get("wait") or 25.0) + 60.0)
    return request_daemon(state_directory, payload, response_timeout=wait_s)
