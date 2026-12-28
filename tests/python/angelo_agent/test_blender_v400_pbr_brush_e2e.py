# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 E2E suite for Angelo v4.0.0 Painterly Brush Engine, .abr Import, Undo, Modifiers & UDIMs."""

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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pbr-brush-e2e"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "pbr-brush-e2e.json"

from angelo_agent import pbr_brush_tool, pbr_paint_ops, pbr_udim_stream, scene_queries, ui  # noqa: E402
from angelo_agent.studios.pbr_paint_v2 import brush_library  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402
from test_native_v400_pbr_brush_studio import _make_v62_abr  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
    hero = bpy.context.active_object
    hero.name = "PainterHero"
    bpy.ops.ed.undo_push(message="init")

    # 1. Typed IMPORT_BRUSHES (PREVIEW dry-run leaves scene clean; APPLY imports & persists!) + LIST_BRUSHES
    abr_path = OUT / "chalk_pack.abr"
    abr_path.write_bytes(_make_v62_abr("12345678-aaaa-bbbb-cccc-1234567890ab", 24, 24, version=6, subversion=2))
    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h0 = scene_queries.object_handle(hero)
    r0 = scene_queries.object_revision(window, hero)
    prev_imp = _run_program(window, {
        "mode": "PREVIEW", "write_set": [{"handle": h0, "revision": r0}],
        "operations": [{"kind": "pbr_paint_layer", "target": h0,
                        "parameters": {"operation": "IMPORT_BRUSHES", "filepath": str(abr_path)}}],
    })
    assert prev_imp.get("status") == "preview", prev_imp
    assert len(brush_library.load_scene_brush_library(scene)["presets"]) == 0, "PREVIEW IMPORT_BRUSHES mutated scene!"

    ip = bpy.context.tool_settings.image_paint
    active_before = ip.brush.name if getattr(ip, "brush", None) is not None else None
    rep = brush_library.import_brushes_from_path(abr_path, scene, sync_blender_brushes=True, sync_modes=("TEXTURE_PAINT", "SCULPT"))
    assert len(rep["imported_tips"]) == 1 and len(rep["imported_presets"]) == 1 and len(rep["blender_brushes"]) == 2, rep
    if active_before is not None:
        assert ip.brush.name == active_before, "Import mutated active Blender brush!"
    imported_tip_id, imported_preset_id = rep["imported_tips"][0], rep["imported_presets"][0]

    # 2. Staged PREVIEW -> verify untouched live stack AND zero UDIM cache leak! -> APPLY painterly 3D stroke
    #    with omitted resolution on stroke op (must keep INIT_STACK's 128px, never reset to 256!)
    scene_queries.invalidate()
    h_obj, r_obj = scene_queries.object_handle(hero), scene_queries.object_revision(window, hero)
    w_obj = [{"handle": h_obj, "revision": r_obj}]
    ops = [
        {"kind": "pbr_paint_layer", "target": h_obj,
         "parameters": {"operation": "INIT_STACK", "resolution": 128, "base_color": [0.9, 0.9, 0.88, 1.0]}},
        {"kind": "pbr_paint_layer", "target": h_obj,
         "parameters": {
             "operation": "PAINT_3D_STROKE", "layer_name": "PainterlyWash",
             "brush_preset": imported_preset_id,
             "brush": {
                 "tip": {"id": imported_tip_id, "spacing": 0.2},
                 "wet_edges": {"width": 0.16, "strength": 0.65, "darken": 0.3, "ridge": 0.08},
                 "color": {"fg_bg": {"jitter": 0.8}, "background": [0.1, 0.45, 0.55, 1.0], "roughness": 0.25},
             },
             "base_color": [0.92, 0.25, 0.12, 1.0],
             "brush_radius": 0.20, "radius_space": "SCENE", "mirror_x": True, "seed": 777,
             "stroke_points_3d": [[0.60, 0.0, 1.0], [0.60, 0.45, 1.0]],
             "stroke_pressures": [0.7, 1.0],
         }},
    ]
    pbr_udim_stream._GLOBAL_UDIM_CACHE.clear()
    prev = _run_program(window, {"mode": "PREVIEW", "write_set": w_obj, "operations": ops})
    assert prev.get("status") == "preview", prev
    assert len(pbr_paint_ops.load_pbr_stack(hero)["layers"]) == 0, "PREVIEW mutated live stack"
    assert pbr_udim_stream._GLOBAL_UDIM_CACHE.ram_bytes == 0, "PREVIEW leaked into live _GLOBAL_UDIM_CACHE!"

    bpy.ops.ed.undo_push(message="before_painterly")
    app = _run_program(window, {"mode": "APPLY", "write_set": w_obj, "operations": ops})
    assert app.get("status") == "committed", app
    hero = bpy.data.objects["PainterHero"]
    stack = pbr_paint_ops.load_pbr_stack(hero)
    assert stack["resolution"] == 128, f"Omitted resolution mutated stack resolution to {stack['resolution']}"
    paint_lay = next(l for l in stack["layers"] if l["name"] == "PainterlyWash")
    paint_img = bpy.data.images.get(paint_lay["paint_image"])
    px = np.empty(len(paint_img.pixels), dtype=np.float32)
    paint_img.pixels.foreach_get(px)
    rgba = px.reshape((128, 128, 4))
    assert float(np.max(rgba[..., 3])) > 0.25 and np.all(np.isfinite(rgba))

    # 3. ERASE_STROKE & channels="COLOR" isolation on live mesh
    scene_queries.invalidate()
    h_er, r_er = scene_queries.object_handle(hero), scene_queries.object_revision(window, hero)
    rmh_before = pbr_paint_ops.load_image_hw4(paint_lay["paint_rmh_image"], 128, 128).copy()
    er_app = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h_er, "revision": r_er}],
        "operations": [{"kind": "pbr_paint_layer", "target": h_er,
                        "parameters": {"operation": "ERASE_STROKE", "layer_name": "PainterlyWash",
                                       "brush_radius": 0.25, "radius_space": "SCENE",
                                       "stroke_points_3d": [[0.60, 0.22, 1.0]]}}],
    })
    assert er_app.get("status") == "committed", er_app
    rmh_after_er = pbr_paint_ops.load_image_hw4(paint_lay["paint_rmh_image"], 128, 128)
    np.testing.assert_allclose(rmh_after_er, rmh_before, atol=1e-5)

    # 4. Real Undo + next-stroke stale-cache regression test
    bpy.ops.ed.undo()
    bpy.ops.ed.undo()
    reverted = pbr_paint_ops.load_pbr_stack(bpy.data.objects["PainterHero"])
    assert len(reverted["layers"]) == 0, f"Undo did not clear layers: {reverted}"
    assert pbr_udim_stream._GLOBAL_UDIM_CACHE.ram_bytes == 0

    hero = bpy.data.objects["PainterHero"]
    scene_queries.invalidate()
    h2, r2 = scene_queries.object_handle(hero), scene_queries.object_revision(window, hero)
    app2 = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h2, "revision": r2}],
        "operations": [{
            "kind": "pbr_paint_layer", "target": h2,
            "parameters": {
                "operation": "PAINT_STROKE", "layer_name": "PainterlyWash", "resolution": 128,
                "uv_points": [[0.25, 0.25], [0.45, 0.25]], "brush_radius": 0.06,
                "base_color": [0.05, 0.15, 0.95, 1.0],
            },
        }],
    })
    assert app2.get("status") == "committed", app2
    hero = bpy.data.objects["PainterHero"]
    st2 = pbr_paint_ops.load_pbr_stack(hero)
    rgba2 = pbr_paint_ops.load_image_hw4(st2["layers"][-1]["paint_image"], 128, 128)
    painted = rgba2[rgba2[..., 3] > 0.1]
    assert painted.shape[0] > 0 and float(np.max(painted[:, 0])) < 0.25

    # 5. Evaluated Subdivision modifier surface painting parity
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(-4.0, 0.0, 0.0))
    sub_obj = bpy.context.active_object
    sub_obj.name = "SubdivSphere"
    mod = sub_obj.modifiers.new("Subsurf", "SUBSURF")
    mod.levels = mod.render_levels = 2
    sub_lay = {"name": "SubPaint", "layer_type": "PAINT", "blend_mode": "MIX", "opacity": 1.0, "visible": True}
    sub_res = pbr_brush_tool.paint_painterly_stroke(
        sub_obj, sub_lay, 128,
        points_3d=[(-4.0, 0.0, 0.85), (-3.8, 0.0, 0.85)],
        brush_radius=0.18, radius_space="SCENE", base_color=(0.9, 0.8, 0.1, 1.0), scene=scene,
    )
    assert sub_res["dabs"] > 0 and sub_res["dirty_tiles"] > 0, sub_res
    assert sub_res["brush_backend"] == "CPU", sub_res

    # 6. UDIM 1002 multi-tile preservation AND live shader wiring (including NORMAL.1002!)
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(4.0, 0.0, 0.0))
    udim_obj = bpy.context.active_object
    udim_obj.name = "UdimPlane"
    for loop in udim_obj.data.uv_layers.active.data:
        loop.uv.x += 1.0
    u_stack = pbr_paint_ops.load_pbr_stack(udim_obj)
    u_stack["resolution"] = 128
    u_lay = {"name": "Tile1002Paint", "layer_type": "PAINT", "blend_mode": "MIX", "opacity": 1.0, "visible": True}
    u_stack["layers"].append(u_lay)
    udim_res = pbr_brush_tool.paint_painterly_stroke(
        udim_obj, u_lay, 128, uv_point=(1.5, 0.5), brush_radius=0.12,
        base_color=(0.1, 0.85, 0.35, 1.0), scene=scene,
    )
    pbr_paint_ops.save_pbr_stack(udim_obj, u_stack)
    comp_u = pbr_paint_ops.compile_pbr_stack(udim_obj)
    assert 1002 in udim_res["touched_udims"] and "1002" in comp_u["extra_udims"], (udim_res, comp_u)
    assert bpy.data.images.get("UdimPlane_PBR_Normal.1002") is not None
    mat_u = bpy.data.materials[comp_u["material"]]
    tex_labels = {n.label for n in mat_u.node_tree.nodes if n.type == "TEX_IMAGE"}
    assert "UDIM 1002" in tex_labels, f"UDIM 1002 not wired into Principled BSDF shader: {tex_labels}"

    return {
        "imported_tips": len(rep["imported_tips"]),
        "imported_presets": len(rep["imported_presets"]),
        "preview_cache_isolated": True,
        "resolution_preserved": stack["resolution"] == 128,
        "erase_rmh_untouched": True,
        "subdiv_evaluated_paint_tiles": sub_res["dirty_tiles"],
        "udim_1002_shader_wired": True,
        "brush_backend": udim_res["brush_backend"],
        "resolve_backend": udim_res["resolve_backend"],
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_PBR_BRUSH_E2E_OK")
    except Exception as exc:
        err = {"success": False, "error": str(exc), "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(err, indent=2), encoding="utf-8")
        print(json.dumps(err, indent=2), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
