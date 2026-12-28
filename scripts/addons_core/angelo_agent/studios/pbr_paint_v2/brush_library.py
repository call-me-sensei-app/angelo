# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene brush library, 16-bit packed tip storage, .abr/image/zip import & optional Blender Brush sync."""

from array import array
from collections import OrderedDict
import hashlib
import json
from pathlib import Path
import re
import tempfile
import numpy as np

from .abr_parser import (
    BrushImportError,
    MAX_FILE_BYTES,
    SUPPORTED_IMAGE_EXTS,
    inspect_image_file_header,
    inspect_image_header,
    parse_abr_bytes,
    read_bounded_file,
    read_zip_brush_pack,
    sanitize_label,
    scan_brush_directory,
    tip_content_hash,
)
from .brush_dynamics import build_tip_mips_u16
from .brush_spec import BUILTIN_PRESETS, BUILTIN_TIPS, resolve_brush_config

SCENE_BRUSH_LIB_PROP = "angelo_pbr_brushes_v1"
_MAX_TIP_CACHE_BYTES = 64 * 1024 * 1024
_IMPORTED_TIP_U16_CACHE = OrderedDict()  # tip_id -> np.ndarray(H, W, uint16)
_TIP_CACHE_BYTES = 0


def _cache_put_tip(tip_id, arr_u16):
    global _TIP_CACHE_BYTES
    arr = np.ascontiguousarray(arr_u16, dtype=np.uint16)
    old = _IMPORTED_TIP_U16_CACHE.pop(tip_id, None)
    if old is not None:
        _TIP_CACHE_BYTES = max(0, _TIP_CACHE_BYTES - old.nbytes)
    _IMPORTED_TIP_U16_CACHE[tip_id] = arr
    _TIP_CACHE_BYTES += arr.nbytes
    while _TIP_CACHE_BYTES > _MAX_TIP_CACHE_BYTES and len(_IMPORTED_TIP_U16_CACHE) > 1:
        _, evicted = _IMPORTED_TIP_U16_CACHE.popitem(last=False)
        _TIP_CACHE_BYTES = max(0, _TIP_CACHE_BYTES - evicted.nbytes)


def clear_imported_tip_cache():
    global _TIP_CACHE_BYTES
    _IMPORTED_TIP_U16_CACHE.clear()
    _TIP_CACHE_BYTES = 0


def load_scene_brush_library(scene=None):
    """Return mutable dict ``{"version": 1, "tips": {...}, "presets": {...}}`` from scene (falling back to live scene)."""
    candidates = []
    if scene is not None:
        candidates.append(scene)
    try:
        import bpy
        live = getattr(bpy.context, "scene", None)
        if live is not None and live not in candidates:
            candidates.append(live)
        for sc in getattr(bpy.data, "scenes", ()):
            if sc not in candidates and not str(getattr(sc, "name", "")).startswith("__angelo_"):
                candidates.append(sc)
    except Exception:
        pass
    for sc in candidates:
        raw = sc.get(SCENE_BRUSH_LIB_PROP)
        if isinstance(raw, str) and raw.strip():
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return {
                        "version": 1,
                        "tips": dict(data.get("tips") or {}),
                        "presets": dict(data.get("presets") or {}),
                    }
            except ValueError:
                pass
    return {"version": 1, "tips": {}, "presets": {}}


def save_scene_brush_library(scene, lib):
    if scene is None:
        return
    payload = {"version": 1, "tips": lib.get("tips") or {}, "presets": lib.get("presets") or {}}
    scene[SCENE_BRUSH_LIB_PROP] = json.dumps(payload, separators=(",", ":"))


