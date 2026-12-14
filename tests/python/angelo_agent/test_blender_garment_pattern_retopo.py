# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 integration suite verifying all 6 v2.5.0 garment, retopo, procedural shell,
stylized fold, dynamic wrinkle, unified cloth/soft-body DAT physics, and ST-kNN collision capabilities.

Run through ``run_native_suites.py --binary ... --include test_blender_garment_pattern_retopo``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path
from unittest import mock

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-garment-pattern-retopo-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    cloth_fabric_library as fabrics,
    deformable_solver_ops as dsim_ops,
    garment_flat_retopo as flat_retopo,
    garment_flat_retopo_maps as retopo_maps,
    garment_flat_retopo_tools as retopo_tools,
    garment_live_drape as live_drape,
    garment_pattern_draft_ops as draft_ops,
    garment_pattern_io as pat_io,
    garment_pattern_ops as pat_ops,
    garment_pattern_spec as pat_spec,
    garment_pattern_tools as pat_tools,
    garment_procedural_core as proc_core,
    garment_procedural_ops as proc_ops,
    garment_procedural_spec as proc_spec,
    garment_stylized_folds as folds_mod,
    policy_deny_read,
    scene_queries,
    ui,
    wrinkle_map_baker as wrinkle_baker,
)
from test_blender_cloth_refit import (  # noqa: E402
    _run_program,
    build_rigged_avatar,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "garment-pattern-retopo.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def _make_subdivided_sleeve(scene, name="Sleeve"):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=False, segments=16, radius1=0.07, radius2=0.08, depth=0.36)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=2, use_grid_fill=True)
    uv_l = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for lp in f.loops:
            v = lp.vert.co
            lp[uv_l].uv = (0.5 + v.x * 3.0, 0.5 + v.z * 2.0)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.location = (0.0, 0.0, 1.0)
    return obj


def main():
    scene = reset_scene()
    body, _arm = build_rigged_avatar("AvatarBody")
    check("16_fabrics_registered", len(fabrics.FABRIC_PRESETS) == 16, len(fabrics.FABRIC_PRESETS))

    # --- 1. Library 1 gap: BEVEL_SELECTED stylized fold mode ---
    sleeve = _make_subdivided_sleeve(scene, "FoldSleeve")
    for e in sleeve.data.edges[:12]:
        e.select = True
    f_res = folds_mod.apply_stylized_folds(sleeve, mode="BEVEL_SELECTED", bevel_width_mm=4.5, scene=scene)
    check("lib1_bevel_selected_ok", f_res["beveled_faces"] > 0 and f_res["non_manifold_edges"] == 0, f_res)

    # --- 2. Library 2 gaps: Wired Wrinkle_Regions_RGBA + Animation Frame-Range Bake ---
    w_sleeve = _make_subdivided_sleeve(scene, "WrinkleAnimSleeve")
    w_sleeve.shape_key_add(name="Basis", from_mix=False)
    sk_c = w_sleeve.shape_key_add(name="Bend", from_mix=False)
    for i, v in enumerate(w_sleeve.data.vertices):
        sk_c.data[i].co = Vector((v.co.x * 1.05, v.co.y, v.co.z * 0.85))
    sk_c.value = 0.0
    sk_c.keyframe_insert(data_path="value", frame=1)
    sk_c.value = 1.0
    sk_c.keyframe_insert(data_path="value", frame=10)
    w_res = wrinkle_baker.run_wrinkle_pipeline(
        w_sleeve, operation="FULL_PIPELINE", target_mode="CLOTHING", resolution=128,
        compress_frame=10, stretch_frame=1, region_gains=(1.5, 1.0, 0.6, 0.3), scene=scene,
    )
    mat_w = w_sleeve.data.materials[0]
    sep_node = mat_w.node_tree.nodes.get("AngeloWrinkle_SepRegions")
    clamp_node = mat_w.node_tree.nodes.get("AngeloWrinkle_RegGainClamp")
    check("lib2_region_mask_shader_wired", sep_node is not None and clamp_node is not None and bool(clamp_node.outputs["Value"].links), w_res)
    check("lib2_anim_frame_bake_ok", w_res["images_baked"] == 5 and w_res["compress_normal_mean_deg"] > 0.0, w_res)

    # --- 3. Library 4A: DXF/SVG I/O, Mesh->2D Pattern, Tailoring Edits, Arrange, Ease, Diagnosis, Live Drape ---
    dxf_file = OUT / "bodice.dxf"
    dxf_file.write_text(pat_io.export_dxf_patterns([{"name": "FrontBodice", "outline": [(0, 0), (0.28, 0), (0.28, 0.42), (0, 0.42)], "internal_lines": [[(0.14, 0.04), (0.14, 0.20)]], "notches": [(0.0, 0.21)]}], unit="mm"), encoding="utf-8")
    imp_dxf = pat_io.import_pattern_file(dxf_file, scene, unit="mm", fabric_preset="SATIN_WEAVE")
    pat_obj = imp_dxf["objects"][0]
    check("lib4_dxf_import_ok", imp_dxf["piece_count"] == 1 and len(pat_obj.data.polygons) >= 4, imp_dxf["piece_names"])

    exp_dxf_path = OUT / "exported_bodice.dxf"
    exp_dxf = pat_io.export_mesh_to_dxf(pat_obj, exp_dxf_path, unit="mm")
    check("lib4_dxf_export_roundtrip", exp_dxf_path.exists() and exp_dxf["outline_points"] >= 4, exp_dxf)

    exp_svg_path = OUT / "exported_bodice.svg"
    exp_svg = pat_io.export_mesh_to_svg(pat_obj, exp_svg_path, unit="mm")
    reimp_svg = pat_io.import_pattern_file(exp_svg_path, scene, unit="mm")
    check("lib4_svg_export_roundtrip", exp_svg_path.exists() and exp_svg["format"] == "svg" and reimp_svg["piece_count"] == 1, exp_svg)
    from angelo_agent.garment_flat_retopo_ops import ANGELO_OT_garment_export_pattern
    import qa_operator
    dummy_exp = qa_operator.stand_in(
        ANGELO_OT_garment_export_pattern,
        filepath=str(OUT / "pat.dxf"), file_format="SVG", filename_ext=".dxf",
    )
    check("lib4_export_check_svg_sync", ANGELO_OT_garment_export_pattern.check(dummy_exp, None) is True and dummy_exp.filepath.endswith(".svg"), dummy_exp.filepath)
    dummy_exp.file_format = "DXF"
    check("lib4_export_check_dxf_sync", ANGELO_OT_garment_export_pattern.check(dummy_exp, None) is True and dummy_exp.filepath.endswith(".dxf"), dummy_exp.filepath)

    svg_file = OUT / "pocket.svg"
    svg_file.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect id="Patch" x="0" y="0" width="120" height="140"/><circle id="notch1" cx="60" cy="4" r="3"/></svg>', encoding="utf-8")
    imp_svg = pat_io.import_pattern_file(svg_file, scene, unit="mm")
    check("lib4_svg_import_ok", imp_svg["piece_count"] == 1, imp_svg["piece_names"])

    # policy_deny_read enforcement on pattern import (direct, symlink, operator) + pattern export (DXF & SVG)
    denied_dxf = OUT / "denied_secret_pattern.dxf"
    denied_dxf.write_text(dxf_file.read_text(encoding="utf-8"), encoding="utf-8")
    denied_link = OUT / "denied_symlink_pattern.dxf"
    if denied_link.exists() or denied_link.is_symlink():
        denied_link.unlink()
    try:
        denied_link.symlink_to(denied_dxf)
        has_symlink = True
    except OSError:
        has_symlink = False
    denied_real = os.path.realpath(str(denied_dxf))
    objs_before_deny = len(bpy.data.objects)
    deny_import_raised = False
    with mock.patch.object(policy_deny_read, "denies", side_effect=lambda p, *_a, **_kw: os.path.realpath(str(p)) == denied_real):
        try:
            pat_io.import_pattern_file(denied_dxf, scene, unit="mm")
        except policy_deny_read.Denied:
            deny_import_raised = True
    check(
        "lib4_import_pattern_deny_read",
        deny_import_raised and len(bpy.data.objects) == objs_before_deny,
        {"raised": deny_import_raised, "objs": (objs_before_deny, len(bpy.data.objects))},
    )
    if has_symlink:
        deny_sym_raised = False
        with mock.patch.object(policy_deny_read, "denies", side_effect=lambda p, *_a, **_kw: str(p) == denied_real or os.path.realpath(str(p)) == denied_real):
            try:
                pat_io.import_pattern_file(denied_link, scene, unit="mm")
            except policy_deny_read.Denied:
                deny_sym_raised = True
        check(
            "lib4_import_pattern_deny_read_symlink",
            deny_sym_raised and len(bpy.data.objects) == objs_before_deny,
            {"raised": deny_sym_raised, "objs": len(bpy.data.objects)},
        )
    op_import_denied = False
    with mock.patch.object(policy_deny_read, "denies", side_effect=lambda p, *_a, **_kw: os.path.realpath(str(p)) == denied_real):
        try:
            r_imp_den = bpy.ops.angelo.garment_import_pattern(filepath=str(denied_dxf))
            op_import_denied = (r_imp_den == {"CANCELLED"})
        except RuntimeError:
            op_import_denied = True
    check(
        "lib4_import_pattern_op_deny_read",
        op_import_denied and len(bpy.data.objects) == objs_before_deny,
        {"op_denied": op_import_denied, "objs": len(bpy.data.objects)},
    )
    denied_exp_dxf = OUT / "denied_export.dxf"
    denied_exp_svg = OUT / "denied_export.svg"
    for p_old in (denied_exp_dxf, denied_exp_svg):
        if p_old.exists():
            p_old.unlink()
    denied_exp_set = {os.path.realpath(str(denied_exp_dxf)), os.path.realpath(str(denied_exp_svg))}
    exp_dxf_denied = exp_svg_denied = False
    with mock.patch.object(policy_deny_read, "denies", side_effect=lambda p, *_a, **_kw: os.path.realpath(str(p)) in denied_exp_set):
        try:
            pat_io.export_mesh_to_dxf(pat_obj, denied_exp_dxf, unit="mm")
        except policy_deny_read.Denied:
            exp_dxf_denied = True
        try:
            pat_io.export_mesh_to_svg(pat_obj, denied_exp_svg, unit="mm")
        except policy_deny_read.Denied:
            exp_svg_denied = True
    check(
        "lib4_export_pattern_deny_read",
        exp_dxf_denied and exp_svg_denied and not denied_exp_dxf.exists() and not denied_exp_svg.exists(),
        {"dxf_denied": exp_dxf_denied, "svg_denied": exp_svg_denied},
    )

    rect_res = draft_ops.create_primitive_pattern(scene, shape="RECTANGLE", width_mm=260, height_mm=380)
    rect_obj = rect_res["object"]
    ell_res = draft_ops.create_primitive_pattern(scene, shape="ELLIPSE", width_mm=220, height_mm=260)
    check("lib4_primitives_ok", len(rect_obj.data.polygons) >= 4 and len(ell_res["object"].data.polygons) >= 4)

    check("lib4_add_dart", pat_tools.apply_pattern_edit(rect_obj, "ADD_DART")["verts_adjusted"] > 0)
    check("lib4_move_dart", draft_ops.move_dart_around_apex(rect_obj, angle_deg=15.0)["moved_verts"] > 0)
    check("lib4_true_mouth", draft_ops.true_dart_mouth(rect_obj)["trued_boundary_verts"] > 0)
    check("lib4_slash_flare", pat_tools.apply_pattern_edit(rect_obj, "SLASH_AND_SPREAD", spread_mode="FLARE")["verts_adjusted"] > 0)
    check("lib4_cut_line", pat_tools.apply_pattern_edit(rect_obj, "CUT_ALONG_LINE", cut_axis="X")["cut_edges"] > 0)
    check("lib4_extend_outline", pat_tools.apply_pattern_edit(pat_obj, "EXTEND_OUTLINE", offset_mm=15.0)["extended_verts"] > 0)
    check("lib4_parallel_line", draft_ops.add_parallel_line(pat_obj, offset_mm=14.0)["offset_mm"] == 14.0)
    check("lib4_add_notch", draft_ops.add_alignment_notch(pat_obj)["total_notches"] >= 1)
    check("lib4_convert_hole", draft_ops.convert_selection_to_hole(pat_obj)["hole_created"])
    check("lib4_symmetrize", draft_ops.symmetrize_pattern(pat_obj, keep_side="LEFT")["symmetrized_verts"] > 0)
    clone_res = draft_ops.clone_as_pattern(pat_obj, scene, sew_to_source=True)
    check("lib4_clone_and_mn_seam", clone_res["seams_added"] > 0, clone_res)
    check("lib4_match_seam_len", draft_ops.match_seam_lengths(pat_obj, clone_res["clone_object"])["scale_factor"] > 0.5)
    check("lib4_fold_line", draft_ops.set_fold_line_properties(pat_obj, fold_angle_deg=120.0, direction="VALLEY")["direction"] == "VALLEY")
    check("lib4_interlining", draft_ops.set_piece_interlining(pat_obj, interlining_preset="HEAVY_CANVAS_COLLAR")["gsm_add"] == 175.0)
    check("lib4_button_row", draft_ops.add_button_fastener_row(pat_obj, count=4)["button_count"] == 4)
    check("lib4_piece_physics", pat_tools.set_piece_physics(pat_obj, elastic_shrink=0.92, strengthen_factor=4.0)["piece_state"] == "ACTIVE")

    # Cylindrical/Conical arrangement, Pre-sim prep, Ease + Size chart + Manual tape, Diagnosis, Extract 2D Patterns
    arr_res = pat_tools.arrange_pattern_on_guide(pat_obj, body, guide_region="TORSO", wrap_ratio=0.45, wrap_bottom_ratio=0.55, ends_mode="LEFT_ON_TOP")
    check("lib4_conical_arrange", arr_res["guide_region"] == "TORSO" and arr_res["verts_arranged"] > 0, arr_res)
    check("lib4_presim_flat_snapshot", "snapshot_saved" in draft_ops.pre_sim_shape_prep(pat_obj, action="BACK_TO_FLAT"))
    check("lib4_presim_settle", draft_ops.pre_sim_shape_prep(pat_obj, action="SETTLE_NO_PENETRATION", ref_obj=body, clearance_mm=4.0)["clearance_mm"] == 4.0)

    ext_res = pat_io.extract_patterns_from_mesh(w_sleeve, scene, body_obj=body)
    check("lib4_mesh_to_2d_pattern", ext_res["island_count"] >= 1, ext_res)

    ease_res = pat_tools.measure_body_and_garment_ease(body, pat_obj, size_chart="ANIME_STANDARD")
    check(
        "lib4_ease_and_chart",
        ease_res["body_height_mm"] > 1000.0 and ease_res["size_chart"] == "ANIME_STANDARD"
        and ease_res["levels"]["chest_bust"]["target_mm"] == 800.0,
        ease_res,
    )
    tape_res = draft_ops.measure_manual_tape(pat_obj, mode="AROUND_LOOP")
    check("lib4_manual_tape", tape_res["length_mm"] > 0.0, tape_res)

    diag_res = pat_tools.diagnose_garment_cloth(pat_obj, body, install_overlay=True)
    check("lib4_diagnose_stretch_faceside_overlay", diag_res["overlay_active"] and "angelo_face_side" in pat_obj.data.color_attributes, diag_res)
    pat_tools.clear_diagnosis_overlay()

    # Live Interactive XPBD Grab + Smooth + Dressmaker Pin + ST-kNN + Record Shape Key + Restore
    sess = live_drape.LiveDrapeSession(pat_obj, body, fabric_preset="COTTON_POPLIN")
    pin_v = 0
    pin_start = sess.pos[pin_v].copy()
    sess.toggle_pin(pin_v)
    mid_pt = sess.pos[len(sess.pos) // 2].copy()
    sess.step(substeps=2, grab_center=mid_pt, grab_delta=(0.0, -0.025, 0.0), grab_radius_m=0.10)
    sess.step(substeps=2, smooth_center=mid_pt, smooth_radius_m=0.08)
    sk_rec = sess.record_frame_shape_key()
    pin_drift = float(Vector(sess.pos[pin_v] - pin_start).length)
    check("lib4_live_drape_pin_and_record", pin_drift < 1e-6 and sk_rec.startswith("LiveDrape_F"), {"pin_drift": pin_drift, "sk": sk_rec})
    sess.restore_initial()

    # --- 4. Library 4B: Full 2D-Authoritative Flat Cloth Retopo Pipeline ---
    g_res = flat_retopo.prepare_flat_retopo_guide(w_sleeve, scene, crease_angle_deg=20.0)
    guide_obj = g_res["guide_object"]
    a_res = retopo_tools.analyze_flat_guide(guide_obj)
    check("lib4b_prepare_and_analyze", g_res["triangles"] > 0 and a_res["islands"] >= 1, a_res)
    check("lib4b_inset_pieces", retopo_tools.inset_guide_pieces(guide_obj, inset_mm=6.0)["outline_verts_preserved"])
    retopo_tools.inset_fold_lines(guide_obj, width_mm=4.0)
    r_res = flat_retopo.build_matched_2d_retopo(guide_obj, scene, spacing_mm=32.0)
    retopo_obj = r_res["retopo_object"]
    check(
        "lib4b_build_2d_retopo",
        r_res["quads"] > 0 and pat_spec.FLAT_GUIDE_PROP not in retopo_obj.data and pat_spec.FLAT_RETOPO_PROP in retopo_obj.data,
        r_res,
    )
    # B7: Flat Retopo operators must work starting from _Retopo2D, _FlatGuide, OR original 3D garment
    for start_obj in (retopo_obj, guide_obj, w_sleeve):
        for step_op in ("SYNC_3D_MIRROR", "SNAP_OUTLINE", "BAKE_GUIDE_MAPS", "FINALIZE_3D"):
            r_op = bpy.ops.angelo.garment_flat_retopo("EXEC_DEFAULT", True, garment_name=start_obj.name, operation=step_op)
            check(f"lib4b_op_{step_op}_from_{start_obj.name}", "FINISHED" in r_op, (start_obj.name, step_op))
    v_res = retopo_tools.verify_seam_status(retopo_obj, guide_obj)
    check("lib4b_verify_seams", "Angelo_SeamStatus" in bpy.data.texts, v_res)
    retopo_tools.snap_retopo_to_outline(retopo_obj, guide_obj)
    retopo_tools.match_seam_vertex_counts(retopo_obj, guide_obj)
    retopo_tools.mirror_retopo_symmetry(retopo_obj, guide_obj)
    retopo_tools.fix_nonconvex_quads(retopo_obj)
    retopo_tools.collapse_keep_uv(retopo_obj)
    retopo_tools.mirror_uv_barycentric(w_sleeve)
    m_res = flat_retopo.sync_2d_retopo_to_3d_mirror(retopo_obj, guide_obj, scene)
    mirror_obj = m_res["mirror_object"]
    check("lib4b_sync_3d_mirror", m_res["exact_barycentric_hits"] > 0, m_res)
    sub_res = retopo_maps.toggle_subdiv_mirror_preview(mirror_obj, enabled=True, detail=2)
    check("lib4b_subdiv_mirror_preview", sub_res["subdiv_preview"] and sub_res["detail"] == 2)
    check("lib4b_contact_separate", "contact_verts" in retopo_maps.check_and_separate_cloth_contact(mirror_obj, body, min_gap_mm=2.0))
    bm_res = retopo_maps.bake_retopo_guide_maps(guide_obj, retopo_obj, scene, resolution=128)
    check("lib4b_bake_guide_maps_plane", len(bm_res["images"]) == 3 and bm_res["preview_plane"] in scene.objects, bm_res)
    ov_res = retopo_tools.install_retopo_overlay(retopo_obj, guide_obj, mirror_obj)
    check("lib4b_overlay_2d_3d_link", ov_res["overlay_active"])
    retopo_maps.clear_retopo_overlay()
    fin_res = flat_retopo.finalize_2d_retopo(retopo_obj, guide_obj, scene, weld_mm=3.0)
    check("lib4b_finalize_standalone", fin_res["quads"] > 0 and fin_res["final_name"] in scene.objects, fin_res)

    # --- 5. Library 5: Procedural Body-Shell Garment Builder ---
    sh_res = proc_core.extract_body_shell(body, scene, zones=("TORSO",), offset_mm=5.0)
    shell_obj = sh_res["shell_object"]
    check("lib5_extract_body_shell_and_factors", sh_res["faces"] > 0 and "angelo_part_factor" in shell_obj.data.attributes, sh_res)
    body_tall = body.copy()
    body_tall.data = body.data.copy()
    for v in body_tall.data.vertices:
        v.co.z *= 1.08
    scene.collection.objects.link(body_tall)
    rt_res = proc_core.retarget_garment_to_body(shell_obj, body, body_tall, sample_by="AUTO")
    check("lib5_retarget_body_shape", rt_res["method"] == "VERTEX_INDEX" and rt_res["verts_retargeted"] > 0, rt_res)
    eg_res = proc_core.edge_grow_garment(shell_obj, opening="BOTTOM", iterations=2, extrude_mm=30.0)
    check("lib5_edge_grow", eg_res["added_faces"] > 0, eg_res)
    rw_res = proc_core.apply_ruffle_wave_hem(shell_obj, opening="BOTTOM", frequency=8, amplitude_mm=14.0, squareness=0.5)
    check("lib5_ruffle_wave", rw_res["shaped_verts"] > 0, rw_res)
    zp_res = proc_core.apply_functional_zipper(shell_obj, scene, mode="REAL_ZIPPER", zipper_open=0.4)
    check("lib5_functional_zipper", zp_res["shape_key"] in shell_obj.data.shape_keys.key_blocks and zp_res["zipper_name"] in scene.objects, zp_res)
    br_res = proc_core.apply_broken_and_thread(shell_obj, seed=2, threshold=0.68, thread_count=6)
    check("lib5_broken_and_thread", br_res["ripped_faces"] > 0 and "angelo_broken_edge" in shell_obj.data.attributes, br_res)
    # B22: WEIGHT_PAINT distressing reads Angelo_Distress vertex weights (not noise)
    wp_sleeve = _make_subdivided_sleeve(scene, "WeightPaintDistress")
    vg_missing_refused = False
    try:
        proc_core.apply_broken_and_thread(wp_sleeve, mode="WEIGHT_PAINT", threshold=0.5)
    except ValueError:
        vg_missing_refused = True
    check("lib5_weight_paint_requires_vg", vg_missing_refused)
    vg_d = wp_sleeve.vertex_groups.new(name="Angelo_Distress")
    painted_vs = [v.index for v in wp_sleeve.data.vertices if v.co.z >= 0.05]
    vg_d.add(painted_vs, 0.95, "REPLACE")
    faces_before_wp = len(wp_sleeve.data.polygons)
    wp_res = proc_core.apply_broken_and_thread(wp_sleeve, mode="WEIGHT_PAINT", threshold=0.5, thread_count=4, delete_flying=False)
    check(
        "lib5_weight_paint_distress",
        wp_res["mode"] == "WEIGHT_PAINT" and wp_res["weight_group"] == "Angelo_Distress"
        and wp_res["ripped_faces"] > 0 and len(wp_sleeve.data.polygons) < faces_before_wp,
        wp_res,
    )
    pk_res = proc_core.add_procedural_pocket_and_stitches(shell_obj, op_kind="ADD_POCKET", side="LEFT_CHEST")
    st_res = proc_core.add_procedural_pocket_and_stitches(shell_obj, op_kind="SEAM_STITCH_ARRAY", stitch_kind="RIVETS")
    check("lib5_pocket_and_rivets", pk_res["added_pocket"] and st_res["elements_placed"] > 0, (pk_res, st_res))
    oc_res = proc_core.hide_or_push_covered_body(body, shell_obj, mode="MASK_GEONODES", margin_mm=20.0)
    check("lib5_hide_covered_body_geonodes", oc_res["modifier"] in body.modifiers, oc_res)
    sa_res = proc_core.store_attribute_for_material(shell_obj, "angelo_broken_edge", blur_iters=2)
    check("lib5_store_material_attr", sa_res["material"] in bpy.data.materials, sa_res)

    # --- 6. Library 3 & 6: Unified Cloth + Volumetric Soft-Body DAT Physics + ST-kNN ---
    sim_mesh = _make_subdivided_sleeve(scene, "SoftBodyProp")
    sim_res_sb = dsim_ops.run_deformable_simulation(
        sim_mesh, scene, role="SOFT_BODY", colliders=[body], soft_body_preset="SQUISHY_RUBBER",
        tet_resolution=2, frames=3, substeps=2, iterations=3, bake_mode="SHAPE_KEYS",
    )
    check("lib3_soft_body_shape_keys", sim_res_sb["tet_count"] == 40 and sim_res_sb["shape_keys_written"] == 3, sim_res_sb)
    sim_res_pc2 = dsim_ops.run_deformable_simulation(
        sim_mesh, scene, role="CLOTH", colliders=[body], fabric_preset="COTTON_POPLIN",
        frames=3, substeps=2, iterations=3, enable_dat=True, enable_plasticity=True,
        enable_tearing=True, tear_stretch_ratio=1.12, bake_mode="POINT_CACHE_PC2", cache_dir=str(OUT),
    )
    check("lib3_cloth_pc2_dat_ok", Path(sim_res_pc2["cache_path"]).exists() and "Angelo_SimCache" in sim_mesh.modifiers, sim_res_pc2)
    check("lib3_reset_rest_ok", dsim_ops.reset_deformable_rest(sim_mesh)["restored"])

    # --- 7. Staged angelo_scene_program PREVIEW -> APPLY -> Undo for all 4 new verbs ---
    scene_u = reset_scene()
    b_u, _a_u = build_rigged_avatar("StageBody")
    g_u = _make_subdivided_sleeve(scene_u, "StageGarment")
    g_u.location = (0.0, 0.0, 1.1)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Before v250 staged test")
    window = bpy.context.window

    for verb, params in (
        ("garment_pattern_tools", {"operation": "ADD_DART", "dart_width_mm": 20.0}),
        ("garment_flat_retopo", {"operation": "FULL_2D_RETOPO", "spacing_mm": 35.0}),
        ("garment_procedural_shell", {"operation": "EDGE_GROW", "opening": "BOTTOM", "iterations": 2}),
        ("deformable_physics_sim", {"operation": "STEP_FRAME", "role": "CLOTH", "frames": 1, "substeps": 2, "iterations": 3}),
    ):
        scene_queries.invalidate()
        g_u = bpy.data.objects["StageGarment"]
        g_h = scene_queries.object_handle(g_u)
        g_rev = scene_queries.object_revision(window, g_u)
        wset = [{"handle": g_h, "revision": g_rev}]
        before_co = [tuple(v.co) for v in g_u.data.vertices]
        prev = _run_program(window, {
            "mode": "PREVIEW",
            "write_set": wset,
            "operations": [{"kind": verb, "target": g_h, "parameters": params}],
        })
        check(
            f"staged_preview_{verb}",
            prev.get("status") in {"preview", "preview_ready"} and [tuple(v.co) for v in g_u.data.vertices] == before_co,
            prev,
        )
        app = _run_program(window, {
            "mode": "APPLY",
            "write_set": wset,
            "operations": [{"kind": verb, "target": g_h, "parameters": params}],
        })
        check(f"staged_apply_{verb}", app.get("status") == "committed", app)
        g_u = bpy.data.objects["StageGarment"]
        after_co = [tuple(v.co) for v in g_u.data.vertices]
        check(f"staged_apply_mutated_{verb}", after_co != before_co, {"before": len(before_co), "after": len(after_co)})
        with bpy.context.temp_override(window=window):
            check(f"staged_undo_poll_{verb}", bpy.ops.ed.undo.poll())
            bpy.ops.ed.undo()
        bpy.context.view_layer.update()
        g_u = bpy.data.objects["StageGarment"]
        undone_co = [tuple(v.co) for v in g_u.data.vertices]
        check(
            f"staged_undo_restored_{verb}",
            len(undone_co) == len(before_co) and all((Vector(a) - Vector(b)).length < 1e-5 for a, b in zip(before_co, undone_co)),
            {"before": len(before_co), "undone": len(undone_co)},
        )

    # Staged B9 verification: ADD_ZIPPER (no leak on PREVIEW, 3D zipper preserved on APPLY),
    # STORE_MATERIAL_ATTR (tracked material, no leak on PREVIEW), HIDE_COVERED_BODY (deferred commit hook)
    for proc_op, proc_params in (
        ("ADD_ZIPPER", {"operation": "ADD_ZIPPER", "zipper_open": 0.4}),
        ("STORE_MATERIAL_ATTR", {"operation": "STORE_MATERIAL_ATTR", "attr_name": "angelo_part_factor"}),
    ):
        scene_queries.invalidate()
        g_u = bpy.data.objects["StageGarment"]
        g_h = scene_queries.object_handle(g_u)
        wset = [{"handle": g_h, "revision": scene_queries.object_revision(window, g_u)}]
        n_objs_before = len(bpy.data.objects)
        n_mats_before = len(bpy.data.materials)
        n_keys_before = len(bpy.data.shape_keys)
        prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": [{"kind": "garment_procedural_shell", "target": g_h, "parameters": proc_params}]})
        check(
            f"staged_preview_clean_{proc_op}",
            prev.get("status") in {"preview", "preview_ready"}
            and len(bpy.data.objects) == n_objs_before
            and len(bpy.data.materials) == n_mats_before
            and len(bpy.data.shape_keys) == n_keys_before,
            {"objs": (n_objs_before, len(bpy.data.objects)), "mats": (n_mats_before, len(bpy.data.materials)), "keys": (n_keys_before, len(bpy.data.shape_keys))},
        )
        app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": [{"kind": "garment_procedural_shell", "target": g_h, "parameters": proc_params}]})
        check(f"staged_apply_{proc_op}", app.get("status") == "committed", app)
        g_u = bpy.data.objects["StageGarment"]
        if proc_op == "ADD_ZIPPER":
            check(
                "staged_zipper_3d_preserved",
                g_u.data.shape_keys is not None and proc_spec.ZIPPER_OPEN_SK in g_u.data.shape_keys.key_blocks
                and "angelo_zipper_hardware" in g_u.vertex_groups,
                app.get("operation_results"),
            )
        else:
            check("staged_store_mat_attr_assigned", len(g_u.data.materials) > 0 and g_u.data.materials[0] is not None)
        with bpy.context.temp_override(window=window):
            if bpy.ops.ed.undo.poll():
                bpy.ops.ed.undo()
        bpy.context.view_layer.update()

    # Staged HIDE_COVERED_BODY + post-commit hook install_pending_procedural_modifiers
    scene_queries.invalidate()
    b_u = bpy.data.objects["StageBody"]
    r_u = bpy.data.objects["StageBody_Rig"]
    g_u = bpy.data.objects["StageGarment"]
    b_h, r_h, g_h = scene_queries.object_handle(b_u), scene_queries.object_handle(r_u), scene_queries.object_handle(g_u)
    hide_prog = {
        "read_set": [
            {"handle": g_h, "revision": scene_queries.object_revision(window, g_u)},
            {"handle": r_h, "revision": scene_queries.object_revision(window, r_u)},
        ],
        "write_set": [{"handle": b_h, "revision": scene_queries.object_revision(window, b_u)}],
        "operations": [{"kind": "garment_procedural_shell", "target": b_h, "parameters": {"operation": "HIDE_COVERED_BODY", "body_object": g_h, "occlusion_mode": "MASK_GEONODES", "margin_mm": 25.0}}],
    }
    n_ng_before = len(bpy.data.node_groups)
    prev_hide = _run_program(window, {"mode": "PREVIEW", **hide_prog})
    check("staged_preview_HIDE_COVERED_BODY", prev_hide.get("status") in {"preview", "preview_ready"} and len(bpy.data.node_groups) == n_ng_before, prev_hide)
    app_hide = _run_program(window, {"mode": "APPLY", **hide_prog})
    check("staged_apply_HIDE_COVERED_BODY", app_hide.get("status") == "committed", app_hide)
    b_u = bpy.data.objects["StageBody"]
    check(
        "staged_hide_body_commit_hook_installed",
        "_angelo_pending_hide_body_mod" not in b_u.data and proc_spec.BODY_MASK_MOD_NAME in b_u.modifiers,
    )
    with bpy.context.temp_override(window=window):
        if bpy.ops.ed.undo.poll():
            bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    b_u = bpy.data.objects["StageBody"]
    check("staged_hide_body_commit_hook_undo", proc_spec.BODY_MASK_MOD_NAME not in b_u.modifiers)
    b_u.data["_angelo_pending_hide_body_mod"] = '{"attr": "angelo_body_occluded"}'
    p_journal = []
    inst_h = proc_ops.install_pending_procedural_modifiers(bpy.context.scene, undo_journal=p_journal)
    check("staged_hide_body_rollback_hook_installed", b_u.name in inst_h and proc_spec.BODY_MASK_MOD_NAME in b_u.modifiers)
    p_journal[0]()
    check("staged_hide_body_commit_hook_rollback", proc_spec.BODY_MASK_MOD_NAME not in b_u.modifiers)

    # Staged CREATE_PRIMITIVE / CLONE_PATTERN / MIRROR_COPY via garment_pattern_tools (G7)
    for pat_op, pat_params in (
        ("CLONE_PATTERN", {"operation": "CLONE_PATTERN", "sew_to_source": True}),
        ("MIRROR_COPY", {"operation": "MIRROR_COPY", "mirror_plane": "LR"}),
        ("CREATE_PRIMITIVE", {"operation": "CREATE_PRIMITIVE", "primitive_shape": "RECTANGLE", "width_mm": 260.0, "height_mm": 360.0}),
    ):
        scene_queries.invalidate()
        g_u = bpy.data.objects["StageGarment"]
        g_h = scene_queries.object_handle(g_u)
        wset = [{"handle": g_h, "revision": scene_queries.object_revision(window, g_u)}]
        n_objs_before = len(bpy.data.objects)
        orig_nv = len(g_u.data.vertices)
        app_p = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": [{"kind": "garment_pattern_tools", "target": g_h, "parameters": pat_params}]})
        check(f"staged_pattern_{pat_op}", app_p.get("status") == "committed" and len(bpy.data.objects) == n_objs_before, app_p)
        if pat_op == "CLONE_PATTERN":
            g_u = bpy.data.objects["StageGarment"]
            raw_seams = str(g_u.data.get("angelo_seam_pairs", ""))
            check("staged_clone_no_private_seam_partner", "__angelo_copy_" not in raw_seams, raw_seams[:200])
            check(
                "public_name_regex_strips_hex_prefix",
                pat_ops._public_name(type("_O", (), {"name": "__angelo_copy_a1b2c3d4_Skirt_Front"})()) == "Skirt_Front",
            )
            seams_list = json.loads(raw_seams)
            mn_entries = [e for e in seams_list if isinstance(e, dict) and e.get("kind") == "SEAM_MN"]
            check(
                "staged_clone_seam_partner_rebased",
                bool(mn_entries) and all(
                    e.get("partner") == g_u.name and orig_nv <= e.get("vb_idx", -1) < len(g_u.data.vertices)
                    for e in mn_entries
                ),
                mn_entries[:2],
            )
        with bpy.context.temp_override(window=window):
            check(f"staged_undo_poll_pat_{pat_op}", bpy.ops.ed.undo.poll())
            bpy.ops.ed.undo()
        bpy.context.view_layer.update()

    # Staged apply_garment_pattern_tools translates policy_deny_read.Denied -> RefusalError(DECLINED, policy=deny_read)
    scene_queries.invalidate()
    g_u = bpy.data.objects["StageGarment"]
    g_h = scene_queries.object_handle(g_u)
    wset = [{"handle": g_h, "revision": scene_queries.object_revision(window, g_u)}]
    with mock.patch.object(pat_ops, "_dispatch_pattern_op", side_effect=policy_deny_read.Denied(policy_deny_read.TOOL_DENIED)):
        app_deny = _run_program(
            window,
            {
                "mode": "APPLY",
                "write_set": wset,
                "operations": [{"kind": "garment_pattern_tools", "target": g_h, "parameters": {"operation": "ADD_DART"}}],
            },
        )
    check(
        "staged_pattern_tools_deny_read_declined",
        app_deny.get("status") != "committed"
        and (app_deny.get("error_code") == "DECLINED" or "DECLINED" in json.dumps(app_deny)),
        {"status": app_deny.get("status"), "error_code": app_deny.get("error_code"), "error": app_deny.get("error")},
    )

    state["success"] = all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    print("ANGELO_GARMENT_PATTERN_RETOPO_TEST_OK")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        state["traceback"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        raise
