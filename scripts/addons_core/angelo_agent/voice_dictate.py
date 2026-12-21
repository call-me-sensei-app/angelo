# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform offline on-device voice dictation helper discovery, policy, and IPC (v3.1.0).

Supports bundled ``Helpers/angelo_dictate`` on macOS (Apple Speech), Windows (SAPI 5.4 offline COM,
``Helpers/angelo_dictate.exe``), and Linux (dlopen PulseAudio/ALSA + offline local ASR,
``Helpers/angelo_dictate``). Enforces ``managed_policy.allow_voice``, blocks release-build binary
overrides, and vouches bundled helpers with ``owned_paths`` so script confinement never blocks them.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import agent_runtime, child_process, grant_guard as _grant_guard, managed_policy, owned_paths, product_env
from .ui_text import iface_, n_

DICTATE_HELPER = "angelo_dictate"
DICTATE_HELPER_WIN = "angelo_dictate.exe"
DICTATE_OVERRIDE = "DICTATE_HELPER"

DICTATION_MACOS_HELPER_LABEL = n_("On-device macOS Speech (bundled helper)")
DICTATION_MACOS_HELPER_STATUS = n_("On-device macOS Speech dictation is ready via Angelo's bundled helper. Spoken audio stays on this Mac.")
DICTATION_MACOS_SYSTEM_LABEL = n_("macOS System Dictation")
DICTATION_MACOS_SYSTEM_STATUS = n_("Use macOS System Dictation in the chat composer, or bundle Helpers/angelo_dictate for in-app on-device Speech dictation.")
DICTATION_WINDOWS_HELPER_LABEL = n_("On-device Windows Speech (offline SAPI helper)")
DICTATION_WINDOWS_HELPER_STATUS = n_("Offline Windows Speech dictation is ready via Angelo's bundled helper. Spoken audio stays on this PC.")
DICTATION_LINUX_HELPER_LABEL = n_("On-device Linux Speech (offline local helper)")
DICTATION_LINUX_HELPER_STATUS = n_("Offline Linux Speech dictation is ready via Angelo's bundled helper. Spoken audio stays on this machine.")
DICTATION_CLOUD_FALLBACK_LABEL = n_("Cloud speech-to-text fallback")
DICTATION_CLOUD_FALLBACK_STATUS = n_("On-device offline dictation helper is not bundled. This platform uses your configured cloud speech-to-text provider fallback; spoken audio is sent to that provider.")
DICTATION_CLOUD_UNCONFIGURED_LABEL = n_("Offline dictation unavailable (cloud fallback not configured)")
DICTATION_CLOUD_UNCONFIGURED_STATUS = n_("Install or bundle Helpers/angelo_dictate for offline voice dictation, or configure a cloud speech-to-text provider fallback.")

ON_DEVICE_HELPER_MODES = frozenset({
    "macos_on_device_helper",
    "windows_on_device_helper",
    "linux_on_device_helper",
})


def _is_executable_file(path, platform=None):
    try:
        candidate = Path(path)
        if not candidate.is_file():
            return False
        plat = sys.platform if platform is None else platform
        if plat == "win32":
            return candidate.suffix.lower() in {".exe", ".cmd", ".bat", ".com"} or os.access(candidate, os.X_OK)
        return os.access(candidate, os.X_OK)
    except (OSError, TypeError, ValueError):
        return False


def _release_marker_present(platform, root):
    if root is None:
        return False
    try:
        r = Path(root)
        if platform == "darwin":
            return (r / "Contents" / "Helpers" / ".angelo_release_runtime").is_file()
        return (r / "Helpers" / ".angelo_release_runtime").is_file()
    except OSError:
        return False


def _bundled_candidates(plat, binary=None, module=__file__):
    bin_path = binary if binary is not None else agent_runtime._binary_path()
    root = agent_runtime.install_root(plat, binary=bin_path, module=module)
    helper_name = DICTATE_HELPER_WIN if plat == "win32" else DICTATE_HELPER
    candidates = []
    if plat == "darwin":
        if root is not None:
            candidates.append(Path(root) / "Contents" / "Helpers" / helper_name)
        if bin_path:
            bpath = Path(bin_path)
            if len(bpath.parents) > 1:
                candidates.append(bpath.parents[1] / "Helpers" / helper_name)
    else:
        # Windows / Linux install layout: <install>/Helpers/angelo_dictate[.exe].
        # Never look inside macOS Contents/Helpers/ when running on Windows/Linux!
        if root is not None:
            candidates.append(Path(root) / "Helpers" / helper_name)
        if bin_path:
            bpath = Path(bin_path)
            if bpath.parent.name != "MacOS":
                candidates.append(bpath.parent / "Helpers" / helper_name)
    return candidates, root


