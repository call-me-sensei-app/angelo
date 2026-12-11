# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Off-by-default local CLI listener: private Unix socket, per-launch token, no bpy.

One accept thread plus one short-lived thread per connection (at most
``MAX_CONNECTIONS``). A connection is checked against the peer's credentials
before any frame is read, authenticates with the token challenge, carries
exactly one request and closes. The request handler may wait for main-thread
work but never touches ``bpy``. There is no TCP or LAN listener of any kind.

macOS and Linux share this Unix-socket transport. Windows listens on a named pipe
only this user can open (``cli_pipe_windows``), with the same handshake, frames,
limits and handler; the client's user SID is checked there instead of a UID.
"""

import atexit
import hashlib
import os
import secrets
import socket
import stat
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import external_cli_protocol as protocol
from . import cli_pipe_windows, external_build, owned_paths, swallowed_errors
from .display_text import Text, console_detail, os_reason
from .external_cli_files import (  # noqa: F401  (re-exported: callers and tests name them here)
    RUNTIME_NAME, TransportUnavailable, create_private_directory, default_runtime_directory, process_alive,
    socket_accepts, write_endpoint)
from .external_cli_peer import Peer, peer_credentials, this_user  # noqa: F401  (re-exported)
from .external_cli_reasons import (  # noqa: F401  (each also read as external_cli.<NAME>)
    ABSOLUTE, NO_PRIVATE_FOLDER, UNSAFE_FOLDER, NOT_HERE, SOCKET_TOO_LONG, NO_BIND, NO_PUBLISH, NO_PIPE, NO_LISTENER,
    UNSAFE_RECORD, NOT_YOURS, SOCKET_TAKEN, PIPE_TAKEN, held_by)


# Private runtime directory and socket names. Renamed with the product; the CLI
# finds the socket through the endpoint record, never by guessing this name.

MAX_CONNECTIONS = 8
# macOS sun_path is 104 bytes including the terminating NUL; Linux allows 108.
SUN_PATH_LIMIT = 103
MAX_HELLO_BYTES = 16 * 1024


@dataclass(frozen=True)
class ClientInfo:
    label: str
    peer: Peer
    # A connected MCP app (external_clients), proven by its own key: it talks to Angelo's agent and never calls a
    # tool. False for a client without a key, which reads status only.
    app: bool = False
    # Which key the app proved (``key_id``): its commands run only while that is still its key (ExternalHost.drain).
    key: str = ""


def key_id(key):
    """A short identity of an app's key, never the key: equal for the same key, different after a reconnect."""
    return hashlib.sha256(b"angelo-app-key-id/1" + bytes(key)).hexdigest()[:32] if key else ""


def runtime_directory():
    """This process's socket folder (``default_runtime_directory``), named for Angelo's own writes: a fixed folder
    (``fixed_folders``), registered at startup, so local CLI/MCP access turned on after a script ran still binds."""
    from . import fixed_folders
    return fixed_folders.register(default_runtime_directory())


