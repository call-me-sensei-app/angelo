# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Low-LoD SubD Control Cage authoring: Bought-Asset Reconstruction, Reverse-SubD,
Holding Loops, Crease/Bevel Weights, Flow Connect & Baked-Bevel Conversion."""

from __future__ import annotations

import contextlib
import math

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .audit import audit_subd_topology, compute_two_sided_hausdorff


@contextlib.contextmanager
def _object_mode_guard(obj, scene=None):
    """Flush Edit/Sculpt mode into OBJECT mode before mutating mesh data/attributes, then restore cleanly."""
    prev_mode = getattr(obj, "mode", "OBJECT")
    vl = (scene.view_layers[0] if (scene is not None and scene.view_layers) else getattr(bpy.context, "view_layer", None))
    switched = False
    if prev_mode != "OBJECT":
        try:
            if vl is not None:
                with bpy.context.temp_override(scene=scene or bpy.context.scene, view_layer=vl, active_object=obj, object=obj):
                    bpy.ops.object.mode_set(mode="OBJECT")
            else:
                bpy.ops.object.mode_set(mode="OBJECT")
            switched = True
        except Exception:
            try:
                obj.update_from_editmode()
            except Exception:
                pass
    try:
        yield
    finally:
        if switched and prev_mode != "OBJECT":
            try:
                if vl is not None:
                    with bpy.context.temp_override(scene=scene or bpy.context.scene, view_layer=vl, active_object=obj, object=obj):
                        bpy.ops.object.mode_set(mode=prev_mode)
                else:
                    bpy.ops.object.mode_set(mode=prev_mode)
            except Exception:
                pass


def _ensure_single_user(obj):
    """Make ``obj.data`` single-user before any in-place mesh mutation so sibling instances are never corrupted."""
    if obj.data is not None and obj.data.users > 1:
        obj.data = obj.data.copy()
    return obj.data


def _mean_abs_scale(obj) -> float:
    s = obj.matrix_world.to_scale()
    m = (abs(float(s.x)) + abs(float(s.y)) + abs(float(s.z))) / 3.0
    return m if m > 1e-6 else 1.0


def _mesh_volume(obj) -> float:
    me = obj.data
    if me is None or len(me.polygons) == 0:
        return 0.0
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        return abs(float(bm.calc_volume(signed=True))) * abs(float(obj.matrix_world.to_3x3().determinant()))
    finally:
        bm.free()


def _ensure_float_edge_attr(me, name: str):
    attr = me.attributes.get(name)
    if attr is None or attr.domain != "EDGE" or attr.data_type != "FLOAT":
        if attr is not None:
            me.attributes.remove(attr)
        attr = me.attributes.new(name=name, type="FLOAT", domain="EDGE")
    return attr


def _select_sharp_or_indexed_edges(bm, sharp_angle_deg: float, edge_indices=None) -> list:
    if edge_indices:
        idx_set = set(int(i) for i in edge_indices)
        return [e for e in bm.edges if e.index in idx_set]
    sharp_rad = math.radians(float(sharp_angle_deg))
    out = []
    for e in bm.edges:
        if len(e.link_faces) == 2 and (e.calc_face_angle(0.0) >= sharp_rad or not e.smooth):
            out.append(e)
    return out


def _ensure_subsurf_last(obj, viewport_levels: int, render_levels: int):
    sm = next((m for m in obj.modifiers if m.type == "SUBSURF"), None)
    if sm is None:
        sm = obj.modifiers.new("Angelo_RenderSubD", "SUBSURF")
    sm.subdivision_type = "CATMULL_CLARK"
    sm.levels = int(viewport_levels)
    sm.render_levels = int(render_levels)
    sm.use_creases = True
    # Move Subsurf to the last unpinned slot so GPU subdivision stays active even if another modifier is pinned last
    idx = obj.modifiers.find(sm.name)
    if idx >= 0 and len(obj.modifiers) > 1:
        pinned_tail = 0
        for m in reversed(obj.modifiers):
            if m != sm and bool(getattr(m, "use_pin_to_last", False)):
                pinned_tail += 1
            else:
                break
        target_idx = max(0, len(obj.modifiers) - 1 - pinned_tail)
        if idx != target_idx:
            obj.modifiers.move(idx, target_idx)
    return sm


def add_holding_loops(obj, *, sharp_angle_deg=32.0, offset_m=0.015, edge_indices=None, attach_subsurf=True, viewport_levels=0, render_levels=2, dry_run=True) -> dict:
    """Insert symmetric twin holding/support edge loops on both sides of sharp edges (pure quad bevel, profile=1.0)."""
    with _object_mode_guard(obj):
        me = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            bm.edges.ensure_lookup_table()
            bm.normal_update()
            targets = _select_sharp_or_indexed_edges(bm, sharp_angle_deg, edge_indices)
            f_before = len(bm.faces)
            if dry_run or not targets:
                return {"dry_run": dry_run, "object": obj.name, "sharp_edges_found": len(targets), "faces_before": f_before, "faces_after": f_before, "changed": []}
            me = _ensure_single_user(obj)
            local_offset = float(offset_m) / _mean_abs_scale(obj)
            bmesh.ops.bevel(
                bm, geom=targets, offset=local_offset, offset_type="OFFSET",
                segments=2, profile=1.0, affect="EDGES", clamp_overlap=True,
            )
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            f_after = len(bm.faces)
            bm.to_mesh(me)
            me.update()
        finally:
            bm.free()

        if attach_subsurf:
            _ensure_subsurf_last(obj, viewport_levels, render_levels)
    return {
        "dry_run": False, "object": obj.name, "sharp_edges_supported": len(targets),
        "holding_offset_m": float(offset_m), "faces_before": f_before, "faces_after": f_after,
        "changed": [obj.name],
    }


def set_crease_weights(obj, *, sharp_angle_deg=32.0, crease_weight=0.85, edge_indices=None, attach_subsurf=True, viewport_levels=0, render_levels=2, dry_run=True) -> dict:
    """Set Blender 5.3 ``crease_edge`` mesh attribute on sharp or indexed edges and attach render-time SubD."""
    with _object_mode_guard(obj):
        me = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            bm.edges.ensure_lookup_table()
            bm.normal_update()
            targets = [e.index for e in _select_sharp_or_indexed_edges(bm, sharp_angle_deg, edge_indices)]
        finally:
            bm.free()

        if dry_run or not targets:
            return {"dry_run": dry_run, "object": obj.name, "edges_matched": len(targets), "crease_weight": float(crease_weight), "changed": []}

        me = _ensure_single_user(obj)
        attr = _ensure_float_edge_attr(me, "crease_edge")
        vals = np.zeros(len(me.edges), dtype=np.float32)
        attr.data.foreach_get("value", vals)
        w = max(0.0, min(1.0, float(crease_weight)))
        for idx in targets:
            if 0 <= idx < len(vals):
                vals[idx] = w
        attr.data.foreach_set("value", vals)
        me.update()
        if attach_subsurf:
            _ensure_subsurf_last(obj, viewport_levels, render_levels)
    return {"dry_run": False, "object": obj.name, "edges_creased": len(targets), "crease_weight": w, "changed": [obj.name]}


def set_bevel_weights(
    obj, *, sharp_angle_deg=32.0, bevel_weight=1.0, bevel_width_m=0.008, bevel_segments=2,
    edge_indices=None, attach_subsurf=True, viewport_levels=0, render_levels=2, dry_run=True,
) -> dict:
    """Set Blender 5.3 ``bevel_weight_edge`` attribute + non-destructive BEVEL(WEIGHT) + render-time GPU SubD."""
    with _object_mode_guard(obj):
        me = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            bm.edges.ensure_lookup_table()
            bm.normal_update()
            targets = [e.index for e in _select_sharp_or_indexed_edges(bm, sharp_angle_deg, edge_indices)]
        finally:
            bm.free()

        if dry_run or not targets:
            return {"dry_run": dry_run, "object": obj.name, "edges_matched": len(targets), "bevel_weight": float(bevel_weight), "changed": []}

        me = _ensure_single_user(obj)
        attr = _ensure_float_edge_attr(me, "bevel_weight_edge")
        vals = np.zeros(len(me.edges), dtype=np.float32)
        attr.data.foreach_get("value", vals)
        w = max(0.0, min(1.0, float(bevel_weight)))
        for idx in targets:
            if 0 <= idx < len(vals):
                vals[idx] = w
        attr.data.foreach_set("value", vals)
        me.update()

        local_width = float(bevel_width_m) / _mean_abs_scale(obj)
        bmod = next((m for m in obj.modifiers if m.type == "BEVEL"), None)
        if bmod is None:
            bmod = obj.modifiers.new("Angelo_SubDBevel", "BEVEL")
        bmod.limit_method = "WEIGHT"
        bmod.width = local_width
        bmod.segments = int(bevel_segments)
        bmod.miter_outer = "MITER_ARC"
        bmod.use_clamp_overlap = True

        if attach_subsurf:
            _ensure_subsurf_last(obj, viewport_levels, render_levels)
    return {
        "dry_run": False, "object": obj.name, "edges_weighted": len(targets),
        "bevel_weight": w, "bevel_width_m": float(bevel_width_m), "bevel_segments": int(bevel_segments),
        "bevel_modifier": bmod.name,
        "changed": [obj.name],
    }


def flow_connect_edges(obj, *, edge_indices=None, strength=0.85, dry_run=True) -> dict:
    """Relax vertices along selected/interior quad edge loops onto smooth Catmull-Rom curvature flow."""
    with _object_mode_guard(obj):
        me = obj.data
        bm = bmesh.new()
        moved = 0
        try:
            bm.from_mesh(me)
            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            if edge_indices:
                idx_set = set(int(i) for i in edge_indices)
                seed_verts = {v for e in bm.edges if e.index in idx_set for v in e.verts}
            else:
                seed_verts = {
                    v for v in bm.verts
                    if len(v.link_edges) == 4 and all(len(e.link_faces) == 2 and e.smooth for e in v.link_edges)
                }
            if dry_run or not seed_verts:
                return {"dry_run": dry_run, "object": obj.name, "candidate_verts": len(seed_verts), "moved_verts": 0, "changed": []}

            me = _ensure_single_user(obj)
            alpha = max(0.0, min(1.0, float(strength)))
            updates = {}
            for v in seed_verts:
                nbrs = [e.other_vert(v) for e in v.link_edges]
                if len(nbrs) < 3:
                    continue
                avg = sum((n.co for n in nbrs), Vector()) / float(len(nbrs))
                updates[v] = v.co.lerp(avg, alpha * 0.5)
            for v, co in updates.items():
                if (co - v.co).length > 1e-7:
                    v.co = co
                    moved += 1
            bm.normal_update()
            bm.to_mesh(me)
            me.update()
        finally:
            bm.free()
    return {"dry_run": False, "object": obj.name, "moved_verts": moved, "strength": float(strength), "changed": [obj.name] if moved else []}


def convert_baked_bevels(
    scene, obj, *, bevel_width_m=0.008, bevel_segments=2, attach_subsurf=True,
    viewport_levels=0, render_levels=2, dry_run=True,
) -> dict:
    """Detect & strip destructive baked bevels via native ``mesh.bevel_edit(REMOVE)``, then install non-destructive BEVEL(WEIGHT)+SUBSURF."""
    with _object_mode_guard(obj, scene=scene):
        f_before = len(obj.data.polygons)
        sk = getattr(obj.data, "shape_keys", None)
        if sk is not None and len(getattr(sk, "key_blocks", ())) > 1:
            raise ValueError(
                f"Cannot convert baked bevels on '{obj.name}' while it has {len(sk.key_blocks)} shape keys; apply or remove shape keys first."
            )
        if dry_run:
            return {"dry_run": True, "object": obj.name, "faces_before": f_before, "note": "Will invoke mesh.bevel_edit(REMOVE) -> BEVEL(WEIGHT) + SUBSURF.", "changed": []}

        _ensure_single_user(obj)
        bevel_facts = {}
        removed_ok = False
        if hasattr(bpy.ops.mesh, "bevel_edit"):
            vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
            prev_active = vl.objects.active
            prev_sel = [o for o in vl.objects if o.select_get(view_layer=vl)]
            try:
                for o in prev_sel:
                    o.select_set(False, view_layer=vl)
                obj.select_set(True, view_layer=vl)
                vl.objects.active = obj
                with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=obj, object=obj, selected_objects=[obj], selected_editable_objects=[obj]):
                    res = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REMOVE", mark_sharp=True)
                removed_ok = "FINISHED" in (res or set())
                raw_f = obj.get("_angelo_bevel_edit")
                if raw_f is not None and hasattr(raw_f, "to_dict"):
                    bevel_facts = raw_f.to_dict()
            except Exception as exc:
                bevel_facts = {"error": str(exc)}
            finally:
                obj.select_set(False, view_layer=vl)
                for o in prev_sel:
                    try:
                        o.select_set(True, view_layer=vl)
                    except ReferenceError:
                        pass
                vl.objects.active = prev_active

        strips_removed = int(bevel_facts.get("strips", 0))
        faces_after = len(obj.data.polygons)
        if not removed_ok or strips_removed <= 0 or faces_after >= f_before:
            err_detail = f" ({bevel_facts['error']})" if bevel_facts.get("error") else ""
            raise ValueError(
                f"No baked bevel strips detected or removed on '{obj.name}'{err_detail}; existing mesh and modifiers were left unchanged."
            )

        # mesh.bevel_edit returns measured_width in local mesh space; convert to meters so
        # set_bevel_weights (which divides by _mean_abs_scale) does not apply object scale twice!
        raw_local_w = float(bevel_facts.get("measured_width") or 0.0)
        eff_w = (raw_local_w * _mean_abs_scale(obj)) if raw_local_w > 0.0 else float(bevel_width_m)
        bw_res = set_bevel_weights(
            obj, sharp_angle_deg=30.0, bevel_weight=1.0, bevel_width_m=eff_w,
            bevel_segments=bevel_segments, attach_subsurf=attach_subsurf,
            viewport_levels=viewport_levels, render_levels=render_levels, dry_run=False,
        )
    return {
        "dry_run": False, "object": obj.name, "bevel_edit_removed": removed_ok,
        "strips_removed": strips_removed,
        "faces_before": f_before, "faces_after": faces_after,
        "bevel_width_m": round(eff_w, 5), "edges_weighted": bw_res.get("edges_weighted", 0),
        "changed": [obj.name],
    }


def _try_reverse_subd(scene, src_obj, max_deviation_pct: float):
    """Path A: detect baked Catmull-Clark mesh & unsubdivide cleanly if Hausdorff + volume fidelity hold."""
    audit0 = audit_subd_topology(src_obj)
    if audit0["faces"] < 96 or audit0["quad_ratio"] < 0.90 or audit0["poles"]["6+"] > max(4, int(audit0["verts"] * 0.01)):
        return None
    src_vol = _mesh_volume(src_obj)
    best_mesh = None
    best_iters = 0
    best_err = None
    for iters in (2, 4, 6):
        work_me = src_obj.data.copy()
        work_obj = bpy.data.objects.new("__Angelo_RevSubD_Tmp", work_me)
        work_obj.matrix_world = src_obj.matrix_world.copy()
        scene.collection.objects.link(work_obj)
        try:
            mod = work_obj.modifiers.new("Unsubdiv", "DECIMATE")
            mod.decimate_type = "UNSUBDIV"
            mod.iterations = iters
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            cand_me = bpy.data.meshes.new_from_object(work_obj.evaluated_get(dg))
            if len(cand_me.polygons) < 6 or len(cand_me.polygons) >= len(src_obj.data.polygons) * 0.85:
                bpy.data.meshes.remove(cand_me)
                break
            work_obj.modifiers.clear()
            old_w = work_obj.data
            work_obj.data = cand_me
            bpy.data.meshes.remove(old_w)
            sm = work_obj.modifiers.new("CheckSubD", "SUBSURF")
            sm.levels = iters // 2
            sm.render_levels = iters // 2
            # Invert Catmull-Clark limit-surface shrinkage via 3 fast Richardson surface-projection steps
            # so the recovered control cage subdivides back onto the exact volume & silhouette of src_obj!
            from mathutils.bvhtree import BVHTree
            n_cv = len(cand_me.vertices)
            target_co = [v.co.copy() for v in cand_me.vertices]
            for _step in range(3):
                dg = bpy.context.evaluated_depsgraph_get()
                dg.update()
                bvh = BVHTree.FromObject(work_obj, dg)
                max_shift = 0.0
                for vi in range(n_cv):
                    hit_co, _n, _idx, _dist = bvh.find_nearest(target_co[vi])
                    if hit_co is not None:
                        delta_v = (target_co[vi] - hit_co) * 0.85
                        cand_me.vertices[vi].co += delta_v
                        dlen = delta_v.length
                        if dlen > max_shift:
                            max_shift = dlen
                cand_me.update()
                if max_shift < 1e-4:
                    break
            err = compute_two_sided_hausdorff(work_obj, src_obj, max_samples=1200)
            # Also check evaluated volume preservation so collapsed meshes never pass reverse-SubD
            vol_ok = True
            if src_vol > 1e-6:
                dg = bpy.context.evaluated_depsgraph_get()
                dg.update()
                ev_me = bpy.data.meshes.new_from_object(work_obj.evaluated_get(dg))
                try:
                    bm_v = bmesh.new()
                    try:
                        bm_v.from_mesh(ev_me)
                        cand_vol = abs(float(bm_v.calc_volume(signed=True))) * abs(float(work_obj.matrix_world.to_3x3().determinant()))
                    finally:
                        bm_v.free()
                    vol_err_pct = 100.0 * abs(cand_vol - src_vol) / src_vol
                    vol_ok = vol_err_pct <= max(6.0, float(max_deviation_pct) * 3.0)
                finally:
                    bpy.data.meshes.remove(ev_me)
            if vol_ok and err["max_pct_diag"] <= float(max_deviation_pct):
                if best_mesh is not None:
                    bpy.data.meshes.remove(best_mesh)
                best_mesh = cand_me.copy()
                best_iters = iters
                best_err = err
            else:
                break
        finally:
            tmp_m = work_obj.data
            bpy.data.objects.remove(work_obj, do_unlink=True)
            if tmp_m is not None and tmp_m.users == 0:
                bpy.data.meshes.remove(tmp_m)
    if best_mesh is None:
        return None
    return best_mesh, best_iters, best_err


def _run_native_retopo_sync(scene, obj, *, target_faces: int, sharp_angle_deg: float, symmetry: str, curvature_weight: float):
    """Run Angelo's native C++ ``bpy.ops.object.retopology`` synchronously on ``obj``."""
    if not hasattr(bpy.ops.object, "retopology"):
        return None
    vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
    prev_active = vl.objects.active
    prev_sel = [o for o in vl.objects if o.select_get(view_layer=vl)]
    before_objs = set(scene.objects)
    try:
        for o in prev_sel:
            o.select_set(False, view_layer=vl)
        obj.select_set(True, view_layer=vl)
        vl.objects.active = obj
        sym_set = set() if symmetry == "NONE" else set(symmetry)
        with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=obj, object=obj, selected_objects=[obj], selected_editable_objects=[obj]):
            res = bpy.ops.object.retopology(
                "EXEC_DEFAULT",
                target_faces=int(target_faces),
                use_mesh_symmetry=False,
                symmetry=sym_set,
                sharp_angle=math.radians(float(sharp_angle_deg)),
                use_marked_edges=True,
                curvature_weight=float(curvature_weight),
                pure_quads=True,
                preserve_attributes=True,
                smooth_normals=False,
                keep_original=True,
                as_background_job=False,
            )
        if "FINISHED" not in (res or set()):
            return None
        new_objs = [o for o in scene.objects if o not in before_objs and o.type == "MESH"]
        return new_objs[0] if new_objs else None
    except Exception:
        return None
    finally:
        obj.select_set(False, view_layer=vl)
        for o in prev_sel:
            try:
                o.select_set(True, view_layer=vl)
            except ReferenceError:
                pass
        vl.objects.active = prev_active


