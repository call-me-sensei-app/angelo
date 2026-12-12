# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for the Character Modeling Precision Pack (Lane L3).

Verifies end-to-end in real Blender:
1. BVH surface-snapped manual retopology on a UV-sphere head (build_quad_from_dots with X-mirror,
   insert_surface_edge_loop, extend_boundary_strip, relax_surface_locked keeping < 1.0 mm surface error).
2. Staged ``mesh_set_flow`` smoothly restoring a dented latitude loop on a sphere back onto circular
   curvature + Undo rollback.
3. Staged ``mesh_smart_extrude`` push-pull extrusion (outward & inward flush pass-through) producing
   0 non-manifold edges + Undo rollback.
4. Staged ``pose_rbf_corrective`` on a multi-axis posed shoulder joint: bakes posed sculpt back into
   rest space via exact inverse LBS, installs quaternion RBF driver, mirrors L<->R onto ``UpperArm.R``,
   and evaluates live RBF activation across rest vs. target vs. intermediate poses.
5. Staged ``ref_board_audit`` across all 5 orthographic views: passes self-symmetry on a symmetric head
   and detects an intentional 5 cm asymmetric bulge with 3D IN/OUT gap markers.
6. Hair layer precision helpers: outward collider normal auto-orientation, cumulative multi-collider
   clearance, clamped tip-tapered outline Solidify, and 5-layer SOLO / EXPLODED / NORMAL toggles.
7. Linked-library target refusal.

Run through ``run_native_suites.py --binary ... --include test_blender_char_precision``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Euler, Matrix, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-char-precision-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    card_scene,
    char_precision_extra_ops as extra_ops,
    char_precision_ui as char_ui,
    hair_sculpt_layers as hlayers,
    owned_paths,
    policy_deny_read,
    poly_flow_extrude as poly_ops,
    pose_space_rbf as rbf_mod,
    ref_board_overlay as ref_ov,
    retopo_surface_draw as retopo,
    scene_queries,
    ui,
)
from test_blender_cloth_refit import _run_program, build_rigged_avatar  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "char-precision.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _wset(window, objs):
    scene_queries.invalidate()
    return [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in objs
    ]


def _posed_sculpt_roundtrip(preserve):
    """Two half-weight bones under a transformed root, a live expression, and a world-space posed sculpt."""
    _clear_scene()
    bpy.ops.object.armature_add(enter_editmode=True)
    arm = bpy.context.object
    bone = arm.data.edit_bones.new("Bend")
    bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode='OBJECT')
    arm.matrix_world = Matrix.Translation((1.2, -0.8, 0.4)) @ Matrix.Rotation(0.6, 4, 'Z')
    arm.pose.bones["Bend"].rotation_mode = 'XYZ'
    arm.pose.bones["Bend"].rotation_euler.x = math.radians(105.)
    bpy.ops.mesh.primitive_cube_add(size=0.2)
    obj = bpy.context.object
    obj.matrix_world = arm.matrix_world @ Matrix.Scale(0.75, 4)
    for bone in arm.data.bones:
        obj.vertex_groups.new(name=bone.name).add(list(range(8)), 0.5, 'REPLACE')
    mod = obj.modifiers.new("Rig", "ARMATURE")
    mod.object, mod.use_deform_preserve_volume = arm, preserve
    obj.shape_key_add(name="Basis")
    live = obj.shape_key_add(name="Live")
    live.data[1].co.x += 0.04
    live.value = 0.6
    obj.active_shape_key_index = 1

    def evaluated():
        bpy.context.view_layer.update()
        ev = obj.evaluated_get(bpy.context.view_layer.depsgraph)
        return np.array([ev.matrix_world @ v.co for v in ev.data.vertices])

    goal = evaluated()
    goal[0] += (0.014, -0.012, 0.009)
    sculpt = bpy.data.meshes.new("Sculpt")
    sculpt.from_pydata(goal.tolist(), [], [])
    source = bpy.data.objects.new("Sculpt", sculpt)
    bpy.context.scene.collection.objects.link(source)
    errors = []
    for _ in range(2):  # Recapturing at full weight must keep the same displacement.
        rbf_mod.capture_pose_rbf_corrective(
            obj, arm, "Bend", shape_key_name="Corr_Pose_RBF", replace_existing=True,
            posed_target_mesh=source, apply_drivers=False,
        )
        key = obj.data.shape_keys.key_blocks["Corr_Pose_RBF"]
        key.value = 1.0
        errors.append(float(np.max(np.abs(evaluated() - goal))))
    check("posed_sculpt_roundtrip_" + ("preserve_volume" if preserve else "linear"),
          max(errors) < 2e-6 and obj.active_shape_key_index == 1, errors)


