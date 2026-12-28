# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Painterly brush stroke execution helpers (surface projection, UDIM buffers, batch & UV polyline strokes)."""

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from ...pbr_bake_maps import ensure_uv_map, load_image_hw4, save_image_data
from ...pbr_udim_stream import _GLOBAL_UDIM_CACHE, dab_elliptical_tile, udim_tile_for_uv
from .brush_dynamics import generate_stroke_dabs
from .brush_library import load_scene_brush_library, load_tip_mip_set
from .brush_spec import brush_digest, resolve_brush_config, stroke_default_seed
from .engine import _GLOBAL_DIRTY_TRACKER
from .stroke_session import PbrStrokeSession, _GLOBAL_GEO_TILE_CACHE, _get_evaluated_mesh

CHANNEL_BITS = {"ALL": 3, "COLOR": 1, "RMH": 2}


def _img_uid(img_or_name):
    img = bpy.data.images.get(img_or_name) if isinstance(img_or_name, str) else img_or_name
    return getattr(img, "session_uid", id(img)) if img is not None else None


def call_save_image(save_fn, name, buf, non_color, context, pack):
    try:
        return save_fn(name, buf, non_color=non_color, context=context, pack=pack)
    except TypeError:
        return save_fn(name, buf, non_color=non_color, context=context)


def call_compile_stack(compile_fn, obj, context, *, pack=False, rebuild_nodes=False, dirty_tiles=None):
    try:
        return compile_fn(obj, context=context, pack=pack, rebuild_nodes=rebuild_nodes, dirty_tiles=dirty_tiles), True
    except TypeError:
        return compile_fn(obj, context=context), False


