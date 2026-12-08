# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS: what a Fab browser start costs after an agent script. Google Chrome's full signature check (every file of a
~1 GB bundle hashed: about 3.7 s) is reused while the bundle is unchanged, and run ahead in the background after each
script, so a start rarely waits.

A bundle is unchanged while its ``bundle_snapshot`` is equal: every entry's type and mode, device, inode, size,
modification and change times (and a link's target), read with ``lstat``, never following a link. A write changes the
change time, which no program but the kernel sets (setting it back takes root and a clock change), and a replaced
file has another inode, so an equal snapshot means no file was written, added, removed, moved or replaced, provided
every time it holds had left its volume's clock step when it was taken (``settled``: a write inside the step of a
file's last stamp carries the same times; change_clock, doc/angelo/checkpoint_policy.rst). APFS stamps fine-grained
times, so there that costs no clock read. A snapshot taken before its times settled vouches for nothing. A walk
costs about 20 ms for Chrome's 1,346 entries.

A verdict is kept only when the snapshot is the same before and after the full check, and only for a Chrome whose
signature asks for the hardened runtime with library validation. After a start that used a kept verdict, the running
leader must show both too (``fab_browser_signature.running_signed(..., hardened=True)``): a framework swapped in place
can't load into it. Without library validation the full check runs at every start (break-it closing pass, part 2:
the maintainer's choice (b)+(c)).

The background check runs after each agent script (``after_scripts``, around BlenderExecutor's script run), in
Angelo's own windowed process only (never a worker or headless Blender), and only when the bundle changed since the
kept verdict. Before the first script none is needed: C's ``may_run`` admits Chrome then, with no signature check.
"""
import os
import stat
import sys
import threading

from . import fab_browser_signature as signature

LIBRARY_VALIDATION = 0x2000   # CS_REQUIRE_LV: only Apple's or the same team's code loads.
RUNTIME = 0x10000   # CS_RUNTIME: the hardened runtime.
HARDENED = LIBRARY_VALIDATION | RUNTIME
_lock = threading.Lock()   # The kept verdict and the background thread.
_checking = threading.Lock()   # One full check at a time; a start waits for the background one, never repeats it.
_verdict = None   # {'program', 'snapshot', 'version'} of the last full check that passed on an unchanged bundle.
_background = None
_start = threading.local()   # Whether this thread's last admission used the kept verdict (``used_kept``).


def _stop_walk(error):
    raise error


def _facts(path, info):
    link = os.readlink(path) if stat.S_ISLNK(info.st_mode) else ''
    return (info.st_mode, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, link)


def bundle_snapshot(app, *, settled=False):
    """Every entry of the application folder ``app`` (itself included) with its ``lstat`` facts, sorted; None when
    it isn't a folder or can't be read whole. Never follows a link. With ``settled``, also None unless every entry's
    times have left their volume's clock step (``change_clock.settled``), so that every later write shows."""
    try:
        root = os.fspath(app)
        info = os.lstat(root)
        if not stat.S_ISDIR(info.st_mode):
            return None
        stats = [info]
        entries = [('',) + _facts(root, info)]
        for folder, folders, files in os.walk(root, followlinks=False, onerror=_stop_walk):
            for name in folders + files:
                path = os.path.join(folder, name)
                stats.append(os.lstat(path))
                entries.append((os.path.relpath(path, root),) + _facts(path, stats[-1]))
        if settled:
            from . import change_clock
            if not all(change_clock.settled(item) for item in stats):
                return None
        return tuple(sorted(entries))
    except (OSError, TypeError, ValueError):
        return None


def _kept(program, snapshot):
    with _lock:
        verdict = _verdict
    if verdict is not None and snapshot is not None and verdict['program'] == program and \
            verdict['snapshot'] == snapshot:
        return verdict
    return None


def _full_check(program, app, before):
    """The full static check now. It admits only a bundle unchanged from just before the check to just after it (a
    bundle that changed meanwhile is not the one checked: refused, review MUST 5), and keeps its verdict when it
    passed on a hardened bundle that was settled before it (``before``, None otherwise)."""
    global _verdict
    unchanged = before if before is not None else bundle_snapshot(app)
    passed, version, flags = signature._static_facts(app, signature.REQUIREMENT)
    after = bundle_snapshot(app)
    if unchanged is None or after != unchanged:
        return False, version
    if passed and before is not None and (flags or 0) & HARDENED == HARDENED:
        with _lock:
            _verdict = {'program': program, 'snapshot': after, 'version': version}
    return passed, version


def google_signed(program):
    """``fab_browser_signature.google_signed`` with the kept verdict: True when the Chrome holding ``program`` is
    unchanged since a full check passed (its sealed version still no older than the floor), or passes one now. Never
    raises."""
    _start.kept = False
    if sys.platform != 'darwin':
        return False
    app = signature.application(program)
    if app is None:
        return False
    try:
        before = bundle_snapshot(app)
        verdict = _kept(program, before)
        if verdict is None:
            with _checking:   # A background check finishes first; its verdict is used for the bundle as it is NOW.
                before = bundle_snapshot(app)   # Taken after the wait: the state the check ran on may be gone.
                verdict = _kept(program, before)
                if verdict is None:
                    passed, version = _full_check(program, app, bundle_snapshot(app, settled=True))
                    return passed and signature._above_floor(version)
        _start.kept = True
        return signature._above_floor(verdict['version'])
    except Exception:   # noqa: BLE001 - an admission never raises: refused instead.
        return False


def used_kept():
    """Whether this thread's last ``google_signed`` admitted by the kept verdict (the running leader must then show
    the hardened runtime with library validation)."""
    return bool(getattr(_start, 'kept', False))


def forget():
    """Drop the kept verdict (a running leader without library validation after a kept admission)."""
    global _verdict
    with _lock:
        _verdict = None


def _windowed():
    from . import parallel_access, product_env
    return product_env.get('HEADLESS') != '1' and not parallel_access.in_worker()


def _ahead():
    try:
        from .fab_browser_process import MACOS_CHROME
        app = signature.application(MACOS_CHROME)
        if app is None or not os.path.isfile(MACOS_CHROME):
            return
        before = bundle_snapshot(app, settled=True)
        if before is None or _kept(MACOS_CHROME, before) is not None:
            return
        with _checking:
            if _kept(MACOS_CHROME, before) is None:
                _full_check(MACOS_CHROME, app, before)
    except Exception:   # noqa: BLE001 - ahead of time only: a start checks for itself.
        pass


def check_ahead():
    """Start the full check in the background (one at a time) when the installed Chrome changed since the kept
    verdict. macOS, Angelo's windowed process only; returns the thread, or None."""
    global _background
    if sys.platform != 'darwin':
        return None
    try:
        if not _windowed():
            return None
    except Exception:   # noqa: BLE001
        return None
    with _lock:
        if _background is not None and _background.is_alive():
            return None
        _background = threading.Thread(target=_ahead, name='angelo-fab-chrome-check', daemon=True)
        _background.start()
        return _background


class after_scripts:
    """``with ..., fab_browser_verdict.after_scripts(), agent_script():`` (BlenderExecutor): once the script's region
    has ended, Chrome's full check runs ahead in the background if the script (or anything) changed the bundle."""

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        try:
            check_ahead()
        except Exception:   # noqa: BLE001 - never the script's result.
            pass
        return False
