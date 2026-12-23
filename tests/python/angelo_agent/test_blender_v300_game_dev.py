# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Angelo v3.0.0 Game Developer Superpack."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import shutil
import tempfile
import traceback

import addon_utils
import bmesh
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v300-game-dev-qa"))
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


def _make_uv_sphere(scene, name, segs=16, rings=8, radius=1.0, loc=(0.0, 0.0, 0.0)):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=radius, calc_uvs=True)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _make_u_shape(scene, name, loc=(3.0, 0.0, 0.0)):
    """Concave U-shaped block (base + left pillar + right pillar) requiring >= 3 convex hulls."""
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    from mathutils import Matrix
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, 0.25)) @ Matrix.Diagonal((3.0, 1.0, 0.5, 1.0)))
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((-1.25, 0.0, 1.5)) @ Matrix.Diagonal((0.5, 1.0, 2.0, 1.0)))
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((1.25, 0.0, 1.5)) @ Matrix.Diagonal((0.5, 1.0, 2.0, 1.0)))
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _make_humanoid_armature(scene, name="HeroRig"):
    arm_d = bpy.data.armatures.new(name + "_Data")
    arm_o = bpy.data.objects.new(name, arm_d)
    scene.collection.objects.link(arm_o)
    bpy.context.view_layer.objects.active = arm_o
    bpy.ops.object.mode_set(mode="EDIT")
    for idx, bn in enumerate(("Hips", "Spine", "Head", "UpperArm.L", "Hand.L")):
        eb = arm_d.edit_bones.new(bn)
        eb.head = (0.0, 0.0, idx * 0.3)
        eb.tail = (0.0, 0.0, (idx + 1) * 0.3)
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_o


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    low = _make_uv_sphere(scene, "HeroLow", segs=12, rings=8, radius=1.0, loc=(0.0, 0.0, 0.0))
    high = _make_uv_sphere(scene, "HeroHigh", segs=24, rings=16, radius=1.02, loc=(0.0, 0.0, 0.0))
    lprop = _make_u_shape(scene, "LProp", loc=(4.0, 0.0, 0.0))
    arm = _make_humanoid_armature(scene, "HeroRig")

    # Add 6 vertex groups on HeroLow vertex 0 so preflight catches & prunes >4 influences!
    for i in range(6):
        vg = low.vertex_groups.new(name=f"Bone_{i}")
        vg.add([0], 0.1 + 0.05 * i, "REPLACE")

    out_dir = OUT / "exports"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    orm_path = out_dir / "hero_orm.png"

    bpy.ops.ed.undo_push(message="game_dev_init")
    win = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_low, r_low = scene_queries.object_handle(low), scene_queries.object_revision(win, low)
    h_hi, r_hi = scene_queries.object_handle(high), scene_queries.object_revision(win, high)
    h_lp, r_lp = scene_queries.object_handle(lprop), scene_queries.object_revision(win, lprop)
    h_arm, r_arm = scene_queries.object_handle(arm), scene_queries.object_revision(win, arm)
    h_s, r_s = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)

    wset = [
        {"handle": h_low, "revision": r_low},
        {"handle": h_lp, "revision": r_lp},
        {"handle": h_arm, "revision": r_arm},
        {"handle": h_s, "revision": r_s},
    ]
    rset = [{"handle": h_hi, "revision": r_hi}]

    ops = [
        {"kind": "game_cage_bake", "target": h_low, "parameters": {
            "high_poly_object": h_hi, "cage_offset_m": 0.08, "resolution": 64,
            "maps": ["TANGENT_NORMAL", "AO", "CURVATURE", "THICKNESS"],
            "ray_samples": 6, "check_hard_edge_seams": True, "output_dir": str(out_dir),
        }},
        {"kind": "game_lod_impostor", "target": h_low, "parameters": {
            "lod_ratios": [0.5, 0.25], "protect_uv_seams": True,
            "bake_octahedral_impostor": True, "impostor_grid": 3, "impostor_resolution": 96,
            "output_dir": str(out_dir),
        }},
        {"kind": "game_collision_hulls", "target": h_lp, "parameters": {
            "mode": "CONVEX_DECOMPOSITION", "max_hulls": 6, "concavity_threshold": 0.05,
            "naming_convention": "UNREAL_UCX",
        }},
        {"kind": "game_uv_kit", "target": h_low, "parameters": {
            "operation": "LIGHTMAP_UV2", "texture_resolution": 512, "lightmap_padding_px": 4,
        }},
        {"kind": "game_uv_kit", "target": h_low, "parameters": {
            "operation": "EQUALIZE_TEXEL_DENSITY", "target_texel_density_px_per_m": 512.0, "texture_resolution": 1024,
        }},
        {"kind": "game_uv_kit", "target": h_low, "parameters": {
            "operation": "PACK_ORM_CHANNELS", "texture_resolution": 64, "orm_layout": "ORM", "output_path": str(orm_path),
        }},
        {"kind": "game_preflight_export", "target": h_s, "parameters": {
            "operation": "AUTO_FIX_AND_EXPORT", "target_profile": "UE5_HUMANOID",
            "target_objects": [h_low, h_lp], "max_triangles": 50000, "max_bone_influences": 4,
            "output_dir": str(out_dir),
        }},
        {"kind": "game_preflight_export", "target": h_s, "parameters": {
            "operation": "RETARGET_SKELETON", "target_profile": "UE5_HUMANOID", "armature": h_arm,
        }},
        {"kind": "game_preflight_export", "target": h_s, "parameters": {
            "operation": "BAKE_PIVOT_PAINTER", "target_objects": [h_low],
        }},
    ]

    # 1. PREVIEW must NOT write any files or mutate live objects!
    prev = _run_program(win, {"mode": "PREVIEW", "write_set": wset, "read_set": rset, "operations": ops})
    assert prev.get("status") == "preview", prev
    assert not out_dir.exists(), f"PREVIEW wrote files to {out_dir}!"
    assert "HeroLow_LOD1" not in bpy.data.objects
    assert "pelvis" not in arm.data.bones
    assert len(low.data.vertices[0].groups) == 6

    # 2. APPLY commits all geometry, images, UV2, bone retarget, <=4 prune, pivot painter & exports
    bpy.ops.ed.undo_push(message="before_game_dev_apply")
    app = _run_program(win, {"mode": "APPLY", "write_set": wset, "read_set": rset, "operations": ops})
    assert app.get("status") == "committed", app

    assert (out_dir / "HeroLow_tangent_normal.png").is_file()
    assert (out_dir / "HeroLow_ao.png").is_file()
    assert (out_dir / "HeroLow_impostor_albedo.png").is_file()
    assert orm_path.is_file()
    rep = json.loads((out_dir / "game_preflight_report.json").read_text(encoding="utf-8"))
    assert rep["profile"] == "UE5_HUMANOID" and any(f.get("pruned_verts", 0) >= 1 for f in rep["fixes"]), rep

    assert bpy.data.objects.get("HeroLow_LOD1") is not None
    assert bpy.data.objects.get("HeroLow_LOD2") is not None
    ucx_objs = [o for o in bpy.data.objects if o.name.startswith("UCX_LProp_")]
    assert len(ucx_objs) >= 3, f"Concave U-shape must decompose into >=3 convex hulls: {[o.name for o in ucx_objs]}"

    low_live = bpy.data.objects["HeroLow"]
    assert "UVMap_Lightmap" in low_live.data.uv_layers
    assert len(low_live.data.vertices[0].groups) <= 4
    assert "Angelo_PivotPainter" in low_live.data.color_attributes
    arm_live = bpy.data.objects["HeroRig"]
    assert "pelvis" in arm_live.data.bones and "hand_l" in arm_live.data.bones, list(arm_live.data.bones.keys())

    # 3. Single Undo cleanly restores!
    bpy.ops.ed.undo()
    assert bpy.data.objects.get("HeroLow_LOD1") is None
    assert "pelvis" not in bpy.data.objects["HeroRig"].data.bones
    print("ANGELO_GAME_DEV_TEST_OK")


if __name__ == "__main__":
    try:
        _run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
