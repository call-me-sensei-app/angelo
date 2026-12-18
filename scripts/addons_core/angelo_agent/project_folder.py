# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Default project folder, per-project override, availability checks, full render paths, and duplicate render detection.

Pure Python (no bpy at import time) so host tests exercise every branch without Blender:
* Default project folder (Preferences) used for new/unsaved scenes instead of silently filling AppData.
* Optional per-project override stored in consent-guarded ``project_folder_store`` (never untrusted scene props).
* External drive / missing folder availability check (live before every write, non-blocking cached for UI draw):
  pauses with a structured refusal instead of silently falling back to AppData when a configured folder is unavailable.
* Full resolved local paths for both intermediate animation frames (``frame_####.png``) and final MP4 video (for human
  approval cards only; never leaked into model-facing tool receipts).
* Duplicate render detection including scene/camera/FPS fingerprint, surfacing clickable View progress / Open existing
  result controls and requiring explicit confirmation (``force_new=True``) to start another copy.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import sys
import threading
import time

from .job_spec import JobRequestError
from .project_folder_renders import (  # noqa: F401
    duplicate_render_error,
    find_existing_render,
    render_output_paths,
    render_signature,
    scene_render_fingerprint,
)
from .refusal_codes import RefusalError
from .ui_text import iface_

SCENE_OVERRIDE_KEY = "angelo_project_folder"   # Legacy display key only; NEVER read as workspace authority.
STATE_OVERRIDE_KEY = "project_folder"          # Legacy display key only; authority lives in project_folder_store.

_AVAIL_CACHE_TTL = 5.0
_AVAIL_PROBE_WAIT = 0.05
_AVAIL_LOCK = threading.Lock()
_AVAIL_CACHE = {}   # (path_text, source) -> (timestamp, WorkspaceResolution)
_AVAIL_INFLIGHT = {}  # (path_text, source) -> threading.Event


@dataclass(frozen=True)
class WorkspaceResolution:
    root: Path
    source: str          # "override" | "blend" | "default_project" | "chat"
    available: bool
    configured: Path | None = None
    reason: str = ""
    message: str = ""
    identity: tuple | None = None   # (st_dev, st_ino) when available


def _is_link(path):
    try:
        return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())
    except OSError:
        return False


