# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Heavy-Scene Stabilizer helpers for ``vram_relink_ops``: UDIM/modifier VRAM, camera-adaptive downscale,
image dedup, Cycles .tx texture cache & viewport LOD proxy."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import sys

from . import solver
from .lighting_guard import audit_scene_lights

_TEX_CACHE_BACKUP_PROP = "angelo_tex_cache_backup_v1"
_IMG_DEDUPE_BACKUP_PROP = "angelo_img_dedupe_backup_v1"
# Session mirror of global Blender Preferences touched by configure_texture_cache so Blender Undo
# reverting the scene property never leaves global preferences un-restorable.
_PREFS_SESSION_BACKUP: dict[str, dict] = {}


def _resolve_id_path(id_block):
    import bpy

    raw = solver.normalize_cross_os_path(getattr(id_block, "filepath", "") or "")
    if not raw:
        return None
    lib = getattr(id_block, "library", None)
    try:
        resolved = bpy.path.abspath(raw, library=lib)
    except Exception:
        resolved = raw
    return Path(resolved)


def _udim_token(filepath_str: str) -> str:
    for tok in ("<UDIM>", "<udim>", "<UVTILE>"):
        if tok in filepath_str:
            return tok
    return ""


def _udim_tile_paths(img) -> list[tuple[str, Path]]:
    """Return ``[(tile_num_str, path), ...]`` for a UDIM/TILED image."""
    p = _resolve_id_path(img)
    if p is None:
        return []
    fp_str = str(getattr(img, "filepath", "") or "")
    udim_tok = _udim_token(fp_str)
    tiles = list(getattr(img, "tiles", ()) or ())
    if not udim_tok or not tiles:
        return []
    return [(str(t.number), Path(str(p).replace(udim_tok, str(t.number)))) for t in tiles]


def _estimate_modifier_geom_multiplier(obj) -> tuple[int, float]:
    """Return ``(subsurf_level, total_poly_multiplier)`` across ALL geometry-multiplying modifiers."""
    sub_lvl = 0
    mult = 1.0
    for mod in getattr(obj, "modifiers", ()):
        if not getattr(mod, "show_viewport", True) and not getattr(mod, "show_render", True):
            continue
        mt = mod.type
        if mt == "SUBSURF":
            lv = max(int(getattr(mod, "render_levels", 0)), int(getattr(mod, "levels", 0)))
            sub_lvl += lv
            mult *= float(4 ** max(0, min(6, lv)))
        elif mt == "MULTIRES":
            lv = max(int(getattr(mod, "render_levels", 0)), int(getattr(mod, "levels", 0)))
            mult *= float(4 ** max(0, min(6, lv)))
        elif mt == "ARRAY" and getattr(mod, "fit_type", "FIXED_COUNT") == "FIXED_COUNT":
            mult *= float(max(1, min(1024, int(getattr(mod, "count", 1)))))
        elif mt == "MIRROR":
            axes = sum(1 for a in getattr(mod, "use_axis", (False, False, False)) if a)
            mult *= float(1 << max(0, axes))
        elif mt == "SOLIDIFY":
            mult *= 2.0
        elif mt == "BEVEL":
            segs = max(1, min(8, int(getattr(mod, "segments", 1))))
            mult *= 1.0 + 0.5 * segs
    return sub_lvl, min(mult, 65536.0)


