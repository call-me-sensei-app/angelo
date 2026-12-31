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
    unreal_render_math,
    update_feed,
    voice_backends,
)

READINESS_DOMAINS = ("components", "render_backends", "voice", "dictation", "mocap", "workspace_focus")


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


def _lidar_laz_available():
    try:
        from .studios.lidar_scan.solver import has_laz_backend
        return bool(has_laz_backend())
    except Exception:  # noqa: BLE001
        return False


def _cad_bim_backends():
    occt_ok = False
    try:
        from . import cad_occt_backend
        occt_ok = bool(cad_occt_backend.available())
    except Exception:  # noqa: BLE001
        occt_ok = False
    dwg_convs = []
    try:
        from . import cad_nurbs_binary
        dwg_convs = [name for name, _ in cad_nurbs_binary.detect_dwg_converters()]
    except Exception:  # noqa: BLE001
        dwg_convs = []
    try:
        import importlib.util
        has_ifcopenshell = importlib.util.find_spec("ifcopenshell") is not None
        has_rhino3dm = importlib.util.find_spec("rhino3dm") is not None
    except Exception:  # noqa: BLE001
        has_ifcopenshell, has_rhino3dm = False, False
    return {
        "occt_step_iges": {
            "available": occt_ok,
            "detail": "Optional OpenCASCADE (angelo_occt) native STEP/IGES B-Rep tessellator (pure-Python STEP/IGES works built-in).",
        },
        "ifc_bim": {
            "available": True,
            "ifcopenshell_installed": has_ifcopenshell,
            "detail": "Built-in IFC2x3/IFC4/IFC4.3 parser (up to 512 MiB, welded shells, opening cuts, Revit Family/Type instancing).",
        },
        "dwg_converters": {
            "available": bool(dwg_convs),
            "installed": dwg_convs,
            "detail": "Optional external binary DWG converters (dwg2dxf, ODAFileConverter, dwgread); ASCII DXF assembly import works built-in.",
        },
        "rhino_3dm": {
            "available": True,
            "rhino3dm_installed": has_rhino3dm,
            "detail": "Built-in OpenNURBS .3dm v2-v8 decoder (+ optional rhino3dm per-object/layer assembly fastpath).",
        },
    }


def _memory_pressure_summary():
    try:
        from . import gui_memory_guard
        return gui_memory_guard.memory_pressure_snapshot()
    except Exception:  # noqa: BLE001
        return {"pressure": "UNKNOWN"}


