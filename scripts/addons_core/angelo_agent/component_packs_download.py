# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Resumable, SHA-256-verified, transactional installer for on-demand component packs (v3.3.0)."""

import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import zipfile

from . import (
    component_packs_archive as arc,
    component_packs_spec as spec,
    owned_paths,
    shared_replace,
    update_download,
    update_feed,
)

_lock = threading.Lock()
_tasks = {}  # (kind, canonical_id) -> _Task
_bulk_semaphore = threading.Semaphore(3)
_redraw_due = False
_last_redraw = 0.0
REDRAW_MIN_INTERVAL = 0.1


class _Task:
    __slots__ = ("key", "state", "cancel", "done", "thread")

    def __init__(self, key, total):
        self.key = key
        self.state = {
            "phase": "downloading", "done": 0, "total": int(total),
            "error_code": "", "error": "", "retryable": False, "next_action": "",
        }
        self.cancel = threading.Event()
        self.done = threading.Event()
        self.thread = None


def register():
    """Register all effective component cache roots with ``fixed_folders`` before any script region."""
    roots = spec.all_effective_roots()
    if not roots:
        return ""
    from . import fixed_folders
    primary = ""
    for folder in roots:
        registered = str(fixed_folders.register(folder))
        if not primary:
            primary = registered
    return primary


def _folder(base=None, environ=None):
    if base is not None:
        return Path(os.path.normpath(os.fspath(base)))
    if environ is not None:
        return spec.root(environ)
    registered = register()
    return Path(registered) if registered else spec.root()


def _receipt_path(folder, kind, canonical_id):
    return folder / ".installed" / f"{kind}_{canonical_id}.json"


def _resolve_entry(kind, pack_id, manifest, platform_key=None, environ=None):
    data = manifest if manifest is not None else spec.load_local_manifest(environ=environ)
    cid = spec.canonical_pack_id(kind, pack_id, manifest=data, platform_key=platform_key)
    if kind == "locales":
        return cid, (data.get("locales") or {}).get(cid), data
    if kind == "gpu":
        pkey = platform_key or update_feed.platform_key()
        return cid, ((data.get("gpu") or {}).get(pkey) or {}).get(cid), data
    return cid, None, data


def _target_root_for(kind, folder, *, base_explicit=False, environ=None, series=None):
    effective_base = folder if base_explicit else None
    if kind == "locales":
        return spec.locales_dir(base=effective_base, environ=environ) or (folder / "locales")
    return spec.cycles_lib_dir(base=effective_base, environ=environ, series=series) or (
        folder / "cycles" / str(series or spec.current_blender_series()) / "lib"
    )


def _install_pack_impl(kind, pack_id, entry, *, base=None, environ=None, fetch=update_download.fetch,
                       cancel=None, progress=None, local_archive=None, manifest_version="",
                       manifest_series=""):
    cid = spec.canonical_pack_id(kind, pack_id)
    if local_archive is None and spec.offline_mode(environ=environ):
        raise update_download.DownloadError("offline", "Offline mode is active")
    folder = _folder(base=base, environ=environ)
    if folder is None:
        raise update_download.DownloadError("io", "No writable components folder")
    validated = spec.validate_pack_entry(entry, kind=kind)
    series = manifest_series or spec.current_blender_series()

    staging_root = folder / ".staging"
    owned_paths.require_writable(staging_root)
    staging_root.mkdir(parents=True, exist_ok=True)
    run_id = f"{os.getpid()}_{threading.get_ident()}_{time.monotonic_ns()}"
    archive_path = staging_root / f"{kind}_{cid}_{run_id}.zip"
    extract_dir = staging_root / f"ext_{kind}_{cid}_{run_id}"
    backup_dir = staging_root / f"bak_{kind}_{cid}_{run_id}"
    try:
        if local_archive is not None:
            src_arc = Path(local_archive)
            if not src_arc.is_file():
                raise update_download.DownloadError("io", f"Offline archive not found: {src_arc}")
            expected = update_download.Expected("https://offline.local/" + src_arc.name,
                                                validated["sha256"], validated["size"])
            if not update_download.verified(src_arc, expected):
                raise update_download.DownloadError("digest", "Offline archive SHA-256 or size mismatch")
            shutil.copy2(src_arc, archive_path)
            if progress is not None:
                progress(validated["size"], validated["size"])
        else:
            try:
                url = spec.resolve_pack_url(validated, environ=environ)
            except ValueError as exc:
                raise update_download.DownloadError("bad_url", str(exc)) from exc
            reserve = max(int(validated["size"]) * 2, 64 * 1024 * 1024)
            fetch_kwargs = {"progress": progress, "cancel": cancel, "reserve": reserve}
            if fetch is update_download.fetch:
                fetch_kwargs["stream"] = arc.no_redirect_stream
            fetch(update_download.Expected(url, validated["sha256"], validated["size"]),
                  archive_path, **fetch_kwargs)

        if cancel is not None and cancel.is_set():
            raise update_download.DownloadError("cancelled", "cancelled")
        extract_dir.mkdir(parents=True, exist_ok=True)
        backup_dir.mkdir(parents=True, exist_ok=True)
        members = arc.extract_zip_verified(archive_path, extract_dir, kind, cancel=cancel)

        target_root = _target_root_for(kind, folder, base_explicit=(base is not None),
                                       environ=environ, series=series)
        owned_paths.require_writable(target_root)
        target_root.mkdir(parents=True, exist_ok=True)
        installed_files = arc.swap_files_transactional(extract_dir, target_root, backup_dir, members)

        receipt_file = _receipt_path(folder, kind, cid)
        receipt_file.parent.mkdir(parents=True, exist_ok=True)
        owned_paths.require_writable(receipt_file)
        receipt_tmp = receipt_file.with_name(f"{receipt_file.name}.{run_id}.tmp")
        receipt_tmp.write_text(json.dumps({
            "kind": kind, "pack_id": cid, "version": manifest_version, "blender_series": series,
            "sha256": validated["sha256"], "size": validated["size"],
            "files": sorted(installed_files), "installed_at": int(time.time()),
        }, indent=2), encoding="utf-8")
        shared_replace.replace(receipt_tmp, receipt_file)
        spec.invalidate_caches()
        return {"kind": kind, "pack_id": cid, "files": installed_files, "target": str(target_root)}
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
        shutil.rmtree(backup_dir, ignore_errors=True)
        try:
            if archive_path.is_file():
                archive_path.unlink()
        except OSError:
            pass


