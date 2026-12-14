# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 integration tests for Angelo 2.4.0 Stylized Hair upgrades.

Verifies general-class geometry, collision, outline, framing, and shader fixes end-to-end
through `angelo_scene_program` live in Blender 5.3:
1. Outward-safe BVH on inverted-normal colliders (det > 0, reversed winding) pushes hair outside.
2. Multi-mesh collision_objects + root_exempt_v + rigid_ring_clearance prevent ear clipping & root spikes.
3. Tip-safe anime_outline disables even_offset automatically on stylized hair walls (zero tip spikes)
   and preserves use_even_offset=True with thickness_clamp=1.0 on non-hair meshes.
4. Cranium-only estimate_head_frame trims narrow neck+collar columns on standalone heads without
   disturbing pure spheres/ellipsoids, and LAYER_SHELL panels stack concentrically.
5. Single-spine locks, cyclic close_top_pole, crown_normal_mix custom normals, and HEAD_DOME +
   strand_crevice_strength highlight materials preserve outline ink slots and compile cleanly.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    hair_sculpt_core as core,
    hair_sculpt_spec as hspec,
    hair_ui,
    native_programs,
    scene_queries,
    tool_specs,
)

assert "--factory-startup" in sys.argv and bpy.app.background

checks = []
metrics = {}


def check(label, condition=True):
    assert condition, f"FAILED CHECK: {label}"
    checks.append(label)


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.types, "ANGELO_OT_stylized_hair_draw"):
        hair_ui.register()


def _bind(win, names):
    scene_queries.invalidate()
    obs = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
    by_name = {item["name"]: item["object"] for item in obs["objects"]}
    out = {}
    for nm in names:
        det = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[nm]})
        out[nm] = {"handle": det["object"], "revision": det["object_revision"]}
    return out


