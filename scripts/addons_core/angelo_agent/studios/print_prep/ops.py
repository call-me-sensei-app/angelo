# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & kernels for Maker 3D Print Prep (Overhang Heatmap, Hollow+Drain, Keyed Split, Multi-Filament .3mf, Maker Kit)."""

import json
import math
import os
from pathlib import Path
import tempfile
import time
from zipfile import ZIP_DEFLATED, ZipFile

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from ...action_budget import _update_stage
from ...extra_exports_3mf import NS_RELS, NS_TYPES, build_3mf_model_xml
from ...studio_command_palette import resolve_project_output_dir
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_write_path, safe_filename
from .._shared.validation import validate_allowed_keys
from .spec import PRINT_PREP_SCHEMA

FILAMENT_PALETTE = (
    ("Filament_1_White", (0.95, 0.95, 0.95, 1.0)),
    ("Filament_2_Orange", (0.96, 0.42, 0.08, 1.0)),
    ("Filament_3_Cyan", (0.10, 0.68, 0.92, 1.0)),
    ("Filament_4_Charcoal", (0.16, 0.17, 0.19, 1.0)),
    ("Filament_5_Lime", (0.35, 0.85, 0.22, 1.0)),
    ("Filament_6_Yellow", (0.96, 0.82, 0.14, 1.0)),
    ("Filament_7_Magenta", (0.85, 0.18, 0.56, 1.0)),
    ("Filament_8_Silver", (0.72, 0.74, 0.78, 1.0)),
)

_ALLOWED_PRINT_PREP_KEYS = frozenset(PRINT_PREP_SCHEMA["properties"].keys())


def _scene_scale_length(scene):
    return max(1e-6, float(getattr(getattr(scene, "unit_settings", None), "scale_length", 1.0) or 1.0))


def _mm_to_bu(scene):
    return 0.001 / _scene_scale_length(scene)


def _maybe_update_stage(context):
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()


def _resolve_mesh(context, name=None):
    """Resolve explicit named mesh or active scene mesh — never silently fall back to an arbitrary scene object."""
    scene = context.scene
    if name:
        obj = getattr(context, "objects", {}).get(name) or scene.objects.get(name)
        return obj if (obj is not None and obj.type == "MESH") else None
    act = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)
    if act is not None and act.type == "MESH" and act.name in scene.objects:
        return act
    return None


def _guard_object_mode(obj):
    if getattr(obj, "mode", "OBJECT") == "EDIT":
        return make_error_receipt(
            "print_prep_ops", "INVALID_MODE",
            f"Object '{obj.name}' is in Edit Mode; switch to Object Mode before running print prep.",
            field="target_object",
        )
    return None