def install_pack(kind, pack_id, entry, *, base=None, environ=None, fetch=update_download.fetch,
                 cancel=None, progress=None, local_archive=None, manifest_version="",
                 manifest_series=""):
    """Install one pack synchronously (grant-guarded against agent scripts)."""
    return _install_pack_impl(
        kind, pack_id, entry, base=base, environ=environ, fetch=fetch,
        cancel=cancel, progress=progress, local_archive=local_archive,
        manifest_version=manifest_version, manifest_series=manifest_series,
    )


def status(kind, pack_id, *, manifest=None, base=None, bundled_dir=None, platform=None,
           platform_key=None, environ=None):
    """Return structured status dict for ``(kind, pack_id)``."""
    try:
        cid, entry, data = _resolve_entry(kind, pack_id, manifest, platform_key=platform_key, environ=environ)
    except ValueError as exc:
        return {"phase": "unknown", "pack_id": str(pack_id), "done": 0, "total": 0,
                "error_code": "invalid_id", "error": str(exc), "retryable": False, "next_action": ""}
    total = int(entry["size"]) if isinstance(entry, dict) and entry.get("size") else 0
    base_resp = {"pack_id": cid, "done": 0, "total": total, "error_code": "", "error": "",
                 "retryable": False, "next_action": ""}

    if kind == "locales":
        if cid == spec.BUNDLED_LOCALE:
            return dict(base_resp, phase="bundled", done=total)
        if spec.locale_installed(cid, bundled_dir=bundled_dir, base=base, environ=environ, manifest=data):
            return dict(base_resp, phase="ready", done=total)
    elif kind == "gpu":
        plat = sys.platform if platform is None else platform
        if plat == "darwin":
            return dict(base_resp, phase="bundled", done=total)
        if spec.gpu_pack_installed(cid, platform=plat, bundled_lib=bundled_dir, base=base,
                                   environ=environ, manifest=data, platform_key=platform_key):
            return dict(base_resp, phase="ready", done=total)

    with _lock:
        task = _tasks.get((kind, cid))
        if task is not None and task.state["phase"] in {"downloading", "failed"}:
            return dict(base_resp, **task.state)
    if entry is None:
        return dict(base_resp, phase="unavailable", error_code="unavailable", error="unavailable")
    if spec.offline_mode(environ=environ):
        return dict(base_resp, phase="remote", error_code="offline", error="Offline mode is active",
                    retryable=True, next_action=arc.error_next_action("offline"))
    return dict(base_resp, phase="remote")