def profile_scene_vram_v2(scene, engine="AUTO") -> dict:
    """Accurate Cycles/EEVEE VRAM profile: UDIM multi-tile sum, orphan separation, full modifier mults & shadow/light pools."""
    import bpy
    from ...gui_memory_guard import memory_pressure_snapshot

    eng = str(engine or "AUTO").upper()
    if eng == "AUTO":
        re_name = str(getattr(getattr(scene, "render", None), "engine", "CYCLES")).upper()
        eng = "EEVEE" if "EEVEE" in re_name else "CYCLES"

    images_report = []
    img_total = 0.0
    orphan_img_mb = 0.0
    udim_tile_count = 0
    packed_count = 0

    for img in bpy.data.images:
        if img.name in {"Render Result", "Viewer Node"}:
            continue
        cs = getattr(getattr(img, "colorspace_settings", None), "name", "sRGB")
        is_orphan = int(getattr(img, "users", 1) or 0) == 0
        if getattr(img, "packed_file", None) is not None:
            packed_count += 1

        if getattr(img, "source", "") == "TILED":
            tpaths = _udim_tile_paths(img)
            mb = 0.0
            max_w = max_h = 0
            for _tnum, tp in tpaths:
                hdr = solver.read_image_header_info(tp) if tp.is_file() else None
                if hdr:
                    udim_tile_count += 1
                    max_w, max_h = max(max_w, hdr["width"]), max(max_h, hdr["height"])
                    mb += solver.estimate_image_vram_mb(
                        hdr["width"], hdr["height"],
                        channels=hdr["channels"], bit_depth=hdr["bit_depth"],
                        is_float=hdr["is_float"], colorspace=cs, engine=eng,
                    )
            if mb == 0.0 and getattr(img, "has_data", False):
                n_t = max(1, len(getattr(img, "tiles", ()) or ()))
                w, h = int(img.size[0]), int(img.size[1])
                max_w, max_h = w, h
                mb = solver.estimate_image_vram_mb(w, h, colorspace=cs, engine=eng) * n_t
            w, h = max_w, max_h
        else:
            w = h = 0
            ch, bd, is_fl = 4, 8, False
            # NEVER read img.is_float when not img.has_data: Blender decodes the full image into RAM!
            if getattr(img, "has_data", False):
                w, h = int(img.size[0]), int(img.size[1])
                ch = int(getattr(img, "channels", 4) or 4)
                is_fl = bool(getattr(img, "is_float", False))
                bd = 32 if is_fl else (16 if int(getattr(img, "depth", 32) or 32) > 32 else 8)
            else:
                hdr = None
                pf = getattr(img, "packed_file", None)
                if pf is not None and getattr(pf, "data", None):
                    hdr = solver.read_image_header_bytes(bytes(pf.data[:65536]))
                if hdr is None:
                    p = _resolve_id_path(img)
                    if p is not None and p.is_file():
                        hdr = solver.read_image_header_info(p)
                if hdr:
                    w, h, ch, bd, is_fl = hdr["width"], hdr["height"], hdr["channels"], hdr["bit_depth"], hdr["is_float"]
            mb = solver.estimate_image_vram_mb(w, h, channels=ch, bit_depth=bd, is_float=is_fl, colorspace=cs, engine=eng)

        if is_orphan:
            orphan_img_mb += mb
            continue
        img_total += mb
        images_report.append({
            "name": img.name, "width": w, "height": h, "colorspace": cs,
            "source": str(getattr(img, "source", "FILE")),
            "packed": getattr(img, "packed_file", None) is not None,
            "mb": round(mb, 3),
        })

    meshes_report = []
    mesh_total = 0.0
    seen_meshes = {}
    for obj in scene.objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        sub_lvl, mult = _estimate_modifier_geom_multiplier(obj)
        key = (obj.data.name, round(mult, 2))
        if key in seen_meshes:
            continue
        n_v = len(obj.data.vertices)
        n_p = len(obj.data.polygons)
        if n_p:
            import numpy as np

            lt = np.empty(n_p, dtype=np.int32)
            obj.data.polygons.foreach_get("loop_total", lt)
            n_t = int(np.maximum(1, lt - 2).sum())
        else:
            n_t = 0
        eff_v = int(n_v * mult)
        eff_t = int(n_t * mult)
        mb = round((eff_v * 48.0 + eff_t * 96.0) / (1024.0 * 1024.0), 4)
        seen_meshes[key] = mb
        mesh_total += mb
        meshes_report.append({
            "object": obj.name, "mesh": obj.data.name, "verts": n_v,
            "subsurf": sub_lvl, "mod_multiplier": round(mult, 2), "mb": round(mb, 3),
        })

    curves_mb = 0.0
    volumes_mb = 0.0
    for obj in scene.objects:
        if obj.type == "CURVES" and obj.data is not None:
            curves_mb += round(len(getattr(obj.data, "points", ())) * 64.0 / (1024.0 * 1024.0), 4)
        elif obj.type == "VOLUME":
            volumes_mb += 16.0

    light_audit = audit_scene_lights(scene)
    if eng == "EEVEE":
        render_overhead_mb = float(light_audit["eevee_shadow_pool_mb"]) * min(1.0, max(0.125, light_audit["eevee_shadow_tilemap_pct"] / 100.0)) + 96.0
    else:
        render_overhead_mb = float(light_audit["cycles_light_groups_mb"]) + 128.0

    images_report.sort(key=lambda x: -x["mb"])
    meshes_report.sort(key=lambda x: -x["mb"])
    total_mb = round(img_total + mesh_total + curves_mb + volumes_mb + render_overhead_mb, 3)

    return {
        "model": "estimate_v2",
        "engine": eng,
        "pool_label": solver.memory_pool_label(),
        "total_mb": total_mb,
        "by_category": {
            "images_mb": round(img_total, 3),
            "orphan_images_mb": round(orphan_img_mb, 3),
            "meshes_mb": round(mesh_total, 3),
            "hair_curves_mb": round(curves_mb, 3),
            "volumes_mb": round(volumes_mb, 3),
            "lights_and_render_mb": round(render_overhead_mb, 3),
        },
        "udim_tile_count": udim_tile_count,
        "packed_image_count": packed_count,
        "light_summary": {
            "total_lights": light_audit["total_lights"],
            "shadow_casting_lights": light_audit["shadow_casting_lights"],
            "eevee_shadow_tilemap_pct": light_audit["eevee_shadow_tilemap_pct"],
            "cycles_light_groups": light_audit["cycles_light_groups"],
        },
        "host_memory": memory_pressure_snapshot(),
        "top_images": images_report[:10],
        "top_meshes": meshes_report[:10],
    }