def _tri_uv_at_point(p, v0, v1, v2, uv0, uv1, uv2):
    e0, e1, ep = v1 - v0, v2 - v0, p - v0
    d00, d01, d11, d20, d21 = e0.dot(e0), e0.dot(e1), e1.dot(e1), ep.dot(e0), ep.dot(e1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (0.5 * (uv0[0] + uv1[0]), 0.5 * (uv0[1] + uv1[1]))
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u, v, w = max(0.0, min(1.0, 1.0 - v - w)), max(0.0, min(1.0, v)), max(0.0, min(1.0, w))
    s = max(1e-8, u + v + w)
    u, v, w = u / s, v / s, w / s
    return (u * uv0[0] + v * uv1[0] + w * uv2[0], u * uv0[1] + v * uv1[1] + w * uv2[1])


def project_world_points_to_uvs(obj, world_points, mirror_x=False):
    """Project world-space points onto ``obj`` preserving full UDIM [0..10) coords."""
    ensure_uv_map(obj)
    mesh, eval_owner = _get_evaluated_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        uv_lay = bm.loops.layers.uv.active
        if uv_lay is None:
            return []
        bm.faces.ensure_lookup_table()
        bvh = BVHTree.FromBMesh(bm)
        inv_mw = obj.matrix_world.inverted() if abs(obj.matrix_world.determinant()) > 1e-12 else obj.matrix_world

        def _proj(pts):
            out = []
            for qp in pts:
                loc, _nrm, fidx, _dist = bvh.find_nearest(qp)
                if loc is None or fidx is None or fidx >= len(bm.faces):
                    continue
                f = bm.faces[fidx]
                if len(f.loops) < 3:
                    continue
                l0, l1, l2 = f.loops[0], f.loops[1], f.loops[2]
                uv = _tri_uv_at_point(loc, l0.vert.co, l1.vert.co, l2.vert.co, l0[uv_lay].uv, l1[uv_lay].uv, l2[uv_lay].uv)
                out.append((max(0.0, min(9.9999, float(uv[0]))), max(0.0, min(9.9999, float(uv[1])))))
            return out

        local_pts = [inv_mw @ Vector((float(pt[0]), float(pt[1]), float(pt[2]))) for pt in world_points]
        prim = _proj(local_pts)
        return prim if not mirror_x else prim + _proj([Vector((-p.x, p.y, p.z)) for p in local_pts])
    finally:
        bm.free()
        if eval_owner is not None:
            try:
                eval_owner.to_mesh_clear()
            except Exception:
                pass


def project_world_points_surface(obj, world_points, *, pressures=None, tilts=None):
    """Project world-space stroke points onto ``obj`` evaluated local surface ``(pos, normal)``."""
    ensure_uv_map(obj)
    mesh, eval_owner = _get_evaluated_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.faces.ensure_lookup_table()
        bvh = BVHTree.FromBMesh(bm)
        inv_mw = obj.matrix_world.inverted() if abs(obj.matrix_world.determinant()) > 1e-12 else obj.matrix_world
        has_p = bool(pressures) and len(pressures) == len(world_points)
        has_t = bool(tilts) and len(tilts) == len(world_points)
        samples = []
        for idx, pt in enumerate(world_points):
            v_loc = inv_mw @ Vector((float(pt[0]), float(pt[1]), float(pt[2])))
            loc, nrm, _fi, _dist = bvh.find_nearest(v_loc)
            if loc is None:
                continue
            n = nrm.normalized() if (nrm is not None and nrm.length > 1e-6) else Vector((0.0, 0.0, 1.0))
            samples.append({
                "pos": (float(loc.x), float(loc.y), float(loc.z)),
                "normal": (float(n.x), float(n.y), float(n.z)),
                "pressure": float(pressures[idx]) if has_p else 1.0,
                "tilt": (float(tilts[idx][0]), float(tilts[idx][1])) if has_t else (0.0, 0.0),
                "has_tablet": bool(has_p or has_t),
            })
        return samples
    finally:
        bm.free()
        if eval_owner is not None:
            try:
                eval_owner.to_mesh_clear()
            except Exception:
                pass


def load_layer_buffers_for_udims(obj, lay, res, udims, *, paint_target, roughness, metallic, height_offset,
                                 preview_mode=False, load_fn=None):
    loader = load_fn or load_image_hw4
    pre_c, pre_r = {}, {}
    for tile in sorted(set(udims)):
        suffix = "" if tile == 1001 else f".{tile}"
        if paint_target == "MASK":
            ex_m = lay.get("mask_image") if tile == 1001 else (lay.get("udim_mask_images") or {}).get(str(tile))
            mname = ex_m or f"{obj.name[:16]}_Mask_{lay['name'][:16]}{suffix}"
            mbuf = None if preview_mode else _GLOBAL_UDIM_CACHE.get(mname, tile, res, uid=_img_uid(mname))
            if mbuf is None:
                mbuf = loader(mname, res, res) if (ex_m or bpy.data.images.get(mname) is not None) else np.ones((res, res, 4), dtype=np.float32)
            pre_c[tile] = mbuf.copy()
            continue
        ex_c = lay.get("paint_image") if tile == 1001 else (lay.get("udim_paint_images") or {}).get(str(tile))
        ex_r = lay.get("paint_rmh_image") if tile == 1001 else (lay.get("udim_rmh_images") or {}).get(str(tile))
        cname = ex_c or f"{obj.name[:16]}_Paint_{lay['name'][:16]}{suffix}"
        rname = ex_r or f"{obj.name[:16]}_RMH_{lay['name'][:16]}{suffix}"
        cbuf = None if preview_mode else _GLOBAL_UDIM_CACHE.get(cname, tile, res, uid=_img_uid(cname))
        if cbuf is None:
            cbuf = loader(cname, res, res) if (ex_c or bpy.data.images.get(cname) is not None) else np.zeros((res, res, 4), dtype=np.float32)
        rbuf = None if preview_mode else _GLOBAL_UDIM_CACHE.get(rname, tile, res, uid=_img_uid(rname))
        if rbuf is None:
            if ex_r or bpy.data.images.get(rname) is not None:
                rbuf = loader(rname, res, res)
            else:
                rbuf = np.zeros((res, res, 4), dtype=np.float32)
                rbuf[..., 0], rbuf[..., 1], rbuf[..., 2], rbuf[..., 3] = float(roughness), float(metallic), 0.5 + 0.5 * float(height_offset), 1.0
        pre_c[tile] = cbuf.copy()
        pre_r[tile] = rbuf.copy()
    return pre_c, (None if paint_target == "MASK" else pre_r)


def save_layer_buffers_for_udims(obj, lay, res, out_c, out_r, *, paint_target, context=None, pack=True,
                                 preview_mode=False, save_fn=None):
    saver = save_fn or save_image_data
    dirty_names = []
    for tile, cbuf in out_c.items():
        suffix = "" if tile == 1001 else f".{tile}"
        if paint_target == "MASK":
            ex_m = lay.get("mask_image") if tile == 1001 else (lay.get("udim_mask_images") or {}).get(str(tile))
            mname = ex_m or f"{obj.name[:16]}_Mask_{lay['name'][:16]}{suffix}"
            saved_m = call_save_image(saver, mname, cbuf, True, context, pack)
            if not preview_mode:
                _GLOBAL_UDIM_CACHE.put(saved_m.name, tile, cbuf, uid=_img_uid(saved_m))
            if hasattr(saved_m, "update"):
                saved_m.update()
            if tile == 1001:
                lay["mask_image"] = saved_m.name
            else:
                lay.setdefault("udim_mask_images", {})[str(tile)] = saved_m.name
            dirty_names.append(saved_m.name)
            continue
        ex_c = lay.get("paint_image") if tile == 1001 else (lay.get("udim_paint_images") or {}).get(str(tile))
        ex_r = lay.get("paint_rmh_image") if tile == 1001 else (lay.get("udim_rmh_images") or {}).get(str(tile))
        cname = ex_c or f"{obj.name[:16]}_Paint_{lay['name'][:16]}{suffix}"
        rname = ex_r or f"{obj.name[:16]}_RMH_{lay['name'][:16]}{suffix}"
        saved_c = call_save_image(saver, cname, cbuf, False, context, pack)
        if not preview_mode:
            _GLOBAL_UDIM_CACHE.put(saved_c.name, tile, cbuf, uid=_img_uid(saved_c))
        if hasattr(saved_c, "update"):
            saved_c.update()
        dirty_names.append(saved_c.name)
        if tile == 1001:
            lay["paint_image"] = saved_c.name
        else:
            lay.setdefault("udim_paint_images", {})[str(tile)] = saved_c.name
        if out_r is not None and tile in out_r:
            rbuf = out_r[tile]
            saved_r = call_save_image(saver, rname, rbuf, True, context, pack)
            if not preview_mode:
                _GLOBAL_UDIM_CACHE.put(saved_r.name, tile, rbuf, uid=_img_uid(saved_r))
            if hasattr(saved_r, "update"):
                saved_r.update()
            dirty_names.append(saved_r.name)
            if tile == 1001:
                lay["paint_rmh_image"] = saved_r.name
            else:
                lay.setdefault("udim_rmh_images", {})[str(tile)] = saved_r.name
    return dirty_names


def paint_painterly_stroke(obj, lay, res, *, points_3d=None, uv_point=None, uv_points=None,
                           base_color=(0.85, 0.35, 0.25, 1.0), roughness=0.5, metallic=0.0, height_offset=0.0,
                           brush_radius=0.08, brush_hardness=None, brush_flow=None, opacity=None,
                           paint_target="CHANNELS", channels="ALL", mask_value=None,
                           stencil="ROUND_SOFT", brush_preset=None, brush_override=None,
                           seed=None, radius_space="UV", mirror_x=False,
                           pressures=None, tilts=None, pressure_gamma=1.0, tilt_gamma=1.0, tilt_aspect_strength=0.65,
                           context=None, scene=None, pack=True, raw_stencil=None, dirty_tiles_out=None,
                           strict=True, preview_mode=None, save_fn=None, load_fn=None):
    """Execute one deterministic painterly PBR stroke (3D SURFACE splats or TEXEL UV point/polyline)."""
    ensure_uv_map(obj)
    is_prev = (context is not None and hasattr(context, "track_id")) if preview_mode is None else bool(preview_mode)
    scene_lib = load_scene_brush_library(scene)
    flat = {"_raw_stencil": raw_stencil, "stencil": stencil}
    if brush_hardness is not None:
        flat["brush_hardness"] = brush_hardness
    if brush_flow is not None:
        flat["brush_flow"] = brush_flow
    if opacity is not None:
        flat["opacity"] = opacity
    cfg, eff_hard, eff_flow, eff_opac = resolve_brush_config(
        brush_preset, brush_override, flat, scene_presets=scene_lib["presets"], strict=strict,
    )
    eff_seed = int(seed) if seed is not None else stroke_default_seed({
        "pts": points_3d or [], "uv": uv_point or [], "uvs": uv_points or [], "preset": brush_preset, "brush": cfg,
    })
    main_tip = load_tip_mip_set(cfg["tip"]["id"], scene=scene, strict=strict)
    dual_cfg = cfg.get("dual")
    dual_tip = load_tip_mip_set(dual_cfg["tip"], scene=scene, strict=strict) if isinstance(dual_cfg, dict) else None
    tips = [main_tip, dual_tip] if dual_tip is not None else [main_tip]

    use_surface = bool(points_3d)
    geo_entry = _GLOBAL_GEO_TILE_CACHE.prepare_for_object(obj, res) if use_surface else None
    tpu = geo_entry["texels_per_unit"] if geo_entry is not None else float(res)
    ch_name = str(channels or "ALL").upper()
    ch_bits = CHANNEL_BITS.get(ch_name, 3)

    if use_surface:
        samples = project_world_points_surface(obj, points_3d, pressures=pressures, tilts=tilts)
        if not samples:
            return {"dabs": 0, "brush_digest": brush_digest(cfg), "seed": eff_seed, "backend": "EMPTY",
                    "brush_backend": "EMPTY", "resolve_backend": "EMPTY", "resolved_preset": brush_preset or "",
                    "tip_id": cfg["tip"]["id"], "effective_hardness": eff_hard, "effective_flow": eff_flow,
                    "effective_opacity": eff_opac, "channels": ch_name, "warnings": [], "lost_features": []}
        rad_eff = max(1e-4, float(brush_radius)) if str(radius_space or "UV").upper() == "SCENE" else max(1e-4, float(brush_radius) * float(res) / max(1.0, tpu))
        base_diam_px, footprint = max(2.0, 2.0 * rad_eff * tpu), "SURFACE"
    else:
        raw_uvs = list(uv_points) if uv_points else [uv_point or (0.5, 0.5)]
        has_p = bool(pressures) and len(pressures) == len(raw_uvs)
        has_t = bool(tilts) and len(tilts) == len(raw_uvs)
        samples = []
        for idx, pt in enumerate(raw_uvs):
            udim, lu, lv = udim_tile_for_uv(float(pt[0]), float(pt[1]))
            samples.append({
                "pos": (lu * res, lv * res, 0.0), "normal": (0.0, 0.0, 1.0), "udim": udim,
                "pressure": float(pressures[idx]) if has_p else 1.0,
                "tilt": (float(tilts[idx][0]), float(tilts[idx][1])) if has_t else (0.0, 0.0),
                "has_tablet": bool(has_p or has_t),
            })
        rad_eff = max(1.0, float(brush_radius) * float(res))
        base_diam_px, footprint = 2.0 * rad_eff, "TEXEL"

    rmh_base = (float(roughness), float(metallic), 0.5 + 0.5 * float(height_offset))
    dabs, _seq, _mc, _dc, _id = generate_stroke_dabs(
        samples, cfg, base_radius=rad_eff, base_hardness=eff_hard, base_flow=eff_flow, base_opacity=eff_opac,
        fg_rgb=base_color[:3], rmh_base=rmh_base, seed=eff_seed, main_tip_set=main_tip, dual_tip_set=dual_tip,
        footprint=footprint, resolution=res, texels_per_unit=tpu, mirror_x=bool(mirror_x),
        pressure_gamma=pressure_gamma, tilt_gamma=tilt_gamma, tilt_aspect_strength=tilt_aspect_strength,
    )
    trn_op = (cfg.get("transfer") or {}).get("opacity") or {}
    need_op = float(trn_op.get("jitter", 0.0)) > 0.0 or str(trn_op.get("control") or "OFF").upper() != "OFF"
    m_val = float(mask_value) if mask_value is not None else float(base_color[0])
    session = PbrStrokeSession(
        res, footprint=footprint, target=paint_target, channels=ch_bits,
        has_opacity_plane=need_op, has_dual_plane=(dual_tip is not None),
        dual_mode=(dual_cfg or {}).get("mode", "MULTIPLY"), wet_cfg=cfg.get("wet_edges"),
        base_diam_px=base_diam_px, constant_opacity=eff_opac * float(base_color[3]), mask_value=m_val,
        noise_amount=float(cfg.get("noise", 0.0)), noise_seed=eff_seed, geo_entry=geo_entry,
    )
    touched, used_backend = session.add_dabs(dabs, tips)
    resolve_backend, resolved_keys = "EMPTY", set()
    udims = sorted({k[0] for k in touched})
    if touched:
        pre_c, pre_r = load_layer_buffers_for_udims(
            obj, lay, res, udims, paint_target=paint_target,
            roughness=roughness, metallic=metallic, height_offset=height_offset,
            preview_mode=is_prev, load_fn=load_fn,
        )
        out_c = {u: b.copy() for u, b in pre_c.items()}
        out_r = ({u: b.copy() for u, b in pre_r.items()} if pre_r is not None else None)
        resolved_keys, resolve_backend = session.resolve_into_buffers(
            pre_c, pre_r, out_c, out_r, dither_8bit=True, dither_seed=eff_seed,
        )
        save_layer_buffers_for_udims(
            obj, lay, res, out_c, out_r, paint_target=paint_target,
            context=context, pack=pack, preview_mode=is_prev, save_fn=save_fn,
        )
        for (ud, tx, ty) in resolved_keys:
            if ud == 1001:
                if not is_prev:
                    _GLOBAL_DIRTY_TRACKER.mark_tiles(f"{obj.name}:1001", [(tx, ty)])
                if dirty_tiles_out is not None:
                    dirty_tiles_out.add((tx, ty))
    info = {
        "dabs": len(dabs), "dirty_tiles": len(resolved_keys), "touched_udims": udims,
        "brush_digest": brush_digest(cfg), "seed": eff_seed, "backend": used_backend,
        "brush_backend": used_backend, "resolve_backend": resolve_backend,
        "resolved_preset": str(brush_preset or ""), "tip_id": cfg["tip"]["id"],
        "effective_hardness": eff_hard, "effective_flow": eff_flow, "effective_opacity": eff_opac,
        "channels": ch_name, "warnings": [], "lost_features": [],
    }
    if float(cfg.get("buildup", 0.0)) > 0.0:
        info["buildup_note"] = "buildup_noop_in_batch_stroke"
        info["warnings"].append("buildup is interactive-only and is a no-op in batch strokes")
    return info


def dab_multichannel_uvs(obj, lay, res, uv_points, base_color, roughness, metallic, height_offset,
                         brush_radius, brush_hardness, brush_flow, opacity, paint_target="CHANNELS", context=None,
                         *, aspect=1.0, angle_rad=0.0, pack=True, stencil="ROUND_SOFT", dirty_tiles_out=None,
                         save_fn=None, load_fn=None):
    """Apply smooth antialiased multi-channel UV dabs onto ``lay`` (backward-compatible helper)."""
    if not uv_points:
        return 0
    is_prev = context is not None and hasattr(context, "track_id")
    hard = max(0.0, min(0.99, float(brush_hardness)))
    flow = max(0.01, min(1.0, float(brush_flow))) * max(0.0, min(1.0, float(opacity)))
    asp = max(1.0, min(4.0, float(aspect)))
    by_tile = {}
    for u, v in uv_points:
        tile, ul, vl = udim_tile_for_uv(u, v)
        by_tile.setdefault(tile, []).append((ul, vl))
    pre_c, pre_r = load_layer_buffers_for_udims(
        obj, lay, res, list(by_tile.keys()), paint_target=paint_target,
        roughness=roughness, metallic=metallic, height_offset=height_offset,
        preview_mode=is_prev, load_fn=load_fn,
    )
    col_rgba = (float(base_color[0]), float(base_color[1]), float(base_color[2]), 1.0)
    rmh_rgba = (float(roughness), float(metallic), 0.5 + 0.5 * float(height_offset), 1.0)
    eff_flow = flow * float(base_color[3])
    for tile, tile_dabs in by_tile.items():
        if paint_target == "MASK":
            col_m = (float(base_color[0]), float(base_color[0]), float(base_color[0]), 1.0)
            for ul, vl in tile_dabs:
                rect = dab_elliptical_tile(pre_c[tile], ul, vl, col_m, radius=brush_radius, hardness=hard, flow=flow, aspect=asp, angle_rad=angle_rad, stencil=stencil)
                if rect is not None and tile == 1001:
                    hits = _GLOBAL_DIRTY_TRACKER.mark_bbox(f"{obj.name}:1001", *rect, res) if not is_prev else []
                    if dirty_tiles_out is not None:
                        dirty_tiles_out.update(hits)
            continue
        for ul, vl in tile_dabs:
            rect = dab_elliptical_tile(pre_c[tile], ul, vl, col_rgba, radius=brush_radius, hardness=hard, flow=eff_flow, aspect=asp, angle_rad=angle_rad, stencil=stencil)
            dab_elliptical_tile(pre_r[tile], ul, vl, rmh_rgba, radius=brush_radius, hardness=hard, flow=eff_flow, aspect=asp, angle_rad=angle_rad, stencil=stencil)
            if rect is not None and tile == 1001:
                hits = _GLOBAL_DIRTY_TRACKER.mark_bbox(f"{obj.name}:1001", *rect, res) if not is_prev else []
                if dirty_tiles_out is not None:
                    dirty_tiles_out.update(hits)
    save_layer_buffers_for_udims(
        obj, lay, res, pre_c, pre_r, paint_target=paint_target,
        context=context, pack=pack, preview_mode=is_prev, save_fn=save_fn,
    )
    return len(uv_points)