def _mesh_volume_bu3(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
    vol = abs(float(bm.calc_volume(signed=True)))
    bm.free()
    return vol


def clear_overhang_heatmap(obj):
    """Losslessly restore original materials, per-polygon material indices & remove diagnostic color attribute."""
    prev_raw = obj.get("angelo_print_prev_mats_v1")
    fake_raw = obj.get("angelo_print_prev_fakes_v1")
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
        obj.pop("angelo_print_prev_mats_v1", None)
        restored = True
    obj.pop("angelo_print_prev_fakes_v1", None)
    idx_raw = obj.get("angelo_print_prev_mat_idx_v1")
    if isinstance(idx_raw, str) and idx_raw.startswith("["):
        indices = json.loads(idx_raw)
        if len(indices) == len(obj.data.polygons) and len(obj.data.materials) > 0:
            max_s = len(obj.data.materials) - 1
            obj.data.polygons.foreach_set("material_index", [max(0, min(max_s, int(iv))) for iv in indices])
        obj.pop("angelo_print_prev_mat_idx_v1", None)
    ca = obj.data.color_attributes.get("angelo_print_overhang")
    if ca is not None:
        obj.data.color_attributes.remove(ca)
        restored = True
    obj.pop("angelo_print_heatmap_active", None)
    return {"object": obj.name, "restored": restored}


def compute_overhang_heatmap(scene, obj, overhang_angle_deg=45.0):
    """Evaluate overhang angles against build plate (-Z), paint ``angelo_print_overhang`` heatmap & return physical support stats."""
    unit_len = _scene_scale_length(scene)
    mm_to_bu = 0.001 / unit_len

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    mw_nrm = obj.matrix_world.to_3x3().inverted_safe().transposed()
    down = Vector((0.0, 0.0, -1.0))
    thresh_cos = math.sin(math.radians(float(overhang_angle_deg)))
    warn_cos = math.sin(math.radians(max(10.0, float(overhang_angle_deg) - 10.0)))

    bm_w = bm.copy()
    bmesh.ops.transform(bm_w, matrix=obj.matrix_world, verts=bm_w.verts)
    bm_w.faces.ensure_lookup_table()
    z_min_world = min((float(v.co.z) for v in bm_w.verts), default=0.0)
    plate_eps = 0.5 * mm_to_bu

    total_faces = len(bm.faces)
    overhang_faces = 0
    support_area_bu2 = 0.0
    face_status = []
    for fi, f in enumerate(bm.faces):
        wn = mw_nrm @ f.normal
        if wn.length > 1e-6:
            wn.normalize()
        fw = bm_w.faces[fi]
        fc_z = float(fw.calc_center_median().z)
        on_plate = (fc_z - z_min_world) <= plate_eps
        d_down = wn.dot(down)
        if not on_plate and d_down >= thresh_cos:
            overhang_faces += 1
            support_area_bu2 += float(fw.calc_area())
            face_status.append(2)
        elif not on_plate and d_down >= warn_cos:
            face_status.append(1)
        else:
            face_status.append(0)
    bm_w.free()
    bm.free()

    ca = obj.data.color_attributes.get("angelo_print_overhang") or obj.data.color_attributes.new(
        name="angelo_print_overhang", type="FLOAT_COLOR", domain="CORNER",
    )
    n_loops = len(obj.data.loops)
    cols = np.ones((n_loops, 4), dtype=np.float32)
    for fi, poly in enumerate(obj.data.polygons):
        st = face_status[fi] if fi < len(face_status) else 0
        c = (0.95, 0.16, 0.14) if st == 2 else ((0.96, 0.80, 0.15) if st == 1 else (0.18, 0.82, 0.36))
        for li in poly.loop_indices:
            cols[li, :3] = c
    ca.data.foreach_set("color", cols.ravel())
    obj.data.color_attributes.active_color = ca

    if "angelo_print_prev_mats_v1" not in obj:
        slot_names = []
        fake_map = {}
        for mt in obj.data.materials:
            if mt is not None:
                fake_map[mt.name] = bool(mt.use_fake_user)
                mt.use_fake_user = True
                slot_names.append(mt.name)
            else:
                slot_names.append("")
        obj["angelo_print_prev_mats_v1"] = json.dumps(slot_names)
        obj["angelo_print_prev_fakes_v1"] = json.dumps(fake_map)
        n_p = len(obj.data.polygons)
        if n_p > 0:
            pi = np.empty(n_p, dtype=np.int32)
            obj.data.polygons.foreach_get("material_index", pi)
            obj["angelo_print_prev_mat_idx_v1"] = json.dumps(pi.tolist())
    obj["angelo_print_heatmap_active"] = True

    mat = bpy.data.materials.get("Angelo_PrintOverhangHeatmap") or bpy.data.materials.new("Angelo_PrintOverhangHeatmap")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = "angelo_print_overhang"
    nt.links.new(vc.outputs["Color"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    obj.data.materials.clear()
    obj.data.materials.append(mat)

    support_area_m2 = support_area_bu2 * (unit_len ** 2)
    pct = round(100.0 * overhang_faces / max(1, total_faces), 2)
    return {
        "object": obj.name,
        "overhang_angle_deg": float(overhang_angle_deg),
        "total_faces": total_faces,
        "overhang_faces": overhang_faces,
        "overhang_face_pct": pct,
        "support_area_cm2": round(support_area_m2 * 10000.0, 2),
        "attribute": "angelo_print_overhang",
    }


def _raycast_shell_pierce_z(bvh, x, y, z_lo, z_hi):
    """Cast an upward +Z ray through ``bvh`` collecting all unique Z hit heights in ``[z_lo, z_hi]``."""
    hits = []
    cur_z = z_lo
    eps = max(1e-5, (z_hi - z_lo) * 1e-4)
    for _ in range(12):
        if cur_z >= z_hi:
            break
        loc, _nrm, _idx, _dist = bvh.ray_cast(Vector((x, y, cur_z)), Vector((0.0, 0.0, 1.0)), z_hi - cur_z)
        if loc is None:
            break
        hits.append(float(loc.z))
        cur_z = float(loc.z) + eps
    return hits


def hollow_with_drain_holes(scene, obj, *, wall_thickness_mm=2.5, drain_hole_diameter_mm=5.0, drain_hole_count=2):
    """Hollow ``obj`` to exact physical ``wall_thickness_mm`` in world scale and cut verified through-shell resin drain holes."""
    if obj.data.shape_keys and len(obj.data.shape_keys.key_blocks) > 0:
        raise ValueError(f"Object '{obj.name}' has shape keys; hollowing would destroy shape keys. Remove/bake shape keys first.")

    unit_len = _scene_scale_length(scene)
    mm_to_bu = 0.001 / unit_len
    vol_before = _mesh_volume_bu3(obj)
    wt_world_bu = max(0.5 * mm_to_bu, float(wall_thickness_mm) * mm_to_bu)
    rad_bu = max(0.8 * mm_to_bu, float(drain_hole_diameter_mm) * 0.5 * mm_to_bu)

    # Bake full world matrix onto isolated work mesh so Solidify & drain holes work accurately under non-uniform or parent scale!
    mw = obj.matrix_world.copy()
    mw_inv = mw.inverted_safe()
    work_me = obj.data.copy()
    work_me.transform(mw)
    work_obj = bpy.data.objects.new("_AngeloHollowWork", work_me)
    work_obj.matrix_world = Matrix.Identity(4)
    scene.collection.objects.link(work_obj)

    holes_cut = 0
    try:
        mod = work_obj.modifiers.new("_AngeloHollow", "SOLIDIFY")
        mod.thickness = wt_world_bu
        mod.offset = -1.0
        mod.use_even_offset = True
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        me_h = bpy.data.meshes.new_from_object(work_obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        work_obj.modifiers.remove(mod)
        old_work_me = work_obj.data
        work_obj.data = me_h
        if old_work_me.users == 0:
            bpy.data.meshes.remove(old_work_me)

        # Verify wall did not invert / grow volume!
        bm_chk = bmesh.new()
        bm_chk.from_mesh(work_obj.data)
        vol_hollow = abs(float(bm_chk.calc_volume(signed=True)))
        bm_chk.free()
        if vol_before > 1e-12 and vol_hollow >= vol_before * 0.999:
            raise ValueError(
                f"Hollowing did not reduce mesh volume (before={vol_before:.6g}, after={vol_hollow:.6g}); "
                "check face normals (recalculate outside) or reduce wall_thickness_mm."
            )

        # Raycast-verified drain holes piercing BOTH outer bottom wall and inner cavity wall
        if int(drain_hole_count) > 0:
            dg.update()
            coords = [v.co for v in work_obj.data.vertices]
            if coords:
                z_min = min(v.z for v in coords)
                z_max = max(v.z for v in coords)
                cx = 0.5 * (min(v.x for v in coords) + max(v.x for v in coords))
                cy = 0.5 * (min(v.y for v in coords) + max(v.y for v in coords))
                span_x = max(5.0 * mm_to_bu, max(v.x for v in coords) - min(v.x for v in coords))
                n_holes = int(drain_hole_count)
                for i in range(n_holes):
                    off_x = 0.0 if n_holes == 1 else ((i / float(n_holes - 1) - 0.5) * span_x * 0.4)
                    hx = cx + off_x
                    hy = cy
                    bvh_pre = BVHTree.FromPolygons([v.co for v in work_obj.data.vertices], [p.vertices for p in work_obj.data.polygons])
                    hits_pre = _raycast_shell_pierce_z(bvh_pre, hx, hy, z_min - wt_world_bu, z_max + wt_world_bu)
                    if len(hits_pre) < 2:
                        continue
                    z_outer, z_inner = hits_pre[0], hits_pre[1]
                    hole_z0 = z_outer - wt_world_bu
                    hole_z1 = z_inner + wt_world_bu
                    depth_bu = max(wt_world_bu * 2.5, hole_z1 - hole_z0)

                    bm_c = bmesh.new()
                    bmesh.ops.create_cone(bm_c, cap_ends=True, cap_tris=False, segments=16, radius1=rad_bu, radius2=rad_bu, depth=depth_bu)
                    me_c = bpy.data.meshes.new(f"_AngeloDrainHole_{i}")
                    bm_c.to_mesh(me_c)
                    bm_c.free()
                    hole_obj = bpy.data.objects.new(f"_AngeloDrainHole_{i}", me_c)
                    hole_obj.location = Vector((hx, hy, 0.5 * (hole_z0 + hole_z1)))
                    scene.collection.objects.link(hole_obj)
                    bmod = work_obj.modifiers.new(f"_AngeloDrainBool_{i}", "BOOLEAN")
                    bmod.operation = "DIFFERENCE"
                    bmod.object = hole_obj
                    try:
                        dg.update()
                        me_cut = bpy.data.meshes.new_from_object(work_obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
                        prev = work_obj.data
                        work_obj.data = me_cut
                        if prev.users == 0:
                            bpy.data.meshes.remove(prev)
                        # Verify ray now passes cleanly past z_inner (true through-hole, not blind!)
                        bvh_post = BVHTree.FromPolygons([v.co for v in work_obj.data.vertices], [p.vertices for p in work_obj.data.polygons])
                        hits_post = _raycast_shell_pierce_z(bvh_post, hx, hy, z_min - wt_world_bu, z_max + wt_world_bu)
                        if not hits_post or hits_post[0] > (z_inner + 0.25 * wt_world_bu):
                            holes_cut += 1
                    finally:
                        work_obj.modifiers.remove(bmod)
                        bpy.data.objects.remove(hole_obj, do_unlink=True)
                        bpy.data.meshes.remove(me_c)

        # Transform hollowed mesh cleanly back into obj's local space
        final_me = work_obj.data
        final_me.transform(mw_inv)
        final_me.update()
        old_me = obj.data
        obj.data = final_me
        if obj.data != final_me:
            raise RuntimeError(f"Failed to assign hollowed mesh data onto '{obj.name}'.")
        work_obj.data = bpy.data.meshes.new("_AngeloHollowEmpty")
        if old_me.users == 0:
            bpy.data.meshes.remove(old_me)
    finally:
        d_tmp = work_obj.data
        bpy.data.objects.remove(work_obj, do_unlink=True)
        if d_tmp is not None and d_tmp.users == 0:
            bpy.data.meshes.remove(d_tmp)

    vol_after = _mesh_volume_bu3(obj)
    scale_cm3 = (unit_len ** 3) * 1e6
    saved_pct = round(max(0.0, (1.0 - vol_after / max(1e-12, vol_before)) * 100.0), 2)
    return {
        "object": obj.name,
        "wall_thickness_mm": float(wall_thickness_mm),
        "drain_holes_cut": holes_cut,
        "volume_before_cm3": round(vol_before * scale_cm3, 2),
        "volume_after_cm3": round(vol_after * scale_cm3, 2),
        "saved_volume_pct": saved_pct,
    }


def _make_key_mesh(key_type, radius, height, clearance=0.0):
    bm = bmesh.new()
    r = radius + clearance
    h = height + clearance
    if str(key_type).upper() == "DOVETAIL":
        # Draft-tapered 4-sided keying tenon tapering INWARD toward tip so Part A inserts cleanly into Part B without rotation!
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=4, radius1=r * 1.12, radius2=r * 0.80, depth=h)
    else:
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=18, radius1=r, radius2=r * 0.90, depth=h)
    me = bpy.data.meshes.new("_AngeloPrintKey")
    bm.to_mesh(me)
    bm.free()
    return me


def _copy_object_materials(src_obj, dst_obj):
    dst_obj.data.materials.clear()
    for slot in src_obj.material_slots:
        dst_obj.data.materials.append(slot.material)


def keyed_cut_and_pin_split(
    scene,
    obj,
    *,
    cut_axis="Z",
    cut_offset_m=0.0,
    key_type="DOWEL_PIN",
    key_diameter_mm=6.0,
    key_height_mm=8.0,
    clearance_mm=0.25,
):
    """Split evaluated ``obj`` into two capped halves along ``cut_axis`` with matching pin (Part A) & socket (Part B)."""
    mm_to_bu = _mm_to_bu(scene)
    unit_len = _scene_scale_length(scene)
    ax_map = {"X": Vector((1, 0, 0)), "Y": Vector((0, 1, 0)), "Z": Vector((0, 0, 1))}
    p_no = ax_map.get(str(cut_axis).upper(), Vector((0, 0, 1)))

    # Evaluate modifiers (Mirror, Subsurf, Solidify, Boolean) before splitting!
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    eval_obj = obj.evaluated_get(dg)
    eval_me = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=dg)
    try:
        world_verts = [eval_obj.matrix_world @ v.co for v in eval_me.vertices]
        if not world_verts:
            raise ValueError(f"Evaluated mesh for '{obj.name}' has no vertices.")
        xs = [v.x for v in world_verts]
        ys = [v.y for v in world_verts]
        zs = [v.z for v in world_verts]
        ctr = Vector((0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), 0.5 * (min(zs) + max(zs))))
        p_co = ctr + p_no * (float(cut_offset_m) / unit_len)

        def _bisect_half(name, clear_outer):
            bm = bmesh.new()
            bm.from_mesh(eval_me)
            bmesh.ops.transform(bm, matrix=eval_obj.matrix_world, verts=bm.verts)
            geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
            ret = bmesh.ops.bisect_plane(
                bm, geom=geom, plane_co=p_co, plane_no=p_no,
                clear_outer=clear_outer, clear_inner=(not clear_outer),
            )
            # Fill ONLY the newly cut plane edges via triangle_fill so hollow cavities & pre-existing openings are preserved!
            cut_edges = [g for g in ret.get("geom_cut", ()) if isinstance(g, bmesh.types.BMEdge) and g.is_valid and g.is_boundary]
            cap_faces = []
            if cut_edges:
                fill_ret = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=cut_edges)
                cap_faces = [g for g in fill_ret.get("geom", ()) if isinstance(g, bmesh.types.BMFace) and g.is_valid]
            expected_cap_no = p_no if clear_outer else (-p_no)
            for cf in cap_faces:
                cf.normal_update()
                if cf.normal.dot(expected_cap_no) < 0.0:
                    cf.normal_flip()
            cap_center = None
            if cap_faces:
                # Pick centroid of largest cap face so hollow rings still land the alignment key on real solid wall material
                best_cf = max(cap_faces, key=lambda f: f.calc_area())
                cap_center = best_cf.calc_center_median().copy()
            n_faces = len(bm.faces)
            me = bpy.data.meshes.new(f"{name}_Mesh")
            bm.to_mesh(me)
            bm.free()
            ob = bpy.data.objects.new(name, me)
            scene.collection.objects.link(ob)
            _copy_object_materials(eval_obj, ob)
            return ob, n_faces, cap_center

        part_a, fa, cap_a = _bisect_half(f"{obj.name}_PartA_Pin", clear_outer=True)
        part_b, fb, cap_b = _bisect_half(f"{obj.name}_PartB_Socket", clear_outer=False)
        if fa == 0 or fb == 0:
            for ob_rm in (part_a, part_b):
                me_rm = ob_rm.data
                bpy.data.objects.remove(ob_rm, do_unlink=True)
                bpy.data.meshes.remove(me_rm)
            raise ValueError(f"Cut plane along {cut_axis} at offset {cut_offset_m} m did not intersect '{obj.name}' into two halves.")
    finally:
        bpy.data.meshes.remove(eval_me)

    rad = max(1.0 * mm_to_bu, float(key_diameter_mm) * 0.5 * mm_to_bu)
    kh = max(2.0 * mm_to_bu, float(key_height_mm) * mm_to_bu)
    clr = max(0.05 * mm_to_bu, float(clearance_mm) * mm_to_bu)
    rot_q = Vector((0, 0, 1)).rotation_difference(p_no)
    key_anchor = cap_a if cap_a is not None else (cap_b if cap_b is not None else p_co)

    for target_ob, op_kind, extra_clr in ((part_a, "UNION", 0.0), (part_b, "DIFFERENCE", clr)):
        k_me = _make_key_mesh(key_type, rad, kh, clearance=extra_clr)
        k_ob = bpy.data.objects.new("_AngeloKeyTmp", k_me)
        k_ob.location = key_anchor + p_no * (kh * 0.35)
        k_ob.rotation_mode = "QUATERNION"
        k_ob.rotation_quaternion = rot_q
        scene.collection.objects.link(k_ob)
        bmod = target_ob.modifiers.new("_AngeloKeyBool", "BOOLEAN")
        bmod.operation = op_kind
        bmod.object = k_ob
        try:
            dg.update()
            me_res = bpy.data.meshes.new_from_object(target_ob.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            prev = target_ob.data
            target_ob.data = me_res
            if prev.users == 0:
                bpy.data.meshes.remove(prev)
        finally:
            if bmod.name in target_ob.modifiers:
                target_ob.modifiers.remove(bmod)
            bpy.data.objects.remove(k_ob, do_unlink=True)
            bpy.data.meshes.remove(k_me)

    return {
        "source_object": obj.name,
        "part_a": part_a.name,
        "part_b": part_b.name,
        "key_type": str(key_type).upper(),
        "clearance_mm": float(clearance_mm),
        "part_a_verts": len(part_a.data.vertices),
        "part_b_verts": len(part_b.data.vertices),
    }


def _material_base_color(mat, fallback):
    if mat is not None and mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None and "Base Color" in bsdf.inputs:
            c = bsdf.inputs["Base Color"].default_value
            return (float(c[0]), float(c[1]), float(c[2]), 1.0)
    return fallback


def export_multifilament_3mf(scene, obj, out_path, *, filament_slots=4, unit="millimeter", auto_band_zones=False):
    """Export evaluated modifiers + scene-unit-scaled multi-filament ``.3mf`` archive (Bambu AMS / Prusa MMU / OrcaSlicer)."""
    fp = Path(require_write_path(out_path))
    if fp.suffix.lower() != ".3mf":
        raise ValueError(f"Multi-filament export requires a .3mf output path (got '{fp.suffix}')")
    fp.parent.mkdir(parents=True, exist_ok=True)
    n_slots = max(1, min(8, int(filament_slots)))

    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    eval_obj = obj.evaluated_get(dg)

    # Resolve original material list even if the overhang heatmap is currently active on obj!
    heatmap_active = bool(obj.get("angelo_print_heatmap_active")) and isinstance(obj.get("angelo_print_prev_mats_v1"), str)
    saved_face_mats = None
    if heatmap_active:
        orig_names = json.loads(obj["angelo_print_prev_mats_v1"])
        source_mats = [bpy.data.materials.get(mn) if mn else None for mn in orig_names]
        idx_raw = obj.get("angelo_print_prev_mat_idx_v1")
        if isinstance(idx_raw, str) and idx_raw.startswith("["):
            saved_face_mats = json.loads(idx_raw)
    else:
        source_mats = [slot.material for slot in eval_obj.material_slots]

    slot_remap = {}
    mats_spec = []
    dropped_slots = 0
    for orig_idx, m in enumerate(source_mats):
        if m is None or m.name.startswith("Angelo_PrintOverhang"):
            continue
        if len(mats_spec) >= 8:
            dropped_slots += 1
            continue
        fallback_col = FILAMENT_PALETTE[len(mats_spec) % len(FILAMENT_PALETTE)][1]
        col = _material_base_color(m, fallback_col)
        slot_remap[orig_idx] = len(mats_spec)
        mats_spec.append({"name": m.name, "color": col})

    use_existing = len(mats_spec) >= 2
    if not use_existing:
        if auto_band_zones and n_slots >= 2:
            mats_spec = [{"name": nm, "color": col} for nm, col in FILAMENT_PALETTE[:n_slots]]
        elif not mats_spec:
            nm, col = FILAMENT_PALETTE[0]
            mats_spec = [{"name": nm, "color": col}]

    unit_len = _scene_scale_length(scene)
    base_scale = {"millimeter": 1000.0, "centimeter": 100.0, "meter": 1.0, "inch": 1.0 / 0.0254}.get(str(unit), 1000.0)
    scale = base_scale * unit_len

    eval_me = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=dg)
    if saved_face_mats is not None and len(saved_face_mats) == len(eval_me.polygons):
        eval_me.polygons.foreach_set("material_index", [max(0, int(iv)) for iv in saved_face_mats])
    flip_winding = float(eval_obj.matrix_world.to_3x3().determinant()) < 0.0
    bm = bmesh.new()
    try:
        bm.from_mesh(eval_me)
        bmesh.ops.transform(bm, matrix=eval_obj.matrix_world, verts=bm.verts)
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.verts.index_update()
        zs = [v.co.z for v in bm.verts]
        z0, z1 = (min(zs), max(zs)) if zs else (0.0, 1.0)
        zspan = max(1e-5, z1 - z0)
        verts = [(v.co.x * scale, v.co.y * scale, v.co.z * scale) for v in bm.verts]
        tris = []
        for f in bm.faces:
            if len(f.verts) != 3:
                continue
            if use_existing:
                mi = slot_remap.get(int(f.material_index), 0)
            elif auto_band_zones and len(mats_spec) >= 2:
                fz = (f.verts[0].co.z + f.verts[1].co.z + f.verts[2].co.z) / 3.0
                mi = max(0, min(len(mats_spec) - 1, int(((fz - z0) / zspan) * len(mats_spec))))
            else:
                mi = 0
            i0, i1, i2 = f.verts[0].index, f.verts[1].index, f.verts[2].index
            tris.append((i0, i2, i1, mi) if flip_winding else (i0, i1, i2, mi))
    finally:
        bm.free()
        bpy.data.meshes.remove(eval_me)

    model_xml = build_3mf_model_xml(
        [{"name": obj.name, "vertices": verts, "triangles": tris}],
        mats_spec, unit=unit, title=obj.name,
    )
    content_types = (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Types xmlns="{NS_TYPES}">'
        f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml" />'
        f'<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml" />'
        f'</Types>'
    ).encode("utf-8")
    rels = (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Relationships xmlns="{NS_RELS}">'
        f'<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" />'
        f'</Relationships>'
    ).encode("utf-8")

    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_3mf_", suffix=".tmp", dir=str(fp.parent))
    os.close(fd)
    try:
        with ZipFile(tmp_name, "w", compression=ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", rels)
            zf.writestr("3D/3dmodel.model", model_xml)
        if os.name != "nt":
            os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, str(fp))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    return {
        "object": obj.name,
        "filepath": str(fp),
        "bytes": int(fp.stat().st_size),
        "filament_slots": len(mats_spec),
        "dropped_material_slots": dropped_slots,
        "triangles": len(tris),
        "unit": unit,
        "scene_scale_length": unit_len,
    }