def normalize_chosen_directory(raw, *, platform=None):
    """Strip whitespace and trailing separators while preserving POSIX ``/``, Windows ``E:\\``, and UNC roots."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if any(ord(ch) < 32 for ch in text):
        raise ValueError("Folder path contains invalid control characters")
    plat = platform or sys.platform
    # Preserve Windows drive root (E:\ or E:/) and UNC share root (\\server\share\).
    if plat == "win32" or (len(text) >= 2 and text[1] == ":" and text[0].isalpha()):
        if len(text) == 2 and text[1] == ":":
            return text + "\\"
        if len(text) == 3 and text[1] == ":" and text[2] in ("\\", "/"):
            return text[:2] + "\\"
        if text.startswith(("\\\\", "//")):
            parts = [p for p in text.replace("/", "\\").split("\\") if p]
            if len(parts) == 2:
                return "\\\\" + parts[0] + "\\" + parts[1] + "\\"
    stripped = text.rstrip("/\\")
    if not stripped and text:
        return "/" if text.startswith("/") else text
    return stripped


def _clean_text(raw):
    return normalize_chosen_directory(raw)


def _drive_missing(path_text, *, platform=None):
    """True when ``path_text`` points at an external drive, volume, or UNC share that is not currently mounted."""
    plat = platform or sys.platform
    norm = path_text.replace("\\", "/")
    # Windows UNC share: \\server\share\...
    if path_text.startswith(("\\\\", "//")) and plat == "win32":
        parts = [p for p in norm.split("/") if p]
        if len(parts) >= 2:
            share = "\\\\" + parts[0] + "\\" + parts[1]
            return not os.path.exists(share)
    # Windows drive letter: E:\...
    if plat == "win32" or (len(path_text) >= 2 and path_text[1] == ":" and path_text[0].isalpha()):
        drive = path_text[:2] + ("\\" if plat == "win32" else "/")
        if plat == "win32":
            return not os.path.exists(drive)
        return False
    # macOS external volume: /Volumes/<name> (must exist AND be mounted on live macOS, not a stale empty dir)
    if norm.startswith("/Volumes/"):
        parts = [p for p in norm.split("/") if p]
        if len(parts) >= 2:
            mount = Path("/Volumes") / parts[1]
            if not mount.exists():
                return True
            if plat == "darwin" and sys.platform == "darwin":
                try:
                    return not os.path.ismount(str(mount))
                except OSError:
                    return True
            return False
    # Linux removable/external mounts
    if norm.startswith(("/media/", "/mnt/", "/run/media/")):
        parts = [p for p in norm.split("/") if p]
        depth = 3 if norm.startswith("/run/media/") else 2
        if len(parts) >= depth:
            mount = Path("/").joinpath(*parts[:depth])
            return not mount.exists()
    return False


def _is_under_excluded(target, excluded):
    try:
        resolved = target.resolve(strict=False)
    except OSError:
        return False
    for root in excluded or ():
        try:
            resolved.relative_to(Path(root).resolve(strict=False))
            return True
        except (ValueError, OSError):
            continue
    return False


def _os_managed_parent_links(plat):
    if plat == "darwin":
        return {Path("/var"), Path("/tmp"), Path("/etc")}
    if plat.startswith("linux"):
        # Fedora Silverblue / ostree systems mount /home as a symlink to /var/home.
        home_p = Path("/home")
        try:
            if home_p.is_symlink() and os.path.realpath("/home") == "/var/home":
                return {home_p}
        except OSError:
            pass
    return set()


def check_available(raw_path, *, source="default_project", excluded=(), platform=None):
    """Check whether a configured project folder is currently mounted, safe, and writable."""
    plat = platform or sys.platform
    try:
        text = normalize_chosen_directory(raw_path, platform=plat)
    except ValueError as err:
        return WorkspaceResolution(Path("."), source, False, None, "invalid_path", str(err))
    if not text:
        return WorkspaceResolution(Path("."), source, False, None, "empty", "No folder configured")  # i18n: model-facing
    path = Path(text).expanduser()
    if _drive_missing(str(path), platform=plat):
        return WorkspaceResolution(
            path, source, False, path, "drive_unavailable",
            f"The configured project folder ({path}) is on an unavailable drive or volume.",  # i18n: model-facing
        )
    os_root_links = _os_managed_parent_links(plat)
    for cand in (path, *path.parents):
        if cand == cand.parent:
            break
        if cand in os_root_links:
            continue
        if _is_link(cand):
            return WorkspaceResolution(
                path, source, False, path, "symlink_refused",
                f"The configured project folder ({path}) uses a symlink or junction, which Angelo refuses.",  # i18n: model-facing
            )
    if not path.exists():
        return WorkspaceResolution(
            path, source, False, path, "folder_missing",
            f"The configured project folder ({path}) does not exist.",  # i18n: model-facing
        )
    if not path.is_dir():
        return WorkspaceResolution(
            path, source, False, path, "not_directory",
            f"The configured project path ({path}) is not a folder.",  # i18n: model-facing
        )
    if _is_under_excluded(path, excluded):
        return WorkspaceResolution(
            path, source, False, path, "private_refused",
            "Choose a project folder outside Angelo's private application-data folders.",  # i18n: model-facing
        )
    try:
        from . import policy_deny_read
        if policy_deny_read.denies(path):
            return WorkspaceResolution(
                path, source, False, path, "policy_denied",
                "A file access policy does not allow Angelo to use that folder.",  # i18n: model-facing
            )
    except Exception:  # noqa: BLE001 — Fail closed if policy evaluation errors.
        return WorkspaceResolution(
            path, source, False, path, "policy_check_failed",
            "Angelo couldn't verify file access policy for that folder.",  # i18n: model-facing
        )
    if not os.access(path, os.W_OK | os.X_OK):
        return WorkspaceResolution(
            path, source, False, path, "not_writable",
            f"The configured project folder ({path}) is not writable.",  # i18n: model-facing
        )
    resolved = path.resolve()
    try:
        st = os.stat(resolved)
        ident = (int(st.st_dev), int(st.st_ino))
    except OSError:
        ident = None
    return WorkspaceResolution(resolved, source, True, resolved, identity=ident)


def _probe_writable_create(folder):
    """Prove real OS writeability with an exclusive temporary file create + unlink (catches NTFS ACLs / read-only mounts)."""
    probe = Path(folder) / (".angelo-write-probe-" + secrets.token_hex(8))  # i18n: internal probe file name
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(probe), flags, 0o600)
    except OSError as err:
        raise ValueError(f"The chosen folder is not writable ({err.strerror or err})") from err
    try:
        os.close(fd)
    finally:
        try:
            os.unlink(str(probe))
        except OSError:
            pass


def validate_chosen_folder(raw_path, *, excluded=()):
    """Validate a folder freshly chosen by the user; raises ValueError on invalid/unwritable paths."""
    res = check_available(raw_path, source="default_project", excluded=excluded)
    if not res.available:
        raise ValueError(res.message or "Choose an existing, writable folder")
    _probe_writable_create(res.root)
    return res.root


def resolve_workspace(*, blend_path="", project_override="", default_folder="", chat_workspace, excluded=(), platform=None):
    """Resolve the active workspace root according to priority:
    1. Per-project override (if configured in consent-guarded store)
    2. Saved .blend file's folder (if saved and no override)
    3. Default project folder in Preferences (if configured — covers new/unsaved scenes)
    4. Chat's own workspace folder (fallback only when no project folder is configured).

    When a configured override or default project folder is unavailable (e.g. external SSD unplugged),
    ``available`` is False and Angelo pauses and asks where to save instead of silently writing to AppData.
    """
    chat_root = Path(chat_workspace)
    override_text = str(project_override or "").strip()
    if override_text:
        checked = check_available(override_text, source="override", excluded=excluded, platform=platform)
        if checked.available:
            return checked
        return WorkspaceResolution(
            chat_root, "override", False, checked.configured or Path(override_text), checked.reason, checked.message
        )

    blend_text = str(blend_path or "").strip()
    if blend_text:
        parent = Path(blend_text).parent
        checked = check_available(str(parent), source="blend", excluded=excluded, platform=platform)
        if checked.available:
            return checked
        return WorkspaceResolution(
            chat_root, "blend", False, parent, checked.reason, checked.message
        )

    default_text = str(default_folder or "").strip()
    if default_text:
        checked = check_available(default_text, source="default_project", excluded=excluded, platform=platform)
        if checked.available:
            return checked
        return WorkspaceResolution(
            chat_root, "default_project", False, checked.configured or Path(default_text), checked.reason, checked.message
        )

    return WorkspaceResolution(chat_root, "chat", True, None)


def _unavailable_message_and_details(resolution):
    where = ("per-project override folder" if resolution.source == "override" else  # i18n: model-facing
             "saved .blend project folder" if resolution.source == "blend" else "default project folder")  # i18n: model-facing
    msg = (  # i18n: model-facing
        f"Your configured {where} is unavailable right now ({resolution.reason.replace('_', ' ')}). "  # i18n: model-facing
        "Angelo paused instead of saving to AppData. Reconnect the drive or choose where to save "  # i18n: model-facing
        "(Preferences -> Default project folder, or Choose Project Folder for this project) before saving or rendering."  # i18n: model-facing
    )
    details = {
        "reason": "folder_unavailable",
        "source": resolution.source,
        "unavailable_reason": resolution.reason,
    }
    return msg, details


def require_available_for_job(resolution):
    """Pause and refuse starting a disk-writing job when the configured project folder/drive is unavailable."""
    if resolution is None or resolution.available:
        return
    msg, details = _unavailable_message_and_details(resolution)
    raise JobRequestError(msg, code="CHECK_FAILED", details=details)


def require_available_workspace(controller, *, as_refusal=False):
    """Live availability check before ANY disk write (jobs, web/engine exports, file tools).

    Re-probes a configured external folder live on disk so a drive unplugged mid-session is caught immediately
    instead of falling back to AppData or writing into a stale path.
    """
    res = getattr(controller, "project_folder_resolution", None)
    if res is None:
        return None
    if res.source in ("override", "default_project", "blend") and res.configured is not None:
        excluded = getattr(getattr(controller, "files", None), "excluded", ()) or ()
        live = check_available(str(res.configured), source=res.source, excluded=excluded)
        if not live.available:
            res = WorkspaceResolution(res.root, res.source, False, res.configured, live.reason, live.message)
            controller.project_folder_resolution = res
        else:
            res = live
            controller.project_folder_resolution = live
    if not res.available:
        msg, details = _unavailable_message_and_details(res)
        if as_refusal:
            raise RefusalError(msg, code="CHECK_FAILED", details=details)
        raise JobRequestError(msg, code="CHECK_FAILED", details=details)
    return res


def _cached_availability(configured, source):
    """Non-blocking cached availability probe for UI drawing (avoids hanging UI thread on disconnected SMB/NFS)."""
    key = (configured, source)
    now = time.monotonic()
    with _AVAIL_LOCK:
        cached = _AVAIL_CACHE.get(key)
        if cached is not None and (now - cached[0]) < _AVAIL_CACHE_TTL:
            return cached[1], False
        ev = _AVAIL_INFLIGHT.get(key)
        start = ev is None
        if start:
            ev = _AVAIL_INFLIGHT[key] = threading.Event()

    if start:
        def _probe():
            try:
                res = check_available(configured, source=source)
            except Exception:  # noqa: BLE001
                res = WorkspaceResolution(Path("."), source, False, Path(configured), "probe_failed", "")
            with _AVAIL_LOCK:
                if len(_AVAIL_CACHE) >= 32:
                    _AVAIL_CACHE.pop(next(iter(_AVAIL_CACHE)))
                _AVAIL_CACHE[key] = (time.monotonic(), res)
                _AVAIL_INFLIGHT.pop(key, None)
            ev.set()
        threading.Thread(target=_probe, daemon=True, name="AngeloFolderProbe").start()

    # Wait briefly so fast local/missing drives answer synchronously while hung network shares never stall draw.
    if ev.wait(_AVAIL_PROBE_WAIT):
        with _AVAIL_LOCK:
            fresh = _AVAIL_CACHE.get(key)
            if fresh is not None:
                return fresh[1], False
    return (cached[1] if cached is not None else None), True


def invalidate_availability_cache(raw_path=None):
    with _AVAIL_LOCK:
        if raw_path is None:
            _AVAIL_CACHE.clear()
        else:
            for k in [k for k in _AVAIL_CACHE if k[0] == str(raw_path)]:
                _AVAIL_CACHE.pop(k, None)


def preferences_row(prefs):
    """Build the AI Providers page row for the default project folder preference (pure, non-blocking)."""
    configured = str(getattr(prefs, "default_project_folder", "") or "").strip() if prefs is not None else ""
    if configured:
        avail, checking = _cached_availability(configured, "default_project")
        lines = [configured]
        facts = ()
        if checking and avail is None:
            facts = (("info", iface_("Checking folder availability…"), "muted"),)
        elif avail is not None and not avail.available:
            facts = (("alert", iface_("Folder unavailable — reconnect the drive or choose another folder."), "amber"),)
        buttons = [
            (iface_("Choose folder…"), "choose_default_project_folder", "", "secondary"),
            (iface_("Clear"), "clear_default_project_folder", "", "ghost"),
        ]
    else:
        lines = [iface_("Not set — new unsaved scenes save renders and exports in this chat's own folder.")]
        facts = ()
        buttons = [(iface_("Choose folder…"), "choose_default_project_folder", "", "secondary")]
    row = {
        "kind": "connection",
        "glyph": "folder",
        "name": iface_("Default project folder"),
        "lines": lines,
        "buttons": buttons,
    }
    if facts:
        row["facts"] = list(facts)
    return row


def project_override_row(override_path="", *, blend_path=""):
    """Build the AI Providers page row for the optional per-project save folder override."""
    configured = str(override_path or "").strip()
    if configured:
        avail, checking = _cached_availability(configured, "override")
        lines = [configured]
        facts = ()
        if checking and avail is None:
            facts = (("info", iface_("Checking folder availability…"), "muted"),)
        elif avail is not None and not avail.available:
            facts = (("alert", iface_("Override folder unavailable — reconnect the drive or choose another folder."), "amber"),)
        buttons = [
            (iface_("Choose folder…"), "choose_project_folder", "", "secondary"),
            (iface_("Clear"), "clear_project_folder", "", "ghost"),
        ]
    else:
        lines = [
            iface_("Using your .blend file's folder for this project.") if blend_path
            else iface_("Using the default project folder for this project.")
        ]
        facts = ()
        buttons = [(iface_("Choose folder…"), "choose_project_folder", "", "secondary")]
    row = {
        "kind": "connection",
        "glyph": "folder",
        "name": iface_("This project's save folder"),
        "lines": lines,
        "buttons": buttons,
    }
    if facts:
        row["facts"] = list(facts)
    return row
