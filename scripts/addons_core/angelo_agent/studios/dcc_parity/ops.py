# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & kernels for Preserve UVs, Soft Selection Heatmap, Apply Modifiers Keeping Shape Keys, and CAD Surface Shaders."""

import json
import math
import time

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from ...action_budget import _update_stage
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from .._shared.validation import validate_allowed_keys
from .spec import DCC_PARITY_SCHEMA

_SOFT_SEL_DRAW_HANDLE = None
_ALLOWED_DCC_KEYS = frozenset(DCC_PARITY_SCHEMA["properties"].keys())


def _maybe_update_stage(context):
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()


def _resolve_target_mesh(context, name=None):
    """Resolve explicit target or active scene mesh — never silently fall back to an arbitrary scene object."""
    scene = context.scene
    if name:
        obj = getattr(context, "objects", {}).get(name) or scene.objects.get(name)
        return obj if (obj is not None and obj.type == "MESH") else None
    act = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)
    if act is not None and act.type == "MESH" and act.name in scene.objects:
        return act
    return None


def _draw_soft_selection_heatmap():
    if bpy.app.background:
        return
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return
    obj = getattr(bpy.context, "active_object", None)
    if obj is None or obj.type != "MESH" or not obj.get("angelo_soft_sel_heatmap"):
        return
    scene = getattr(bpy.context, "scene", None)
    ts = getattr(scene, "tool_settings", None)
    rad = max(0.01, float(getattr(ts, "proportional_size", 0.5) if ts else 0.5))
    falloff = str(getattr(ts, "proportional_edit_falloff", "SMOOTH") if ts else "SMOOTH")
    mw = np.array(obj.matrix_world, dtype=np.float32)

    if getattr(obj, "mode", "OBJECT") == "EDIT":
        try:
            bm = bmesh.from_edit_mesh(obj.data)
            nv = len(bm.verts)
            if nv == 0 or nv > 200000:
                return
            co = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float32)
            sel = np.array([v.select for v in bm.verts], dtype=bool)
            if not np.any(sel):
                return
            wco = co @ mw[:3, :3].T + mw[:3, 3]
            ctr = wco[sel].mean(axis=0)
            dists = np.linalg.norm(wco - ctr[None, :], axis=1) / rad
            w = _falloff_eval(dists, falloff)
        except Exception:
            return
    else:
        attr = obj.data.attributes.get("angelo_soft_sel_weight")
        if attr is None or len(attr.data) != len(obj.data.vertices):
            return
        nv = len(obj.data.vertices)
        if nv == 0 or nv > 200000:
            return
        w = np.empty(nv, dtype=np.float32)
        attr.data.foreach_get("value", w)
        co = np.empty((nv, 3), dtype=np.float32)
        obj.data.vertices.foreach_get("co", co.ravel())
        wco = co @ mw[:3, :3].T + mw[:3, 3]

    idx = np.nonzero(w > 0.01)[0]
    if len(idx) == 0:
        return
    pts = wco[idx].tolist()
    wv = w[idx]
    cols = [
        (float(min(1.0, v * 2.0)), float(min(1.0, 2.0 - abs(v * 2.0 - 1.0) * 1.6)), float(max(0.0, 1.0 - v * 2.0)), 0.9)
        for v in wv
    ]
    # Use POINT_FLAT_COLOR for Metal / Vulkan / OpenGL point-size compatibility across macOS, Windows & Linux
    try:
        shader = gpu.shader.from_builtin("POINT_FLAT_COLOR")
    except Exception:
        shader = gpu.shader.from_builtin("FLAT_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.point_size_set(6.0)
    batch = batch_for_shader(shader, "POINTS", {"pos": pts, "color": cols})
    shader.bind()
    batch.draw(shader)
    gpu.state.point_size_set(1.0)
    gpu.state.blend_set("NONE")


def ensure_soft_selection_handler():
    global _SOFT_SEL_DRAW_HANDLE
    if bpy.app.background or _SOFT_SEL_DRAW_HANDLE is not None:
        return False
    try:
        _SOFT_SEL_DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(_draw_soft_selection_heatmap, (), "WINDOW", "POST_VIEW")
        return True
    except Exception:
        return False


def unregister_soft_selection_handler():
    global _SOFT_SEL_DRAW_HANDLE
    handle = _SOFT_SEL_DRAW_HANDLE
    _SOFT_SEL_DRAW_HANDLE = None
    if handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
        except Exception:
            pass


def _falloff_eval(d_norm, ftype):
    t = np.clip(1.0 - d_norm, 0.0, 1.0)
    ft = str(ftype or "SMOOTH").upper()
    if ft == "LINEAR":
        return t
    if ft == "SPHERE":
        return np.sqrt(np.maximum(0.0, 1.0 - np.clip(d_norm, 0.0, 1.0) ** 2))
    if ft == "ROOT":
        return np.sqrt(t)
    if ft == "SHARP":
        return t * t
    if ft == "INVERSE_SQUARE":
        return t * (2.0 - t)
    if ft == "CONSTANT":
        return np.where(d_norm <= 1.0, 1.0, 0.0).astype(np.float32)
    return t * t * (3.0 - 2.0 * t)  # SMOOTH


def _copy_driver_fcurve_modifiers_and_points(src_fc, dst_fc):
    """Best-effort preservation of custom driver F-Curve keyframes/modifiers (e.g. clamped corrective curves)."""
    try:
        if len(src_fc.keyframe_points) > 0:
            while len(dst_fc.keyframe_points) > 0:
                dst_fc.keyframe_points.remove(dst_fc.keyframe_points[-1])
            for kp in src_fc.keyframe_points:
                nkp = dst_fc.keyframe_points.insert(float(kp.co.x), float(kp.co.y))
                nkp.interpolation = kp.interpolation
                nkp.handle_left_type = kp.handle_left_type
                nkp.handle_right_type = kp.handle_right_type
                nkp.handle_left = tuple(kp.handle_left)
                nkp.handle_right = tuple(kp.handle_right)
            dst_fc.update()
    except Exception:
        pass


def apply_modifiers_keeping_shape_keys(scene, obj, modifier_names=None):
    """Apply active modifiers on ``obj`` while preserving ALL shape keys, values, ranges & drivers accurately.

    Evaluates each shape key via a keyless isolated mesh copy so drivers, actions, slider clamps, and
    ``show_only_shape_key`` can never corrupt sampled corrective shapes!
    """
    if getattr(obj, "mode", "OBJECT") == "EDIT":
        raise ValueError(f"Object '{obj.name}' is in Edit Mode; switch to Object Mode before applying modifiers.")

    mods_to_apply = [
        m for m in obj.modifiers
        if m.show_viewport and (not modifier_names or m.name in modifier_names)
    ]
    if not mods_to_apply:
        return {
            "applied_modifiers": [],
            "preserved_keys": len(obj.data.shape_keys.key_blocks) if obj.data.shape_keys else 0,
            "failed_drivers": [],
        }

    removed_names = [m.name for m in mods_to_apply]
    apply_names = set(removed_names)
    sk_block = obj.data.shape_keys
    if sk_block is None or len(sk_block.key_blocks) <= 1:
        temp_hidden = []
        for m in obj.modifiers:
            if m.name not in apply_names and m.show_viewport:
                temp_hidden.append(m)
                m.show_viewport = False
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            me_eval = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        finally:
            for m in temp_hidden:
                m.show_viewport = True
        old_me = obj.data
        obj.data = me_eval
        if obj.data != me_eval:
            bpy.data.meshes.remove(me_eval)
            raise RuntimeError(f"Failed to swap mesh data on '{obj.name}'.")
        for m in list(mods_to_apply):
            obj.modifiers.remove(m)
        if old_me.users == 0:
            bpy.data.meshes.remove(old_me)
        return {"applied_modifiers": removed_names, "preserved_keys": 0, "failed_drivers": []}

    kb = sk_block.key_blocks
    n_src_verts = len(obj.data.vertices)
    key_specs = []
    for k in kb:
        raw_co = np.empty(n_src_verts * 3, dtype=np.float32)
        k.data.foreach_get("co", raw_co)
        key_specs.append({
            "name": k.name,
            "raw_co": raw_co,
            "value": float(k.value),
            "slider_min": float(k.slider_min),
            "slider_max": float(k.slider_max),
            "mute": bool(k.mute),
            "vertex_group": str(k.vertex_group or ""),
            "relative_key": k.relative_key.name if getattr(k, "relative_key", None) else "",
        })

    saved_action = None
    saved_action_slot = None
    saved_nla = []
    saved_drivers = []
    if sk_block.animation_data:
        ad = sk_block.animation_data
        saved_action = ad.action
        saved_action_slot = getattr(ad, "action_slot", None)
        for trk in getattr(ad, "nla_tracks", ()):
            strips = [
                (st.name, st.action, float(st.frame_start), float(st.frame_end), float(st.scale),
                 str(st.blend_type), float(st.influence), bool(st.mute))
                for st in trk.strips if getattr(st, "action", None) is not None
            ]
            saved_nla.append((trk.name, bool(trk.mute), strips))
        if ad.drivers:
            for fc in ad.drivers:
                drv = fc.driver
                vars_spec = []
                for v in drv.variables:
                    tlist = [(t.id, t.data_path, t.bone_target, t.transform_type, t.transform_space) for t in v.targets]
                    vars_spec.append((v.name, v.type, tlist))
                saved_drivers.append((fc.data_path, drv.type, drv.expression, vars_spec, fc))

    # Build a keyless isolated object clone with ONLY the requested modifiers enabled so drivers/actions/clamps NEVER interfere!
    tmp_obj = obj.copy()
    tmp_obj.name = "_AngeloShapeKeyEvalTmp"
    tmp_obj.animation_data_clear()
    tmp_me = obj.data.copy()
    tmp_obj.data = tmp_me
    scene.collection.objects.link(tmp_obj)
    for m in list(tmp_obj.modifiers):
        if m.name not in apply_names:
            tmp_obj.modifiers.remove(m)
    # Remove all shape keys from tmp_obj so setting vertex coordinates directly evaluates pure un-driven geometry
    if tmp_obj.data.shape_keys is not None:
        tmp_obj.shape_key_clear()

    evaluated_coords = []
    mismatched_keys = []
    basis_mesh = None
    try:
        dg = bpy.context.evaluated_depsgraph_get()
        # Evaluate Basis directly from key_specs[0]["raw_co"]
        tmp_obj.data.vertices.foreach_set("co", key_specs[0]["raw_co"])
        tmp_obj.data.update()
        dg.update()
        basis_mesh = bpy.data.meshes.new_from_object(tmp_obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        n_eval_verts = len(basis_mesh.vertices)
        n_eval_polys = len(basis_mesh.polygons)

        for spec in key_specs[1:]:
            tmp_obj.data.vertices.foreach_set("co", spec["raw_co"])
            tmp_obj.data.update()
            dg.update()
            me_k = bpy.data.meshes.new_from_object(tmp_obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            try:
                if len(me_k.vertices) == n_eval_verts and len(me_k.polygons) == n_eval_polys:
                    co = np.empty(n_eval_verts * 3, dtype=np.float32)
                    me_k.vertices.foreach_get("co", co)
                    evaluated_coords.append((spec, co))
                else:
                    mismatched_keys.append({
                        "name": spec["name"],
                        "expected": (n_eval_verts, n_eval_polys),
                        "actual": (len(me_k.vertices), len(me_k.polygons)),
                    })
            finally:
                bpy.data.meshes.remove(me_k)

        if mismatched_keys:
            if basis_mesh is not None:
                bpy.data.meshes.remove(basis_mesh)
            raise ValueError(
                f"Topology-changing modifier altered mesh topology for {len(mismatched_keys)} shape key(s): "
                + ", ".join(f"{mk['name']} ({mk['actual']} != {mk['expected']})" for mk in mismatched_keys)
            )
    finally:
        d_rm = tmp_obj.data
        bpy.data.objects.remove(tmp_obj, do_unlink=True)
        if d_rm is not None and d_rm.users == 0:
            bpy.data.meshes.remove(d_rm)

    old_me = obj.data
    try:
        obj.data = basis_mesh
        if obj.data != basis_mesh:
            raise RuntimeError(f"Failed to assign evaluated mesh data onto '{obj.name}'.")
        sk0 = obj.shape_key_add(name=key_specs[0]["name"], from_mix=False)
        sk0.value = 0.0
        for spec, co in evaluated_coords:
            sk_new = obj.shape_key_add(name=spec["name"], from_mix=False)
            sk_new.data.foreach_set("co", co)
            sk_new.slider_min = spec["slider_min"]
            sk_new.slider_max = spec["slider_max"]
            sk_new.value = spec["value"]
            sk_new.mute = spec["mute"]
            if spec["vertex_group"] and spec["vertex_group"] in obj.vertex_groups:
                sk_new.vertex_group = spec["vertex_group"]
        new_sk = obj.data.shape_keys
        for spec, _ in evaluated_coords:
            rk = spec.get("relative_key")
            if rk and rk in new_sk.key_blocks and spec["name"] in new_sk.key_blocks:
                new_sk.key_blocks[spec["name"]].relative_key = new_sk.key_blocks[rk]
        if saved_action is not None or saved_nla:
            new_ad = new_sk.animation_data_create()
            if saved_action is not None:
                new_ad.action = saved_action
                if saved_action_slot is not None and hasattr(new_ad, "action_slot"):
                    try:
                        new_ad.action_slot = saved_action_slot
                    except Exception:
                        pass
            for tname, tmute, strips in saved_nla:
                trk = new_ad.nla_tracks.new()
                trk.name = tname
                trk.mute = tmute
                for sname, sact, f0, f1, ssc, sblend, sinf, smute in strips:
                    st = trk.strips.new(sname, int(round(f0)), sact)
                    st.frame_end = f1
                    st.scale = ssc
                    st.blend_type = sblend
                    st.influence = sinf
                    st.mute = smute
        restored_drivers = 0
        failed_drivers = []
        for dp, dtype, expr, vars_spec, src_fc in saved_drivers:
            try:
                fc = new_sk.driver_add(dp)
                fc.driver.type = dtype
                fc.driver.expression = expr
                for vname, vtype, tlist in vars_spec:
                    v = fc.driver.variables.new()
                    v.name = vname
                    v.type = vtype
                    for idx, (tid, tdp, tbone, ttype, tspace) in enumerate(tlist):
                        if idx < len(v.targets):
                            v.targets[idx].id = tid
                            v.targets[idx].data_path = tdp
                            if tbone:
                                v.targets[idx].bone_target = tbone
                            if ttype:
                                v.targets[idx].transform_type = ttype
                            if tspace:
                                v.targets[idx].transform_space = tspace
                _copy_driver_fcurve_modifiers_and_points(src_fc, fc)
                restored_drivers += 1
            except Exception as exc:
                failed_drivers.append({"data_path": dp, "error": str(exc)})
    except Exception:
        obj.data = old_me
        if basis_mesh.users == 0:
            bpy.data.meshes.remove(basis_mesh)
        raise

    for m in list(mods_to_apply):
        obj.modifiers.remove(m)
    if old_me.users == 0:
        bpy.data.meshes.remove(old_me)

    return {
        "applied_modifiers": removed_names,
        "preserved_keys": len(evaluated_coords),
        "preserved_action": saved_action.name if saved_action is not None else "",
        "preserved_nla_tracks": len(saved_nla),
        "restored_drivers": restored_drivers,
        "failed_drivers": failed_drivers,
        "vertex_count": len(obj.data.vertices),
    }


def apply_surface_inspection_shader(obj, mode, *, zebra_stripes=18, draft_angle_deg=3.0, pull_axis=(0.0, 0.0, 1.0)):
    """Install non-destructive CAD Zebra, Mean/Gaussian Curvature, or per-face CORNER Draft-Angle inspection shader."""
    m = str(mode or "ZEBRA_STRIPES").upper()
    if m == "CLEAR":
        prev_raw = obj.get("angelo_prev_materials_v1")
        fake_raw = obj.get("angelo_prev_mat_fake_users_v1")
        fake_map = json.loads(fake_raw) if isinstance(fake_raw, str) and fake_raw.startswith("{") else {}
        restored = False
        if isinstance(prev_raw, str) and prev_raw.startswith("["):
            names = json.loads(prev_raw)
            obj.data.materials.clear()
            for mn in names:
                mt = bpy.data.materials.get(mn) if mn else None
                obj.data.materials.append(mt)
                if mt is not None and mn in fake_map:
                    mt.use_fake_user = bool(fake_map[mn])
            obj.pop("angelo_prev_materials_v1", None)
            restored = True
        obj.pop("angelo_prev_mat_fake_users_v1", None)
        idx_raw = obj.get("angelo_prev_mat_indices_v1")
        if isinstance(idx_raw, str) and idx_raw.startswith("["):
            indices = json.loads(idx_raw)
            if len(indices) == len(obj.data.polygons) and len(obj.data.materials) > 0:
                max_slot = len(obj.data.materials) - 1
                obj.data.polygons.foreach_set(
                    "material_index", [max(0, min(max_slot, int(iv))) for iv in indices],
                )
            obj.pop("angelo_prev_mat_indices_v1", None)
        for ca in list(obj.data.color_attributes):
            if ca.name.startswith("angelo_inspect_"):
                obj.data.color_attributes.remove(ca)
                restored = True
        if obj.pop("angelo_surface_inspect_mode", None) is not None:
            restored = True
        return {"mode": "CLEAR", "restored": restored}

    if "angelo_prev_materials_v1" not in obj:
        slot_names = []
        fake_map = {}
        for mt in obj.data.materials:
            if mt is not None:
                fake_map[mt.name] = bool(mt.use_fake_user)
                mt.use_fake_user = True
                slot_names.append(mt.name)
            else:
                slot_names.append("")
        obj["angelo_prev_materials_v1"] = json.dumps(slot_names)
        obj["angelo_prev_mat_fake_users_v1"] = json.dumps(fake_map)
        n_polys = len(obj.data.polygons)
        if n_polys > 0:
            p_idx = np.empty(n_polys, dtype=np.int32)
            obj.data.polygons.foreach_get("material_index", p_idx)
            obj["angelo_prev_mat_indices_v1"] = json.dumps(p_idx.tolist())
    obj["angelo_surface_inspect_mode"] = m

    if m == "ZEBRA_STRIPES":
        mat_name = "Angelo_Inspect_Zebra"
        mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
        if mat.node_tree is None:
            mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        emit = nt.nodes.new("ShaderNodeEmission")
        geom = nt.nodes.new("ShaderNodeNewGeometry")
        wave = nt.nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = "Z"
        # Blender's Wave Texture BANDS evaluates sin(z * scale * 20); across reflected z in [-1, 1],
        # scale = stripes * pi / 20 yields exact requested stripe count!
        n_stripes = max(4, min(64, int(zebra_stripes)))
        wave.inputs["Scale"].default_value = float(n_stripes) * math.pi / 20.0
        refl = nt.nodes.new("ShaderNodeVectorMath")
        refl.operation = "REFLECT"
        nt.links.new(geom.outputs["Incoming"], refl.inputs[0])
        nt.links.new(geom.outputs["Normal"], refl.inputs[1])
        nt.links.new(refl.outputs["Vector"], wave.inputs["Vector"])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.interpolation = "CONSTANT"
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (0.04, 0.04, 0.05, 1.0)
        ramp.color_ramp.elements[1].position = 0.5
        ramp.color_ramp.elements[1].color = (0.96, 0.98, 1.0, 1.0)
        nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], emit.inputs["Color"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        return {"mode": m, "material": mat.name, "stripes": n_stripes}

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.normal_update()
    attr_name = f"angelo_inspect_{m.lower()}"

    if m == "DRAFT_ANGLE":
        # Per-face normal evaluated on CORNER domain so hard-edged vertical walls show exact 0 deg!
        ax = Vector(pull_axis)
        ax = ax.normalized() if ax.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        mw_rot = obj.matrix_world.to_3x3().inverted_safe().transposed()
        thresh_rad = math.radians(float(draft_angle_deg))
        face_vals = np.empty(len(bm.faces), dtype=np.float32)
        undercut_faces = 0
        for fi, f in enumerate(bm.faces):
            wn = mw_rot @ f.normal
            if wn.length > 1e-6:
                wn.normalize()
            draft_rad = math.asin(max(-1.0, min(1.0, wn.dot(ax))))
            if draft_rad < -thresh_rad:
                face_vals[fi] = 0.0  # Red undercut
                undercut_faces += 1
            elif draft_rad < thresh_rad:
                face_vals[fi] = 0.5  # Yellow borderline / vertical wall (0 deg)
            else:
                face_vals[fi] = 1.0  # Green clean pull
        bm.free()

        old_ca = obj.data.color_attributes.get(attr_name)
        if old_ca is not None and old_ca.domain != "CORNER":
            obj.data.color_attributes.remove(old_ca)
        ca = obj.data.color_attributes.get(attr_name) or obj.data.color_attributes.new(
            name=attr_name, type="FLOAT_COLOR", domain="CORNER",
        )
        n_loops = len(obj.data.loops)
        rgba = np.ones((n_loops, 4), dtype=np.float32)
        for fi, poly in enumerate(obj.data.polygons):
            v = float(face_vals[fi]) if fi < len(face_vals) else 0.5
            col = (0.95, 0.15, 0.12) if v < 0.25 else ((0.95, 0.85, 0.12) if v < 0.75 else (0.15, 0.85, 0.12))
            for li in poly.loop_indices:
                rgba[li, :3] = col
        ca.data.foreach_set("color", rgba.ravel())
        min_val = round(float(face_vals.min()), 4) if len(face_vals) else 0.0
        max_val = round(float(face_vals.max()), 4) if len(face_vals) else 0.0
        undercuts_out = {"undercut_faces": int(undercut_faces), "undercut_verts": int(undercut_faces)}
    else:
        # Area-normalized Mean / Gaussian Curvature with boundary protection
        nv = len(bm.verts)
        vals = np.full(nv, 0.5, dtype=np.float32)
        for v in bm.verts:
            if not v.link_edges or v.is_boundary:
                vals[v.index] = 0.5
                continue
            area_1ring = sum(f.calc_area() / max(3, len(f.verts)) for f in v.link_faces)
            if area_1ring < 1e-10:
                continue
            if m == "MEAN_CURVATURE":
                h_sum = 0.0
                for e in v.link_edges:
                    dv = e.other_vert(v).co - v.co
                    el = dv.length
                    if el > 1e-6:
                        h_sum -= dv.dot(v.normal) / el
                mean_k = h_sum / (max(1, len(v.link_edges)) * math.sqrt(area_1ring))
                vals[v.index] = float(np.clip(0.5 + 0.5 * math.tanh(mean_k * 0.25), 0.0, 1.0))
            else:
                ang_sum = sum(lp.calc_angle() for lp in v.link_loops)
                gauss_k = (2.0 * math.pi - ang_sum) / area_1ring
                vals[v.index] = float(np.clip(0.5 + 0.5 * math.tanh(gauss_k * 0.05), 0.0, 1.0))
        bm.free()

        old_ca = obj.data.color_attributes.get(attr_name)
        if old_ca is not None and old_ca.domain != "POINT":
            obj.data.color_attributes.remove(old_ca)
        ca = obj.data.color_attributes.get(attr_name) or obj.data.color_attributes.new(
            name=attr_name, type="FLOAT_COLOR", domain="POINT",
        )
        rgba = np.ones((nv, 4), dtype=np.float32)
        rgba[:, 0] = np.clip((vals - 0.5) * 2.0, 0.0, 1.0)
        rgba[:, 1] = np.clip(1.0 - np.abs(vals - 0.5) * 2.0, 0.0, 1.0)
        rgba[:, 2] = np.clip((0.5 - vals) * 2.0, 0.0, 1.0)
        ca.data.foreach_set("color", rgba.ravel())
        min_val = round(float(vals.min()), 4) if nv else 0.0
        max_val = round(float(vals.max()), 4) if nv else 0.0
        undercuts_out = {"undercut_faces": 0, "undercut_verts": 0}

    mat_name = f"Angelo_Inspect_{m}"
    mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    col_n = nt.nodes.new("ShaderNodeVertexColor")
    col_n.layer_name = attr_name
    nt.links.new(col_n.outputs["Color"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return {
        "mode": m, "attribute": attr_name, "material": mat.name,
        "min_val": min_val, "max_val": max_val,
        **undercuts_out,
    }


def apply_dcc_parity_tools(context, operation):
    """Execute ``dcc_parity_tools`` native action."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    key_err = validate_allowed_keys(p, _ALLOWED_DCC_KEYS, "dcc_parity_tools")
    if key_err is not None:
        return key_err
    op = str(p.get("operation") or "PRESERVE_UVS").upper()
    scene = context.scene

    if op in {"MOVE_BY_BASEPOINT", "CUTTER_LIST", "CUTTER_ADD", "CUTTER_SET", "CUTTER_APPLY", "MODIFIER_MOVE", "NODE_PREVIEW"}:
        from ..hard_surface.ops import apply_hard_surface_op
        res = apply_hard_surface_op(context, op, p)
        if res.get("ok"):
            _maybe_update_stage(context)
        return res

    if op == "PRESERVE_UVS":
        en = bool(p.get("enabled", True))
        keep_conn = bool(p.get("keep_connected", True))
        ts = getattr(scene, "tool_settings", None)
        if ts is not None:
            if hasattr(ts, "use_transform_correct_face_attributes"):
                ts.use_transform_correct_face_attributes = en
            if hasattr(ts, "use_transform_correct_keep_connected"):
                ts.use_transform_correct_keep_connected = keep_conn
        scene["angelo_preserve_uvs_v1"] = en
        return make_success_receipt(
            "dcc_parity_tools", scene_changed=True, undo_steps=1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"preserve_uvs": en, "keep_connected": keep_conn},
        )

    obj = _resolve_target_mesh(context, p.get("target_object"))
    if obj is None:
        return make_error_receipt("dcc_parity_tools", "MISSING_MESH", "No target or active mesh object found.", field="target_object")

    if op == "SOFT_SELECTION_HEATMAP":
        en = bool(p.get("enabled", True))
        rad = max(0.01, float(p.get("soft_radius", 0.5)))
        falloff = str(p.get("soft_falloff") or "SMOOTH").upper()
        ts = getattr(scene, "tool_settings", None)
        if ts is not None:
            if hasattr(ts, "use_proportional_edit"):
                ts.use_proportional_edit = en
            if hasattr(ts, "proportional_size"):
                ts.proportional_size = rad
            if hasattr(ts, "proportional_edit_falloff"):
                try:
                    ts.proportional_edit_falloff = falloff
                except Exception:
                    pass
        obj["angelo_soft_sel_heatmap"] = en
        nv = len(obj.data.vertices)
        affected = 0
        if nv > 0:
            mw = np.array(obj.matrix_world, dtype=np.float32)
            ctr = np.array(p.get("soft_center", [0.0, 0.0, 0.0]), dtype=np.float32)
            if getattr(obj, "mode", "OBJECT") == "EDIT":
                bm = bmesh.from_edit_mesh(obj.data)
                co = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float32)
                wco = co @ mw[:3, :3].T + mw[:3, 3]
                sel = np.array([v.select for v in bm.verts], dtype=bool)
                if np.any(sel):
                    ctr = wco[sel].mean(axis=0)
            else:
                co = np.empty((nv, 3), dtype=np.float32)
                obj.data.vertices.foreach_get("co", co.ravel())
                wco = co @ mw[:3, :3].T + mw[:3, 3]
                sel = np.array([v.select for v in obj.data.vertices], dtype=bool)
                if np.any(sel) and list(p.get("soft_center", [0.0, 0.0, 0.0])) == [0.0, 0.0, 0.0]:
                    ctr = wco[sel].mean(axis=0)
            dists = np.linalg.norm(wco - ctr[None, :], axis=1) / rad
            weights = _falloff_eval(dists, falloff) if en else np.zeros(len(wco), dtype=np.float32)
            if len(weights) == nv and getattr(obj, "mode", "OBJECT") != "EDIT":
                attr = obj.data.attributes.get("angelo_soft_sel_weight") or obj.data.attributes.new(
                    name="angelo_soft_sel_weight", type="FLOAT", domain="POINT",
                )
                attr.data.foreach_set("value", weights.astype(np.float32))
            affected = int(np.sum(weights > 0.01))
        if en:
            ensure_soft_selection_handler()
        _maybe_update_stage(context)
        return make_success_receipt(
            "dcc_parity_tools", changed=[{"name": obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"object": obj.name, "enabled": en, "radius": rad, "falloff": falloff, "affected_verts": affected},
        )

    if op == "APPLY_MODIFIERS_KEEP_SHAPE_KEYS":
        if getattr(obj, "mode", "OBJECT") == "EDIT":
            return make_error_receipt("dcc_parity_tools", "INVALID_MODE", f"Object '{obj.name}' is in Edit Mode; switch to Object Mode first.", field="target_object")
        try:
            res = apply_modifiers_keeping_shape_keys(scene, obj, p.get("modifier_names") or None)
        except ValueError as exc:
            return make_error_receipt("dcc_parity_tools", "SHAPE_KEY_TOPOLOGY_MISMATCH", str(exc), field="modifier_names")
        _maybe_update_stage(context)
        drivers_ok = len(res.get("failed_drivers", ())) == 0
        return make_success_receipt(
            "dcc_parity_tools", changed=[{"name": obj.name, "type": "OBJECT"}],
            checks=[{"name": "shape_keys_preserved", "actual": res["preserved_keys"], "passed": drivers_ok}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details={"object": obj.name, **res},
        )

    if op == "SURFACE_INSPECTION":
        if getattr(obj, "mode", "OBJECT") == "EDIT":
            return make_error_receipt("dcc_parity_tools", "INVALID_MODE", f"Object '{obj.name}' is in Edit Mode; switch to Object Mode first.", field="target_object")
        res = apply_surface_inspection_shader(
            obj, p.get("inspection_mode", "ZEBRA_STRIPES"),
            zebra_stripes=int(p.get("zebra_stripes", 18)),
            draft_angle_deg=float(p.get("draft_angle_deg", 3.0)),
            pull_axis=tuple(p.get("pull_axis", [0.0, 0.0, 1.0])),
        )
        _maybe_update_stage(context)
        return make_success_receipt(
            "dcc_parity_tools", changed=[{"name": obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details={"object": obj.name, **res},
        )

    return make_error_receipt("dcc_parity_tools", "UNSUPPORTED_OP", f"Unknown DCC parity op: {op}", field="operation")