def _treegen_native_info():
    try:
        from .studios.treegen.native import native_status
        st = native_status() or {}
        return {
            "available": bool(st.get("available")),
            "species_count": int(st.get("species_count", 0)),
            "detail": (
                f"Native C++23 TreeGen botany library (ProcThreeTree v2.25.0, {int(st.get('species_count', 0))} species + turf/soil/ocean PBR)."
                if st.get("available")
                else str(st.get("error") or "bf_intern_angelo_treegen shared library not loaded")
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "species_count": 0, "detail": str(exc)}


def _crowd_rvo_native_info():
    try:
        from .gpu_sim_native_bridge import gpu_sim_backend_info
        info = gpu_sim_backend_info() or {}
        avail = bool(info.get("available"))
        backend = str(info.get("recommended_backend") or ("CPU" if avail else "NUMPY"))
        return avail, backend
    except Exception:  # noqa: BLE001
        return False, "NUMPY"


def _exact_ipc_physics_info():
    try:
        from .ipc_physics_bridge import ipc_backend_info
        info = ipc_backend_info() or {}
        avail = bool(info.get("available"))
        hair_avail = bool(info.get("hair_available"))
        dev = str(info.get("recommended_device") or ("cpu" if avail else "unavailable"))
        hair_dev = str(info.get("recommended_hair_device") or ("cpu" if hair_avail else "unavailable"))
        devs_raw = info.get("devices") or {}
        device_names = dict(devs_raw) if isinstance(devs_raw, dict) else {}
        return {
            "available": avail,
            "hair_available": hair_avail,
            "recommended_device": dev,
            "recommended_hair_device": hair_dev,
            "has_gpu": bool(info.get("has_gpu")),
            "has_metal": bool(info.get("has_metal")),
            "has_cuda": bool(info.get("has_cuda")),
            "gpu_name": str(info.get("gpu_name") or ""),
            "devices": list(devs_raw),
            "device_names": device_names,
            "hair_devices": list(info.get("hair_devices") or ()),
            "preparing": bool(info.get("preparing")),
            "capabilities": {
                "gpu_fabric_viscosity": False,
                "gpu_weighted_filling": False,
                "hair_gpu_cuda_only": True,
            },
            "version": str(info.get("version") or ""),
            "detail": (
                "Native C++20/Metal/CUDA Exact IPC Cloth, Volumetric Finite-Cell Soft-Body, Ideal-Gas Inflatable "
                "& Direct Banded O(N) Cosserat Hair (CUDA on Windows/Linux, multi-threaded CPU SIMD on all OSes) "
                "compiled inside bf_intern_angelo_deformable."
                if avail
                else str(
                    info.get("trouble")
                    or info.get("error")
                    or "Exact IPC cloth/hair symbols not loaded in bf_intern_angelo_deformable"
                )
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False, "hair_available": False,
            "recommended_device": "unavailable", "recommended_hair_device": "unavailable",
            "has_gpu": False, "has_metal": False, "has_cuda": False, "gpu_name": "",
            "devices": [], "device_names": {}, "hair_devices": [], "preparing": False,
            "capabilities": {"gpu_fabric_viscosity": False, "gpu_weighted_filling": False, "hair_gpu_cuda_only": True},
            "version": "", "detail": str(exc),
        }


def _jolt_rigid_body_info():
    try:
        from .jolt_physics_bridge import jolt_backend_public_info
        info = jolt_backend_public_info() or {}
        avail = bool(info.get("available"))
        ver = str(info.get("version") or "")
        dbl = bool(info.get("double_precision"))
        det = bool(info.get("deterministic"))
        threads = int(info.get("cpu_threads") or 0)
        abi = int(info.get("abi_version") or 0)
        prec_s = "double-precision" if dbl else "single-precision"
        det_s = "deterministic" if det else "non-deterministic"
        return {
            "available": avail,
            "abi_version": abi,
            "version": ver,
            "double_precision": dbl,
            "deterministic": det,
            "cpu_threads": threads,
            "max_bodies_supported": int(info.get("max_bodies_supported") or 0),
            "detail": (
                f"Native multi-threaded {prec_s} {det_s} Jolt {ver} (ABI v{abi}, {threads}T) rigid-body, "
                "constraint & bonded structural destruction solver compiled inside bf_intern_angelo_jolt "
                "(macOS/Windows/Linux)."
                if avail
                else str(info.get("error") or "bf_intern_angelo_jolt shared library not loaded")
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False, "abi_version": 0, "version": "", "double_precision": False,
            "deterministic": False, "cpu_threads": 0, "max_bodies_supported": 0,
            "detail": str(exc),
        }


def _sparse_apic_fluid_info():
    try:
        from .gpu_sim_apic_fluid_bridge import apic_backend_summary
        info = apic_backend_summary() or {}
        avail = bool(info.get("available"))
        return {
            **info,
            "detail": (
                "Native C++17 + Apple Metal / NVIDIA CUDA / AMD HIP Sparse 8x8x8-Tiled APIC Liquid (up to 5M particles, "
                "GPU SSOR-PCG / CPU MGPCG pressure + free-surface capillary tension, continuous pour inflow, animated .usdc "
                "Marching Cubes with native velocities, 3-part Fresnel surface bubbles) & BFECC/MacCormack Steam compiled "
                "inside bf_intern_angelo_gpu_sim (Intel oneAPI uses parallel CPU in AUTO / refuses explicit ONEAPI)."
                if avail
                else "Sparse-Tiled APIC / BFECC Steam symbols not loaded in bf_intern_angelo_gpu_sim"
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "recommended_backend": "NUMPY",
            "apic_backends": ["CPU"],
            "steam_backends": ["CPU"],
            "pressure_solver": "MGPCG",
            "max_particles": 5000000,
            "detail": str(exc),
        }


def _robust_weight_inpaint_info():
    try:
        from .weight_inpaint_solver import (
            weight_inpaint_graph_native_available,
            weight_inpaint_native_available,
        )
        avail = bool(weight_inpaint_native_available())
        graph_avail = bool(weight_inpaint_graph_native_available())
        return {
            "available": True,
            "native_accelerated": avail,
            "native_graph_available": graph_avail,
            "backend": "NATIVE_EIGEN_LDLT" if avail else "NUMPY",
            "fallback_backend": "NUMPY",
            "degraded": not avail,
            "detail": (
                "Native C++17 Eigen SimplicialLDLT harmonic skin weight inpainting solver compiled inside "
                "bf_intern_angelo_gpu_sim (cross-platform macOS/Windows/Linux, Cross-Shell double-wall "
                "coupling, Transfer/Inpaint masks & 3-stage Anatomy Guard)."
                if avail
                else "Native Eigen symbol unavailable; equilibrated pure-NumPy PCG fallback active."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "native_accelerated": False, "backend": "NUMPY", "degraded": True, "detail": str(exc)}


def _coupled_airflow_native_info():
    try:
        from .studios.airflow.bridge import airflow_backend_summary
        info = airflow_backend_summary() or {}
        avail = bool(info.get("available"))
        return {
            **info,
            "detail": (
                "Native C++17 + Apple Metal / NVIDIA CUDA / AMD HIP / Intel oneAPI staggered-MAC Two-Way Coupled Airflow solver "
                "(BFECC/RK2 advection, Fedkiw vorticity, RBGS-SOR pressure with thin-sheet permeability, exact "
                "equal-and-opposite cloth/hair momentum exchange, CONE/DISK/SLOT/MESH nozzles & AGAF cache) "
                "compiled inside bf_intern_angelo_gpu_sim."
                if avail
                else "Coupled Airflow symbols not loaded in bf_intern_angelo_gpu_sim"
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "recommended_backend": "CPU",
            "supports_two_way": False,
            "detail": str(exc),
        }


def _anyhair_volumetric_info():
    try:
        from .studios.anyhair.ctypes_abi import anyhair_backend_public_info
        info = anyhair_backend_public_info() or {}
        avail = bool(info.get("available"))
        return {**info, "detail": "Native C++20 volumetric hair/beard & Hair Cards v2 (bf_intern_angelo_anyhair, deterministic CPU BVH4 across macOS/Windows/Linux)." if avail else str(info.get("diagnostic") or "native_library_unavailable")}
    except Exception:  # noqa: BLE001
        return {"available": False, "groom_abi": 0, "cards_v2_abi": 0, "cpu_threads": 0, "detail": "native_library_probe_error"}


def _mars_acceleration_readiness(environ=None):
    """Read-only Mars-Shot (MARS-01..MARS-15) flags & native backend availability (NO_NUMPY_OK)."""
    import importlib
    def _probe(mod_name, attr, call_fn, default=False):
        try: return call_fn(getattr(importlib.import_module(f"{__package__}.{mod_name}"), attr))
        except Exception: return default  # noqa: BLE001
    flags = _probe("perf_flags", "snapshot", lambda fn: {k: v for k, v in fn(environ=environ).items() if k.startswith("ANGELO_MARS_")}, {})
    bvh_xpbd = bool(_probe("deformable_bvh_bridge", "_load_bvh_lib", lambda fn: fn() is not None, False))
    occt_ok = bool(_probe("cad_occt_backend", "available", lambda fn: bool(fn()), False))
    gpu_ok, gpu_be = _crowd_rvo_native_info()
    ms = _probe("mars_silicon_bridge", "silicon_capabilities", lambda fn: fn() or {}, {})
    dp = _probe("mars_speculative_draft", "detect_draft_backends", lambda fn: fn(environ=environ, timeout_ms=25, probe_defaults=False), {}) or {}
    return {
        "enabled_count": sum(1 for v in flags.values() if v), "total_flags": len(flags), "flags": flags,
        "native_bvh_xpbd": bvh_xpbd, "occt_brep": occt_ok, "gpu_sim": {"available": gpu_ok, "backend": gpu_be},
        "mars_silicon": {k: ms.get(k) for k in ("available", "forge_ready", "spatial_ready", "gpu_heap_ready", "backend_name", "unified_memory")},
        "speculative_draft": {"enabled": bool(dp.get("enabled", flags.get("ANGELO_MARS_SPECULATIVE_3D"))), "ready": bool(dp.get("ready")),
                              "active": (dp.get("active_backend") or {}).get("name"), "recommended_engines": list(dp.get("recommended_engines") or ())},
    }


def _jupiter_acceleration_readiness(environ=None):
    from . import perf_flags
    flags = {k: v for k, v in perf_flags.snapshot(environ=environ).items() if k.startswith("ANGELO_JUPITER_")}
    try:
        from . import jupiter_silicon_bridge
        return jupiter_silicon_bridge.jupiter_readiness(environ=environ)
    except Exception as exc:  # noqa: BLE001
        return {"enabled_count": sum(1 for v in flags.values() if v), "total_flags": len(flags), "flags": flags,
                "jupiter_silicon": {"available": False, "backend_name": "UNAVAILABLE"}, "probe_error": str(exc)}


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
        "optional_backends": {
            "lidar_laz": {
                "available": _lidar_laz_available(),
                "detail": "Optional laspy + lazrs/laszip backend for compressed .LAZ point clouds (.LAS 1.2-1.4, .XYZ, .PTS and .E57 inspect work built-in).",
            },
            **_cad_bim_backends(),
            "treegen_native": _treegen_native_info(),
            "crowd_rvo_native": (lambda _r: {
                "available": _r[0],
                "backend": _r[1],
                "detail": "Native Metal/CUDA/HIP/oneAPI/C++17 RVO2 crowd collision solver (bf_intern_angelo_gpu_sim); deterministic NumPy avoidance fallback always built-in.",
            })(_crowd_rvo_native_info()),
            "exact_ipc_physics": _exact_ipc_physics_info(),
            "jolt_rigid_body": _jolt_rigid_body_info(),
            "sparse_apic_fluid": _sparse_apic_fluid_info(),
            "robust_weight_inpaint": _robust_weight_inpaint_info(),
            "coupled_airflow_native": _coupled_airflow_native_info(),
            "anyhair_volumetric": _anyhair_volumetric_info(),
        },
        "memory_pressure": _memory_pressure_summary(),
        "mars": _mars_acceleration_readiness(environ=environ),
        "jupiter": _jupiter_acceleration_readiness(environ=environ),
        "ui_location": "Preferences > System > Optional Components",
        "cli_command": "angelo --background --python-expr \"import json; from angelo_agent import system_readiness; print(json.dumps(system_readiness.components_readiness()))\"",
    }


def unreal_render_readiness(*, scene=None, environ=None, platform=None, home=None):
    """Read-only availability report for Angelo's built-in Unreal 5.9 RenderEngine (``ANGELO_UNREAL``)."""
    plat = unreal_render_math.platform_key(platform)
    override = ""
    cfg = getattr(scene, "angelo_unreal_render", None) if scene is not None else None
    if cfg is not None:
        override = str(getattr(cfg, "executable_path", "") or "")
    exe, source, error = unreal_render_math.resolve_executable(
        override=override, platform=plat, environ=environ, home=home,
    )
    default_rhi = {"darwin": "METAL", "win32": "D3D12"}.get(plat, "VULKAN")
    return {
        "engine_id": "ANGELO_UNREAL",
        "engine_label": "Unreal 5.9",
        "shipped_in_angelo": True,
        "bundles_epic_binaries": False,
        "ready": bool(exe),
        "source": source,
        "executable_detected": bool(exe),
        "executable_name": Path(exe).name if exe else "",
        "default_rhi": default_rhi,
        "reason_code": "READY" if exe else "UNREAL_BINARY_MISSING",
        "requires_user_action": not bool(exe),
        "detail": "" if exe else error,
        "env_vars": ["ANGELO_UNREAL_RENDER_BIN", "ANGELO_UNREAL_ROOT"],
        "ui_location": "Render > Render Engine > Unreal 5.9 (Properties > Render > Unreal 5.9)",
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
        "unreal_render": unreal_render_readiness(scene=scene, environ=environ, platform=plat),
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


def mocap_readiness(*, platform=None, environ=None, fast=False):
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
    vid_probe = {}
    try:
        from .studios.mocap_studio.capture.worker.video_worker import probe_video_backends
        vid_probe = probe_video_backends(environ=environ, fast=fast)
    except Exception:  # noqa: BLE001
        vid_probe = {}
    gnm_head_ready = bool(vid_probe.get("gnm_head_ready", False))
    if not gnm_head_ready:
        try:
            from .studios.gnm_head.model import resolve_gnm_pack_status
            gnm_head_ready = bool(resolve_gnm_pack_status(verify_hash=False).get("installed"))
        except Exception:  # noqa: BLE001
            gnm_head_ready = False
    return {
        "platform": str(sys.platform if platform is None else platform).lower(),
        "webcam_ready": webcam_ready,
        "stream_protocols_ready": True,
        "multi_person_ready": True,
        "multicam_tto_ready": True,
        "c3d_import_ready": True,
        "vcam_ready": True,
        "video_capture_pack_ready": bool(vid_probe.get("video_capture_pack_installed")),
        "video_capture_runtime_ready": bool(vid_probe.get("video_capture_runtime_installed")),
        "video_capture_ready": bool(vid_probe.get("video_capture_ready")),
        "gnm_head_ready": gnm_head_ready,
        "gnm_body_ready": bool(vid_probe.get("gnm_body_ready")),
        "glr_small_ready": bool(vid_probe.get("glr_small_ready")),
        "protocols_ready": [
            "vmc", "rokoko_lz4", "xsens_mvn", "optitrack_natnet",
            "mocopi", "slimevr", "livelink", "openseeface", "companion_web",
        ],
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
        "ui_location": "Animator Pack > MoCap, Light Mixer > VCam, and VRM Sidebar > Live VTuber & MoCap",
    }


def workspace_focus_readiness(*, base_dir=None):
    """Read-only report of the user's active Workspace Focus discipline profile."""
    from . import workspace_focus
    return workspace_focus.focus_readiness_summary(base_dir=base_dir)


def snapshot(domains=None, *, scene=None, preferences=None, environ=None, platform=None, platform_key=None, verbose=True):
    """Return bounded, side-effect-free readiness snapshot across requested domains (concise when ``verbose=False``)."""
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
    if "workspace_focus" in wanted:
        out["workspace_focus"] = workspace_focus_readiness()
    if not verbose:
        from .headless_fast_path import compact_readiness_snapshot
        return compact_readiness_snapshot(out)
    return out


def _blend_compact_codec_ready():
    """Read-only availability probe for Angelo's .blend/.angelo codec dependencies (zstandard + numpy)."""
    import importlib.util

    has_zstd = importlib.util.find_spec("zstandard") is not None
    has_numpy = importlib.util.find_spec("numpy") is not None
    return bool(has_zstd and has_numpy)


def compact_capabilities_summary():
    """Lightweight summary embedded in ``capabilities_host._runtime_facts()``."""
    comp = components_readiness()
    v = voice_readiness()
    d = dictation_readiness()
    ur = unreal_render_readiness()
    mc = mocap_readiness(fast=True)
    wf = workspace_focus_readiness()
    missing_gpu = [g["id"] for g in comp["gpu_packs"] if g["requires_user_action"]]
    return {
        "optional_components": {
            "offline": comp["offline"],
            "missing_gpu_packs": missing_gpu,
            "locales_installed": comp["locales_installed_count"],
            "locales_available": comp["locales_available_count"],
        },
        "unreal_render_engine": {
            "engine_id": ur["engine_id"],
            "shipped_in_angelo": True,
            "ready": ur["ready"],
            "source": ur["source"],
            "default_rhi": ur["default_rhi"],
        },
        "voice_ready": v["ready"],
        "voice_backend": v["active_backend"],
        "dictation_preferred": d["preferred_engine"],
        "mocap_streams": [
            "livelink", "ifacialmocap", "vmc", "openseeface", "rokoko",
            "xsens_mvn", "optitrack_natnet", "mocopi", "slimevr", "companion_web",
        ],
        "mocap_multicam_tto": True,
        "mocap_video_capture_ready": bool(mc.get("video_capture_ready")),
        "gnm_body_ready": bool(mc.get("gnm_body_ready")),
        "lidar_laz_ready": _lidar_laz_available(),
        "treegen_native_ready": bool((comp.get("optional_backends") or {}).get("treegen_native", {}).get("available")),
        "treegen_species_count": int((comp.get("optional_backends") or {}).get("treegen_native", {}).get("species_count", 0)),
        "blend_compact_ready": _blend_compact_codec_ready(),
        "cad_bim_occt_ready": _cad_bim_backends()["occt_step_iges"]["available"],
        "mars_enabled_count": int((comp.get("mars") or {}).get("enabled_count", 0)),
        "mars_silicon_backend": str(((comp.get("mars") or {}).get("mars_silicon") or {}).get("backend_name") or "UNAVAILABLE"),
        "jupiter_silicon_backend": str(((comp.get("jupiter") or {}).get("jupiter_silicon") or {}).get("backend_name") or "UNAVAILABLE"),
        "matsynth_native_shaders_ready": _matsynth_shaders_ready(),
        "snow_tracks_gpu_ready": _snow_tracks_native_ready(),
        "exact_ipc_physics_ready": bool((comp.get("optional_backends") or {}).get("exact_ipc_physics", {}).get("available")),
        "exact_ipc_device": str((comp.get("optional_backends") or {}).get("exact_ipc_physics", {}).get("recommended_device") or "unavailable"),
        "jolt_rigid_body_ready": bool((comp.get("optional_backends") or {}).get("jolt_rigid_body", {}).get("available")),
        "jolt_cpu_threads": int((comp.get("optional_backends") or {}).get("jolt_rigid_body", {}).get("cpu_threads") or 0),
        "sparse_apic_fluid_ready": bool((comp.get("optional_backends") or {}).get("sparse_apic_fluid", {}).get("available")),
        "sparse_apic_backend": str((comp.get("optional_backends") or {}).get("sparse_apic_fluid", {}).get("recommended_backend") or "NUMPY"),
        "robust_weight_inpaint_ready": bool((comp.get("optional_backends") or {}).get("robust_weight_inpaint", {}).get("available")),
        "robust_weight_inpaint_backend": str((comp.get("optional_backends") or {}).get("robust_weight_inpaint", {}).get("backend") or "NUMPY"),
        "coupled_airflow_ready": bool((comp.get("optional_backends") or {}).get("coupled_airflow_native", {}).get("available")),
        "coupled_airflow_backend": str((comp.get("optional_backends") or {}).get("coupled_airflow_native", {}).get("recommended_backend") or "CPU"),
        "anyhair_volumetric_ready": bool((comp.get("optional_backends") or {}).get("anyhair_volumetric", {}).get("available")),
        "anyhair_cpu_threads": int((comp.get("optional_backends") or {}).get("anyhair_volumetric", {}).get("cpu_threads") or 0),
        "memory_pressure": _memory_pressure_summary().get("pressure", "UNKNOWN"),
        "workspace_focus": {"primary": wf["primary"], "secondary": wf["secondary"], "configured": wf["configured"]},
        "inspect_with": 'angelo_query(queries=[{"kind": "SYSTEM_READINESS"}])',
    }


def _matsynth_shaders_ready():
    try:
        from .matsynth_pbr import native_matsynth_nodes_available
        return bool(native_matsynth_nodes_available().get("available"))
    except Exception:  # noqa: BLE001
        return False


def _snow_tracks_native_ready():
    try:
        from .gpu_sim_v41_bridge import snow_tracks_native_available
        return bool(snow_tracks_native_available())
    except Exception:  # noqa: BLE001
        return False