_MAKER_KIT_OPS = frozenset({
    "FASTENER_SPEC", "THREADED_BOLT", "THREADED_NUT", "INSERT_POCKET",
    "SNAP_FIT", "LIVING_HINGE", "GRIDFINITY_BIN", "GRIDFINITY_BASEPLATE",
})


def _create_maker_mesh_obj(scene, name, verts, faces):
    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata(verts, [], faces)
    me.update()
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    return ob, non_manifold


def _apply_maker_kit_op(context, scene, op, p, t0):
    from .maker.mechanisms import (
        build_cantilever_snap_fit_mesh_data,
        build_gridfinity_baseplate_mesh_data,
        build_gridfinity_bin_mesh_data,
        build_living_hinge_mesh_data,
    )
    from .maker.threads import (
        build_insert_pocket_mesh_data,
        build_threaded_bolt_mesh_data,
        build_threaded_nut_mesh_data,
        get_fastener_spec,
    )

    if op == "FASTENER_SPEC":
        try:
            spec = get_fastener_spec(
                size=str(p.get("size") or "M6"),
                process=str(p.get("process") or "FDM"),
                clearance_mm=p.get("clearance_mm"),
            )
        except ValueError as err:
            return make_error_receipt("print_prep_ops", "VALIDATION", str(err), field="size")
        return make_success_receipt(
            "print_prep_ops", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=spec,
        )

    size = str(p.get("size") or "M6").upper()
    proc = str(p.get("process") or "FDM").upper()
    mat = str(p.get("material") or "PETG").upper()
    clr = p.get("clearance_mm")
    mm_to_bu = _mm_to_bu(scene)

    try:
        if op == "THREADED_BOLT":
            verts, faces, meta = build_threaded_bolt_mesh_data(
                size=size, length_mm=float(p.get("length_mm", 20.0)),
                process=proc, clearance_mm=clr, mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or f"Angelo_Bolt_{size}")
        elif op == "THREADED_NUT":
            verts, faces, meta = build_threaded_nut_mesh_data(
                size=size, process=proc, clearance_mm=clr, mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or f"Angelo_Nut_{size}")
        elif op == "INSERT_POCKET":
            verts, faces, meta = build_insert_pocket_mesh_data(
                size=size, bore_mm=p.get("bore_mm"), depth_mm=p.get("depth_mm"),
                chamfer_mm=p.get("chamfer_mm"), mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or f"Angelo_InsertPocket_{size}")
        elif op == "SNAP_FIT":
            verts, faces, meta = build_cantilever_snap_fit_mesh_data(
                length_mm=float(p.get("length_mm", 18.0)),
                width_mm=float(p.get("width_mm", 6.0)),
                thickness_mm=float(p.get("thickness_mm", 1.8)),
                deflection_mm=float(p.get("deflection_mm", 1.5)),
                material=mat, mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or "Angelo_SnapFit_Clip")
        elif op == "LIVING_HINGE":
            verts, faces, meta = build_living_hinge_mesh_data(
                width_mm=float(p.get("width_mm", 24.0)),
                leaf_len_mm=float(p.get("length_mm", 15.0)),
                leaf_thick_mm=float(p.get("thickness_mm", 2.4)),
                hinge_len_mm=float(p.get("hinge_len_mm", 6.0)),
                hinge_thick_mm=float(p.get("hinge_thick_mm", 0.5)),
                material=mat, mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or "Angelo_LivingHinge")
        elif op == "GRIDFINITY_BIN":
            units = list(p.get("units") or [1, 1, 3])
            ux, uy = int(units[0]), int(units[1])
            uz = int(units[2]) if len(units) >= 3 else 3
            verts, faces, meta = build_gridfinity_bin_mesh_data(
                ux, uy, uz,
                wall_mm=float(p.get("wall_thickness_mm", 1.2)),
                stacking_lip=bool(p.get("stacking_lip", True)),
                magnet_holes=bool(p.get("magnet_holes", True)),
                mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or f"Angelo_Gridfinity_Bin_{ux}x{uy}x{uz}u")
        elif op == "GRIDFINITY_BASEPLATE":
            units = list(p.get("units") or [2, 2])
            ux, uy = int(units[0]), int(units[1])
            verts, faces, meta = build_gridfinity_baseplate_mesh_data(
                ux, uy, with_screw_holes=bool(p.get("with_screw_holes", True)),
                mm_to_bu=mm_to_bu,
            )
            name = str(p.get("name") or f"Angelo_Gridfinity_Baseplate_{ux}x{uy}")
        else:
            return make_error_receipt("print_prep_ops", "UNSUPPORTED_OP", f"Unknown maker kit op: {op}", field="operation")
    except ValueError as err:
        return make_error_receipt("print_prep_ops", "VALIDATION", str(err), field="size")

    ob, non_manifold = _create_maker_mesh_obj(scene, name, verts, faces)

    # Optional placement (location + outward surface normal) for INSERT_POCKET
    if op == "INSERT_POCKET":
        loc_p = p.get("location")
        nrm_p = p.get("normal")
        n_vec = Vector((0.0, 0.0, 1.0))
        if isinstance(nrm_p, (list, tuple)) and len(nrm_p) == 3:
            nv = Vector((float(nrm_p[0]), float(nrm_p[1]), float(nrm_p[2])))
            if nv.length > 1e-6:
                n_vec = nv.normalized()
                ob.rotation_mode = "QUATERNION"
                ob.rotation_quaternion = Vector((0.0, 0.0, 1.0)).rotation_difference(n_vec)
        if isinstance(loc_p, (list, tuple)) and len(loc_p) == 3:
            depth_bu = float(meta["depth_mm"]) * mm_to_bu
            ob.location = Vector((float(loc_p[0]), float(loc_p[1]), float(loc_p[2]))) - n_vec * depth_bu
            meta["placed_at"] = [float(loc_p[0]), float(loc_p[1]), float(loc_p[2])]
        if bool(p.get("apply_boolean_to_target", False)):
            host = _resolve_mesh(context, p.get("target_object"))
            if host is not None and host != ob:
                bmod = host.modifiers.new(f"Angelo_Insert_{size}", "BOOLEAN")
                bmod.operation = "DIFFERENCE"
                bmod.object = ob
                ob.display_type = "WIRE"
                ob.hide_render = True
                meta["boolean_target"] = host.name

    _maybe_update_stage(context)
    return make_success_receipt(
        "print_prep_ops",
        changed=[{"name": ob.name, "type": "MESH"}],
        checks=[{"name": "manifold", "expected": 0, "actual": non_manifold, "passed": non_manifold == 0}],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details={"object": ob.name, "verts": len(ob.data.vertices), "faces": len(ob.data.polygons), "non_manifold_edges": non_manifold, **meta},
    )


