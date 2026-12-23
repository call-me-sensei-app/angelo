# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On-demand downloads and local cache for heavy Human Base Meshes (CC0).

The four high-Multires assets of Blender's Human Base Meshes bundle (the
realistic bodies, planar head and realistic skull — ~41 MiB together) stay out
of the app installer and Git LFS. When a person picks one from the composer's
+ menu, Angelo downloads its pre-split ``.blend`` file from Angelo's mirror
(``downloads.angelo.studio/base-meshes/...``, exact size and SHA-256 pinned in
``human_base_meshes.json``) via ``update_download.fetch`` (resumable ``.part``
file, never visible at the target path until the SHA-256 matches) into a
version-independent user cache folder beside Blender's version folders:

    <Angelo's user folder>/base_meshes/<file>.blend

``ANGELO_BASE_MESHES_DIR`` overrides the cache folder; ``ANGELO_BASE_MESHES_URL``
overrides the mirror base URL (including loopback ``http://127.0.0.1`` for local
mirrors and tests). Angelo registers the cache folder at startup through
``fixed_folders`` before any agent script runs, so agent scripts cannot write
into it.

Standard library only; ``bpy`` is touched only in ``root()`` and UI redraw
notification. No user-facing text lives here: error codes match
``update_download.DownloadError`` and are formatted by ``chosen_tools``.
"""

import os
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from . import human_base_meshes, owned_paths, product_env, update_download

ALLOWED_HOSTS = frozenset({"downloads.angelo.studio"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

_lock = threading.Lock()
_tasks = {}            # canonical asset name -> _Task
_redraw_due = False    # Coalesces background progress redraw ticks on the main thread.


class _Task:
    __slots__ = ("name", "state", "cancel", "done", "thread")

    def __init__(self, name, total):
        self.name = name
        self.state = {"phase": "downloading", "done": 0, "total": int(total), "error": ""}
        self.cancel = threading.Event()
        self.done = threading.Event()
        self.thread = None


def root():
    """The optional base-mesh cache folder, or None when Blender reports no absolute user folder."""
    override, _ = product_env.lookup("BASE_MESHES_DIR")
    if override:
        return Path(os.path.normpath(os.path.expanduser(override)))
    try:
        import bpy
        user = bpy.utils.resource_path('USER')
    except Exception:   # noqa: BLE001 - outside Blender: no default folder.
        return None
    if not user or not os.path.isabs(user):
        return None
    return Path(os.path.normpath(os.path.join(os.path.dirname(os.path.normpath(user)), "base_meshes")))


def register():
    """Name the cache folder for C at startup, before any script region (via ``fixed_folders``)."""
    folder = root()
    if folder is None:
        return ""
    from . import fixed_folders
    return str(fixed_folders.register(folder))


def _safe_filename(asset):
    name = owned_paths.entry_name(asset.get("file", ""))
    if not name.endswith(".blend"):
        raise ValueError("Base mesh file name must end in .blend")
    return name


def _validate_pin(asset):
    size = asset.get("bytes")
    digest = asset.get("sha256")
    if not isinstance(size, int) or size <= 0:
        raise update_download.DownloadError("bad_url", "missing pinned size")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise update_download.DownloadError("bad_url", "missing pinned sha256")
    return size, digest


def url_for(asset):
    """The verified download URL for optional ``asset``, honouring ``ANGELO_BASE_MESHES_URL`` when set."""
    if not human_base_meshes.is_optional(asset):
        raise update_download.DownloadError("bad_url", "asset is bundled")
    filename = _safe_filename(asset)
    override, _ = product_env.lookup("BASE_MESHES_URL")
    if override:
        url = override.rstrip("/") + "/" + filename
        loopback_ok = True
    else:
        url = str(asset["download"]["url"])
        loopback_ok = False
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise update_download.DownloadError("bad_url", "unexpected url component")
    if parsed.scheme == "https" and host in ALLOWED_HOSTS:
        return url
    if loopback_ok and parsed.scheme in {"http", "https"} and host in LOOPBACK_HOSTS:
        return url
    raise update_download.DownloadError("bad_url", "disallowed download host")


def _folder(base=None):
    if base is not None:
        return Path(os.path.normpath(os.fspath(base)))
    registered = register()
    return Path(registered) if registered else None


def cached_path(asset, *, verify=False, base=None):
    """The verified local cache path for optional ``asset``, or None when absent or invalid."""
    if not human_base_meshes.is_optional(asset):
        return None
    folder = Path(os.path.normpath(os.fspath(base))) if base is not None else root()
    if folder is None:
        return None
    try:
        target = folder / _safe_filename(asset)
    except ValueError:
        return None
    try:
        if os.path.islink(target) or not target.is_file():
            return None
        if target.stat().st_size != asset["bytes"]:
            return None
    except OSError:
        return None
    if verify:
        try:
            size, digest = _validate_pin(asset)
        except update_download.DownloadError:
            return None
        if not update_download.verified(target, update_download.Expected("", digest, size)):
            return None
    return str(target)


def is_cached(asset, *, base=None):
    """Fast presence and size check for UI draws (full SHA-256 is verified on load and at download)."""
    return cached_path(asset, verify=False, base=base) is not None


def status(name, *, base=None):
    """Current availability of ``name``: {"phase", "done", "total", "error"}."""
    asset = human_base_meshes.find(name) if isinstance(name, str) else name
    if asset is None:
        return {"phase": "unknown", "done": 0, "total": 0, "error": "unknown"}
    total = int(asset.get("bytes") or 0)
    if human_base_meshes.is_bundled(asset):
        return {"phase": "bundled", "done": total, "total": total, "error": ""}
    if is_cached(asset, base=base):
        return {"phase": "ready", "done": total, "total": total, "error": ""}
    with _lock:
        task = _tasks.get(asset["name"])
        if task is not None:
            return dict(task.state)
    return {"phase": "remote", "done": 0, "total": total, "error": ""}


def start(name, *, base=None, fetch=update_download.fetch, on_change=None):
    """Begin downloading optional ``name`` in the background; deduplicates an in-flight download."""
    asset = human_base_meshes.find(name) if isinstance(name, str) else name
    if asset is None:
        raise ValueError("Unknown base mesh")
    if human_base_meshes.is_bundled(asset) or is_cached(asset, base=base):
        return status(asset, base=base)
    canonical = asset["name"]
    total = int(asset["bytes"])
    with _lock:
        existing = _tasks.get(canonical)
        if existing is not None and existing.state["phase"] == "downloading":
            return dict(existing.state)
        task = _Task(canonical, total)
        _tasks[canonical] = task

    def notify():
        if on_change is not None:
            try:
                on_change(canonical, dict(task.state))
            except Exception:   # noqa: BLE001 - listener errors never stop a download.
                pass
        _schedule_redraw()

    def worker():
        try:
            size, digest = _validate_pin(asset)
            url = url_for(asset)
            folder = _folder(base)
            if folder is None:
                raise update_download.DownloadError("io", "no writable cache folder")
            target = folder / _safe_filename(asset)

            def progress(have, _total=None):
                with _lock:
                    task.state["done"] = min(int(have), size)
                notify()

            fetch(update_download.Expected(url, digest, size), target,
                  progress=progress, cancel=task.cancel)
            with _lock:
                task.state.update(phase="ready", done=size, error="")
        except update_download.DownloadError as error:
            phase = "cancelled" if error.code == "cancelled" else "failed"
            with _lock:
                task.state.update(phase=phase, error=error.code)
        except (OSError, PermissionError, ValueError):
            with _lock:
                task.state.update(phase="failed", error="io")
        finally:
            task.done.set()
            notify()

    task.thread = threading.Thread(target=worker, daemon=True, name="angelo-base-mesh-download")
    task.thread.start()
    notify()
    return dict(task.state)


def cancel(name):
    """Cancel an in-flight download for ``name`` (keeps the partial file for later resume)."""
    asset = human_base_meshes.find(name) if isinstance(name, str) else name
    if asset is None:
        return False
    with _lock:
        task = _tasks.get(asset["name"])
    if task is None or task.state["phase"] != "downloading":
        return False
    task.cancel.set()
    return True


def wait(name, timeout=None, *, base=None):
    """Wait for an in-flight download of ``name`` to settle and return its final status."""
    asset = human_base_meshes.find(name) if isinstance(name, str) else name
    if asset is None:
        return status(name, base=base)
    with _lock:
        task = _tasks.get(asset["name"])
    if task is not None:
        task.done.wait(timeout=timeout)
    return status(asset, base=base)


def remove(name, *, base=None):
    """Delete the cached optional ``.blend`` file for ``name``. Returns bytes freed."""
    asset = human_base_meshes.find(name) if isinstance(name, str) else name
    if asset is None or human_base_meshes.is_bundled(asset):
        return 0
    cancel(asset)
    folder = _folder(base)
    if folder is None:
        return 0
    target = folder / _safe_filename(asset)
    freed = 0
    for path in (target, target.with_name(target.name + ".part"), target.with_name(target.name + ".part.json")):
        try:
            size = path.stat().st_size
            owned_paths.require_writable(path).unlink()
            freed += size
        except FileNotFoundError:
            pass
    with _lock:
        _tasks.pop(asset["name"], None)
    _schedule_redraw()
    return freed


def reset():
    """Cancel any in-flight downloads and clear in-memory task state (tests and add-on unregister)."""
    with _lock:
        tasks = list(_tasks.values())
        _tasks.clear()
    for task in tasks:
        task.cancel.set()


def _schedule_redraw():
    global _redraw_due
    if "bpy" not in sys.modules:
        return
    with _lock:
        if _redraw_due:
            return
        _redraw_due = True
    try:
        import bpy
        bpy.app.timers.register(_pump_redraw, first_interval=0.1)
    except Exception:   # noqa: BLE001 - background/headless without timers.
        with _lock:
            _redraw_due = False


def _pump_redraw():
    global _redraw_due
    with _lock:
        _redraw_due = False
    try:
        import bpy
        from . import ui
        controllers = getattr(ui, "_controllers", None)
        if isinstance(controllers, dict):
            for controller in list(controllers.values()):
                controller.version += 1
        from . import live_windows
        for _win, area in live_windows.window_areas(getattr(bpy.context, "window_manager", None)):
            if area.type == 'CONSOLE':
                area.tag_redraw()
    except Exception:   # noqa: BLE001 - UI may be shutting down.
        pass
    return None
