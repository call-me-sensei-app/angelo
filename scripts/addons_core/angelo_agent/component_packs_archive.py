# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Archive extraction, transactional file swap, and path-confinement helpers for component packs."""

import os
from pathlib import Path
import shutil
import zipfile

from . import app_http, component_packs_spec as spec, owned_paths, shared_replace, update_download


def no_redirect_stream(url, headers=None, timeout=30):
    """Wrap ``app_http.stream`` with ``follow=False`` so redirects cannot escape ``ALLOWED_HOSTS``."""
    return app_http.stream(url, headers=headers or {}, timeout=timeout, follow=False)


def extract_zip_verified(archive_path, staging_dir, kind, cancel=None):
    """Extract a verified zip archive into ``staging_dir``, checking members, symlinks, and byte cap."""
    written = []
    seen = set()
    total_bytes = 0
    max_bytes = spec.max_unpacked_bytes(kind)
    with zipfile.ZipFile(archive_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > spec.MAX_ARCHIVE_MEMBERS:
            raise update_download.DownloadError("protocol", "archive exceeds maximum member count")
        for info in infos:
            if cancel is not None and cancel.is_set():
                raise update_download.DownloadError("cancelled", "cancelled")
            if info.is_dir():
                continue
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise update_download.DownloadError("protocol", "archive contains symlink")
            rel = spec.safe_archive_member(info.filename, kind)
            if rel is None:
                raise update_download.DownloadError("protocol", f"disallowed archive member: {info.filename}")
            if rel in seen:
                raise update_download.DownloadError("protocol", f"duplicate archive member: {rel}")
            seen.add(rel)
            dest = staging_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise update_download.DownloadError("cancelled", "cancelled")
                    chunk = src.read(256 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise update_download.DownloadError("size", "archive exceeds unpacked limit")
                    dst.write(chunk)
            written.append(rel)
    if not written:
        raise update_download.DownloadError("protocol", "archive contained no valid files")
    return written


def swap_files_transactional(extract_dir, target_root, backup_dir, members):
    """Move extracted files into ``target_root`` using ``shared_replace.replace`` with rollback."""
    installed = []
    backed_up = []
    try:
        for rel in members:
            src = extract_dir / rel
            dst = target_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            owned_paths.require_writable(dst)
            if dst.is_file():
                bak = backup_dir / rel
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, bak)
                backed_up.append((bak, dst))
            shared_replace.replace(src, dst)
            installed.append(rel)
        return installed
    except Exception:
        for rel in reversed(installed):
            dst = target_root / rel
            try:
                if dst.is_file():
                    dst.unlink()
            except OSError:
                pass
        for bak, dst in reversed(backed_up):
            try:
                if bak.is_file():
                    shared_replace.replace(bak, dst)
            except OSError:
                pass
        raise


def prune_empty_parents(path, stop_dir):
    cur = path.parent
    stop = stop_dir.resolve()
    while True:
        try:
            if cur.resolve() == stop or not str(cur.resolve()).startswith(str(stop)):
                break
            cur.rmdir()
            cur = cur.parent
        except OSError:
            break


def safe_within(path, root_dir):
    try:
        resolved_root = root_dir.resolve()
        resolved_path = path.resolve()
        return str(resolved_path).startswith(str(resolved_root) + os.sep) and not path.is_symlink()
    except OSError:
        return False


def error_next_action(code):
    return {
        "offline": "Connect to the internet or disable offline mode, then retry.",
        "disk_space": "Free disk space on the user drive, then retry.",
        "digest": "Verification failed; retry the download or check for an app update.",
        "cancelled": "Click Download to resume.",
        "bad_url": "Check ANGELO_COMPONENTS_URL or update Angelo.",
    }.get(code, "Retry the download in Preferences.")