class LocalCliServer:
    """Owns the socket, endpoint record and connection threads; never ``bpy``."""

    def __init__(self, state_directory, handler, *, runtime_directory=None, peer_lookup=peer_credentials,
                 max_connections=MAX_CONNECTIONS, frame_timeout=protocol.FRAME_TIMEOUT, describe=None, apps=None,
                 reserved=None):
        self.state_directory = Path(state_directory)
        # name -> key of the connected MCP apps (external_clients.AppRegistry.snapshot), read per hello.
        self.apps = apps or (lambda: {})
        # Every connected app's name, its key readable or not: never a keyless client's label.
        self.reserved = reserved or (lambda: frozenset())
        self.handler = handler
        self.runtime_directory = Path(runtime_directory) if runtime_directory else None
        self.peer_lookup = peer_lookup
        self.frame_timeout = frame_timeout
        self.describe = describe or (lambda: {})
        self.max_connections = max_connections
        self._slots = threading.BoundedSemaphore(max_connections)
        self._lock = threading.Lock()
        self._connections = set()
        self._serving = set()   # Connection threads: each may still answer (and audit) after stop shuts its socket.
        self._delivery_events = {}   # client label -> threading.Event of its newest in-flight delivery hook.
        self._stop = threading.Event()
        self._listener = self._thread = None
        self.token = self.instance = self.socket_path = self.pipe_name = self.endpoint_path = None
        self.failure = None   # Why the listener stopped by itself (the host stops it and says so), else None.
        self.counters = {"accepted": 0, "refused_peer": 0, "refused_capacity": 0, "failed_authentication": 0}

    def _count(self, name):
        with self._lock:
            self.counters[name] += 1

    @property
    def listening(self):
        return self._listener is not None and not self._stop.is_set()

    def start(self):
        """Main thread. Bind first, then publish the endpoint naming that socket (Windows: that pipe)."""
        if sys.platform == "win32":
            return self._start_windows()
        if not hasattr(socket, "AF_UNIX"):
            raise TransportUnavailable(Text(NOT_HERE))
        runtime = create_private_directory(self.runtime_directory or runtime_directory())
        owned_paths.require_writable(self.state_directory).mkdir(parents=True, exist_ok=True, mode=0o700)
        cli_directory = create_private_directory(self.state_directory / "cli")
        scope = hashlib.sha256(os.fsencode(self.state_directory.resolve())).hexdigest()[:16]
        socket_path = runtime / f"{RUNTIME_NAME}-cli-{scope}.sock"
        if len(os.fsencode(socket_path)) > SUN_PATH_LIMIT:
            raise TransportUnavailable(Text(SOCKET_TOO_LONG, limit=SUN_PATH_LIMIT, variable="ANGELO_CLI_RUNTIME_DIR"))
        endpoint = cli_directory / protocol.ENDPOINT_FILE
        self._clear_stale(endpoint, socket_path)
        token, instance = secrets.token_bytes(32), secrets.token_hex(16)
        from . import addon_servers
        listener = addon_servers.permit(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))   # Angelo's own server.
        previous = os.umask(0o077)
        try:
            listener.bind(str(socket_path))
        except OSError as error:
            listener.close()
            raise TransportUnavailable(Text(NO_BIND, reason=os_reason(error))) from error
        finally:
            os.umask(previous)
        owned_paths.own(socket_path)   # What the cleanup may remove: C's record, not this object's attributes.
        try:
            os.chmod(owned_paths.require_writable(socket_path), 0o600)
            listener.listen(self.max_connections)
            listener.settimeout(0.2)
            write_endpoint(endpoint, {"cli_protocol": protocol.CLI_PROTOCOL, "socket": str(socket_path),
                                      "pid": os.getpid(), "instance": instance, "token": token.hex(),
                                      "created": time.time(), **external_build.identity()})
            owned_paths.own(endpoint)
        except OSError as error:
            listener.close()
            self._unlink_socket(socket_path)
            raise TransportUnavailable(Text(NO_PUBLISH, reason=os_reason(error))) from error
        self.token, self.instance = token, instance
        self.socket_path, self.endpoint_path = socket_path, endpoint
        self._begin(listener)

    def _start_windows(self):
        """Windows: a fresh named pipe only this user can open, then the endpoint naming it (``cli_pipe_windows``)."""
        owned_paths.require_writable(self.state_directory).mkdir(parents=True, exist_ok=True)
        cli_directory = create_private_directory(self.state_directory / "cli")
        endpoint = cli_directory / protocol.ENDPOINT_FILE
        self._clear_stale(endpoint, None)
        token, instance = secrets.token_bytes(32), secrets.token_hex(16)
        name = cli_pipe_windows.new_name()
        listener = cli_pipe_windows.PipeListener(name, self.max_connections * 2)
        try:
            listener.open()
        except OSError as error:
            raise TransportUnavailable(Text(NO_PIPE, reason=os_reason(error))) from error
        try:
            write_endpoint(endpoint, {"cli_protocol": protocol.CLI_PROTOCOL, "pipe": name, "pid": os.getpid(),
                                      "instance": instance, "token": token.hex(), "created": time.time(),
                                      **external_build.identity()})
            owned_paths.own(endpoint)
        except OSError as error:
            listener.close()
            raise TransportUnavailable(Text(NO_PUBLISH, reason=os_reason(error))) from error
        self.token, self.instance = token, instance
        self.pipe_name, self.endpoint_path = name, endpoint
        self._begin(listener)

    def _begin(self, listener):
        from . import external_places   # Where this window's account store is, for processes apps launch (M2).
        external_places.record(self.state_directory)
        # Quitting Angelo with access on still withdraws the record and socket.
        # Files only: atexit runs after Blender has freed its data.
        atexit.register(self._remove_files)
        self._stop.clear()
        self._listener = listener
        self._thread = threading.Thread(target=self._accept_loop, daemon=True, name="AngeloCliListener")
        try:
            self._thread.start()
        except RuntimeError as error:   # No thread to accept on: withdrawn, as a start that failed (``thread_start``).
            self._thread = None
            self.stop()
            raise TransportUnavailable(Text(NO_LISTENER, reason=console_detail(error))) from error

    def _clear_stale(self, endpoint, socket_path):
        """A dead process's record goes; a live one refuses. ``socket_path`` None (Windows): no socket file exists."""
        owned_paths.require_writable(endpoint)
        existing = None
        try:
            existing = protocol.read_endpoint(endpoint)
        except FileNotFoundError:
            pass
        except protocol.UnsafePath as error:
            raise TransportUnavailable(Text(UNSAFE_RECORD, reason=console_detail(error))) from error
        if existing is not None:
            pid = existing["pid"]
            if pid != os.getpid() and process_alive(pid):   # Never taken from it: the person quits it or turns it off.
                version = external_build.holder_version(existing)
                raise TransportUnavailable(held_by(version, pid), holder=(version, pid))
            endpoint.unlink()  # A dead process's (or this process's leftover) record.
        if socket_path is None:
            return
        owned_paths.require_writable(socket_path)   # C's check, before the socket at that name is looked at.
        try:
            info = os.lstat(socket_path)
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise TransportUnavailable(Text(NOT_YOURS, path=str(socket_path)))
        if existing is None and socket_accepts(socket_path):
            raise TransportUnavailable(Text(SOCKET_TAKEN))
        socket_path.unlink()

    @staticmethod
    def _unlink_socket(path):
        try:
            info = os.lstat(path)
            if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid():
                owned_paths.unlink(path)   # Only the socket this process made (C's record).
        except OSError:
            pass

    def _remove_endpoint(self):
        """Remove only this instance's record, never a newer instance's."""
        if self.endpoint_path is not None:
            try:
                if protocol.read_endpoint(self.endpoint_path).get("instance") == self.instance:
                    owned_paths.unlink(self.endpoint_path)   # Only the record this process wrote (C's record).
            except (OSError, protocol.UnsafePath):
                pass

    def _remove_files(self):
        self._remove_endpoint()
        if self.socket_path is not None:
            self._unlink_socket(self.socket_path)

    def stop(self):
        """Main thread. Withdraw the endpoint first, then the socket and connections.

        Waits, within one second in all, for the listener and for the connections' threads to end, so a request
        already answered appends to the audit file before stop returns. A handler still waiting on Blender's main
        thread for work it claimed (``external_service``, up to its own timeout) can outlast that second and
        audit after stop returns."""
        deadline = time.monotonic() + 1.0
        self._stop.set()
        atexit.unregister(self._remove_files)
        self._remove_endpoint()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self._listener is not None:
            self._listener.close()
        if self.socket_path is not None:
            self._unlink_socket(self.socket_path)
        with self._lock:
            connections = list(self._connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        with self._lock:
            serving = list(self._serving)
        for worker in serving:
            if worker is not threading.current_thread():
                worker.join(max(0.0, deadline - time.monotonic()))
        self._listener = self._thread = None
        self.token = None

    def _accept_loop(self):
        listener = self._listener
        while not self._stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except cli_pipe_windows.PipeTaken as error:   # Never retried silently under a name someone else holds.
                console_detail(error)   # The operating system's own words go to the console only (MW-4b).
                self.failure = Text(PIPE_TAKEN)
                self._stop.set()
                return
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.05)
                continue
            if not self._slots.acquire(blocking=False):
                self._count("refused_capacity")
                self._refuse(connection, "busy", protocol.BUSY)
                continue
            self._count("accepted")
            worker = threading.Thread(target=self._serve, args=(connection,), daemon=True,
                                      name="AngeloCliConnection")
            with self._lock:
                self._serving.add(worker)
            try:
                worker.start()
            except RuntimeError:
                with self._lock:
                    self._serving.discard(worker)
                self._slots.release()
                connection.close()

    def _refuse(self, connection, code, message):
        try:
            protocol.send_frame(connection, {"type": "error", "envelope": protocol.envelope(code, message)},
                                64 * 1024, timeout=0.5)
        except (OSError, protocol.FrameError):
            pass
        finally:
            connection.close()

    def _serve(self, connection):
        with self._lock:
            self._connections.add(connection)
        try:
            connection.settimeout(self.frame_timeout)   # Windows reads the client's preamble byte within it.
            try:
                peer = self.peer_lookup(connection)
            except OSError:
                self._count("refused_peer")
                return
            if peer.uid is not None and peer.uid != this_user():
                # Refused before any frame is read; nothing about the instance leaks.
                self._count("refused_peer")
                return
            token = self.token
            if token is None or self._stop.is_set():
                return
            server_nonce = secrets.token_hex(32)
            protocol.send_frame(connection, {"type": "challenge", "cli_protocol": protocol.CLI_PROTOCOL,
                                             "server_nonce": server_nonce}, 4096, self.frame_timeout)
            hello = protocol.recv_frame(connection, MAX_HELLO_BYTES, self.frame_timeout)
            refusal, app = self._check_hello(hello, token, server_nonce)
            if refusal is not None:
                protocol.send_frame(connection, {"type": "error", "envelope": refusal}, 64 * 1024, self.frame_timeout)
                return
            welcome = {"type": "welcome", "cli_protocol": protocol.CLI_PROTOCOL, **external_build.identity(),
                       "server_proof": protocol.server_proof(token, server_nonce, hello["client_nonce"])}
            welcome.update({key: value for key, value in self.describe().items() if key not in welcome})
            protocol.send_frame(connection, welcome, 64 * 1024, self.frame_timeout)
            request = protocol.recv_frame(connection, protocol.MAX_REQUEST_BYTES, self.frame_timeout)
            client = ClientInfo(hello["client"], peer, app is not None, key_id(app))   # The key the proof was checked
            # against: a command it queued runs only while that is still the app's key.
            from . import external_service
            # Wait briefly for this client's previous connection thread to enqueue its post-send delivery hook
            # before admitting a dependent follow-up request on a new connection (observed revision ordering).
            with self._lock:
                prev_delivery = self._delivery_events.get(client.label)
            if prev_delivery is not None:
                prev_delivery.wait(timeout=1.0)
            hooks = []
            token_hooks = external_service.begin_delivery_capture(hooks)
            delivery_event = None
            try:
                if request.get("type") != "request":
                    response = protocol.envelope("invalid", "Expected one request frame after the handshake")
                else:
                    try:
                        response = self.handler(request, client)
                    except Exception as error:  # A service defect must still answer, never hang or print.
                        swallowed_errors.report("the CLI service failed a request", error, quiet=True)   # Tests fail on it.
                        response = protocol.envelope("unavailable", f"Internal CLI service error ({type(error).__name__})")
                if hooks:
                    delivery_event = threading.Event()
                    with self._lock:
                        self._delivery_events[client.label] = delivery_event
                delivered = self._respond(connection, response)
                if delivered:
                    for hook in hooks:
                        try:
                            hook()
                        except Exception:  # noqa: BLE001 - delivery hook failure never drops the sent response.
                            pass
            finally:
                if delivery_event is not None:
                    delivery_event.set()
                    with self._lock:
                        if self._delivery_events.get(client.label) is delivery_event:
                            self._delivery_events.pop(client.label, None)
                external_service.end_delivery_capture(token_hooks)
        except (protocol.FrameError, OSError):
            pass
        finally:
            with self._lock:
                self._connections.discard(connection)
                self._serving.discard(threading.current_thread())
            connection.close()
            self._slots.release()

    def _check_hello(self, hello, token, server_nonce):
        if hello.get("type") != "hello" or hello.get("cli_protocol") != protocol.CLI_PROTOCOL:
            return protocol.envelope("incompatible", protocol.CLI_MISMATCH), None
        if not protocol.valid_nonce(hello.get("client_nonce")):
            self._count("failed_authentication")
            return protocol.envelope("unavailable", protocol.AUTH_FAILED), None
        expected = protocol.client_proof(token, server_nonce, hello["client_nonce"])
        if not protocol.proof_matches(expected, hello.get("proof")):
            self._count("failed_authentication")
            return protocol.envelope("unavailable", protocol.AUTH_STALE), None
        if not protocol.valid_label(hello.get("client")):
            return protocol.envelope("invalid", protocol.BAD_LABEL), None
        # A connected app's name is reserved for it: the call must also prove that app's own key. A key proof for a
        # name Angelo no longer knows is an app the person disconnected.
        app = self.apps().get(hello["client"])
        supplied = hello.get("app_proof")
        if app is None and hello["client"] in self.reserved():   # Connected, its key unreadable: never keyless.
            return protocol.envelope("unavailable", protocol.KEY_MISSING), None
        if app is None and supplied is not None:
            return protocol.envelope("unavailable", protocol.DISCONNECTED), None
        if app is not None:
            expected = protocol.app_proof(app, server_nonce, hello["client_nonce"])
            if not protocol.proof_matches(expected, supplied):
                self._count("failed_authentication")
                return protocol.envelope("unavailable", protocol.KEY_MISMATCH), None
            theirs = hello.get("agent_protocol")   # An app's launcher of another build: say so, before any command.
            if theirs != external_build.AGENT_PROTOCOL:
                return protocol.envelope("incompatible", external_build.launcher_mismatch(
                    theirs if type(theirs) is int else None)), None
        return None, app

    def _respond(self, connection, response):
        oversized_sent = False
        try:
            frame = protocol.encode_frame({"type": "response", "envelope": response}, protocol.MAX_RESPONSE_BYTES)
        except protocol.FrameError:
            # Never truncate: report the call ID with an explicit error instead.
            oversized_sent = True
            call = response.get("call") if isinstance(response, dict) else None
            oversized = protocol.envelope("tool_failed", "The result exceeds the 8 MiB response limit; narrow the "
                                          "query (page or limit) and call again", call=call,
                                          toolset_version=response.get("toolset_version") if isinstance(response, dict) else None,
                                          document=response.get("document") if isinstance(response, dict) else None,
                                          conversation=response.get("conversation") if isinstance(response, dict) else None)
            frame = protocol.encode_frame({"type": "response", "envelope": oversized}, protocol.MAX_RESPONSE_BYTES)
        connection.settimeout(self.frame_timeout)
        connection.sendall(frame)
        return not oversized_sent
