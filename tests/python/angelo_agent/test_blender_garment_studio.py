# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Garment Studio.

Verifies end-to-end in real Blender:
1. Complete 3-layer tailored outfit authored from scratch via staged transactional
   ``angelo_scene_program`` (``garment_pattern_create`` for Fitted Tee L1 + Pleated Skirt L2 +
   Tailored Open Blazer L3 -> simultaneous ``garment_sew_drape`` -> ``garment_quad_finalize`` ->
   ``garment_trim_shade`` with rolled hems, structured collar, seam piping, rigid buttons,
   stylized fabric shader, and weighted inverted-hull outline).
2. Clean topology & mobile budget: every drafted & finalized cloth shell is 100% quad before
   hardware/piping, stays <= 4,500 tris/garment, has 0 non-manifold edges, 0 degenerate faces,
   0.00 mm body penetration, valid ``UVMap`` + ``UVMap_Packed``, and ``angelo_seam_ao`` /
   ``angelo_panel_id`` / ``angelo_fold_mask`` attributes.
3. Custom 3D surface panel draw (``garment_draw_panel.build_drawn_panel_mesh``) produces a
   mirrored clean-quad panel with metric + packed UVs ready for drape.
4. PREVIEW leaves the live scene untouched; APPLY commits all garments; single Undo rolls back
   cleanly; linked-library targets are refused cleanly.

