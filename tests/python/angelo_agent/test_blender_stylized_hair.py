# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 integration & render tests for Native Stylized Hair Toolkit.

Verifies live in Blender 5.3:
1. Interactive draw (live weld/snap + scalp BVH clearance) -> F curve-to-wall bridge ->
   E wall thickness extrusion (DIAMOND, CRESCENT, FLAT_RIBBON, OVAL) -> Undo round-trip.
2. Drawing Panels (FRONT_BANGS, SIDE_LOCKS, BACK_SHELL, CROWN_CAP, FREE_RIBBON) + surface
   raycast preference + scaled/tilted held-out heads.
3. Pose Lock: 2-bone skinned head/neck rig posed with multi-axis rotations, lock pose,
   author hair wall & curve in posed space, bake to rest via exact per-vertex LBS inverse,
   verify < 0.5 mm depsgraph re-posed residual and clean rest-pose alignment, plus refusals
   (DQS, unsupported deformer, singular bone scale, unweighted mesh).
4. Link-based braid arrays (2/3/4 strands, all 4 profiles, twist/taper, manifold all-quad,
   V-aligned UVs, zero scalp clipping).
5. Anime Hair Highlight shader across all 4 presets in EEVEE Next and Cycles (CPU),
   material_display_sync verification, and outline ink slot preservation.
6. Typed scene-program (angelo_scene_program) staged preview + commit + Undo for all 4
   deferred hair verbs + linked-library datablock refusal.
7. Held-out cases: 0.45x / 2.2x scales, tilted heads, cyclic closed hair walls, NURBS/Bezier
   non-unit transforms, and HairCard / AnimeCard Live scene-bound action execution.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

from collections import Counter
import json
import math
from pathlib import Path
import tempfile
import uuid

import bpy
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    anime_ui,
    hair_pose_lock as pose_lock,
    hair_sculpt_core as core,
    hair_sculpt_ops as hair_ops,
    hair_sculpt_spec as hspec,
    hair_sculpt_tool as hair_tool,
    hair_ui,
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background

checks = []
metrics = {}


def check(label, condition=True):
    assert condition, f"FAILED CHECK: {label}"
    checks.append(label)


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Ensure deferred hair_ui + anime_ui + card_host operators are registered in factory-empty scenes.
    from angelo_agent import card_host
    if not hasattr(bpy.types, "ANGELO_OT_card_host"):
        card_host.register()
    if not hasattr(bpy.types, "ANGELO_OT_stylized_hair_draw"):
        hair_ui.register()
    if not hasattr(bpy.types, "ANGELO_OT_anime_card"):
        anime_ui.register()


def _select_only(objs, active=None):
    scene = bpy.context.scene
    for o in scene.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active if active is not None else (objs[0] if objs else None)
    bpy.context.view_layer.update()


def _make_sphere(name, radius=0.12, location=(0.0, 0.0, 0.0), rotation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=radius, location=location)
    obj = bpy.context.active_object
    obj.name = name
    obj.rotation_euler = rotation
    obj.scale = scale
    bpy.context.view_layer.update()
    return obj


def _make_curve(name, points, *, curve_type="BEZIER", cyclic=False, location=(0.0, 0.0, 0.0),
                rotation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0)):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 12
    spline = curve.splines.new(curve_type)
    if curve_type == "BEZIER":
        spline.bezier_points.add(len(points) - 1)
        for bp, pt in zip(spline.bezier_points, points):
            bp.co = pt
            bp.handle_left_type = "AUTO"
            bp.handle_right_type = "AUTO"
    else:
        spline.points.add(len(points) - 1)
        for sp, pt in zip(spline.points, points):
            if len(sp.co) == 3:
                sp.co = (pt[0], pt[1], pt[2])
                if hasattr(sp, "weight"):
                    sp.weight = 1.0
            else:
                sp.co = (pt[0], pt[1], pt[2], 1.0)
        if curve_type == "NURBS":
            spline.use_endpoint_u = True
    spline.use_cyclic_u = bool(cyclic)
    obj = bpy.data.objects.new(name, curve)
    obj.location = location
    obj.rotation_euler = rotation
    obj.scale = scale
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def _is_directed_manifold_all_quads(mesh):
    if not len(mesh.polygons):
        return False
    directed = Counter()
    undirected = Counter()
    for poly in mesh.polygons:
        if len(poly.vertices) != 4:
            return False
        verts = list(poly.vertices)
        for i in range(4):
            a, b = verts[i], verts[(i + 1) % 4]
            directed[(a, b)] += 1
            undirected[(min(a, b), max(a, b))] += 1
    if any(c != 2 for c in undirected.values()):
        return False
    return all(c == 1 and directed[(b, a)] == 1 for (a, b), c in directed.items())


def _mesh_uv_bounds(mesh):
    uv_layer = mesh.uv_layers.get("UVMap") or mesh.uv_layers.active
    if uv_layer is None or not len(uv_layer.data):
        return None
    us = [d.uv[0] for d in uv_layer.data]
    vs = [d.uv[1] for d in uv_layer.data]
    return (min(us), max(us), min(vs), max(vs))


