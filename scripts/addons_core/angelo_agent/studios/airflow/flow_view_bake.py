# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless-verifiable Blender Flow View object baker & cleanup helpers."""

import numpy as np

from .cache import read_airflow_cache_frame
from .spec import FLOW_VIEW_OBJ_PREFIX


def _unlink_owned_from_scene(scene, old, *, defer_purge=False):
    import bpy
    unlinked_cols = []
    if scene.collection.objects.get(old.name) is old:
        scene.collection.objects.unlink(old)
        unlinked_cols.append(scene.collection)
    other_cols = set()
    for sc in getattr(bpy.data, "scenes", ()):
        if sc is not scene and getattr(sc, "collection", None) is not None:
            other_cols.add(sc.collection)
            other_cols.update(sc.collection.children_recursive)
    for col in scene.collection.children_recursive:
        if col not in other_cols and col.objects.get(old.name) is old:
            col.objects.unlink(old)
            unlinked_cols.append(col)
    if not defer_purge:
        _purge_unlinked_owned(old)
    return unlinked_cols


def _purge_unlinked_owned(old):
    import bpy
    if old is None:
        return
    try:
        if old.users != 0:
            return
    except ReferenceError:
        return
    old_data = old.data
    mats = list(getattr(old_data, "materials", ()) or ()) if old_data is not None else []
    bpy.data.objects.remove(old)
    if old_data is not None and old_data.users == 0:
        if isinstance(old_data, bpy.types.Mesh):
            bpy.data.meshes.remove(old_data)
        elif isinstance(old_data, bpy.types.Curve):
            bpy.data.curves.remove(old_data)
    for mat in mats:
        if mat is not None and mat.users == 0 and ("angelo_flow_view" in mat or mat.name.startswith(FLOW_VIEW_OBJ_PREFIX)):
            bpy.data.materials.remove(mat)


def snapshot_overlay_state():
    from .flow_view import _OVERLAY_STATE
    return {
        "mode": _OVERLAY_STATE.get("mode", "OFF"),
        "cache_path": _OVERLAY_STATE.get("cache_path", ""),
        "frame": _OVERLAY_STATE.get("frame", 1),
        "axis": _OVERLAY_STATE.get("axis", "Y"),
        "fraction": _OVERLAY_STATE.get("fraction", 0.5),
        "count": _OVERLAY_STATE.get("count", 36),
        "expected_recipe_digest": _OVERLAY_STATE.get("expected_recipe_digest"),
        "strict_frame": bool(_OVERLAY_STATE.get("strict_frame", False)),
    }


def restore_overlay_state(snap, scene=None):
    from .flow_view import disable_flow_view_overlay, enable_flow_view_overlay
    if not isinstance(snap, dict) or str(snap.get("mode") or "OFF").upper() == "OFF" or not snap.get("cache_path"):
        disable_flow_view_overlay()
        return
    try:
        enable_flow_view_overlay(
            snap["cache_path"], frame=int(snap.get("frame", 1)), mode=snap["mode"],
            axis=snap.get("axis", "Y"), fraction=float(snap.get("fraction", 0.5)),
            count=int(snap.get("count", 36)), expected_recipe_digest=snap.get("expected_recipe_digest"),
            scene=scene, strict_frame=bool(snap.get("strict_frame", False)),
        )
    except Exception:
        disable_flow_view_overlay()


def clear_flow_view_objects(scene):
    """Remove all Angelo-owned Flow View objects/materials in ``scene`` and disable the viewport overlay."""
    from .flow_view import disable_flow_view_overlay
    removed = []
    if scene is not None:
        for obj in [o for o in list(scene.objects) if "angelo_flow_view" in o]:
            removed.append(obj.name)
            _unlink_owned_from_scene(scene, obj)
    disable_flow_view_overlay()
    return {"removed_objects": removed, "removed_count": len(removed), "overlay_disabled": True}