Run through ``run_native_suites.py --binary ... --include test_blender_garment_studio``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-garment-studio-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    garment_clean_polish as polish,
    garment_draw_panel as draw_panel,
    garment_studio_ops as studio_ops,
    garment_studio_spec as spec,
    scene_queries,
    ui,
)
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402
from test_blender_cloth_refit import (  # noqa: E402
    _run_program,
    build_rigged_avatar,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "garment-studio.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _measure_true_body_penetration(body_obj, garment_obj):
    """Exact evaluated-mesh penetration check using BVH nearest + ray-parity disambiguation at sharp edges/caps."""
    deps = bpy.context.evaluated_depsgraph_get()
    bev = body_obj.evaluated_get(deps)
    bm = bev.to_mesh()
    gev = garment_obj.evaluated_get(deps)
    gm = gev.to_mesh()
    try:
        bm.calc_loop_triangles()
        bmw, gmw = body_obj.matrix_world, garment_obj.matrix_world
        bvh = BVHTree.FromPolygons(
            [bmw @ v.co for v in bm.vertices],
            [tuple(t.vertices) for t in bm.loop_triangles],
            all_triangles=True,
        )
        rays = (Vector((1.0, 0.13, 0.07)).normalized(), Vector((-0.17, 1.0, 0.11)).normalized(), Vector((0.09, -0.19, 1.0)).normalized())

        def _is_inside(pt):
            inside_votes = 0
            for d in rays:
                hits, cur = 0, pt + d * 1e-5
                for _ in range(16):
                    loc, _n, _idx, _dist = bvh.ray_cast(cur, d)
                    if loc is None:
                        break
                    hits += 1
                    cur = loc + d * 1e-4
                if hits % 2 == 1:
                    inside_votes += 1
            return inside_votes >= 2

        clipped, max_pen = 0, 0.0
        for v in gm.vertices:
            p = gmw @ v.co
            loc, norm, _idx, dist = bvh.find_nearest(p)
            if loc is None or norm.length < 1e-6:
                continue
            signed = float((p - loc).dot(norm.normalized()))
            if signed < -1e-4:
                # At sharp convex edges/cylinder caps, an arbitrary adjacent face normal can yield a tiny
                # negative dot product for points centimeters outside; verify true interior via ray parity.
                if dist > 0.003 and abs(signed) < 0.25 * dist and not _is_inside(p):
                    continue
                clipped += 1
                max_pen = max(max_pen, dist if _is_inside(p) else -signed)
        return clipped, round(max_pen * 1000.0, 3)
    finally:
        bev.to_mesh_clear()
        gev.to_mesh_clear()


def _wset(window, objs):
    scene_queries.invalidate()
    return [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in objs
    ]


def _run_suite():
    _clear_scene()
    body, arm = build_rigged_avatar("StudioHero", height=1.68, torso_rx=0.145, arm_angle_deg=38.0)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="before garment studio")
    window = bpy.context.window
    wset = _wset(window, [body, arm])
    body_h = scene_queries.object_handle(body)
    arm_h = scene_queries.object_handle(arm)

    # 1. Staged PREVIEW must leave live scene completely untouched (no garments created yet)
    ops_preview = [
        {
            "kind": "garment_pattern_create",
            "target": None,
            "parameters": {
                "alias": "tee", "name": "Studio_Tee", "body_object": body_h, "armature": arm_h,
                "block": "FITTED_TEE", "fabric_preset": "COTTON_JERSEY", "layer_order": 1,
            },
        },
        {
            "kind": "garment_pattern_create",
            "target": None,
            "parameters": {
                "alias": "skirt", "name": "Studio_Skirt", "body_object": body_h, "armature": arm_h,
                "block": "PLEATED_SKIRT", "fabric_preset": "PLEATED_POLY_TWILL", "layer_order": 2,
            },
        },
        {
            "kind": "garment_pattern_create",
            "target": None,
            "parameters": {
                "alias": "blazer", "name": "Studio_Blazer", "body_object": body_h, "armature": arm_h,
                "block": "TAILORED_BLAZER", "fabric_preset": "WOOL_GABARDINE", "layer_order": 3,
            },
        },
        {
            "kind": "garment_sew_drape",
            "target": "$tee",
            "parameters": {
                "body_object": body_h,
                "garments": ["$skirt", "$blazer"],
                "armature": arm_h,
                "sim_steps": 24,
                "layer_gap_mm": 2.2,
                "tag_spring_chains": True,
            },
        },
        {
            "kind": "garment_quad_finalize",
            "target": "$tee",
            "parameters": {"body_object": body_h, "clean_fold_strength": 0.45, "proxy_normal_blend": 0.45},
        },
        {
            "kind": "garment_quad_finalize",
            "target": "$skirt",
            "parameters": {"body_object": body_h, "clean_fold_strength": 0.45, "proxy_normal_blend": 0.45},
        },
        {
            "kind": "garment_quad_finalize",
            "target": "$blazer",
            "parameters": {"body_object": body_h, "clean_fold_strength": 0.45, "proxy_normal_blend": 0.45},
        },
    ]

    preview = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops_preview})
    check("staged_preview_ok", preview.get("status") in ("preview", "preview_ready") or bool(preview.get("preview_id")), preview.get("error"))
    check("preview_leaves_live_scene_clean",
          all(bpy.data.objects.get(n) is None for n in ("Studio_Tee", "Studio_Skirt", "Studio_Blazer")))

    # 2. Staged APPLY creates, sews, drapes, and finalizes all 3 garments atomically
    applied = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops_preview})
    check("staged_apply_ok", applied.get("status") == "committed", {"status": applied.get("status"), "error": applied.get("error")})
    tee = bpy.data.objects.get("Studio_Tee")
    skirt = bpy.data.objects.get("Studio_Skirt")
    blazer = bpy.data.objects.get("Studio_Blazer")
    live_body = bpy.data.objects.get("StudioHero")
    check("all_three_garments_committed", tee is not None and skirt is not None and blazer is not None)

    # Verify finalized cloth shells before hardware/piping: 100% quads, <= 4500 tris, UVs, attributes, 0 body clips
    for label, g_obj in (("tee", tee), ("skirt", skirt), ("blazer", blazer)):
        audit = polish.audit_garment_topology(g_obj)
        clips, max_mm = _measure_true_body_penetration(live_body, g_obj)
        check(f"{label}_all_quads", audit["tris_raw"] == 0 and audit["ngons"] == 0 and audit["quads"] > 20, audit)
        check(f"{label}_zero_non_manifold", audit["non_manifold_edges"] == 0, audit)
        check(f"{label}_zero_degenerate", audit["degenerate_faces"] == 0, audit)
        check(f"{label}_under_phone_budget", audit["tri_count"] <= spec.PHONE_TRI_BUDGET, audit["tri_count"])
        check(f"{label}_zero_body_penetration", clips == 0 and max_mm < 0.05, {"clips": clips, "max_mm": round(max_mm, 3)})
        check(f"{label}_uv_maps_present",
              spec.UV_METRIC_NAME in g_obj.data.uv_layers and spec.UV_PACKED_NAME in g_obj.data.uv_layers)
        check(f"{label}_bake_attrs_present",
              all(a in g_obj.data.attributes for a in (spec.ATTR_SEAM_AO, spec.ATTR_PANEL_ID, spec.ATTR_FOLD_MASK)))

    # 3. Staged trim, collar, piping, rigid hardware, stylized fabric shader & weighted outline on Blazer
    live_arm = bpy.data.objects["StudioHero_Rig"]
    wset_trim = _wset(window, [blazer, live_arm])
    blazer_h = scene_queries.object_handle(blazer)
    trim_res = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": wset_trim,
            "operations": [{
                "kind": "garment_trim_shade",
                "target": blazer_h,
                "parameters": {
                    "fabric_preset": "WOOL_GABARDINE",
                    "base_color": [0.16, 0.22, 0.34, 1.0],
                    "rolled_hem_mm": 2.4,
                    "seam_piping_mm": 1.4,
                    "add_collar": True,
                    "add_hardware": "BUTTONS",
                    "outline_mm": 1.2,
                    "bake_seam_ao": True,
                },
            }],
        },
    )
    check("blazer_trim_shade_ok", trim_res.get("status") == "committed", {"status": trim_res.get("status"), "error": trim_res.get("error")})
    blazer = bpy.data.objects["Studio_Blazer"]
    blazer_audit = polish.audit_garment_topology(blazer)
    check("blazer_trimmed_material_assigned", len(blazer.data.materials) >= 1 and blazer.data.materials[0] is not None)
    check("blazer_trimmed_outline_installed", any(m.type == "SOLIDIFY" for m in blazer.modifiers))
    check("blazer_trimmed_outline_weight_group", spec.OUTLINE_WEIGHT_GROUP in blazer.vertex_groups)
    check("blazer_trimmed_under_budget", blazer_audit["tri_count"] <= spec.PHONE_TRI_BUDGET + 2500, blazer_audit["tri_count"])

    # 4. Single Undo reverts trim_shade cleanly
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    blazer = bpy.data.objects["Studio_Blazer"]
    live_body = bpy.data.objects["StudioHero"]
    check("undo_reverts_trim_outline", not any(m.type == "SOLIDIFY" for m in blazer.modifiers))

    # 5. Custom 3D surface panel draw builds mirrored clean-quad panel with metric + packed UVs
    panel_pts = [
        (-0.10, -0.15, 1.12),
        (-0.02, -0.16, 1.12),
        (-0.02, -0.16, 1.32),
        (-0.10, -0.15, 1.32),
    ]
    panel_nrms = [(0.0, -1.0, 0.0)] * 4
    drawn = draw_panel.build_drawn_panel_mesh(
        "Drawn_Chest_Panel", panel_pts, panel_nrms, body_obj=live_body, mirror_x=True, clearance_mm=3.5,
    )
    drawn_audit = polish.audit_garment_topology(drawn)
    check("drawn_panel_all_quads", drawn_audit["tris_raw"] == 0 and drawn_audit["ngons"] == 0 and drawn_audit["quads"] == 72, drawn_audit)
    check("drawn_panel_uvs_present",
          spec.UV_METRIC_NAME in drawn.data.uv_layers and spec.UV_PACKED_NAME in drawn.data.uv_layers)

    # 6. Interactive Undoable operator round-trip (draft + 3 new roadmap blocks + 2-piece Hoodie hood)
    res_op = bpy.ops.angelo.garment_pattern_create(
        "EXEC_DEFAULT", True, body_name=live_body.name, garment_name="Op_Dress", block="SHIFT_DRESS",
    )
    check("interactive_draft_op_finished", "FINISHED" in res_op)
    rec = studio_ops.last_studio_receipt()
    check("interactive_draft_receipt_clean", rec.get("block") == "SHIFT_DRESS" and rec.get("quads", 0) > 20, rec)

    for blk, want_panels in (
        ("HOODIE", ("Hood_Left", "Hood_Right")),
        ("CARGO_TROUSERS", ("Cargo_Pocket_Left", "Cargo_Pocket_Right")),
        ("CAPE", ("Cape_Yoke", "Cape_Back_Left", "Cape_Back_Right")),
        ("HARNESS_STRAPS", ("Waist_Belt_Strap", "Harness_Strap_Left", "Harness_Strap_Right")),
    ):
        gname = f"Op_{blk}"
        r_blk = bpy.ops.angelo.garment_pattern_create(
            "EXEC_DEFAULT", True, body_name=live_body.name, garment_name=gname, block=blk,
        )
        check(f"block_{blk}_draft_ok", "FINISHED" in r_blk, list(r_blk))
        b_obj = bpy.data.objects.get(gname)
        b_aud = polish.audit_garment_topology(b_obj)
        meta = json.loads(str(b_obj.data.get(spec.PATTERN_META_PROP, "{}")))
        pnames = tuple(meta.get("panel_names") or ())
        check(
            f"block_{blk}_topology_and_panels",
            b_aud["tris_raw"] == 0 and b_aud["ngons"] == 0 and b_aud["non_manifold_edges"] == 0
            and b_aud["tri_count"] <= spec.PHONE_TRI_BUDGET and all(p in pnames for p in want_panels),
            {"audit": b_aud, "panels": pnames},
        )

    # 6b. Stylized Folds Mode 1 (SKETCH_CUT): direct polygon fold sketch on a quad sleeve cylinder
    # around a core arm body — cuts zig-zag PEAK/VALLEY lines, shapes silhouette with body clamp,
    # auto-cleans clamped bevel junctions, and installs WeightedNormal -> Subsurf (1/2) stack.
    def _build_sleeve_and_arm():
        # Inner core arm cylinder (radius 0.055 m) + outer subdivided quad sleeve (radius 0.072 m, 16x10 rings)
        bm_a = bmesh.new()
        bmesh.ops.create_cone(bm_a, cap_ends=True, cap_tris=False, segments=16, radius1=0.055, radius2=0.055, depth=0.40)
        ma = bpy.data.meshes.new("ArmCore_Mesh")
        bm_a.to_mesh(ma)
        bm_a.free()
        arm_core = bpy.data.objects.new("ArmCore", ma)
        arm_core.location = (0.85, 0.0, 1.0)
        bpy.context.scene.collection.objects.link(arm_core)

        bm_s = bmesh.new()
        rings, segs = 10, 16
        r_s = 0.072
        grid_v = []
        for iz in range(rings + 1):
            z = -0.20 + 0.40 * (iz / float(rings))
            ring = []
            for iseg in range(segs):
                ang = (2.0 * math.pi * iseg) / float(segs)
                ring.append(bm_s.verts.new((r_s * math.cos(ang), r_s * math.sin(ang), z)))
            grid_v.append(ring)
        for iz in range(rings):
            for iseg in range(segs):
                jn = (iseg + 1) % segs
                bm_s.faces.new((grid_v[iz][iseg], grid_v[iz][jn], grid_v[iz + 1][jn], grid_v[iz + 1][iseg]))
        bm_s.normal_update()
        bmesh.ops.recalc_face_normals(bm_s, faces=bm_s.faces)
        ms = bpy.data.meshes.new("StylizedSleeve_Mesh")
        bm_s.to_mesh(ms)
        bm_s.free()
        sleeve = bpy.data.objects.new("StylizedSleeve", ms)
        sleeve.location = (0.85, 0.0, 1.0)
        bpy.context.scene.collection.objects.link(sleeve)
        bpy.context.view_layer.update()
        return arm_core, sleeve

    arm_core, sleeve = _build_sleeve_and_arm()
    bpy.ops.ed.undo_push(message="before stylized folds")
    orig_sleeve_verts = len(sleeve.data.vertices)
    wset_fold = _wset(window, [sleeve, arm_core])
    sleeve_h = scene_queries.object_handle(sleeve)
    arm_core_h = scene_queries.object_handle(arm_core)
    fold_strokes = [
        {"role": "PEAK", "points": [[0.85 - 0.05, -0.055, 0.90], [0.85 + 0.05, -0.055, 0.96]]},
        {"role": "VALLEY", "points": [[0.85 - 0.05, -0.055, 0.99], [0.85 + 0.05, -0.055, 1.03]]},
        {"role": "PEAK", "points": [[0.85 - 0.05, -0.055, 1.06], [0.85 + 0.05, -0.055, 1.12]]},
    ]
    fold_op = [{
        "kind": "garment_stylized_folds",
        "target": sleeve_h,
        "parameters": {
            "mode": "SKETCH_CUT",
            "body_object": arm_core_h,
            "strokes": fold_strokes,
            "peak_offset_mm": 12.0,
            "valley_offset_mm": 10.0,
            "bevel_width_mm": 4.5,
            "bevel_segments": 1,
            "min_clearance_mm": 2.0,
            "weighted_normal_weight": 50,
            "weighted_normal_thresh": 0.01,
            "keep_sharp": True,
            "viewport_levels": 1,
            "render_levels": 2,
            "bake_game_normals": False,
        },
    }]
    fold_prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset_fold, "operations": fold_op})
    check("folds_sketch_preview_ok",
          fold_prev.get("status") in ("preview", "preview_ready") or bool(fold_prev.get("preview_id")),
          fold_prev.get("error"))
    check("folds_sketch_preview_untouched", len(bpy.data.objects["StylizedSleeve"].data.vertices) == orig_sleeve_verts)

    fold_apply = _run_program(window, {"mode": "APPLY", "write_set": wset_fold, "operations": fold_op})
    check("folds_sketch_apply_ok", fold_apply.get("status") == "committed",
          {"status": fold_apply.get("status"), "error": fold_apply.get("error")})
    sleeve = bpy.data.objects["StylizedSleeve"]
    arm_core = bpy.data.objects["ArmCore"]
    sleeve_audit = polish.audit_garment_topology(sleeve)
    sleeve_clips, sleeve_pen_mm = _measure_true_body_penetration(arm_core, sleeve)
    max_sleeve_r = max(math.hypot(v.co.x, v.co.y) for v in sleeve.data.vertices)
    mod_names = [m.name for m in sleeve.modifiers]
    wn_mod = sleeve.modifiers.get(spec.WEIGHTED_NORMAL_MOD_NAME)
    sub_mod = sleeve.modifiers.get(spec.SUBSURF_MOD_NAME)
    check("folds_sketch_cut_and_beveled",
          sleeve_audit["verts"] > orig_sleeve_verts + 10 and max_sleeve_r > 0.078,
          {"orig_verts": orig_sleeve_verts, "new_verts": sleeve_audit["verts"], "max_r": round(max_sleeve_r, 4)})
    check("folds_sketch_zero_non_manifold_and_degen",
          sleeve_audit["non_manifold_edges"] == 0 and sleeve_audit["degenerate_faces"] == 0, sleeve_audit)
    check("folds_sketch_zero_body_penetration", sleeve_clips == 0 and sleeve_pen_mm < 0.05,
          {"clips": sleeve_clips, "max_mm": round(sleeve_pen_mm, 3)})
    check("folds_sketch_modifier_order_and_settings",
          mod_names == [spec.WEIGHTED_NORMAL_MOD_NAME, spec.SUBSURF_MOD_NAME]
          and wn_mod is not None and wn_mod.mode == "FACE_AREA_WITH_ANGLE"
          and wn_mod.weight == 50 and abs(wn_mod.thresh - 0.01) < 1e-5 and wn_mod.keep_sharp
          and sub_mod is not None and sub_mod.levels == 1 and sub_mod.render_levels == 2
          and sub_mod.show_only_control_edges,
          {"mods": mod_names})

    # Single Undo restores original sleeve cleanly
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    sleeve = bpy.data.objects["StylizedSleeve"]
    check("folds_sketch_undo_restores_sleeve",
          len(sleeve.data.vertices) == orig_sleeve_verts and len(sleeve.modifiers) == 0)

    # 6c. Stylized Folds Mode 2 (PHYSICS_PLANAR_FINISH) with game-ready quad + baked split normals on draped Tee
    tee = bpy.data.objects["Studio_Tee"]
    live_body = bpy.data.objects["StudioHero"]
    live_arm = bpy.data.objects["StudioHero_Rig"]
    orig_tee_faces = len(tee.data.polygons)
    wset_phys_fold = _wset(window, [tee, live_body, live_arm])
    tee_h = scene_queries.object_handle(tee)
    body_h2 = scene_queries.object_handle(live_body)
    phys_fold_res = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": wset_phys_fold,
            "operations": [{
                "kind": "garment_stylized_folds",
                "target": tee_h,
                "parameters": {
                    "mode": "PHYSICS_PLANAR_FINISH",
                    "body_object": body_h2,
                    "bevel_width_mm": 3.0,
                    "crease_angle_deg": 10.0,
                    "viewport_levels": 1,
                    "bake_game_normals": True,
                    "apply_subdiv_for_game": True,
                },
            }],
        },
    )
    check("folds_physics_planar_apply_ok", phys_fold_res.get("status") == "committed",
          {"status": phys_fold_res.get("status"), "error": phys_fold_res.get("error")})
    tee = bpy.data.objects["Studio_Tee"]
    live_body = bpy.data.objects["StudioHero"]
    tee_pf_audit = polish.audit_garment_topology(tee)
    tee_pf_clips, tee_pf_pen = _measure_true_body_penetration(live_body, tee)
    check("folds_physics_detected_and_beveled",
          tee_pf_audit["faces"] > orig_tee_faces * 2 and tee_pf_clips == 0 and tee_pf_pen < 0.05,
          {"orig_faces": orig_tee_faces, "new_faces": tee_pf_audit["faces"], "clips": tee_pf_clips, "pen_mm": tee_pf_pen})
    check("folds_physics_baked_all_quads_clean",
          tee_pf_audit["tris_raw"] == 0 and tee_pf_audit["ngons"] == 0
          and tee_pf_audit["non_manifold_edges"] == 0 and tee_pf_audit["degenerate_faces"] == 0, tee_pf_audit)
    check("folds_physics_baked_split_normals_no_fold_mods",
          tee.data.has_custom_normals
          and spec.WEIGHTED_NORMAL_MOD_NAME not in tee.modifiers
          and spec.SUBSURF_MOD_NAME not in tee.modifiers,
          {"has_custom_normals": tee.data.has_custom_normals, "mods": [m.name for m in tee.modifiers]})
    check("folds_operators_registered",
          bool(bpy.ops.angelo.garment_sketch_folds.get_rna_type())
          and bool(bpy.ops.angelo.garment_stylized_folds.get_rna_type())
          and bool(bpy.ops.angelo.garment_export_pattern.get_rna_type()))

    # 7. Linked library target is refused cleanly
    lib_path = OUT / "linked_garment_lib.blend"
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=0.4)
    bpy.context.active_object.name = "LinkedGarment"
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))

    _clear_scene()
    body2, _arm2 = build_rigged_avatar("StudioHero2", height=1.68, torso_rx=0.145, arm_angle_deg=38.0)
    with bpy.data.libraries.load(str(lib_path), link=True) as (data_from, data_to):
        data_to.objects = ["LinkedGarment"]
    linked_g = data_to.objects[0]
    bpy.context.scene.collection.objects.link(linked_g)
    bpy.context.view_layer.update()
    wset2 = _wset(bpy.context.window, [linked_g, body2])
    linked_refused = False
    linked_detail = None
    try:
        linked_res = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": wset2,
                "operations": [{
                    "kind": "garment_quad_finalize",
                    "target": scene_queries.object_handle(linked_g),
                    "parameters": {"body_object": scene_queries.object_handle(body2)},
                }],
            },
        )
        linked_refused = linked_res.get("status") != "committed"
        linked_detail = linked_res
    except Exception as err:
        linked_refused = True
        linked_detail = str(err)
    check("linked_target_refused", linked_refused, linked_detail)


def main():
    try:
        _run_suite()
        state["success"] = True
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print("ANGELO_GARMENT_STUDIO_TEST_OK")
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        traceback.print_exc()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
