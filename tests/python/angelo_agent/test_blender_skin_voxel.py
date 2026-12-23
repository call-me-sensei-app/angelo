# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Track L5: Geodesic Voxel Skin Binding, Skin Weight Layers, Cached Playback & batch_rig_export."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bmesh
import bpy
from mathutils import Matrix

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-skin-voxel-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "skin-voxel.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
import angelo_agent.server_worker as sw  # noqa: E402
import angelo_agent.skin_voxel_ops as sv  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _build_close_fingers_fixture():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 5

    # Two close disconnected parallel cylinder fingers separated by tiny 0.04m air gap (euclidean would bleed!)
    mesh = bpy.data.meshes.new("TwinFingersMesh")
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.14, radius2=0.14, depth=1.6,
                          matrix=Matrix.Translation((-0.18, 0.0, 0.8)))
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.14, radius2=0.14, depth=1.6,
                          matrix=Matrix.Translation((0.18, 0.0, 0.8)))
    bm.to_mesh(mesh)
    bm.free()
    mesh_obj = bpy.data.objects.new("TwinFingers", mesh)
    scene.collection.objects.link(mesh_obj)

    arm_data = bpy.data.armatures.new("FingerRigData")
    arm_obj = bpy.data.objects.new("FingerRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    b_l = arm_data.edit_bones.new("Finger.L")
    b_l.head, b_l.tail = (-0.18, 0.0, 0.05), (-0.18, 0.0, 1.55)
    b_r = arm_data.edit_bones.new("Finger.R")
    b_r.head, b_r.tail = (0.18, 0.0, 0.05), (0.18, 0.0, 1.55)
    bpy.ops.object.mode_set(mode="OBJECT")
    arm_obj.location = (0.0, 0.0, 0.0)
    arm_obj.keyframe_insert("location", frame=1)
    arm_obj.location = (0.0, 0.5, 0.0)
    arm_obj.keyframe_insert("location", frame=5)
    bpy.ops.ed.undo_push(message="skin_init")
    return scene, mesh_obj, arm_obj


def _run_suite():
    scene, mesh_obj, arm_obj = _build_close_fingers_fixture()
    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_m = scene_queries.object_handle(mesh_obj)
    r_m = scene_queries.object_revision(window, mesh_obj)
    h_a = scene_queries.object_handle(arm_obj)
    r_a = scene_queries.object_revision(window, arm_obj)
    h_s = scene_settings.scene_handle(scene)
    r_s = scene_settings.settings_revision(scene)

    wset = [
        {"handle": h_m, "revision": r_m},
        {"handle": h_a, "revision": r_a},
        {"handle": h_s, "revision": r_s},
    ]
    ops = [
        {"kind": "skin_voxel_bind", "target": h_m, "parameters": {
            "armature": h_a, "voxel_resolution": 20, "falloff": 4.0, "max_influences": 4,
            "bind_mode": "GEODESIC_VOXEL", "add_armature_modifier": True,
        }},
        {"kind": "skin_weight_layer", "target": h_m, "parameters": {"operation": "INIT_BASE"}},
        {"kind": "skin_weight_layer", "target": h_m, "parameters": {
            "operation": "ADD_LAYER", "layer_name": "GripBoost", "bone_name": "Finger.L",
            "mix_mode": "ADD", "influence": 0.5, "vertex_indices": [0, 1, 2], "weight_value": 0.8,
        }},
        {"kind": "playback_cache_manage", "target": h_s, "parameters": {
            "operation": "ENABLE_AND_WARM", "frame_start": 1, "frame_end": 5, "step": 1,
        }},
    ]

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert len(mesh_obj.vertex_groups) == 0
    assert sv.PLAYBACK_CACHE_PROP not in scene

    bpy.ops.ed.undo_push(message="before_skin")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    live_m = bpy.data.objects["TwinFingers"]
    vg_l = live_m.vertex_groups.get("Finger.L")
    vg_r = live_m.vertex_groups.get("Finger.R")
    assert vg_l is not None and vg_r is not None
    assert any(m.type == "ARMATURE" and m.object == bpy.data.objects["FingerRig"] for m in live_m.modifiers)

    # Zero cross-gap bleed check: Left-cylinder vertices (x < 0) MUST have zero Finger.R bleed!
    max_bleed_lr = 0.0
    for v in live_m.data.vertices:
        w_map = {g.group: g.weight for g in v.groups}
        wl, wr = w_map.get(vg_l.index, 0.0), w_map.get(vg_r.index, 0.0)
        if v.co.x < -0.05:
            max_bleed_lr = max(max_bleed_lr, wr)
        elif v.co.x > 0.05:
            max_bleed_lr = max(max_bleed_lr, wl)
    assert max_bleed_lr < 1e-4, f"Detected cross-gap bleed across close fingers: {max_bleed_lr}"

    # Verify non-destructive skin weight layers metadata + playback cache
    layers_meta = sv._load_skin_layers(live_m)
    assert len(layers_meta["layers"]) == 1 and sv.PLAYBACK_CACHE_PROP in bpy.context.scene

    # Verify server_worker._op_batch_rig_export connects cleanly to GEODESIC_VOXEL
    job_dir = OUT / "rig_export_job"
    job_dir.mkdir(parents=True, exist_ok=True)
    rig_res = sw._op_batch_rig_export(bpy, {
        "armature": "FingerRig", "meshes": ["TwinFingers"],
        "bind_mode": "GEODESIC_VOXEL", "export_format": "GLB", "output_path": str(job_dir / "rig.glb"),
    }, job_dir, [OUT])
    assert Path(rig_res["exported_path"]).is_file() and Path(rig_res["exported_path"]).stat().st_size > 100

    # Verify clean 1-step Undo
    bpy.ops.ed.undo()
    assert len(bpy.data.objects["TwinFingers"].vertex_groups) == 0
    assert sv.PLAYBACK_CACHE_PROP not in bpy.context.scene

    return {
        "max_cross_gap_bleed": round(max_bleed_lr, 6),
        "weight_layers": len(layers_meta["layers"]),
        "rig_glb_bytes": Path(rig_res["exported_path"]).stat().st_size,
        "undo_clean": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_SKIN_VOXEL_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