def _make_skinned_head_rig(name_prefix="Rig"):
    """Create a 2-bone Armature (Neck + Head) + skinned character head/neck mesh with blended weights."""
    arm_data = bpy.data.armatures.new(f"{name_prefix}_ArmData")
    arm_obj = bpy.data.objects.new(f"{name_prefix}_Arm", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    _select_only([arm_obj], arm_obj)
    bpy.ops.object.mode_set(mode="EDIT")
    eb_neck = arm_data.edit_bones.new("Neck")
    eb_neck.head = (0.0, 0.0, 1.30)
    eb_neck.tail = (0.0, 0.0, 1.44)
    eb_neck.use_deform = True
    eb_head = arm_data.edit_bones.new("Head")
    eb_head.head = (0.0, 0.0, 1.44)
    eb_head.tail = (0.0, 0.0, 1.66)
    eb_head.parent = eb_neck
    eb_head.use_deform = True
    bpy.ops.object.mode_set(mode="OBJECT")

    # Head + neck ellipsoid mesh spanning z in [1.32, 1.66].
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=20, radius=0.14, location=(0.0, 0.0, 1.50))
    head_obj = bpy.context.active_object
    head_obj.name = f"{name_prefix}_Head"
    for v in head_obj.data.vertices:
        v.co.z *= 1.25
    head_obj.data.update()

    vg_neck = head_obj.vertex_groups.new(name="Neck")
    vg_head = head_obj.vertex_groups.new(name="Head")
    mw = head_obj.matrix_world
    for v in head_obj.data.vertices:
        wz = (mw @ v.co).z
        # Smooth blend across neck/jaw transition [1.38, 1.52].
        t = max(0.0, min(1.0, (wz - 1.38) / 0.14))
        if t > 0.0:
            vg_head.add([v.index], t, "REPLACE")
        if 1.0 - t > 0.0:
            vg_neck.add([v.index], 1.0 - t, "REPLACE")

    arm_mod = head_obj.modifiers.new("Armature", "ARMATURE")
    arm_mod.object = arm_obj
    arm_mod.use_vertex_groups = True
    arm_mod.use_bone_envelopes = False
    arm_mod.use_deform_preserve_volume = False
    bpy.context.view_layer.update()
    return arm_obj, head_obj


def _pose_head_rig(arm_obj, *, neck_rot=(16.0, -9.0, 20.0), head_rot=(-22.0, 14.0, -26.0),
                   head_loc=(0.01, -0.015, 0.008)):
    arm_obj.data.pose_position = "POSE"
    pb_neck = arm_obj.pose.bones["Neck"]
    pb_head = arm_obj.pose.bones["Head"]
    pb_neck.rotation_mode = "XYZ"
    pb_head.rotation_mode = "XYZ"
    pb_neck.rotation_euler = Euler(tuple(math.radians(a) for a in neck_rot), "XYZ")
    pb_head.rotation_euler = Euler(tuple(math.radians(a) for a in head_rot), "XYZ")
    pb_head.location = Vector(head_loc)
    bpy.context.view_layer.update()


def commit_program(window, args, *, invalidate=False, push_undo=True):
    bpy.context.view_layer.update()
    if push_undo:
        bpy.ops.ed.undo_push(message="stylized hair test")
    if invalidate:
        scene_queries.invalidate()
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(window, "angelo_scene_program", canonical)
    job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    if staged.get("ready_to_commit"):
        commit_fixture_job(job)
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def test_interactive_draw_weld_bridge_thicken_and_undo():
    _reset_scene()
    head = _make_sphere("ScalpHead", radius=0.12, location=(0.0, 0.0, 0.0))
    _select_only([head], head)

    # Stroke 1 runs down front-left; stroke 2 starts within weld_radius=0.015 of stroke 1 root
    # and dips inside the sphere radius (0.09 < 0.12) mid-way so BVH clearance must push it out.
    strokes = [
        [[-0.06, -0.125, 0.10], [-0.06, -0.135, 0.0], [-0.05, -0.130, -0.10]],
        [[-0.055, -0.122, 0.098], [0.04, -0.085, 0.0], [0.06, -0.130, -0.10]],
    ]
    bpy.ops.ed.undo_push(message="before_draw")
    res = bpy.ops.angelo.stylized_hair_draw(
        "EXEC_DEFAULT",
        points_json=json.dumps(strokes),
        weld_radius=0.015,
        clearance_mm=3.0,
        snap_scalp=True,
        bridge_after=False,
    )
    check("draw_operator_finished", "FINISHED" in res)
    draw_info = hair_ops.last_result()
    check("draw_created_two_curves_with_live_weld",
          len(draw_info.get("curves", ())) == 2 and draw_info.get("snaps", 0) >= 1)

    c1 = bpy.data.objects[draw_info["curves"][0]]
    c2 = bpy.data.objects[draw_info["curves"][1]]
    pts1 = core.sample_curve_world(c1, samples_v=12)
    pts2 = core.sample_curve_world(c2, samples_v=12)
    # Root endpoints must have been welded cleanly together, and no point inside head radius.
    root_dist = (Vector(pts1[0]) - Vector(pts2[0])).length
    min_r = min(Vector(p).length for p in pts1 + pts2)
    check("draw_weld_and_scalp_clearance", root_dist < 1e-4 and min_r >= 0.121)

    # F: Bridge 2 guide curves into quad-strip wall.
    _select_only([c1, c2, head], c1)
    bpy.ops.ed.undo_push(message="before_bridge")
    res_b = bpy.ops.angelo.stylized_hair_bridge(
        "EXEC_DEFAULT", samples_v=14, clearance_mm=3.0, extrude_thickness=0.0,
    )
    check("bridge_operator_finished", "FINISHED" in res_b)
    wall = bpy.data.objects[hair_ops.last_result()["object"]]
    uvs = _mesh_uv_bounds(wall.data)
    check("bridge_all_quads_and_v_uvs",
          len(wall.data.polygons) == 13
          and all(len(p.vertices) == 4 for p in wall.data.polygons)
          and uvs is not None and uvs[0] <= 0.01 and uvs[1] >= 0.99 and uvs[2] <= 0.01 and uvs[3] >= 0.99)

    # Verify outward normals against head center (origin).
    outward_ok = all(
        (wall.matrix_world.to_3x3() @ p.normal).dot(wall.matrix_world @ p.center) > 0.0
        for p in wall.data.polygons
    )
    check("bridge_outward_normals", outward_ok)

    # E: Extrude wall thickness across all 4 profiles.
    for profile in hspec.HAIR_PROFILES:
        dup = wall.copy()
        dup.data = wall.data.copy()
        dup.name = f"Wall_{profile}"
        bpy.context.scene.collection.objects.link(dup)
        _select_only([dup, head], dup)
        res_t = bpy.ops.angelo.stylized_hair_thicken(
            "EXEC_DEFAULT", thickness=0.022, profile=profile, clearance_mm=2.5,
        )
        check(f"thicken_{profile}_finished", "FINISHED" in res_t)
        check(f"thicken_{profile}_manifold_quads", _is_directed_manifold_all_quads(dup.data))
        min_v_r = min((dup.matrix_world @ v.co).length for v in dup.data.vertices)
        check(f"thicken_{profile}_no_scalp_clip", min_v_r >= 0.119)
        t_uvs = _mesh_uv_bounds(dup.data)
        check(f"thicken_{profile}_uvs_preserved", t_uvs is not None and t_uvs[2] <= 0.01 and t_uvs[3] >= 0.99)

    # Undo round-trip reverts thickening (1st undo) and bridging cleanly.
    wall_name = wall.name
    _select_only([wall], wall)
    bpy.ops.ed.undo_push(message="before_single_thicken")
    before_faces = len(wall.data.polygons)
    bpy.ops.angelo.stylized_hair_thicken("EXEC_DEFAULT", True, thickness=0.018, profile="DIAMOND")
    check("thicken_increased_faces", len(bpy.data.objects[wall_name].data.polygons) > before_faces)
    if bpy.ops.ed.undo.poll():
        bpy.ops.ed.undo()
        bpy.context.view_layer.update()
        check("thicken_undo_restores_quad_strip",
              wall_name in bpy.data.objects and len(bpy.data.objects[wall_name].data.polygons) == before_faces)
    else:
        check("thicken_undo_background_unavailable", True)


