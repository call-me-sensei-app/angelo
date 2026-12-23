# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end Blender verification of Angelo Foliage Studio (all 6 modes, strokes, shaders, LODs, library, actions)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path
import tempfile

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-foliage-qa"))
OUT.mkdir(parents=True, exist_ok=True)
# Isolate Angelo's foliage library inside the QA dir BEFORE importing angelo_agent so ~/.angelo is never touched.
os.environ["ANGELO_LIBRARY_DIR"] = str((OUT / "library").resolve())

import json  # noqa: E402
import math  # noqa: E402
import traceback  # noqa: E402

import bpy  # noqa: E402
import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    foliage_gen_ops,
    foliage_library,
    foliage_points,
    foliage_program,
    foliage_stroke,
    foliage_system,
    foliage_ui,
    grant_guard,
    scatter_paint,
    scatter_spec,
    scatter_system,
    scatter_wind,
)

REPORT = {"success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)
    if not passed:
        raise AssertionError(f"CHECK FAILED [{name}]: {detail}")


def write_test_photo(path):
    """Write a 128x128 synthetic blue-flower botanical atlas PNG on magenta background via Blender."""
    size = 128
    arr = np.zeros((size, size, 4), dtype=np.float32)
    arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3] = 1.0, 0.0, 1.0, 1.0
    arr[18:56, 16:50, :3] = (0.32, 0.62, 0.96)
    arr[20:54, 70:108, :3] = (0.28, 0.56, 0.92)
    arr[68:116, 12:52, :3] = (0.18, 0.54, 0.16)
    arr[70:114, 68:104, :3] = (0.22, 0.58, 0.18)
    arr[64:120, 56:62, :3] = (0.16, 0.45, 0.14)
    img = bpy.data.images.new("TestFlowerAtlas", width=size, height=size, alpha=True)
    img.pixels.foreach_set(arr.reshape(-1))
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def setup_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=24, y_subdivisions=24, size=16.0)
    terrain = bpy.context.active_object
    terrain.name = "MeadowGround"
    for v in terrain.data.vertices:
        v.co.z = 0.6 * math.sin(v.co.x * 0.3) * math.cos(v.co.y * 0.3)
    mask_attr = terrain.data.attributes.new("angelo_sediment_mask", "FLOAT", "POINT")
    mask_attr.data.foreach_set("value", np.array([1.0 if v.co.x > 0.5 else 0.0 for v in terrain.data.vertices], dtype=np.float32))
    terrain.data.update()

    plants = []
    for name, radius, z in (("Poppy", 0.25, -40.0), ("Wheat", 0.22, -45.0), ("Shrub", 0.45, -50.0)):
        bpy.ops.mesh.primitive_ico_sphere_add(radius=radius, location=(0.0, 0.0, z))
        obj = bpy.context.active_object
        obj.name = name
        plants.append(obj)
    bpy.context.view_layer.update()
    return terrain, plants