def _commit_program(win, args):
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="hair upgrades test")
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(win, "angelo_scene_program", canonical)
    job = native_programs.begin(win, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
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


def _make_uv_sphere(name, radius=0.10, location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), invert_normals=False):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=radius)
    if invert_normals:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    obj.scale = scale
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def _make_head_with_neck(name, cranium_z=1.52):
    """Build a synthetic standalone head + narrow neck + flared collar bust (general-class fixture)."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=1.0)
    for v in bm.verts:
        v.co.x *= 0.10
        v.co.y *= 0.11
        v.co.z = cranium_z + v.co.z * 0.12
    rings = []
    for k in range(6):
        t = k / 5.0
        z = (cranium_z - 0.10) - 0.12 * t
        r = 0.042 if k < 5 else 0.078
        ring = [bm.verts.new((r * math.cos(2 * math.pi * j / 16), r * math.sin(2 * math.pi * j / 16), z))
                for j in range(16)]
        rings.append(ring)
    for k in range(len(rings) - 1):
        for j in range(16):
            jn = (j + 1) % 16
            bm.faces.new((rings[k][j], rings[k][jn], rings[k + 1][jn], rings[k + 1][j]))
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def _boundary_edge_count(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return sum(1 for e in bm.edges if len(e.link_faces) != 2)
    finally:
        bm.free()


def test_inverted_normal_collider_pushes_outward():
    _reset_scene()
    ear_center = Vector((0.11, 0.0, 0.0))
    ear_r = 0.032
    inv_ear = _make_uv_sphere("InvertedEar", radius=ear_r, location=tuple(ear_center), invert_normals=True)

    check("fixture_det_positive", inv_ear.matrix_world.to_3x3().determinant() > 0.5)
    c1 = [(0.095, -0.025, 0.05 - 0.10 * i / 9.0) for i in range(10)]
    c2 = [(0.095, 0.025, 0.05 - 0.10 * i / 9.0) for i in range(10)]

    bvh = core.build_world_bvh(inv_ear)
    wall, _info = core.build_wall_object(
        "ClearedLock", [c1, c2], samples_v=10, extrude_thickness=0.012,
        scalp_bvh=bvh, clearance_m=0.004, ref_center=(0.0, 0.0, 0.0),
        tip_collapse=True, compact_profile=True, rigid_ring_clearance=True,
    )
    min_dist = min((v.co - ear_center).length for v in wall.data.vertices)
    metrics["inverted_collider_min_dist_mm"] = round(min_dist * 1000.0, 2)
    check("inverted_collider_pushes_outside_not_inside", min_dist >= ear_r + 0.0025)


def test_multi_collider_root_exempt_and_rigid_rings():
    _reset_scene()
    _make_uv_sphere("Head", radius=0.10, location=(0.0, 0.0, 0.0))
    _make_uv_sphere("EarL", radius=0.028, location=(0.102, 0.0, -0.01), invert_normals=True)
    _make_uv_sphere("InnerShell", radius=0.112, location=(0.0, 0.0, 0.0))

    spine = []
    for i in range(12):
        t = i / 11.0
        r = 0.106 if i < 2 else 0.118
        z = 0.08 - 0.18 * t
        ang = 0.15 + 1.35 * min(1.0, t * 1.4)
        spine.append([r * math.sin(ang), -r * math.cos(ang) * 0.25, z])

    win = bpy.context.window
    binds = _bind(win, ("Head", "EarL", "InnerShell"))
    res = _commit_program(win, {
        "mode": "APPLY",
        "read_set": [binds["Head"], binds["EarL"], binds["InnerShell"]],
        "write_set": [],
        "operations": [{
            "kind": "stylized_hair_wall",
            "target": None,
            "parameters": {
                "guide_points": [spine],
                "scalp_object": binds["Head"]["handle"],
                "collision_objects": [binds["EarL"]["handle"], binds["InnerShell"]["handle"]],
                "single_spine_width": 0.042,
                "extrude_thickness": 0.014,
                "profile": "DIAMOND",
                "clearance_mm": 3.0,
                "tip_collapse": True,
                "compact_profile": True,
                "root_exempt_v": 0.20,
                "rigid_ring_clearance": True,
                "crown_normal_mix": 0.85,
                "layer_name": "L5_Outer",
                "name": "OuterSideLock",
            },
        }],
    })
    check(f"multi_collider_program_committed ({res.get('status')}: {res.get('error')})",
          res.get("status") == "committed")
    ops_out = res.get("operation_results") or []
    op_res = ops_out[0] if ops_out else {}
    wall = bpy.data.objects.get("OuterSideLock")
    check(f"multi_collider_wall_created ({op_res})",
          wall is not None and op_res.get("tip_collapsed") and op_res.get("crown_normals"))
    check("layer_tag_written", wall.get(hspec.LAYER_TAG) == "L5_Outer")
    check("crown_custom_normals_active", bool(wall.data.has_custom_normals))
    check("single_spine_wall_manifold", _boundary_edge_count(wall.data) == 0)

    max_z = max(v.co.z for v in wall.data.vertices)
    ear_c = Vector((0.102, 0.0, -0.01))
    lower_ear_dist = min((v.co - ear_c).length for v in wall.data.vertices if v.co.z < 0.03)
    metrics["root_max_z"] = round(max_z, 4)
    metrics["lower_ear_dist_mm"] = round(lower_ear_dist * 1000.0, 2)
    check("root_exempt_prevents_crown_spike", max_z < 0.115)
    check("multi_collider_clears_inverted_ear", lower_ear_dist >= 0.028 + 0.002)


def test_tip_safe_anime_outline_on_razor_hair_and_cube():
    _reset_scene()
    c1 = [[-0.022, -0.11, 0.06 - 0.18 * i / 9.0] for i in range(10)]
    c2 = [[0.022, -0.11, 0.06 - 0.18 * i / 9.0] for i in range(10)]
    bpy.ops.mesh.primitive_cube_add(size=0.2)
    cube = bpy.context.active_object
    cube.name = "SharpCube"

    win = bpy.context.window
    binds = _bind(win, ("SharpCube",))
    outline_th = 0.0025
    res = _commit_program(win, {
        "mode": "APPLY",
        "read_set": [],
        "write_set": [binds["SharpCube"]],
        "operations": [
            {
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {
                    "guide_points": [c1, c2],
                    "extrude_thickness": 0.014,
                    "profile": "DIAMOND",
                    "tip_collapse": True,
                    "compact_profile": True,
                    "name": "RazorLock",
                    "alias": "razor",
                },
            },
            {
                "kind": "anime_outline",
                "target": "$razor",
                "parameters": {"thickness": outline_th},
            },
            {
                "kind": "anime_outline",
                "target": binds["SharpCube"]["handle"],
                "parameters": {"thickness": 0.008},
            },
        ],
    })
    check(f"outline_program_committed ({res.get('status')}: {res.get('error')})",
          res.get("status") == "committed")
    ops_out = res.get("operation_results") or []
    wall = bpy.data.objects.get("RazorLock")
    base_z_min = min(v.co.z for v in wall.data.vertices)
    mod_h = wall.modifiers.get("AnimeOutline")
    check("hair_outline_auto_disables_even_offset",
          mod_h is not None and mod_h.use_even_offset is False and ops_out[1]["use_even_offset"] is False)
    check("hair_outline_sets_thickness_clamp", abs(mod_h.thickness_clamp - 1.0) < 1e-5)

    dg = bpy.context.evaluated_depsgraph_get()
    eval_w = wall.evaluated_get(dg)
    emesh = eval_w.to_mesh()
    try:
        eval_z_min = min(v.co.z for v in emesh.vertices)
    finally:
        eval_w.to_mesh_clear()
    tip_overshoot = base_z_min - eval_z_min
    metrics["razor_outline_tip_overshoot_mm"] = round(tip_overshoot * 1000.0, 2)
    check("razor_outline_zero_tip_spike", tip_overshoot <= outline_th * 2.5)

    mod_c = cube.modifiers.get("AnimeOutline")
    check("non_hair_outline_preserves_even_offset_true",
          mod_c is not None and mod_c.use_even_offset is True and ops_out[2]["use_even_offset"] is True)


def test_neck_trim_framing_layer_shell_pole_and_head_dome_shader():
    _reset_scene()
    true_z = 1.52
    bust = _make_head_with_neck("HeadWithNeckBust", cranium_z=true_z)
    frame = core.estimate_head_frame(bust)
    z_err = abs(frame["center"].z - true_z)
    metrics["bust_cranium_z_err_mm"] = round(z_err * 1000.0, 2)
    check("head_with_neck_framed_on_cranium", z_err < 0.020)

    pure = _make_uv_sphere("PureHead", radius=0.11, location=(0.0, 0.0, 0.0))
    pframe = core.estimate_head_frame(pure)
    check("pure_head_untouched_by_neck_trim", abs(pframe["center"].z) < 0.002)

    curves = []
    for k in range(6):
        th = (2.0 * math.pi * k) / 6.0
        curves.append([
            [(0.03 + 0.08 * math.sin(0.5 * math.pi * iv / 7.0)) * math.sin(th),
             -(0.03 + 0.08 * math.sin(0.5 * math.pi * iv / 7.0)) * math.cos(th),
             true_z + 0.12 - 0.22 * iv / 7.0]
            for iv in range(8)
        ])

    win = bpy.context.window
    binds = _bind(win, ("HeadWithNeckBust",))
    res = _commit_program(win, {
        "mode": "APPLY",
        "read_set": [binds["HeadWithNeckBust"]],
        "write_set": [],
        "operations": [
            {
                "kind": "stylized_hair_panel",
                "target": None,
                "parameters": {"preset": "LAYER_SHELL", "head_object": binds["HeadWithNeckBust"]["handle"],
                               "clearance_mm": 3.0, "name": "LayerShell_0"},
            },
            {
                "kind": "stylized_hair_panel",
                "target": None,
                "parameters": {"preset": "LAYER_SHELL", "head_object": binds["HeadWithNeckBust"]["handle"],
                               "clearance_mm": 14.0, "name": "LayerShell_1"},
            },
            {
                "kind": "stylized_hair_panel",
                "target": None,
                "parameters": {"preset": "LAYER_SHELL", "head_object": binds["HeadWithNeckBust"]["handle"],
                               "clearance_mm": 28.0, "name": "LayerShell_2"},
            },
            {
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {
                    "guide_points": curves,
                    "cyclic_u": True,
                    "close_top_pole": True,
                    "compact_profile": True,
                    "extrude_thickness": 0.012,
                    "name": "ClosedCrownDome",
                    "alias": "dome",
                },
            },
            {
                "kind": "anime_outline",
                "target": "$dome",
                "parameters": {"thickness": 0.002},
            },
            {
                "kind": "stylized_hair_highlight",
                "target": "$dome",
                "parameters": {
                    "preset": "CRISP_COMB",
                    "projection_mode": "HEAD_DOME",
                    "head_center": [0.0, 0.0, true_z],
                    "dome_height": 0.24,
                    "strand_crevice_strength": 0.45,
                    "material_name": "DomeHairMat",
                },
            },
        ],
    })
    check(f"layer_shell_and_dome_program_committed ({res.get('status')}: {res.get('error')})",
          res.get("status") == "committed")
    ops_out = res.get("operation_results") or []
    radii_by_layer = []
    for idx in range(3):
        pobj = bpy.data.objects.get(f"LayerShell_{idx}")
        check(f"layer_shell_{idx}_created", pobj is not None and len(pobj.data.polygons) > 20)
        radii_by_layer.append(sum(math.hypot(v.co.x, v.co.y) for v in pobj.data.vertices) / len(pobj.data.vertices))
    check("layer_shells_nested_monotonically", radii_by_layer[0] < radii_by_layer[1] < radii_by_layer[2])

    dome = bpy.data.objects.get("ClosedCrownDome")
    check("closed_top_pole_watertight", dome is not None and _boundary_edge_count(dome.data) == 0)
    hl_res = ops_out[5]
    check("head_dome_highlight_readback",
          hl_res["projection_mode"] == "HEAD_DOME" and abs(hl_res["strand_crevice_strength"] - 0.45) < 1e-5)
    mat = dome.data.materials[hl_res["slot"]]
    node_types = {n.bl_idname for n in mat.node_tree.nodes}
    check("head_dome_shader_has_position_and_crevices",
          "ShaderNodeNewGeometry" in node_types and "ShaderNodeCombineColor" in node_types)
    check("head_dome_preserves_outline_ink_slot",
          len(dome.data.materials) == 2 and dome.modifiers["AnimeOutline"].material_offset == 1)


def _select_only(objs, active=None):
    for o in bpy.context.scene.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active if active is not None else (objs[0] if objs else None)
    bpy.context.view_layer.update()


def test_human_artist_live_mirror_scissors_branch_extras_crown_brush():
    _reset_scene()
    head = _make_uv_sphere("ArtistHead", radius=0.11, location=(0.0, 0.0, 1.50))
    c1, _ = core.create_guide_curve("GuideL1", [(0.03, -0.115, 1.58), (0.04, -0.120, 1.48), (0.045, -0.115, 1.38)])
    c2, _ = core.create_guide_curve("GuideL2", [(0.06, -0.110, 1.58), (0.07, -0.115, 1.48), (0.075, -0.110, 1.38)])
    for c in (c1, c2):
        bpy.context.scene.collection.objects.link(c)
    bpy.context.view_layer.update()

    # 1. Live bridge + outline + highlight, then edit source curve & verify live rebuild preserves materials/outline!
    _select_only([c1, c2, head], c1)
    check("live_bridge_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_bridge(
        "EXEC_DEFAULT", extrude_thickness=0.014, live_sync=True, mirror_x=True, tip_collapse=True, compact_profile=True,
    ))
    wall = bpy.context.active_object
    from angelo_agent import hair_sculpt_live as hlive
    rec = hlive.read_live_recipe(wall)
    check(f"live_recipe_and_mirror_created (wall={wall.name if wall else None}, type={wall.type if wall else None}, rec={rec})",
          rec is not None and rec["live"] and bool(rec["mirror_partner"]))
    mirror_obj = bpy.data.objects.get(rec["mirror_partner"])
    check("mirror_partner_exists_opposite_x", mirror_obj is not None and min(v.co.x for v in mirror_obj.data.vertices) < -0.02)

    _select_only([wall], wall)
    check("live_wall_highlight_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_highlight("EXEC_DEFAULT", preset="CRISP_COMB"))
    mat_before = wall.data.materials[0].name
    x_before = max(v.co.x for v in wall.data.vertices)
    # Shift GuideL2 outward by +3cm and rebuild live wall -> wall & mirror must both follow while keeping material!
    for bp in c2.data.splines[0].bezier_points:
        bp.co.x += 0.03
        bp.handle_left.x += 0.03
        bp.handle_right.x += 0.03
    hlive.rebuild_live_wall(wall, scene=bpy.context.scene)
    x_after = max(v.co.x for v in wall.data.vertices)
    check("live_rebuild_tracks_curve_and_keeps_material",
          x_after > x_before + 0.020 and wall.data.materials[0].name == mat_before)
    check("live_mirror_tracks_curve", min(v.co.x for v in mirror_obj.data.vertices) < -x_before - 0.020)

    # 2. Bake toggle freezes live updates!
    _select_only([wall], wall)
    check("toggle_bake_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_live_toggle("EXEC_DEFAULT", mode="BAKE"))
    check("wall_now_baked", not hlive.is_wall_live(wall))

    # 3. Procedural Extras (CURL + NOISE + custom STAR profile) & Scissors wall split
    check("toggle_back_live_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_live_toggle("EXEC_DEFAULT", mode="LIVE"))
    check("extras_curl_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_extras(
        "EXEC_DEFAULT", extra_kind="CURL", turns=2.0, radius=0.018, profile_shape="STAR",
    ))
    check("extras_wall_manifold", _boundary_edge_count(wall.data) == 0)
    check("scissors_wall_split_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_scissors("EXEC_DEFAULT", mode="WALL", cut_t=0.5))

    # 4. Watertight Y-Branch Split End + Merge Trunks
    _select_only([c1], c1)
    check("y_branch_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_branch("EXEC_DEFAULT", mode="SPLIT_END", split_v=0.55, spread=0.03))
    y_obj = bpy.context.active_object
    check("y_branch_watertight_manifold", y_obj is not None and _boundary_edge_count(y_obj.data) == 0)
    _select_only([c1, c2], c1)
    check("merge_trunks_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_branch("EXEC_DEFAULT", mode="MERGE_TRUNKS"))

    # 5. Crown Parting + Attach + Anchor Brush (Smooth / Average / Optimize) + Scissors Curve Cut
    _select_only([head], head)
    check("crown_parting_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_crown("EXEC_DEFAULT", action="CREATE_PARTING", style="CENTER"))
    part_obj = bpy.context.active_object
    _select_only([part_obj, c1], part_obj)
    check("crown_attach_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_crown("EXEC_DEFAULT", action="ATTACH"))
    _select_only([c1, c2], c1)
    check("brush_smooth_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_brush("EXEC_DEFAULT", action="SMOOTH"))
    check("brush_average_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_brush("EXEC_DEFAULT", action="AVERAGE"))
    check("brush_optimize_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_brush("EXEC_DEFAULT", action="OPTIMIZE"))
    _select_only([c1], c1)
    check("scissors_curve_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_scissors("EXEC_DEFAULT", mode="CURVE", cut_t=0.55))

    # 6. Edges-to-Curves + Fill Hair Gap + Staged angelo_scene_program with mirror_x + curl + split_end_v
    _select_only([wall], wall)
    check("edges_to_curves_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_edges_to_curves("EXEC_DEFAULT"))
    _select_only([wall, mirror_obj], wall)
    check("fill_gap_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_fill_gap("EXEC_DEFAULT"))

    win = bpy.context.window
    binds = _bind(win, ("ArtistHead",))
    res = _commit_program(win, {
        "mode": "APPLY",
        "read_set": [binds["ArtistHead"]],
        "write_set": [],
        "operations": [{
            "kind": "stylized_hair_wall",
            "target": None,
            "parameters": {
                "guide_points": [[[-0.04, -0.12, 1.58], [-0.05, -0.125, 1.46], [-0.055, -0.12, 1.34]]],
                "scalp_object": binds["ArtistHead"]["handle"],
                "mirror_x": True,
                "custom_profile": "WING",
                "curl_turns": 1.8,
                "curl_radius": 0.015,
                "noise_amplitude": 0.005,
                "name": "ProgArtistCurl",
            },
        }],
    })
    check("program_artist_curl_mirror_committed", res.get("status") == "committed")
    check("program_mirror_twin_created", bpy.data.objects.get("ProgArtistCurl_Mirror") is not None)


def test_phase3_mesh_brush_editmode_shapekey_profile_editor_inspect_and_loop_disc():
    _reset_scene()
    from angelo_agent import hair_sculpt_inspect as hinspect, hair_sculpt_live as hlive, hair_sculpt_modal_helpers as mhelp

    head = _make_uv_sphere("StudioHead", radius=0.10, location=(0.0, 0.0, 1.50), invert_normals=True)
    # Build two separate hair locks, join them into ONE mesh with 2 disconnected islands + Shape Key!
    s1 = [(-0.025, -0.115, 1.58 - 0.20 * i / 9.0) for i in range(10)]
    s2 = [(0.025, -0.115, 1.58 - 0.20 * i / 9.0) for i in range(10)]
    w1, _ = core.build_wall_object("StrandA", [s1], samples_v=10, single_spine_width=0.026,
                                   extrude_thickness=0.012, tip_collapse=True, compact_profile=True)
    w2, _ = core.build_wall_object("StrandB", [s2], samples_v=10, single_spine_width=0.026,
                                   extrude_thickness=0.012, tip_collapse=True, compact_profile=True)
    w1[hspec.LAYER_TAG] = "L3_Front"
    w2[hspec.LAYER_TAG] = "L4_Sides"
    bpy.context.scene.collection.objects.link(w1)
    bpy.context.scene.collection.objects.link(w2)
    bpy.context.view_layer.update()

    # Join w2 into w1 so ONE object holds 2 disconnected strand islands (exactly like multi-lock anime hair!).
    n_island1 = len(w1.data.vertices)
    _select_only([w1, w2], w1)
    bpy.ops.object.join()
    bpy.context.view_layer.update()
    check("joined_two_island_mesh", len(w1.data.vertices) == n_island1 * 2)

    # Add Basis + WindSwipe shape key and verify Curve Brush edits ONLY island 1 on WindSwipe!
    basis = w1.shape_key_add(name="Basis", from_mix=False)
    wind = w1.shape_key_add(name="WindSwipe", from_mix=False)
    wind.value = 1.0
    w1.active_shape_key_index = 1
    orig_basis = [v.co.copy() for v in basis.data]
    orig_island2 = [wind.data[i].co.copy() for i in range(n_island1, len(w1.data.vertices))]

    stroke = [[-0.025, -0.115, 1.58], [-0.040, -0.118, 1.48], [-0.085, -0.120, 1.38]]
    _select_only([w1], w1)
    check("curve_brush_shapekey_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_mesh_brush(
        "EXEC_DEFAULT", mode="CURVE_BRUSH", radius=0.14, strength=1.0, island_mask=True,
        stroke_json=json.dumps(stroke),
    ))
    # Verify: Basis untouched (0.0 mm), Island 1 tip swept > 30 mm in WindSwipe, Island 2 untouched (0.000 mm)!
    basis_drift = max((basis.data[i].co - orig_basis[i]).length for i in range(len(orig_basis)))
    island1_disp = max((wind.data[i].co - orig_basis[i]).length for i in range(n_island1))
    island2_drift = max((wind.data[n_island1 + j].co - orig_island2[j]).length for j in range(len(orig_island2)))
    metrics["curve_brush_island1_disp_mm"] = round(island1_disp * 1000.0, 2)
    metrics["curve_brush_island2_bleed_mm"] = round(island2_drift * 1000.0, 4)
    check("curve_brush_basis_untouched", basis_drift < 1e-6)
    check("curve_brush_sweeps_target_island_tip", island1_disp > 0.030)
    check("curve_brush_island_mask_zero_bleed", island2_drift < 1e-6)

    # Switch into real Edit Mode and verify RELAX + SHAPE_GRAB + SURFACE_SNAP execute cleanly!
    w1.active_shape_key_index = 0
    bpy.ops.object.mode_set(mode="EDIT")
    check("edit_mode_relax_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_mesh_brush(
        "EXEC_DEFAULT", mode="RELAX", radius=0.15, strength=0.6, island_mask=True,
    ))
    check("edit_mode_shape_grab_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_mesh_brush(
        "EXEC_DEFAULT", mode="SHAPE_GRAB", radius=0.10, delta=(0.008, 0.0, 0.0), strength=0.8, island_mask=True,
    ))
    bpy.ops.object.mode_set(mode="OBJECT")
    check("surface_snap_inverted_head_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_mesh_brush(
        "EXEC_DEFAULT", mode="SURFACE_SNAP", radius=0.25, strength=0.9, offset_mm=3.5, island_mask=True,
    ))

    # 2D Profile Editor (3-stage Root->Mid->Tip + Copy/Paste) + Loop Guide Disc on a Live wall!
    c1, _ = core.create_guide_curve("ProfGuide", [(0.05, -0.12, 1.58), (0.055, -0.125, 1.48), (0.06, -0.12, 1.38)])
    bpy.context.scene.collection.objects.link(c1)
    bpy.context.view_layer.update()
    _select_only([c1], c1)
    check("live_extras_wall_for_profile_ed", "FINISHED" in bpy.ops.angelo.stylized_hair_extras(
        "EXEC_DEFAULT", extra_kind="NOISE", amplitude=0.003,
    ))
    pwall = bpy.context.active_object
    _select_only([pwall], pwall)
    check("profile_editor_3stage_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_profile_editor(
        "EXEC_DEFAULT",
        root_json=json.dumps([[-1.0, 0.0], [0.0, 0.8], [1.0, 0.0], [0.0, -0.4]]),
        mid_json=json.dumps([[-0.8, 0.1], [0.0, 0.9], [0.8, 0.1], [0.4, -0.5], [-0.4, -0.5]]),
        tip_json=json.dumps([[-0.6, 0.0], [0.0, 0.6], [0.6, 0.0]]),
        copy_clipboard=True,
    ))
    check("profile_editor_wall_manifold", _boundary_edge_count(pwall.data) == 0)
    check("profile_editor_paste_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_profile_editor(
        "EXEC_DEFAULT", paste_clipboard=True,
    ))
    updated_cnt = mhelp.apply_loop_guide_z(bpy.context.scene, 1.465)
    check("loop_guide_disc_updated_live_wall", updated_cnt >= 1 and any(abs(v.co.z - 1.465) < 0.006 for v in pwall.data.vertices))

    # Non-Destructive Hair Inspect Overlay (all 5 modes) + Crown Normals + Tip-Safe Ink Outline!
    pwall[hspec.LAYER_TAG] = "L5_Outer"
    n_objs_before = len(bpy.data.objects)
    for imode in ("TOPOLOGY", "NORMALS", "LAYERS", "UV_FLOW", "OFF"):
        check(f"inspect_mode_{imode.lower()}_ok",
              "FINISHED" in bpy.ops.angelo.stylized_hair_inspect("EXEC_DEFAULT", mode=imode))
    check("inspect_zero_scene_mutation", len(bpy.data.objects) == n_objs_before)
    check("inspect_cleared_to_off", hinspect.active_inspect_mode() == "OFF")

    _select_only([pwall], pwall)
    check("crown_normals_op_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_crown_normals("EXEC_DEFAULT", mix_factor=0.85))
    check("crown_normals_written", bool(pwall.data.has_custom_normals))
    check("hair_outline_op_ok", "FINISHED" in bpy.ops.angelo.stylized_hair_outline("EXEC_DEFAULT", thickness=0.0022))
    om = pwall.modifiers.get("AnimeOutline")
    check("hair_outline_tip_safe_flags", om is not None and om.use_even_offset is False and abs(om.thickness_clamp - 1.0) < 1e-5)

    # Verify Bug 1 & Bug 2 fixes surfaced by Astra:
    # (a) Hemisphere-safe crown normals: 100% of loops agree with their geometric polygon normal!
    pwall.data.update()
    bad_hemi = 0
    for poly in pwall.data.polygons:
        pn = Vector(poly.normal)
        for li in poly.loop_indices:
            cn = Vector(pwall.data.corner_normals[li].vector)
            if pn.length > 1e-6 and cn.dot(pn) <= 0.0:
                bad_hemi += 1
    check(f"crown_normals_hemisphere_safe (bad={bad_hemi})", bad_hemi == 0)

    # (b) Zero degenerate UV triangles (true 2D cross-product check) on a fresh tip-collapsed lock!
    _reset_scene()
    h_ref = _make_uv_sphere("TraceHead", radius=0.10, location=(0.0, 0.0, 0.12))
    ear_small = _make_uv_sphere("SmallEar", radius=0.018, location=(0.105, 0.0, 0.11), invert_normals=True)
    # Build two orthographic cameras (000 Front, 090 Left) for Paint-to-Lock + Two-View Depth Fit!
    def _make_ortho_cam(cname, loc, rot):
        cd = bpy.data.cameras.new(cname)
        cd.type = "ORTHO"; cd.ortho_scale = 0.32
        co = bpy.data.objects.new(cname, cd)
        co.location = loc; co.rotation_euler = rot
        bpy.context.scene.collection.objects.link(co)
        return co
    cam_f = _make_ortho_cam("CamFront", (0.0, -0.75, 0.12), (math.radians(90.0), 0.0, 0.0))
    cam_l = _make_ortho_cam("CamLeft", (0.75, 0.0, 0.12), (math.radians(90.0), 0.0, math.radians(90.0)))
    bpy.context.scene.render.resolution_x = 256
    bpy.context.scene.render.resolution_y = 256
    bpy.context.view_layer.update()

    from angelo_agent import hair_sculpt_camera_trace as ctrace
    # Paint a 256x256 S-curved fringe mask over CamFront!
    mask = [[False] * 256 for _ in range(256)]
    for y in range(48, 176):
        t = (y - 48) / 127.0
        cx = 128.0 - 18.0 * math.sin(math.pi * t)
        hw = 16.0 * (1.0 - 0.85 * t * t) + 1.0
        for x in range(256):
            if abs(x - cx) <= hw:
                mask[y][x] = True
    multi_bvh = core.build_multi_world_bvh([h_ref, ear_small])
    panel_obj = core.build_panel_object("TracePanel", "LAYER_SHELL", head_obj=h_ref, clearance_mm=8.0)
    bpy.context.scene.collection.objects.link(panel_obj)
    bpy.context.view_layer.update()
    panel_bvh = core.build_world_bvh(panel_obj)

    lock_obj, tinfo = ctrace.paint_mask_to_lock(
        "PaintedFringeLock", cam_f, bpy.context.scene, mask, panel_bvh,
        extrude_thickness=0.006, scalp_bvh=multi_bvh, clearance_m=0.002,
        ref_center=(0.0, 0.0, 0.12), layer_name="L5_Outer",
    )
    bpy.context.scene.collection.objects.link(lock_obj)
    bpy.context.view_layer.update()
    metrics["paint_to_lock_reproj_max_px"] = tinfo["max_reprojection_error_px"]
    check("paint_to_lock_subpixel_front", tinfo["max_reprojection_error_px"] < 0.25)
    check("paint_to_lock_manifold", _boundary_edge_count(lock_obj.data) == 0)

    # Verify zero degenerate UV triangles via true 2D cross-product audit!
    am, *_ = hinspect.audit_hair_scene(bpy.context.scene)
    check(f"zero_degenerate_uv_triangles (got={am['uv_degenerate_faces']})", am["uv_degenerate_faces"] == 0)

    # Now snap depth in CamLeft strictly along CamFront rays -> verify 0.000 px Front drift & < 0.5 px Left fit!
    before_f = [ctrace.world_to_camera_px(cam_f, bpy.context.scene, lock_obj.matrix_world @ v.co, 256, 256)
                for v in lock_obj.data.vertices]
    target_side = [(48.0 + 18.0 * (k / 10.0), 48.0 + 128.0 * (k / 10.0)) for k in range(11)]
    fres = ctrace.fit_lock_depth_from_camera(lock_obj, cam_f, cam_l, bpy.context.scene, target_side, 256, 256)
    after_f = [ctrace.world_to_camera_px(cam_f, bpy.context.scene, lock_obj.matrix_world @ v.co, 256, 256)
               for v in lock_obj.data.vertices]
    front_drift = max(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(before_f, after_f))
    metrics["two_view_front_drift_px"] = round(front_drift, 5)
    metrics["two_view_side_err_px"] = fres["max_side_err_px"]
    check("two_view_depth_fit_zero_front_drift", front_drift < 0.001)
    check("two_view_depth_fit_snaps_side_view", fres["max_side_err_px"] < 0.5)

    # Verify head registration guard catches a misaligned/tall head immediately!
    reg_bad = ctrace.check_bare_head_registration(h_ref, cam_f, bpy.context.scene, {"y_top": 10.0}, 256, 256, tol_px=6.0)
    check("head_registration_catches_tall_head", reg_bad["ok"] is False and reg_bad["worst_err_px"] > 20.0)

    # Verify batch non-overlapping layer sheet -> multiple locks + flush root seat + crown consistency check!
    sheet_2 = [[False] * 256 for _ in range(256)]
    for cx in (92, 164):
        for y in range(56, 172):
            t = (y - 56) / 115.0
            hw = 14.0 * (1.0 - 0.85 * t * t) + 1.0
            for x in range(256):
                if abs(x - cx) <= hw:
                    sheet_2[y][x] = True
    built_layer = ctrace.paint_layer_sheet_to_locks(
        "L4_NonOverlap", cam_f, bpy.context.scene, sheet_2, panel_bvh,
        extrude_thickness=0.006, flush_root_taper=True, seat_bvh=panel_bvh,
        ref_center=(0.0, 0.0, 0.12), layer_name="L4_Sides",
    )
    check("batch_layer_sheet_built_two_locks", len(built_layer) == 2)
    for b_obj, b_info in built_layer:
        bpy.context.scene.collection.objects.link(b_obj)
        check(f"batch_lock_manifold_{b_obj.name}", _boundary_edge_count(b_obj.data) == 0)
        check(f"batch_lock_final_mesh_reproj_{b_obj.name}", b_info["max_reprojection_error_px"] < 1.5)
    cc_bad = ctrace.check_multi_camera_crown_consistency([(cam_f, 30.0), (cam_l, 52.0)], bpy.context.scene, 256, 256, tol_mm=4.0)
    check("crown_consistency_catches_24mm_mismatch", cc_bad["ok"] is False and cc_bad["crown_z_span_mm"] > 20.0)


def test_declarative_spec_runner_scalp_stroke_curl_and_audit():
    _reset_scene()
    from angelo_agent import hair_sculpt_spec_runner as hrunner

    head = _make_uv_sphere("SpecHead", radius=0.10, location=(0.0, 0.0, 0.12))
    ear = _make_uv_sphere("SpecEar", radius=0.018, location=(0.104, 0.0, 0.11), invert_normals=True)
    cd = bpy.data.cameras.new("SpecFront")
    cd.type = "ORTHO"; cd.ortho_scale = 0.32
    cam_f = bpy.data.objects.new("SpecFront", cd)
    cam_f.location = (0.0, -0.75, 0.12)
    cam_f.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    bpy.context.scene.collection.objects.link(cam_f)
    cd_l = bpy.data.cameras.new("SpecLeft")
    cd_l.type = "ORTHO"; cd_l.ortho_scale = 0.32
    cam_l = bpy.data.objects.new("SpecLeft", cd_l)
    cam_l.location = (0.75, 0.0, 0.12)
    cam_l.rotation_euler = (math.radians(90.0), 0.0, math.radians(90.0))
    bpy.context.scene.collection.objects.link(cam_l)
    bpy.context.scene.render.resolution_x = 256
    bpy.context.scene.render.resolution_y = 256
    bpy.context.view_layer.update()

    spec = {
        "head_object": "SpecHead",
        "anatomy_colliders": ["SpecHead", "SpecEar"],
        "cameras": {"000": "SpecFront", "090": "SpecLeft"},
        "img_w": 256,
        "img_h": 256,
        "parting": {
            "style": "PARTING_AND_WHORL",
            "line_xyz": [[0.0, -0.028, 0.22], [0.0, 0.005, 0.224], [0.0, 0.038, 0.22]],
            "whorl_xyz": [0.0, -0.028, 0.22],
            "clearance_mm": 1.6,
            "default_arch_mm": 9.0,
        },
        "scalp_cap": {"layer": "L1_Scalp", "clearance_mm": 2.0, "thickness_mm": 1.0},
        "layers": [{
            "name": "L2_Mid1_Nape",
            "dome_offset_mm": 14.0,
            "max_width_px": 30.0,
            "thickness_mm": 3.5,
            "root_anchor": "hairline",
            "locks": [{
                "id": "L2_Nape_Test",
                "view": "090",
                "profile": "DIAMOND",
                "center_px": [[185, 196], [202, 206], [214, 198]],
                "widths_px": [16, 12, 0],
            }],
        }, {
            "name": "L5_OuterBase",
            "dome_offset_mm": 14.0,
            "max_width_px": 34.0,
            "thickness_mm": 4.0,
            "locks": [{
                "id": "L5_F01",
                "view": "000",
                "profile": "OVAL",
                "center_px": [[124, 52], [116, 118], [120, 178]],
                "widths_px": [20, 16, 2],
                "side_view": "090",
                "side_profile_px": [[112, 52], [100, 118], [96, 178]],
                "root_anchor": "parting",
                "part_side": "R",
                "part_t_range": [0.10, 0.45],
                "arch_out_mm": 3.0,
                "curl_out_mm": 8.0,
                "curl_up_mm": 4.0,
            }, {
                "id": "L5_F02",
                "view": "000",
                "profile": "CRESCENT",
                "center_px": [[144, 54], [150, 120], [146, 176]],
                "widths_px": [18, 14, 2],
            }, {
                "id": "L5_CCURL",
                "view": "000",
                "profile": "DIAMOND",
                "center_px": [[96, 62], [86, 118], [88, 162], [102, 182], [118, 174]],
                "widths_px": [18, 18, 16, 12, 0],
                "root_anchor": "whorl",
                "whorl_angle_range": [-45, -10],
            }],
        }],
    }
    from angelo_agent import hair_sculpt_spec_geom as sgeom
    res = hrunner.build_hair_from_spec(spec, Path("."), bpy.context.scene)
    audit = hrunner.audit_spec_build(bpy.context.scene, res)
    check("spec_runner_built_scalp_and_lock", "L1_Scalp" in res["built_by_layer"] and audit["total_locks"] == 4)
    hyg = audit["root_hygiene"]
    check(f"spec_runner_zero_floating_roots (hyg={hyg})", hyg["floating_root_locks"] == 0)
    check(f"spec_runner_zero_pinched_roots (hyg={hyg})", hyg["pinched_root_locks"] == 0)
    check(f"spec_runner_zero_protruding_tabs (hyg={hyg})", hyg["protruding_root_tabs"] == 0)
    crescent_rec = [r for r in audit["locks"] if r["id"] == "L5_F02"][0]
    check(f"spec_runner_crescent_subpixel_reproj (err={crescent_rec['reproj_px']['max_px']})",
          crescent_rec["reproj_px"]["max_px"] < 1.5)
    ccurl_rec = [r for r in audit["locks"] if r["id"] == "L5_CCURL"][0]
    check(f"spec_runner_tight_ccurl_preserves_width (max={ccurl_rec['width_px']['max_px']})",
          ccurl_rec["width_px"]["max_px"] <= 20.0)
    check("spec_runner_bare_head_intact", audit["bare_head_intact"] is True)
    check(f"spec_runner_zero_anatomy_hits (hits={audit['anatomy_intersecting_locks']})",
          audit["anatomy_intersecting_locks"] == 0)
    check(f"spec_runner_zero_boundary_edges (open={audit['native']['boundary_edges']})",
          audit["native"]["boundary_edges"] == 0)
    check(f"spec_runner_zero_uv_degen (bad={audit['native']['uv_degenerate_faces']})",
          audit["native"]["uv_degenerate_faces"] == 0)
    check("spec_runner_fine_width_tracked", 10.0 <= audit["lock_median_width_px"] <= 24.0)

    # Blend datablock persistence + per-lock ID matte legend
    txt_name = sgeom.store_spec_in_blend(spec, "deadbeef01", audit_summary=audit)
    check("spec_persisted_in_blend_datablock", txt_name == "AngeloHairSpec.json" and sgeom.load_spec_from_blend()["head_object"] == "SpecHead")
    id_mat = sgeom.build_id_matte_material()
    legend = sgeom.assign_lock_id_colors(res["built_by_layer"])
    check("spec_id_matte_and_legend", id_mat is not None and len(legend) == 5 and "L5_CCURL" in legend and "srgb_255" in legend["L5_CCURL"])

    # Verify anime_comb shader + reference-edge left_px/right_px + depths_mm spline_3d end-to-end!
    comb_spec = {
        "head_object": "SpecHead", "anatomy_colliders": ["SpecHead"], "cameras": {"000": "SpecFront"},
        "img_w": 256, "img_h": 256,
        "material": {"highlight_mode": "anime_comb", "base_rgb": [0.06, 0.035, 0.03], "shadow_rgb": [0.025, 0.014, 0.012], "highlight_rgb": [0.40, 0.22, 0.19]},
        "scalp_cap": {"layer": "L1_Scalp", "clearance_mm": 2.0, "thickness_mm": 1.0},
        "layers": [{
            "name": "L6_Hero", "dome_offset_mm": 12.0, "layer_clearance_mm": 1.0,
            "locks": [{
                "id": "HeroEdgeSpline", "mode": "spline_3d", "view": "000", "cross_sections": 5, "samples_v": 10,
                "left_px": [[112, 56], [104, 118], [108, 178]],
                "right_px": [[136, 56], [130, 118], [116, 178]],
                "depths_mm": [0.5, 3.0, 4.0, 2.0, 1.0],
            }],
        }],
    }
    res_comb = hrunner.build_hair_from_spec(comb_spec, Path("."), bpy.context.scene, link_collections=False)
    node_types = {n.type for n in res_comb["cel_mat"].node_tree.nodes}
    check("anime_comb_shader_nodes_built",
          res_comb["cel_mat"].name.startswith("Angelo_Hair_Anime_Comb_Cel")
          and {"AMBIENT_OCCLUSION", "TEX_WAVE", "MIX_SHADER"}.issubset(node_types))
    audit_comb = hrunner.audit_spec_build(bpy.context.scene, res_comb)
    check("edge_rail_spline3d_manifold_and_clean",
          audit_comb["native"]["boundary_edges"] == 0 and audit_comb["anatomy_intersecting_locks"] == 0)

    # Full staged angelo_scene_program execution of stylized_hair_spec!
    _reset_scene()
    _make_uv_sphere("ProgHead", radius=0.10, location=(0.0, 0.0, 0.12))
    _make_uv_sphere("ProgEar", radius=0.016, location=(0.104, 0.0, 0.11), invert_normals=True)
    pcd = bpy.data.cameras.new("ProgFront"); pcd.type = "ORTHO"; pcd.ortho_scale = 0.32
    pcam = bpy.data.objects.new("ProgFront", pcd)
    pcam.location = (0.0, -0.75, 0.12); pcam.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    bpy.context.scene.collection.objects.link(pcam)
    bpy.context.scene.render.resolution_x = 256; bpy.context.scene.render.resolution_y = 256
    bpy.context.view_layer.update()
    win = bpy.context.window
    binds = _bind(win, ("ProgHead", "ProgEar", "ProgFront"))
    prog_spec = {
        "silhouette_fairing": {"max_shift_mm": 3.0, "range_v": [0.15, 1.0]},
        "img_w": 256, "img_h": 256,
        "material": {"highlight_mode": "anime_comb", "base_rgb": [0.12, 0.06, 0.04], "shadow_rgb": [0.05, 0.02, 0.015], "highlight_rgb": [0.42, 0.25, 0.18],
                     "edge_ink_strength": 0.8, "edge_ink_width": 0.06},
        "scalp_cap": {"layer": "L1_Scalp", "clearance_mm": 2.0, "thickness_mm": 1.0,
                      "mode": "silhouette_shell", "mask_views": {"000": "_missing_test_scalp.png"}},
        "tie_anchors": [{
            "id": "high_tie",
            "center_xyz": [0.0, 0.08, 0.18],
            "axis_xyz": [0.0, 0.7, 0.7],
            "accessory": {"type": "scrunchie", "id": "ProgScrunchie", "seg_u": 16, "seg_v": 6},
        }],
        "layers": [{
            "name": "L5_OuterBase", "dome_offset_mm": 14.0, "max_width_px": 32.0, "thickness_mm": 4.0,
            "locks": [{
                "id": "P_L5_01", "view": "000", "profile": "DIAMOND",
                "center_px": [[128, 52], [122, 118], [126, 174]], "widths_px": [20, 16, 2],
            }, {
                # A horizontal lock has vertical width. On a fresh widescreen stage this
                # 26 px lock exceeds the 32 px cap unless the square spec sets the frame.
                "face_view": {"view": "000", "strength": 0.75},
                "id": "P_Cross", "view": "000", "mode": "spline_3d", "seat_root": False,
                "points_xyz": [[-0.06, -0.13, 0.12], [0, -0.13, 0.12], [0.06, -0.13, 0.12]],
                "widths_px": [26, 26, 0], "silhouette_fairing": False,
            }, {
                "prong_widths_mm": [24, 18, 10, 0],
                "id": "P_Sheet", "mode": "sculpted_sheet", "samples_v": 12,
                "strands": [
                    {"points_xyz": [[x, 0.09, 0.20], [x, 0.13, 0.12], [x + 0.025, 0.13, 0.08],
                                    [x + 0.01, 0.12, 0.07], [x - 0.015, 0.12, 0.09]]}
                    for x in (-0.016, 0.016)
                ],
            }],
        }],
    }
    program = {
        "mode": "APPLY",
        "read_set": [binds["ProgHead"], binds["ProgEar"], binds["ProgFront"]],
        "write_set": [],
        "operations": [{
            "kind": "stylized_hair_spec",
            "target": None,
            "parameters": {
                "head_object": binds["ProgHead"]["handle"],
                "anatomy_colliders": [binds["ProgEar"]["handle"]],
                "cameras": [binds["ProgFront"]["handle"]],
                "camera_views": ["000"],
                "spec_json": json.dumps(prog_spec),
                "name": "ProgHairSpecRoot",
                "alias": "phsr",
            },
        }],
    }
    sgeom.store_spec_in_blend({"head_object": "EarlierBuild"}, "old")
    objects_before = set(bpy.data.objects.keys())
    meshes_before = set(bpy.data.meshes.keys())
    preview = _commit_program(win, dict(program, mode="PREVIEW"))
    check(f"staged_hair_spec_preview ({preview.get('error')})", preview.get("status") == "preview")
    check("preview_released_hair_and_sheet",
          set(bpy.data.objects.keys()) == objects_before and set(bpy.data.meshes.keys()) == meshes_before)
    pres = _commit_program(win, program)
    check(f"staged_hair_spec_committed ({pres.get('status')}: {pres.get('error')})", pres.get("status") == "committed")
    root = bpy.data.objects.get("ProgHairSpecRoot")
    check("staged_hair_spec_root_and_children_with_accessory",
          root is not None and len(root.children) == 5
          and any(c.get("angelo_hair_accessory") for c in root.children)
          and any(c.get("angelo_spec_sheet") for c in root.children))
    check("staged_hair_spec_no_unused_worldz_cel_mat",
          not any(m.name.startswith("Angelo_Hair_Chestnut_Cel") for m in bpy.data.materials))
    check("staged_hair_spec_persisted_on_root",
          root is not None and sgeom.load_spec_from_blend(root)["layers"][0]["locks"][0]["id"] == "P_L5_01")
    saved_spec = sgeom.load_spec_from_blend(root)
    check("staged_hair_preserves_source_names",
          saved_spec == dict(prog_spec, head_object="ProgHead", anatomy_colliders=["ProgHead", "ProgEar"],
                             cameras={"000": "ProgFront"}))
    sheet = next(c for c in root.children if c.get("angelo_spec_sheet"))
    ink_nodes = {n.attribute_name for n in sheet.active_material.node_tree.nodes if n.type == "ATTRIBUTE"}
    check("staged_hair_inks_only_the_split_sheet",
          sheet.get("angelo_sheet_strands") == 2 and 0 < sheet.get("angelo_sheet_split") < 1
          and {"angelo_sheet_strands", "angelo_sheet_split"} <= ink_nodes)
    check("staged_hair_keeps_file_spec_separate", sgeom.load_spec_from_blend()["head_object"] == "EarlierBuild")
    op_out = (pres.get("operation_results") or [{}])[0]
    check("staged_hair_spec_zero_hits_and_open_edges",
          op_out.get("anatomy_intersecting_locks") == 0 and op_out.get("boundary_edges") == 0)

    check("staged_hair_uses_reference_aspect", op_out["total_locks"] == 3
          and op_out["layer_width_stats"]["L5_OuterBase"]["max_px"] <= 32)
    check("missing_scalp_mask_reports_fallback", op_out["mask_warnings"] == [{
        "layer": "L1_Scalp", "missing_views": ["000"], "loaded_count": 0, "fallback": "fitted_scalp",
    }])
    report = op_out["silhouette_fairing"]
    check("fairing_staged_and_persisted",
          report == preview["operation_results"][0]["silhouette_fairing"]
          == json.loads(root["angelo_hair_spec_audit"])["silhouette_fairing"]
          and sgeom.load_spec_from_blend(root)["silhouette_fairing"] == prog_spec["silhouette_fairing"])
    check("fairing_reports_lock_and_sheet",
          report["locks"] == 2 and report["strands"] == 3 and 0 < report["max_shift_mm"] <= 3.001
          and report["worst_after_deg"] < report["worst_before_deg"]
          and {m["id"] for m in report["worst"]} == {"P_L5_01", "P_Sheet"}
          and "hard_gates" in op_out and "silhouette_smoothness" in op_out)

    # Verify swept-back hairline root anchor (ponytail/bun temple gather) stays flat & perpendicular to flow on BOTH sides!
    from angelo_agent import hair_sculpt_spec_parting as spart
    sph = bpy.data.objects.get("ProgHead")
    sbvh = core.build_world_bvh(sph)
    ref_c = Vector((0.0, 0.0, 0.12))
    for side_tag, sgn in (("left", -1.0), ("right", 1.0)):
        rp = Vector((sgn * 0.082, -0.056, 0.145))
        mid = Vector((sgn * 0.072, 0.015, 0.178))
        rf = spart.compute_root_anchor_frame("hairline", None, sbvh, ref_c, {"hairline_tuck_mm": 1.0}, {}, mid_ctr=mid, root_pt=rp)
        u_vec = (rf["p1"] - rf["p0"]).normalized()
        flow_u = (mid - rp).normalized()
        check(f"swept_hairline_root_perp_flow_{side_tag}", abs(u_vec.dot(flow_u)) < 0.35)
        check(f"swept_hairline_root_tangent_scalp_{side_tag}", abs(u_vec.dot(rf["n_mid"])) < 0.35)

    bpy.ops.ed.undo_push(message="after hair spec")
    bpy.ops.ed.undo()
    check("staged_hair_spec_undo_releases_sheet_and_root",
          set(bpy.data.objects.keys()) == objects_before and set(bpy.data.meshes.keys()) == meshes_before)


test_inverted_normal_collider_pushes_outward()
test_multi_collider_root_exempt_and_rigid_rings()
test_tip_safe_anime_outline_on_razor_hair_and_cube()
test_neck_trim_framing_layer_shell_pole_and_head_dome_shader()
test_human_artist_live_mirror_scissors_branch_extras_crown_brush()
test_phase3_mesh_brush_editmode_shapekey_profile_editor_inspect_and_loop_disc()
test_declarative_spec_runner_scalp_stroke_curl_and_audit()

print("ANGELO_HAIR_UPGRADES_TEST_OK", json.dumps({
    "count": len(checks),
    "checks": checks,
    "metrics": metrics,
    "paid_requests": 0,
}))