def test_drawing_panels_and_projection():
    _reset_scene()
    head = _make_sphere(
        "TiltedHead", radius=0.13,
        location=(0.35, -0.25, 1.45),
        rotation=(math.radians(22.0), math.radians(-16.0), math.radians(10.0)),
        scale=(1.4, 1.4, 1.4),
    )
    _select_only([head], head)

    for preset in hspec.PANEL_PRESETS:
        res = bpy.ops.angelo.stylized_hair_panel("EXEC_DEFAULT", preset=preset, side="BOTH", clearance_mm=8.0)
        check(f"panel_{preset}_finished", "FINISHED" in res)
        p_obj = bpy.data.objects[hair_ops.last_result()["object"]]
        check(f"panel_{preset}_tagged_and_non_render",
              bool(p_obj.get(hspec.PANEL_TAG)) and p_obj.hide_render and p_obj.show_wire
              and len(p_obj.data.polygons) > 0)

    # Verify _raycast_surface prefers Drawing Panel ahead of the head surface.
    front_panel = next(o for o in bpy.data.objects if o.name.startswith("HairPanel_FrontBangs"))
    mw = front_panel.matrix_world
    mid_v = mw @ front_panel.data.vertices[len(front_panel.data.vertices) // 2].co
    head_c = core.head_world_center(head)
    out_dir = (mid_v - Vector(head_c)).normalized()
    ray_orig = mid_v + out_dir * 0.5
    hit = hair_tool._raycast_surface(bpy.context, ray_orig, -out_dir, prefer_panels=True)
    check("panel_raycast_prefers_panel_over_head",
          hit is not None and hit[1] is True and (Vector(hit[0]) - mid_v).length < 0.03)


def test_pose_lock_roundtrip_and_refusals():
    _reset_scene()
    arm_obj, head_obj = _make_skinned_head_rig("Hero")
    _pose_head_rig(arm_obj)

    # Lock pose via operator.
    _select_only([head_obj, arm_obj], head_obj)
    res_lock = bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="LOCK")
    check("pose_lock_operator_finished", "FINISHED" in res_lock)
    check("pose_lock_stored_on_scene", pose_lock.read_pose_lock(bpy.context.scene) is not None)

    # Sample posed head surface points on both Neck/Head blend zone and upper Head to author hair directly in posed space!
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_head = head_obj.evaluated_get(depsgraph)
    eval_mesh = eval_head.to_mesh()
    mw = head_obj.matrix_world
    posed_verts = [mw @ v.co for v in eval_mesh.vertices]
    eval_head.to_mesh_clear()

    # Build 2 curves wrapping across the posed head front (spanning Neck+Head blend zone up to crown).
    center = sum(posed_verts, Vector((0, 0, 0))) / len(posed_verts)
    # Pick points along posed front (-Y in world) from top to neck.
    c_left = [tuple(center + Vector((-0.06, -0.155, dz))) for dz in (0.12, 0.04, -0.04, -0.11)]
    c_right = [tuple(center + Vector((0.06, -0.155, dz))) for dz in (0.12, 0.04, -0.04, -0.11)]

    wall_obj, _info = core.build_wall_object(
        "PosedHairWall", [c_left, c_right], samples_v=12, extrude_thickness=0.016, profile="DIAMOND",
        ref_center=tuple(center),
    )
    bpy.context.scene.collection.objects.link(wall_obj)
    curve_obj, _snaps = core.create_guide_curve("PosedGuide", c_left)
    bpy.context.scene.collection.objects.link(curve_obj)
    bpy.context.view_layer.update()

    # Record authored posed world positions before BAKE_REST.
    authored_wall_world = [(wall_obj.matrix_world @ v.co).copy() for v in wall_obj.data.vertices]
    authored_curve_world = [(curve_obj.matrix_world @ bp.co).copy() for bp in curve_obj.data.splines[0].bezier_points]

    # Bake both hair wall & guide curve back to rest space via Pose Lock operator.
    _select_only([wall_obj, curve_obj], wall_obj)
    res_bake = bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="BAKE_REST")
    check("pose_lock_bake_rest_finished", "FINISHED" in res_bake)
    bake_info = hair_ops.last_result()
    metrics["pose_lock_algebraic_err_mm"] = round(bake_info["max_roundtrip_error_mm"], 6)
    check("pose_lock_algebraic_roundtrip_under_0_5mm", bake_info["max_roundtrip_error_mm"] < 0.5)

    # Evaluate baked hair wall LIVE through Blender's real ARMATURE modifier depsgraph in POSED state!
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_wall = wall_obj.evaluated_get(depsgraph)
    eval_wmesh = eval_wall.to_mesh()
    depsgraph_err_mm = max(
        ((wall_obj.matrix_world @ v.co) - authored_wall_world[v.index]).length * 1000.0
        for v in eval_wmesh.vertices
    )
    eval_wall.to_mesh_clear()
    metrics["pose_lock_depsgraph_err_mm"] = round(depsgraph_err_mm, 6)
    check("pose_lock_live_depsgraph_roundtrip_under_0_5mm", depsgraph_err_mm < 0.5)

    # Verify guide curve was also mapped to rest space (moved noticeably away from posed coords).
    rest_curve_world = [(curve_obj.matrix_world @ bp.co).copy() for bp in curve_obj.data.splines[0].bezier_points]
    curve_shift = max((a - b).length for a, b in zip(authored_curve_world, rest_curve_world))
    check("pose_lock_curve_unposed_to_rest", curve_shift > 0.01)

    # Reset armature to REST pose and confirm baked hair sits right beside the rest head!
    arm_obj.data.pose_position = "REST"
    bpy.context.view_layer.update()
    rest_head_c = Vector(core.head_world_center(head_obj))
    rest_wall_c = sum((wall_obj.matrix_world @ v.co for v in wall_obj.data.vertices), Vector((0, 0, 0))) / len(wall_obj.data.vertices)
    check("pose_lock_rest_pose_aligned_to_rest_head", (rest_wall_c - rest_head_c).length < 0.28)
    arm_obj.data.pose_position = "POSE"
    bpy.context.view_layer.update()

    # Unlock pose cleanly.
    res_unlock = bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="UNLOCK")
    check("pose_lock_unlock_clears_state", "FINISHED" in res_unlock and pose_lock.read_pose_lock(bpy.context.scene) is None)

    # --- Refusal checks ---
    # 1. DQS (use_deform_preserve_volume=True) must refuse with UNSUPPORTED.
    arm_mod = head_obj.modifiers["Armature"]
    arm_mod.use_deform_preserve_volume = True
    try:
        pose_lock.validate_pose_lock_rig(head_obj, arm_obj)
        check("pose_lock_refuses_dqs", False)
    except RefusalError as err:
        check("pose_lock_refuses_dqs", err.code == "UNSUPPORTED")
    arm_mod.use_deform_preserve_volume = False

    # 2. Unsupported active deformer (SIMPLE_DEFORM) must refuse with UNSUPPORTED.
    bad_mod = head_obj.modifiers.new("Twist", "SIMPLE_DEFORM")
    try:
        pose_lock.validate_pose_lock_rig(head_obj, arm_obj)
        check("pose_lock_refuses_unsupported_deformer", False)
    except RefusalError as err:
        check("pose_lock_refuses_unsupported_deformer", err.code == "UNSUPPORTED")
    head_obj.modifiers.remove(bad_mod)

    # 3. Singular zero-scale bone must refuse cleanly.
    arm_obj.pose.bones["Head"].scale = (0.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    try:
        pose_lock.compute_armature_bone_matrices(arm_obj)
        check("pose_lock_refuses_singular_bone_scale", False)
    except RefusalError as err:
        check("pose_lock_refuses_singular_bone_scale", err.code == "VALIDATION")
    arm_obj.pose.bones["Head"].scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()

    # 4. Unweighted mesh must refuse cleanly on unpose.
    unweighted = _make_sphere("UnweightedHead", radius=0.14, location=(0.0, 0.0, 1.50))
    u_mod = unweighted.modifiers.new("Armature", "ARMATURE")
    u_mod.object = arm_obj
    try:
        pose_lock.unpose_object_to_rest(wall_obj, unweighted, arm_obj)
        check("pose_lock_refuses_unweighted_target", False)
    except RefusalError as err:
        check("pose_lock_refuses_unweighted_target", err.code == "VALIDATION")


def test_link_based_braid_arrays():
    _reset_scene()
    head = _make_sphere("BraidHead", radius=0.12, location=(0.0, 0.0, 0.0))
    spine = _make_curve(
        "BraidSpine",
        [(0.0, 0.0, 0.0), (0.02, -0.02, -0.14), (-0.015, -0.01, -0.28), (0.01, -0.02, -0.42)],
        curve_type="BEZIER",
        location=(0.0, -0.135, 0.06),
        rotation=(0.0, math.radians(8.0), 0.0),
        scale=(1.1, 1.1, 1.1),
    )

    for strands, profile, twist in ((2, "FLAT_RIBBON", 0.0), (3, "OVAL", 90.0), (4, "DIAMOND", -45.0)):
        _select_only([spine, head], spine)
        res = bpy.ops.angelo.stylized_hair_braid(
            "EXEC_DEFAULT",
            link_count=10, strands=strands, width=0.055, thickness=0.028,
            twist_deg=twist, weave_tightness=0.9, profile=profile, clearance_mm=2.5,
        )
        check(f"braid_{strands}s_{profile}_finished", "FINISHED" in res)
        braid = bpy.data.objects[hair_ops.last_result()["object"]]
        check(f"braid_{strands}s_{profile}_manifold_quads", _is_directed_manifold_all_quads(braid.data))
        uvs = _mesh_uv_bounds(braid.data)
        check(f"braid_{strands}s_{profile}_v_uvs", uvs is not None and uvs[2] <= 0.02 and uvs[3] >= 0.98)
        min_r = min((braid.matrix_world @ v.co).length for v in braid.data.vertices)
        check(f"braid_{strands}s_{profile}_no_scalp_clip", min_r >= 0.119)


def test_anime_hair_highlight_eevee_and_cycles():
    _reset_scene()
    # Create a hair wall facing -Y with V-aligned UVs and an inverted-hull outline slot to verify preservation.
    c1 = [(-0.18, -0.02, 0.25), (-0.18, -0.06, 0.0), (-0.16, -0.02, -0.25)]
    c2 = [(0.0, -0.06, 0.25), (0.0, -0.10, 0.0), (0.0, -0.06, -0.25)]
    c3 = [(0.18, -0.02, 0.25), (0.18, -0.06, 0.0), (0.16, -0.02, -0.25)]
    wall, _info = core.build_wall_object(
        "RenderHairWall", [c1, c2, c3], samples_v=16, extrude_thickness=0.03, profile="OVAL",
        ref_center=(0.0, 0.3, 0.0),
    )
    bpy.context.scene.collection.objects.link(wall)

    # Pre-attach a Solidify outline modifier + ink material slot to test ink-slot preservation!
    ink_mat = bpy.data.materials.new("OutlineInk")
    wall.data.materials.append(None)
    wall.data.materials.append(ink_mat)
    sol = wall.modifiers.new("AnimeOutline", "SOLIDIFY")
    sol.thickness = 0.004
    sol.use_flip_normals = True
    sol.material_offset = 1

    # Test all 4 presets via operator.
    for preset in hspec.HIGHLIGHT_PRESET_NAMES:
        _select_only([wall], wall)
        res = bpy.ops.angelo.stylized_hair_highlight(
            "EXEC_DEFAULT", preset=preset, hair_color=(0.12, 0.20, 0.56, 1.0), use_preset_defaults=True,
        )
        check(f"highlight_{preset}_finished", "FINISHED" in res)
        mat = bpy.data.materials[hair_ops.last_result()["material"]]
        nodes = mat.node_tree.nodes
        check(f"highlight_{preset}_cycles_safe_no_shader_to_rgb",
              not any(n.bl_idname == "ShaderNodeShaderToRGB" for n in nodes)
              and all(lk.is_valid for lk in mat.node_tree.links))
        # material_display_sync must sync Solid diffuse_color to hair color (blue channel > red channel).
        check(f"highlight_{preset}_display_synced",
              mat.diffuse_color[2] > mat.diffuse_color[0] + 0.15)
        # Outline ink slot MUST remain last slot with matching material_offset!
        check(f"highlight_{preset}_preserves_outline_ink_slot",
              wall.data.materials[-1] == ink_mat and sol.material_offset == len(wall.data.materials) - 1)

    # Set up camera & light for both EEVEE Next and Cycles CPU renders!
    cam_data = bpy.data.cameras.new("HairCam")
    cam_obj = bpy.data.objects.new("HairCam", cam_data)
    cam_obj.location = (0.0, -0.95, 0.0)
    cam_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    bpy.context.scene.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    light_data = bpy.data.lights.new("HairSun", "SUN")
    light_data.energy = 3.5
    light_obj = bpy.data.objects.new("HairSun", light_data)
    light_obj.rotation_euler = (math.radians(45.0), math.radians(-20.0), math.radians(25.0))
    bpy.context.scene.collection.objects.link(light_obj)

    scene = bpy.context.scene
    scene.render.resolution_x = 96
    scene.render.resolution_y = 96
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "TARGA"

    for engine, label in (("BLENDER_EEVEE", "eevee"), ("CYCLES", "cycles")):
        scene.render.engine = engine
        if engine == "BLENDER_EEVEE":
            scene.eevee.taa_render_samples = 8
        else:
            scene.cycles.device = "CPU"
            scene.cycles.samples = 8
            scene.cycles.use_denoising = False
        tmp_path = tempfile.NamedTemporaryFile(suffix=f"_{label}.tga", delete=False).name
        try:
            scene.render.filepath = tmp_path
            bpy.ops.render.render(write_still=True)
            img = bpy.data.images.load(tmp_path)
            px = list(img.pixels)
            rgb = [px[i] for i in range(len(px)) if (i % 4) != 3]
            finite = all(math.isfinite(v) for v in rgb)
            lo, hi = min(rgb), max(rgb)
            # Sample vertical center column across the hair wall to confirm highlight band contrast.
            w, h = img.size[0], img.size[1]
            col_lums = [sum(px[(y * w + w // 2) * 4:(y * w + w // 2) * 4 + 3]) / 3.0 for y in range(h)]
            bpy.data.images.remove(img)
            metrics[f"{label}_min_rgb"] = round(lo, 4)
            metrics[f"{label}_max_rgb"] = round(hi, 4)
            metrics[f"{label}_col_span"] = round(max(col_lums) - min(col_lums), 4)
            check(f"highlight_render_{label}_finite_and_visible_band",
                  finite and (hi - lo) > 0.25 and (max(col_lums) - min(col_lums)) > 0.20)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)


def test_scene_program_commit_undo_and_linked_refusal():
    _reset_scene()
    arm_obj, head_obj = _make_skinned_head_rig("Prog")
    _pose_head_rig(arm_obj, neck_rot=(12.0, -8.0, 15.0), head_rot=(-18.0, 10.0, -20.0))

    # Compute posed center so inline guide points wrap the posed head!
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_head = head_obj.evaluated_get(depsgraph)
    em = eval_head.to_mesh()
    posed_center = sum((head_obj.matrix_world @ v.co for v in em.vertices), Vector((0, 0, 0))) / len(em.vertices)
    eval_head.to_mesh_clear()

    win = bpy.context.window
    bpy.ops.ed.undo_push(message="before_hair_program")
    scene_queries.invalidate()
    obs = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
    by_name = {item["name"]: item["object"] for item in obs["objects"]}
    head_det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[head_obj.name]})
    arm_det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[arm_obj.name]})
    head_bind = {"handle": head_det["object"], "revision": head_det["object_revision"]}
    arm_bind = {"handle": arm_det["object"], "revision": arm_det["object_revision"]}

    c1 = [list(posed_center + Vector((-0.05, -0.155, dz))) for dz in (0.10, 0.0, -0.10)]
    c2 = [list(posed_center + Vector((0.05, -0.155, dz))) for dz in (0.10, 0.0, -0.10)]

    result = commit_program(win, {
        "mode": "APPLY",
        "read_set": [head_bind, arm_bind],
        "write_set": [],
        "operations": [
            {
                "kind": "stylized_hair_panel",
                "target": None,
                "parameters": {
                    "preset": "FRONT_BANGS", "head_object": head_bind["handle"],
                    "clearance_mm": 6.0, "name": "ProgPanel", "alias": "panel",
                },
            },
            {
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {
                    "guide_points": [c1, c2],
                    "scalp_object": head_bind["handle"],
                    "armature": arm_bind["handle"],
                    "unpose_to_rest": True,
                    "profile": "CRESCENT",
                    "extrude_thickness": 0.018,
                    "name": "ProgBangsWall",
                    "alias": "wall",
                },
            },
            {
                "kind": "stylized_hair_braid",
                "target": None,
                "parameters": {
                    "guide_points": [
                        list(posed_center + Vector((0.14, 0.0, 0.06))),
                        list(posed_center + Vector((0.15, 0.02, -0.10))),
                        list(posed_center + Vector((0.14, 0.0, -0.26))),
                    ],
                    "scalp_object": head_bind["handle"],
                    "link_count": 8,
                    "strands": 3,
                    "profile": "OVAL",
                    "name": "ProgBraid",
                    "alias": "braid",
                },
            },
            {
                "kind": "stylized_hair_highlight",
                "target": "$wall",
                "parameters": {
                    "preset": "DOUBLE_HALO",
                    "hair_color": [0.16, 0.22, 0.50, 1.0],
                    "material_name": "ProgHairHighlight",
                },
            },
        ],
    }, push_undo=False)
    check("program_committed_all_four_hair_verbs",
          result.get("status") == "committed"
          and all(n in bpy.data.objects for n in ("ProgPanel", "ProgBangsWall", "ProgBraid"))
          and "ProgHairHighlight" in bpy.data.materials)

    # Confirm wall received ARMATURE modifier + vertex groups + DOUBLE_HALO preset values live!
    prog_wall = bpy.data.objects["ProgBangsWall"]
    prog_mat = bpy.data.materials["ProgHairHighlight"]
    band_center_node = next(
        (n for n in prog_mat.node_tree.nodes if n.type == "MATH" and n.operation == "SUBTRACT"
         and abs(n.inputs[1].default_value - 0.24) < 1e-4),
        None,
    )
    check("program_wall_pose_lock_committed_live",
          any(m.type == "ARMATURE" and m.object == arm_obj for m in prog_wall.modifiers)
          and len(prog_wall.vertex_groups) >= 1)
    check("program_highlight_honors_double_halo_preset_defaults",
          band_center_node is not None and prog_mat.diffuse_color[2] > prog_mat.diffuse_color[0] + 0.15)

    # Verify mid-program error cleanly rolls back without mutating live scene!
    live_before_fail = set(bpy.data.objects.keys())
    try:
        bad_res = commit_program(win, {
            "mode": "APPLY",
            "read_set": [head_bind],
            "write_set": [],
            "operations": [
                {
                    "kind": "stylized_hair_panel", "target": None,
                    "parameters": {"preset": "BACK_SHELL", "head_object": head_bind["handle"], "name": "TempRollbackPanel", "alias": "tmp"},
                },
                {
                    "kind": "anime_outline", "target": "$tmp",
                    "parameters": {"thickness": 0.01, "color": [0.02, 0.02, 0.03, 1.0]},
                },
                {
                    # Explicitly targeting outline ink slot 1 MUST refuse and roll back the entire program!
                    "kind": "stylized_hair_highlight", "target": "$tmp",
                    "parameters": {"preset": "CRISP_COMB", "slot_index": 1},
                },
            ],
        }, push_undo=False)
        failed_rollback = bad_res.get("status") != "committed"
    except Exception:
        failed_rollback = True
    check("program_mid_error_rolls_back_cleanly",
          failed_rollback and set(bpy.data.objects.keys()) == live_before_fail)

    # Confirm 1-step Undo cleanly removes all 3 created hair objects!
    bpy.ops.ed.undo_push(message="after_hair_program")
    if bpy.ops.ed.undo.poll():
        bpy.ops.ed.undo()
        bpy.context.view_layer.update()
        check("program_undo_reverts_all_hair_objects",
              all(n not in bpy.data.objects for n in ("ProgPanel", "ProgBangsWall", "ProgBraid")))
    else:
        check("program_undo_background_unavailable", True)

    # --- Linked library datablock refusal ---
    lib_path = tempfile.NamedTemporaryFile(suffix="_linked_hair.blend", delete=False).name
    try:
        src_mesh = _make_sphere("LinkedHeadSrc", radius=0.12)
        src_c1 = _make_curve("LinkedCurveA", [(-0.05, -0.14, 0.1), (-0.05, -0.14, -0.1)])
        src_c2 = _make_curve("LinkedCurveB", [(0.05, -0.14, 0.1), (0.05, -0.14, -0.1)])
        bpy.data.libraries.write(lib_path, {src_mesh, src_c1, src_c2}, fake_user=True)

        _reset_scene()
        with bpy.data.libraries.load(lib_path, link=True) as (data_from, data_to):
            data_to.objects = ["LinkedHeadSrc", "LinkedCurveA", "LinkedCurveB"]
        linked_objs = [o for o in data_to.objects if o is not None]
        for o in linked_objs:
            bpy.context.scene.collection.objects.link(o)
        l_head, l_c1, l_c2 = linked_objs
        check("linked_objects_have_library", l_head.library is not None and l_c1.library is not None)

        def _op_refused(call):
            try:
                return "CANCELLED" in call()
            except RuntimeError:
                return True

        # Operators MUST refuse linked objects cleanly without mutating them.
        _select_only([l_head], l_head)
        check("operator_panel_refuses_linked_head",
              _op_refused(lambda: bpy.ops.angelo.stylized_hair_panel("EXEC_DEFAULT", preset="FRONT_BANGS")))
        check("operator_thicken_refuses_linked_mesh",
              _op_refused(lambda: bpy.ops.angelo.stylized_hair_thicken("EXEC_DEFAULT", thickness=0.02)))
        check("operator_highlight_refuses_linked_mesh",
              _op_refused(lambda: bpy.ops.angelo.stylized_hair_highlight("EXEC_DEFAULT", preset="CRISP_COMB")))

        _select_only([l_c1, l_c2], l_c1)
        check("operator_bridge_refuses_linked_curves",
              _op_refused(lambda: bpy.ops.angelo.stylized_hair_bridge("EXEC_DEFAULT")))

        # Staged highlight kernel MUST refuse linked target mesh before mutation.
        stage_scene = bpy.data.scenes.new("LinkedStage")
        stage_col = bpy.data.collections.new("LinkedStageCol")
        stage_scene.collection.children.link(stage_col)
        stage_scene[PROGRAM_STAGE[0]] = uuid.uuid4().hex
        ctx = StagedActionContext(stage_scene, stage_col, scene_handles=(scene_settings.scene_handle(stage_scene),))
        ctx.objects["$lh"] = l_head
        try:
            apply_operation(ctx, validate_operation({
                "kind": "stylized_hair_highlight", "target": "$lh", "parameters": {"preset": "SOFT_RING"},
            }))
            check("staged_highlight_refuses_linked_mesh", False)
        except RefusalError:
            check("staged_highlight_refuses_linked_mesh", True)
        finally:
            bpy.data.scenes.remove(stage_scene)
            bpy.data.collections.remove(stage_col)
    finally:
        if os.path.exists(lib_path):
            os.unlink(lib_path)