def apply_print_prep_ops(context, operation):
    """Execute ``print_prep_ops`` native action."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    key_err = validate_allowed_keys(p, _ALLOWED_PRINT_PREP_KEYS, "print_prep_ops")
    if key_err is not None:
        return key_err
    op = str(p.get("operation") or "OVERHANG_HEATMAP").upper()
    scene = context.scene
    if op in _MAKER_KIT_OPS:
        return _apply_maker_kit_op(context, scene, op, p, t0)
    obj = _resolve_mesh(context, p.get("target_object"))
    if obj is None:
        return make_error_receipt("print_prep_ops", "MISSING_MESH", "No target or active mesh object found.", field="target_object")

    if op in {"OVERHANG_HEATMAP", "HEATMAP_CLEAR", "HOLLOW_AND_DRAIN", "KEYED_CUT_SPLIT"}:
        mode_err = _guard_object_mode(obj)
        if mode_err is not None:
            return mode_err

    if op == "OVERHANG_HEATMAP":
        res = compute_overhang_heatmap(scene, obj, overhang_angle_deg=float(p.get("overhang_angle_deg", 45.0)))
        _maybe_update_stage(context)
        return make_success_receipt(
            "print_prep_ops", changed=[{"name": obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "HEATMAP_CLEAR":
        res = clear_overhang_heatmap(obj)
        _maybe_update_stage(context)
        return make_success_receipt(
            "print_prep_ops", scene_changed=bool(res["restored"]), undo_steps=1 if res["restored"] else 0,
            changed=[{"name": obj.name, "type": "OBJECT"}] if res["restored"] else [],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "HOLLOW_AND_DRAIN":
        try:
            res = hollow_with_drain_holes(
                scene, obj,
                wall_thickness_mm=float(p.get("wall_thickness_mm", 2.5)),
                drain_hole_diameter_mm=float(p.get("drain_hole_diameter_mm", 5.0)),
                drain_hole_count=int(p.get("drain_hole_count", 2)),
            )
        except ValueError as err:
            return make_error_receipt("print_prep_ops", "VALIDATION", str(err), field="target_object")
        _maybe_update_stage(context)
        return make_success_receipt(
            "print_prep_ops", changed=[{"name": obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "KEYED_CUT_SPLIT":
        clr_val = 0.25 if p.get("clearance_mm") is None else float(p["clearance_mm"])
        try:
            res = keyed_cut_and_pin_split(
                scene, obj,
                cut_axis=str(p.get("cut_axis") or "Z"),
                cut_offset_m=float(p.get("cut_offset_m", 0.0)),
                key_type=str(p.get("key_type") or "DOWEL_PIN"),
                key_diameter_mm=float(p.get("key_diameter_mm", 6.0)),
                key_height_mm=float(p.get("key_height_mm", 8.0)),
                clearance_mm=clr_val,
            )
        except ValueError as err:
            return make_error_receipt("print_prep_ops", "VALIDATION", str(err), field="cut_offset_m")
        _maybe_update_stage(context)
        return make_success_receipt(
            "print_prep_ops",
            changed=[{"name": res["part_a"], "type": "OBJECT"}, {"name": res["part_b"], "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    if op == "EXPORT_MULTIFILAMENT_3MF":
        stem = safe_filename(obj.name, fallback="print")
        out_p = p.get("output_path") or resolve_project_output_dir("Exports/3DPrint", filename=f"{stem}_MultiFilament.3mf")
        try:
            res = export_multifilament_3mf(
                scene, obj, out_p,
                filament_slots=int(p.get("filament_slots", 4)),
                unit=str(p.get("unit") or "millimeter"),
                auto_band_zones=bool(p.get("auto_band_zones", False)),
            )
        except ValueError as err:
            return make_error_receipt("print_prep_ops", "VALIDATION", str(err), field="output_path")
        return make_success_receipt(
            "print_prep_ops", scene_changed=False, undo_steps=0,
            artifacts=[res["filepath"]],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    return make_error_receipt("print_prep_ops", "UNSUPPORTED_OP", f"Unknown print_prep op: {op}", field="operation")