def _unique_preset_id(prefix, label, cfg_dict, existing_presets):
    slug = re.sub(r"[^A-Z0-9_]+", "_", sanitize_label(label, "BRUSH").upper()).strip("_") or "BRUSH"
    digest = hashlib.sha256(json.dumps(cfg_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:6].upper()
    base = f"{prefix}_{slug[:18]}_{digest}"
    if base not in existing_presets:
        return base, False
    # Exact same content already exists under same slug+hash
    if existing_presets[base].get("brush") == cfg_dict.get("brush"):
        return base, True
    for n in range(2, 100):
        cand = f"{base}_{n}"
        if cand not in existing_presets:
            return cand, True
    return base, True


def _store_tip_in_blender(tip_id, label, width, height, u16_arr, warnings=None):
    """Store 16-bit tip coverage as a packed float Non-Color image to preserve full 16-bit determinism on reload."""
    _cache_put_tip(tip_id, u16_arr)
    try:
        import bpy
        from ... import color_spaces
    except Exception:
        return f"ABR_{tip_id.split(':')[-1]}"
    short_hex = tip_id.split(":")[-1]
    img_name = f"ABR_{short_hex}"
    img = bpy.data.images.get(img_name)
    if img is None or tuple(img.size) != (width, height) or not getattr(img, "is_float", False):
        if img is not None:
            bpy.data.images.remove(img)
        img = bpy.data.images.new(img_name, width=width, height=height, alpha=True, float_buffer=True)
    color_spaces.mark_stored(img.colorspace_settings)
    cov = np.flipud(u16_arr.astype(np.float32) * np.float32(1.0 / 65535.0))
    rgba = np.empty((height, width, 4), dtype=np.float32)
    rgba[..., 0] = cov
    rgba[..., 1] = cov
    rgba[..., 2] = cov
    rgba[..., 3] = cov
    img.pixels.foreach_set(rgba.ravel())
    img.use_fake_user = True
    try:
        img.pack()
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"Tip '{label}' could not pack image {img_name}: {exc}")
    return img.name