def _point_to_obj_aabb_distance(cam_loc, obj) -> float:
    """Closest distance from ``cam_loc`` to ``obj``'s world AABB (accurate even for baked-origin CAD meshes)."""
    from mathutils import Vector

    if obj.bound_box:
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        mnx, mxx = min(v.x for v in corners), max(v.x for v in corners)
        mny, mxy = min(v.y for v in corners), max(v.y for v in corners)
        mnz, mxz = min(v.z for v in corners), max(v.z for v in corners)
        cx = max(mnx, min(cam_loc.x, mxx))
        cy = max(mny, min(cam_loc.y, mxy))
        cz = max(mnz, min(cam_loc.z, mxz))
        dx, dy, dz = cam_loc.x - cx, cam_loc.y - cy, cam_loc.z - cz
        return math.sqrt(dx * dx + dy * dy + dz * dz)
    dvec = obj.matrix_world.translation - cam_loc
    return math.sqrt(dvec.x * dvec.x + dvec.y * dvec.y + dvec.z * dvec.z)


def compute_image_camera_distances(scene) -> dict[str, float]:
    """Map each ``Image.name`` to minimum distance (meters) from active camera to using object world AABBs."""
    try:
        import bpy

        vl = getattr(getattr(bpy, "context", None), "view_layer", None)
        if vl is not None:
            vl.update()
    except Exception:
        pass
    cam = getattr(scene, "camera", None)
    if cam is None:
        return {}
    cam_loc = cam.matrix_world.translation
    mat_images: dict[str, set[str]] = {}
    import bpy

    for mat in bpy.data.materials:
        nt = getattr(mat, "node_tree", None)
        if nt is None:
            continue
        imgs = set()
        for node in nt.nodes:
            im = getattr(node, "image", None)
            if im is not None:
                imgs.add(im.name)
        if imgs:
            mat_images[mat.name] = imgs

    dists: dict[str, float] = {}
    for obj in scene.objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        dist = _point_to_obj_aabb_distance(cam_loc, obj)
        for mat in getattr(obj.data, "materials", ()) or ():
            if mat is None:
                continue
            for iname in mat_images.get(mat.name, ()):
                prev = dists.get(iname)
                if prev is None or dist < prev:
                    dists[iname] = dist
    return dists