def start(kind, pack_id, *, manifest=None, base=None, bundled_dir=None, platform=None,
          platform_key=None, environ=None, fetch=update_download.fetch,
          on_change=None, on_complete=None):
    """Start an async background download for ``(kind, pack_id)`` (resolves Blender paths on caller thread)."""
    if spec.offline_mode(environ=environ):
        raise update_download.DownloadError("offline", "Offline mode is active")
    cid, entry, data = _resolve_entry(kind, pack_id, manifest, platform_key=platform_key, environ=environ)
    current = status(
        kind, cid, manifest=data, base=base, bundled_dir=bundled_dir,
        platform=platform, platform_key=platform_key, environ=environ,
    )
    if current["phase"] in {"bundled", "ready"}:
        return current
    if entry is None:
        raise ValueError(f"No component pack manifest entry for {kind}:{cid}")
    resolved_folder = _folder(base=base, environ=environ)
    if resolved_folder is None:
        raise update_download.DownloadError("io", "No writable components folder")
    size = int(entry["size"])
    key = (kind, cid)
    with _lock:
        existing = _tasks.get(key)
        if existing is not None and existing.state["phase"] == "downloading":
            return dict(existing.state)
        task = _Task(key, size)
        _tasks[key] = task

    m_version = str(data.get("version") or "")
    m_series = str(data.get("blender_series") or spec.current_blender_series())

    def notify(force=False):
        if on_change is not None:
            try:
                on_change(kind, cid, dict(task.state))
            except Exception:  # noqa: BLE001
                pass
        _schedule_redraw(force=force)

    def worker():
        succeeded, acquired = False, False
        try:
            _bulk_semaphore.acquire()
            acquired = True
            if task.cancel.is_set():
                raise update_download.DownloadError("cancelled", "cancelled")

            def progress(have, _total=None):
                with _lock:
                    task.state["done"] = min(int(have), size)
                notify(force=False)

            _install_pack_impl(
                kind, cid, entry, base=resolved_folder, environ=environ,
                fetch=fetch, cancel=task.cancel, progress=progress,
                manifest_version=m_version, manifest_series=m_series,
            )
            with _lock:
                task.state.update(phase="ready", done=size, error_code="", error="",
                                  retryable=False, next_action="")
            succeeded = True
        except update_download.DownloadError as err:
            phase = "cancelled" if err.code == "cancelled" else "failed"
            with _lock:
                task.state.update(phase=phase, error_code=err.code, error=str(err),
                                  retryable=bool(err.transient), next_action=arc.error_next_action(err.code))
        except (zipfile.BadZipFile, OSError, PermissionError, ValueError, Exception) as exc:  # noqa: BLE001
            code = "protocol" if isinstance(exc, zipfile.BadZipFile) else "io"
            with _lock:
                task.state.update(phase="failed", error_code=code, error=str(exc)[:180],
                                  retryable=True, next_action=arc.error_next_action(code))
        finally:
            if acquired:
                _bulk_semaphore.release()
            task.done.set()
            notify(force=True)
            if succeeded and on_complete is not None:
                try:
                    on_complete(kind, cid)
                except Exception:  # noqa: BLE001
                    pass

    task.thread = threading.Thread(target=worker, daemon=True, name=f"angelo-pack-{kind}-{cid}")
    task.thread.start()
    notify(force=True)
    return dict(task.state)


def cancel(kind, pack_id, *, manifest=None, environ=None):
    try:
        cid = spec.canonical_pack_id(kind, pack_id, manifest=manifest)
    except ValueError:
        return False
    with _lock:
        task = _tasks.get((kind, cid))
    if task is None or task.state["phase"] != "downloading":
        return False
    task.cancel.set()
    return True


def wait(kind, pack_id, timeout=None, *, manifest=None, base=None, bundled_dir=None,
         platform=None, platform_key=None, environ=None):
    cid = spec.canonical_pack_id(kind, pack_id, manifest=manifest, platform_key=platform_key)
    with _lock:
        task = _tasks.get((kind, cid))
    if task is not None:
        task.done.wait(timeout=timeout)
    return status(
        kind, cid, manifest=manifest, base=base, bundled_dir=bundled_dir,
        platform=platform, platform_key=platform_key, environ=environ,
    )


def remove(kind, pack_id, *, base=None, environ=None, manifest=None):
    """Remove an installed optional pack strictly within its registered root; returns bytes freed."""
    cid = spec.canonical_pack_id(kind, pack_id, manifest=manifest)
    with _lock:
        task = _tasks.get((kind, cid))
    if task is not None:
        task.cancel.set()
        if task.thread is not None and task.thread.is_alive():
            task.thread.join(timeout=5.0)
    folder = _folder(base=base, environ=environ)
    if folder is None:
        return 0
    series = (manifest or {}).get("blender_series") if isinstance(manifest, dict) else None
    target_root = _target_root_for(kind, folder, base_explicit=(base is not None),
                                   environ=environ, series=series)
    receipt_file = _receipt_path(folder, kind, cid)
    freed, files = 0, []
    if receipt_file.is_file() and not receipt_file.is_symlink():
        try:
            files = list(json.loads(shared_replace.read_text(receipt_file)).get("files") or ())
        except (OSError, ValueError):
            files = []
    if not files and target_root.is_dir():
        files = ([f"{cid}/LC_MESSAGES/blender.mo", f"{cid}/LC_MESSAGES/angelo.mo"] if kind == "locales"
                 else [p.name for p in target_root.iterdir()
                       if p.is_file() and spec.classify_kernel_filename(p.name) == cid])
    for rel in files:
        safe = spec.safe_archive_member(rel, kind)
        if safe and arc.safe_within(target_root / safe, target_root):
            try:
                p = target_root / safe
                freed += p.stat().st_size
                owned_paths.require_writable(p).unlink()
                arc.prune_empty_parents(p, target_root)
            except OSError:
                pass
    if receipt_file.is_file() and arc.safe_within(receipt_file, folder):
        try:
            freed += receipt_file.stat().st_size
            owned_paths.require_writable(receipt_file).unlink()
        except OSError:
            pass
    staging = folder / ".staging"
    if staging.is_dir():
        for part in staging.glob(f"{kind}_{cid}*"):
            if part.is_file() and arc.safe_within(part, staging):
                try:
                    freed += part.stat().st_size
                    owned_paths.require_writable(part).unlink()
                except OSError:
                    pass
    with _lock:
        _tasks.pop((kind, cid), None)
    spec.invalidate_caches()
    _schedule_redraw(force=True)
    return freed


