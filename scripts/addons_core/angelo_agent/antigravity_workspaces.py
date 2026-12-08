# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each Antigravity launch's own workspace in a connection's home, and the home's settings that name every live launch.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". Split from ``antigravity_home`` (the home's layout and
safety checks). No bpy.

Every Antigravity process Angelo starts has its own launch id (``antigravity_cli.launch_id``, never shown to the model)
and its own workspace, ``workspaces/<launch>``, made new and verified empty before the CLI starts in it (maintainer
ruling, 2026-12-02). The CLI reads one ``settings.json`` per home, and launches of one home can overlap (a status check
while a session runs, two chats on one connection, two Angelo processes), so the settings trust every live launch's
workspace and no other, and allow Angelo's server (``antigravity_cli.SERVER``) only while one is live. A launch is live
while its ``Lease`` holds an OS lock on ``launches/<launch>.lock``. A lease ends with its process (``Lease.release``,
the connection's end); a launch whose lock nobody holds (its Angelo ended without releasing it) is pruned when the
home's next launch opens.
"""

import os
import re
import threading
import time
from contextlib import contextmanager

from .antigravity_home import Unsafe, _lock, _remove, _safe, _staged_write

NAME = re.compile(r"angelo[0-9a-f]{12}\Z")   # ``antigravity_cli.launch_id``'s shape: nothing else is a launch.
LOCK_SECONDS = 5.0   # The longest a launch or a release waits for the home's settings (r38: never the UI's wait).
FOLDERS = ((".config",), (".local",), (".local", "share"), (".local", "state"), (".cache",),
           ("AppData",), ("AppData", "Roaming"), ("AppData", "Local"))   # ``antigravity_cli.environment``'s.


class Lease:
    """One live launch of a home: its launch id and workspace, live until ``release``."""

    def __init__(self, home, launch, handle, workspace):
        self.home, self.launch, self.workspace = home, launch, workspace
        self._handle, self._released = handle, threading.Lock()
        self.done = threading.Event()   # Set once the release has run (or given up).

    def release(self):
        """The launch ended: its lock, workspace and lines in the settings go. Once; never raises and never waits: a
        process's end can run on Angelo's UI thread (r38 SHOULD 2), so the work runs on its own thread, waiting at
        most ``LOCK_SECONDS`` for the home's settings. Past that its lock is still let go, so the home's next launch
        prunes it (``live``). A launch of this process that opens meanwhile sees it live until then: never a race."""
        if not self._released.acquire(blocking=False):
            return
        try:
            threading.Thread(target=self._release, daemon=True, name="AngeloAntigravityLease").start()
        except RuntimeError:   # No thread left: bounded here instead.
            self._release()

    def _release(self):
        handle, self._handle = self._handle, None
        try:   # Nothing made here: a home retired meanwhile stays gone (its folders are never made again).
            with _settings_lock(self.home, create=False):
                _unhold(handle)
                handle = None
                _unlink(self.home / "launches" / (self.launch + ".lock"))
                _remove(self.workspace)
                _write_settings(self.home, create=False)
        except TimeoutError:
            print("Angelo: a Gemini launch's cleanup waited too long; the next launch finishes it")
        except Exception:   # noqa: BLE001 - the home is gone or unsafe: nothing of it is written.
            pass
        finally:
            if handle is not None:   # The lock is let go whatever happened: the launch is dead to every check.
                _unhold(handle)
            self.done.set()


def open_launch(home_path, launch):
    """A new launch of the home with the id ``launch``: its lock held, its workspace new and empty, and the settings rewritten
    for every live launch; returns its ``Lease``. A name already present in the home is refused (``Unsafe``)."""
    if not NAME.match(launch):
        raise ValueError("not a launch id")
    home_path = _safe(home_path)
    with _settings_lock(home_path):
        launches, workspaces = home_path / "launches", _safe(home_path / "workspaces", create=True)
        lock = launches / (launch + ".lock")
        if os.path.lexists(workspaces / launch) or os.path.lexists(lock):
            raise Unsafe("a launch id is in use already: " + launch)
        handle = _hold(lock)
        try:
            workspace = _safe(workspaces / launch, create=True)
            if os.listdir(workspace):
                raise Unsafe("a new launch workspace is not empty")
            _safe(_safe(home_path / ".gemini", create=True) / "antigravity-cli", create=True)
            for parts in FOLDERS:
                path = home_path
                for part in parts:
                    path = _safe(path / part, create=True)
            _write_settings(home_path)
        except BaseException:
            _unhold(handle)
            _unlink(lock)
            _remove(workspaces / launch)
            raise
    return Lease(home_path, launch, handle, workspace)


def live(home_path):
    """``[(workspace, launch id)]`` of the home's live launches, sorted by name; every dead one is pruned on the way."""
    workspaces, launches, found = home_path / "workspaces", home_path / "launches", []
    try:
        names = sorted(os.listdir(workspaces))
    except FileNotFoundError:
        return found
    for name in names:
        lock = launches / (name + ".lock")
        if NAME.match(name) and _held(lock):
            found.append((workspaces / name, name))
        else:   # A launch that ended without releasing, or something that was never one.
            _remove(workspaces / name)
            _unlink(lock)
    return found


def _write_settings(home_path, create=True):
    import json
    from . import antigravity_cli
    target = _safe(_safe(home_path / ".gemini", create=create) / "antigravity-cli", create=create) / "settings.json"
    if os.path.lexists(target) and (os.path.islink(target) or not os.path.isfile(target)):
        raise Unsafe("not a plain file: settings.json")
    data = json.dumps(antigravity_cli.settings(live(home_path)), ensure_ascii=False, indent=2) + "\n"
    _staged_write(target, data.encode("utf-8"))


@contextmanager
def _settings_lock(home_path, create=True):
    """This process's and every Angelo process's lock on the home's settings (``launches/settings.lock``, an empty
    file only locked), waiting at most ``LOCK_SECONDS`` in all, never blocking without bound: ``TimeoutError``."""
    from . import owned_paths
    deadline = time.monotonic() + LOCK_SECONDS
    local = _lock(home_path)
    if not local.acquire(timeout=LOCK_SECONDS):
        raise TimeoutError("the home's settings are busy in this Angelo")
    try:
        folder = _safe(home_path / "launches", create=create)
        owned_paths.require_writable(folder / "settings.lock")
        with open(folder / "settings.lock", "a+b" if create else "r+b") as handle:
            while not _try_lock(handle.fileno()):
                if time.monotonic() >= deadline:
                    raise TimeoutError("the home's settings are busy in another Angelo")
                time.sleep(0.02)
            try:
                yield
            finally:
                _unlock(handle.fileno())
    finally:
        local.release()


def _hold(path):
    """A new lock file at ``path``, created exclusively and locked by this launch: the open handle."""
    from . import owned_paths
    owned_paths.require_writable(path)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    if not _try_lock(descriptor):
        os.close(descriptor)
        raise Unsafe("a new launch's lock is held already")
    return descriptor


def _held(path):
    """Whether some live launch (any process, this one included) holds the lock at ``path``."""
    from . import owned_paths
    try:
        owned_paths.require_writable(path)   # A lock file of the home's own private launches folder.
        descriptor = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    except OSError:
        return False
    try:
        if _try_lock(descriptor):
            _unlock(descriptor)
            return False
        return True
    finally:
        os.close(descriptor)


def _try_lock(descriptor):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)   # Per open file: a second open here conflicts.
    except OSError:
        return False
    return True


def _unlock(descriptor):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    except OSError:
        pass


def _unhold(descriptor):
    _unlock(descriptor)
    try:
        os.close(descriptor)
    except OSError:
        pass


def _unlink(path):
    """A launch's own lock file (``launches/<launch id>.lock``) once nobody holds it."""
    from . import owned_paths
    try:
        owned_paths.require_writable(path)
        os.unlink(path)
    except OSError:
        pass
