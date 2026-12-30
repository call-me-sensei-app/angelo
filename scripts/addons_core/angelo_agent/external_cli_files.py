# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The local CLI listener's files, folders and liveness probes (``external_cli``): its private runtime folder, the
endpoint record it publishes, and whether a recorded process or socket is still there. No bpy, no drawing; a failure
is ``TransportUnavailable``, whose English reason becomes the listener's refusal for the app's model and the CLI.
Split from ``external_cli`` (500-line rule), which re-exports every name here.
"""

import json
import os
import socket
import sys
import threading
from pathlib import Path

from . import external_cli_protocol as protocol
from . import owned_paths, product_env, windows_private
from .display_text import Text, console_detail, os_reason
from .ui_text import n_

ABSOLUTE = n_("{variable} must be an absolute path")
NO_PRIVATE_FOLDER = n_("Cannot create the private directory {path}. {reason}")
UNSAFE_FOLDER = n_("Refusing an unsafe private directory: {reason}")

RUNTIME_NAME = "angelo"


class TransportUnavailable(RuntimeError):
    """A human-readable reason local CLI access cannot listen; ``holder`` is ``(version, pid)`` of another Angelo
    build that has it (``external_build``), for the panel to name."""

    def __init__(self, message, holder=None):
        super().__init__(message)
        self.holder = holder


def default_runtime_directory(environ=None, platform=None, uid=None):
    """``$XDG_RUNTIME_DIR/angelo``; macOS uses a short per-user ``$TMPDIR`` path."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    # Only the Unix socket asks (LocalCliServer.start's Windows branch goes to the named pipe first); Windows has no
    # geteuid, so a call there names no user rather than raising.
    uid = os.geteuid() if uid is None and hasattr(os, "geteuid") else uid
    override, variable = product_env.lookup("CLI_RUNTIME_DIR", environ)
    if override:
        path = Path(override)
        if not path.is_absolute():
            raise TransportUnavailable(Text(ABSOLUTE, variable=variable))
        return path
    if platform == "darwin":
        base = environ.get("TMPDIR") or "/tmp"
        return Path(base) / f"{RUNTIME_NAME}-{uid}"
    runtime = environ.get("XDG_RUNTIME_DIR")
    if runtime and Path(runtime).is_absolute():
        return Path(runtime) / RUNTIME_NAME
    return Path("/tmp") / f"{RUNTIME_NAME}-{uid}"


def create_private_directory(path):
    """``path`` as a private directory (made 0700; on Windows, given this user's protected access list,
    ``windows_private``); one that already exists must already be private."""
    path = Path(path)
    try:
        os.mkdir(owned_paths.require_writable(path), 0o700)
        if windows_private.WINDOWS:
            windows_private.make_private(path)
    except FileExistsError:
        pass
    except OSError as error:
        raise TransportUnavailable(Text(NO_PRIVATE_FOLDER, path=str(path), reason=os_reason(error))) from error
    try:
        return protocol.check_private_directory(path)
    except (protocol.UnsafePath, FileNotFoundError) as error:
        raise TransportUnavailable(Text(UNSAFE_FOLDER, reason=console_detail(error))) from error


def write_endpoint(path, record):
    """Exclusive, owner-only and never through a link: O_EXCL|O_NOFOLLOW, 0600. On Windows, where 0600 only sets the
    read-only flag, the empty file gets this user's protected access list before the token is written, whatever its
    folder would pass on (break-it review 1, finding 5)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(owned_paths.require_writable(path), flags, 0o600)
    if windows_private.WINDOWS:
        try:
            windows_private.make_private(path, directory=False)
            if not windows_private.private(path):
                raise windows_private.NotPrivate(5, "The endpoint record is not private to this user")
        except OSError:
            os.close(descriptor)
            os.unlink(path)   # Empty: nothing of the token was written.
            raise
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(record, handle, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())


def process_liveness(pid):
    """Platform-aware ``'alive'|'dead'|'unknown'`` probe (never a signal-0 kill on Windows)."""
    from .engine_link_protocol import process_liveness as liveness
    return liveness(pid)


def process_alive(pid):
    """Whether ``pid`` runs: the engine link's platform-aware check (never a signal-0 kill, which on Windows sends
    Ctrl+C to that console process group and answers nothing; audit 2026-11-14 F1)."""
    from .engine_link_protocol import process_alive as alive
    return alive(pid)


def daemon_endpoint_state(path):
    """Return ``'absent'`` only when ``path`` is proved missing; ``'present'`` or ``'blocked'`` otherwise."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except OSError:
        return "blocked"
    return "present"


def endpoint_matches_dead(path, expected_instance=None, *, liveness=None):
    """True only when ``path`` is proved absent, or names ``expected_instance`` with a proved-dead external PID."""
    state = daemon_endpoint_state(path)
    if state == "absent":
        return True
    if state != "present":
        return False
    try:
        record = protocol.read_endpoint(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except (OSError, protocol.UnsafePath):
        return False
    if expected_instance is not None and record.get("instance") != expected_instance:
        return False
    pid = record.get("pid")
    probe = process_liveness if liveness is None else liveness
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and pid != os.getpid() and probe(pid) == "dead"


_TRACKED_LOCK = threading.Lock()
_TRACKED_DAEMON_PIDS = {}


def _state_key(state_directory):
    return os.path.normcase(os.path.abspath(str(state_directory)))


def track_daemon_pid(state_directory, pid):
    """Remember a daemon PID for ``state_directory`` across restart attempts until proven dead."""
    if not state_directory or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid == os.getpid():
        return
    key = _state_key(state_directory)
    with _TRACKED_LOCK:
        _TRACKED_DAEMON_PIDS.setdefault(key, set()).add(pid)


def live_tracked_pids(state_directory, *, liveness=None):
    """Prune only individually proven-dead PIDs under lock, preserving any concurrently registered PIDs."""
    if not state_directory:
        return set()
    key = _state_key(state_directory)
    with _TRACKED_LOCK:
        snapshot = tuple(_TRACKED_DAEMON_PIDS.get(key, ()))
    if not snapshot:
        return set()
    probe = process_liveness if liveness is None else liveness
    dead = {pid for pid in snapshot if probe(pid) == "dead"}
    with _TRACKED_LOCK:
        current = _TRACKED_DAEMON_PIDS.get(key)
        if not current:
            return set()
        if dead:
            current.difference_update(dead)
            if not current:
                _TRACKED_DAEMON_PIDS.pop(key, None)
                return set()
        return set(current)


def wait_tracked_pids(state_directory, deadline, *, liveness=None):
    """Wait until ``deadline`` for all tracked daemon PIDs of ``state_directory`` to be proven dead."""
    import time
    while time.monotonic() < deadline and live_tracked_pids(state_directory, liveness=liveness):
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
    return not live_tracked_pids(state_directory, liveness=liveness)


def socket_accepts(path, timeout=0.2):
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(timeout)
    try:
        probe.connect(str(path))
        return True
    except OSError:
        return False
    finally:
        probe.close()