def dictate_helper_path(platform=None, binary=None, module=__file__, environ=None):
    """Discover Angelo's bundled offline dictation helper across macOS, Windows, and Linux."""
    plat = sys.platform if platform is None else platform
    if plat not in {"darwin", "win32", "linux"} and not str(plat).startswith("linux"):
        return None
    norm_plat = "linux" if str(plat).startswith("linux") else plat
    candidates, root = _bundled_candidates(norm_plat, binary=binary, module=module)

    override = product_env.current(DICTATE_OVERRIDE, environ)
    if override and not _release_marker_present(norm_plat, root):
        expanded = os.path.expanduser(override.strip())
        if os.path.isabs(expanded) and _is_executable_file(expanded, norm_plat):
            return expanded
        return None

    for candidate in candidates:
        if _is_executable_file(candidate, norm_plat):
            return str(candidate)
    if norm_plat == "darwin":
        on_path = shutil.which(DICTATE_HELPER)
        return on_path if on_path and _is_executable_file(on_path, norm_plat) else None
    return None


def _is_bundled_helper(helper_path):
    try:
        resolved = Path(helper_path).resolve()
        cands, _root = _bundled_candidates(sys.platform)
        return any(resolved == c.resolve() for c in cands if c.exists())
    except OSError:
        return False


def _vouch_if_bundled(helper_path):
    """Vouch Angelo's own bundled helper so script confinement never rejects it after agent scripts."""
    if helper_path and _is_bundled_helper(helper_path):
        vouch = getattr(owned_paths, "vouch_program", None)
        if callable(vouch):
            try:
                vouch(helper_path)
            except Exception:
                pass


def dictation_backend(platform=None, binary=None, module=__file__, environ=None, cloud_stt_configured=False,
                      *, helper_finder=None):
    """Describe the active voice dictation backend and honest cross-platform offline/fallback status."""
    plat = sys.platform if platform is None else platform
    norm_plat = "linux" if str(plat).startswith("linux") else plat
    finder = helper_finder or dictate_helper_path
    helper = finder(platform=norm_plat, binary=binary, module=module, environ=environ)

    if norm_plat == "darwin":
        if helper:
            return {
                "mode": "macos_on_device_helper", "platform": plat,
                "available": True, "on_device": True, "helper_path": helper,
                "label": DICTATION_MACOS_HELPER_LABEL, "status": DICTATION_MACOS_HELPER_STATUS,
            }
        return {
            "mode": "macos_system_dictation", "platform": plat,
            "available": True, "on_device": True, "helper_path": None,
            "label": DICTATION_MACOS_SYSTEM_LABEL, "status": DICTATION_MACOS_SYSTEM_STATUS,
        }

    if helper and norm_plat == "win32":
        return {
            "mode": "windows_on_device_helper", "platform": plat,
            "available": True, "on_device": True, "helper_path": helper,
            "label": DICTATION_WINDOWS_HELPER_LABEL, "status": DICTATION_WINDOWS_HELPER_STATUS,
        }
    if helper and norm_plat == "linux":
        return {
            "mode": "linux_on_device_helper", "platform": plat,
            "available": True, "on_device": True, "helper_path": helper,
            "label": DICTATION_LINUX_HELPER_LABEL, "status": DICTATION_LINUX_HELPER_STATUS,
        }

    if cloud_stt_configured:
        return {
            "mode": "cloud_stt_fallback", "platform": plat,
            "available": True, "on_device": False, "helper_path": None,
            "label": DICTATION_CLOUD_FALLBACK_LABEL, "status": DICTATION_CLOUD_FALLBACK_STATUS,
        }
    return {
        "mode": "cloud_stt_unconfigured", "platform": plat,
        "available": False, "on_device": False, "helper_path": None,
        "label": DICTATION_CLOUD_UNCONFIGURED_LABEL, "status": DICTATION_CLOUD_UNCONFIGURED_STATUS,
    }


def dictation_label_text(platform=None, binary=None, module=__file__, environ=None, cloud_stt_configured=False):
    info = dictation_backend(
        platform=platform, binary=binary, module=module, environ=environ,
        cloud_stt_configured=cloud_stt_configured,
    )
    return iface_(info["label"])


def dictation_status_text(platform=None, binary=None, module=__file__, environ=None, cloud_stt_configured=False):
    info = dictation_backend(
        platform=platform, binary=binary, module=module, environ=environ,
        cloud_stt_configured=cloud_stt_configured,
    )
    return iface_(info["status"])


def _check_voice_policy():
    policy = managed_policy.current()
    if not policy.allow_voice:
        raise PermissionError(managed_policy.off_reason(policy, "allow_voice", managed_policy.VOICE_OFF))


def dictate_command(locale=None, *, on_device_only=True, max_seconds=120, helper_path=None, probe=False):
    """Build validated argv for ``Helpers/angelo_dictate[.exe]``."""
    helper = helper_path or dictate_helper_path()
    if not helper:
        raise FileNotFoundError("Bundled offline dictation helper (Helpers/angelo_dictate) was not found")
    argv = [str(helper)]
    if probe:
        argv.append("--check")
    else:
        argv.append("--on-device-only" if on_device_only else "--allow-cloud-fallback")
        argv.extend(["--max-seconds", str(max(1, min(600, int(max_seconds))))])
    if locale:
        cleaned = str(locale).strip()
        if len(cleaned) > 64 or any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("Invalid dictation locale identifier")
        argv.extend(["--locale", cleaned])
    return argv