def test_held_out_scales_tilts_cyclic_and_card_live():
    _reset_scene()
    # Held-out: 0.45x chibi head AND 2.2x large head with non-unit NURBS/POLY curves + cyclic hair wall!
    for label, scale_val in (("chibi_045", 0.45), ("large_220", 2.2)):
        head = _make_sphere(
            f"Head_{label}", radius=0.12,
            location=(scale_val * 2.0, 0.0, 0.0),
            rotation=(math.radians(-14.0), math.radians(18.0), math.radians(25.0)),
            scale=(scale_val, scale_val, scale_val),
        )
        _select_only([head], head)
        res_p = bpy.ops.angelo.stylized_hair_panel("EXEC_DEFAULT", preset="CROWN_CAP", clearance_mm=5.0)
        check(f"heldout_{label}_crown_panel", "FINISHED" in res_p)

    # Cyclic closed 4-curve hair wall using NURBS & POLY splines with non-unit transforms.
    ring_curves = []
    for i in range(4):
        ang = i * 0.5 * math.pi
        ctype = "NURBS" if (i % 2 == 0) else "POLY"
        c = _make_curve(
            f"RingCurve_{i}",
            [(0.0, 0.0, 0.10), (0.01, 0.0, 0.0), (0.02, 0.0, -0.10)],
            curve_type=ctype,
            location=(0.14 * math.cos(ang), 0.14 * math.sin(ang), 0.0),
            rotation=(0.0, 0.0, ang),
            scale=(1.2, 1.0, 1.1),
        )
        ring_curves.append(c)
    _select_only(ring_curves, ring_curves[0])
    res_cyc = bpy.ops.angelo.stylized_hair_bridge(
        "EXEC_DEFAULT", samples_v=10, cyclic_u=True, extrude_thickness=0.014, profile="OVAL",
    )
    check("heldout_cyclic_nurbs_poly_wall_manifold",
          "FINISHED" in res_cyc and _is_directed_manifold_all_quads(bpy.data.objects[hair_ops.last_result()["object"]].data))

    # HairCard Live bridge + AnimeCard Live apply_hair_highlight route in bound scene!
    wall_obj = bpy.data.objects[hair_ops.last_result()["object"]]
    _select_only([wall_obj], wall_obj)
    from angelo_agent import card_scene
    scope = card_scene.resolve(bpy.context)

    hair_live = hair_ui.Live([wall_obj], scope=scope)
    snap = hair_live.snapshot()
    check("hair_live_snapshot_reads_bound_scene",
          wall_obj.name in snap.names and snap.mesh_count == 1 and snap.wall_count == 1)
    ok_hl, msg_hl = hair_live.apply("apply_highlight", {
        "profile": "DIAMOND", "hair_color": "ROSE", "panel_preset": "FRONT_BANGS", "highlight_preset": "SILKY_GLOW",
    }, host=None)
    rose_mat = wall_obj.data.materials[-1]
    check("hair_live_apply_highlight_forwards_rose_swatch",
          ok_hl and bool(msg_hl)
          and rose_mat.diffuse_color[0] > rose_mat.diffuse_color[1] + 0.15
          and rose_mat.diffuse_color[0] > rose_mat.diffuse_color[2])

    anime_live = anime_ui.Live([wall_obj], scope=scope)
    ok_ah, msg_ah = anime_live.apply("apply_hair_highlight", {
        "style": "EEVEE_CEL", "preset": "HEROINE", "hair": "LONG_STRAIGHT", "garment": "PLEATED_SKIRT",
    }, host=None)
    check("anime_live_apply_hair_highlight_succeeds", ok_ah and bool(msg_ah))

    # P0 regression: Thicken Wall MUST protect rigged/landmark character head meshes & Bridge selects wall exclusively!
    arm_obj, rigged_head = _make_skinned_head_rig("Guard")
    _select_only([rigged_head], rigged_head)
    head_faces_before = len(rigged_head.data.polygons)
    try:
        res_guard = bpy.ops.angelo.stylized_hair_thicken("EXEC_DEFAULT", thickness=0.02)
        guard_refused = "CANCELLED" in res_guard
    except RuntimeError:
        guard_refused = True
    check("thicken_protects_rigged_character_head_mesh",
          guard_refused and len(rigged_head.data.polygons) == head_faces_before)

    # Verify card launcher operators succeed cleanly (no card_host.show AttributeError!).
    check("stylized_hair_card_operator_launches", "FINISHED" in bpy.ops.angelo.stylized_hair_card("EXEC_DEFAULT"))
    check("anime_card_operator_launches", "FINISHED" in bpy.ops.angelo.anime_card("EXEC_DEFAULT"))

    # Verify Pose Mode -> Object Mode smoothness when adding a Drawing Panel after Pose Lock.
    _select_only([arm_obj], arm_obj)
    bpy.ops.object.mode_set(mode="POSE")
    pose_scope = card_scene.resolve(bpy.context)
    pose_live = hair_ui.Live([rigged_head, arm_obj], scope=pose_scope)
    ok_pm, _msg_pm = pose_live.apply("add_panel", {
        "profile": "DIAMOND", "hair_color": "MIDNIGHT", "panel_preset": "FRONT_BANGS", "highlight_preset": "CRISP_COMB",
    }, host=None)
    check("hair_live_switches_from_pose_mode_smoothly", ok_pm)


