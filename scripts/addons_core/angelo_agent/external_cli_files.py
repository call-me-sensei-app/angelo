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


def process_alive(pid):
    """Whether ``pid`` runs: the engine link's platform-aware check (never a signal-0 kill, which on Windows sends
    Ctrl+C to that console process group and answers nothing; audit 2026-11-14 F1)."""
    from .engine_link_protocol import process_alive as alive
    return alive(pid)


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
