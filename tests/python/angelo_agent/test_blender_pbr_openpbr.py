# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Track L1 (3D PBR Paint Stack) & Track L2 (OpenPBR, MaterialX .mtlx, POM, Swatches)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pbr-openpbr-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "pbr-openpbr.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
import angelo_agent.openpbr_ops as openpbr_ops  # noqa: E402
import angelo_agent.pbr_paint_ops as pbr_paint_ops  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _setup_mesh_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=1.5, location=(0.0, 0.0, 0.75))
    hero = bpy.context.active_object
    hero.name = "HeroChestplate"
    bpy.ops.ed.undo_push(message="init")
    return scene, hero


def _run_suite():
    scene, hero = _setup_mesh_scene()
    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_obj = scene_queries.object_handle(hero)
    r_obj = scene_queries.object_revision(window, hero)
    w_obj = [{"handle": h_obj, "revision": r_obj}]

    # 1. L1 Staged PREVIEW -> verify untouched live scene -> APPLY -> verify maps/layers -> Undo
    l1_ops = [
        {"kind": "pbr_paint_layer", "target": h_obj,
         "parameters": {"operation": "BAKE_SUPPORT_MAPS", "resolution": 128}},
        {"kind": "pbr_paint_layer", "target": h_obj,
         "parameters": {"operation": "APPLY_SMART_MATERIAL", "smart_preset": "WORN_STEEL", "resolution": 128}},
        {"kind": "pbr_paint_layer", "target": h_obj,
         "parameters": {"operation": "PAINT_STROKE", "layer_name": "Emblem",
                        "uv_point": [0.5, 0.5], "brush_radius": 0.16,
                        "base_color": [0.95, 0.2, 0.15, 1.0], "resolution": 128}},
    ]
    prev_res = _run_program(window, {"mode": "PREVIEW", "write_set": w_obj, "operations": l1_ops})
    assert prev_res.get("status") == "preview", f"Expected preview: {prev_res}"
    assert len(pbr_paint_ops.load_pbr_stack(hero)["layers"]) == 0, "Preview must not mutate live object"

    bpy.ops.ed.undo_push(message="before_pbr")
    app_res = _run_program(window, {"mode": "APPLY", "write_set": w_obj, "operations": l1_ops})
    assert app_res.get("status") == "committed", f"Expected committed: {app_res}"
    hero = bpy.data.objects["HeroChestplate"]
    stack = pbr_paint_ops.load_pbr_stack(hero)
    assert len(stack["layers"]) >= 3, f"Expected >= 3 layers, got {len(stack['layers'])}"
    for key in ("CURVATURE", "AO", "THICKNESS", "WORLD_UP", "MATERIAL_ID"):
        img = bpy.data.images.get(stack["support_maps"][key])
        assert img is not None and img.size[0] == 128, f"Missing baked map {key}"

    mat = hero.active_material
    assert mat is not None and "Base Color" in mat.node_tree.nodes.get("Principled BSDF").inputs
    bc_img = bpy.data.images.get(stack["layers"][0].get("name", "")) or bpy.data.images.get(
        f"{hero.name[:24]}_PBR_BaseColor") or next(
        n.image for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.label == "Base Color"
    )
    pix = np.empty(len(bc_img.pixels), dtype=np.float32)
    bc_img.pixels.foreach_get(pix)
    rgb = pix.reshape((-1, 4))[..., :3]
    assert float(np.std(rgb)) > 0.02, f"Expected non-uniform smart+paint composite, got std={np.std(rgb)}"

    bpy.ops.ed.undo()
    reverted_stack = pbr_paint_ops.load_pbr_stack(bpy.data.objects["HeroChestplate"])
    assert len(reverted_stack["layers"]) == 0, f"Undo should clear layers, got {len(reverted_stack['layers'])}"

    # 2. L2 OpenPBR Surface + Studio Swatch PNG + MaterialX .mtlx export/import + POM Node Group
    hero = bpy.data.objects["HeroChestplate"]
    scene_queries.invalidate()
    h_obj = scene_queries.object_handle(hero)
    r_obj = scene_queries.object_revision(window, hero)
    scn_h = scene_settings.scene_handle(scene)
    scn_r = scene_settings.settings_revision(scene)
    w_both = [{"handle": h_obj, "revision": r_obj}, {"handle": scn_h, "revision": scn_r}]

    mtlx_path = OUT / "soap_iridescent.mtlx"
    swatch_path = OUT / "soap_swatch.png"
    res2 = _run_program(window, {
        "mode": "APPLY",
        "write_set": w_both,
        "operations": [
            {"kind": "openpbr_material", "target": h_obj,
             "parameters": {"operation": "APPLY_PRESET", "preset": "SOAP_FILM_IRIDESCENT",
                            "material_name": "SoapOpenPBR", "render_swatch": True,
                            "swatch_path": str(swatch_path), "swatch_size": 96}},
            {"kind": "parallax_occlusion_map", "target": h_obj,
             "parameters": {"operation": "INSTALL_POM", "material_name": "SoapOpenPBR",
                            "depth_scale": 0.06, "steps": 8, "self_shadow": True}},
            {"kind": "materialx_io", "target": scn_h,
             "parameters": {"operation": "EXPORT_MTLX", "material_name": "SoapOpenPBR",
                            "filepath": str(mtlx_path)}},
        ],
    })
    assert res2.get("status") == "committed", res2
    assert mtlx_path.is_file() and mtlx_path.stat().st_size > 200
    assert swatch_path.is_file() and swatch_path.stat().st_size > 500
    sw_img = bpy.data.images.load(str(swatch_path), check_existing=False)
    try:
        assert tuple(sw_img.size) == (96, 96)
    finally:
        bpy.data.images.remove(sw_img)

    mat2 = bpy.data.materials["SoapOpenPBR"]
    bsdf = mat2.node_tree.nodes.get("Principled BSDF")
    assert bsdf.inputs["Thin Film Thickness"].default_value > 400.0
    assert mat2.node_tree.nodes.get("Angelo_POM") is not None
    assert mat2.node_tree.nodes.get("Angelo_POM_Bump") is not None

    # Round-trip re-import under new material name onto a clean target object and verify optical fidelity
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.2, 0.0, 0.5))
    re_obj = bpy.context.active_object
    re_obj.name = "ReimportMesh"
    scene_queries.invalidate()
    h_re = scene_queries.object_handle(re_obj)
    r_re = scene_queries.object_revision(window, re_obj)
    scn_h2 = scene_settings.scene_handle(scene)
    scn_r2 = scene_settings.settings_revision(scene)
    res3 = _run_program(window, {
        "mode": "APPLY",
        "write_set": [{"handle": h_re, "revision": r_re}, {"handle": scn_h2, "revision": scn_r2}],
        "operations": [
            {"kind": "materialx_io", "target": scn_h2,
             "parameters": {"operation": "IMPORT_MTLX", "filepath": str(mtlx_path),
                            "material_name": "ReimportedSoap", "target_object": h_re}},
        ],
    })
    assert res3.get("status") == "committed", res3
    assert bpy.data.objects["ReimportMesh"].active_material == bpy.data.materials["ReimportedSoap"]
    reimp = bpy.data.materials["ReimportedSoap"]
    re_bsdf = reimp.node_tree.nodes.get("Principled BSDF")
    assert abs(re_bsdf.inputs["Thin Film Thickness"].default_value - 420.0) < 0.1
    assert abs(re_bsdf.inputs["Transmission Weight"].default_value - 0.92) < 0.01

    # 3. Verify live PbrPaintCard + OpenPbrCard actions + MATERIAL_ID RGBA mask branch
    hero_live = bpy.data.objects["HeroChestplate"]
    bpy.context.view_layer.objects.active = hero_live
    hero_live.select_set(True)
    from angelo_agent import card_scene, openpbr_ui, pbr_paint_ui
    scope = card_scene.resolve(bpy.context)
    p_src = pbr_paint_ui._PbrPaintSource(scope)
    assert p_src.apply("bake_maps", "WORN_STEEL")[0], "PbrPaintCard bake_maps failed"
    assert p_src.apply("apply_smart", "WORN_STEEL")[0], "PbrPaintCard apply_smart failed"
    st_id = pbr_paint_ops.load_pbr_stack(hero_live)
    st_id["layers"].append({
        "name": "MatIDTint", "layer_type": "FILL", "blend_mode": "MIX", "opacity": 1.0,
        "visible": True, "mask_source": "MATERIAL_ID", "mask_threshold": 0.4,
        "material_id_color": [0.88, 0.28, 0.24, 1.0],
        "base_color": [0.1, 0.9, 0.2, 1.0], "roughness": 0.4, "metallic": 0.0, "height_offset": 0.0,
    })
    pbr_paint_ops.save_pbr_stack(hero_live, st_id)
    pbr_paint_ops.compile_pbr_stack(hero_live)
    o_src = openpbr_ui._OpenPbrSource(scope)
    assert o_src.apply("apply_openpbr", "GLAZED_PORCELAIN")[0], "OpenPbrCard apply_openpbr failed"
    assert o_src.apply("install_pom", "GLAZED_PORCELAIN")[0], "OpenPbrCard install_pom failed"

    return {
        "pbr_paint_layers": len(stack["layers"]),
        "pbr_basecolor_std": round(float(np.std(rgb)), 4),
        "pbr_undo_layers": len(reverted_stack["layers"]),
        "swatch_bytes": swatch_path.stat().st_size,
        "mtlx_bytes": mtlx_path.stat().st_size,
        "reimported_thin_film_nm": round(float(re_bsdf.inputs["Thin Film Thickness"].default_value), 2),
        "pom_group_installed": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_PBR_OPENPBR_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