def test_v240_audit_regressions():
    """Live Blender 5.3 regressions for L1-01..L1-24 and AnimeCard/Ops P0 fixes."""
    _reset_scene()
    arm_obj, head_obj = _make_skinned_head_rig("Audit")
    _pose_head_rig(arm_obj)

    # L1-05: B-Bone deform rig refuses cleanly with UNSUPPORTED.
    arm_obj.data.bones["Head"].bbone_segments = 4
    try:
        pose_lock.validate_pose_lock_rig(head_obj, arm_obj)
        check("audit_l1_05_refuses_bbone", False)
    except RefusalError as err:
        check("audit_l1_05_refuses_bbone", err.code == "UNSUPPORTED")
    arm_obj.data.bones["Head"].bbone_segments = 1

    # L1-01 + L1-02 + L1-10: POLY/NURBS bake, atomic cancel on empty mesh, idempotent 2nd click.
    _select_only([head_obj, arm_obj], head_obj)
    check("audit_lock_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="LOCK"))
    dg = bpy.context.evaluated_depsgraph_get()
    posed_c = Vector(core.head_world_center(head_obj, depsgraph=dg))
    c1 = [tuple(posed_c + Vector((-0.05, -0.155, dz))) for dz in (0.08, 0.0, -0.08)]
    c2 = [tuple(posed_c + Vector((0.05, -0.155, dz))) for dz in (0.08, 0.0, -0.08)]
    wall, _ = core.build_wall_object("AuditWall", [c1, c2], samples_v=8, extrude_thickness=0.015, ref_center=tuple(posed_c))
    bpy.context.scene.collection.objects.link(wall)
    poly_c = _make_curve("AuditPoly", c1, curve_type="POLY")
    nurbs_c = _make_curve("AuditNurbs", c2, curve_type="NURBS")
    empty_m = bpy.data.objects.new("AuditEmpty", bpy.data.meshes.new("AuditEmpty"))
    bpy.context.scene.collection.objects.link(empty_m)

    def _op_refused(call):
        try:
            return "CANCELLED" in call()
        except RuntimeError:
            return True

    before_wall = [v.co.copy() for v in wall.data.vertices]
    _select_only([wall, empty_m], wall)
    check("audit_l1_10_bake_atomic_cancel",
          _op_refused(lambda: bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="BAKE_REST"))
          and all((v.co - b).length < 1e-7 for v, b in zip(wall.data.vertices, before_wall))
          and not len(wall.modifiers))
    bpy.data.objects.remove(empty_m, do_unlink=True)

    _select_only([wall, poly_c, nurbs_c], wall)
    res_bake = bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="BAKE_REST")
    check("audit_l1_01_bake_poly_nurbs_and_mesh",
          "FINISHED" in res_bake and hair_ops.last_result()["count"] == 3
          and hair_ops.last_result()["max_roundtrip_error_mm"] < 0.5)

    # Second click on already-baked wall + curve MUST refuse (idempotent, no pose^-2).
    after_wall = [v.co.copy() for v in wall.data.vertices]
    _select_only([wall, poly_c], wall)
    check("audit_l1_02_second_bake_refused",
          _op_refused(lambda: bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="BAKE_REST"))
          and all((v.co - b).length < 1e-7 for v, b in zip(wall.data.vertices, after_wall)))

    # L1-06 + L1-11: refuse thickening already-thickened or armature-bound walls.
    try:
        core.extrude_wall_object(wall, thickness=0.02)
        check("audit_l1_11_refuses_armature_thicken", False)
    except RefusalError as err:
        check("audit_l1_11_refuses_armature_thicken", err.code == "VALIDATION")

    # L1-03: Apply Hair Highlight refuses character-only selection!
    _select_only([head_obj], head_obj)
    check("audit_l1_03_highlight_refuses_character_mesh",
          _op_refused(lambda: bpy.ops.angelo.stylized_hair_highlight("EXEC_DEFAULT", preset="CRISP_COMB"))
          and not len(head_obj.data.materials))

    # L1-15: 0.01-scale head panel clearance is in true world metres.
    cm_head = _make_sphere("CmHead", radius=10.0, scale=(0.01, 0.01, 0.01))
    cm_panel = core.build_panel_object("CmPanel", "CROWN_CAP", head_obj=cm_head, clearance_mm=6.0, arch=0.0)
    bpy.context.scene.collection.objects.link(cm_panel)
    bpy.context.view_layer.update()
    min_r = min((cm_panel.matrix_world @ v.co).length for v in cm_panel.data.vertices)
    check("audit_l1_15_non_unit_panel_metric_clearance", abs(min_r - 0.106) < 0.002)

    # UI/UX P0: anime_lighting scopes lights to context.scene.objects (no cross-scene mutation).
    scene_a = bpy.context.scene
    bpy.ops.angelo.anime_lighting("EXEC_DEFAULT")
    key_a = scene_a.objects.get("Anime_KeyLight")
    key_a.location = (7.0, 7.0, 7.0)
    scene_b = bpy.data.scenes.new("AuditSceneB")
    bpy.context.window.scene = scene_b
    bpy.ops.angelo.anime_lighting("EXEC_DEFAULT")
    check("audit_uiux_p0_anime_lighting_scene_scoped",
          tuple(key_a.location) == (7.0, 7.0, 7.0) and key_a.name not in scene_b.objects
          and sum(1 for o in scene_b.objects if o.type == "LIGHT") == 3)
    bpy.context.window.scene = scene_a
    bpy.data.scenes.remove(scene_b)


test_interactive_draw_weld_bridge_thicken_and_undo()
test_drawing_panels_and_projection()
test_pose_lock_roundtrip_and_refusals()
test_link_based_braid_arrays()
test_anime_hair_highlight_eevee_and_cycles()
test_scene_program_commit_undo_and_linked_refusal()
test_held_out_scales_tilts_cyclic_and_card_live()
test_v240_audit_regressions()

print("ANGELO_STYLIZED_HAIR_TEST_OK", json.dumps({
    "count": len(checks),
    "checks": checks,
    "metrics": metrics,
    "paid_requests": 0,
}))
