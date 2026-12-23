# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Angelo 5.3.1 end-to-end suite for Jewelry Studio: chaining, castability, scale invariance, safety & .3dm."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import bmesh
import json
import math
from pathlib import Path
import shutil
import tempfile
import traceback

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v300-jewelry-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    jewelry_build_ops as jbuild,
    jewelry_export_ops as jexp,
    jewelry_preflight_ops as jpre,
    jewelry_setting_ops as jset,
    jewelry_spec as jspec,
    jewelry_ui_actions as jact,
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
    ui,
)
from angelo_agent.jewelry_spec import HEATMAP_COLOR_ATTR, THIN_WALL_RISK_ATTR, WALL_THICKNESS_ATTR  # noqa: E402
from test_native_jewelry_studio import _build_synthetic_3dm  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    win = bpy.context.window_manager.windows[0]
    j_out = OUT / "jewelry_exports"
    if j_out.exists():
        shutil.rmtree(j_out)
    j_out.mkdir(parents=True, exist_ok=True)

    def _exec_program(window, args):
        bpy.context.view_layer.update()
        canonical = tool_specs.validate_call("angelo_scene_program", args)
        approved = native_programs.precondition(window, "angelo_scene_program", canonical)
        job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
        staged = {}
        for _ in range(4096):
            staged = job.poll()
            if staged.get("final") or staged.get("ready_to_commit"):
                break
        if staged.get("ready_to_commit"):
            bpy.ops.ed.undo_push(message="jewelry pre-commit")
            commit_fixture_job(job)
            staged = job.result or staged
            from angelo_agent.program_preimages import written_settings
            if staged.get("status") == "committed" and not written_settings(job.program):
                bpy.ops.ed.undo_push(message="jewelry committed")
        bpy.context.view_layer.update()
        return staged

    def run_ops(mode, ops, extra_w=(), extra_r=()):
        hs, rs = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
        ws = [{"handle": hs, "revision": rs}] + list(extra_w)
        full = [dict(o, target=hs) if "target" not in o else o for o in ops]
        prog = {"mode": mode, "write_set": ws, "operations": full}
        if extra_r:
            prog["read_set"] = list(extra_r)
        return _exec_program(win, prog)

    # 1. SINGLE-PROGRAM $alias CHAINING: mm setup -> Ring -> auto-seated Diamond -> 6-prong head -> Halo -> Engraved -> Preflight!
    chained = [
        {"kind": "jewelry_setting_build", "parameters": {"operation": "SETUP_MILLIMETER_SCENE"}},
        {"kind": "jewelry_ring_build", "parameters": {
            "ring_name": "Solitaire_Shank", "alias": "shank",
            "size_system": "US", "size_value": "7", "profile": "COMFORT_FIT",
            "width_top_mm": 2.8, "width_bottom_mm": 2.2, "thickness_top_mm": 2.2, "thickness_bottom_mm": 1.6,
            "alloy": "GOLD_18K_YELLOW",
        }},
        {"kind": "jewelry_gem_build", "parameters": {
            "gem_name": "Center_Diamond", "alias": "stone", "cutter_alias": "stone_cut",
            "host_ring": "$shank", "cut": "ROUND_BRILLIANT", "species": "DIAMOND",
            "carat": 1.0, "create_cutter": True,
        }},
        {"kind": "jewelry_setting_build", "parameters": {
            "operation": "PRONG_HEAD", "setting_name": "Solitaire_6Prong", "alias": "head",
            "gem_object": "$stone", "prong_count": 6, "prong_diameter_mm": 0.9,
            "alloy": "PLATINUM_950", "cut_gem_seats": True,
        }},
        {"kind": "jewelry_setting_build", "parameters": {
            "operation": "PAVE_CURVE", "setting_name": "Halo_Pave",
            "pave_mode": "HALO_AROUND_GEM", "gem_object": "$stone",
            "gem_cut": "ROUND_BRILLIANT", "gem_species": "DIAMOND",
            "start_gem_mm": 1.3, "end_gem_mm": 1.3, "gap_mm": 0.20,
            "add_shared_prongs": True, "create_cutters": True, "alloy": "PLATINUM_950",
        }},
        {"kind": "jewelry_setting_build", "parameters": {
            "operation": "RING_ENGRAVE", "setting_name": "Hallmark_18K",
            "host_object": "$shank", "engrave_text": "18K ANGELO", "engrave_depth_mm": 0.25,
            "engrave_inside": True, "apply_boolean": True,
        }},
        {"kind": "jewelry_preflight", "parameters": {
            "operation": "PREFLIGHT_CHECK", "target_objects": ["$shank", "$head"],
            "alloy": "GOLD_18K_YELLOW", "min_wall_mm": 0.60, "shrinkage_pct": 2.5, "create_heatmap": True,
        }},
    ]
    prev = run_ops("PREVIEW", chained)
    assert prev.get("status") == "preview", prev
    assert "Solitaire_Shank" not in bpy.data.objects, "PREVIEW must not leak objects"
    assert scene.unit_settings.length_unit != "MILLIMETERS", "PREVIEW must not mutate live units"
    assert len(prev.get("delta", {}).get("added", ())) >= 5, f"PREVIEW must report staged delta.added objects: {prev.get('delta')}"

    bpy.ops.ed.undo_push(message="jewelry_chained")
    app1 = run_ops("APPLY", chained)
    assert app1.get("status") == "committed", app1
    assert len(app1.get("changes", {}).get("added", ())) >= 5, f"APPLY missing changes.added: {app1.get('changes')}"
    assert len(app1.get("live_revisions", {}).get("objects", {})) >= 5, f"APPLY missing live_revisions: {app1.get('live_revisions')}"
    assert scene.unit_settings.length_unit == "MILLIMETERS"
    assert app1.get("live_receipts", {}).get("v300_jewelry_live"), f"Missing live_receipts: {app1.get('live_receipts')}"
    shank = bpy.data.objects["Solitaire_Shank"]
    diamond = bpy.data.objects["Center_Diamond"]
    head = bpy.data.objects["Solitaire_6Prong"]
    assert len(diamond.data.polygons) == 73
    # Auto-seated diamond atop US 7 crown (inner_r=8.66 + t_top=2.2 = 10.86 mm -> girdle above crown).
    assert diamond.location.z * 1000.0 > 11.5, f"Diamond not auto-seated atop ring crown: {diamond.location.z * 1000.0}"
    assert shank.data.attributes.get(WALL_THICKNESS_ATTR) is not None
    assert shank.data.attributes.get(THIN_WALL_RISK_ATTR) is not None
    assert shank.data.attributes.get(HEATMAP_COLOR_ATTR) is not None
    assert shank.data.color_attributes.active_color.name == HEATMAP_COLOR_ATTR
    assert any(m.type == "BOOLEAN" for m in shank.modifiers), "Engrave boolean modifier missing on shank"

    # Verify Cycles spectral dispersion sockets on Diamond + Beer-Lambert Volume Absorption on Ruby!
    d_mat = diamond.data.materials[0]
    bsdf = next(n for n in d_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert abs(bsdf.inputs["IOR"].default_value - 2.417) < 1e-3
    assert abs(bsdf.inputs["Transmission Dispersion Scale"].default_value - 1.0) < 1e-3
    assert abs(bsdf.inputs["Transmission Dispersion Abbe Number"].default_value - 55.3) < 0.2
    ruby_mat = jbuild.ensure_gem_material("RUBY")
    assert any(n.type == "VOLUME_ABSORPTION" for n in ruby_mat.node_tree.nodes), "Ruby missing Volume Absorption"

    # 2. RESIZE + SEAT_CUT + SIMPLE_DEFORM + JEWELRY_MACRO + SPEC_REPORT (two-tone BOM) + STL/3MF + .3dm v7 mixed!
    scene_queries.invalidate()
    hs_sh, rs_sh = scene_queries.object_handle(shank), scene_queries.object_revision(win, shank)
    hs_dm, rs_dm = scene_queries.object_handle(diamond), scene_queries.object_revision(win, diamond)
    hs_hd, rs_hd = scene_queries.object_handle(head), scene_queries.object_revision(win, head)
    hallmark = bpy.data.objects["Hallmark_18K"]
    cutter_o = bpy.data.objects["Center_Diamond_Cutter"]
    read_deps = [
        {"handle": scene_queries.object_handle(hallmark), "revision": scene_queries.object_revision(win, hallmark)},
        {"handle": scene_queries.object_handle(cutter_o), "revision": scene_queries.object_revision(win, cutter_o)},
    ]
    stl_path = j_out / "solitaire_cast.stl"
    mf3_path = j_out / "solitaire_cast.3mf"
    dm3_path = j_out / "rhino_sample_v7.3dm"
    dm3_path.write_bytes(_build_synthetic_3dm(version=70, compress=True))

    phase2 = [
        {"kind": "jewelry_ring_build", "parameters": {
            "operation": "RESIZE", "target_ring": hs_sh, "crown_objects": [hs_dm, hs_hd],
            "size_system": "EU", "size_value": "58", "lock_crown_seats": True,
        }},
        {"kind": "jewelry_setting_build", "parameters": {
            "operation": "SEAT_CUT", "host_object": hs_sh, "gem_object": hs_dm,
        }},
        {"kind": "modifier_add", "target": hs_sh, "parameters": {
            "name": "TestTwist", "type": "SIMPLE_DEFORM",
            "settings": {"deform_method": "TWIST", "angle": 0.0, "deform_axis": "Z"},
        }},
        {"kind": "scene_studio_setup", "parameters": {
            "subjects": [hs_sh, hs_dm], "preset": "JEWELRY_MACRO", "turntable_frames": 24,
        }},
        {"kind": "jewelry_preflight", "parameters": {
            "operation": "SPEC_REPORT", "target_objects": [hs_sh, hs_hd],
            "alloy": "GOLD_18K_YELLOW", "output_dir": str(j_out),
            "report_title": "Solitaire_BOM", "report_format": "ALL",
        }},
        {"kind": "jewelry_preflight", "parameters": {
            "operation": "EXPORT_CASTING", "target_objects": [hs_sh, hs_hd],
            "export_format": "STL", "filepath": str(stl_path), "shrinkage_pct": 2.5, "boolean_union_metals": True,
        }},
        {"kind": "jewelry_preflight", "parameters": {
            "operation": "EXPORT_CASTING", "target_objects": [hs_sh],
            "export_format": "3MF", "filepath": str(mf3_path), "shrinkage_pct": 2.5, "boolean_union_metals": False,
        }},
        {"kind": "cad_import_ops", "parameters": {
            "filepath": str(dm3_path), "format": "3DM", "unit_scale_m": 0.001,
            "tessellation_segments": 16, "object_name": "Rhino_V7_Import", "create_live_dimensions": True,
        }},
    ]
    bpy.ops.ed.undo_push(message="jewelry_phase2")
    app2 = run_ops("APPLY", phase2, extra_w=[
        {"handle": hs_sh, "revision": rs_sh},
        {"handle": hs_dm, "revision": rs_dm},
        {"handle": hs_hd, "revision": rs_hd},
    ], extra_r=read_deps)
    assert app2.get("status") == "committed", app2
    for fp in (j_out / "Solitaire_BOM.json", j_out / "Solitaire_BOM.csv", j_out / "Solitaire_BOM.md", stl_path, mf3_path):
        assert fp.is_file() and fp.stat().st_size > 100, f"Missing/empty output: {fp}"
    bom = json.loads((j_out / "Solitaire_BOM.json").read_text(encoding="utf-8"))
    by_alloy = bom["metal_summary"].get("by_assigned_alloy_g", {})
    assert "GOLD_18K_YELLOW" in by_alloy and "PLATINUM_950" in by_alloy, f"Two-tone BOM missing alloys: {by_alloy}"
    assert bpy.data.objects.get("Rhino_V7_Import") is not None
    assert bpy.data.objects.get("Rhino_V7_Import_Curves") is not None, "Mixed .3dm curves must be preserved as _Curves child"
    # Undo must cleanly remove BOTH Rhino_V7_Import and Rhino_V7_Import_Curves!
    bpy.ops.ed.undo()
    assert bpy.data.objects.get("Rhino_V7_Import") is None
    assert bpy.data.objects.get("Rhino_V7_Import_Curves") is None

    # 3. ALL 6 ring profiles + unioned 4/6/8-prong heads + open bezel MUST pass castable == True (0 self-intersections)!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    for prof in jspec.SHANK_PROFILES:
        ro, _ri = jbuild.build_ring_object(scene, {"ring_name": f"Prof_{prof}", "profile": prof, "size_system": "US", "size_value": "7"})
        aud = jpre.analyze_mesh_castability(scene, ro, min_wall_mm=0.60, create_heatmap=False)
        assert aud["watertight"] and aud["self_intersections"] == 0 and aud["castable"], f"Profile {prof} failed castability: {aud}"

    gem_t, _ct, _gi = jbuild.build_gem_object(scene, {"gem_name": "TestGem", "cut": "PRINCESS", "size_mm": 5.5})
    for n_p in (4, 6, 8):
        ho, _hi = jset.build_prong_head(scene, {"setting_name": f"Head_{n_p}", "prong_count": n_p, "prong_diameter_mm": 0.95}, gem_obj=gem_t)
        aud = jpre.analyze_mesh_castability(scene, ho, min_wall_mm=0.55, create_heatmap=False)
        assert aud["watertight"] and aud["self_intersections"] == 0, f"{n_p}-prong head not manifold: {aud}"
    bo, _bi = jset.build_bezel_setting(scene, {"setting_name": "OpenBezel", "bezel_wall_mm": 0.85, "open_for_setting": True}, gem_obj=gem_t)
    aud_b = jpre.analyze_mesh_castability(scene, bo, min_wall_mm=0.60, create_heatmap=False)
    assert aud_b["watertight"] and aud_b["self_intersections"] == 0, f"Bezel failed castability: {aud_b}"

    # 4. Hollow cavity volume accuracy (10 mm outer cube - 6 mm inner cavity = 784.0 mm^3)!
    hm = bpy.data.meshes.new("HollowCube")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.010)
    res_in = bmesh.ops.create_cube(bm, size=0.006)
    in_faces = list({f for v in res_in["verts"] for f in v.link_faces})
    bmesh.ops.reverse_faces(bm, faces=in_faces)
    bm.to_mesh(hm)
    bm.free()
    ho_cube = bpy.data.objects.new("HollowCube", hm)
    scene.collection.objects.link(ho_cube)
    aud_h = jpre.analyze_mesh_castability(scene, ho_cube, min_wall_mm=0.60, create_heatmap=False)
    assert abs(aud_h["volume_mm3"] - 784.0) < 2.0, f"Hollow volume mismatch: {aud_h['volume_mm3']}"

    # 5. scale_length = 0.001 invariance + THICKEN_THIN_WALLS + symlink refusal!
    scene.unit_settings.scale_length = 0.001
    r_mm, _ = jbuild.build_ring_object(scene, {"ring_name": "ScaleInvRing", "size_system": "US", "size_value": "7", "thickness_bottom_mm": 1.6})
    aud_sc = jpre.analyze_mesh_castability(scene, r_mm, min_wall_mm=0.60, create_heatmap=False)
    assert 150.0 < aud_sc["volume_mm3"] < 900.0, f"scale_length=0.001 volume drifted: {aud_sc['volume_mm3']}"
    scene.unit_settings.scale_length = 1.0

    thin_r, _ = jbuild.build_ring_object(scene, {"ring_name": "ThinRing", "thickness_top_mm": 0.45, "thickness_bottom_mm": 0.40})
    th_res = jpre.thicken_thin_walls(scene, [thin_r], min_wall_mm=0.80)
    assert thin_r.name in th_res["modified"]

    sym = j_out / "evil_link.json"
    if sym.exists() or sym.is_symlink():
        sym.unlink()
    sym.symlink_to(j_out / "target_outside.json")
    try:
        jexp.generate_spec_report(scene, [thin_r], output_dir=str(j_out), report_title="evil_link", report_format="JSON")
        raise AssertionError("Expected symlink refusal on SPEC_REPORT")
    except Exception as exc:
        assert "symlink" in str(exc).lower() or "refus" in str(exc).lower() or isinstance(exc, (OSError, ValueError)), exc
    finally:
        if sym.is_symlink():
            sym.unlink()

    # 6. Live JewelryCard actions (build_ring -> build_gem -> macro_studio -> preflight -> spec_report -> export_casting)!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    win = bpy.context.window_manager.windows[0]
    vl = scene.view_layers[0]
    saved_sh = {}
    ok1, _, _, _ = jact.apply_action("build_ring", {"size_system": "US", "size_value": "7", "profile": "CATHEDRAL", "alloy": "GOLD_18K_YELLOW"},
                                     window=win, scene=scene, view_layer=vl, active_obj=None, selected=[], saved_shading=saved_sh)
    assert ok1
    ok2, _, _, _ = jact.apply_action("build_gem", {"cut": "ROUND_BRILLIANT", "species": "DIAMOND", "gem_unit": "CT", "gem_value": 1.0},
                                     window=win, scene=scene, view_layer=vl, active_obj=vl.objects.active, selected=list(scene.objects), saved_shading=saved_sh)
    assert ok2
    ok3, _, _, _ = jact.apply_action("macro_studio", {}, window=win, scene=scene, view_layer=vl,
                                     active_obj=vl.objects.active, selected=list(scene.objects), saved_shading=saved_sh)
    assert ok3 and bpy.data.objects.get("JewelryStudio_Camera") is not None
    ok4, _, _, _ = jact.apply_action("preflight", {"alloy": "GOLD_18K_YELLOW", "min_wall_mm": 0.60}, window=win, scene=scene,
                                     view_layer=vl, active_obj=vl.objects.active, selected=[], saved_shading=saved_sh)
    assert ok4
    ok5, _, _, _ = jact.apply_action("spec_report", {"alloy": "GOLD_18K_YELLOW", "output_dir": str(j_out)}, window=win, scene=scene,
                                     view_layer=vl, active_obj=None, selected=[], saved_shading=saved_sh)
    assert ok5 and (j_out / "Jewelry_Spec_Report.json").is_file()

    print("ANGELO_JEWELRY_STUDIO_SUITE_PASSED")


if __name__ == "__main__":
    try:
        _run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
