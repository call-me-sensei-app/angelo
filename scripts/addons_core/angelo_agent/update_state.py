# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the update check remembers between launches (``updates.json`` in the agent state folder).

Non-secret and small. It holds the person's choices (automatic checks on or
off, "skip this version", "later", staying on or moving from their release line), the schedule (last attempt and success,
failure count), the highest feed sequence ever accepted (rollback guard), the
feed's ETag, failed installations of a downloaded update, and the **raw signed envelope** of the last good feed, so an offer
survives a restart while offline. The envelope is verified again every time it
is read (``update_check.cached_feed``): this file is never trusted as an
answer. Also records ``last_seen_version`` for "What's New" (``release_notes``).

A damaged file reads as defaults. Writes are atomic (``studio_state``).
Standard library only; no bpy.
"""

import errno
import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from . import owned_paths, shared_replace
from .studio_state import atomic_json

try:
    import fcntl
except ImportError:   # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:   # macOS, Linux
    msvcrt = None

STATE_FILE = "updates.json"
LOCK_FILE = ".updates.json.lock"
MAX_ENVELOPE_TEXT = 64 * 1024 + 1024
_LOCK_BUSY = {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, getattr(errno, "EDEADLK", -1),
              getattr(errno, "EDEADLOCK", -1)}
_PROCESS_LOCK = threading.RLock()
_HELD_LOCKS = threading.local()


class LockBusyError(OSError):
    """Another process kept the ``updates.json`` lock past the wait budget."""


class StateReadError(OSError):
    """An existing ``updates.json`` file could not be read authoritatively."""


@contextmanager
def state_lock(directory, timeout=5.0):
    """Cross-process + in-process re-entrant lock around read-modify-write of ``updates.json``."""
    key = os.path.normcase(os.path.abspath(str(directory)))
    with _PROCESS_LOCK:
        held = getattr(_HELD_LOCKS, "dirs", None)
        if held is None:
            held = set()
            _HELD_LOCKS.dirs = held
        if key in held:
            yield
            return
        if fcntl is None and msvcrt is None:
            raise LockBusyError("No OS file-locking backend available for updates.json")
        path = Path(directory) / LOCK_FILE
        owned_paths.require_writable(path)   # Confinement refusal must fail closed, never proceed unlocked.
        held.add(key)
        handle, locked = None, False
        try:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                handle = open(path, "a+b")
            except OSError as error:
                raise LockBusyError("Could not open updates.json lock: %s" % error) from error
            deadline = time.monotonic() + timeout
            while True:
                try:
                    if fcntl is not None:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    else:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError as error:
                    if error.errno not in _LOCK_BUSY:
                        raise LockBusyError("Could not lock updates.json: %s" % error) from error
                    if time.monotonic() >= deadline:
                        raise LockBusyError("updates.json lock held by another process") from None
                    time.sleep(0.01)
            yield
        finally:
            if handle is not None:
                try:
                    if locked and fcntl is None and msvcrt is not None:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                try:
                    handle.close()
                except OSError:
                    pass
            held.discard(key)


@dataclass
class UpdateState:
    automatic: bool = True            # The person's "Check for updates automatically".
    last_attempt: float = 0.0         # Epoch seconds of the last try, successful or not.
    last_success: float = 0.0
    failures: int = 0                 # Consecutive failed attempts (resets on success).
    last_sequence: int = 0            # Highest feed sequence accepted: older feeds are refused.
    etag: str = ""
    envelope: str = ""                # Raw text of the last good signed feed.
    skipped_version: str = ""         # "Skip this version".
    snoozed_version: str = ""         # "Later" hides the notice for this version until...
    snoozed_until: float = 0.0
    skipped_line: str = ""            # A newer release line the person chose to stay off ("Stay on Angelo 1.0").
    skipped_recommended: bool = False # ... while it was recommended: only then does a recommendation stay quiet too.
    accepted_line: str = ""           # A newer release line the person chose to move to (its update installs itself).
    told_line: str = ""               # What the card last told about a newer line (``update_ui``): news beats a pause.
    last_seen_version: str = ""       # The version whose What's New the person has been shown.
    install_failed_version: str = ""  # The last version whose installation failed (update_restart) ...
    install_failures: int = 0         # ... and how often in a row: at INSTALL_ATTEMPTS it is offered as a download.
    install_receipt_id: str = ""      # Pending unlinked result.txt receipt IDs (dedup across unlink OSError).
    decision_revision: int = 0        # Monotonic counter incremented on every explicit Skip/Stay/Later/Accept.

    def skipped(self, version, critical):
        """The person chose "Skip this version" (a critical release can't be skipped)."""
        return self.skipped_version == version and not critical

    def snoozed(self, version, now=None):
        """The person chose "Later" and the pause has not ended."""
        now = time.time() if now is None else now
        return self.snoozed_version == version and now < self.snoozed_until


def _typed(name, value, default):
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, int):
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default
    if isinstance(default, float):
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else default
    if isinstance(default, str):
        return value if isinstance(value, str) and len(value) <= MAX_ENVELOPE_TEXT else default
    return default


def _from_document(document):
    document = document if isinstance(document, dict) else {}
    defaults = UpdateState()
    return UpdateState(**{f.name: _typed(f.name, document.get(f.name), getattr(defaults, f.name)) for f in fields(defaults)})


def load_strict(directory):
    """Authoritative state read: missing file returns defaults, but an I/O error or unreadable/corrupt existing
    ``updates.json`` raises ``StateReadError`` so callers refuse authorization and defer state writes."""
    path = Path(directory) / STATE_FILE
    try:
        if path.stat().st_size > 1024 * 1024:
            raise StateReadError("updates.json exceeds size limit")
        raw = shared_replace.read_bytes(path)
    except FileNotFoundError:
        return UpdateState()
    except OSError as error:
        raise StateReadError(str(error)) from error
    try:
        document = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as error:
        raise StateReadError(str(error)) from error
    if not isinstance(document, dict):
        raise StateReadError("updates.json root is not an object")
    return _from_document(document)


def load(directory):
    """The saved state of a state folder; every damaged or mistyped field falls back to its default."""
    try:
        return load_strict(directory)
    except StateReadError:
        return UpdateState()


def save(directory, state):
    """Persist ``state``; returns False when the folder can't be written (the in-memory state still applies)."""
    try:
        atomic_json(Path(directory) / STATE_FILE, asdict(state))
    except OSError:
        return False
    return True