def _restore_material_slots(me, saved_mats):
    if saved_mats and len(me.materials) == 0:
        for mt in saved_mats:
            me.materials.append(mt)


_MOD_ROLLBACK_ATTRS = {
    "BEVEL": ("width", "segments", "limit_method", "offset_type", "harden_normals", "affect", "miter_outer", "miter_inner", "use_clamp_overlap", "show_viewport", "show_render"),
    "SUBSURF": ("levels", "render_levels", "subdivision_type", "boundary_smooth", "use_creases", "uv_smooth", "quality", "show_viewport", "show_render"),
}


def _snapshot_modifiers(obj) -> list[dict]:
    snaps = []
    for idx, m in enumerate(obj.modifiers):
        props = {}
        for attr in _MOD_ROLLBACK_ATTRS.get(m.type, ("show_viewport", "show_render")):
            if hasattr(m, attr):
                props[attr] = getattr(m, attr)
        snaps.append({"name": m.name, "type": m.type, "index": idx, "props": props})
    return snaps


def _restore_modifiers(obj, snaps: list[dict]):
    keep_names = {s["name"] for s in snaps}
    for m in list(obj.modifiers):
        if m.name not in keep_names:
            obj.modifiers.remove(m)
    for s in snaps:
        m = obj.modifiers.get(s["name"])
        if m is None:
            continue
        for attr, val in s["props"].items():
            try:
                setattr(m, attr, val)
            except Exception:
                pass
    # Restore original modifier stack ordering
    for s in snaps:
        cur_idx = next((i for i, m in enumerate(obj.modifiers) if m.name == s["name"]), None)
        if cur_idx is not None and cur_idx != s["index"] and 0 <= s["index"] < len(obj.modifiers):
            try:
                obj.modifiers.move(cur_idx, s["index"])
            except Exception:
                pass