def load_tip_mip_set(tip_id, scene=None, *, strict=False):
    """Resolve any built-in or imported ``tip:<hex>`` ID into a TipMipSet (strict refuses unknown IDs)."""
    tid = str(tip_id or "ROUND_SOFT")
    if tid in BUILTIN_TIPS:
        return build_tip_mips_u16(tid)
    if tid in _IMPORTED_TIP_U16_CACHE:
        _IMPORTED_TIP_U16_CACHE.move_to_end(tid)
        return build_tip_mips_u16(tid, _IMPORTED_TIP_U16_CACHE[tid])
    lib = load_scene_brush_library(scene)
    meta = lib["tips"].get(tid)
    img_name = meta.get("image") if isinstance(meta, dict) else (f"ABR_{tid.split(':')[-1]}" if tid.startswith("tip:") else None)
    if img_name:
        try:
            import bpy
            img = bpy.data.images.get(img_name)
            if img is not None and img.size[0] > 0 and img.size[1] > 0:
                w, h = int(img.size[0]), int(img.size[1])
                buf = np.empty(w * h * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                rgba = buf.reshape((h, w, 4))
                cov = np.flipud(rgba[..., 0])
                u16 = np.clip(np.round(cov * 65535.0), 0.0, 65535.0).astype(np.uint16)
                _cache_put_tip(tid, u16)
                return build_tip_mips_u16(tid, u16)
        except Exception:
            pass
    if strict:
        known = sorted(list(BUILTIN_TIPS) + list(lib["tips"].keys()))[:12]
        raise ValueError(f"Unknown brush tip {tid!r}. Available tips include: {', '.join(known)}")
    return build_tip_mips_u16("ROUND_SOFT")


def _build_builtin_tip_image(tip_id):
    """Synthesize a packed 128x128 Non-Color image for syncing built-in procedural tips into Blender brushes."""
    try:
        import bpy
        from ... import color_spaces
    except Exception:
        return None
    img_name = f"ABR_BUILTIN_{tip_id}"
    img = bpy.data.images.get(img_name)
    if img is not None and img.size[0] > 0:
        return img
    ts = build_tip_mips_u16(tip_id)
    if ts.analytic:
        return None
    arr = ts.mips[0]
    h, w = arr.shape
    img = bpy.data.images.new(img_name, width=w, height=h, alpha=True, float_buffer=False)
    color_spaces.mark_stored(img.colorspace_settings)
    cov = np.flipud(arr.astype(np.float32) * np.float32(1.0 / 65535.0))
    rgba = np.repeat(cov[..., None], 4, axis=-1)
    img.pixels.foreach_set(rgba.ravel())
    img.use_fake_user = True
    try:
        img.pack()
    except Exception:
        pass
    return img


def sync_preset_to_blender_brushes(preset_id, preset_data, tip_img_name=None, modes=("TEXTURE_PAINT",)):
    """Opt-in sync into Blender 5.3 Brush Assets (NEVER mutates active brush; reports unsupported features)."""
    created = []
    unsupported = []
    cfg = preset_data.get("brush") or {}
    if cfg.get("dual"):
        unsupported.append("dual_brush")
    if cfg.get("wet_edges"):
        unsupported.append("wet_edges")
    if cfg.get("color"):
        unsupported.append("color_dynamics")
    try:
        import bpy
    except Exception:
        return created, unsupported

    label = sanitize_label(preset_data.get("label") or preset_id)
    tip_img = bpy.data.images.get(tip_img_name) if tip_img_name else None
    if tip_img is None:
        tid = (cfg.get("tip") or {}).get("id") or "ROUND_SOFT"
        if tid in BUILTIN_TIPS:
            tip_img = _build_builtin_tip_image(tid)
    tex = None
    if tip_img is not None:
        tname = f"AngeloBrushTex_{tip_img.name}"
        tex = bpy.data.textures.get(tname) or bpy.data.textures.new(tname, type="IMAGE")
        tex.image = tip_img
        tex.use_fake_user = True

    for mode in modes:
        m = str(mode).upper()
        if m not in ("TEXTURE_PAINT", "SCULPT"):
            continue
        bname = f"Angelo {label} ({'Sculpt' if m == 'SCULPT' else 'Paint'})"
        br = bpy.data.brushes.get(bname)
        if br is None:
            br = bpy.data.brushes.new(bname, mode=m)
        spacing_pct = int(round(max(1.0, min(500.0, float((cfg.get("tip") or {}).get("spacing", 0.25)) * 100.0))))
        if hasattr(br, "spacing"):
            br.spacing = spacing_pct
        if hasattr(br, "strength"):
            br.strength = max(0.05, min(1.0, float(preset_data.get("flow", 0.85))))
        if tex is not None:
            if m == "TEXTURE_PAINT" and hasattr(br, "mask_texture"):
                br.mask_texture = tex
                slot = getattr(br, "mask_texture_slot", None)
                if slot is not None and hasattr(slot, "mask_map_mode"):
                    slot.mask_map_mode = "VIEW_PLANE"
            elif hasattr(br, "texture"):
                br.texture = tex
                slot = getattr(br, "texture_slot", None)
                if slot is not None and hasattr(slot, "map_mode"):
                    try:
                        slot.map_mode = "AREA_PLANE"
                    except TypeError:
                        slot.map_mode = "VIEW_PLANE"
        if hasattr(br, "asset_mark"):
            br.asset_mark()
        br.use_fake_user = True
        created.append(br.name)
    return created, unsupported


def _import_abr_bytes_into_lib(raw_bytes, lib, report, *, sync_blender_brushes=False, sync_modes=("TEXTURE_PAINT",), dry_run=False):
    parsed = parse_abr_bytes(raw_bytes)
    report["warnings"].extend(parsed.warnings)
    for uf in parsed.unsupported_features:
        if uf not in report["unsupported_features"]:
            report["unsupported_features"].append(uf)
    for tip in parsed.tips:
        if tip.analytic or tip.width <= 0 or tip.height <= 0:
            continue
        if dry_run:
            img_name = f"ABR_{tip.tip_id.split(':')[-1]}"
        else:
            u16 = np.frombuffer(tip.pixels_u16, dtype=np.uint16).reshape((tip.height, tip.width)).copy()
            img_name = _store_tip_in_blender(tip.tip_id, tip.name, tip.width, tip.height, u16, report["warnings"])
        lib["tips"][tip.tip_id] = {
            "label": tip.name, "image": img_name, "width": tip.width, "height": tip.height,
            "border_warning": bool(tip.border_warning),
        }
        if tip.border_warning:
            report["warnings"].append(f"Tip '{tip.name}' touches edge (>5% alpha); may show soft square cutoff")
        report["imported_tips"].append(tip.tip_id)
    for pr in parsed.presets:
        pname = sanitize_label(pr.get("name") or "Brush")
        entry = {"label": pname, "brush": pr["brush"], "hardness": float(pr.get("hardness", 0.55))}
        pid, collided = _unique_preset_id("IMP", pname, entry, lib["presets"])
        if collided:
            report["collisions"].append({"label": pname, "id": pid})
        lib["presets"][pid] = entry
        report["imported_presets"].append(pid)
        if sync_blender_brushes and not dry_run:
            tid = (pr["brush"].get("tip") or {}).get("id")
            img_nm = (lib["tips"].get(tid) or {}).get("image") if tid else None
            cbs, unsup = sync_preset_to_blender_brushes(pid, entry, img_nm, modes=sync_modes)
            report["blender_brushes"].extend(cbs)
            for u in unsup:
                if u not in report["unsupported_features"]:
                    report["unsupported_features"].append(u)


def _decode_image_pixels_u16(img_path):
    fmt, w, h = inspect_image_file_header(img_path)
    try:
        import bpy
        img = bpy.data.images.load(str(img_path), check_existing=False)
        try:
            iw, ih = int(img.size[0]), int(img.size[1])
            buf = np.empty(iw * ih * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            rgba = np.flipud(buf.reshape((ih, iw, 4)))
            alpha = rgba[..., 3]
            if float(np.min(alpha)) > 0.99:
                lum = 0.2126 * rgba[..., 0] + 0.7152 * rgba[..., 1] + 0.0722 * rgba[..., 2]
                cov = 1.0 - lum if float(np.mean(lum[:2, :])) > 0.5 else lum
            else:
                cov = alpha
            u16 = np.clip(np.round(cov * 65535.0), 0.0, 65535.0).astype(np.uint16)
            return iw, ih, u16, fmt
        finally:
            bpy.data.images.remove(img)
    except Exception as exc:
        raise BrushImportError(f"Could not decode {fmt} alpha stamp {Path(img_path).name}: {exc}") from exc


def _import_alpha_image_into_lib(img_path, label_hint, lib, report, *, sync_blender_brushes=False, sync_modes=("TEXTURE_PAINT",), dry_run=False):
    if dry_run:
        _fmt, iw, ih = inspect_image_file_header(img_path)
        label = sanitize_label(label_hint or Path(img_path).stem)
        tid = f"tip:{hashlib.blake2b(f'{label}:{iw}x{ih}'.encode('utf-8'), digest_size=8).hexdigest()}"
        img_name = f"ABR_{tid.split(':')[-1]}"
    else:
        iw, ih, u16, _fmt = _decode_image_pixels_u16(img_path)
        arr_h = array("H")
        arr_h.frombytes(u16.tobytes())
        tid = tip_content_hash(iw, ih, arr_h)
        label = sanitize_label(label_hint or Path(img_path).stem)
        img_name = _store_tip_in_blender(tid, label, iw, ih, u16, report["warnings"])
    lib["tips"][tid] = {"label": label, "image": img_name, "width": iw, "height": ih}
    entry = {"label": label, "brush": {"tip": {"id": tid, "spacing": 0.22}}, "hardness": 0.65}
    pid, collided = _unique_preset_id("IMP", label, entry, lib["presets"])
    if collided:
        report["collisions"].append({"label": label, "id": pid})
    lib["presets"][pid] = entry
    report["imported_tips"].append(tid)
    report["imported_presets"].append(pid)
    if sync_blender_brushes and not dry_run:
        cbs, _ = sync_preset_to_blender_brushes(pid, entry, img_name, modes=sync_modes)
        report["blender_brushes"].extend(cbs)


def import_brushes_from_path(filepath, scene=None, *, sync_blender_brushes=False, sync_modes=("TEXTURE_PAINT",), dry_run=False):
    """Import .abr, PNG/TIFF/EXR alpha, folder, or .zip brush pack with per-file error resilience."""
    p = Path(str(filepath))
    if p.is_symlink():
        raise BrushImportError(f"Symlink brush path refused: {p.name}")
    if not p.exists():
        raise BrushImportError(f"Brush path does not exist: {filepath}")
    lib = load_scene_brush_library(scene)
    report = {
        "imported_tips": [], "imported_presets": [], "blender_brushes": [],
        "warnings": [], "unsupported_features": [], "collisions": [], "failed_files": [],
    }
    kw = {"sync_blender_brushes": sync_blender_brushes, "sync_modes": sync_modes, "dry_run": dry_run}
    if p.is_dir():
        for fp in scan_brush_directory(p):
            try:
                if fp.suffix.lower() == ".abr":
                    _import_abr_bytes_into_lib(read_bounded_file(fp), lib, report, **kw)
                else:
                    _import_alpha_image_into_lib(fp, fp.stem, lib, report, **kw)
            except BrushImportError as exc:
                report["failed_files"].append({"file": fp.name, "error": str(exc)})
                report["warnings"].append(f"Skipped {fp.name}: {exc}")
    elif p.suffix.lower() == ".zip":
        for nm, mbytes in read_zip_brush_pack(read_bounded_file(p)):
            sfx = Path(nm).suffix.lower()
            try:
                if sfx == ".abr":
                    _import_abr_bytes_into_lib(mbytes, lib, report, **kw)
                elif sfx in SUPPORTED_IMAGE_EXTS:
                    inspect_image_header(mbytes)
                    with tempfile.NamedTemporaryFile(suffix=sfx, delete=True) as tf:
                        tf.write(mbytes)
                        tf.flush()
                        _import_alpha_image_into_lib(Path(tf.name), Path(nm).stem, lib, report, **kw)
            except BrushImportError as exc:
                report["failed_files"].append({"file": nm, "error": str(exc)})
                report["warnings"].append(f"Skipped zip entry {nm}: {exc}")
    elif p.suffix.lower() == ".abr":
        _import_abr_bytes_into_lib(read_bounded_file(p), lib, report, **kw)
    elif p.suffix.lower() in SUPPORTED_IMAGE_EXTS:
        _import_alpha_image_into_lib(p, p.stem, lib, report, **kw)
    else:
        raise BrushImportError(f"Unsupported brush file extension: {p.suffix}")

    if not dry_run and (report["imported_tips"] or report["imported_presets"]):
        save_scene_brush_library(scene, lib)
    return report


def save_user_preset(scene, label, brush_cfg, *, hardness=0.55, flow=0.85, opacity=1.0, locks=(), smoothing=0.0):
    """Save a custom user brush preset into the scene library without overwriting collisions."""
    lib = load_scene_brush_library(scene)
    clean_lbl = sanitize_label(label, "Custom Brush")
    cfg, h, f, o = resolve_brush_config(None, brush_cfg, {"brush_hardness": hardness, "brush_flow": flow, "opacity": opacity})
    entry = {
        "label": clean_lbl, "brush": cfg, "hardness": h, "flow": f, "opacity": o,
        "locks": list(locks), "smoothing": float(smoothing), "user_created": True,
    }
    pid, _ = _unique_preset_id("USR", clean_lbl, entry, lib["presets"])
    lib["presets"][pid] = entry
    save_scene_brush_library(scene, lib)
    return pid


def delete_user_preset(scene, preset_id):
    """Delete an imported or user-created preset from the scene library (never deletes built-ins)."""
    if preset_id in BUILTIN_PRESETS:
        raise ValueError(f"Cannot delete built-in brush preset {preset_id!r}")
    lib = load_scene_brush_library(scene)
    if preset_id not in lib["presets"]:
        raise KeyError(f"Brush preset {preset_id!r} not found in scene library")
    del lib["presets"][preset_id]
    save_scene_brush_library(scene, lib)
    return True


def list_brush_library(scene=None, *, offset=0, limit=50):
    """Return paginated preset & tip metadata (never hides brushes #25+ in large packs)."""
    lib = load_scene_brush_library(scene)
    all_presets = []
    for pid, pdata in BUILTIN_PRESETS.items():
        all_presets.append({
            "id": pid, "label": pdata["label"], "source": "builtin",
            "tip": (pdata["brush"].get("tip") or {}).get("id", "ROUND_SOFT"),
            "hardness": pdata["hardness"], "flow": pdata["flow"], "opacity": pdata["opacity"],
        })
    for pid, pdata in lib["presets"].items():
        all_presets.append({
            "id": pid, "label": pdata.get("label", pid),
            "source": "user" if pdata.get("user_created") else "imported",
            "tip": ((pdata.get("brush") or {}).get("tip") or {}).get("id", "ROUND_SOFT"),
            "hardness": float(pdata.get("hardness", 0.55)),
            "flow": float(pdata.get("flow", 0.85)),
            "opacity": float(pdata.get("opacity", 1.0)),
        })
    off = max(0, int(offset))
    lim = max(1, min(200, int(limit)))
    all_tips = [{"id": t, "label": t, "source": "builtin"} for t in BUILTIN_TIPS]
    for tid, tmeta in lib["tips"].items():
        all_tips.append({
            "id": tid, "label": tmeta.get("label", tid), "source": "imported",
            "width": tmeta.get("width", 0), "height": tmeta.get("height", 0),
        })
    return {
        "total_presets": len(all_presets),
        "total_tips": len(all_tips),
        "offset": off,
        "limit": lim,
        "presets": all_presets[off:off + lim],
        "tips": all_tips[off:off + lim],
        "has_more": (off + lim) < len(all_presets),
    }