def _run_suite():
    _posed_sculpt_roundtrip(True)
    _posed_sculpt_roundtrip(False)
    _clear_scene()

    # 1. Manual BVH surface-snapped retopology on a UV-sphere head
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.14, location=(0, 0, 1.55))
    head = bpy.context.active_object
    head.name = "HighPolyHead"
    bpy.context.view_layer.update()

    bvh = retopo.build_source_bvh(head)
    bm = bmesh.new()
    # Build quad patch on +X cheek with X-mirror -> produces 2 outward quads
    pts = [(0.02, -0.15, 1.52), (0.09, -0.13, 1.52), (0.09, -0.13, 1.60), (0.02, -0.15, 1.60)]
    q_faces = retopo.build_quad_from_dots(bm, bvh, pts, mirror_x=True, clearance_m=0.0003)
    check("retopo_mirrored_quads_created", len(q_faces) == 2 and len(bm.faces) == 2, len(bm.faces))

    # Insert surface edge loop + extend boundary strip + relax surface-locked
    bm.edges.ensure_lookup_table()
    added_loop = retopo.insert_surface_edge_loop(bm, bvh, bm.edges[0], clearance_m=0.0003)
    check("retopo_surface_loop_inserted", added_loop >= 2 and len(bm.faces) >= 3, {"added": added_loop, "faces": len(bm.faces)})

    b_edges = [e for e in bm.edges if e.is_boundary][:2]
    ext_v = retopo.extend_boundary_strip(bm, bvh, b_edges, (0.0, 0.0, 0.03), clearance_m=0.0003)
    check("retopo_strip_extended", ext_v >= 2, ext_v)

    retopo.relax_surface_locked(bm, bvh, iterations=3, strength=0.45, clearance_m=0.0003)
    max_surf_err_mm = max(
        (v.co - bvh.find_nearest(v.co)[0]).length * 1000.0 for v in bm.verts if bvh.find_nearest(v.co)[0] is not None
    )
    check("retopo_snapped_within_1mm", max_surf_err_mm < 1.0, round(max_surf_err_mm, 3))

    # 1b. Test standalone Undoable operators angelo.retopo_insert_loop & angelo.retopo_extend_strip (G6)
    rt_mesh = bpy.data.meshes.new("RetopoPatch_Mesh")
    bm.to_mesh(rt_mesh)
    bm.free()
    rt_obj = bpy.data.objects.new("RetopoPatch", rt_mesh)
    bpy.context.scene.collection.objects.link(rt_obj)
    bpy.context.view_layer.objects.active = rt_obj
    rt_obj.select_set(True)
    head.select_set(True)
    bpy.context.view_layer.update()
    pre_rt_verts = len(rt_obj.data.vertices)
    r_loop = bpy.ops.angelo.retopo_insert_loop(object_name=rt_obj.name, source_name=head.name, edge_index=0)
    post_loop_verts = len(rt_obj.data.vertices)
    r_ext = bpy.ops.angelo.retopo_extend_strip(object_name=rt_obj.name, source_name=head.name, delta=(0.0, 0.0, 0.02))
    post_ext_verts = len(rt_obj.data.vertices)
    check(
        "retopo_insert_loop_and_extend_strip_ops",
        r_loop == {"FINISHED"} and r_ext == {"FINISHED"}
        and post_loop_verts > pre_rt_verts and post_ext_verts > post_loop_verts,
        {"pre": pre_rt_verts, "after_loop": post_loop_verts, "after_ext": post_ext_verts},
    )
    bpy.data.objects.remove(rt_obj, do_unlink=True)
    bpy.data.meshes.remove(rt_mesh, do_unlink=True)

    # 1c. Regression: translated world-space sphere + retopo plane at X = 5.0 stay snapped (< 2 mm)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.20, location=(5.0, 0.0, 1.0))
    tsph = bpy.context.active_object
    tsph.name = "TranslatedSphere"
    bpy.context.view_layer.update()
    bvh_t = retopo.build_source_bvh(tsph)
    bm_t = bmesh.new()
    t_pts = [(4.95, -0.21, 0.96), (5.05, -0.21, 0.96), (5.05, -0.21, 1.04), (4.95, -0.21, 1.04)]
    retopo.build_quad_from_dots(bm_t, bvh_t, t_pts, mirror_x=False, clearance_m=0.0002)
    tr_mesh = bpy.data.meshes.new("TranslatedRetopo_Mesh")
    tr_obj = bpy.data.objects.new("TranslatedRetopo", tr_mesh)
    tr_obj.location = Vector((5.0, 0.0, 1.0))
    bpy.context.scene.collection.objects.link(tr_obj)
    bpy.context.view_layer.update()
    bmesh.ops.transform(bm_t, matrix=tr_obj.matrix_world.inverted(), verts=bm_t.verts)
    bm_t.to_mesh(tr_mesh)
    bm_t.free()
    tr_mesh.update()
    bpy.context.view_layer.objects.active = tr_obj
    tr_obj.select_set(True)
    tsph.select_set(True)
    bpy.context.view_layer.update()
    r_tloop = bpy.ops.angelo.retopo_insert_loop(object_name=tr_obj.name, source_name=tsph.name, edge_index=0)
    w_after_loop = [tr_obj.matrix_world @ v.co for v in tr_obj.data.vertices]
    err_loop_mm = max((p - bvh_t.find_nearest(p)[0]).length * 1000.0 for p in w_after_loop)
    max_dx_loop = max(abs(p.x - 5.0) for p in w_after_loop)
    r_text = bpy.ops.angelo.retopo_extend_strip(object_name=tr_obj.name, source_name=tsph.name, delta=(0.0, 0.0, 0.04))
    w_after_ext = [tr_obj.matrix_world @ v.co for v in tr_obj.data.vertices]
    err_ext_mm = max((p - bvh_t.find_nearest(p)[0]).length * 1000.0 for p in w_after_ext)
    max_dx_ext = max(abs(p.x - 5.0) for p in w_after_ext)
    check(
        "retopo_translated_world_space_snapping",
        r_tloop == {"FINISHED"} and r_text == {"FINISHED"}
        and err_loop_mm < 2.0 and err_ext_mm < 2.0
        and max_dx_loop < 0.25 and max_dx_ext < 0.25,
        {"err_loop_mm": round(err_loop_mm, 3), "err_ext_mm": round(err_ext_mm, 3),
         "max_dx_loop": round(max_dx_loop, 3), "max_dx_ext": round(max_dx_ext, 3)},
    )
    bpy.data.objects.remove(tr_obj, do_unlink=True)
    bpy.data.meshes.remove(tr_mesh, do_unlink=True)
    bpy.data.objects.remove(tsph, do_unlink=True)

    # 2. Staged mesh_set_flow: dent equator loop on sphere inward by 18 mm and verify Set Flow restores curvature
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.20, location=(1.0, 0.0, 0.5))
    sphere = bpy.context.active_object
    sphere.name = "FlowSphere"
    eq_verts = [v.index for v in sphere.data.vertices if abs(v.co.z) < 1e-4]
    for vi in eq_verts:
        sphere.data.vertices[vi].co.x *= 0.88
        sphere.data.vertices[vi].co.y *= 0.88
    sphere.data.update()
    eq_set = set(eq_verts)
    eq_edges = [e.index for e in sphere.data.edges if e.vertices[0] in eq_set and e.vertices[1] in eq_set]
    pre_r = float(np.mean([math.hypot(sphere.data.vertices[i].co.x, sphere.data.vertices[i].co.y) for i in eq_verts]))

    bpy.ops.ed.undo_push(message="before set_flow")
    window = bpy.context.window
    res_flow = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [sphere]),
            "operations": [{
                "kind": "mesh_set_flow",
                "target": scene_queries.object_handle(sphere),
                "parameters": {"edge_indices": eq_edges, "strength": 1.0, "iterations": 3},
            }],
        },
    )
    check("staged_set_flow_committed", res_flow.get("status") == "committed", res_flow.get("error"))
    sphere = bpy.data.objects["FlowSphere"]
    post_r = float(np.mean([math.hypot(sphere.data.vertices[i].co.x, sphere.data.vertices[i].co.y) for i in eq_verts]))
    check("set_flow_restores_curvature", post_r > pre_r + 0.015 and abs(post_r - 0.20) < 0.008, {"pre_r": round(pre_r, 4), "post_r": round(post_r, 4)})
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    sphere = bpy.data.objects["FlowSphere"]
    undo_r = float(np.mean([math.hypot(sphere.data.vertices[i].co.x, sphere.data.vertices[i].co.y) for i in eq_verts]))
    check("set_flow_undo_restores_dent", abs(undo_r - pre_r) < 1e-4, {"undo_r": round(undo_r, 4)})

    # 2b. Test Flow Connect (subdivide selected edge ring + Catmull-Rom Set Flow curvature fit) (G6)
    bpy.context.view_layer.objects.active = sphere
    sphere.select_set(True)
    for v in sphere.data.vertices:
        v.select = False
    for e in sphere.data.edges:
        e.select = False
    for p in sphere.data.polygons:
        p.select = False
    meridian_edge = next(
        e.index for e in sphere.data.edges
        if abs(sphere.data.vertices[e.vertices[0]].co.z - sphere.data.vertices[e.vertices[1]].co.z) > 0.01
        and min(abs(sphere.data.vertices[e.vertices[0]].co.z), abs(sphere.data.vertices[e.vertices[1]].co.z)) < 0.05
    )
    sphere.data.edges[meridian_edge].select = True
    pre_fc_edges = len(sphere.data.edges)
    fc_op_res = bpy.ops.angelo.mesh_flow_connect(object_name=sphere.name, cuts=1, strength=1.0, iterations=2)
    fc_rec = poly_ops.last_poly_receipt()
    check(
        "flow_connect_inserts_and_fits_loop",
        fc_op_res == {"FINISHED"} and len(sphere.data.edges) > pre_fc_edges
        and fc_rec.get("ring_edges", 0) == 24 and fc_rec.get("inserted_edges", 0) == 24,
        fc_rec,
    )

    # 3. Staged mesh_smart_extrude: outward push + manifold check + Undo
    bpy.ops.mesh.primitive_cube_add(size=0.40, location=(-1.0, 0.0, 0.5))
    cube = bpy.context.active_object
    cube.name = "SmartBox"
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="before smart_extrude")
    top_face = max(range(len(cube.data.polygons)), key=lambda i: cube.data.polygons[i].center.z)
    res_ext = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [cube]),
            "operations": [{
                "kind": "mesh_smart_extrude",
                "target": scene_queries.object_handle(cube),
                "parameters": {"face_indices": [top_face], "distance": 0.20, "dissolve_coplanar": True},
            }],
        },
    )
    check("staged_smart_extrude_committed", res_ext.get("status") == "committed", res_ext.get("error"))
    cube = bpy.data.objects["SmartBox"]
    bm_c = bmesh.new()
    bm_c.from_mesh(cube.data)
    nm_c = sum(1 for e in bm_c.edges if not e.is_manifold and not e.is_boundary)
    max_z = max(v.co.z for v in bm_c.verts)
    bm_c.free()
    check("smart_extrude_manifold_and_extended", nm_c == 0 and max_z > 0.35, {"non_manifold": nm_c, "max_z": round(max_z, 3)})
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    cube = bpy.data.objects["SmartBox"]
    check("smart_extrude_undo_restores", max(v.co.z for v in cube.data.vertices) < 0.25)

    # 3b. Staged mesh_smart_extrude: inward recess (negative distance) + manifold/volume check + Undo
    bpy.ops.mesh.primitive_cube_add(size=0.40, location=(-1.8, 0.0, 0.5))
    cut_box = bpy.context.active_object
    cut_box.name = "SmartCutBox"
    bm_init = bmesh.new()
    bm_init.from_mesh(cut_box.data)
    bmesh.ops.subdivide_edges(bm_init, edges=list(bm_init.edges), cuts=2, use_grid_fill=True)
    bm_init.normal_update()
    bmesh.ops.recalc_face_normals(bm_init, faces=list(bm_init.faces))
    vol_before = abs(float(bm_init.calc_volume()))
    pre_faces_in = len(bm_init.faces)
    bm_init.to_mesh(cut_box.data)
    bm_init.free()
    cut_box.data.update()
    bpy.context.view_layer.update()
    center_top = next(
        i for i, p in enumerate(cut_box.data.polygons)
        if p.center.z > 0.19 and abs(p.center.x) < 0.02 and abs(p.center.y) < 0.02
    )
    bpy.ops.ed.undo_push(message="before inward smart_extrude")
    res_in = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [cut_box]),
            "operations": [{
                "kind": "mesh_smart_extrude",
                "target": scene_queries.object_handle(cut_box),
                "parameters": {
                    "face_indices": [center_top],
                    "distance": -0.15,
                    "merge_threshold_mm": 1.0,
                    "dissolve_coplanar": True,
                },
            }],
        },
    )
    check("staged_smart_extrude_inward_committed", res_in.get("status") == "committed", res_in.get("error"))
    cut_box = bpy.data.objects["SmartCutBox"]
    bm_in = bmesh.new()
    bm_in.from_mesh(cut_box.data)
    nm_in = sum(1 for e in bm_in.edges if not e.is_manifold and not e.is_boundary)
    bd_in = sum(1 for e in bm_in.edges if e.is_boundary)
    vol_after = abs(float(bm_in.calc_volume()))
    recess_min_z = min(v.co.z for v in bm_in.verts if abs(v.co.x) < 0.08 and abs(v.co.y) < 0.08 and v.co.z > -0.10)
    post_faces_in = len(bm_in.faces)
    bm_in.free()
    check(
        "smart_extrude_inward_manifold_and_reduced_volume",
        nm_in == 0 and bd_in == 0 and post_faces_in == pre_faces_in + 4
        and vol_before * 0.90 < vol_after < vol_before * 0.98 and abs(recess_min_z - 0.05) < 1e-3,
        {
            "non_manifold": nm_in, "boundary": bd_in,
            "faces": (pre_faces_in, post_faces_in),
            "vol_before": round(vol_before, 5), "vol_after": round(vol_after, 5),
            "recess_min_z": round(recess_min_z, 4),
        },
    )
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    cut_box = bpy.data.objects["SmartCutBox"]
    bm_u = bmesh.new()
    bm_u.from_mesh(cut_box.data)
    vol_undo = abs(float(bm_u.calc_volume()))
    faces_undo = len(bm_u.faces)
    bm_u.free()
    check("smart_extrude_inward_undo_restores", faces_undo == pre_faces_in and abs(vol_undo - vol_before) < 1e-5, {"vol_undo": round(vol_undo, 5), "faces_undo": faces_undo})

    # 3c. Flush pass-through Smart Extrude (distance=-0.40 punches a clean 0-non-manifold tunnel through box)
    bpy.ops.ed.undo_push(message="before flush pass-through smart_extrude")
    res_thru = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [cut_box]),
            "operations": [{
                "kind": "mesh_smart_extrude",
                "target": scene_queries.object_handle(cut_box),
                "parameters": {
                    "face_indices": [center_top],
                    "distance": -0.40,
                    "merge_threshold_mm": 1.0,
                    "dissolve_coplanar": True,
                },
            }],
        },
    )
    check("staged_smart_extrude_passthrough_committed", res_thru.get("status") == "committed", res_thru.get("error"))
    cut_box = bpy.data.objects["SmartCutBox"]
    bm_th = bmesh.new()
    bm_th.from_mesh(cut_box.data)
    nm_th = sum(1 for e in bm_th.edges if not e.is_manifold and not e.is_boundary)
    bd_th = sum(1 for e in bm_th.edges if e.is_boundary)
    vol_th = abs(float(bm_th.calc_volume()))
    post_faces_th = len(bm_th.faces)
    bm_th.free()
    check(
        "smart_extrude_passthrough_manifold_through_hole",
        nm_th == 0 and bd_th == 0 and post_faces_th == pre_faces_in + 2
        and abs(vol_th - vol_before * (8.0 / 9.0)) < 1e-3,
        {
            "non_manifold": nm_th, "boundary": bd_th,
            "faces": (pre_faces_in, post_faces_th),
            "vol_before": round(vol_before, 5), "vol_after": round(vol_th, 5),
        },
    )
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()

    # 4. Staged pose_rbf_corrective: multi-axis posed shoulder + sculpt-space displacement + L/R mirror
    body, arm = build_rigged_avatar("RbfHero", height=1.68, torso_rx=0.145, arm_angle_deg=38.0)
    bone_l = next((b.name for b in arm.pose.bones if "arm" in b.name.lower() and b.name.endswith(".L")), arm.pose.bones[0].name)
    bone_r = bone_l[:-2] + ".R" if bone_l.endswith(".L") else bone_l
    pbone = arm.pose.bones[bone_l]
    pbone.rotation_mode = "QUATERNION"
    pbone.rotation_quaternion = Euler((math.radians(35.0), 0.0, math.radians(55.0)), "XYZ").to_quaternion()
    bpy.context.view_layer.update()

    # Create a sculpted posed target mesh matching evaluated posed body + 2.5 cm shoulder puff
    deps = bpy.context.evaluated_depsgraph_get()
    ev_b = body.evaluated_get(deps)
    em_b = ev_b.to_mesh()
    posed_mesh = bpy.data.meshes.new("PosedSculpt_Mesh")
    posed_mesh.from_pydata([tuple(v.co) for v in em_b.vertices], [], [tuple(p.vertices) for p in em_b.polygons])
    ev_b.to_mesh_clear()
    for v in posed_mesh.vertices:
        if v.co.x > 0.12 and v.co.z > 1.25:
            v.co.z += 0.025
    posed_mesh.update()
    sculpt_goal = np.array([v.co[:] for v in posed_mesh.vertices])
    posed_obj = bpy.data.objects.new("PosedSculpt", posed_mesh)
    bpy.context.scene.collection.objects.link(posed_obj)
    bpy.context.view_layer.update()

    res_rbf = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [body, arm, posed_obj]),
            "operations": [{
                "kind": "pose_rbf_corrective",
                "target": scene_queries.object_handle(body),
                "parameters": {
                    "armature": scene_queries.object_handle(arm),
                    "bone_name": bone_l,
                    "source": scene_queries.object_handle(posed_obj),
                    "shape_key_name": "Corr_Shoulder.L",
                    "kernel": "GAUSSIAN",
                    "radius_deg": 45.0,
                    "mirror_x": True,
                    "mirror_bone_name": bone_r,
                    "mirror_key_name": "Corr_Shoulder.R",
                },
            }],
        },
    )
    check("staged_pose_rbf_committed", res_rbf.get("status") == "committed", res_rbf.get("error"))
    body = bpy.data.objects["RbfHero"]
    arm = bpy.data.objects["RbfHero_Rig"]
    sk = body.data.shape_keys
    check("rbf_keys_and_mirror_created", sk is not None and "Corr_Shoulder.L" in sk.key_blocks and "Corr_Shoulder.R" in sk.key_blocks)

    w_at_pose = rbf_mod.evaluate_mesh_rbf_weights(body, arm, bone_l)
    check("rbf_evaluates_1_at_target_pose", w_at_pose.get("Corr_Shoulder.L", 0.0) > 0.99, w_at_pose)
    bpy.context.view_layer.update()
    evaluated = body.evaluated_get(bpy.context.view_layer.depsgraph)
    error = float(np.max(np.abs(np.array([v.co[:] for v in evaluated.data.vertices]) - sculpt_goal)))
    check("staged_corrective_reproduces_sculpt", error < 1e-5, error)
    arm.pose.bones[bone_l].rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    w_at_rest = rbf_mod.evaluate_mesh_rbf_weights(body, arm, bone_l)
    check("rbf_evaluates_0_at_rest_pose", w_at_rest.get("Corr_Shoulder.L", 1.0) < 1e-4, w_at_rest)

    # 4b. Multi-axis / 2-pose RBF runtime handler evaluation on depsgraph/frame update (G4, ZERO SCRIPTED drivers)
    pbone_live = arm.pose.bones[bone_l]
    pbone_live.rotation_mode = "QUATERNION"
    q_pose2 = Euler((0.0, math.radians(50.0), 0.0), "XYZ").to_quaternion()
    pbone_live.rotation_quaternion = q_pose2
    bpy.context.view_layer.update()
    rbf_mod.capture_pose_rbf_corrective(
        body, arm, bone_l,
        shape_key_name="Corr_Shoulder_Fwd.L",
        kernel="GAUSSIAN",
        radius_deg=55.0,
        mirror_x=False,
        apply_drivers=True,
    )
    # Assert ZERO SCRIPTED drivers on shape_keys
    sk_ad = body.data.shape_keys.animation_data
    scripted_drivers = [
        fc for fc in (sk_ad.drivers if sk_ad is not None else ())
        if fc.driver.type == "SCRIPTED"
    ]
    check("rbf_zero_scripted_drivers", len(scripted_drivers) == 0, len(scripted_drivers))

    # Rotate shoulder to a diagonal blend between Pose 1 (+X/+Z) and Pose 2 (+Y) and trigger frame/depsgraph update
    q_pose1 = Euler((math.radians(35.0), 0.0, math.radians(55.0)), "XYZ").to_quaternion()
    pbone_live.rotation_quaternion = q_pose1.slerp(q_pose2, 0.5)
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current + 1)
    v1_diag = float(body.data.shape_keys.key_blocks["Corr_Shoulder.L"].value)
    v2_diag = float(body.data.shape_keys.key_blocks["Corr_Shoulder_Fwd.L"].value)
    pbone_live.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current - 1)
    v1_rest_rt = float(body.data.shape_keys.key_blocks["Corr_Shoulder.L"].value)
    v2_rest_rt = float(body.data.shape_keys.key_blocks["Corr_Shoulder_Fwd.L"].value)
    check(
        "rbf_multiaxis_runtime_evaluates_smoothly",
        v1_diag > 0.15 and v2_diag > 0.15 and v1_rest_rt < 1e-3 and v2_rest_rt < 1e-3,
        {"v1_diag": round(v1_diag, 4), "v2_diag": round(v2_diag, 4),
         "v1_rest": round(v1_rest_rt, 4), "v2_rest": round(v2_rest_rt, 4)},
    )

    # 4c. Regression: staged pose_rbf_corrective without explicit armature param must NOT leak __angelo_copy_
    pbone_live.rotation_quaternion = Euler((0.0, 0.0, math.radians(40.0)), "XYZ").to_quaternion()
    bpy.context.view_layer.update()
    res_rbf_implicit = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [body, arm]),
            "operations": [{
                "kind": "pose_rbf_corrective",
                "target": scene_queries.object_handle(body),
                "parameters": {
                    "bone_name": bone_l,
                    "shape_key_name": "Corr_Shoulder_Imp.L",
                    "kernel": "GAUSSIAN",
                    "radius_deg": 45.0,
                    "mirror_x": False,
                },
            }],
        },
    )
    body = bpy.data.objects["RbfHero"]
    arm = bpy.data.objects["RbfHero_Rig"]
    tbl_imp = json.loads(str(body.data.get(rbf_mod.RBF_POSES_PROP, "[]")))
    imp_entry = next((e for e in tbl_imp if e.get("shape_key") == "Corr_Shoulder_Imp.L"), {})
    check(
        "rbf_staged_implicit_armature_no_copy_name_leak",
        res_rbf_implicit.get("status") == "committed"
        and imp_entry.get("armature") == "RbfHero_Rig"
        and "__angelo_copy_" not in str(imp_entry.get("armature", "")),
        imp_entry,
    )

    # 4d. Regression: saved .blend reload auto-rearms RBF runtime handlers via _on_rbf_load_post
    rbf_blend = OUT / "rbf_reload_test.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(rbf_blend))
    bpy.ops.wm.open_mainfile(filepath=str(rbf_blend))
    window = bpy.context.window
    body = bpy.data.objects["RbfHero"]
    arm = bpy.data.objects["RbfHero_Rig"]
    rearmed = rbf_mod._on_rbf_runtime_update in bpy.app.handlers.depsgraph_update_post
    pbone_re = arm.pose.bones[bone_l]
    pbone_re.rotation_mode = "QUATERNION"
    pbone_re.rotation_quaternion = q_pose1.slerp(q_pose2, 0.5)
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current + 1)
    v1_re = float(body.data.shape_keys.key_blocks["Corr_Shoulder.L"].value)
    v2_re = float(body.data.shape_keys.key_blocks["Corr_Shoulder_Fwd.L"].value)
    check(
        "rbf_reload_blend_rearms_runtime_handler",
        rearmed and v1_re > 0.15 and v2_re > 0.15,
        {"rearmed": rearmed, "v1_re": round(v1_re, 4), "v2_re": round(v2_re, 4)},
    )

    # 5. Staged ref_board_audit PREVIEW isolation (B19 zero-leak) + APPLY + image loader + audit sheet (G6)
    ref_ov.clear_overlay()
    head = bpy.data.objects["HighPolyHead"]
    res_aud_prev = _run_program(
        window,
        {
            "mode": "PREVIEW",
            "write_set": _wset(window, [head]),
            "operations": [{
                "kind": "ref_board_audit",
                "target": scene_queries.object_handle(head),
                "parameters": {"views": ["FRONT", "BACK", "LEFT", "RIGHT", "TOP"], "resolution": 96, "install_overlay": True},
            }],
        },
    )
    check(
        "ref_audit_preview_zero_overlay_leak",
        res_aud_prev.get("status") in {"preview", "preview_ready"}
        and ref_ov._OVERLAY_STATE["active"] is False
        and ref_ov._OVERLAY_STATE["h3d"] is None
        and ref_ov._OVERLAY_STATE["h2d"] is None,
        {"status": res_aud_prev.get("status"), "active": ref_ov._OVERLAY_STATE["active"]},
    )
    # Test commit hook helper install_pending_ref_board_overlay + undo_journal rollback
    from types import SimpleNamespace
    fake_stage = SimpleNamespace(extras={})
    ref_ov.stage_pending_ref_board_overlay(fake_stage, res_aud_prev["operation_results"][0])
    rollback_log = []
    installed_ok = ref_ov.install_pending_ref_board_overlay(fake_stage, bpy.context.scene, rollback_log)
    active_after_hook = ref_ov._OVERLAY_STATE["active"]
    for undo_fn in reversed(rollback_log):
        undo_fn()
    check(
        "ref_audit_commit_hook_and_rollback",
        installed_ok is True and active_after_hook is True and ref_ov._OVERLAY_STATE["active"] is False,
        {"installed_ok": installed_ok, "active_after_hook": active_after_hook},
    )

    # Test load_reference_board_images & export_pre_review_audit_sheet operators (G6)
    img_tmp = bpy.data.images.new("TempRefFront", width=16, height=16)
    img_path = OUT / "ref_front.png"
    img_tmp.filepath_raw = str(img_path)
    img_tmp.file_format = "PNG"
    img_tmp.save()
    bpy.data.images.remove(img_tmp)
    r_img = bpy.ops.angelo.ref_board_load_images(front_path=str(img_path))
    img_rec = extra_ops.last_extra_receipt()
    check(
        "ref_board_load_images_op",
        r_img == {"FINISHED"} and "FRONT" in img_rec.get("loaded_views", ()) and "Angelo_Ref_FRONT" in bpy.data.objects,
        img_rec,
    )

    # 5b. Regression: filepath auto-detects sibling {front,back,left,right,top}.* and arbitrary picked file loads as FRONT
    auto_dir = OUT / "ref_auto_5views"
    auto_dir.mkdir(parents=True, exist_ok=True)
    for vname in ("front", "back", "left", "right", "top"):
        im_v = bpy.data.images.new(f"Tmp_{vname}", width=8, height=8)
        im_v.filepath_raw = str(auto_dir / f"{vname}.png")
        im_v.file_format = "PNG"
        im_v.save()
        bpy.data.images.remove(im_v)
    r_auto = bpy.ops.angelo.ref_board_load_images(filepath=str(auto_dir / "front.png"))
    auto_rec = extra_ops.last_extra_receipt()
    check(
        "ref_board_load_images_filepath_auto_siblings",
        r_auto == {"FINISHED"}
        and set(auto_rec.get("loaded_views", ())) == {"FRONT", "BACK", "LEFT", "RIGHT", "TOP"},
        auto_rec,
    )
    custom_dir = OUT / "ref_custom_pick"
    custom_dir.mkdir(parents=True, exist_ok=True)
    for cname in ("hero_sheet", "back", "left"):
        im_c = bpy.data.images.new(f"TmpC_{cname}", width=8, height=8)
        im_c.filepath_raw = str(custom_dir / f"{cname}.png")
        im_c.file_format = "PNG"
        im_c.save()
        bpy.data.images.remove(im_c)
    r_cust = bpy.ops.angelo.ref_board_load_images(filepath=str(custom_dir / "hero_sheet.png"))
    cust_rec = extra_ops.last_extra_receipt()
    check(
        "ref_board_load_images_custom_filepath_as_front",
        r_cust == {"FINISHED"} and set(cust_rec.get("loaded_views", ())) == {"FRONT", "BACK", "LEFT"},
        cust_rec,
    )

    # 5b2. policy_deny_read refuses denied reference image paths atomically (zero empties/images created)
    from unittest import mock as _mock
    for existing_ref in [o for o in list(bpy.data.objects) if o.name.startswith("Angelo_Ref_")]:
        bpy.data.objects.remove(existing_ref, do_unlink=True)
    for existing_img in list(bpy.data.images):
        if existing_img.users == 0:
            bpy.data.images.remove(existing_img)
    denied_ref_img = OUT / "denied_secret_ref.png"
    im_den = bpy.data.images.new("TmpDeniedRef", width=8, height=8)
    im_den.filepath_raw = str(denied_ref_img)
    im_den.file_format = "PNG"
    im_den.save()
    bpy.data.images.remove(im_den)
    objs_before_deny = len(bpy.data.objects)
    imgs_before_deny = len(bpy.data.images)
    denied_real = os.path.realpath(str(denied_ref_img))
    deny_fn = lambda p, *_a, **_kw: os.path.realpath(str(p)) == denied_real  # noqa: E731
    direct_denied = False
    with _mock.patch.object(policy_deny_read, "denies", side_effect=deny_fn):
        try:
            ref_ov.load_reference_board_images(
                bpy.context.scene,
                {"BACK": str(img_path), "FRONT": str(denied_ref_img)},
            )
        except policy_deny_read.Denied:
            direct_denied = True
    ref_empties_after_direct = [o.name for o in bpy.data.objects if o.name.startswith("Angelo_Ref_")]
    check(
        "ref_board_load_images_deny_read_direct",
        direct_denied and len(bpy.data.objects) == objs_before_deny
        and len(bpy.data.images) == imgs_before_deny and not ref_empties_after_direct,
        {
            "direct_denied": direct_denied,
            "objs": (objs_before_deny, len(bpy.data.objects)),
            "imgs": (imgs_before_deny, len(bpy.data.images)),
            "ref_empties": ref_empties_after_direct,
        },
    )
    op_denied = False
    with _mock.patch.object(policy_deny_read, "denies", side_effect=deny_fn):
        try:
            r_den = bpy.ops.angelo.ref_board_load_images(front_path=str(denied_ref_img))
            op_denied = (r_den == {"CANCELLED"})
        except RuntimeError:
            op_denied = True
    check(
        "ref_board_load_images_deny_read_operator",
        op_denied and len(bpy.data.objects) == objs_before_deny
        and len(bpy.data.images) == imgs_before_deny,
        {"op_denied": op_denied, "objs": len(bpy.data.objects), "imgs": len(bpy.data.images)},
    )

    # 5c. Regression: ANGELO_OT_ref_board_audit_sheet expands '~' BEFORE calling owned_paths.require_writable
    seen_writable = []

    def _deny_tilde(p):
        seen_writable.append(p)
        err = PermissionError("Tilde path blocked")
        err.refusal_code = "READ_ONLY"
        raise err

    bpy.context.view_layer.objects.active = head
    tilde_blocked = False
    with _mock.patch.object(owned_paths, "require_writable", side_effect=_deny_tilde):
        try:
            r_tilde = bpy.ops.angelo.ref_board_audit_sheet(
                object_name=head.name, out_path="~/angelo_blocked_sheet.json", resolution=64,
            )
            tilde_blocked = (r_tilde == {"CANCELLED"})
        except RuntimeError:
            tilde_blocked = True
    expected_home_sheet = os.path.abspath(os.path.expanduser("~/angelo_blocked_sheet.json"))
    check(
        "ref_board_audit_sheet_expands_tilde_before_require_writable",
        tilde_blocked and len(seen_writable) == 1
        and str(seen_writable[0]) == expected_home_sheet and not str(seen_writable[0]).startswith("~"),
        {"blocked": tilde_blocked, "seen": [str(x) for x in seen_writable]},
    )

    sheet_path = OUT / "pre_review_sheet.json"
    bpy.context.view_layer.objects.active = head
    r_sheet = bpy.ops.angelo.ref_board_audit_sheet(object_name=head.name, out_path=str(sheet_path), resolution=96)
    sheet_rec = extra_ops.last_extra_receipt()
    check(
        "ref_board_audit_sheet_op",
        r_sheet == {"FINISHED"} and sheet_path.is_file() and sheet_rec.get("passed") is True
        and sheet_rec.get("silhouette", {}).get("min_iou", 0.0) >= 0.95,
        {"out_path": str(sheet_path), "passed": sheet_rec.get("passed")},
    )

    res_aud_ok = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [head]),
            "operations": [{
                "kind": "ref_board_audit",
                "target": scene_queries.object_handle(head),
                "parameters": {"views": ["FRONT", "BACK", "LEFT", "RIGHT", "TOP"], "resolution": 96},
            }],
        },
    )
    check("staged_ref_audit_committed", res_aud_ok.get("status") == "committed", res_aud_ok.get("error"))
    aud_rec = res_aud_ok["operation_results"][0]
    check("ref_audit_symmetric_head_passes", aud_rec.get("passed") is True and aud_rec.get("min_iou", 0.0) >= 0.95, {"min_iou": aud_rec.get("min_iou")})

    # Deform a copy with a +5 cm cheek bulge and verify ref_board_audit catches it
    bulge_m = head.data.copy()
    for v in bulge_m.vertices:
        if v.co.x > 0.06:
            v.co.x += 0.05
    bulge_m.update()
    bulge = bpy.data.objects.new("BulgeHead", bulge_m)
    bulge.location = head.location.copy()
    bpy.context.scene.collection.objects.link(bulge)
    bpy.context.view_layer.update()
    res_aud_bad = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [bulge, head]),
            "operations": [{
                "kind": "ref_board_audit",
                "target": scene_queries.object_handle(bulge),
                "parameters": {"reference": scene_queries.object_handle(head), "resolution": 96, "iou_min": 0.92},
            }],
        },
    )
    bad_rec = res_aud_bad["operation_results"][0]
    check("ref_audit_detects_bulge_gaps", bad_rec.get("passed") is False and len(bad_rec.get("gaps_out", ())) > 0, {"min_iou": bad_rec.get("min_iou"), "gaps_out": len(bad_rec.get("gaps_out", ()))})

    # 6. Hair layer precision helpers: inverted collider orientation, cumulative clearance, clamped outline, 5-layer solo/explode
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=0.12, location=(0, 0, 2.5))
    collider = bpy.context.active_object
    bm_inv = bmesh.new()
    bm_inv.from_mesh(collider.data)
    bmesh.ops.reverse_faces(bm_inv, faces=bm_inv.faces)
    bm_inv.to_mesh(collider.data)
    bm_inv.free()
    was_flipped = hlayers.orient_collider_normals_outward(collider)
    check("hair_collider_auto_oriented_outward", was_flipped is True)

    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=0.115, location=(0, 0, 2.5))
    hair_l1 = bpy.context.active_object
    hair_l1[hlayers.HAIR_LAYER_PROP] = "UNDER"
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=0.118, location=(0, 0, 2.5))
    hair_l2 = bpy.context.active_object
    hair_l2[hlayers.HAIR_LAYER_PROP] = "OUTER"

    clr1 = hlayers.resolve_multilayer_hair_clearance(hair_l1, [collider], clearance_mm=4.0)
    clr2 = hlayers.resolve_multilayer_hair_clearance(hair_l2, [collider, hair_l1], clearance_mm=4.0)
    check("hair_cumulative_multilayer_clearance", clr1["pushed_verts"] > 0 and clr2["pushed_verts"] > 0, {"l1": clr1, "l2": clr2})

    mod_name = hlayers.install_clamped_hair_outline(hair_l2, thickness_mm=1.2)
    check("hair_clamped_outline_installed", mod_name in hair_l2.modifiers and hair_l2.modifiers[mod_name].thickness_clamp > 0.5)

    hlayers.set_hair_layer_view([hair_l1, hair_l2], mode="SOLO", solo_layer="UNDER")
    check("hair_solo_mode_hides_other_layers", hair_l1.hide_viewport is False and hair_l2.hide_viewport is True)
    hlayers.set_hair_layer_view([hair_l1, hair_l2], mode="EXPLODED", explode_step_m=0.05)
    check("hair_exploded_mode_offsets_layers", abs(hair_l2.delta_location.y) > 0.10)
    hlayers.set_hair_layer_view([hair_l1, hair_l2], mode="NORMAL")
    check("hair_normal_mode_resets_layers", abs(hair_l2.delta_location.y) < 1e-5 and hair_l2.hide_viewport is False)

    # 6b. Test integrated angelo.hair_sculpt_polish operator (orient collider + multi-layer clearance + clamped outline)
    bm_inv2 = bmesh.new()
    bm_inv2.from_mesh(collider.data)
    bmesh.ops.reverse_faces(bm_inv2, faces=bm_inv2.faces)
    bm_inv2.to_mesh(collider.data)
    bm_inv2.free()
    collider.select_set(True)
    hair_l1.select_set(True)
    hair_l2.select_set(True)
    bpy.context.view_layer.objects.active = hair_l2
    bpy.context.view_layer.update()
    r_pol = bpy.ops.angelo.hair_sculpt_polish(
        orient_colliders=True, resolve_clearance=True, clearance_mm=5.0, install_outline=True,
    )
    pol_rec = extra_ops.last_extra_receipt()
    check(
        "hair_sculpt_polish_operator",
        r_pol == {"FINISHED"} and pol_rec.get("hair_layers", 0) >= 2 and pol_rec.get("outlines_installed", 0) >= 2
        and pol_rec.get("colliders_flipped", 0) >= 1,
        pol_rec,
    )

    # 6c. Regression: CharPrecisionCard Live.apply handles polish_hair_layers & load_ref_images WITHOUT active mesh
    for o in bpy.context.scene.objects:
        o.select_set(False)
    bpy.context.view_layer.objects.active = None
    bpy.context.view_layer.update()
    card_live = char_ui.Live(None, None, scope=card_scene.resolve(bpy.context))
    ok_pol_no_mesh, kind_pol, msg_pol, _ = card_live.apply("polish_hair_layers", {}, None)
    bpy.context.scene["angelo_ref_board_paths"] = json.dumps({"FRONT": str(img_path)})
    ok_ref_no_mesh, kind_ref, msg_ref, _ = card_live.apply("load_ref_images", {}, None)
    del bpy.context.scene["angelo_ref_board_paths"]
    check(
        "card_live_polish_and_load_ref_without_active_mesh",
        ok_pol_no_mesh is True and kind_pol == "success"
        and ok_ref_no_mesh is True and kind_ref == "success",
        {"polish": (ok_pol_no_mesh, kind_pol, msg_pol), "ref": (ok_ref_no_mesh, kind_ref, msg_ref)},
    )

    # 7. Linked library target is refused cleanly
    lib_path = OUT / "linked_char_lib.blend"
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=0.4)
    bpy.context.active_object.name = "LinkedHead"
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))

    _clear_scene()
    with bpy.data.libraries.load(str(lib_path), link=True) as (_df, dt):
        dt.objects = ["LinkedHead"]
    linked = dt.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    bpy.context.view_layer.update()
    refused = False
    try:
        r_lnk = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": _wset(bpy.context.window, [linked]),
                "operations": [{
                    "kind": "mesh_smart_extrude",
                    "target": scene_queries.object_handle(linked),
                    "parameters": {"face_indices": [0], "distance": 0.05},
                }],
            },
        )
        refused = r_lnk.get("status") != "committed"
    except Exception:
        refused = True
    check("linked_target_refused", refused)


def main():
    try:
        _run_suite()
        state["success"] = True
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print("ANGELO_CHAR_PRECISION_TEST_OK")
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        traceback.print_exc()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