def bake_flow_view_objects(scene, cache_path, *, frame=1, mode="STREAMLINES", axis="Y",
                           fraction=0.5, count=36, name_prefix=FLOW_VIEW_OBJ_PREFIX,
                           expected_recipe_digest=None, strict_frame=False, keep_for_render=False,
                           link_fn=None, session=None):
    """Materialize headless-verifiable Flow View Blender objects (Domain Box, Streamlines, Tracers, Cells, or Slice)."""
    import bpy
    from .flow_view import (
        _BOX_EDGES, _domain_corners, _sample_active_cells, _sample_tracer_streaks,
        extract_slice_data, speed_to_rgba, trace_cached_streamlines,
    )

    mode_u = str(mode or "STREAMLINES").upper()
    decoded = read_airflow_cache_frame(
        cache_path, frame, expected_recipe_digest=expected_recipe_digest, strict_frame=strict_frame,
    )
    meta = decoded["meta"]
    vel, press, solid = decoded["vel"], decoded["pressure"], decoded["solid"]
    obj_name = f"{name_prefix}{mode_u.title()}_F{int(decoded['frame']):04d}"

    old = scene.objects.get(obj_name) if scene is not None else None
    if old is not None and "angelo_flow_view" in old and link_fn is None:
        _unlink_owned_from_scene(scene, old)

    def _finish_obj(obj):
        obj["angelo_flow_view"] = mode_u
        obj.hide_render = not bool(keep_for_render)
        if callable(link_fn):
            link_fn(obj)
        else:
            scene.collection.objects.link(obj)
        return obj

    if mode_u == "DOMAIN_PREVIEW":
        corners = _domain_corners(meta["domain_min"], int(meta["nx"]), int(meta["ny"]), int(meta["nz"]), float(meta["dx"]))
        me = bpy.data.meshes.new(obj_name)
        me.from_pydata(corners.tolist(), list(_BOX_EDGES), [])
        me.update()
        obj = _finish_obj(bpy.data.objects.new(obj_name, me))
        obj.display_type = "WIRE"
        return {"object_name": obj.name, "base_name": obj_name, "mode": mode_u, "frame": int(decoded["frame"]), "verts": 8, "edges": 12, "hide_render": bool(obj.hide_render)}

    if mode_u in ("STREAMLINES", "TRACERS"):
        traced = (
            _sample_tracer_streaks(vel, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]), count=count, dt=1.0 / max(1.0, float(meta.get("fps", 24.0))), session=session)
            if mode_u == "TRACERS"
            else trace_cached_streamlines(vel, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]), count=count, session=session)
        )
        curve_data = bpy.data.curves.new(obj_name, type="CURVE")
        curve_data.dimensions = "3D"
        curve_data.bevel_depth = max(0.001, float(meta["dx"]) * (0.04 if mode_u == "TRACERS" else 0.06))
        for pts, _spds in traced:
            sp = curve_data.splines.new("POLY")
            sp.points.add(len(pts) - 1)
            flat = np.ones((len(pts), 4), dtype=np.float32)
            flat[:, :3] = pts
            sp.points.foreach_set("co", flat.ravel())
        obj = _finish_obj(bpy.data.objects.new(obj_name, curve_data))
        return {"object_name": obj.name, "base_name": obj_name, "mode": mode_u, "frame": int(decoded["frame"]), "spline_count": len(traced), "hide_render": bool(obj.hide_render)}

    if mode_u == "CELLS":
        c_pts, c_spds, peak = _sample_active_cells(vel, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]))
        me = bpy.data.meshes.new(obj_name)
        me.from_pydata(c_pts.tolist(), [], [])
        me.update()
        if len(c_pts) > 0:
            col_attr = me.color_attributes.new(name="angelo_flow_color", type="FLOAT_COLOR", domain="POINT")
            col_attr.data.foreach_set("color", np.asarray([speed_to_rgba(float(sp) / peak) for sp in c_spds], dtype=np.float32).ravel())
            me.attributes.new(name="angelo_flow_speed", type="FLOAT", domain="POINT").data.foreach_set("value", c_spds)
        obj = _finish_obj(bpy.data.objects.new(obj_name, me))
        return {"object_name": obj.name, "base_name": obj_name, "mode": mode_u, "frame": int(decoded["frame"]), "active_cell_points": len(c_pts), "peak_value": round(float(peak), 4), "hide_render": bool(obj.hide_render)}

    sl = extract_slice_data(vel, press, solid, domain_min=meta["domain_min"], dx=float(meta["dx"]), axis=axis, fraction=fraction, quantity="PRESSURE" if mode_u == "SLICE_PRESSURE" else "SPEED")
    pts, v_sl, dx_f = sl["points"], sl["vel"], float(meta["dx"])
    h, w = pts.shape[:2]
    verts, faces = pts.reshape(-1, 3).tolist(), [(r * w + c, r * w + c + 1, (r + 1) * w + c + 1, (r + 1) * w + c) for r in range(h - 1) for c in range(w - 1)]
    flat_nv, flat_sol = sl["norm_val"].reshape(-1), sl["solid"].reshape(-1)
    rgba_list = [(0.35, 0.35, 0.38, 1.0) if flat_sol[i] else speed_to_rgba(float(flat_nv[i])) for i in range(len(flat_nv))]
    spd_list = np.linalg.norm(v_sl.reshape(-1, 3), axis=1).astype(np.float32).tolist()
    arrow_cnt = 0
    if mode_u == "SLICE_ARROWS":
        ax_u = str(axis or "Y").upper()
        nrm = np.array([1.0, 0.0, 0.0] if ax_u == "X" else ([0.0, 0.0, 1.0] if ax_u == "Z" else [0.0, 1.0, 0.0]), dtype=np.float64)
        stride, pk_spd = max(1, min(h, w) // 10), max(1e-5, float(np.max(spd_list)) if spd_list else 1.0)
        for r in range(0, h, stride):
            for c in range(0, w, stride):
                if sl["solid"][r, c]: continue
                vv = np.asarray(v_sl[r, c], dtype=np.float64)
                sp = float(np.linalg.norm(vv))
                if sp < 0.01 * pk_spd: continue
                d = vv / sp
                side = np.cross(d, nrm)
                if np.linalg.norm(side) < 1e-4: side = np.cross(d, np.array([0.0, 0.0, 1.0] if ax_u != "Z" else [1.0, 0.0, 0.0]))
                side = side / max(1e-6, float(np.linalg.norm(side)))
                L, W = dx_f * stride * (0.28 + 0.55 * min(1.0, sp / pk_spd)), dx_f * stride * 0.16
                base = np.asarray(pts[r, c], dtype=np.float64) + nrm * (0.04 * dx_f)
                bi = len(verts)
                verts.extend([(base - side * W).tolist(), (base + side * W).tolist(), (base + d * L).tolist()])
                faces.append((bi, bi + 1, bi + 2))
                col_a = speed_to_rgba(min(1.0, sp / pk_spd))
                rgba_list.extend([col_a, col_a, col_a]); spd_list.extend([sp, sp, sp]); arrow_cnt += 1
    me = bpy.data.meshes.new(obj_name)
    me.from_pydata(verts, [], faces); me.update()
    me.color_attributes.new(name="angelo_flow_color", type="FLOAT_COLOR", domain="POINT").data.foreach_set("color", np.asarray(rgba_list, dtype=np.float32).ravel())
    me.attributes.new(name="angelo_flow_speed", type="FLOAT", domain="POINT").data.foreach_set("value", np.asarray(spd_list, dtype=np.float32))
    mat = bpy.data.materials.new(f"{obj_name}_Mat"); mat["angelo_flow_view"] = True; mat.use_nodes = True; nt = mat.node_tree; nt.nodes.clear()
    out_n, em_n, attr_n = nt.nodes.new("ShaderNodeOutputMaterial"), nt.nodes.new("ShaderNodeEmission"), nt.nodes.new("ShaderNodeAttribute")
    attr_n.attribute_name = "angelo_flow_color"; nt.links.new(attr_n.outputs["Color"], em_n.inputs["Color"]); nt.links.new(em_n.outputs["Emission"], out_n.inputs["Surface"])
    me.materials.append(mat)
    obj = _finish_obj(bpy.data.objects.new(obj_name, me))
    res_d = {"object_name": obj.name, "base_name": obj_name, "mode": mode_u, "frame": int(decoded["frame"]), "verts": len(verts), "faces": len(faces), "peak_value": round(sl["peak_value"], 4), "hide_render": bool(obj.hide_render)}
    if mode_u == "SLICE_ARROWS": res_d["arrow_count"] = arrow_cnt
    return res_d
