# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One pack's setup at a time, for the whole app: its models (motion_install.Installer), then its engine's private
runtime (motion_runtime.install), on one worker thread (doc/angelo/ai_motion.rst, "Where to find it"; 2.2.0 break-it
S5).

The card starts it (``begin``) and, closed and reopened, adopts the one already running (``current``) instead of
offering a second download onto the same files. A lock file in the motion folder (``<pack>.setup.lock``, taken with
exclusive create, holding the process id) keeps a second Angelo window from racing it too; a lock whose process is
gone is taken over. ``state``: {"phase": downloading|python|packages|unpacking|kimodo|verifying|done|failed|cancelled,
"done", "total" (bytes downloading, packages fetched otherwise), "file_done"/"file_total" (bytes of the wheel
downloading now), "file", "error"}.
"""

import os
import threading
from pathlib import Path

_setups = {}
_guard = threading.Lock()


class Busy(Exception):
    """Another Angelo process is setting this pack up."""


class Setup:
    def __init__(self, base, pack, engine, accepted):
        from . import motion_install
        self.base, self.pack, self.engine = Path(base), pack, engine
        self.installer = motion_install.Installer(base, pack, accepted)
        self.cancel = self.installer.cancel
        self.state = {"phase": "downloading", "done": 0, "total": 0, "file": "", "error": ""}
        self.lock = self.base / ("%s.setup.lock" % pack)
        self.thread = None

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        _take_lock(self.lock)
        try:
            self.installer.start()
            self.thread = threading.Thread(target=self._run, daemon=True, name="angelo-motion-setup")
            self.thread.start()
        except BaseException:   # Nothing started: the lock goes (another window must not read "downloading").
            _release_lock(self.lock)
            raise
        return self

    def stop(self):
        self.cancel.set()

    def _run(self):
        from . import motion_runtime
        try:
            while self.installer.thread.is_alive():
                self.state.update({k: self.installer.state.get(k, self.state.get(k)) for k in
                                   ("done", "total", "file")}, phase="downloading")
                self.installer.thread.join(0.25)
            models = self.installer.state
            if models["phase"] != "done":
                self.state.update(phase="cancelled" if models["phase"] == "cancelled" else "failed",
                                  error=models.get("error") or "io")
                return

            def progress(phase, done=0, total=0, file_done=0, file_total=0):
                self.state.update(phase=phase, done=done, total=total, file_done=file_done, file_total=file_total)
            if self.engine:
                motion_runtime.install(self.base, self.engine, progress=progress, cancel=self.cancel)
            self.state.update(phase="done", error="")
        except Exception as error:   # noqa: BLE001 - said on the card; the models stay installed.
            code = getattr(error, "code", "io")
            self.state.update(phase="cancelled" if code == "cancelled" else "failed", error=code)
        finally:
            _release_lock(self.lock)


def current(pack):
    """The setup of ``pack`` this process is running, or None."""
    with _guard:
        setup = _setups.get(pack)
        return setup if setup is not None and setup.running() else None


def latest(pack):
    """The most recent setup of ``pack`` in this process (running or finished), or None."""
    with _guard:
        return _setups.get(pack)


def begin(base, pack, engine, accepted):
    """The running setup of ``pack`` (adopted), else a new one started; raises ``Busy`` when another Angelo process
    holds the folder's lock, ``motion_install.InstallError`` when the download can't start."""
    from . import component_packs_spec, motion_install
    if component_packs_spec.offline_mode():
        raise motion_install.InstallError("offline", "Offline mode is active; downloads are disabled.")
    with _guard:
        setup = _setups.get(pack)
        if setup is not None and setup.running():
            return setup
        setup = _setups[pack] = Setup(base, pack, engine, accepted)
    return setup.start()


def stop_all():
    """Stop every running setup (add-on unregistered)."""
    with _guard:
        for setup in _setups.values():
            setup.stop()


def held_elsewhere(base, pack):
    """Whether another live Angelo process holds ``pack``'s setup lock in ``base`` (it is downloading there)."""
    path = Path(base) / ("%s.setup.lock" % pack)
    try:
        holder = int(path.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return False
    return bool(holder) and holder != os.getpid() and _alive(holder)


def _alive(pid):
    """Whether a process lives (engine_link_protocol's check: on Windows os.kill(pid, 0) would send it Ctrl+C)."""
    from .engine_link_protocol import process_alive
    return process_alive(pid)


def _take_lock(path):
    from . import owned_paths
    path = owned_paths.require_writable(path)   # The motion folder's lock (C vouches the folder).
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            return
        except FileExistsError:
            try:
                holder = int(path.read_text(encoding="utf-8").strip() or 0)
            except (OSError, ValueError):
                holder = 0
            if holder and holder != os.getpid() and _alive(holder):
                raise Busy(str(path.name)) from None
            path.unlink(missing_ok=True)   # A lock whose process is gone (a crash): taken over.
    raise Busy(str(path.name))


def _release_lock(path):
    from . import owned_paths
    try:
        path = owned_paths.require_writable(path)
        if path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            path.unlink()
    except OSError:
        pass
