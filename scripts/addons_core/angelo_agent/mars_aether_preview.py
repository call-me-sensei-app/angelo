# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-06 (AETHER-TRACE): Cross-platform ultra-fast Cycles neural preview & frame telemetry.

Gated behind ``perf_flags.mars_aether_preview()`` (``ANGELO_MARS_AETHER_PREVIEW``).
Zero top-level ``bpy`` import; 100% parity across macOS (Metal / OIDN-GPU / MetalFX),
Windows (OptiX / CUDA / DLSS-RR / HIP / oneAPI / OIDN), and Linux (OptiX / CUDA /
DLSS-RR / HIP / oneAPI / OIDN), with CPU OIDN fallback. Final F12 / deliverable renders
are explicitly forbidden here and always keep 100% bit-exact Stock Blender Cycles parity.
"""

import contextlib, math, os, struct, sys, time, zlib  # noqa: E401
from pathlib import Path

try:
    import numpy as np
except ImportError:  # pragma: no cover - stdlib host MCP import (NO_NUMPY_OK)
    np = None

from . import headless_gpu_probe, perf_flags

ALLOWED_PURPOSES = frozenset({"VIEW", "HYDRA_CONTACT_SHEET", "DIFF_LOOKDEV", "PREVIEW"})
FORBIDDEN_PURPOSES = frozenset({"FINAL", "F12", "DELIVERABLE", "PRODUCTION"})

_PLATFORM_BACKENDS = {"darwin": ("METAL",), "win32": ("OPTIX", "CUDA", "HIP", "ONEAPI"), "linux": ("OPTIX", "CUDA", "HIP", "ONEAPI")}
_ALL_GPU_BACKENDS = frozenset({"METAL", "OPTIX", "CUDA", "HIP", "ONEAPI"})
_NVIDIA_BACKENDS = frozenset({"OPTIX", "CUDA"})

QUALITY_PROFILES = {
    "ULTRA_FAST": {
        "samples": 2, "use_adaptive_sampling": True, "adaptive_threshold": 0.20, "adaptive_min_samples": 1,
        "use_denoise_early_stop": True, "max_bounces": 2, "diffuse_bounces": 1, "glossy_bounces": 1,
        "transmission_bounces": 2, "transparent_max_bounces": 4, "volume_bounces": 0,
        "caustics_reflective": False, "caustics_refractive": False,
        "use_fast_gi": True, "fast_gi_method": "REPLACE", "ao_bounces_render": 1, "use_persistent_data": True,
        "denoising_prefilter": "FAST", "denoising_quality": "FAST", "preview_denoising_upscale_quality": "PERFORMANCE",
    },
    "FAST": {
        "samples": 4, "use_adaptive_sampling": True, "adaptive_threshold": 0.15, "adaptive_min_samples": 2,
        "use_denoise_early_stop": True, "max_bounces": 4, "diffuse_bounces": 2, "glossy_bounces": 2,
        "transmission_bounces": 4, "transparent_max_bounces": 6, "volume_bounces": 0,
        "caustics_reflective": False, "caustics_refractive": False,
        "use_fast_gi": True, "fast_gi_method": "REPLACE", "ao_bounces_render": 2, "use_persistent_data": True,
        "denoising_prefilter": "FAST", "denoising_quality": "FAST", "preview_denoising_upscale_quality": "PERFORMANCE",
    },
    "BALANCED": {
        "samples": 12, "use_adaptive_sampling": True, "adaptive_threshold": 0.06, "adaptive_min_samples": 4,
        "use_denoise_early_stop": True, "max_bounces": 6, "diffuse_bounces": 3, "glossy_bounces": 3,
        "transmission_bounces": 6, "transparent_max_bounces": 8, "volume_bounces": 1,
        "caustics_reflective": False, "caustics_refractive": False,
        "denoising_prefilter": "FAST", "denoising_quality": "BALANCED", "preview_denoising_upscale_quality": "BALANCED",
    },
}

_MAX_PNG_DIM = 16384
_MAX_PNG_IDAT_BYTES = 64 * 1024 * 1024
_TELEMETRY_MAX_PIXELS = 262_144


def _norm_platform(platform=None):
    raw = str(sys.platform if platform is None else platform).strip().lower()
    return "darwin" if (raw.startswith("darwin") or raw in ("mac", "macos")) else ("win32" if raw.startswith("win") else "linux")


def _rna_enum_ids(obj, prop_name):
    """Return frozenset of RNA enum identifiers for ``obj.<prop_name>`` (empty if unknown)."""
    props = getattr(getattr(obj, "bl_rna", None), "properties", None) if obj is not None else None
    if props is None: return frozenset()
    try: prop = props.get(prop_name) if callable(getattr(props, "get", None)) else props[prop_name]
    except (KeyError, TypeError, IndexError): return frozenset()
    raw_items = getattr(prop, "enum_items", None)
    if raw_items is None: return frozenset()
    return frozenset(ident.upper() for item in raw_items
                     if isinstance((ident := item if isinstance(item, str) else getattr(item, "identifier", None)), str) and ident)


def _cycles_prefs_from_addons(root):
    addons = getattr(root, "addons", None)
    if addons is None: return None
    for probe in (lambda: addons.get("cycles"), lambda: addons["cycles"]):
        try:
            addon = probe()
            if addon is not None and getattr(addon, "preferences", None) is not None: return addon.preferences
        except Exception: pass  # noqa: BLE001
    return None


def _extract_cycles_prefs(scene, preferences, plat):
    """Locate CyclesPreferences from explicit arg, scene hook, or live bpy on same OS."""
    for cand in (preferences, getattr(scene, "cycles_preferences", None), getattr(scene, "_cycles_preferences", None)):
        if cand is None: continue
        if hasattr(cand, "compute_device_type") or hasattr(cand, "devices"): return cand
        if (found := _cycles_prefs_from_addons(cand)) is not None: return found
    if preferences is None and plat == _norm_platform(sys.platform):
        return _cycles_prefs_from_addons(getattr(getattr(sys.modules.get("bpy"), "context", None), "preferences", None))
    return None


def _detect_gpu_backend(scene, preferences, plat, cpu_only, explicit_backend):
    """Resolve active Cycles backend (``METAL|OPTIX|CUDA|HIP|ONEAPI|CPU``) cross-platform."""
    allowed = _PLATFORM_BACKENDS[plat]
    if cpu_only:
        return "CPU"
    if explicit_backend:
        b = str(explicit_backend).strip().upper()
        return b if b in allowed else "CPU"
    cycles = getattr(scene, "cycles", None)
    dev_mode = str(getattr(cycles, "device", "GPU") or "GPU").strip().upper()
    if dev_mode == "CPU":
        return "CPU"
    prefs = _extract_cycles_prefs(scene, preferences, plat)
    if prefs is not None:
        cdt = str(getattr(prefs, "compute_device_type", "") or "").strip().upper()
        devices = list(getattr(prefs, "devices", ()) or ())
        active = [
            str(getattr(d, "type", "")).upper()
            for d in devices
            if bool(getattr(d, "meets_driver_requirement", True)) and bool(getattr(d, "use", True))
        ]
        if cdt in allowed and (not devices or cdt in active):
            return cdt
        for candidate in allowed:
            if candidate in active:
                return candidate
        if cdt == "NONE":
            return "CPU"
    if plat == "darwin":
        return "METAL"
    denoiser_ids, preview_ids = _rna_enum_ids(cycles, "denoiser"), _rna_enum_ids(cycles, "preview_denoiser")
    if "DLSS" in denoiser_ids or "OPTIX" in denoiser_ids or "OPTIX" in preview_ids:
        return "OPTIX"
    return "CUDA" if dev_mode == "GPU" else "CPU"


def _select_neural_denoiser(cycles, backend, plat, cpu_only, has_dlss=None, purpose_norm="PREVIEW"):
    """Choose best cross-platform neural denoiser & upscaler given backend + Cycles RNA."""
    denoiser_ids, preview_ids, pass_ids = _rna_enum_ids(cycles, "denoiser"), _rna_enum_ids(cycles, "preview_denoiser"), _rna_enum_ids(cycles, "denoising_input_passes")
    passes = "ALBEDO_NORMAL" if ("ALBEDO_NORMAL" in pass_ids and "RGB_ALBEDO_NORMAL" not in pass_ids) else "RGB_ALBEDO_NORMAL"
    is_gpu = (not cpu_only) and (backend in _ALL_GPU_BACKENDS)
    dlss_avail = bool(("DLSS" in denoiser_ids or "DLSS" in preview_ids) if has_dlss is None else has_dlss)
    wants_dlss = dlss_avail and purpose_norm in ("VIEW", "HYDRA_CONTACT_SHEET", "DIFF_LOOKDEV")

    if is_gpu and plat in ("win32", "linux") and backend in _NVIDIA_BACKENDS:
        if "DLSS" in denoiser_ids and has_dlss is not False:
            return "DLSS", True, passes, "DLSS_RR", "DLSS_RR", "DLSS", "DLSS", True
        if "OPTIX" in denoiser_ids or (not denoiser_ids and backend == "OPTIX"):
            preview_dn = "DLSS" if ("DLSS" in preview_ids and has_dlss is not False) else "OPTIX"
            upscaler = "DLSS_RR" if preview_dn == "DLSS" else "NONE"
            return "OPTIX", True, passes, "OPTIX", upscaler, preview_dn, ("DLSS" if wants_dlss else "OPTIX"), dlss_avail
        return "OPENIMAGEDENOISE", True, passes, f"OIDN_GPU_{backend}", "NONE", "OPENIMAGEDENOISE", ("DLSS" if wants_dlss else "OPENIMAGEDENOISE"), dlss_avail
    if is_gpu and backend in _ALL_GPU_BACKENDS:
        upscaler = "METALFX" if (plat == "darwin" and backend == "METAL") else "NONE"
        return "OPENIMAGEDENOISE", True, passes, f"OIDN_GPU_{backend}", upscaler, "OPENIMAGEDENOISE", "OPENIMAGEDENOISE", False
    return "OPENIMAGEDENOISE", False, passes, "OIDN_CPU", "NONE", "OPENIMAGEDENOISE", "OPENIMAGEDENOISE", False


def _inactive_config(quality_norm, purpose_norm, plat, *, disabled, reason):
    return {
        "enabled": False, "disabled": bool(disabled), "reason": reason,
        "quality": quality_norm, "purpose": purpose_norm, "platform": plat,
        "backend": "NONE", "gpu": False, "denoiser": "NONE", "denoiser_preference": "NONE",
        "has_dlss": False, "denoising_use_gpu": False, "accelerator": "NONE", "upscaler": "NONE",
        "settings": {}, "render_settings": {},
    }


def select_aether_preview_config(
    scene, *, quality="FAST", platform=None, environ=None,
    preferences=None, backend=None, resolution=None, purpose="PREVIEW",
    file_format=None, has_dlss=None,
):
    """Select cross-platform ultra-fast Cycles neural preview profile without mutating ``scene``."""
    purpose_norm = str(purpose or "PREVIEW").strip().upper()
    if purpose_norm in FORBIDDEN_PURPOSES:
        raise ValueError(
            f"AETHER-TRACE preview is forbidden for purpose={purpose_norm!r}; "
            "final F12/deliverable renders must keep Stock Blender Cycles parity"
        )
    quality_norm = str(quality or "FAST").strip().upper()
    if quality_norm not in QUALITY_PROFILES:
        raise ValueError(f"Unsupported AETHER-TRACE quality {quality!r}; expected one of {sorted(QUALITY_PROFILES)}")

    plat = _norm_platform(platform)
    if not perf_flags.mars_aether_preview(environ):
        return _inactive_config(quality_norm, purpose_norm, plat, disabled=True, reason="flag_off")
    engine = getattr(getattr(scene, "render", None), "engine", "CYCLES") if scene is not None else "CYCLES"
    if str(engine).upper() != "CYCLES":
        return _inactive_config(quality_norm, purpose_norm, plat, disabled=False, reason=f"non_cycles_engine:{engine}")

    cycles = getattr(scene, "cycles", None)
    cpu_only = bool(headless_gpu_probe.cpu_only_override(environ))
    detected = _detect_gpu_backend(scene, preferences, plat, cpu_only, backend)
    denoiser, use_gpu, passes, accel, upscaler, preview_dn, dn_pref, dlss_avail = _select_neural_denoiser(
        cycles, detected, plat, cpu_only, has_dlss=has_dlss, purpose_norm=purpose_norm,
    )
    prof = QUALITY_PROFILES[quality_norm]
    settings = {
        "samples": int(prof["samples"]), "use_adaptive_sampling": bool(prof["use_adaptive_sampling"]),
        "adaptive_threshold": float(prof["adaptive_threshold"]), "adaptive_min_samples": int(prof["adaptive_min_samples"]),
        "use_denoising": True, "denoiser": denoiser, "denoising_use_gpu": bool(use_gpu),
        "denoising_input_passes": passes, "denoising_prefilter": prof["denoising_prefilter"],
        "denoising_quality": prof["denoising_quality"], "max_bounces": int(prof["max_bounces"]),
        "diffuse_bounces": int(prof["diffuse_bounces"]), "glossy_bounces": int(prof["glossy_bounces"]),
        "transmission_bounces": int(prof["transmission_bounces"]),
        "transparent_max_bounces": int(prof["transparent_max_bounces"]),
        "volume_bounces": int(prof["volume_bounces"]),
        "caustics_reflective": False, "caustics_refractive": False,
    }
    for fk in ("use_fast_gi", "fast_gi_method", "ao_bounces_render"):
        if fk in prof: settings[fk] = prof[fk]
    if cycles is None or hasattr(cycles, "use_denoise_early_stop"):
        settings["use_denoise_early_stop"] = bool(prof["use_denoise_early_stop"])
    if cycles is not None and hasattr(cycles, "preview_denoiser"):
        preview_ids = _rna_enum_ids(cycles, "preview_denoiser")
        if not preview_ids or preview_dn in preview_ids:
            settings["preview_denoiser"] = preview_dn
    if cycles is not None and hasattr(cycles, "preview_denoising_upscale_quality") and upscaler == "DLSS_RR":
        settings["preview_denoising_upscale_quality"] = prof["preview_denoising_upscale_quality"]

    render_settings = {"use_persistent_data": True} if prof.get("use_persistent_data") else {}
    if resolution is not None:
        if not isinstance(resolution, (tuple, list)) or len(resolution) != 2 or int(resolution[0]) < 1 or int(resolution[1]) < 1:
            raise ValueError("resolution must be a positive (width, height) pair")
        render_settings.update(resolution_x=int(resolution[0]), resolution_y=int(resolution[1]), resolution_percentage=100)
    if file_format is not None:
        render_settings["image_settings.file_format"] = str(file_format).strip().upper()

    return {
        "enabled": True, "disabled": False, "quality": quality_norm, "purpose": purpose_norm,
        "platform": plat, "backend": detected, "gpu": detected in _ALL_GPU_BACKENDS,
        "denoiser": denoiser, "denoiser_preference": dn_pref, "has_dlss": bool(dlss_avail),
        "denoising_use_gpu": bool(use_gpu), "denoising_input_passes": passes,
        "accelerator": accel, "upscaler": upscaler, "settings": settings, "render_settings": render_settings,
    }


def _resolve_nested(root, dotted):
    obj, parts = root, dotted.split(".")
    for part in parts[:-1]:
        obj = getattr(obj, part, None)
        if obj is None: return None, None
    return (obj, parts[-1]) if hasattr(obj, parts[-1]) else (None, None)


@contextlib.contextmanager
def aether_preview_context(
    scene, *, quality="FAST", platform=None, environ=None,
    preferences=None, backend=None, resolution=None, purpose="PREVIEW",
    file_format=None, has_dlss=None,
):
    """Apply fast AETHER-TRACE preview settings and guarantee 100% scene restoration on exit."""
    t0 = time.perf_counter()
    cfg = select_aether_preview_config(
        scene, quality=quality, platform=platform, environ=environ, preferences=preferences,
        backend=backend, resolution=resolution, purpose=purpose, file_format=file_format, has_dlss=has_dlss,
    )
    cycles, render = (getattr(scene, "cycles", None), getattr(scene, "render", None)) if scene is not None else (None, None)
    if not cfg["enabled"] or cycles is None:
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace("mars_aether_preview", ms, extra={"op": "context_noop", "reason": cfg.get("reason", "no_cycles")}, environ=environ)
        yield cfg
        return

    saved, dn_enum = [], _rna_enum_ids(cycles, "denoiser")
    try:
        for attr, val in cfg["settings"].items():
            if not hasattr(cycles, attr): continue
            eff_val = val
            if attr == "denoiser" and dn_enum and val not in dn_enum:
                eff_val = "OPTIX" if "OPTIX" in dn_enum else ("OPENIMAGEDENOISE" if "OPENIMAGEDENOISE" in dn_enum else next(iter(dn_enum)))
                cfg["denoiser"] = cfg["settings"]["denoiser"] = eff_val
            saved.append((cycles, attr, getattr(cycles, attr)))
            try: setattr(cycles, attr, eff_val)
            except (TypeError, ValueError):
                if attr == "denoiser":
                    for fallback in ("OPTIX", "OPENIMAGEDENOISE"):
                        try:
                            setattr(cycles, attr, fallback)
                            cfg["denoiser"] = cfg["settings"]["denoiser"] = fallback
                            break
                        except (TypeError, ValueError): continue
                else: saved.pop()
        if render is not None:
            for attr, val in cfg["render_settings"].items():
                owner, leaf = _resolve_nested(render, attr)
                if owner is not None:
                    saved.append((owner, leaf, getattr(owner, leaf)))
                    setattr(owner, leaf, val)
            img = getattr(render, "image_settings", None)
            if img is not None and hasattr(img, "file_format") and "image_settings.file_format" not in cfg["render_settings"]:
                saved.append((img, "file_format", getattr(img, "file_format")))
        yield cfg
    finally:
        for target, attr, orig in reversed(saved):
            setattr(target, attr, orig)
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace(
            "mars_aether_preview", ms,
            extra={"op": "preview_context", "quality": cfg["quality"], "purpose": cfg["purpose"],
                   "platform": cfg["platform"], "backend": cfg["backend"], "denoiser": cfg["denoiser"],
                   "restored_count": len(saved)},
            environ=environ,
        )


def _unfilter_png_rows(dec, w, h, bpp):
    """Fast PNG scanline unfilter: vectorized for None/Sub/Up, tight bytearray for Avg/Paeth."""
    stride = w * bpp
    raw_2d = np.frombuffer(dec, dtype=np.uint8, count=h * (stride + 1)).reshape(h, stride + 1)
    ftypes, payload = raw_2d[:, 0], raw_2d[:, 1:]
    if not np.any(ftypes):
        return payload.copy()
    out, prev_np = np.empty((h, stride), dtype=np.uint8), np.zeros(stride, dtype=np.uint8)
    for y in range(h):
        ft, row = int(ftypes[y]), payload[y]
        if ft == 0:
            cur = row
        elif ft == 1:
            cur = (np.cumsum(row.reshape(w, bpp), axis=0, dtype=np.uint16) & 0xFF).astype(np.uint8).reshape(stride)
        elif ft == 2:
            cur = ((row.astype(np.uint16) + prev_np.astype(np.uint16)) & 0xFF).astype(np.uint8)
        elif ft in (3, 4):
            buf, pv = bytearray(row.tobytes()), prev_np.tobytes()
            if ft == 3:
                for i in range(bpp): buf[i] = (buf[i] + (pv[i] >> 1)) & 0xFF
                for i in range(bpp, stride): buf[i] = (buf[i] + ((buf[i - bpp] + pv[i]) >> 1)) & 0xFF
            else:
                for i in range(bpp): buf[i] = (buf[i] + pv[i]) & 0xFF
                for i in range(bpp, stride):
                    a, b, c = buf[i - bpp], pv[i], pv[i - bpp]
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    buf[i] = (buf[i] + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))) & 0xFF
            cur = np.frombuffer(buf, dtype=np.uint8)
        else:
            raise ValueError(f"Unsupported PNG filter type {ft}")
        out[y] = prev_np = cur
    return out


def _require_np():
    if np is None:
        raise RuntimeError("NumPy is required for AETHER-TRACE image telemetry")


def _decode_png_rgb(path):
    """Pure-stdlib + NumPy PNG decoder returning float32 ``(H, W, 3)`` in ``[0, 1]``."""
    _require_np()
    raw = Path(path).read_bytes()
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Invalid PNG header: {path}")
    pos, w, h, bd, ct, interlace, idat, plte = 8, 0, 0, 0, 0, 0, bytearray(), None
    while pos + 8 <= len(raw):
        clen, ctype = struct.unpack_from(">I4s", raw, pos)
        pos += 8
        if pos + clen > len(raw):
            raise ValueError(f"Truncated PNG chunk {ctype!r}: {path}")
        cdata = raw[pos:pos + clen]
        pos += clen + 4
        if ctype == b"IHDR" and len(cdata) >= 13:
            w, h, bd, ct, _c, _f, interlace = struct.unpack_from(">IIBBBBB", cdata, 0)
        elif ctype == b"PLTE":
            plte = cdata
        elif ctype == b"IDAT":
            if len(idat) + len(cdata) > _MAX_PNG_IDAT_BYTES:
                raise ValueError("PNG IDAT exceeds safety cap")
            idat.extend(cdata)
        elif ctype == b"IEND":
            break
    if not (0 < w <= _MAX_PNG_DIM and 0 < h <= _MAX_PNG_DIM) or interlace != 0 or bd not in (8, 16) or ct not in (0, 2, 3, 4, 6):
        raise ValueError(f"Unsupported PNG format ({w}x{h}, bd={bd}, ct={ct}, interlace={interlace})")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    bpp = channels * (bd // 8)
    expected = h * (w * bpp + 1)
    dec = zlib.decompressobj().decompress(bytes(idat), expected + 1)
    if len(dec) < expected:
        raise ValueError(f"Truncated PNG image data: expected {expected}, got {len(dec)}")
    rows = _unfilter_png_rows(dec, w, h, bpp)
    if ct == 3:
        if plte is None or len(plte) < 3:
            raise ValueError("Indexed PNG missing PLTE palette")
        lut = np.frombuffer(plte, dtype=np.uint8).reshape(-1, 3).astype(np.float32) / 255.0
        return lut[np.clip(rows.reshape(h, w), 0, lut.shape[0] - 1)]
    if bd == 16:
        arr = np.frombuffer(rows.tobytes(), dtype=">u2").reshape(h, w, channels).astype(np.float32) / 65535.0
    else:
        arr = rows.reshape(h, w, channels).astype(np.float32) / 255.0
    return np.repeat(arr[:, :, :1], 3, axis=2) if channels <= 2 else arr[:, :, :3]


def load_rgb_array(rgb_array_or_png_path):
    """Normalize an RGB/RGBA ndarray, sequence, or PNG file path to float32 ``(H, W, 3)``."""
    _require_np()
    if isinstance(rgb_array_or_png_path, (str, os.PathLike)):
        return _decode_png_rgb(rgb_array_or_png_path)
    arr = np.asarray(rgb_array_or_png_path)
    if arr.size == 0:
        raise ValueError("Empty image array")
    if arr.ndim == 2:
        arr = np.repeat(arr[:, :, None], 3, axis=2)
    elif arr.ndim == 3 and arr.shape[2] >= 3:
        arr = arr[:, :, :3]
    else:
        raise ValueError(f"Expected (H, W) or (H, W, 3|4) RGB image, got shape {arr.shape}")
    if np.issubdtype(arr.dtype, np.integer):
        scale = 65535.0 if arr.dtype.itemsize >= 2 and int(arr.max()) > 255 else 255.0
        return arr.astype(np.float32) / np.float32(scale)
    return arr.astype(np.float32, copy=False)


def analyze_frame_telemetry(rgb_array_or_png_path, *, environ=None):
    """Fast (< 5 ms) histogram & exposure oracle returning perceptual metrics and warnings."""
    t0 = time.perf_counter()
    rgb_full = load_rgb_array(rgb_array_or_png_path)
    h, w = int(rgb_full.shape[0]), int(rgb_full.shape[1])
    step = max(1, int(math.sqrt((h * w) / 65536.0))) if (h * w) > _TELEMETRY_MAX_PIXELS else 1
    rgb_c = np.clip(rgb_full[::step, ::step, :] if step > 1 else rgb_full, 0.0, None)

    luma = (0.2126 * rgb_c[:, :, 0] + 0.7152 * rgb_c[:, :, 1] + 0.0722 * rgb_c[:, :, 2]).ravel()
    mean_luma, std_luma = float(np.mean(luma)), float(np.std(luma))
    p05, p25, p50, p90, p95 = (float(v) for v in np.quantile(luma, (0.05, 0.25, 0.50, 0.90, 0.95)))
    clipped_white_pct = float(np.mean(luma >= 0.98) * 100.0)
    crushed_black_pct = float(np.mean(luma <= 0.02) * 100.0)
    contrast_ratio = float((p95 + 0.05) / (p05 + 0.05))
    key_fill_balance = float((p90 + 0.03) / (p25 + 0.03))
    cmax, cmin = np.max(rgb_c, axis=2), np.min(rgb_c, axis=2)
    saturation_mean = float(np.mean(np.where(cmax > 1e-6, (cmax - cmin) / np.maximum(cmax, 1e-6), 0.0)))
    mean_rgb = [float(np.mean(rgb_c[:, :, c])) for c in range(3)]
    warmth_bias = float((mean_rgb[0] + 1e-4) / (mean_rgb[2] + 1e-4))

    warnings = []
    is_blank = std_luma < 0.005 and (p95 - p05) < 0.01
    if is_blank: warnings.append("BLANK")
    if clipped_white_pct >= 15.0 or mean_luma >= 0.82: warnings.append("OVEREXPOSED")
    if crushed_black_pct >= 45.0 or mean_luma <= 0.12: warnings.append("UNDEREXPOSED")
    if not is_blank and (contrast_ratio < 1.6 or std_luma < 0.06): warnings.append("FLAT_CONTRAST")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace(
        "mars_aether_preview", elapsed_ms, extra={"op": "frame_telemetry", "w": w, "h": h, "warnings": warnings}, environ=environ,
    )
    return {
        "width": w, "height": h, "mean_luma": round(mean_luma, 5), "std_luma": round(std_luma, 5),
        "p05_luma": round(p05, 5), "p25_luma": round(p25, 5), "p50_luma": round(p50, 5),
        "p90_luma": round(p90, 5), "p95_luma": round(p95, 5),
        "clipped_white_pct": round(clipped_white_pct, 3), "crushed_black_pct": round(crushed_black_pct, 3),
        "contrast_ratio": round(contrast_ratio, 4), "key_fill_balance": round(key_fill_balance, 4),
        "saturation_mean": round(saturation_mean, 5), "warmth_bias": round(warmth_bias, 4),
        "mean_rgb": [round(v, 5) for v in mean_rgb], "warnings": warnings, "elapsed_ms": elapsed_ms,
    }
