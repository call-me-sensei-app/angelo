# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for v2.7.0 Multi-Physics, Material Fracture, Neural Deformer, Hair/Feather Groom & Creature Auto-Rig."""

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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v27-physics-char-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "v27-physics-char.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from angelo_agent.v27_char_spec import NEURAL_DEFORM_PROP  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_grid(scene, name, size=1.4, x_cuts=8, y_cuts=8, loc=(0.0, 0.0, 1.5)):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=x_cuts, y_segments=y_cuts, size=size * 0.5)
    for v in bm.verts:
        v.co.z += 0.1 * (v.co.x ** 2 - v.co.y ** 2)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _make_box(scene, name, size=1.0, loc=(0.0, 0.0, 1.2)):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _make_strand(scene, name, loc=(0.0, 0.0, 1.6)):
    cd = bpy.data.curves.new(name + "_Curve", type="CURVE")
    cd.dimensions = "3D"
    sp = cd.splines.new("POLY")
    sp.points.add(5)
    for k in range(6):
        sp.points[k].co = (0.0, k * 0.12, -k * 0.04, 1.0)
    obj = bpy.data.objects.new(name, cd)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    cloth = _make_grid(scene, "ClothFlag", size=1.2, x_cuts=6, y_cuts=6, loc=(0.0, 0.0, 1.8))
    strand = _make_strand(scene, "HairStrand", loc=(0.2, 0.0, 1.8))
    rigid = _make_box(scene, "FallingBlock", size=0.4, loc=(0.0, 0.0, 1.1))
    wall = _make_box(scene, "ConcreteWall", size=1.2, loc=(3.0, 0.0, 0.7))
    wood = _make_box(scene, "WoodPlank", size=1.0, loc=(5.0, 0.0, 0.7))
    scalp = _make_box(scene, "HeadScalp", size=0.6, loc=(-3.0, 0.0, 1.2))
    terr = _make_grid(scene, "CreatureHill", size=6.0, x_cuts=10, y_cuts=10, loc=(0.0, 4.0, 0.0))

    # Give scalp a small sphere-like subdivision for grooming & neural training
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.35)
    bm.to_mesh(scalp.data)
    bm.free()
    bpy.ops.ed.undo_push(message="v27_pc_init")

    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    handles = {o.name: (scene_queries.object_handle(o), scene_queries.object_revision(window, o))
               for o in (cloth, strand, rigid, wall, wood, scalp, terr)}
    h_s = scene_settings.scene_handle(scene)
    r_s = scene_settings.settings_revision(scene)

    wset = [{"handle": h, "revision": r} for h, r in handles.values()] + [{"handle": h_s, "revision": r_s}]
    weights_path = OUT / "neural_weights.json"
    if weights_path.exists():
        weights_path.unlink()

    ops = [
        {"kind": "multiphysics_coupled_sim", "target": h_s, "parameters": {
            "cloth_objects": [handles["ClothFlag"][0]],
            "strand_objects": [handles["HairStrand"][0]],
            "rigid_objects": [handles["FallingBlock"][0]],
            "material_preset": "SILK_CHIFFON",
            "frames": 10, "substeps": 3, "gravity_z": -9.81,
            "enable_tearing": True, "tear_strain_override": 0.04,
            "wind_vec": [30.0, 0.0, 0.0], "ground_z": 0.0, "bake_keyframes": True,
        }},
        {"kind": "material_fracture_sim", "target": handles["ConcreteWall"][0], "parameters": {
            "material_type": "CONCRETE_RUBBLE", "shard_count": 8, "seed": 11,
            "impact_point": [3.0, 0.0, 0.7], "impact_impulse_ns": 800.0,
            "field_radius": 2.0, "sim_frames": 8, "ground_z": 0.0,
        }},
        {"kind": "material_fracture_sim", "target": handles["WoodPlank"][0], "parameters": {
            "material_type": "WOOD_SPLINTERS", "shard_count": 6, "seed": 19,
            "impact_point": [5.0, 0.0, 0.7], "impact_impulse_ns": 500.0,
            "field_radius": 2.0, "sim_frames": 6, "ground_z": 0.0,
        }},
        {"kind": "neural_deformer_ops", "target": handles["HeadScalp"][0], "parameters": {
            "operation": "TRAIN_FROM_SIM", "pose_samples": 10, "hidden_basis": 6, "regularization": 1e-4,
        }},
        {"kind": "neural_deformer_ops", "target": handles["HeadScalp"][0], "parameters": {
            "operation": "EVALUATE_POSE", "pose_vector": [0.4, -0.3, 0.2, 0.1, -0.2, 0.3],
        }},
        {"kind": "neural_deformer_ops", "target": handles["HeadScalp"][0], "parameters": {
            "operation": "EXPORT_WEIGHTS", "export_path": str(weights_path),
        }},
        {"kind": "groom_stack_ops", "target": handles["HeadScalp"][0], "parameters": {
            "groom_type": "PROCEDURAL_FEATHERS", "strand_count": 24, "segments_per_strand": 6,
            "length": 0.25, "simulate_dynamics": True, "sim_frames": 4, "groom_name": "Angelo_FeatherGroom",
        }},
        {"kind": "creature_rig_locomotion", "target": h_s, "parameters": {
            "creature_type": "QUADRUPED", "rig_name": "WolfRig", "body_length": 1.6, "body_height": 0.85,
            "leg_count": 4, "generate_walk_cycle": True, "cycle_frames": 16,
            "terrain_object": handles["CreatureHill"][0],
        }},
    ]

    orig_rigid_z = rigid.location.z
    orig_wall_faces = len(wall.data.polygons)

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert abs(rigid.location.z - orig_rigid_z) < 1e-5, "PREVIEW mutated rigid body!"
    assert len(wall.data.polygons) == orig_wall_faces, "PREVIEW mutated wall mesh!"
    assert not weights_path.exists(), "PREVIEW wrote neural weights to disk!"
    assert "Angelo_FeatherGroom" not in bpy.data.objects, "PREVIEW created live groom!"
    assert "WolfRig" not in bpy.data.objects, "PREVIEW created live creature rig!"

    bpy.ops.ed.undo_push(message="before_v27_pc_apply")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    live_rigid = bpy.data.objects["FallingBlock"]
    live_wall = bpy.data.objects["ConcreteWall"]
    live_wood = bpy.data.objects["WoodPlank"]
    live_scalp = bpy.data.objects["HeadScalp"]
    live_groom = bpy.data.objects.get("Angelo_FeatherGroom")
    live_rig = bpy.data.objects.get("WolfRig")

    scene.frame_set(1)
    assert abs(live_rigid.location.z - orig_rigid_z) < 0.05, f"Frame 1 rigid double-offset: {live_rigid.location.z}"
    scene.frame_set(10)
    z_frame10 = live_rigid.location.z
    assert z_frame10 < orig_rigid_z - 0.4, f"Rigid body did not fall by frame 10: {z_frame10}"
    scene.frame_set(1)
    assert len(live_wall.data.polygons) > orig_wall_faces * 2, "Concrete wall did not fracture"
    assert len(live_wall.data.uv_layers) >= 1, "Fracture missing interior UVs"
    assert len(live_wood.data.polygons) > 24, "Wood plank did not fracture"
    assert NEURAL_DEFORM_PROP in live_scalp, "Neural deformer weights not synced to live scalp"
    assert weights_path.is_file() and weights_path.stat().st_size > 200, "Neural JSON weights not exported"
    exported = json.loads(weights_path.read_text(encoding="utf-8"))
    assert exported.get("schema") == "angelo_neural_deformer_v1"
    assert live_groom is not None and live_groom.type == "CURVE" and len(live_groom.data.splines) >= 24
    assert live_rig is not None and live_rig.type == "ARMATURE" and len(live_rig.data.bones) >= 15

    # Capture scalar metrics BEFORE 1-step Undo invalidates object RNA references
    rigid_drop_m = round(orig_rigid_z - z_frame10, 4)
    concrete_faces = len(live_wall.data.polygons)
    wood_faces = len(live_wood.data.polygons)
    groom_splines = len(live_groom.data.splines)
    creature_bones = len(live_rig.data.bones)
    step_res = {op["kind"]: res for op, res in zip(ops, app.get("operation_results", []))}
    mp_res = step_res.get("multiphysics_coupled_sim", {})
    assert mp_res.get("torn_edges", 0) > 0, f"Expected real cloth tearing under high wind/low strain: {mp_res}"
    # Verify real evaluated foot clearance by running materialize_creature_rig against CreatureHill
    from angelo_agent import groom_rig_ops as gr_ops
    live_terr = bpy.data.objects["CreatureHill"]
    cr_live_obj, _bc, min_clr = gr_ops.materialize_creature_rig(scene, {
        "creature_type": "QUADRUPED", "rig_name": "WolfRigCheck", "body_length": 1.6, "body_height": 0.85,
        "leg_count": 4, "generate_walk_cycle": True, "cycle_frames": 8, "stride_length": 0.6, "step_height": 0.16,
    }, terrain_obj=live_terr)
    assert min_clr is not None and abs(min_clr) < 2.0, f"Bad foot clearance: {min_clr}"
    bpy.data.objects.remove(cr_live_obj, do_unlink=True)

    # Verify 1-step clean Undo removes generated objects & restores fracture/rigid state
    bpy.ops.ed.undo()
    assert "Angelo_FeatherGroom" not in bpy.data.objects, "Undo left groom object behind"
    assert "WolfRig" not in bpy.data.objects, "Undo left creature rig behind"
    assert len(bpy.data.objects["ConcreteWall"].data.polygons) == orig_wall_faces, "Undo did not restore wall"

    return {
        "rigid_drop_m": rigid_drop_m,
        "concrete_faces": concrete_faces,
        "wood_faces": wood_faces,
        "neural_weights_bytes": weights_path.stat().st_size,
        "groom_splines": groom_splines,
        "creature_bones": creature_bones,
        "multiphysics": step_res.get("multiphysics_coupled_sim", {}),
        "undo_clean": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_V27_PHYSICS_CHAR_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
