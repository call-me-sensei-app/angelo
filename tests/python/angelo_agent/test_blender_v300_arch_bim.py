# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Angelo v3.0.0 Architect & OpenBIM Pack (BIM, IFC 4.3, NOAA Sun/Lux, 2D Vector/BOM, GIS/IES)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import shutil
import tempfile
import traceback

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v300-arch-bim-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    win = bpy.context.window_manager.windows[0]
    arch_out = OUT / "arch_exports"
    if arch_out.exists():
        shutil.rmtree(arch_out)
    ifc_path = arch_out / "pavilion.ifc"
    gj_path = OUT / "site_sample.geojson"
    gj_path.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"height": 18.0},
            "geometry": {"type": "Polygon", "coordinates": [[
                [139.6500, 35.6760], [139.6502, 35.6760], [139.6502, 35.6762], [139.6500, 35.6762], [139.6500, 35.6760]
            ]]},
        }],
    }), encoding="utf-8")

    def run_scene_ops(mode, ops, extra_w=()):
        hs, rs = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
        ws = [{"handle": hs, "revision": rs}] + list(extra_w)
        full = [dict(o, target=hs) if "target" not in o else o for o in ops]
        return _run_program(win, {"mode": mode, "write_set": ws, "operations": full})

    # 1. Parametric BIM build: Wall + Slab + Roof + Curtain Wall + Blondel Code-Checked L-Stair
    build_ops = [
        {"kind": "arch_bim_build", "parameters": {
            "element_type": "WALL", "element_name": "SouthWall",
            "start_xy": [0.0, 0.0], "end_xy": [6.0, 0.0], "height_m": 3.2, "thickness_m": 0.24,
        }},
        {"kind": "arch_bim_build", "parameters": {
            "element_type": "SLAB", "element_name": "GroundSlab",
            "start_xy": [0.0, 0.0], "width_m": 6.0, "depth_m": 5.0, "thickness_m": 0.25,
        }},
        {"kind": "arch_bim_build", "parameters": {
            "element_type": "ROOF_GABLE", "element_name": "MainRoof",
            "start_xy": [0.0, 0.0], "width_m": 6.0, "depth_m": 5.0, "height_m": 3.2, "roof_pitch_deg": 28.0,
        }},
        {"kind": "arch_bim_build", "parameters": {
            "element_type": "CURTAIN_WALL", "element_name": "NorthGlass",
            "start_xy": [0.0, 5.0], "end_xy": [6.0, 5.0], "height_m": 3.2, "mullion_cols": 4, "mullion_rows": 2,
        }},
        {"kind": "arch_bim_build", "parameters": {
            "element_type": "STAIR_L_SHAPE", "element_name": "MainStair",
            "start_xy": [1.0, 1.0], "height_m": 3.15, "width_m": 1.2, "stair_riser_m": 0.175, "stair_tread_m": 0.28,
        }},
    ]
    prev = run_scene_ops("PREVIEW", build_ops)
    assert prev.get("status") == "preview", prev
    assert "SouthWall" not in bpy.data.objects

    bpy.ops.ed.undo_push(message="arch_bim_build")
    app = run_scene_ops("APPLY", build_ops)
    assert app.get("status") == "committed", app
    for nm in ("SouthWall", "GroundSlab", "MainRoof", "NorthGlass", "MainStair"):
        assert bpy.data.objects.get(nm) is not None, nm

    # 2. Auto-cutout Window in SouthWall + NOAA Sun + Daylight Lux Heatmap + 2D Vector SVG/DXF/PDF + BOM + IFC Export + GIS + Luminaire
    wall_o = bpy.data.objects["SouthWall"]
    slab_o = bpy.data.objects["GroundSlab"]
    scene_queries.invalidate()
    hw, rw = scene_queries.object_handle(wall_o), scene_queries.object_revision(win, wall_o)
    hsl, rsl = scene_queries.object_handle(slab_o), scene_queries.object_revision(win, slab_o)

    phase2_ops = [
        {"kind": "arch_bim_build", "parameters": {
            "element_type": "OPENING_WINDOW", "element_name": "SouthWindow",
            "host_wall": hw, "opening_width_m": 1.8, "opening_height_m": 1.4, "sill_height_m": 0.9, "opening_offset_m": 1.5,
        }},
        {"kind": "arch_sun_study", "parameters": {
            "operation": "SET_SOLAR_SKY", "latitude_deg": 35.6762, "longitude_deg": 139.6503,
            "utc_offset_h": 9.0, "year": 2026, "month": 6, "day": 21, "hour_local": 12.0,
        }},
        {"kind": "arch_sun_study", "parameters": {
            "operation": "DAYLIGHT_HEATMAP", "latitude_deg": 35.6762, "longitude_deg": 139.6503,
            "utc_offset_h": 9.0, "year": 2026, "month": 6, "day": 21, "probe_object": hsl, "sample_steps": 6,
        }},
        {"kind": "arch_2d_drawing", "parameters": {
            "operation": "EXPORT_2D_VECTOR", "view_type": "FLOOR_PLAN", "cut_height_m": 1.2,
            "scale_denom": 100, "export_format": "ALL", "output_dir": str(arch_out), "drawing_title": "A101_PLAN",
        }},
        {"kind": "arch_2d_drawing", "parameters": {
            "operation": "BOM_QUANTITY_TAKEOFF", "output_dir": str(arch_out), "drawing_title": "A101_PLAN",
        }},
        {"kind": "arch_2d_drawing", "parameters": {
            "operation": "SECTION_CUT_POCHE", "cut_height_m": 1.5,
        }},
        {"kind": "arch_ifc_io", "parameters": {
            "operation": "EXPORT_IFC", "filepath": str(ifc_path), "project_name": "Tokyo_Pavilion",
            "site_lat_deg": 35.6762, "site_lon_deg": 139.6503, "crs_epsg": "EPSG:4326",
        }},
        {"kind": "arch_site_context", "parameters": {
            "operation": "IMPORT_GEOJSON_SITE", "geojson_path": str(gj_path),
        }},
        {"kind": "arch_site_context", "parameters": {
            "operation": "INSTALL_PHOTOMETRIC_LIGHT", "light_name": "GalleryDownlight",
            "light_pos": [3.0, 2.5, 2.9], "kelvin": 3000.0, "lumens": 1800.0, "ies_preset": "DOWNLIGHT_WIDE",
        }},
    ]

    # Strict PREVIEW check: zero files written to arch_out!
    p2_prev = run_scene_ops("PREVIEW", phase2_ops, extra_w=[{"handle": hw, "revision": rw}, {"handle": hsl, "revision": rsl}])
    assert p2_prev.get("status") == "preview", p2_prev
    assert not arch_out.exists(), "PREVIEW wrote arch files to disk!"

    bpy.ops.ed.undo_push(message="arch_phase2")
    p2_app = run_scene_ops("APPLY", phase2_ops, extra_w=[{"handle": hw, "revision": rw}, {"handle": hsl, "revision": rsl}])
    assert p2_app.get("status") == "committed", p2_app

    assert bpy.data.objects.get("SouthWindow") is not None
    win_o = bpy.data.objects["SouthWindow"]
    cutter_o = bpy.data.objects.get("SouthWindow_Cutter")
    assert cutter_o is not None and cutter_o.parent == win_o, "Opening cutter must be parented to its opening"
    assert len(win_o.data.materials) == 3, f"Expected Frame/Glazing/Hardware material slots, got {len(win_o.data.materials)}"
    bpy.context.view_layer.update()
    before_cx = cutter_o.matrix_world.translation.x
    win_o.location.x += 1.0
    bpy.context.view_layer.update()
    after_cx = cutter_o.matrix_world.translation.x
    assert abs((after_cx - before_cx) - 1.0) < 1e-4, f"Cutter did not follow opening live: {before_cx} -> {after_cx}"
    win_o.location.x -= 1.0
    bpy.context.view_layer.update()
    assert any(m.type == "BOOLEAN" for m in bpy.data.objects["SouthWall"].modifiers)
    assert bpy.data.objects.get("Angelo_Heliodon_Sun") is not None
    assert "Angelo_DaylightLux" in bpy.data.objects["GroundSlab"].data.color_attributes
    assert (arch_out / "A101_PLAN.svg").is_file() and "<svg" in (arch_out / "A101_PLAN.svg").read_text(encoding="utf-8")
    assert (arch_out / "A101_PLAN.dxf").is_file() and "ENTITIES" in (arch_out / "A101_PLAN.dxf").read_text(encoding="utf-8")
    assert (arch_out / "A101_PLAN.pdf").is_file() and (arch_out / "A101_PLAN.pdf").read_bytes().startswith(b"%PDF-1.4")
    assert (arch_out / "A101_PLAN_BOM.csv").is_file() and "IFCWALL" in (arch_out / "A101_PLAN_BOM.csv").read_text(encoding="utf-8")
    assert ifc_path.is_file() and "IFC4X3_ADD2" in ifc_path.read_text(encoding="utf-8")
    assert bpy.data.objects.get("Angelo_SectionCutter") is not None
    assert bpy.data.objects.get("Angelo_SiteContext") is not None
    assert bpy.data.objects.get("GalleryDownlight") is not None and bpy.data.objects["GalleryDownlight"].type == "LIGHT"

    # 3. Round-trip IFC Inspect + Import into a fresh scene!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    win = bpy.context.window_manager.windows[0]
    bpy.ops.ed.undo_push(message="before_ifc_import")
    rt = run_scene_ops("APPLY", [
        {"kind": "arch_ifc_io", "parameters": {"operation": "INSPECT_IFC", "filepath": str(ifc_path)}},
        {"kind": "arch_ifc_io", "parameters": {"operation": "IMPORT_IFC", "filepath": str(ifc_path)}},
    ])
    assert rt.get("status") == "committed", rt
    insp = rt["operation_results"][0]
    assert insp["element_count"] >= 5 and insp["crs"] == "EPSG:4326", insp
    assert any(o.get("angelo_ifc_class") == "IFCWALL" for o in scene.objects)
    assert any(o.get("angelo_ifc_class") == "IFCSTAIR" for o in scene.objects)

    bpy.ops.ed.undo()
    assert len(bpy.context.scene.objects) == 0
    print("ANGELO_ARCH_BIM_TEST_OK")


if __name__ == "__main__":
    try:
        _run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
