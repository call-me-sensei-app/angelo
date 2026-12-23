# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Authoritative read-only runtime readiness snapshot for coding agents, CLI, and UI (v3.3.0).

Purely side-effect-free: never initiates downloads, opens microphones/cameras, binds network
ports, or bypasses ``grant_guard``. Powers:
- ``angelo_query`` ``SYSTEM_READINESS`` (coding-agent on-demand inspection)
- ``capabilities_host._runtime_facts()`` (build & runtime discovery)
- ``scripts/angelo/pack_optional_components.py status --json`` (headless CI / automation)
"""

import os
from pathlib import Path
import sys

from . import (
    component_packs_download as packs_dl,
    component_packs_spec as packs_spec,
    mocap_backends,
    platform_features,
    update_feed,
    voice_backends,
)

READINESS_DOMAINS = ("components", "render_backends", "voice", "dictation", "mocap")


def _disk_bytes(folder, kind, pack_id):
    receipt = packs_spec._read_receipt(folder, kind, pack_id)
    if not receipt or folder is None:
        return 0
    troot = (
        packs_spec.locales_dir(base=folder)
        if kind == "locales"
        else packs_spec.cycles_lib_dir(base=folder, series=receipt.get("blender_series") or None)
    )
    total = 0
    for rel in receipt.get("files") or ():
        safe = packs_spec.safe_archive_member(rel, kind)
        if safe and troot:
            try:
                total += (Path(troot) / safe).stat().st_size
            except OSError:
                pass
    return total


def components_readiness(*, environ=None, base=None, platform=None, platform_key=None):
    """Read-only inventory of optional UI Language and Cycles GPU Kernel packs."""
    plat = str(sys.platform if platform is None else platform).lower()
    pkey = platform_key or update_feed.platform_key()
    offline = packs_spec.offline_mode(environ=environ)
    folder = Path(base) if base is not None else packs_spec.root(environ=environ)
    manifest_error = ""
    try:
        manifest = packs_spec.load_local_manifest(environ=environ)
    except Exception as exc:  # noqa: BLE001
        manifest = {"schema": 1, "version": "", "blender_series": "", "signed": False, "locales": {}, "gpu": {}}
        manifest_error = str(exc)

    locales_map = manifest.get("locales") or {}
    installed_locales, missing_locales = [], []
    for code in sorted(locales_map):
        st = packs_dl.status("locales", code, manifest=manifest, base=base, environ=environ)
        item = {
            "id": code,
            "phase": st["phase"],
            "download_bytes": int(locales_map[code]["size"]),
            "disk_bytes": _disk_bytes(folder, "locales", code) if st["phase"] == "ready" else 0,
        }
        if st["phase"] in {"ready", "bundled"}:
            installed_locales.append(item)
        else:
            if st.get("error_code"):
                item["error_code"] = st["error_code"]
            missing_locales.append(item)

    gpu_map = (manifest.get("gpu") or {}).get(pkey) or {}
    gpu_packs = []
    for pid in ("cuda", "hip"):
        entry = gpu_map.get(pid)
        st = packs_dl.status("gpu", pid, manifest=manifest, base=base, platform=plat,
                             platform_key=pkey, environ=environ)
        meta = packs_spec.GPU_PACK_META.get(pid, {})
        gpu_packs.append({
            "id": pid,
            "label": meta.get("label", pid.upper()),
            "phase": st["phase"],
            "download_bytes": int(entry["size"]) if entry else 0,
            "disk_bytes": _disk_bytes(folder, "gpu", pid) if st["phase"] == "ready" else 0,
            "error_code": st.get("error_code") or "",
            "requires_user_action": st["phase"] not in {"bundled", "ready", "unavailable"},
        })

    return {
        "platform": plat,
        "platform_key": pkey,
        "offline": offline,
        "manifest_version": manifest.get("version") or "",
        "blender_series": manifest.get("blender_series") or packs_spec.current_blender_series(),
        "manifest_signed": bool(manifest.get("signed")),
        "manifest_error": manifest_error,
        "os_locale": packs_spec.detect_os_locale(environ=environ),
        "locales_installed_count": len(installed_locales),
        "locales_available_count": len(locales_map),
        "locales_installed": [x["id"] for x in installed_locales],
        "locales_missing_sample": [x["id"] for x in missing_locales[:12]],
        "gpu_packs": gpu_packs,
        "ui_location": "Preferences > System > Optional Components",
        "cli_command": "angelo --background --python-expr \"import json; from angelo_agent import system_readiness; print(json.dumps(system_readiness.components_readiness()))\"",
    }


def render_backends_readiness(*, scene=None, preferences=None, environ=None, platform=None, platform_key=None):
    """Read-only Cycles GPU backend & kernel readiness report with stable reason codes."""
    plat = str(sys.platform if platform is None else platform).lower()
    pkey = platform_key or update_feed.platform_key()
    offline = packs_spec.offline_mode(environ=environ)
    try:
        manifest = packs_spec.load_local_manifest(environ=environ)
    except Exception:  # noqa: BLE001
        manifest = {"locales": {}, "gpu": {}}
    gpu_vendors = (manifest.get("gpu") or {}).get(pkey) or {}

    backends = {}
    if plat == "darwin":
        backends["METAL"] = {"kernel_ready": True, "reason_code": "BUNDLED", "requires_user_action": False}
    else:
        for bname, pid in (("CUDA", "cuda"), ("OPTIX", "cuda"), ("HIP", "hip")):
            installed = packs_spec.gpu_pack_installed(pid, platform=plat, environ=environ,
                                                      manifest=manifest, platform_key=pkey)
            in_manifest = pid in gpu_vendors
            if installed:
                code, needs_action = "READY", False
            elif in_manifest and offline:
                code, needs_action = "OFFLINE_PACK_MISSING", True
            elif in_manifest:
                code, needs_action = "GPU_KERNEL_PACK_MISSING", True
            else:
                code, needs_action = "NOT_INSTALLED", False
            backends[bname] = {
                "kernel_ready": installed,
                "reason_code": code,
                "required_pack": f"gpu:{pid}" if in_manifest else "",
                "download_bytes": int(gpu_vendors[pid]["size"]) if in_manifest else 0,
                "cpu_fallback_available": True,
                "requires_user_action": needs_action,
                "ui_location": "Preferences > System > Cycles Render Devices",
            }
        backends["ONEAPI"] = {"kernel_ready": True, "reason_code": "BUNDLED", "requires_user_action": False}

    scene_facts = {}
    if scene is not None:
        try:
            from angelo_render_device import facts as rd_facts
            scene_facts = rd_facts(scene, preferences) or {}
        except Exception:  # noqa: BLE001
            scene_facts = {}
    return {
        "platform": plat,
        "offline": offline,
        "backends": backends,
        "scene_render_device": scene_facts,
        "ui_location": "Preferences > System > Cycles Render Devices",
    }


def voice_readiness(*, platform=None, environ=None):
    """Read-only realtime voice capture & playback readiness (never opens a microphone)."""
    plat = voice_backends._norm_platform(platform)
    probe = voice_backends.probe_audio_backends(platform=plat, environ=environ)
    supported = platform_features.supported("voice", plat)
    if not supported:
        reason = "UNSUPPORTED_PLATFORM"
    elif probe["ready"]:
        reason = "READY"
    else:
        reason = "AUDIO_BACKEND_MISSING"
    return {
        "platform": plat,
        "supported": supported,
        "ready": bool(supported and probe["ready"]),
        "active_backend": probe["active"],
        "ffmpeg_available": bool(probe["ffmpeg"]),
        "sounddevice_available": bool(probe["sounddevice"]),
        "reason_code": reason,
        "requires_user_action": not bool(supported and probe["ready"]),
        "ui_location": "Angelo Chat > Voice (Preferences > Experimental voice)",
    }


def dictation_readiness(*, platform=None, environ=None):
    """Read-only on-device dictation engine availability report."""
    probe = voice_backends.probe_dictation_engines(platform=platform, environ=environ)
    any_ready = any(e["available"] for e in probe["engines"])
    return {
        "platform": probe["platform"],
        "ready": any_ready,
        "preferred_engine": probe["preferred"],
        "offline": packs_spec.offline_mode(environ=environ),
        "reason_code": "READY" if any_ready else "DICTATION_ENGINE_MISSING",
        "engines": [
            {"id": e["id"], "label": e["label"], "available": e["available"], "detail": e["detail"]}
            for e in probe["engines"]
        ],
        "ui_location": "Angelo Chat > Voice Dictation",
    }


def mocap_readiness(*, platform=None, environ=None):
    """Read-only facial & body MoCap backend + active stream/sandbox status (never opens a camera)."""
    try:
        from . import face_webcam_mocap
        probe = face_webcam_mocap.probe_webcam_backends()
    except Exception:  # noqa: BLE001
        probe = mocap_backends.probe_mocap_backends(platform=platform, environ=environ)
    sandbox = {"active": False, "source": "none", "armature": "", "endpoint": "", "packets": 0, "last_error": ""}
    try:
        from . import vrm_sandbox
        sandbox = vrm_sandbox.sandbox_status()
    except Exception:  # noqa: BLE001
        pass
    webcam_ready = any(b.get("available") for b in (probe.get("webcam_backends") or ()))
    return {
        "platform": str(sys.platform if platform is None else platform).lower(),
        "webcam_ready": webcam_ready,
        "stream_protocols_ready": True,
        "reason_code": "READY" if webcam_ready else "STREAMS_ONLY_NO_WEBCAM_BACKEND",
        "webcam_backends": [
            {"id": b["id"], "label": b["label"], "available": bool(b["available"]), "detail": b["detail"]}
            for b in (probe.get("webcam_backends") or ())
        ],
        "stream_presets": [
            {"port": p["port"], "name": p["name"], "description": p["description"]}
            for p in (probe.get("stream_presets") or ())
        ],
        "active_sandbox": sandbox,
        "ui_location": "3D Viewport > VRM Sidebar > Live VTuber & MoCap",
    }


def snapshot(domains=None, *, scene=None, preferences=None, environ=None, platform=None, platform_key=None):
    """Return bounded, side-effect-free readiness snapshot across requested domains."""
    wanted = list(READINESS_DOMAINS) if not domains else [d for d in domains if d in READINESS_DOMAINS]
    out = {"read_only": True, "domains": wanted}
    if "components" in wanted:
        out["components"] = components_readiness(environ=environ, platform=platform, platform_key=platform_key)
    if "render_backends" in wanted:
        out["render_backends"] = render_backends_readiness(
            scene=scene, preferences=preferences, environ=environ, platform=platform, platform_key=platform_key,
        )
    if "voice" in wanted:
        out["voice"] = voice_readiness(platform=platform, environ=environ)
    if "dictation" in wanted:
        out["dictation"] = dictation_readiness(platform=platform, environ=environ)
    if "mocap" in wanted:
        out["mocap"] = mocap_readiness(platform=platform, environ=environ)
    return out


def compact_capabilities_summary():
    """Lightweight summary embedded in ``capabilities_host._runtime_facts()``."""
    comp = components_readiness()
    v = voice_readiness()
    d = dictation_readiness()
    missing_gpu = [g["id"] for g in comp["gpu_packs"] if g["requires_user_action"]]
    return {
        "optional_components": {
            "offline": comp["offline"],
            "missing_gpu_packs": missing_gpu,
            "locales_installed": comp["locales_installed_count"],
            "locales_available": comp["locales_available_count"],
        },
        "voice_ready": v["ready"],
        "voice_backend": v["active_backend"],
        "dictation_preferred": d["preferred_engine"],
        "mocap_streams": ["livelink", "ifacialmocap", "vmc", "openseeface", "rokoko"],
        "inspect_with": "angelo_query(kind='SYSTEM_READINESS')",
    }
