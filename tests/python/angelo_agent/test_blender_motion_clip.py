# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated motion onto the person's character, in a real background Blender (doc/angelo/ai_motion.rst).

A motion model's clip (here a synthetic one made by forward kinematics, ``motion_clip_fixtures``: Y up, centimeters,
the model's own joint names) becomes a source armature (``motion_clip.build_source``) and 2.1.0's role-based
retargeting puts it on characters that differ the way real ones do: height (0.9, 1.26, 1.9 m), rest pose (T and A),
clavicles or none, a root bone or none, facing (turned 90 degrees) and Angelo IK controls with planted feet.

* The source armature reproduces the clip: every joint where the clip puts it, on every sampled frame (1 mm).
* On each character the limbs point the way the source's do (turned into the character's facing) and the hips travel
  along the character's own forward, scaled by the hip heights.
* **Places land where asked** (the class ``motion_constraints.Placement`` exists for): a turning walk's track, turned
  back into the scene with ``Placement.to_world`` for each character, is the track that character's hips follow
  after retargeting (mean distance under 2% of its height), whatever its size and facing. A path drawn in the scene
  therefore reaches the model in the frame retargeting will undo.
* The checks (``motion_checks``) run on the result and every number they report is finite.

Run through ``run_native_suites.py --include test_blender_motion_clip``; ``motion_clip.json`` has ``success``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-clip-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
from angelo_agent import motion_checks, motion_clip, motion_constraints, retarget  # noqa: E402
from angelo_agent.game_rig import role_map  # noqa: E402
from motion_clip_fixtures import walk_clip  # noqa: E402
from qa_humanoid import angle, humanoid, world_dir  # noqa: E402
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "motion_clip.json"
LIMBS = [side + part for side in ("Left", "Right") for part in ("UpperArm", "LowerArm", "UpperLeg", "LowerLeg")]
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
state = {"success": False, "checks": {}, "details": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def clip_of(**kwargs):
    header, arrays = walk_clip(**kwargs)
    return motion_clip.from_data(dict(header, format=motion_clip.FORMAT, version=motion_clip.VERSION), arrays), \
        header, arrays


def source_case():
    clip, _, _ = clip_of(up="Y", forward="+Z", scale=100, frames=60)
    scene = bpy.context.scene
    src = motion_clip.build_source(clip, "MotionSource", scene.collection, scene)
    # The scene's frame rate (24, Blender's default) is not the clip's (30): clip frame t is at scene frame
    # 1 + t * 24 / 30, between whole frames, where the keys are.
    step = scene.render.fps / scene.render.fps_base / clip.fps
    worst = 0.0
    for t in (0, 17, 33, 59):
        at = 1 + t * step
        scene.frame_set(int(math.floor(at)), subframe=at - math.floor(at))
        for j, joint in enumerate(clip.joints):
            head = src.matrix_world @ src.pose.bones[joint].head
            worst = max(worst, (head - Vector(clip.positions[t, j])).length)
    check("source_matches_clip", worst < 0.001, {"worst_m": round(worst, 6), "step": round(step, 4)})
    check("source_frames", motion_clip.end_frame(clip, scene) == 1 + math.ceil(59 * step))
    return src, clip


def characters():
    out = []
    for name, height, drop, clav, root, turn, controls in (
            ("Small", 0.9, 0, True, False, 0.0, True), ("Mid", 1.26, 40, False, True, 0.0, False),
            ("TallTurned", 1.9, 40, True, False, math.pi / 2, False)):
        names = {role: "%s_%s" % (name, role) for role in ROLES}
        obj = humanoid(name, names, height, drop, clavicles=clav, root=root)
        obj.matrix_world = Matrix.Rotation(turn, 4, 'Z') @ obj.matrix_world
        bpy.context.view_layer.update()
        if controls:
            bpy.context.view_layer.objects.active = obj
            bpy.ops.angelo.add_ik_controls(armature=obj.name)
        out.append((name, obj, names, height, controls))
    return out


def follow_case(src, clip):
    s_roles, s_map, _ = role_map(src)
    worst, travel_err = {}, {}
    for name, tgt, names, height, controls in characters():
        receipt = retarget.retarget(src, tgt, root_motion='KEEP', limbs='IK' if controls else 'FK',
                                    plant_feet=controls)
        _, t_map, _ = role_map(tgt)
        face = math.atan2(t_map.forward[1], t_map.forward[0]) - math.atan2(s_map.forward[1], s_map.forward[0])
        turn = Matrix.Rotation(face, 3, 'Z')
        w = 0.0
        for frame in (1, 15, 30, 45):
            bpy.context.scene.frame_set(frame)
            for role in LIMBS:
                d_src, _, _ = world_dir(src, s_roles[role])
                d_tgt, _, _ = world_dir(tgt, names[role])
                w = max(w, angle(turn @ d_src, d_tgt))
        worst[name] = round(w, 2)
        bpy.context.scene.frame_set(1)
        h0 = tgt.matrix_world @ tgt.pose.bones[names["Hips"]].head
        bpy.context.scene.frame_set(motion_clip.end_frame(clip, bpy.context.scene))
        h1 = tgt.matrix_world @ tgt.pose.bones[names["Hips"]].head
        moved = Vector((h1.x - h0.x, h1.y - h0.y, 0.0))
        forward = Vector(t_map.forward).to_2d().to_3d().normalized()
        placement = motion_constraints.Placement.of(tgt, clip.rest_positions()[clip.parents.index(-1), 2])
        expected = 1.2 * 59 / 30 * placement.scale
        travel_err[name] = {"moved": round(moved.length, 3), "expected": round(expected, 3),
                            "off_forward_deg": round(math.degrees(moved.angle(forward)), 2),
                            "paired": len(receipt["paired"])}
    check("limbs_follow_source", all(v < 6.0 for v in worst.values()), {"worst_degrees": worst})
    check("travel_along_forward_scaled", all(abs(v["moved"] - v["expected"]) <= 0.05 * v["expected"]
                                             and v["off_forward_deg"] < 5.0 for v in travel_err.values()), travel_err)


def placement_case():
    """A turning walk's track, placed into the scene for each character, is where its hips go (any size, facing)."""
    clip, _, arrays = clip_of(up="Y", forward="+Z", scale=1, frames=90, turn=0.5)
    scene = bpy.context.scene
    src = motion_clip.build_source(clip, "TurningSource", scene.collection, scene)
    model_track = arrays["positions"][:, 0][:, [0, 2]].astype(float)   # Kimodo-style (x, z): the model's frame.
    model_hips = clip.rest_positions()[clip.parents.index(-1), 2]
    results, reports = {}, {}
    for name, tgt, names, height, controls in characters():
        retarget.retarget(src, tgt, root_motion='KEEP')
        placement = motion_constraints.Placement.of(tgt, model_hips)
        world_path = placement.to_world(model_track)
        roles, _, _ = role_map(tgt)
        frames = list(range(1, motion_clip.end_frame(clip, scene) + 1))
        hips, feet = motion_checks.sample(tgt, roles, frames)
        floor, h = motion_checks.rest_floor_and_height(tgt)
        report = motion_checks.measure(feet, {}, hips, h, floor, 30, path=world_path)
        reports[name] = report
        results[name] = {"mean": report["path"]["mean"], "end_gap": report["path"]["end_gap"],
                         "share": round(report["path"]["mean"] / h, 4)}
    check("places_land_where_asked", all(v["share"] < 0.02 for v in results.values()), results)
    check("checks_are_finite", all(motion_checks.finite(r) for r in reports.values()))


def main():
    try:
        src, clip = source_case()
        follow_case(src, clip)
        placement_case()
        state["success"] = len(state["checks"]) >= 6 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_CLIP", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
