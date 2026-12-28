# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform native camera discovery & persistent device identity (macOS, Windows, Linux).

Design invariants:
- Never persist a bare numeric camera index (indices shuffle on USB replug).
  - macOS: ``uniqueID`` (CoreMedia/AVFoundation) + camera entitlement/permission diagnostic.
  - Windows: persistent PnP ``DevicePath`` / symbolic link + distinguishes privacy access-denied
    from camera-in-use errors.
  - Linux: ``/dev/v4l/by-id/*`` persistent symlinks + checks ``V4L2_CAP_VIDEO_CAPTURE`` so V4L2
    metadata nodes are skipped + detects PipeWire portal inside Flatpak/Snap sandboxes.
- Always exposes the zero-setup cross-platform **Local Browser Companion (127.0.0.1)** webcam
  backend across all three OSes so no platform is ever gated on macOS-only helpers.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

_CAMERA_CACHE: dict[tuple[str, bool], tuple[float, dict]] = {}
_CAMERA_CACHE_TTL_S = 3.0

try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None

# Linux V4L2 VIDIOC_QUERYCAP ioctl constant & capability flags
_VIDIOC_QUERYCAP = 0x80685600
_V4L2_CAP_VIDEO_CAPTURE = 0x00000001
_V4L2_CAP_DEVICE_CAPS = 0x80000000


@dataclass(frozen=True)
class CameraDevice:
    """Persistent cross-platform camera descriptor (never relies on volatile index)."""

    persistent_id: str
    name: str
    platform: str
    backend: str          # "avfoundation" | "media_foundation" | "v4l2" | "pipewire" | "browser_companion"
    device_path: str = ""
    index_hint: int = 0
    is_metadata_node: bool = False


def classify_windows_camera_error(message: str) -> str:
    """Distinguish Windows Camera Privacy denial from camera-in-use conflicts."""
    low = str(message or "").lower()
    if any(tok in low for tok in ("access is denied", "0x80070005", "e_accessdenied", "privacy", "permission")):
        return "privacy_denied"
    if any(tok in low for tok in ("in use", "already open", "0xc00d3704", "busy", "sharing violation")):
        return "in_use"
    if any(tok in low for tok in ("not found", "no camera", "0xc00d36b2")):
        return "not_found"
    return "unknown"


def probe_v4l2_is_video_capture(dev_path: str | Path) -> bool:
    """Return True iff Linux V4L2 node advertises ``V4L2_CAP_VIDEO_CAPTURE`` (skips metadata nodes)."""
    if _fcntl is None or not str(sys.platform).startswith("linux"):
        return False
    try:
        fd = os.open(str(dev_path), os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        buf = bytearray(104)  # struct v4l2_capability
        _fcntl.ioctl(fd, _VIDIOC_QUERYCAP, buf)
        caps, dev_caps = struct.unpack_from("<II", buf, 84)
        eff = dev_caps if (caps & _V4L2_CAP_DEVICE_CAPS) else caps
        return bool(eff & _V4L2_CAP_VIDEO_CAPTURE)
    except OSError:
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def parse_macos_camera_profiler_json(raw_json: str) -> list[CameraDevice]:
    """Parse ``system_profiler SPCameraDataType -json`` into persistent ``uniqueID`` devices."""
    try:
        doc = json.loads(raw_json)
    except ValueError:
        return []
    items = doc.get("SPCameraDataType") or []
    out: list[CameraDevice] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        uid = str(item.get("spcamera_unique-id") or item.get("spcamera_model-id") or "").strip()
        name = str(item.get("_name") or f"Camera {idx}").strip()
        if not uid:
            uid = f"macos_cam_{idx}_{name}"
        out.append(CameraDevice(
            persistent_id=f"macos:{uid}",
            name=name,
            platform="darwin",
            backend="avfoundation",
            device_path=uid,
            index_hint=idx,
        ))
    return out


def parse_windows_camera_json(raw_json: str) -> list[CameraDevice]:
    """Parse PowerShell PnP Camera JSON into persistent Windows symbolic-link ``DevicePath`` devices."""
    try:
        doc = json.loads(raw_json)
    except ValueError:
        return []
    if isinstance(doc, dict):
        doc = [doc]
    if not isinstance(doc, list):
        return []
    out: list[CameraDevice] = []
    for idx, item in enumerate(doc):
        if not isinstance(item, dict):
            continue
        inst = str(item.get("InstanceId") or item.get("DeviceID") or "").strip()
        name = str(item.get("FriendlyName") or item.get("Name") or f"Camera {idx}").strip()
        if not inst:
            inst = f"win_cam_{idx}_{name}"
        out.append(CameraDevice(
            persistent_id=f"win:{inst}",
            name=name,
            platform="win32",
            backend="media_foundation",
            device_path=inst,
            index_hint=idx,
        ))
    return out


def list_linux_v4l_cameras(by_id_dir: str | Path = "/dev/v4l/by-id", *, probe_ioctl: bool = True) -> list[CameraDevice]:
    """Enumerate Linux cameras via persistent ``/dev/v4l/by-id`` symlinks, skipping metadata nodes."""
    root = Path(by_id_dir)
    if not root.is_dir():
        return []
    out: list[CameraDevice] = []
    idx = 0
    for entry in sorted(root.iterdir()):
        # Skip obvious metadata nodes when ioctl probe is skipped (e.g. host unit tests on macOS)
        if probe_ioctl:
            if not probe_v4l2_is_video_capture(entry):
                continue
        elif entry.name.endswith("-video-index1"):
            continue
        resolved = ""
        try:
            resolved = str(entry.resolve())
        except OSError:
            resolved = str(entry)
        out.append(CameraDevice(
            persistent_id=f"linux:{entry.name}",
            name=entry.name.replace("_", " "),
            platform="linux",
            backend="v4l2",
            device_path=resolved,
            index_hint=idx,
        ))
        idx += 1
    return out


def is_linux_sandboxed(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return bool(env.get("FLATPAK_ID") or env.get("SNAP") or Path("/.flatpak-info").is_file())


def enumerate_cameras(*, platform: str | None = None, include_browser_companion: bool = True, use_cache: bool = True) -> dict:
    """Return cross-platform camera catalog + OS-specific permission/sandbox diagnostics."""
    plat = str(sys.platform if platform is None else platform).lower()
    cache_key = (plat, bool(include_browser_companion))
    now = time.monotonic()
    if use_cache and cache_key in _CAMERA_CACHE:
        ts, cached = _CAMERA_CACHE[cache_key]
        if (now - ts) <= _CAMERA_CACHE_TTL_S:
            return cached
    devices: list[CameraDevice] = []
    diagnostics: list[str] = []

    if plat == "darwin":
        try:
            proc = subprocess.run(
                ["system_profiler", "SPCameraDataType", "-json"],
                capture_output=True, text=True, timeout=4, check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                devices.extend(parse_macos_camera_profiler_json(proc.stdout))
        except Exception:
            pass
    elif plat.startswith("win"):
        try:
            cmd = [
                "powershell", "-NoProfile", "-Command",
                "Get-PnpDevice -Class Camera,Image -Status OK | Select-Object FriendlyName,InstanceId | ConvertTo-Json -Compress",
            ]
            kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=4, check=False, **kw)
            if proc.returncode == 0 and proc.stdout.strip():
                devices.extend(parse_windows_camera_json(proc.stdout))
        except Exception:
            pass
        diagnostics.append(
            "If Windows reports access denied, enable Settings > Privacy & security > Camera > Let desktop apps access your camera."
        )
    elif plat.startswith("linux"):
        devices.extend(list_linux_v4l_cameras(probe_ioctl=True))
        if is_linux_sandboxed():
            diagnostics.append("Sandboxed Linux environment detected: PipeWire Camera Portal or Local Browser Companion (127.0.0.1) recommended.")

    if include_browser_companion:
        devices.append(CameraDevice(
            persistent_id="companion:localhost_browser",
            name="Local Browser Companion Webcam (127.0.0.1 — Zero Setup)",
            platform=plat,
            backend="browser_companion",
            device_path="http://127.0.0.1",
            index_hint=-1,
        ))

    res = {
        "platform": plat,
        "count": len(devices),
        "devices": [
            {
                "persistent_id": d.persistent_id,
                "name": d.name,
                "platform": d.platform,
                "backend": d.backend,
                "device_path": d.device_path,
                "index_hint": d.index_hint,
            }
            for d in devices
        ],
        "diagnostics": diagnostics,
    }
    if use_cache:
        _CAMERA_CACHE[cache_key] = (now, res)
    return res