def adaptive_target_px(base_max_px: int, camera_dist_m: float | None, *, camera_adaptive: bool = True) -> int:
    """Scale texture cap smoothly by camera distance (close < 8m: 1x, mid 8-25m: 0.5x, far > 25m: 0.25x)."""
    cap = max(128, int(base_max_px))
    if not camera_adaptive or camera_dist_m is None:
        return cap
    if camera_dist_m >= 25.0:
        return max(256, cap // 4)
    if camera_dist_m >= 8.0:
        return max(512, cap // 2)
    return cap


def resize_image_streaming(src_path: Path, dst_path: Path, new_w: int, new_h: int, *, is_hdr: bool = False) -> bool:
    """Try lightweight Pillow resize for 8-bit formats without loading full-res buffers into Blender's ImBuf pool."""
    if is_hdr or src_path is None or not src_path.is_file():
        return False
    try:
        from PIL import Image as _PILImage

        with _PILImage.open(src_path) as im:
            resized = im.resize((int(new_w), int(new_h)), _PILImage.Resampling.LANCZOS)
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            resized.save(dst_path, format="PNG")
        return dst_path.is_file()
    except Exception:
        return False


def _file_identity_key(p: Path):
    """OS-accurate file identity key: ``(st_dev, st_ino)`` when on disk, case-sensitive path on Linux."""
    try:
        if p.exists():
            st = os.stat(p)
            if st.st_ino:
                return ("INO", int(st.st_dev), int(st.st_ino))
        resolved = str(p.resolve()) if p.exists() else str(p)
    except Exception:
        resolved = str(p)
    if sys.platform in {"win32", "darwin"}:
        return ("PATH", resolved.casefold())
    return ("PATH", resolved)


def dedupe_images(scene, *, dry_run: bool = True) -> dict:
    """Deduplicate identical external and packed ``bpy.data.images`` via ``user_remap`` (preserves dirty & fake-user)."""
    import bpy

    groups: dict[tuple, list] = {}
    for img in list(bpy.data.images):
        if (
            img.name in {"Render Result", "Viewer Node"}
            or img.library is not None
            or getattr(img, "is_dirty", False)
            or getattr(img, "use_fake_user", False)
            or (img.source not in {"FILE", "TILED"} and img.packed_file is None)
        ):
            continue
        cs = str(getattr(getattr(img, "colorspace_settings", None), "name", "sRGB"))
        am = str(getattr(img, "alpha_mode", "STRAIGHT"))
        src_kind = str(getattr(img, "source", "FILE"))
        tile_sig = tuple(sorted(int(t.number) for t in getattr(img, "tiles", ()) or ())) if src_kind == "TILED" else ()
        if img.packed_file is not None:
            try:
                sig = ("PACKED", hashlib.sha256(bytes(img.packed_file.data)).hexdigest()[:24], src_kind, tile_sig, cs, am)
            except Exception:
                continue
        else:
            p = _resolve_id_path(img)
            if p is None:
                continue
            sig = ("FILE", _file_identity_key(p), src_kind, tile_sig, cs, am)
        groups.setdefault(sig, []).append(img)

    deduped = []
    changed = []
    for _sig, imgs in groups.items():
        if len(imgs) < 2:
            continue
        imgs.sort(key=lambda im: (-int(getattr(im, "users", 0) or 0), im.name))
        canon = imgs[0]
        for dup in imgs[1:]:
            dup_name = dup.name
            deduped.append({"from_image": dup_name, "to_image": canon.name})
            if not dry_run:
                try:
                    dup.user_remap(canon)
                    if dup.users == 0:
                        bpy.data.images.remove(dup)
                    changed.append(dup_name)
                except Exception:
                    pass

    return {"dry_run": dry_run, "deduped_count": len(deduped), "groups": deduped[:24], "changed": changed}


def configure_texture_cache(
    scene,
    *,
    enable_tx_cache: bool = True,
    cycles_texture_limit: str = "OFF",
    gl_texture_limit: str = "OFF",
    undo_memory_mb: int = 0,
    dry_run: bool = True,
) -> dict:
    """Wire Cycles .tx mipmap cache, texture_limit, viewport gl_texture_limit & host-RAM-scaled GUI undo cap."""
    import bpy
    from ...gui_memory_guard import apply_safe_gui_undo_budget, recommended_undo_memory_mb

    plan = []
    changed = []
    raw_bk = json.loads(scene.get(_TEX_CACHE_BACKUP_PROP) or "{}")

    r = getattr(scene, "render", None)
    if r is not None and enable_tx_cache:
        for attr in ("use_texture_cache", "use_auto_generate_texture_cache"):
            if hasattr(r, attr) and not bool(getattr(r, attr)):
                plan.append({"setting": f"scene.render.{attr}", "from": False, "to": True})
                if not dry_run:
                    raw_bk.setdefault("render", {}).setdefault(attr, False)
                    setattr(r, attr, True)
                    changed.append(f"render.{attr}")

    cyc = getattr(scene, "cycles", None)
    ctl = str(cycles_texture_limit or "OFF").upper()
    if cyc is not None and ctl != "OFF":
        for attr in ("texture_limit", "texture_limit_render"):
            if hasattr(cyc, attr) and str(getattr(cyc, attr, "OFF")) != ctl:
                plan.append({"setting": f"scene.cycles.{attr}", "from": str(getattr(cyc, attr)), "to": ctl})
                if not dry_run:
                    raw_bk.setdefault("cycles", {}).setdefault(attr, str(getattr(cyc, attr)))
                    setattr(cyc, attr, ctl)
                    changed.append(f"cycles.{attr}")

    prefs = getattr(getattr(bpy, "context", None), "preferences", None)
    sys_p = getattr(prefs, "system", None) if prefs is not None else None
    gtl = str(gl_texture_limit or "OFF").upper()
    if sys_p is not None and hasattr(sys_p, "gl_texture_limit") and gtl != "OFF":
        enum_val = f"CLAMP_{gtl}" if not gtl.startswith("CLAMP_") else gtl
        cur_gl = str(getattr(sys_p, "gl_texture_limit", "CLAMP_OFF"))
        if cur_gl != enum_val:
            plan.append({"setting": "preferences.system.gl_texture_limit", "from": cur_gl, "to": enum_val})
            if not dry_run:
                try:
                    raw_bk.setdefault("system", {}).setdefault("gl_texture_limit", cur_gl)
                    _PREFS_SESSION_BACKUP.setdefault("system", {}).setdefault("gl_texture_limit", cur_gl)
                    sys_p.gl_texture_limit = enum_val
                    changed.append("system.gl_texture_limit")
                except Exception:
                    pass

    edit_p = getattr(prefs, "edit", None) if prefs is not None else None
    if edit_p is not None and hasattr(edit_p, "undo_memory_limit"):
        cur_undo = int(getattr(edit_p, "undo_memory_limit", 0) or 0)
        target_undo = int(undo_memory_mb) if int(undo_memory_mb) > 0 else recommended_undo_memory_mb()
        if cur_undo == 0 or (int(undo_memory_mb) > 0 and cur_undo != target_undo):
            plan.append({"setting": "preferences.edit.undo_memory_limit", "from": cur_undo, "to": target_undo})
            if not dry_run:
                raw_bk.setdefault("edit", {}).setdefault("undo_memory_limit", cur_undo)
                _PREFS_SESSION_BACKUP.setdefault("edit", {}).setdefault("undo_memory_limit", cur_undo)
                apply_safe_gui_undo_budget(prefs, undo_memory_mb=target_undo, force=True)
                changed.append("edit.undo_memory_limit")

    if not dry_run and changed:
        scene[_TEX_CACHE_BACKUP_PROP] = json.dumps(raw_bk, sort_keys=True)

    return {"dry_run": dry_run, "plan": plan, "changed": changed}


def restore_texture_cache(scene, *, dry_run: bool = True) -> dict:
    """Restore render/cycles/preferences texture-cache & undo settings recorded by ``configure_texture_cache``."""
    import bpy

    raw = scene.get(_TEX_CACHE_BACKUP_PROP)
    bk = json.loads(raw) if (isinstance(raw, str) and raw.startswith("{")) else {}
    sys_bk = dict(_PREFS_SESSION_BACKUP.get("system") or {})
    sys_bk.update(bk.get("system") or {})
    edit_bk = dict(_PREFS_SESSION_BACKUP.get("edit") or {})
    edit_bk.update(bk.get("edit") or {})

    planned = (
        [f"render.{k}" for k in (bk.get("render") or {})]
        + [f"cycles.{k}" for k in (bk.get("cycles") or {})]
        + [f"system.{k}" for k in sys_bk]
        + [f"edit.{k}" for k in edit_bk]
    )
    if dry_run:
        return {"restored_settings": len(planned), "changed": planned}

    changed = []
    r = getattr(scene, "render", None)
    for k, v in (bk.get("render") or {}).items():
        if r is not None and hasattr(r, k):
            setattr(r, k, v)
            changed.append(f"render.{k}")
    cyc = getattr(scene, "cycles", None)
    for k, v in (bk.get("cycles") or {}).items():
        if cyc is not None and hasattr(cyc, k):
            setattr(cyc, k, v)
            changed.append(f"cycles.{k}")
    prefs = getattr(getattr(bpy, "context", None), "preferences", None)
    sys_p = getattr(prefs, "system", None) if prefs is not None else None
    for k, v in sys_bk.items():
        if sys_p is not None and hasattr(sys_p, k):
            try:
                setattr(sys_p, k, v)
                changed.append(f"system.{k}")
            except Exception:
                pass
    edit_p = getattr(prefs, "edit", None) if prefs is not None else None
    for k, v in edit_bk.items():
        if edit_p is not None and hasattr(edit_p, k):
            setattr(edit_p, k, int(v))
            changed.append(f"edit.{k}")
    scene.pop(_TEX_CACHE_BACKUP_PROP, None)
    _PREFS_SESSION_BACKUP.clear()
    return {"restored_settings": len(changed), "changed": changed}