def main():
    if not hasattr(bpy.types.WindowManager, "angelo_foliage_studio"):
        foliage_ui.register()

    terrain, (poppy, wheat, shrub) = setup_scene()

    # 1. Paint-first zero-setup system & describe_system
    bpy.context.view_layer.objects.active = terrain
    system, idx0 = foliage_system.add_species(bpy.context, None, [poppy], name="Poppy", z_offset=-0.04, align=0.5)
    bpy.context.view_layer.update()
    before = scatter_system.facts(system, bpy.context.evaluated_depsgraph_get())
    desc = foliage_system.describe_system(system)
    check("paint_first_starts_empty_and_describes",
          before["instances"] == 0 and idx0 == 0 and desc["surface"] == "MeadowGround" and len(desc["palette"]) == 1,
          json.dumps(desc))

    # 2. Multi-species palette + rename-proof sync + Wind preservation
    system, _ = foliage_system.add_species(bpy.context, system, [wheat], name="Wheat", mix_weight=2.0, z_offset=-0.02)
    system, _ = foliage_system.add_species(bpy.context, system, [shrub], name="Shrub", mix_weight=1.0)
    poppy.name = "PoppyRenamed"
    scatter_wind.apply(bpy.context, system, strength=6.0)
    p0 = foliage_system.place_single(system, 0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), scale=1.5, yaw_rad=0.8, z_offset=-0.04)
    foliage_system.place_single(system, 1, (2.0, 0.0, 0.0), (0.0, 0.0, 1.0), scale=1.2, yaw_rad=1.5, z_offset=-0.02)
    foliage_system.place_single(system, 2, (4.0, 0.0, 0.0), (0.0, 0.0, 1.0), scale=1.0, yaw_rad=0.0)
    check("single_stamp_and_z_offset",
          len(system.data.vertices) == 3 and abs(system.data.vertices[p0].co.z - (-0.04)) < 1e-4,
          f"verts={len(system.data.vertices)}, z0={system.data.vertices[p0].co.z:.4f}")

    # Removing middle species keeps renamed Poppy(0) & remaps Shrub(2->1) and preserves wind!
    foliage_system.remove_species(bpy.context, system, 1)
    pos, lay, _a, _r, _s, _id = foliage_points.read_point_cloud(system.data)
    check("rename_proof_remove_remaps_and_keeps_wind",
          len(pos) == 2 and sorted(lay.tolist()) == [0, 1] and scatter_wind.wind_of(system) is not None,
          f"layers={lay.tolist()}")

    # 3. Atomic G/R/S snapshot cancel restore + snap + delete
    foliage_system.set_selected_indices(system, [0], mode="REPLACE")
    snap = foliage_system.snapshot_selected(system)
    foliage_system.apply_snapshot_transform(system, snap, delta_world=(3.0, 2.0, 1.0), total_yaw=1.2, total_scale=2.5)
    foliage_system.restore_snapshot(system, snap)
    pos_restored, _, _, _, scl_restored, _ = foliage_points.read_point_cloud(system.data)
    check("snapshot_cancel_restores_exact_state",
          abs(pos_restored[0, 0] - 0.0) < 1e-5 and abs(scl_restored[0] - 1.5) < 1e-5,
          f"pos={pos_restored[0].tolist()}, scl={scl_restored[0]:.4f}")

    foliage_system.transform_selected_points(system, delta_world=(1.0, 0.5, 2.0), delta_yaw=0.5, scale_factor=1.25)
    snapped = foliage_system.snap_selected_to_surface(bpy.context, system)
    pos3, _, _, _, _, _ = foliage_points.read_point_cloud(system.data)
    deleted = foliage_system.delete_selected_points(system)
    check("transform_snap_and_delete",
          snapped == 1 and pos3[0, 2] < 1.0 and deleted == 1 and len(system.data.vertices) == 1)

    # 4. Headless angelo.foliage_stroke across PAINT, REAPPLY (+smooth), ERASE (target density), SINGLE, FILL
    res_p = bpy.ops.angelo.foliage_stroke(
        "EXEC_DEFAULT", system=system.name, mode="PAINT",
        path=json.dumps([[-4.0, -2.0, 3.0], [0.0, -2.0, 3.0], [4.0, -2.0, 3.0]]),
        radius=2.2, density=3.0, use_brush_density=True, strength=1.0, seed=19)
    rcpt_p = json.loads(system[foliage_stroke.RECEIPT])
    check("stroke_paint_places_and_writes_receipt",
          res_p == {"FINISHED"} and rcpt_p["placed"] > 10 and rcpt_p["total_painted"] > 10, json.dumps(rcpt_p))

    res_r = bpy.ops.angelo.foliage_stroke(
        "EXEC_DEFAULT", system=system.name, mode="REAPPLY",
        path=json.dumps([[0.0, -2.0, 3.0]]), radius=3.5, strength=1.0,
        do_scale=True, do_rotation=True, do_z_offset=True, do_smooth=True, seed=21)
    rcpt_r = json.loads(system[foliage_stroke.RECEIPT])
    check("stroke_reapply_with_smooth_safe",
          res_r == {"FINISHED"} and rcpt_r["reapplied"] > 0, json.dumps(rcpt_r))

    before_erase = len(system.data.vertices)
    res_e_keep = bpy.ops.angelo.foliage_stroke(
        "EXEC_DEFAULT", system=system.name, mode="ERASE",
        path=json.dumps([[0.0, -2.0, 3.0]]), radius=2.5, strength=1.0, every_layer=True,
        erase_target_density=5.0, seed=22)
    rcpt_e_keep = json.loads(system[foliage_stroke.RECEIPT])
    res_e = bpy.ops.angelo.foliage_stroke(
        "EXEC_DEFAULT", system=system.name, mode="ERASE",
        path=json.dumps([[0.0, -2.0, 3.0]]), radius=2.5, strength=1.0, every_layer=True,
        erase_target_density=0.05, seed=23)
    rcpt_e = json.loads(system[foliage_stroke.RECEIPT])
    check("stroke_erase_to_target_density",
          res_e_keep == {"FINISHED"} and rcpt_e_keep["removed"] == 0
          and res_e == {"FINISHED"} and rcpt_e["removed"] > 0 and len(system.data.vertices) < before_erase,
          json.dumps({"keep": rcpt_e_keep, "thin": rcpt_e}))

    # 5. Mask-aware fill + missing mask refusal + negative-scale terrain normal flip
    missing_refused = False
    try:
        foliage_system.fill_surface(bpy.context, system, terrain, mask_attr="no_such_mask", seed=1)
    except scatter_spec.ScatterError:
        missing_refused = True
    fill_res = foliage_system.fill_surface(
        bpy.context, system, terrain, density_override=1.5, mask_attr="angelo_sediment_mask", seed=42)
    check("mask_fill_and_missing_mask_refusal", missing_refused and fill_res["placed"] > 15, str(fill_res))

    bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, size=6.0, location=(20.0, 0.0, 0.0))
    neg_ground = bpy.context.active_object
    neg_ground.name = "MirroredGround"
    neg_ground.scale = (-1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    neg_sys, _ = foliage_system.add_species(bpy.context, None, [poppy], name="NegPoppy", surface=neg_ground, slope_max=20.0)
    neg_fill = foliage_system.fill_surface(bpy.context, neg_sys, neg_ground, density_override=1.0, seed=5)
    check("negative_scale_fill_flips_normals", neg_fill["placed"] > 5, str(neg_fill))

    # 6. Photo-to-Foliage 5-step pipeline: cutout shader order, dual mats, LODs, confined library & re-import
    photo_file = OUT / "blue_poppy_atlas.png"
    write_test_photo(photo_file)
    bpy.context.view_layer.objects.active = system
    receipt = foliage_gen_ops.start_generation(
        bpy.context, str(photo_file), name="BluePoppy", shape_hint="AUTO", budget="MEDIUM",
        use_ai=False, add_to_palette=True, add_lods=True, save_asset=True, seed=7, sync=True)
    plant_obj = bpy.data.objects.get(receipt["object"])
    mat = plant_obj.data.materials[0]
    mix_nodes = [n for n in mat.node_tree.nodes if n.type == "MIX_SHADER"]
    has_transparent_outer = any(
        any(l.from_node.type == "BSDF_TRANSPARENT" for l in m.inputs[1].links)
        and any(l.from_socket.name == "Alpha" for l in m.inputs["Fac"].links)
        for m in mix_nodes
    )
    asset_path = Path(receipt["asset_path"])
    lib_root = foliage_library.library_root().resolve()
    check("photo_to_foliage_shader_lods_and_confined_library",
          plant_obj is not None
          and has_transparent_outer
          and mat.use_backface_culling is False
          and len(plant_obj.data.materials) == 2
          and foliage_gen_ops.WIND_MASK_ATTR in plant_obj.data.attributes
          and foliage_gen_ops.FLUTTER_MODIFIER not in plant_obj.modifiers
          and receipt["lods"] and len(receipt["lods"]["levels"]) == 2
          and asset_path.is_file() and str(asset_path.resolve()).startswith(str(lib_root))
          and Path(receipt["thumb_path"]).is_file(),
          json.dumps(receipt))

    # Re-import from library is visible, and path traversal outside library is refused!
    imported = foliage_library.import_library_plant(bpy.context, "BluePoppy")
    traversal_refused = False
    try:
        foliage_library.import_library_plant(bpy.context, str(OUT / "../escape.blend"))
    except scatter_spec.ScatterError:
        traversal_refused = True
    check("library_reimport_visible_and_traversal_refused",
          imported is not None and not imported.hide_viewport and traversal_refused)

    # 7. Script billing refusal (grant_guard) + live RNA sliders + typed v3.0.0 actions
    script_refused = False
    with grant_guard.agent_script():
        try:
            res_bill = bpy.ops.angelo.foliage_generate("EXEC_DEFAULT", filepath=str(photo_file), use_ai=True)
            script_refused = (res_bill == {"CANCELLED"})
        except RuntimeError:
            script_refused = True
    check("paid_ai_refused_inside_agent_script", script_refused)

    settings = bpy.context.window_manager.angelo_foliage_studio
    settings.active_species = 0
    settings.mix_0 = 4.5
    settings.sp_z_offset = -0.07
    pal_live = foliage_system.read_palette(system)
    check("live_rna_sliders_write_palette",
          abs(pal_live[0]["mix_weight"] - 4.5) < 1e-4 and abs(pal_live[0]["z_offset"] - (-0.07)) < 1e-4,
          str(pal_live[0]))

    act_desc = foliage_program.apply_foliage_studio(
        bpy.context, {"kind": "foliage_studio", "parameters": {"operation": "DESCRIBE", "system_object": system.name}})
    act_lib = foliage_program.apply_foliage_studio(
        bpy.context, {"kind": "foliage_studio", "parameters": {"operation": "LIST_LIBRARY"}})
    act_gen = foliage_program.apply_foliage_generate(
        bpy.context, {"kind": "foliage_generate", "parameters": {
            "photo_path": str(photo_file), "plant_name": "AgentPoppy", "shape": "FLOWER",
            "budget": "LOW", "add_to_palette": False, "save_asset": True, "seed": 3}})
    check("typed_v300_actions_execute_cleanly",
          act_desc["system"] == system.name and len(act_lib["plants"]) >= 1 and act_gen["object"] == "AgentPoppy",
          json.dumps({"lib": len(act_lib["plants"]), "gen": act_gen["object"]}))

    REPORT["success"] = True
    (OUT / "foliage-report.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    print(f"ANGELO_FOLIAGE PASS ({len(REPORT['checks'])} checks)")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        REPORT["error"] = traceback.format_exc()
        (OUT / "foliage-report.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)
