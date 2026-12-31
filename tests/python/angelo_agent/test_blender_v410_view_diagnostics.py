# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3.1 E2E test for v4.1.0 Native Visual Diagnostics on ``angelo_view`` (background GPU).

Run with the compiled Angelo binary in an isolated disposable directory:
  ANGELO_DISABLE_DEFAULT_CHAT=1 ANGELO_QA_DIR=<qa> TMPDIR=<qa>/tmp HOME=<qa>/home \\
    /path/to/Angelo --background --factory-startup --disable-autoexec --python-exit-code 1 \\
    --python tests/python/angelo_agent/test_blender_v410_view_diagnostics.py
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import shutil
import tempfile
import traceback
import uuid
from pathlib import Path

import bpy
import gpu
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v410-view-diag-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import live_windows, scene_queries, view_cache  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.post_review_guide import _decode_png_bytes_rgba  # noqa: E402
from angelo_agent.references import ReferenceStore  # noqa: E402
from angelo_agent.refusal_codes import refusal_code  # noqa: E402

report = {"ok": False, "checks": {}, "measurements": {}, "artifacts": {}, "binary": bpy.app.binary_path}


def check(name, cond, detail=""):
    report["checks"][name] = bool(cond)
    if not cond:
        raise AssertionError(f"Check failed: {name}" + (f" ({detail})" if detail else ""))


def _make_material(name, rgba):
    mat = bpy.data.materials.new(name)
    if getattr(mat, "node_tree", None) is not None:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Roughness"].default_value = 0.4
    mat.diffuse_color = rgba
    return mat


