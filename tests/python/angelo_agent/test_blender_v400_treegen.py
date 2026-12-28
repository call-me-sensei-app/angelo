# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end real Blender 5.3 verification of Angelo v4.0.0 TreeGen Native Botany Studio."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
from pathlib import Path  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-treegen-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ["ANGELO_LIBRARY_DIR"] = str((OUT / "library").resolve())

import bpy  # noqa: E402
import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    action_v400_registry,
    foliage_library,
    foliage_system,
    foliage_ui,
    terrain_biome_scatter,
)
from angelo_agent.studios.treegen import native as tg_native  # noqa: E402
from angelo_agent.studios.treegen import spec as tg_spec  # noqa: E402

REPORT = {"success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)
    if not passed:
        raise AssertionError(f"CHECK FAILED [{name}]: {detail}")


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.types.WindowManager, "angelo_foliage_studio"):
        foliage_ui.register()

    st = tg_native.native_status()
    check("native_library_loaded", st.get("available") and st.get("species_count", 0) >= 2137, st)

    # Create terrain surface for Foliage Studio Palette & Biome Scatter tests.
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=20.0)
    terrain = bpy.context.active_object
    terrain.name = "ForestFloor"
    for attr_name in ("angelo_sediment_mask", "angelo_cliff_mask", "angelo_flow_mask"):
        a = terrain.data.attributes.new(attr_name, "FLOAT", "POINT")
        a.data.foreach_set("value", np.full(len(terrain.data.vertices), 0.85, dtype=np.float32))
    terrain.data.update()

    # 1. CATALOG read-only query
    cat = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {"kind": "treegen_studio", "parameters": {"operation": "CATALOG", "query": "Oak", "kind": "tree", "limit": 10}},
    )
    check("catalog_search", cat["ok"] and any(m["name"] == "English Oak" for m in cat["details"]["matches"]), cat["details"]["match_count"])

    # 2. GROW_PLANT with PBR, wind flutter, parametric LODs, textured octahedral impostor, Palette & Library save
    grow = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {
            "kind": "treegen_studio",
            "parameters": {
                "operation": "GROW_PLANT",
                "species": "English Oak",
                "object_name": "HeroOak",
                "seed": 42,
                "height": 9.0,
                "resolution": 256,
                "shader_mode": "PORTABLE",
                "add_wind_flutter": True,
                "add_lods": True,
                "include_impostor": True,
                "impostor_grid": 4,
                "impostor_resolution": 128,
                "add_to_palette": True,
                "surface_object": "ForestFloor",
                "save_asset": True,
            },
        },
    )
    check("grow_english_oak_ok", grow["ok"], grow)
    oak = bpy.data.objects.get("HeroOak")
    oak_mat_idx = np.empty(len(oak.data.polygons), dtype=np.int32) if oak else np.zeros(0, dtype=np.int32)
    if oak is not None:
        oak.data.polygons.foreach_get("material_index", oak_mat_idx)
    check("oak_mesh_attributes", (
        oak is not None
        and len(oak.data.materials) == 2
        and int((oak_mat_idx == 0).sum()) > 1000
        and int((oak_mat_idx == 1).sum()) > 1000
        and "UVMap" in oak.data.uv_layers
        and "Col" in oak.data.attributes
        and oak.data.attributes["Col"].data_type == "FLOAT_COLOR"
        and "wind_mask" in oak.data.attributes
        and "wind_rgba" in oak.data.attributes
        and "Angelo Foliage Wind Flutter" in oak.modifiers
        and tg_spec.TREEGEN_RECIPE_KEY in oak
    ), f"mats={len(oak.data.materials) if oak else 0} wood={int((oak_mat_idx == 0).sum())} leaf={int((oak_mat_idx == 1).sum())}")

    # Verify parametric LOD1 & LOD2 exist, share LOD0 materials, preserve multi-material indices, and reduce tris.
    lods = grow["details"]["lods"]
    lod_levels = lods["levels"]
    check("parametric_lods_built", len(lod_levels) == 2 and lod_levels[0]["method"] == "PARAMETRIC_TREEGEN", lod_levels)
    lod1 = bpy.data.objects.get(lod_levels[0]["object"])
    lod2 = bpy.data.objects.get(lod_levels[1]["object"])
    lod1_mi = np.empty(len(lod1.data.polygons), dtype=np.int32) if lod1 else np.zeros(0, dtype=np.int32)
    if lod1 is not None:
        lod1.data.polygons.foreach_get("material_index", lod1_mi)
    check("lods_reduce_tris_and_share_mats", (
        lod1 is not None and lod2 is not None
        and lod_levels[1]["tris"] < lod_levels[0]["tris"] < grow["details"]["tris"]
        and lod1.data.materials[0] == oak.data.materials[0]
        and int((lod1_mi == 0).sum()) > 0
        and int((lod1_mi == 1).sum()) > 0
    ), f"LOD0={grow['details']['tris']} LOD1={lod_levels[0]['tris']} LOD2={lod_levels[1]['tris']}")

    # Verify textured alpha-cutout octahedral impostor hit real texture pixels (non-uniform RGB!)
    imp = lods["impostor"]
    imp_img = bpy.data.images.get(imp["images"]["ALBEDO"]) if imp else None
    check("textured_octahedral_impostor", imp is not None and imp["hits"] > 100 and imp_img is not None, imp)
    imp_px = np.empty(imp_img.size[0] * imp_img.size[1] * 4, dtype=np.float32)
    imp_img.pixels.foreach_get(imp_px)
    imp_px = imp_px.reshape((imp_img.size[1], imp_img.size[0], 4))
    fg_rgb = imp_px[imp_px[:, :, 3] > 0.5][:, :3]
    check("impostor_has_textured_color_variance", len(fg_rgb) > 50 and float(fg_rgb.std()) > 0.02, f"std={float(fg_rgb.std()):.4f}")

    # Verify Foliage Palette handoff (group=TREES) and My Foliage Library persistence.
    fol_sys = bpy.data.objects.get(grow["details"]["foliage_system"])
    pal = foliage_system.read_palette(fol_sys) if fol_sys else []
    check("palette_and_library_handoff", (
        bool(pal) and pal[0]["group"] == "TREES"
        and bool(grow["details"]["asset_path"])
        and Path(grow["details"]["asset_path"]).is_file()
        and bool(foliage_library.list_library_plants())
    ), f"group={pal[0]['group'] if pal else None} path={grow['details']['asset_path']}")

    # 3. EDIT_PLANT geometry-only fast path (must reuse textures!)
    old_mats = list(oak.data.materials)
    edit_geom = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {
            "kind": "treegen_studio",
            "parameters": {
                "operation": "EDIT_PLANT",
                "target_object": "HeroOak",
                "height": 13.0,
                "droop": 0.35,
            },
        },
    )
    check("edit_geometry_reuses_textures", (
        edit_geom["ok"]
        and edit_geom["details"]["reused_textures"] is True
        and list(oak.data.materials) == old_mats
        and edit_geom["details"]["height_m"] > grow["details"]["height_m"]
    ), edit_geom["details"])

    # 4. EDIT_PLANT material-affecting change (must re-paint autumn + stylized shader + no orphan image leak!)
    imgs_before_repaint = len(bpy.data.images)
    edit_mat = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {
            "kind": "treegen_studio",
            "parameters": {
                "operation": "EDIT_PLANT",
                "target_object": "HeroOak",
                "autumn": 0.9,
                "shader_mode": "STYLIZED",
            },
        },
    )
    stylized_bsdf = next(n for n in oak.data.materials[1].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    check("edit_material_repaints_textures", (
        edit_mat["ok"]
        and edit_mat["details"]["reused_textures"] is False
        and edit_mat["details"]["shader_mode"] == "STYLIZED"
        and not stylized_bsdf.inputs["Roughness"].is_linked
        and abs(float(stylized_bsdf.inputs["Roughness"].default_value) - 0.85) < 1e-3
        and len(bpy.data.images) <= imgs_before_repaint + 4
    ), f"{edit_mat['details']} imgs {imgs_before_repaint}->{len(bpy.data.images)}")

    # Verify UI recipe sync operator reads HeroOak's edited recipe back into Botany controls.
    bpy.context.view_layer.objects.active = oak
    sync_rc = bpy.ops.angelo.treegen_sync_active()
    st_ui = bpy.context.window_manager.angelo_foliage_studio
    check("sync_active_recipe_operator", (
        sync_rc == {"FINISHED"}
        and st_ui.tg_species == "English Oak"
        and abs(float(st_ui.tg_autumn) - 0.9) < 1e-3
        and st_ui.tg_shader_mode == "STYLIZED"
    ), f"species={st_ui.tg_species} autumn={st_ui.tg_autumn} mode={st_ui.tg_shader_mode}")

    # 5. GROW_GROUND (with soil wetness) & GENERATE_WATER (subdivided for displacement + foam roughness)
    gnd = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {"kind": "treegen_studio", "parameters": {"operation": "GROW_GROUND", "ground_preset": "meadow", "turf_quality": "LIGHT", "soil_wetness": 0.6, "resolution": 128}},
    )
    soil_ob = bpy.data.objects.get(gnd["details"]["soil_object"]) if gnd["ok"] else None
    wet_val_node = next((n for n in soil_ob.data.materials[0].node_tree.nodes if n.type == "VALUE" and n.label == "Soil Wetness"), None) if soil_ob else None
    check("grow_ground_turf_and_soil", (
        gnd["ok"]
        and bool(gnd["details"]["turf_object"])
        and soil_ob is not None
        and wet_val_node is not None
        and abs(float(wet_val_node.outputs[0].default_value) - 0.6) < 1e-3
    ), gnd["details"])

    wat = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {"kind": "treegen_studio", "parameters": {"operation": "GENERATE_WATER", "water_metres": 16.0, "water_wind": 9.0, "water_subdivisions": 32, "resolution": 128}},
    )
    wat_ob = bpy.data.objects.get(wat["details"]["object"]) if wat["ok"] else None
    check("generate_ocean_water", (
        wat["ok"]
        and abs(wat["details"]["ior"] - 1.333) < 0.02
        and wat_ob is not None
        and len(wat_ob.data.polygons) == 32 * 32
    ), wat["details"])

    # 6. IMPORT_TREEGEN (.treegen JSON recipe import)
    rec_file = OUT / "birch.treegen"
    rec_file.write_text(json.dumps({"species": "Silver Birch", "height": 8.0, "habit": "windswept", "resolution": 128}), encoding="utf-8")
    imp_res = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {"kind": "treegen_studio", "parameters": {"operation": "IMPORT_TREEGEN", "recipe_path": str(rec_file), "object_name": "ImportedBirch"}},
    )
    check("import_treegen_recipe", imp_res["ok"] and bpy.data.objects.get("ImportedBirch") is not None, imp_res["details"])

    # 7. Terrain Biome Scatter uses real native TreeGen species with BOTH wood and leaf materials assigned
    bs = terrain_biome_scatter.attach_biome_scatter_geonodes(terrain, bpy.context.scene, density=0.1, seed=9)
    biome_tree = bpy.data.objects.get("Angelo_Biome_Tree")
    bt_mi = np.empty(len(biome_tree.data.polygons), dtype=np.int32) if biome_tree else np.zeros(0, dtype=np.int32)
    if biome_tree is not None:
        biome_tree.data.polygons.foreach_get("material_index", bt_mi)
    check("biome_scatter_uses_native_treegen", (
        bs["modifier"] == "Angelo_Biome_Scatter"
        and biome_tree is not None
        and len(biome_tree.data.materials) >= 2
        and int((bt_mi == 0).sum()) > 100
        and int((bt_mi == 1).sum()) > 100
    ), f"wood={int((bt_mi == 0).sum())} leaf={int((bt_mi == 1).sum())}")

    # 8. ProcThreeTree v2.25.0 3-part pollarded tree (wood + leaves + cut wood rings) & macron species lookup
    pol = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {
            "kind": "treegen_studio",
            "parameters": {
                "operation": "GROW_PLANT",
                "species": "English Oak",
                "object_name": "PollardedOak",
                "seed": 11,
                "habit": "pollarded",
                "resolution": 128,
            },
        },
    )
    pol_ob = bpy.data.objects.get("PollardedOak")
    pol_mi = np.empty(len(pol_ob.data.polygons), dtype=np.int32) if pol_ob else np.zeros(0, dtype=np.int32)
    if pol_ob is not None:
        pol_ob.data.polygons.foreach_get("material_index", pol_mi)
    check("v225_three_part_pollarded_cut_wood", (
        pol["ok"]
        and pol_ob is not None
        and len(pol_ob.data.materials) == 3
        and int((pol_mi == 0).sum()) > 0
        and int((pol_mi == 1).sum()) > 0
        and int((pol_mi == 2).sum()) > 0
    ), f"mats={len(pol_ob.data.materials) if pol_ob else 0} counts={[int((pol_mi == i).sum()) for i in range(3)]}")

    nz_res = action_v400_registry.dispatch_v400_live(
        bpy.context,
        {
            "kind": "treegen_studio",
            "parameters": {
                "operation": "GROW_PLANT",
                "species": "Kakabeak",
                "object_name": "NZKakabeak",
                "seed": 5,
                "resolution": 128,
            },
        },
    )
    check("v225_nz_macron_species_grow", (
        nz_res["ok"]
        and nz_res["details"]["species"] == "Kākābeak"
        and nz_res["details"]["tris"] > 0
    ), nz_res.get("details"))

    # 9. Portable glTF 2.0 (.glb) export read-back: verify 2 primitives, 2 materials, alphaMode=MASK & ORM
    birch = bpy.data.objects["ImportedBirch"]
    bpy.ops.object.select_all(action="DESELECT")
    birch.select_set(True)
    bpy.context.view_layer.objects.active = birch
    glb_path = OUT / "birch_export.glb"
    bpy.ops.export_scene.gltf(filepath=str(glb_path), export_format="GLB", use_selection=True)
    raw_glb = glb_path.read_bytes()
    gltf_json = json.loads(raw_glb[20: 20 + struct.unpack("<I", raw_glb[12:16])[0]].decode("utf-8"))
    gltf_mats = gltf_json.get("materials") or []
    gltf_prims = (gltf_json.get("meshes") or [{}])[0].get("primitives") or []
    leaf_gltf = next((m for m in gltf_mats if "LeafMat" in m.get("name", "")), None)
    check("gltf_glb_export_non_empty", (
        glb_path.is_file()
        and len(raw_glb) > 10000
        and len(gltf_prims) == 2
        and len(gltf_mats) == 2
        and leaf_gltf is not None
        and leaf_gltf.get("alphaMode") == "MASK"
        and leaf_gltf.get("doubleSided") is True
        and "baseColorTexture" in (leaf_gltf.get("pbrMetallicRoughness") or {})
        and "metallicRoughnessTexture" in (leaf_gltf.get("pbrMetallicRoughness") or {})
        and "normalTexture" in leaf_gltf
        and "occlusionTexture" in leaf_gltf
        and "COLOR_0" in (gltf_prims[0].get("attributes") or {})
        and "COLOR_1" in (gltf_prims[0].get("attributes") or {})
    ), f"prims={len(gltf_prims)} mats={[m.get('name') for m in gltf_mats]} leaf={leaf_gltf}")

    REPORT["success"] = True
    (OUT / "treegen-report.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    print("ANGELO_TREEGEN PASS:", len(REPORT["checks"]))


if __name__ == "__main__":
    main()