def probe_dictation_helper(helper_path=None, *, locale=None, timeout=5.0):
    """Run ``angelo_dictate --check`` safely without opening the microphone and return parsed JSON."""
    argv = dictate_command(locale=locale, helper_path=helper_path, probe=True)
    _vouch_if_bundled(argv[0])
    owned_paths.require_runnable(argv[0])
    proc = child_process.popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout, stderr = proc.communicate(timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError((stderr or stdout or "angelo_dictate probe failed").strip())
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError("angelo_dictate --check produced no JSON probe output")


def evaluate_dictation_probe(probe, *, require_on_device=True):
    """Validate capability and authorization fields from ``angelo_dictate --check`` across all 3 OSes."""
    if not isinstance(probe, dict):
        return {
            "status": "unavailable", "ready": False, "available": False, "on_device": False,
            "authorized": False, "authorization": "unknown", "locale": "",
            "reason": n_("Speech recognition probe returned invalid data."), "reason_fields": {},
        }
    locale = str(probe.get("locale") or "").strip()
    available = bool(probe.get("available"))
    on_device = bool(probe.get("on_device"))
    detail = str(probe.get("detail") or "").strip()
    raw_auth = str(probe.get("authorization") or probe.get("authorization_status") or "").strip().lower()
    if "authorized" in probe and isinstance(probe["authorized"], bool):
        authorized = probe["authorized"]
        auth_status = raw_auth or ("authorized" if authorized else "denied")
    elif raw_auth:
        auth_status = raw_auth
        authorized = (raw_auth == "authorized")
    else:
        auth_status = "unknown"
        authorized = False

    if not available:
        status = "unavailable"
        if detail:
            reason = n_("On-device speech recognition is unavailable: {detail}")
            fields = {"detail": detail}
        else:
            reason = (n_("On-device speech recognition is unavailable for {locale}.") if locale
                      else n_("On-device speech recognition is currently unavailable."))
            fields = {"locale": locale} if locale else {}
    elif require_on_device and not on_device:
        status = "unavailable"
        reason = (n_("On-device speech model is unavailable for {locale}.") if locale
                  else n_("On-device speech model is unavailable."))
        fields = {"locale": locale} if locale else {}
    elif not authorized:
        status = "permission_required"
        if auth_status == "not_determined":
            reason = n_("Speech Recognition & Microphone permission has not been granted yet. Allow access when prompted or in system Privacy settings.")
            fields = {}
        else:
            reason = n_("Speech Recognition & Microphone permission is required ({authorization}). Enable access in system Privacy settings.")
            fields = {"authorization": auth_status}
    else:
        status, reason, fields = "ready", "", {}

    return {
        "status": status, "ready": status == "ready",
        "available": available, "on_device": on_device,
        "authorized": authorized, "authorization": auth_status,
        "locale": locale, "reason": reason, "reason_fields": fields,
    }


def _parse_dictation_stream(stdout):
    final_text, partial_text, error_msg = "", "", ""
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        kind = str(obj.get("event") or obj.get("type") or "").strip().lower()
        if kind == "final":
            text = str(obj.get("text") or "").strip()
            if text:
                final_text = text
        elif kind == "partial":
            text = str(obj.get("text") or "").strip()
            if text:
                partial_text = text
        elif kind == "error":
            error_msg = str(obj.get("message") or obj.get("code") or "Dictation failed").strip()
    return final_text, partial_text, error_msg


def run_dictation_capture(helper_path=None, *, locale=None, on_device_only=True, max_seconds=30, timeout=None):
    """Run ``angelo_dictate`` live offline speech capture and return the final transcribed text."""
    _check_voice_policy()
    bounded_max = max(1, min(600, int(max_seconds)))
    argv = dictate_command(
        locale=locale, on_device_only=on_device_only, max_seconds=bounded_max, helper_path=helper_path, probe=False,
    )
    _vouch_if_bundled(argv[0])
    owned_paths.require_runnable(argv[0])
    eff_timeout = float(timeout) if timeout is not None else float(bounded_max + 10)
    proc = child_process.popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=eff_timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.terminate()
        try:
            stdout, stderr = proc.communicate(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate(timeout=2.0)
    final_text, partial_text, error_msg = _parse_dictation_stream(stdout)
    if final_text:
        return final_text
    if timed_out:
        if partial_text:
            return partial_text
        raise RuntimeError("angelo_dictate timed out before returning a transcript")
    if error_msg:
        raise RuntimeError(error_msg)
    if proc.returncode != 0:
        raise RuntimeError((stderr or stdout or "angelo_dictate capture failed").strip())
    return partial_text


run_dictation_capture = _grant_guard.entry(run_dictation_capture)
