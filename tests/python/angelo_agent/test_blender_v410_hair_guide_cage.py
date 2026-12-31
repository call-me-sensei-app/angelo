# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E & adversarial verification for Coupled 6-Group Hair Guide Cage."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json, math, tempfile, traceback, types
from pathlib import Path
import addon_utils, bmesh, bpy, numpy as np
from mathutils import Euler, Vector

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v410-hair-guide-cage-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "hair-guide-cage.json"
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import action_v400_registry, hair_card_build, hair_card_studio_spec, hair_lock_patch, hair_multiview_program, hair_ui, refusal_codes, ui  # noqa: E402
from angelo_agent.studios.hair_salon import guide_cage_spec as gcs, ops as salon_ops, spec as hss  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
if not hasattr(bpy.types, "ANGELO_OT_hair_guide_cage_build"):
    hair_ui.register()


from hair_guide_cage_fixtures import (  # noqa: E402
    _create_anime_mannequin_head, _count_zero_area_uv_faces, _expect_err, _verify_4view_png,
    check_conversion_guards, check_hide_journal, check_mesh_clearance, check_dye_targets,
)


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True); scene = bpy.context.scene
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "hair_guide_cage_e2e.blend"))
    head = _create_anime_mannequin_head(scene)
    # Attach a user child (eye) to AnimeHead to prove BUILD(target="AnimeHead") NEVER deletes user children!
    eye_m = bpy.data.meshes.new("UserEye_L")
    bm = bmesh.new(); bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.012); bm.to_mesh(eye_m); bm.free()
    eye_obj = bpy.data.objects.new("UserEye_L", eye_m); eye_obj.parent = head; scene.collection.objects.link(eye_obj)
    bpy.context.view_layer.objects.active = head; head.select_set(True); checks = {}
    # 1. Read-only GUIDE_CAGE_INSPECT + ownership safety checks
    insp0 = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_INSPECT"}})
    assert insp0["ok"] and not insp0["has_guide_cage"] and len(insp0["presets"]) == 6 and len(insp0["bounds"]["groups"]) == 6
    _expect_err(refusal_codes.RefusalError, lambda: salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_BUILD", "head_object": head.name, "root_name": head.name}}), "VALIDATION")
    res_safe = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_BUILD", "target": head.name, "emit_mode": "GUIDES_ONLY"}})
    assert res_safe["root_object"] == "AnimeHead_HairGuideCage" and "UserEye_L" in scene.objects and scene.objects["UserEye_L"].parent == head
    checks["ownership_safety"] = {"root": res_safe["root_object"], "eye_preserved": True}

    # 2. GUIDE_CAGE_BUILD (ANIME_BOB, GUIDES_ONLY + show_roots) + 4-view sheet
    res_guides = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_BUILD", "head_object": head.name, "root_name": "Cage_Bob", "guide_cage_preset": "ANIME_BOB", "emit_mode": "GUIDES_ONLY", "auto_overlap_order": True, "show_roots": True, "overlay_baseline": False, "guide_cage": {"part_x_mm": -18.84, "root_lift_pct": 100.0}}})
    assert res_guides["ok"] and res_guides["guide_curve_count"] == 37 and res_guides["telemetry"]["overlap_violations_after"] == 0 and res_guides["telemetry"]["scalp_clearance_provenance"] == "evaluated_bvh"
    bob_guides_png = OUT / "01_bob_guides_4view.png"
    r4_1 = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "Cage_Bob", "head_object": head.name, "output_path": str(bob_guides_png), "resolution": 1024}})
    assert r4_1["ok"] and "artifacts" in r4_1 and "details" in r4_1
    checks["bob_guides_4view"] = _verify_4view_png(bob_guides_png, 1024)

    # 3. GUIDE_CAGE_PATCH -> MESH + Hair Card Studio prop + Bound Rig deformation + 0 degenerate UVs + OVAL profile
    res_both = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "head_object": head.name, "emit_mode": "MESH", "emit_target": "BOTH", "use_group_colors": True, "generate_rig": True, "guide_cage": {"layer_spacing_mm": 2.0, "profile": "OVAL"}}})
    assert res_both["ok"] and res_both["lock_mesh_count"] == 37 and res_both["rig_object"]
    root_bob = bpy.data.objects["Cage_Bob"]
    hc_raw = json.loads(root_bob[hair_card_studio_spec.HAIR_CARD_STUDIO_PROP])
    assert isinstance(hc_raw, dict) and "recipe" in hc_raw
    hair_card_studio_spec.validate_recipe(hc_raw["recipe"])
    locks = [c for c in root_bob.children if c.type == "MESH" and c.get("angelo_hair_wall")]
    assert len(locks) == 37
    total_bad_uvs, total_polys, inward_polys = 0, 0, 0
    for lk in locks:
        assert len(lk.data.polygons) > 0 and all(len(p.vertices) == 4 for p in lk.data.polygons)
        total_bad_uvs += _count_zero_area_uv_faces(lk.data)
        verts_co = np.array([(v.co.x, v.co.y, v.co.z) for v in lk.data.vertices], dtype=np.float64)
        for p in lk.data.polygons:
            total_polys += 1
            ri = min(p.vertices) // 8
            ctr = verts_co[ri * 8:(ri + 2) * 8].mean(axis=0)
            if float(np.dot((p.normal.x, p.normal.y, p.normal.z), np.array((p.center.x, p.center.y, p.center.z)) - ctr)) < 0.0:
                inward_polys += 1
    assert total_bad_uvs == 0 and inward_polys == 0, (total_bad_uvs, inward_polys, total_polys)

    # Verify Armature modifier + vertex groups actually deform a lock mesh when bone rotates!
    rig_obj = bpy.data.objects[res_both["rig_object"]]
    assert any(m.type == "ARMATURE" and m.object == rig_obj for m in locks[0].modifiers)
    sample_lock = next(lk for lk in locks if len(lk.vertex_groups) >= 2)
    def _eval_pts(ob):
        bpy.context.view_layer.update(); dg = bpy.context.evaluated_depsgraph_get(); ev = ob.evaluated_get(dg); m = ev.to_mesh()
        pts = np.array([(v.co.x, v.co.y, v.co.z) for v in m.vertices]); ev.to_mesh_clear(); return pts
    pts0, pb = _eval_pts(sample_lock), rig_obj.pose.bones.get(sample_lock.vertex_groups[-1].name); assert pb is not None
    pb.rotation_mode, pb.rotation_euler = "XYZ", Euler((0.45, 0.0, 0.0), "XYZ"); pts1 = _eval_pts(sample_lock); pb.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    rig_deform_mm = float(np.linalg.norm(pts1 - pts0, axis=1).max()) * 1000.0; assert rig_deform_mm > 2.0, rig_deform_mm
    checks["oval_uvs_and_rig_deform_mm"] = round(rig_deform_mm, 2); bob_mesh_png = OUT / "02_bob_mesh_4view.png"
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "Cage_Bob", "head_object": head.name, "output_path": str(bob_mesh_png), "resolution": 1024}})
    checks["bob_mesh_4view"] = _verify_4view_png(bob_mesh_png, 1024)
    # 4. Real mid-build fault-injection atomic rollback + exclusive foreign-owner child protection!
    foreign_m = bpy.data.meshes.new("ForeignOwnedLock"); bm = bmesh.new(); bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.008); bm.to_mesh(foreign_m); bm.free()
    foreign_obj = bpy.data.objects.new("ForeignOwnedLock", foreign_m); foreign_obj.parent = root_bob; scene.collection.objects.link(foreign_obj)
    foreign_obj[gcs.HAIR_GUIDE_OWNER_PROP], foreign_obj[gcs.HAIR_GUIDE_ROLE_PROP], foreign_obj["angelo_hair_wall"], foreign_obj["angelo_hair_lock_id"], foreign_obj["angelo_hair_is_inner"] = "OtherCage", "mesh", True, "cage_bangs_03", 1
    orig_rig_fn, pre_rev = salon_ops._build_bone_rig, json.loads(root_bob[gcs.HAIR_GUIDE_CAGE_PROP])["revision"]
    pre_lock_names = sorted(c.name for c in root_bob.children if c.type == "MESH" and c.get("angelo_hair_wall"))
    salon_ops._build_bone_rig = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("injected mid-build failure"))
    try: _expect_err(RuntimeError, lambda: salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "generate_rig": True, "guide_cage": {"part_x_mm": 22.0}}}))
    finally: salon_ops._build_bone_rig = orig_rig_fn
    assert json.loads(root_bob[gcs.HAIR_GUIDE_CAGE_PROP])["revision"] == pre_rev and sorted(c.name for c in root_bob.children if c.type == "MESH" and c.get("angelo_hair_wall")) == pre_lock_names and "ForeignOwnedLock" in scene.objects and scene.objects["ForeignOwnedLock"].parent == root_bob
    checks["mid_build_rollback_and_foreign_owner"] = {"preserved_locks": len(pre_lock_names), "foreign_safe": True}

    # 5. Sibling guide curve sync + shared Mesh/Curve datablock isolation + Hair Card / Turnaround interop
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "emit_mode": "BOTH", "guide_cage": {"profile": "CRESCENT"}}})
    b_mesh_obj, b_curve_before = bpy.data.objects["Cage_Bob_cage_bangs_03"], bpy.data.objects["Cage_Bob_G_cage_bangs_03"]
    c0_tip, m0_v0 = Vector(b_curve_before.data.splines[0].points[-1].co[:3]), Vector(b_mesh_obj.data.vertices[0].co)
    sh_m_for, sh_c_for = bpy.data.objects.new("ForeignSharedMesh", b_mesh_obj.data), bpy.data.objects.new("ForeignSharedCurve", b_curve_before.data)
    lp_res = hair_lock_patch.apply_in_place_lock_patches(scene, root_bob, [{"op": "update_lock", "lock_id": "cage_bangs_03", "shift_mm": [0.0, -10.0, 4.0]}])
    assert lp_res["patched_locks"] == ["Cage_Bob_cage_bangs_03"] and b_mesh_obj.data != sh_m_for.data and b_curve_before.data != sh_c_for.data
    assert (Vector(sh_m_for.data.vertices[0].co) - m0_v0).length < 1e-6 and (Vector(sh_c_for.data.splines[0].points[-1].co[:3]) - c0_tip).length < 1e-6
    _sm_d, _sc_d = sh_m_for.data, sh_c_for.data
    bpy.data.objects.remove(sh_m_for, do_unlink=True); bpy.data.objects.remove(sh_c_for, do_unlink=True); bpy.data.meshes.remove(_sm_d); bpy.data.curves.remove(_sc_d)
    c1_tip = Vector(bpy.data.objects["Cage_Bob_G_cage_bangs_03"].data.splines[0].points[-1].co[:3])
    assert (c1_tip - c0_tip).length > 0.008, "Sibling guide curve did not sync with lock patch!"
    # Foreign-owned child + linked duplicate mesh/material survive lock_patch, ZONE_DYE & turnaround!
    assert "ForeignOwnedLock" in scene.objects and scene.objects["ForeignOwnedLock"].parent == root_bob
    owned_sb = [c for c in root_bob.children if c.type == "MESH" and c.get("angelo_hair_is_inner") and c.name != "ForeignOwnedLock"][-1]
    sh_mat = owned_sb.data.materials[0]
    sh_obj = bpy.data.objects.new("SharedForeign", owned_sb.data)
    sh_obj.parent, sh_obj[gcs.HAIR_GUIDE_OWNER_PROP], sh_obj["angelo_hair_wall"] = root_bob, "OtherCage", True
    scene.collection.objects.link(sh_obj)
    check_dye_targets(scene, root_bob, sh_obj)
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "Cage_Bob", "dye_zone": "INNER", "dye_rgb": [0.2, 0.8, 0.9], "bleach_stage": 1}})
    assert bpy.data.objects["ForeignOwnedLock"].data.color_attributes.get("angelo_salon_dye") is None
    assert sh_obj.data.color_attributes.get("angelo_salon_dye") is None and owned_sb.data != sh_obj.data
    assert not any(n.type == "ATTRIBUTE" and n.attribute_name == "angelo_salon_dye" for n in sh_mat.node_tree.nodes)
    bpy.data.objects.remove(sh_obj, do_unlink=True)
    from angelo_agent.studios.hair_salon import guide_cage_scene as gcsn
    assert gcsn.is_owned_child(bpy.data.objects["Cage_Bob_cage_bangs_03"], "__angelo_copy_a137dead_Cage_Bob") and not gcsn.is_owned_child(bpy.data.objects["ForeignOwnedLock"], "__angelo_copy_a137dead_Cage_Bob")
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "Cage_Bob", "dye_zone": "RESET"}})
    pub_bob = hair_multiview_program._resolve_required_live_objs(None, scene, lambda _st, sc, ref: sc.objects.get(ref), ["Cage_Bob"], "target")
    assert all(o.name != "ForeignOwnedLock" for o in pub_bob), "Foreign-owned child leaked into turnaround!"
    bpy.data.objects.remove(bpy.data.objects["ForeignOwnedLock"], do_unlink=True)
    # Phase-A rollback on mixed batch (valid update + invalid add thickness_mm) leaves geometry & spec JSON untouched!
    _pre_v0, _pre_spec, _pre_om = Vector(b_mesh_obj.data.vertices[0].co), root_bob["angelo_hair_spec_json"], {m.name for m in bpy.data.meshes if m.users == 0}
    _expect_err((ValueError, TypeError), lambda: hair_lock_patch.apply_in_place_lock_patches(scene, root_bob, [{"op": "update_lock", "lock_id": "cage_bangs_03", "shift_mm": [0.0, -25.0, 0.0]}, {"op": "add_lock", "layer": "L2_Primary", "lock": {"id": "bad_thick", "thickness_mm": "nan_bad", "points_xyz": [[0, 0, 1.5], [0, 0, 1.4]]}}]))
    assert (Vector(b_mesh_obj.data.vertices[0].co) - _pre_v0).length < 1e-6 and root_bob["angelo_hair_spec_json"] == _pre_spec
    assert not [m.name for m in bpy.data.meshes if m.users == 0 and m.name not in _pre_om] and not [c.name for c in bpy.data.curves if c.users == 0]
    # Hair Card extract_external_guides works on Guide Cage EMPTY root AND ignores foreign-owned guide curves!
    fc = bpy.data.curves.new("ForeignCurveData", "CURVE"); fsp = fc.splines.new("POLY"); fsp.points.add(1); fsp.points[1].co = (0, 0, 1, 1)
    fco = bpy.data.objects.new("ForeignOwnedCurve", fc); fco.parent = root_bob; fco[gcs.HAIR_GUIDE_OWNER_PROP], fco[gcs.HAIR_GUIDE_ROLE_PROP] = "OtherCage", "guide"; scene.collection.objects.link(fco)
    head.data.calc_loop_triangles(); hv = np.array([(head.matrix_world @ v.co) for v in head.data.vertices], dtype=np.float64); ht = np.array([tuple(t.vertices) for t in head.data.loop_triangles], dtype=np.int32)
    ext_guides = hair_card_build.extract_external_guides(root_bob, hv, ht); assert len(ext_guides) == 37, len(ext_guides)
    bpy.data.objects.remove(fco, do_unlink=True); bpy.data.curves.remove(fc); checks["curve_sync_and_interop"] = {"extracted_guides": len(ext_guides)}

    # 6. HIME_CUT guides with translucent baseline ghost overlay -> 4-view sheet
    res_hime = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "head_object": head.name, "guide_cage_preset": "HIME_CUT", "emit_mode": "GUIDES_ONLY", "overlay_baseline": True, "show_roots": False, "group_visibility": {"SIDE_L2": True}}})
    assert res_hime["telemetry"]["overlap_violations_after"] == 0 and res_hime["telemetry"]["baseline_delta_rms_mm"] > 40.0
    assert len([c for c in root_bob.children if c.get(gcs.HAIR_GUIDE_ROLE_PROP) == "baseline_ghost"]) == 37
    hime_png = OUT / "03_hime_overlay_baseline_4view.png"
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "Cage_Bob", "head_object": head.name, "output_path": str(hime_png), "resolution": 1024}})
    checks["hime_overlay_4view"] = _verify_4view_png(hime_png, 1024)

    # 7. WOLF_SHAG + Salon bun + ornament + Zone Dye persistence across subsequent GUIDE_CAGE_PATCH!
    res_wolf = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {
        "operation": "GUIDE_CAGE_BUILD", "target": "Cage_Bob", "root_name": "Cage_Bob", "head_object": head.name,
        "guide_cage_preset": "WOLF_SHAG", "emit_mode": "MESH", "use_group_colors": False, "steps": [
            {"step_id": "tie_half", "kind": "tie", "zone": "top", "anchor": "half_up", "group": "group:top"},
            {"step_id": "bun_half", "kind": "bun", "zone": "group:top", "anchor": "half_up",
             "turns": 2.4, "radius_hu": 0.12, "extensions": 5},
            {"step_id": "pin_gold", "kind": "ornament", "anchor": "half_up", "ornament_kind": "HAIRPIN"},
        ],
    }})
    assert res_wolf["telemetry"]["min_frame_outward_dot"] < 0
    checks["updo_mesh_clearance"] = check_mesh_clearance(head, root_bob, res_wolf["telemetry"])
    assert res_wolf["ok"] and res_wolf["ornament_count"] == 1
    assert res_wolf["details"]["telemetry"]["telemetry_source"] == "post_salon_guides" and res_wolf["details"]["telemetry"]["audited_strand_count"] > 37
    res_dye = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "Cage_Bob", "dye_zone": "INNER", "dye_rgb": [0.95, 0.36, 0.62], "bleach_stage": 2}})
    assert res_dye["ok"]
    # Patch after ZONE_DYE: pink dye & ornament MUST persist (no pitch-black material!)
    res_post_dye = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "guide_cage": {"layer_spacing_mm": 3.0}}}); assert res_post_dye["ornament_count"] == 1
    inner_lock = next(c for c in root_bob.children if c.type == "MESH" and c.get("angelo_hair_is_inner")); col_attr = inner_lock.data.color_attributes.get("angelo_salon_dye"); assert col_attr is not None and tuple(col_attr.data[0].color)[0] > 0.45
    wolf_png = OUT / "04_wolf_salon_bun_4view.png"; salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "Cage_Bob", "head_object": head.name, "output_path": str(wolf_png), "resolution": 1024}}); checks["wolf_salon_4view"] = _verify_4view_png(wolf_png, 1024)

    # 7b. ZONE_DYE(RESET) -> GUIDE_CAGE_PATCH must NOT resurrect dye!
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "Cage_Bob", "dye_zone": "RESET"}})
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "guide_cage": {"layer_spacing_mm": 2.5}}})
    inner_after_rst = next(c for c in root_bob.children if c.type == "MESH" and c.get("angelo_hair_is_inner"))
    assert inner_after_rst.data.color_attributes.get("angelo_salon_dye") is None, "RESET dye resurrected on PATCH!"

    # 7c. BLOW_DRY on Guide Cage root preserves curves, rig & collection while sweeping hair!
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "emit_mode": "BOTH", "generate_rig": True}})
    pre_bd_tip = Vector(bpy.data.objects["Cage_Bob_G_cage_side_l2_00"].data.splines[0].points[-1].co[:3])
    bd_res = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "BLOW_DRY", "target": "Cage_Bob", "head_object": head.name, "airflow_dir": [1.0, 0.2, 0.1], "airflow_strength": 1.2, "airflow_radius": 0.6}})
    assert bd_res["ok"] and bd_res["guide_curve_count"] == 37 and bd_res["rig_object"]
    post_bd_tip = Vector(bpy.data.objects["Cage_Bob_G_cage_side_l2_00"].data.splines[0].points[-1].co[:3])
    assert (post_bd_tip - pre_bd_tip).length > 0.005, "BLOW_DRY did not move Guide Cage curves!"
    checks["reset_dye_and_blow_dry_cage"] = {"moved_mm": round((post_bd_tip - pre_bd_tip).length * 1000.0, 2)}

    # 8. Rotated (+90 deg Z) head + foreground distractor cube isolation in 4-view!
    rot_head = _create_anime_mannequin_head(scene, name="RotatedHead")
    rot_head.location, rot_head.rotation_euler = Vector((1.5, 0.0, 0.0)), Euler((0.0, 0.0, math.pi * 0.5), "XYZ")
    bpy.context.view_layer.update()
    res_rot = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_BUILD", "head_object": rot_head.name, "root_name": "Cage_Rotated", "guide_cage_preset": "ANIME_BOB", "emit_mode": "BOTH"}})
    assert res_rot["telemetry"]["overlap_violations_after"] == 0
    rot_root = bpy.data.objects["Cage_Rotated"]
    bangs_obj = bpy.data.objects["Cage_Rotated_G_cage_bangs_03"]
    tip_w = bangs_obj.matrix_world @ Vector(bangs_obj.data.splines[0].points[-1].co[:3])
    assert tip_w.x > rot_head.location.x + 0.04, f"Rotated head bangs did not face +X ({tip_w})"
    cube_m = bpy.data.meshes.new("DistractorCube")
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bm.to_mesh(cube_m); bm.free()
    cube_obj = bpy.data.objects.new("DistractorCube", cube_m); cube_obj.location = Vector((1.8, 0.0, 1.58)); scene.collection.objects.link(cube_obj)
    rot_png = OUT / "05_rotated_head_isolated_4view.png"
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "Cage_Rotated", "head_object": rot_head.name, "output_path": str(rot_png), "resolution": 512}})
    checks["rotated_head_4view"] = _verify_4view_png(rot_png, 512)
    pub_objs = hair_multiview_program._resolve_required_live_objs(None, scene, lambda _st, sc, ref: sc.objects.get(ref), ["Cage_Rotated"], "target")
    assert len(pub_objs) == 37 and all(o.parent == rot_root for o in pub_objs), "Turnaround leaked another character!"
    checks["turnaround_2char_isolation"] = {"resolved_meshes": len(pub_objs)}

    # 9. Direct Blender operators + REAL Undo/Redo + orphan datablock leak check
    from angelo_agent.studios.hair_salon import guide_cage_bl_ops as gc_bl
    bpy.context.view_layer.objects.active = head; head.select_set(True)
    gc_bl.invoke_card_action("guide_cage_build", {"guide_cage_preset": "HIME_CUT", "globals": {"part_x_mm": 13.0}})
    hime_gl = json.loads(bpy.data.objects["AnimeHead_HairGuideCage"][gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]
    assert abs(hime_gl["part_x_mm"] - 13.0) < 0.01 and abs(hime_gl["side_back_length_mm"] - 165.0) < 0.01, hime_gl
    assert bpy.ops.angelo.hair_guide_cage_build("EXEC_DEFAULT", True, preset="SIDE_SWEPT_BOB", emit_mode="BOTH") == {"FINISHED"}
    bpy.ops.ed.undo_push(message="Before Adjust")
    cage_op_root = next(o for o in scene.objects if o.name == "AnimeHead_HairGuideCage")
    part_before = json.loads(cage_op_root[gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]["part_x_mm"]
    bpy.context.view_layer.objects.active = cage_op_root
    assert bpy.ops.angelo.hair_guide_cage_adjust("EXEC_DEFAULT", True, part_x_mm=22.0, show_roots=True) == {"FINISHED"}
    assert abs(json.loads(bpy.data.objects["AnimeHead_HairGuideCage"][gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]["part_x_mm"] - 22.0) < 0.01
    assert bpy.ops.ed.undo() == {"FINISHED"} and abs(json.loads(bpy.data.objects["AnimeHead_HairGuideCage"][gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]["part_x_mm"] - part_before) < 0.01
    assert bpy.ops.ed.redo() == {"FINISHED"} and abs(json.loads(bpy.data.objects["AnimeHead_HairGuideCage"][gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]["part_x_mm"] - 22.0) < 0.01
    assert bpy.ops.angelo.hair_guide_cage_toggle_group("EXEC_DEFAULT", True, group_id="BANGS", mode="HIDE") == {"FINISHED"} and bpy.ops.angelo.hair_guide_cage_toggle_group("EXEC_DEFAULT", True, group_id="ALL", mode="SHOW") == {"FINISHED"}
    op_png = OUT / "06_operator_4view.png"
    assert bpy.ops.angelo.hair_guide_cage_4view("EXEC_DEFAULT", True, filepath=str(op_png), resolution=512) == {"FINISHED"}
    checks["operator_4view"] = _verify_4view_png(op_png, 512)

    # Verify zero leaks, artist-mat survival, 3x COMPILE rig/lock stability, active-scene isolation & CARDS/OWNERSHIP!
    assert not [c.name for c in bpy.data.curves if c.users == 0] and not [a.name for a in bpy.data.armatures if a.users == 0]
    from angelo_agent.studios.hair_salon import guide_cage_scene as gcsn
    from angelo_agent.refusal_codes import RefusalError as _RefErr
    keep_mats = [bpy.data.materials.new(n) for n in ("Cage_Bob_Grp_BANGS", "_tmp_Cage_Bob_Artist", "Cage_Bob_RootMat", "ArtistOnlyLockMat")]
    next(c for c in bpy.data.objects["Cage_Bob"].children if c.type == "MESH" and c.get("angelo_hair_lock_id")).data.materials[0] = keep_mats[-1]
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Cage_Bob", "guide_cage": {"layer_spacing_mm": 2.0}}})
    foreign_mat = gcsn.create_staging_material("Cage_Rotated_Mat", (1.0, 0.0, 0.0, 1.0))
    res_cc = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "COMPILE", "target": "Cage_Rotated", "head_object": "RotatedHead", "preset": "HALF_UP_BUN", "guide_cage_preset": "HIME_CUT", "emit_target": "BOTH"}})
    insp_hc = action_v400_registry.dispatch_v400_live(bpy.context, {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_INSPECT", "target": "Cage_Rotated"}})
    assert res_cc["operation"] == "COMPILE" and insp_hc["has_guide_cage"] and insp_hc["saved_state"]["config"]["preset"] == "HIME_CUT"
    lock_sets = []
    for _ in range(3):
        res_rep = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "COMPILE", "target": "Cage_Rotated", "head_object": "RotatedHead", "preset": "HALF_UP_BUN", "generate_rig": True}})
        lock_sets.append(sorted(c.name for c in bpy.data.objects["Cage_Rotated"].children if c.get("angelo_hair_lock_id")))
        assert [c.name for c in bpy.data.objects["Cage_Rotated"].children if c.type == "ARMATURE"] == [res_rep["stylized_hair"]["rig_object"]]
    assert lock_sets[0] == lock_sets[1] == lock_sets[2] and all(".001" not in n for n in lock_sets[0])
    assert not action_v400_registry.dispatch_v400_live(bpy.context, {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_INSPECT", "target": "Cage_Rotated"}})["has_guide_cage"] and hair_card_studio_spec.HAIR_CARD_STUDIO_PROP not in bpy.data.objects["Cage_Rotated"]
    assert all(m.name in bpy.data.materials for m in keep_mats) and tuple(round(c, 2) for c in foreign_mat.diffuse_color) == (1.0, 0.0, 0.0, 1.0)
    # Multi-scene collection isolation, shared-collection/object OWNERSHIP, rename UID, 3-op session_uid & all-hidden CARDS!
    sc_act = bpy.context.scene
    other_sc = bpy.data.scenes.new("OtherScene"); f_col = bpy.data.collections.new("Hero_GuideCage"); other_sc.collection.children.link(f_col)
    f_cage = bpy.data.objects.new("ForeignSceneCage", None); f_cage[gcs.HAIR_GUIDE_CAGE_PROP] = "{}"; f_col.objects.link(f_cage)
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_BUILD", "root_name": "Hero", "emit_mode": "MESH"}})
    assert "ForeignSceneCage" not in sc_act.objects and f_col not in list(sc_act.collection.children)
    for _ in range(2):
        salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "Hero", "guide_cage": {"part_x_mm": 6.0}}})
    hero_cols = [c for c in sc_act.collection.children if c.name.startswith("Hero_GuideCage")]
    assert len(hero_cols) == 1 and len(hero_cols[0].objects) == 37
    # Published rename WITHOUT rebuild preserves cage_uid ownership -> INSPECT=37, ZONE_DYE OK, PATCH=37 (not 74)!
    bpy.data.objects["Hero"].name = "HeroRenamed"
    assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_INSPECT", "target": "HeroRenamed"}})["live_metrics"]["live_lock_meshes"] == 37
    assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "HeroRenamed", "dye_zone": "WHOLE"}})["updated_meshes"] == 37
    assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "HeroRenamed", "guide_cage": {"part_x_mm": -5.0}}})["lock_mesh_count"] == 37
    assert len([c for c in bpy.data.objects["HeroRenamed"].children if c.get("angelo_hair_lock_id")]) == 37
    # Phase-1 commit_staged_swap rollback preserves non-identity matrix_parent_inverse & COL_OWNER_UID_PROP!
    from mathutils import Matrix as _Mat
    from angelo_agent.studios.hair_salon import guide_cage_tx as _gctx
    _hr = bpy.data.objects["HeroRenamed"]
    _lk0, _mpi0, _orig_col_uid = bpy.data.objects["HeroRenamed_cage_bangs_00"], _Mat.Translation((0.0, 0.035, 0.0)), hero_cols[0].get(_gctx.COL_OWNER_UID_PROP)
    _lk0.matrix_parent_inverse = _mpi0.copy()
    _expect_err(TypeError, lambda: _gctx.commit_staged_swap(_hr, [_lk0], {"bad": object()}, {}, (), [], [], scene=sc_act, staged=[], created_root=False, col=hero_cols[0], col_existed=True, col_owner_uid="rolled_back_uid"))
    assert (_lk0.matrix_parent_inverse.to_translation() - _mpi0.to_translation()).length < 1e-6 and _lk0.parent == _hr and hero_cols[0].get(_gctx.COL_OWNER_UID_PROP) == _orig_col_uid
    _lk0.matrix_parent_inverse = _Mat.Identity(4)
    # Collection UID conflict: another cage claiming "Hero" must NOT hijack HeroRenamed's owned collection!
    _other_col = _gctx.ensure_cage_collection(sc_act, "Hero", owner_uid="distinct_uid_99")
    assert _other_col != hero_cols[0] and hero_cols[0].get(_gctx.COL_OWNER_UID_PROP) == _orig_col_uid
    bpy.data.collections.remove(_other_col)
    # Shared collection, shared root-only ZONE_DYE & cross-scene hair_lock_patch MUST refuse with OWNERSHIP!
    other_sc.collection.children.link(hero_cols[0])
    for sh_op in ({"operation": "GUIDE_CAGE_PATCH", "target": "HeroRenamed", "guide_cage": {"part_x_mm": 9.0}}, {"operation": "ZONE_DYE", "target": "HeroRenamed", "dye_zone": "WHOLE"}):
        _expect_err(_RefErr, lambda o=sh_op: salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": o}), "OWNERSHIP")
    other_sc.collection.children.unlink(hero_cols[0])
    _pre_hr_meta = _hr[gcs.HAIR_GUIDE_CAGE_PROP]
    other_sc.collection.objects.link(_hr)
    for _fn in (lambda: salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "HeroRenamed", "dye_zone": "WHOLE"}}), lambda: hair_lock_patch.apply_in_place_lock_patches(sc_act, _hr, [{"op": "delete_lock", "lock_id": "cage_bangs_00"}])):
        _expect_err(_RefErr, _fn, "OWNERSHIP")
    assert _hr[gcs.HAIR_GUIDE_CAGE_PROP] == _pre_hr_meta and "HeroRenamed_cage_bangs_00" in sc_act.objects
    other_sc.collection.objects.unlink(_hr)
    # Legacy pre-UID rename: shared-child migration refuses OWNERSHIP, compound add_lock+move_point migrates cleanly!
    del _hr[_gctx.CAGE_UID_PROP]
    for _c in list(_hr.children):
        if _gctx.OWNER_UID_PROP in _c: del _c[_gctx.OWNER_UID_PROP]
    _hr.name = "LegacyMarin2"; other_sc.collection.objects.link(_lk0)
    _expect_err(_RefErr, lambda: hair_lock_patch.apply_in_place_lock_patches(sc_act, _hr, [{"op": "add_lock", "layer": "L2_Primary", "lock": {"id": "blocked_r14", "points_xyz": [[0.0, -0.09, 1.6], [0.0, -0.10, 1.5]]}}]), "OWNERSHIP")
    assert _gctx.CAGE_UID_PROP not in _hr and _gctx.OWNER_UID_PROP not in _lk0
    other_sc.collection.objects.unlink(_lk0)
    _expect_err(ValueError, lambda: hair_lock_patch.apply_in_place_lock_patches(sc_act, _hr, [{"op": "add_lock", "layer": "L2_Primary", "lock": {"id": "no_pts"}}]))
    hair_lock_patch.apply_in_place_lock_patches(sc_act, _hr, [{"op": "add_lock", "layer": "L2_Primary", "lock": {"id": "extra_r12", "points_xyz": [[0.0, -0.09, 1.6], [0.0, -0.10, 1.5], [0.0, -0.10, 1.4]]}}, {"op": "move_point", "lock_id": "extra_r12", "point_index": 2, "delta_mm": [0.0, -8.0, 0.0]}])
    assert _gctx.CAGE_UID_PROP in _hr and bpy.data.objects["LegacyMarin2_extra_r12"].get(_gctx.OWNER_UID_PROP) == _hr.get(_gctx.CAGE_UID_PROP)
    assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_INSPECT", "target": "LegacyMarin2"}})["live_metrics"]["live_lock_meshes"] == 38
    assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "ZONE_DYE", "target": "LegacyMarin2", "dye_zone": "WHOLE"}})["updated_meshes"] == 38
    assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "LegacyMarin2", "guide_cage": {"part_x_mm": 2.0}}})["lock_mesh_count"] == 37
    # Staged clone holding same UID does NOT trigger UID rotation or .001/.002 collection buildup; empty clone patch refuses!
    _stg_sc = bpy.data.scenes.new("StageInspSc")
    _stg_clone = bpy.data.objects.new("__angelo_copy_deadbeef_LegacyMarin2", None); _stg_clone[gcs.HAIR_GUIDE_CAGE_PROP] = _hr[gcs.HAIR_GUIDE_CAGE_PROP]; _stg_clone["angelo_hair_spec_json"] = _hr["angelo_hair_spec_json"]; _stg_clone[_gctx.CAGE_UID_PROP] = _hr[_gctx.CAGE_UID_PROP]; _stg_sc.collection.objects.link(_stg_clone)
    _uid_pre_p, _cols_pre_p = _hr[_gctx.CAGE_UID_PROP], len(sc_act.collection.children)
    for _px in (4.0, -3.0):
        assert salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "LegacyMarin2", "guide_cage": {"part_x_mm": _px}}})["lock_mesh_count"] == 37
    assert _hr[_gctx.CAGE_UID_PROP] == _uid_pre_p and len(sc_act.collection.children) == _cols_pre_p
    _expect_err(ValueError, lambda: hair_lock_patch.apply_in_place_lock_patches(_stg_sc, _stg_clone, [{"op": "update_lock", "lock_id": "cage_bangs_00", "shift_mm": [0.0, -5.0, 0.0]}]))
    _insp_stg = action_v400_registry.v400_apply_scene_or_create_kernel(types.SimpleNamespace(scene=_stg_sc, view_layer=_stg_sc.view_layers[0], live_scene=sc_act, live_view_layer=sc_act.view_layers[0], originals={"obj:m2": _hr}, objects={"obj:m2": _stg_clone}, extras={}, track_id="r12"), {"kind": "hair_salon_ops", "target": "scn:1", "parameters": {"operation": "GUIDE_CAGE_INSPECT", "target": "obj:m2"}})
    assert _insp_stg["target"] == "LegacyMarin2" and _insp_stg["live_metrics"]["live_lock_meshes"] == 37
    # Staged Hair Card conversion (MESH-only + translated + view-layer hide_set + live BOTH curves + FROM_MESH)!
    from angelo_agent import hair_card_build as _hcb, hair_card_studio_ops as _hcops
    _hd = bpy.data.objects["AnimeHead"]
    _hc_stg_r = _hcops.apply_create_hair_cards(types.SimpleNamespace(scene=_stg_sc, view_layer=_stg_sc.view_layers[0], is_live_card=True, live_scene=sc_act, originals={"obj:m2": _hr}, objects={"obj:m2": _stg_clone, "obj:hd": _hd}, resolve=lambda r: {"obj:m2": _stg_clone, "obj:hd": _hd}[r], track_id=lambda _id: None, extras={}), None, {"kind": "create_hair_cards", "target": None, "parameters": {"head_object": "obj:hd", "source_object": "obj:m2", "preset": "LAYERED_BOB", "hide_source": False, "atlas_resolution": 256, "name": "HC_Stg"}})
    _hr_x0 = float(_hcb.extract_external_guides(_hr, None, None, scene=sc_act)[0][0, 0]); _hr.location.x += 3.0; sc_act.view_layers[0].update()
    assert _hc_stg_r.get("object") == "HC_Stg" and abs(float(_hcb.extract_external_guides(_hr, None, None, scene=sc_act)[0][0, 0]) - (_hr_x0 + 3.0)) < 1e-4
    _hr.location.x -= 3.0; sc_act.view_layers[0].update()
    _bob_gc0 = next(c for c in bpy.data.objects["Cage_Bob"].children if c.type == "CURVE" and c.get(gcs.HAIR_GUIDE_ROLE_PROP) == "guide")
    _bob_gc0.hide_set(True); assert len(_hcb.extract_external_guides(bpy.data.objects["Cage_Bob"], None, None, scene=sc_act)) == 44
    _bob_gc0.hide_set(False); assert len(_hcb.extract_external_guides(bpy.data.objects["Cage_Bob"], None, None, scene=sc_act)) == 45
    _hc_ctx = types.SimpleNamespace(scene=sc_act, view_layer=sc_act.view_layers[0], is_live_card=True)
    assert _hcops.apply_create_hair_cards(_hc_ctx, None, {"kind": "create_hair_cards", "target": None, "parameters": {"head_object": _hd.name, "source_object": _hd.name, "source_mode": "FROM_MESH", "hide_source": False, "atlas_resolution": 256, "name": "HC_Mesh"}}).get("object") == "HC_Mesh"
    assert _hcops.apply_create_hair_cards(_hc_ctx, None, {"kind": "create_hair_cards", "target": None, "parameters": {"head_object": _hd.name, "source_object": "Cage_Bob", "hide_source": False, "atlas_resolution": 256, "name": "HC_Wolf"}}).get("object") == "HC_Wolf"
    _wolf_hc_g = json.loads(bpy.data.objects["HC_Wolf"]["angelo_hc_external_guides"])
    assert json.loads(bpy.data.objects["HC_Wolf"][hair_card_studio_spec.HAIR_CARD_STUDIO_PROP])["source_mode"] == "FROM_CURVES" and len(_wolf_hc_g) == 45 and {len(g) for g in _wolf_hc_g} == {18, 28}
    _cb_obj = bpy.data.objects["Cage_Bob"]
    check_conversion_guards(_hc_ctx, _hd, _cb_obj, other_sc)
    check_hide_journal(sc_act, _cb_obj)
    checks["conversion_guards_and_rollback"] = "ok"
    # Both artist Hair Card Studio entry points select tagged Guide Cages & hide_source hides root + owned children!
    from angelo_agent import card_scene as _cs, hair_card as _hcard, hair_card_studio_ui as _hcui, hair_ui as _hui
    _sc_scope = _cs.Scope(sc_act, sc_act.view_layers[0])
    if not hasattr(bpy.types, "ANGELO_OT_hair_card_create"): _hcui.register()
    def _restore_cb_vis():
        for _ob in _hcb.hide_source_targets(_cb_obj, sc_act): _ob.hide_viewport = _ob.hide_render = False
    for _o in list(sc_act.objects): _o.select_set(False)
    _cb_obj.select_set(True); bpy.context.view_layer.objects.active = _cb_obj
    _hc_src = _hcui._HairCardSource(_sc_scope); _hc_snap = _hc_src.snapshot(); assert (_hc_snap.head_name, _hc_snap.source_name) == (_hd.name, "Cage_Bob")
    _card_ok, _card_st, _, _ = _hc_src.apply("create", {"source_mode": "FROM_CURVES", "preset": "LAYERED_BOB", "atlas_resolution": 256}); _hc_card_obj = bpy.context.view_layer.objects.active
    assert _card_ok and _card_st == "done" and len(json.loads(_hc_card_obj["angelo_hc_external_guides"])) == 45 and json.loads(_hc_card_obj[hair_card_studio_spec.HAIR_CARD_STUDIO_PROP])["source_object"] == "Cage_Bob" and all(ob.hide_viewport and ob.hide_render for ob in _hcb.hide_source_targets(_cb_obj, sc_act))
    _restore_cb_vis(); [o.select_set(False) for o in list(sc_act.objects)]
    _hd.select_set(True); _cb_obj.select_set(True); bpy.context.view_layer.objects.active = _hd
    assert _hc_src.snapshot().source_name == "Cage_Bob"
    bpy.context.view_layer.objects.active = _hr  # deselected cage with another identity
    _pre_hc_nms = set(sc_act.objects.keys())
    assert bpy.ops.angelo.hair_card_create("EXEC_DEFAULT", True, source_mode="FROM_CURVES", atlas_resolution=256) == {"FINISHED"}
    _op_hc = next(sc_act.objects[n] for n in (set(sc_act.objects.keys()) - _pre_hc_nms) if sc_act.objects[n].type == "MESH" and hair_card_studio_spec.HAIR_CARD_STUDIO_PROP in sc_act.objects[n])
    assert json.loads(_op_hc[hair_card_studio_spec.HAIR_CARD_STUDIO_PROP])["source_object"] == "Cage_Bob" and {len(g) for g in json.loads(_op_hc["angelo_hc_external_guides"])} == {18, 28}
    _restore_cb_vis()
    _expect_err(_RefErr, lambda: _hcops.apply_create_hair_cards(_hc_ctx, None, {"kind": "create_hair_cards", "target": None, "parameters": {"head_object": _hd.name, "source_object": "NoSuchCage", "name": "HC_Bad"}}), "VALIDATION")
    bpy.data.objects.remove(_stg_clone, do_unlink=True); bpy.data.scenes.remove(_stg_sc)
    # Multi-character Salon & Guide Cage isolation via REAL hair_ui.Live.apply() + SKIP_SAVE + real "Head" + live BOTH delete_lock!
    _head_b, _lp_m = _create_anime_mannequin_head(sc_act, name="HeadB"), bpy.data.meshes.new("HeadLow")
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=0.18); bm.to_mesh(_lp_m); bm.free()
    _head_low = bpy.data.objects.new("HeadLow", _lp_m); sc_act.collection.objects.link(_head_low)
    bpy.context.view_layer.objects.active = _head_b; bpy.data.objects["Cage_Bob"].select_set(True)
    _bob_rev_pre = json.loads(bpy.data.objects["Cage_Bob"][gcs.HAIR_GUIDE_CAGE_PROP])["revision"]
    assert gc_bl._resolve_active_cage_root(bpy.context) is None and gc_bl.invoke_card_action("salon_compile", {}) == {"FINISHED"}
    _hb_sal = bpy.data.objects["HeadB_HairSalon"]
    for _act_nm in ("salon_compile", "salon_patch"):
        bpy.context.view_layer.objects.active = _hb_sal; assert gc_bl._resolve_active_cage_root(bpy.context) is None and gc_bl.invoke_card_action(_act_nm, {}) == {"FINISHED"}
    _hb_lk = next(c for c in _hb_sal.children if c.type == "MESH" and c.get("angelo_hair_wall"))
    bpy.context.view_layer.objects.active = _hb_lk
    assert gc_bl._resolve_active_cage_root(bpy.context) is None and gc_bl.invoke_card_action("salon_apply_dye", {}) == {"FINISHED"}
    assert _hui.Live([_hb_lk], scope=_sc_scope).apply("guide_cage_apply", {"guide_cage_preset": "ANIME_BOB", "globals": {"part_x_mm": 8.0}}, None)[0]
    assert "HeadB_HairGuideCage" in sc_act.objects and abs(json.loads(bpy.data.objects["HeadB_HairGuideCage"][gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]["part_x_mm"] - 8.0) < 0.01
    for _sal_nm, _bad_hd in (("SalPlaceholder", "Head"), ("SalDeleted", "DeletedHeadX")):
        _so = bpy.data.objects.new(_sal_nm, None); _so[hss.HAIR_SALON_PROP] = "{}"; _so["angelo_hair_spec_json"] = json.dumps({"head_object": _bad_hd}); sc_act.collection.objects.link(_so)
        bpy.context.view_layer.objects.active = _so
        assert _hui.Live([_so], scope=_sc_scope).apply("guide_cage_apply", {"guide_cage_preset": "ANIME_BOB", "globals": {"part_x_mm": -6.0}}, None)[0] and f"{_sal_nm}_HairGuideCage" in sc_act.objects
    # SKIP_SAVE non-poisoning + repeated Build on unbound cage with real "Head" + live BOTH delete_lock (0 orphans, 0 ReferenceError)!
    _sd_c, _hb_c = bpy.data.objects["SalDeleted_HairGuideCage"], bpy.data.objects["HeadB_HairGuideCage"]
    _real_head = _create_anime_mannequin_head(sc_act, name="Head")
    bpy.context.view_layer.objects.active = _sd_c
    assert _hui.Live([_sd_c], scope=_sc_scope).apply("guide_cage_build", {"guide_cage_preset": "ANIME_BOB"}, None)[0] and "Head_HairGuideCage" not in sc_act.objects
    assert _hui.Live([_sd_c], scope=_sc_scope).apply("guide_cage_reset", {}, None)[0] and _hui.Live([_sd_c], scope=_sc_scope).apply("guide_cage_apply", {"globals": {"part_x_mm": 22.0}}, None)[0] and abs(json.loads(_sd_c[gcs.HAIR_GUIDE_CAGE_PROP])["config"]["globals"]["part_x_mm"] - 22.0) < 0.01
    _fh = types.SimpleNamespace(redraw=lambda: None, close=lambda _r: None, window=lambda: None)
    _live_c = _hcard.HairCard(_hui.Live([_sd_c], scope=_sc_scope)); _live_c.act("guide_cage_mode", "GUIDES_ONLY", _fh); _live_c.act("gc_toggle_roots", None, _fh)
    assert json.loads(_sd_c[gcs.HAIR_GUIDE_CAGE_PROP])["emit_mode"] == "GUIDES_ONLY" and json.loads(_sd_c[gcs.HAIR_GUIDE_CAGE_PROP])["config"]["show_roots"]
    _live_c.source.card = _live_c
    _live_c.pipeline_open = _live_c.guide_cage_open = True
    _hb_rev0 = json.loads(_hb_c[gcs.HAIR_GUIDE_CAGE_PROP])["revision"]
    bpy.context.view_layer.objects.active = _hb_c; _live_c.act("guide_cage_apply", None, _fh); _live_c.act("gc_toggle_ghost", None, _fh)
    _hb_m = json.loads(_hb_c[gcs.HAIR_GUIDE_CAGE_PROP])
    assert _hb_m["emit_mode"] == "BOTH" and _hb_m["revision"] == _hb_rev0 + 2 and not _hb_m["config"]["show_roots"] and _hb_m["config"]["overlay_baseline"] and _hui.Live([_hb_c], scope=_sc_scope).apply("guide_cage_part", {}, None)[0]
    _live_c.act("gc_toggle_roots", None, _fh)
    _live_c.version()
    assert _live_c.gc_show_roots and _live_c.gc_overlay_baseline
    assert json.loads(_hb_c[gcs.HAIR_GUIDE_CAGE_PROP])["config"]["show_roots"]
    _live_c.act("gc_toggle_roots", None, _fh)
    assert not json.loads(_hb_c[gcs.HAIR_GUIDE_CAGE_PROP])["config"]["show_roots"]
    # Deselected stale active object does NOT hijack explicit selection in Hair Card Studio selector!
    for _o in list(sc_act.objects): _o.select_set(False)
    _hb_c.select_set(True); bpy.context.view_layer.objects.active = _hd
    _hb_snap = _hcui._HairCardSource(_sc_scope).snapshot(); assert (_hb_snap.head_name, _hb_snap.source_name) == ("HeadB", "HeadB_HairGuideCage")
    _hb_c.name = "CustomCut"
    assert gc_bl._unique_root_name(sc_act, "HeadB_HairGuideCage", "HeadB", gc_bl._cage_head_name) == "CustomCut"
    _hb_c.name = "HeadB_HairGuideCage"
    _pre_om_d, _pre_oc_d = {m.name for m in bpy.data.meshes if m.users == 0}, {c.name for c in bpy.data.curves if c.users == 0}
    assert any(bc.get("lock_id") == "cage_bangs_00" for bc in json.loads(_hb_c["angelo_hair_spec_json"]).get("bone_chains") or ())
    _del_r = hair_lock_patch.apply_in_place_lock_patches(sc_act, _hb_c, [{"op": "delete_lock", "lock_id": "cage_bangs_00"}])
    _hb_sp_post = json.loads(_hb_c["angelo_hair_spec_json"])
    assert _del_r["deleted_locks"] == ["HeadB_HairGuideCage_cage_bangs_00"] and "HeadB_HairGuideCage_cage_bangs_00" not in bpy.data.objects and "HeadB_HairGuideCage_G_cage_bangs_00" not in bpy.data.objects
    assert not any(lk.get("id") == "cage_bangs_00" for ly in _hb_sp_post["layers"] for lk in ly["locks"]) and not any(bc.get("lock_id") == "cage_bangs_00" for bc in _hb_sp_post.get("bone_chains") or ())
    assert not [m.name for m in bpy.data.meshes if m.users == 0 and m.name not in _pre_om_d] and not [c.name for c in bpy.data.curves if c.users == 0 and c.name not in _pre_oc_d]
    # Live 2-object BOTH delete detach-failure rollback: mesh + sibling curve (both parent==_hb_c) + spec JSON restored!
    _hb_sp_pre, _orig_in_sc = _hb_c["angelo_hair_spec_json"], gcsn.is_in_scene
    gcsn.is_in_scene = lambda o, s: True if getattr(o, "name", "") == "HeadB_HairGuideCage_G_cage_bangs_01" else _orig_in_sc(o, s)
    try: _expect_err(RuntimeError, lambda: hair_lock_patch.apply_in_place_lock_patches(sc_act, _hb_c, [{"op": "delete_lock", "lock_id": "cage_bangs_01"}]))
    finally: gcsn.is_in_scene = _orig_in_sc
    assert "HeadB_HairGuideCage_cage_bangs_01" in sc_act.objects and bpy.data.objects["HeadB_HairGuideCage_cage_bangs_01"].parent == _hb_c and "HeadB_HairGuideCage_G_cage_bangs_01" in sc_act.objects and bpy.data.objects["HeadB_HairGuideCage_G_cage_bangs_01"].parent == _hb_c and _hb_c["angelo_hair_spec_json"] == _hb_sp_pre
    bpy.data.objects.remove(_real_head, do_unlink=True)
    assert json.loads(bpy.data.objects["Cage_Bob"][gcs.HAIR_GUIDE_CAGE_PROP])["revision"] == _bob_rev_pre and gc_bl._detect_head_mesh(sc_act, _head_low) == _head_low
    _conf = bpy.data.objects.new("HeadLow_HairGuideCage", None); _conf[gcs.HAIR_GUIDE_CAGE_PROP] = json.dumps({"head_object": "AnimeHead"}); sc_act.collection.objects.link(_conf)
    _conf3 = bpy.data.objects.new("HeadLow_HairGuideCage_3", None); _conf3[gcs.HAIR_GUIDE_CAGE_PROP] = json.dumps({"head_object": "HeadLow"}); sc_act.collection.objects.link(_conf3)
    bpy.context.view_layer.objects.active = _head_low; assert gc_bl._unique_root_name(sc_act, "HeadLow_HairGuideCage", "HeadLow", gc_bl._cage_head_name) == "HeadLow_HairGuideCage_3"
    bpy.data.objects.remove(_conf, do_unlink=True); bpy.data.objects.remove(_conf3, do_unlink=True)
    # Foreign-only child excluded from inspect_live_children!
    fo_m = bpy.data.meshes.new("ForeignOnlyM"); fo_o = bpy.data.objects.new("ForeignOnlyO", fo_m); fo_o.parent = _hr; fo_o[gcs.HAIR_GUIDE_OWNER_PROP], fo_o[gcs.HAIR_GUIDE_ROLE_PROP] = "LegacyMarin2", "mesh"; other_sc.collection.objects.link(fo_o)
    assert gcsn.inspect_live_children(_hr, scene=sc_act)["live_lock_meshes"] == 37
    for f_op in ({"operation": "GUIDE_CAGE_INSPECT", "target": "ForeignSceneCage"}, {"operation": "ZONE_DYE", "target": "ForeignSceneCage"}, {"operation": "COMPILE", "target": "ForeignSceneCage"}):
        _expect_err(_RefErr, lambda o=f_op: salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": o}))
    assert "Angelo_HairSalon" not in sc_act.objects
    # Live 3-op v400_live_commit_hooks BUILD(Alice) -> PATCH($a) -> BUILD(Bob): ZERO freed StructRNA ReferenceError!
    from angelo_agent import v400_live_commit_hooks as _v400h
    al3, ops3 = {}, [
        {"kind": "hair_salon_ops", "operation": {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_BUILD", "root_name": "Alice3", "emit_mode": "MESH", "alias": "a3"}}, "hair_auth": {"allow_replace": False, "allowed_names": [], "resolved_name": "Alice3"}},
        {"kind": "hair_salon_ops", "operation": {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "$a3", "guide_cage": {"part_x_mm": 13.0}}}, "hair_auth": {"allow_replace": True, "allowed_names": ["Alice3"], "resolved_name": "Alice3"}},
        {"kind": "hair_salon_ops", "operation": {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_BUILD", "root_name": "Bob3", "emit_mode": "MESH"}}, "hair_auth": {"allow_replace": False, "allowed_names": [], "resolved_name": "Bob3"}},
    ]
    _v400h.apply_v400_live_hooks({"v400_live_ops": ops3}, sc_act, {}, al3, lambda *a, **kw: None, [], {}, lambda _o, al, sc, r: al.get(r.lstrip("$")) or sc.objects.get(r), lambda *a: None)
    assert "Alice3" in sc_act.objects and "Bob3" in sc_act.objects and json.loads(bpy.data.objects["Alice3"][gcs.HAIR_GUIDE_CAGE_PROP])["revision"] == 2
    # Cards-only COMPILE preserves locks/rig/rev; all-hidden clears BOTH Studio & Salon card props atomically!
    bob_root = bpy.data.objects["Cage_Bob"]
    pre_bob_locks, pre_bob_rigs, pre_bob_rev = [c.as_pointer() for c in bob_root.children if c.get("angelo_hair_lock_id")], [c.name for c in bob_root.children if c.type == "ARMATURE"], json.loads(bob_root[gcs.HAIR_GUIDE_CAGE_PROP])["revision"]
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "COMPILE", "target": "Cage_Bob", "guide_cage_preset": "HIME_CUT", "emit_target": "HAIR_CARDS"}})
    assert [c.as_pointer() for c in bob_root.children if c.get("angelo_hair_lock_id")] == pre_bob_locks and [c.name for c in bob_root.children if c.type == "ARMATURE"] == pre_bob_rigs and json.loads(bob_root[gcs.HAIR_GUIDE_CAGE_PROP])["revision"] == pre_bob_rev and hair_card_studio_spec.HAIR_CARD_STUDIO_PROP in bob_root
    salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "COMPILE", "target": "Cage_Bob", "emit_target": "HAIR_CARDS", "guide_cage": {"group_visibility": {g: False for g in gcs.GUIDE_CAGE_GROUP_ORDER}}}})
    assert hair_card_studio_spec.HAIR_CARD_STUDIO_PROP not in bob_root and "angelo_hair_card_salon_recipe" not in bob_root and [c.as_pointer() for c in bob_root.children if c.get("angelo_hair_lock_id")] == pre_bob_locks
    res_hc_new = salon_ops.apply_hair_salon_ops(bpy.context, {"parameters": {"operation": "COMPILE", "root_name": "CardsAux", "preset": "HALF_UP_BUN", "emit_target": "HAIR_CARDS"}})
    assert res_hc_new["root_object"] == "CardsAux" and "CardsAux" in sc_act.objects and "angelo_hair_card_salon_recipe" in bpy.data.objects["CardsAux"]
    _expect_err(_RefErr, lambda: salon_ops.apply_hair_salon_ops(types.SimpleNamespace(scene=sc_act, staged_hair_auth={"allow_replace": False, "allowed_names": []}, staged_extras={}), {"parameters": {"operation": "ZONE_DYE", "target": "Cage_Bob"}}), "OWNERSHIP")
    # Rigged Guide Cage (generate_rig=True) adjusts cleanly via HairCard & salon_compile under temp_override!
    bpy.context.view_layer.objects.active = bob_root
    assert _hui.Live([bob_root], scope=_sc_scope).apply("guide_cage_apply", {"globals": {"part_x_mm": -10.0}}, None)[0]
    assert _hui.Live([bob_root], scope=_sc_scope).apply("salon_compile", {}, None)[0]
    assert _hui.Live([bob_root], scope=_sc_scope).apply("salon_patch", {}, None)[0]
    assert any(step["kind"] == "braid" for step in json.loads(bob_root[hss.HAIR_SALON_PROP])["steps"])
    rig = next(child for child in bob_root.children if child.type == "ARMATURE")
    assert all(any(m.type == "ARMATURE" and m.object == rig for m in child.modifiers)
               for child in bob_root.children if child.get("angelo_hair_wall"))
    insp_end = action_v400_registry.dispatch_v400_live(bpy.context, {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_INSPECT", "target": "Cage_Bob"}})
    assert insp_end["ok"] and insp_end["has_guide_cage"] and insp_end["telemetry"]["overlap_violations_after"] == 0 and insp_end["telemetry"]["telemetry_source"] == "recompiled_config" and insp_end["live_metrics"]["live_lock_meshes"] > 37 and len(insp_end["live_metrics"]["live_rigs"]) == 1
    replay = insp_end["salon_telemetry"]
    assert replay["telemetry_source"] == "recompiled_salon"
    assert replay["audited_strand_count"] == insp_end["live_metrics"]["live_lock_meshes"]
    for metric in ("min_frame_outward_dot", "surface_intersections", "overlap_violations_after"):
        assert replay[metric] == gc_bl.gcops.last_receipt()["telemetry"][metric], metric
    checks["rigged_salon_replay"] = replay
    checks["rigged_mesh_clearance"] = check_mesh_clearance(_hd, bob_root, replay)
    checks["direct_operators_and_inspect"] = "ok"
    REPORT.write_text(json.dumps({"ok": True, "checks": {k: True for k in checks}, "observed": checks}, indent=2), encoding="utf-8")
    print("ANGELO_HAIR_GUIDE_CAGE_E2E_OK", json.dumps({"checks": len(checks), "out": str(OUT)}))

if __name__ == "__main__":
    try: run()
    except Exception: traceback.print_exc(); sys.exit(1)