def install_cli_specs(specs, *, manifest=None, base=None, platform_key=None,
                      environ=None, fetch=update_download.fetch, offline_dir=None):
    data = manifest if manifest is not None else spec.load_local_manifest(environ=environ)
    pkey = platform_key or update_feed.platform_key()
    m_ver = str(data.get("version") or "")
    m_ser = str(data.get("blender_series") or spec.current_blender_series())
    results = []
    for item in specs:
        text = str(item or "").strip()
        if ":" not in text:
            raise ValueError(f"Expected <kind>:<pack_id>, got {text!r}")
        kind, selector = text.split(":", 1)
        kind, selector = kind.strip().lower(), selector.strip()
        if kind == "locales":
            targets = sorted((data.get("locales") or {}).keys()) if selector == "all" else [
                spec.canonical_pack_id("locales", selector, manifest=data)
            ]
        elif kind == "gpu":
            vendors = (data.get("gpu") or {}).get(pkey) or {}
            targets = sorted(vendors.keys()) if selector == "all" else [
                spec.canonical_pack_id("gpu", selector, manifest=data, platform_key=pkey)
            ]
        else:
            raise ValueError(f"Unknown component kind: {kind}")
        if not targets:
            raise ValueError(f"No {kind} packs available in manifest for selector {selector!r}")
        for pid in targets:
            cid, entry, _ = _resolve_entry(kind, pid, data, platform_key=pkey, environ=environ)
            if entry is None:
                raise ValueError(f"Component pack not found in manifest: {kind}:{pid}")
            local_arc = None
            if offline_dir is not None:
                arc_name = os.path.basename(entry["url"])
                for cand in (Path(offline_dir) / arc_name,
                             Path(offline_dir) / ("locales" if kind == "locales" else f"cycles/{pkey}") / arc_name,
                             Path(offline_dir) / ("locales" if kind == "locales" else f"cycles/{m_ser}/{pkey}") / arc_name,
                             Path(offline_dir) / "locales" / m_ser / arc_name):
                    if cand.is_file():
                        local_arc = cand
                        break
                if local_arc is None:
                    raise update_download.DownloadError("io", f"Offline archive missing for {kind}:{cid} ({arc_name})")
            results.append(_install_pack_impl(
                kind, cid, entry, base=base, environ=environ, fetch=fetch,
                local_archive=local_arc, manifest_version=m_ver, manifest_series=m_ser,
            ))
    return results


def reset():
    with _lock:
        tasks = list(_tasks.values())
        _tasks.clear()
    for task in tasks:
        task.cancel.set()
    spec.invalidate_caches()


def _schedule_redraw(force=False):
    global _redraw_due, _last_redraw
    if "bpy" not in sys.modules:
        return
    now = time.monotonic()
    with _lock:
        if _redraw_due or (not force and (now - _last_redraw) < REDRAW_MIN_INTERVAL):
            return
        _redraw_due = True
        _last_redraw = now
    try:
        import bpy
        bpy.app.timers.register(_pump_redraw, first_interval=0.05)
    except Exception:  # noqa: BLE001
        with _lock:
            _redraw_due = False


def _pump_redraw():
    global _redraw_due
    with _lock:
        _redraw_due = False
    try:
        import bpy
        from . import live_windows
        for _win, area in live_windows.window_areas(getattr(bpy.context, "window_manager", None)):
            if area.type in {'PREFERENCES', 'CONSOLE'}:
                area.tag_redraw()
    except Exception:  # noqa: BLE001
        pass
    return None


from . import grant_guard as _grant_guard  # noqa: E402
start = _grant_guard.entry(start)
install_pack = _grant_guard.entry(install_pack)
remove = _grant_guard.entry(remove)