def reconstruct_subd_cage(
    scene, obj, *, target_faces=1500, sharp_angle_deg=32.0, edge_support="BEVEL_WEIGHT",
    holding_offset_m=0.015, crease_weight=0.85, bevel_weight=1.0, bevel_width_m=0.008,
    bevel_segments=2, viewport_levels=0, render_levels=2, symmetry="NONE",
    curvature_weight=0.35, strip_baked_bevels=True, try_reverse_subd=True,
    max_deviation_pct=2.5, keep_original=False, dry_run=True,
) -> dict:
    """Bought-Asset-to-SubD-Cage & Reverse-SubD pipeline with render-level Hausdorff verification."""
    before_audit = audit_subd_topology(obj, sharp_angle_deg=sharp_angle_deg)
    if dry_run:
        return {
            "dry_run": True, "object": obj.name, "faces_before": before_audit["faces"],
            "target_faces": int(target_faces), "edge_support": edge_support,
            "before_score": before_audit["subd_score"], "changed": [],
        }

    # Refuse destructive in-place rewrite on meshes with shape keys unless keep_original=True
    sk = getattr(obj.data, "shape_keys", None)
    if sk is not None and len(getattr(sk, "key_blocks", ())) > 1 and not keep_original:
        raise ValueError(
            f"Mesh '{obj.name}' has {len(sk.key_blocks)} shape keys; pass keep_original=True to build a non-destructive cage copy."
        )

    saved_mats = list(obj.data.materials)
    orig_data_ref = obj.data
    orig_mod_snaps = _snapshot_modifiers(obj)
    orig_mod_names = {s["name"] for s in orig_mod_snaps}

    with _object_mode_guard(obj, scene=scene):
        # Snapshot unmodified source copy for Hausdorff fidelity measurement (always removed in finally!)
        ref_me = orig_data_ref.copy()
        ref_obj = bpy.data.objects.new(f"__Angelo_{obj.name}_HighPolyRef", ref_me)
        ref_obj.matrix_world = obj.matrix_world.copy()
        scene.collection.objects.link(ref_obj)

        method_used = "NATIVE_RETOPOLOGY"
        target_obj = obj
        if keep_original:
            cage_me = orig_data_ref.copy()
            target_obj = bpy.data.objects.new(f"{obj.name}_SubDCage", cage_me)
            target_obj.matrix_world = obj.matrix_world.copy()
            scene.collection.objects.link(target_obj)
        else:
            # Work on a fresh single-user mesh copy while keeping orig_data_ref intact for lossless rollback!
            target_obj.data = orig_data_ref.copy()

        rolled_back = False

        def _rollback_target():
            nonlocal rolled_back
            if rolled_back:
                return
            rolled_back = True
            if keep_original:
                try:
                    t_name = target_obj.name
                except ReferenceError:
                    t_name = ""
                if t_name and t_name in bpy.data.objects:
                    bad_me = target_obj.data
                    bpy.data.objects.remove(target_obj, do_unlink=True)
                    if bad_me is not None and bad_me != orig_data_ref and bad_me.users == 0:
                        bpy.data.meshes.remove(bad_me)
            else:
                bad_me = target_obj.data
                target_obj.data = orig_data_ref
                if bad_me is not None and bad_me != orig_data_ref and bad_me.users == 0:
                    bpy.data.meshes.remove(bad_me)
                _restore_modifiers(target_obj, orig_mod_snaps)

        try:
            # Work on a disposable scratch object for retopo/strip/decimate so existing target_obj modifiers
            # (Armature, Mirror, Lattice, etc.) are NEVER cleared!
            work_me = target_obj.data.copy()
            work_obj = bpy.data.objects.new("__Angelo_SubDWork_Tmp", work_me)
            work_obj.matrix_world = target_obj.matrix_world.copy()
            scene.collection.objects.link(work_obj)
            try:
                rev = _try_reverse_subd(scene, work_obj, max_deviation_pct) if try_reverse_subd else None
                if rev is not None:
                    new_me, unsub_iters, _err = rev
                    old_me = target_obj.data
                    target_obj.data = new_me
                    if old_me.users == 0:
                        bpy.data.meshes.remove(old_me)
                    method_used = f"REVERSE_SUBD_{unsub_iters}"
                    render_levels = max(int(render_levels), unsub_iters // 2)
                else:
                    if strip_baked_bevels and hasattr(bpy.ops.mesh, "bevel_edit"):
                        try:
                            convert_baked_bevels(scene, work_obj, attach_subsurf=False, dry_run=False)
                        except ValueError:
                            pass
                        work_obj.modifiers.clear()
                    retopo_o = _run_native_retopo_sync(
                        scene, work_obj, target_faces=target_faces, sharp_angle_deg=sharp_angle_deg,
                        symmetry=symmetry, curvature_weight=curvature_weight,
                    )
                    if retopo_o is not None:
                        old_me = target_obj.data
                        target_obj.data = retopo_o.data
                        bpy.data.objects.remove(retopo_o, do_unlink=True)
                        if old_me.users == 0:
                            bpy.data.meshes.remove(old_me)
                    else:
                        method_used = "FALLBACK_QUAD_DECIMATE"
                        cur_f = len(work_obj.data.polygons)
                        if cur_f > int(target_faces):
                            dm = work_obj.modifiers.new("_SubDFallbackDec", "DECIMATE")
                            dm.ratio = max(0.01, min(0.95, float(target_faces) / float(cur_f)))
                            dg = bpy.context.evaluated_depsgraph_get()
                            dg.update()
                            me_d = bpy.data.meshes.new_from_object(work_obj.evaluated_get(dg))
                            old_w = work_obj.data
                            work_obj.data = me_d
                            work_obj.modifiers.clear()
                            if old_w.users == 0:
                                bpy.data.meshes.remove(old_w)
                        bm = bmesh.new()
                        try:
                            bm.from_mesh(work_obj.data)
                            bmesh.ops.join_triangles(bm, faces=list(bm.faces), angle_face_threshold=math.radians(38.0), angle_shape_threshold=math.radians(38.0))
                            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
                            bm.to_mesh(work_obj.data)
                        finally:
                            bm.free()
                        work_obj.data.update()
                        old_me = target_obj.data
                        target_obj.data = work_obj.data.copy()
                        if old_me.users == 0:
                            bpy.data.meshes.remove(old_me)
            finally:
                wm_data = work_obj.data
                bpy.data.objects.remove(work_obj, do_unlink=True)
                if wm_data is not None and wm_data.users == 0:
                    bpy.data.meshes.remove(wm_data)

            _restore_material_slots(target_obj.data, saved_mats)

            # For Path B (retopo/decimate), install requested edge support; for Path A (exact Reverse-SubD),
            # keep the recovered Catmull-Clark control cage pure and attach SUBSURF directly.
            active_bevel_mod = ""
            if not method_used.startswith("REVERSE_SUBD_"):
                mode = str(edge_support or "BEVEL_WEIGHT").upper()
                if mode == "HOLDING_LOOPS":
                    add_holding_loops(target_obj, sharp_angle_deg=sharp_angle_deg, offset_m=holding_offset_m,
                                      attach_subsurf=True, viewport_levels=viewport_levels, render_levels=render_levels, dry_run=False)
                elif mode == "CREASE":
                    set_crease_weights(target_obj, sharp_angle_deg=sharp_angle_deg, crease_weight=crease_weight,
                                       attach_subsurf=True, viewport_levels=viewport_levels, render_levels=render_levels, dry_run=False)
                else:
                    bv_res = set_bevel_weights(
                        target_obj, sharp_angle_deg=sharp_angle_deg, bevel_weight=bevel_weight,
                        bevel_width_m=bevel_width_m, bevel_segments=bevel_segments,
                        attach_subsurf=True, viewport_levels=viewport_levels, render_levels=render_levels, dry_run=False,
                    )
                    active_bevel_mod = str(bv_res.get("bevel_modifier") or "")

            sm = _ensure_subsurf_last(target_obj, viewport_levels, render_levels)
            # Measure reference Hausdorff at render_levels comparing ONLY the reconstructed cage (+ our Subsurf/Bevel)
            # against ref_obj (unmodified base mesh), temporarily muting pre-existing stack modifiers like MIRROR,
            # ARRAY, SOLIDIFY, or posed ARMATURE so they don't cause false deviation rejections!
            saved_vp_lvl = int(sm.levels)
            saved_mod_vp = [(m, bool(m.show_viewport)) for m in target_obj.modifiers]
            cage_eval_mods = {sm.name}
            if active_bevel_mod and active_bevel_mod in target_obj.modifiers:
                cage_eval_mods.add(active_bevel_mod)
            try:
                for m, _was_on in saved_mod_vp:
                    m.show_viewport = m.name in cage_eval_mods
                sm.levels = int(render_levels)
                render_fidelity = compute_two_sided_hausdorff(target_obj, ref_obj)
            finally:
                sm.levels = saved_vp_lvl
                for m, was_on in saved_mod_vp:
                    if m.name in target_obj.modifiers:
                        m.show_viewport = was_on

            # Enforce max_deviation_pct fidelity gate on BOTH Reverse-SubD and Retopology paths so fine parts/pins
            # are never silently deleted under an under-budgeted target_faces!
            max_pct = float((render_fidelity or {}).get("max_pct_diag", 0.0))
            if max_pct > float(max_deviation_pct):
                raise ValueError(
                    f"SubD cage fidelity check failed on '{obj.name}': max deviation {max_pct:.2f}% exceeds "
                    f"max_deviation_pct={float(max_deviation_pct):.2f}% (fine parts/details would be lost). "
                    f"Original mesh was preserved; increase target_faces or max_deviation_pct."
                )

            after_audit = audit_subd_topology(target_obj, reference_obj=None, sharp_angle_deg=sharp_angle_deg)
            after_audit["reference_fidelity"] = render_fidelity
            if not keep_original and orig_data_ref is not None and orig_data_ref != target_obj.data and orig_data_ref.users == 0:
                bpy.data.meshes.remove(orig_data_ref)
        except Exception:
            _rollback_target()
            raise
        finally:
            rm = ref_obj.data
            bpy.data.objects.remove(ref_obj, do_unlink=True)
            if rm is not None and rm.users == 0:
                bpy.data.meshes.remove(rm)

    return {
        "dry_run": False,
        "object": target_obj.name,
        "method": method_used,
        "edge_support": edge_support,
        "faces_before": before_audit["faces"],
        "faces_after_cage": after_audit["faces"],
        "reduction_pct": round(100.0 * (1.0 - after_audit["faces"] / float(max(1, before_audit["faces"]))), 1),
        "quad_ratio_after": after_audit["quad_ratio"],
        "curved_ngons_after": after_audit["curved_ngons"],
        "subd_score_before": before_audit["subd_score"],
        "subd_score_after": after_audit["subd_score"],
        "gpu_subdivision_status": after_audit["subd_stack"]["gpu_subdivision_status"],
        "reference_fidelity": after_audit["reference_fidelity"],
        "changed": [target_obj.name],
    }