def _build_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    # 1) HeroHead sphere with stylized chin elongation so every turnaround angle is distinct.
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=20, radius=0.45, location=(0.0, 0.0, 1.0))
    head = bpy.context.active_object
    head.name = "HeroHead"
    for v in head.data.vertices:
        if v.co.z < -0.1:
            v.co.x *= 0.82
            v.co.y *= 0.85
            v.co.z *= 1.18
        if v.co.y < -0.35 and abs(v.co.x) < 0.08 and abs(v.co.z) < 0.08:
            v.co.y -= 0.09  # Nose protrusion on -Y (FRONT faces -Y -> +Y)
    head.data.update()
    head.data.materials.append(_make_material("SkinMat", (0.88, 0.72, 0.64, 1.0)))

    # 2) Occluding neighbor HairLock sitting right in front of the head's upper-left brow.
    bpy.ops.mesh.primitive_cube_add(size=0.35, location=(-0.18, -0.58, 1.15))
    hair = bpy.context.active_object
    hair.name = "HairLock"
    hair.scale = (0.7, 0.35, 0.9)
    hair.data.materials.append(_make_material("HairMat", (0.14, 0.22, 0.65, 1.0)))

    # 3) Area key light + scene camera (must never be hidden by isolate=True).
    ldata = bpy.data.lights.new("KeyLight", type="AREA")
    ldata.energy = 80.0
    light = bpy.data.objects.new("KeyLight", ldata)
    light.location = (1.5, -2.0, 2.2)
    scene.collection.objects.link(light)

    cdata = bpy.data.cameras.new("SceneCam")
    cam = bpy.data.objects.new("SceneCam", cdata)
    cam.location = (0.0, -2.2, 1.0)
    cam.rotation_euler = (1.5707963, 0.0, 0.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    # Save into QA dir so bpy.data.is_dirty starts False and proves read-only safety.
    blend_path = OUT / "diag_scene.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    layer = bpy.context.view_layer
    for obj in layer.objects:
        obj.select_set(obj.name in ("HeroHead", "HairLock"))
    layer.objects.active = hair
    layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    return head, hair, light, cam


def _copy_artifact(src_path, name):
    dst = OUT / name
    shutil.copyfile(src_path, dst)
    report["artifacts"][name] = str(dst)
    return dst


def main():
    gpu.init()
    view_cache.clear()
    head, hair, light, cam = _build_scene()
    window = live_windows.first(bpy.context.window_manager)
    layer = window.view_layer
    head_handle = scene_queries.object_handle(head)
    hair_handle = scene_queries.object_handle(hair)

    obs_dir = OUT / "observations"
    obs_dir.mkdir(parents=True, exist_ok=True)
    refs = ReferenceStore(str(obs_dir), str(uuid.uuid4()))
    executor = BlenderExecutor(window)
    executor.observation_store = refs

    check("initial_clean_dirty_false", not bpy.data.is_dirty)

    # 1) 4-angle turnaround contact sheet (incl. 45-deg FRONT_RIGHT).
    sheet_res = executor.execute("angelo_view", {
        "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"],
        "shading": "MATCAP",
        "sheet": True,
        "resolution": 768,
    })
    check("sheet_success", sheet_res.get("success") is True and sheet_res.get("sheet") is True)
    check("sheet_single_image", len(sheet_res["views"]) == 1 and sheet_res["views"][0]["grid"] == [2, 2])
    check("sheet_four_tiles", len(sheet_res["views"][0]["tiles"]) == 4)
    # Eye-level turnaround tiles must share identical ortho_scale (no 30% zoom jump on 45-deg angles).
    t_scales = [round(t["camera"]["ortho_scale"], 5) for t in sheet_res["views"][0]["tiles"]]
    check("sheet_uniform_turnaround_scale", len(set(t_scales)) == 1, f"scales={t_scales}")
    sheet_png = Path(sheet_res["views"][0]["path"])
    _copy_artifact(sheet_png, "01_turnaround_sheet.png")
    sheet_rgba = _decode_png_bytes_rgba(sheet_png.read_bytes())
    check("sheet_non_uniform_pixels", int(sheet_rgba[..., :3].std()) > 5)
    check("sheet_dirty_false", not bpy.data.is_dirty)
    s1_id = sheet_res["views"][0]["view_id"]

    # 1b) Full 8-angle eye-level 360-degree turnaround contact sheet (4x2, 1024px default).
    sheet8_res = executor.execute("angelo_view", {
        "targets": [head_handle],
        "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK_RIGHT", "BACK", "BACK_LEFT", "LEFT", "FRONT_LEFT"],
        "shading": "MATCAP", "sheet": True, "isolate": True,
    })
    check("sheet8_success", sheet8_res.get("success") is True and sheet8_res["views"][0]["grid"] == [4, 2])
    check("sheet8_eight_tiles", len(sheet8_res["views"][0]["tiles"]) == 8)
    _copy_artifact(sheet8_res["views"][0]["path"], "08_turnaround_8_sheet.png")

    # 2) Pure B&W SILHOUETTE shading on HeroHead alone (2 views packed into a sheet).
    sil_res = executor.execute("angelo_view", {
        "targets": [head_handle],
        "views": ["FRONT", "FRONT_LEFT"],
        "shading": "SILHOUETTE",
        "sheet": True,
        "resolution": 512,
    })
    check("sil_success", sil_res.get("success") is True)
    sil_view = sil_res["views"][0]
    sil_tiles = sil_view["tiles"]
    check("sil_metrics_present", all(t["silhouette"]["area_px"] > 100 for t in sil_tiles))
    check("sil_bbox_and_centroid", all("bbox_px" in t["silhouette"] and "centroid_px" in t["silhouette"] for t in sil_tiles))
    _copy_artifact(sil_view["path"], "02_silhouette_sheet.png")
    sil_rgba = _decode_png_bytes_rgba(Path(sil_view["path"]).read_bytes())
    # Verify tile interior pixels are strictly 0 or 255 (pure B&W silhouette).
    sil_cam_meta = view_cache.cameras.resolve(sil_view["view_id"], epoch=sil_res["document_epoch"], scene_uid=window.scene.session_uid)
    for idx, (x0, y0, x1, y1) in enumerate(sil_cam_meta["sheet_rects"]):
        vals = set(np.unique(sil_rgba[y0:y1, x0:x1, :3]).tolist())
        check(f"sil_tile_{idx}_pure_bw", vals == {0, 255}, f"got {vals}")
    check("sil_dirty_false", not bpy.data.is_dirty)

    # 3) Read-only target isolation (HeroHead without HairLock) + state/selection/light restoration.
    non_iso = executor.execute("angelo_view", {
        "targets": [head_handle], "views": ["FRONT"], "shading": "SOLID", "resolution": 384,
    })
    iso_res = executor.execute("angelo_view", {
        "targets": [head_handle], "views": ["FRONT"], "shading": "SOLID", "resolution": 384, "isolate": True,
    })
    check("iso_success", iso_res.get("success") is True and iso_res.get("isolated") is True)
    non_iso_px = _decode_png_bytes_rgba(Path(non_iso["views"][0]["path"]).read_bytes())
    iso_px = _decode_png_bytes_rgba(Path(iso_res["views"][0]["path"]).read_bytes())
    iso_diff_px = int(np.count_nonzero(np.abs(non_iso_px[..., :3].astype(np.int16) - iso_px[..., :3].astype(np.int16)).max(axis=2) > 10))
    report["measurements"]["isolate_removed_occluder_pixels"] = iso_diff_px
    check("iso_removed_occluder_pixels", iso_diff_px > 200, f"diff={iso_diff_px}")
    check("iso_restored_hair_visible", hair.visible_get(view_layer=layer))
    check("iso_restored_light_visible", light.visible_get(view_layer=layer))
    check("iso_restored_selection", sorted(o.name for o in layer.objects if o.select_get(view_layer=layer)) == ["HairLock", "HeroHead"])
    check("iso_restored_active", layer.objects.active == hair)
    check("iso_dirty_false", not bpy.data.is_dirty)
    _copy_artifact(iso_res["views"][0]["path"], "03_isolated_head.png")

    # Excluded active object in Edit Mode must be refused cleanly.
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        refused_code = None
        try:
            err_res = executor.execute("angelo_view", {
                "targets": [head_handle], "views": ["FRONT"], "shading": "SOLID", "isolate": True,
            })
            refused_code = err_res.get("error_code") if isinstance(err_res, dict) and err_res.get("error") else None
        except RuntimeError as exc:
            refused_code = refusal_code(exc)
        check("iso_refuses_excluded_edit_mode", refused_code == "VALIDATION", f"got {refused_code}")
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    check("iso_after_refusal_hair_visible", hair.visible_get(view_layer=layer))

    # 4) Before/After diff heatmap (`against`), auto-hotspot magnification (`crop='HOTSPOT'`), and sheet-to-sheet diff.
    before_single = executor.execute("angelo_view", {
        "targets": [head_handle], "views": ["FRONT"], "shading": "MATCAP", "resolution": 384, "isolate": True,
    })
    v1_id = before_single["views"][0]["view_id"]

    # Deform a localized cheek bump on HeroHead (front-right region).
    for v in head.data.vertices:
        if 0.12 < v.co.x < 0.38 and v.co.y < -0.10 and -0.12 < v.co.z < 0.22:
            v.co.x += 0.14
            v.co.y -= 0.12
    head.data.update()
    layer.update()

    after_strip = executor.execute("angelo_view", {
        "targets": [head_handle], "views": [v1_id], "shading": "MATCAP", "resolution": 384,
        "isolate": True, "against": v1_id,
    })
    check("against_strip_success", after_strip.get("success") is True)
    sv = after_strip["views"][0]
    check("against_camera_matched", sv["against"]["camera_matched"] is True)
    check("against_detected_change", not sv["diff"]["identical"] and sv["diff"]["changed_pixels"] > 100)
    check("against_hotspots_found", len(sv.get("hotspots") or ()) >= 1)
    report["measurements"]["before_after_changed_pct"] = sv["diff"]["changed_pct"]
    report["measurements"]["top_hotspot_score"] = sv["hotspots"][0]["score"]
    _copy_artifact(sv["path"], "04_before_after_strip.png")

    # 4b) Multi-turn chaining v1 -> v2 (STRIP) -> v3 (against=v2, unchanged) + worker disk-delete survival!
    v2_id = sv["view_id"]
    refs.discard_observation(sv)  # Simulate worker_pictures.carry() deleting v2's PNG on disk.
    chain_unchanged = executor.execute("angelo_view", {
        "targets": [head_handle], "views": [v2_id], "shading": "MATCAP", "resolution": 384,
        "isolate": True, "against": v2_id,
    })
    cv = chain_unchanged["views"][0]
    check("chain_unchanged_zero_diff", cv["diff"]["identical"] is True and cv["diff"]["changed_pct"] == 0.0,
          f"got {cv['diff']}")
    check("chain_unchanged_camera_matched", cv["against"]["camera_matched"] is True)

    # 4c) SILHOUETTE against prior silhouette sheet returns directional IoU diff.
    sil_diff_res = executor.execute("angelo_view", {
        "targets": [head_handle], "views": ["FRONT", "FRONT_LEFT"], "shading": "SILHOUETTE",
        "sheet": True, "resolution": 512, "against": sil_view["view_id"],
    })
    sd_sil_tiles = sil_diff_res["views"][0]["tiles"]
    check("sil_diff_iou_present", all("silhouette_diff" in t and 0.0 < t["silhouette_diff"]["iou"] < 1.0 for t in sd_sil_tiles),
          f"got {[t.get('silhouette_diff') for t in sd_sil_tiles]}")
    _copy_artifact(sil_diff_res["views"][0]["path"], "09_silhouette_diff.png")

    after_hotspot = executor.execute("angelo_view", {
        "targets": [head_handle], "views": [v1_id], "shading": "MATCAP", "resolution": 384,
        "isolate": True, "against": {"view_id": v1_id, "mode": "HEATMAP"}, "crop": "HOTSPOT",
    })
    check("hotspot_crop_success", after_hotspot.get("success") is True)
    hv = after_hotspot["views"][0]
    check("hotspot_crop_cropped", hv["hotspot_crop"]["cropped"] is True and hv["hotspot_crop"]["hotspot_rank"] == 1)
    _copy_artifact(hv["path"], "05_hotspot_zoom.png")

    sheet_diff = executor.execute("angelo_view", {
        "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"],
        "shading": "MATCAP", "sheet": True, "resolution": 768, "against": s1_id,
    })
    check("sheet_diff_success", sheet_diff.get("success") is True)
    sd_tiles = sheet_diff["views"][0]["tiles"]
    check("sheet_diff_all_cameras_locked", all(t["against"]["camera_matched"] for t in sd_tiles))
    check("sheet_diff_front_changed", not sd_tiles[0]["diff"]["identical"] and sd_tiles[0]["diff"]["changed_pixels"] > 50)
    check("sheet_diff_back_smaller_change", sd_tiles[3]["diff"]["changed_pct"] < sd_tiles[0]["diff"]["changed_pct"])
    report["measurements"]["sheet_diff_tile_pcts"] = [t["diff"]["changed_pct"] for t in sd_tiles]
    _copy_artifact(sheet_diff["views"][0]["path"], "06_sheet_diff.png")

    # 5) Reference compare='HEATMAP' using clean orthographic axis+reference with isolation.
    ref_entry = refs.import_images([str(before_single["views"][0]["path"])])[0]
    ref_hm = executor.execute("angelo_view", {
        "targets": [head_handle],
        "views": [{"axis": "FRONT", "reference": ref_entry["id"], "compare": "HEATMAP"}],
        "shading": "MATCAP", "resolution": 384, "isolate": True,
    })
    check("ref_heatmap_success", ref_hm.get("success") is True)
    rhv = ref_hm["views"][0]
    check("ref_heatmap_layout_and_facts", rhv["layout"] == "DIFF_HEATMAP_ON_VIEW" and "diff" in rhv and "hotspots" in rhv)
    _copy_artifact(rhv["path"], "07_ref_heatmap.png")

    # 6) Human-artist operator (Character Precision Audit disclosure -> Turnaround PNG & Silhouette PNG).
    from angelo_agent import char_precision_extra_ops
    try:
        char_precision_extra_ops.register()
    except ValueError:
        pass
    op_png = OUT / "10_artist_turnaround_op.png"
    op_res = bpy.ops.angelo.visual_diagnostic_sheet(
        "EXEC_DEFAULT", object_name=head.name, mode="TURNAROUND", out_path=str(op_png), open_editor=False,
    )
    check("artist_op_finished", "FINISHED" in op_res and op_png.is_file() and op_png.stat().st_size > 1000)

    report["ok"] = True
    (OUT / "view-diagnostics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("ANGELO_VIEW_DIAGNOSTICS_E2E_OK", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        report["error"] = traceback.format_exc()
        (OUT / "view-diagnostics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise
