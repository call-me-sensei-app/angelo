# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig and retarget a character for a game engine, end to end, in a background Blender (doc/angelo/rigging.rst):
auto-rig's Rigify rig is the control rig every other rigging tool takes, as a person would chain them.

For standing characters the auto-rig suites never built (``rig_auto_shapes``: stylised and long-limbed proportions,
facing +X and -Y), each:

* **The agent proposes** the markers under the real ``grant_guard.agent_script()`` (timed: the typed operation's
  latency) and nothing is rigged; then **auto-rig** builds Rigify's rig from the markers found (``rig_auto.build``, as the person's Enter does) and weights
  every vertex.
* **Retarget**: a walk on an unlike rig (``qa_humanoid``: other names, a T pose, clavicles, no root) is retargeted onto
  the generated rig (its priced cost, ``estimate_s``, within ``ESTIMATE_RATIO`` of the time it took); each limb's
  role bone (the rig check's map) points within 12 degrees of the source's at every
  sampled frame (the walk turned into the rig's facing), the source is unchanged, and the skin moves with it (a hand vertex travels).
* **Game rigs** for Unreal, Unity and Godot: one deform-only armature each with one root, passing that engine's rig
  check with no failure, its walk baked.
* **Clips**: the Unreal game rig's clips export to a GLB with one animation per baked action.

Times per step are recorded (``seconds``) for the latency record. Run through ``run_native_suites.py --include
test_blender_rig_auto_engine``; check ``rig-auto-engine.json`` for ``success``. Expected to fail before rig_auto exists.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import struct
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-auto-engine-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
import rig_auto_shapes  # noqa: E402
from qa_humanoid import angle, humanoid, walk, world_dir  # noqa: E402

REPORT = OUT / "rig-auto-engine.json"
CHARACTERS = ("chibi_a40_px", "lanky_a40_my")   # Never built by test_blender_rig_auto.
SAMPLES = (1, 8, 15, 22, 29, 36)
LIMBS = [side + part for side in ("Left", "Right") for part in ("UpperArm", "LowerArm", "UpperLeg", "LowerLeg")]
LIMB_DEGREES = 12.0
ENGINES = ("UNREAL", "UNITY", "GODOT")
SOURCE = {role: "mocap_" + role.lower() for role in ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]}
PER_CHARACTER = 10 + 2 * len(ENGINES) + 1   # proposal, built, weighted, the agent's cost gate (2), retarget (3),
#                                             its priced cost, skin; engines; clips
# The retarget's priced cost (``estimate_s``: probing measured plus the writes) over the time it took: never under
# half of it (the gate would let a turn run long) nor over three times it (the gate would refuse what fits).
ESTIMATE_RATIO = (0.5, 3.0)
EXPECTED = PER_CHARACTER * len(CHARACTERS)
state = {"success": False, "checks": {}, "details": {}, "seconds": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def character(name, shape):
    verts, tris, _truth = rig_auto_shapes.build(shape)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in t) for t in tris])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def timed(tag, step, function):
    started = time.monotonic()
    try:
        return function()
    finally:
        state["seconds"].setdefault(tag, {})[step] = round(time.monotonic() - started, 2)


def roles_of(rig, engine="UNREAL"):
    from angelo_agent import skeleton_check, skeleton_facts
    return skeleton_check.check(skeleton_facts.gather(bpy.context.scene, rig), engine)


def hand_vertex(obj):
    """The vertex farthest out on the character's left (its +X side in its own frame is not known here: the farthest
    from the vertical axis through the mesh's middle), which only an arm carries."""
    co = np.array([v.co for v in obj.data.vertices])
    middle = co.mean(axis=0)
    return int(np.argmax(np.linalg.norm(co[:, :2] - middle[:2], axis=1)))


def evaluated(obj, index):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    try:
        return np.array(obj.matrix_world @ mesh.vertices[index].co)
    finally:
        obj.evaluated_get(depsgraph).to_mesh_clear()


def glb_animations(path):
    data = path.read_bytes()
    length = struct.unpack_from("<I", data, 12)[0]
    return [a.get("name") for a in json.loads(data[20:20 + length]).get("animations", [])]


def agent_gate(tag, source, rig):
    """The agent's retarget onto Rigify's control rig is priced before any work (``rig_drive.seconds``: its real
    estimate is recorded) and refused past one turn: with each evaluation made to cost a second, nothing is made."""
    from angelo_agent import game_rig, grant_guard, rig_drive
    names = list(game_rig.role_map(rig)[0].values())
    state["details"][tag + "_estimate_s"] = round(rig_drive.seconds(rig, names, 40, rig.dimensions.z), 3)
    actions = set(bpy.data.actions)
    real = rig_drive.evaluation_seconds
    rig_drive.evaluation_seconds = lambda target, trials=3: 1.0
    try:
        with grant_guard.agent_script():
            try:
                bpy.ops.angelo.retarget_animation(source=source.name, target=rig.name)
                said = "ran"
            except RuntimeError as error:
                said = str(error).strip()[:200]
    finally:
        rig_drive.evaluation_seconds = real
    check(tag + "_the_agents_retarget_is_priced_and_refused_past_a_turn", "s, more than one turn" in said
          and set(bpy.data.actions) == actions, {"said": said, "estimate_s": state["details"][tag + "_estimate_s"]})
    # Past the first estimate, the writes are priced again from the controls probing found: refused there too, with
    # the switches probing set put back.
    props = {(pb.name, k): pb[k] for pb in rig.pose.bones for k in pb.keys() if isinstance(pb[k], (int, float))}
    first = rig_drive.seconds
    rig_drive.seconds = lambda *args, **kwargs: 0.0
    rig_drive.evaluation_seconds = lambda target, trials=3: 1.0
    try:
        with grant_guard.agent_script():
            try:
                bpy.ops.angelo.retarget_animation(source=source.name, target=rig.name)
                said = "ran"
            except RuntimeError as error:
                said = str(error).strip()[:200]
    finally:
        rig_drive.seconds, rig_drive.evaluation_seconds = first, real
    after = {(pb.name, k): pb[k] for pb in rig.pose.bones for k in pb.keys() if isinstance(pb[k], (int, float))}
    check(tag + "_refused_after_probing_with_its_switches_put_back", "s, more than one turn" in said
          and set(bpy.data.actions) == actions and after == props,
          {"said": said, "changed": sorted(str(k) for k in after if after[k] != props.get(k))[:8]})


def chain(tag, source):
    from angelo_agent import grant_guard, rig_auto
    obj = character("Body_" + tag, rig_auto_shapes.SEEN.get(tag) or rig_auto_shapes.HELD_OUT[tag])
    with grant_guard.agent_script():   # The agent's step: its proposal, timed (the typed operation's latency).
        proposed = timed(tag, "agent_propose", lambda: bpy.ops.angelo.auto_rig_propose(mesh=obj.name))
    check(tag + "_agent_proposal_rigs_nothing", proposed == {'FINISHED'} and not any(
        o.type == 'ARMATURE' for o in bpy.data.objects if o.get("angelo_metarig_of") == obj.name))
    try:
        result = timed(tag, "auto_rig", lambda: rig_auto.build(bpy.context, obj))
    except Exception as error:   # noqa: BLE001 - a failed build fails every check below it.
        result = {"error": repr(error)[:200]}
    rig = bpy.data.objects.get(result.get("rig", "")) if isinstance(result, dict) else None
    check(tag + "_built", rig is not None and rig.type == 'ARMATURE', result if rig is None else None)
    if rig is None:
        return
    deform = {b.name for b in rig.data.bones if b.use_deform}
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    left = sum(1 for v in obj.data.vertices if not any(g.group in groups and g.weight > 0 for g in v.groups))
    check(tag + "_every_vertex_weighted", left == 0, {"unweighted": left})
    roles = roles_of(rig)["roles"]
    hand = hand_vertex(obj)
    bpy.context.scene.frame_set(SAMPLES[0])
    before = {name: b.matrix_basis.copy() for name, b in source.pose.bones.items()}   # At the frame compared.
    rest_hand = evaluated(obj, hand)
    agent_gate(tag, source, rig)
    from angelo_agent import game_rig, retarget
    try:   # The operator's own function, for its receipt: the priced cost against the time it took.
        receipt = timed(tag, "retarget", lambda: retarget.retarget(source, rig, 'KEEP'))
    except Exception as error:   # noqa: BLE001 - a failed retarget fails the checks below it.
        receipt = {"error": repr(error)[:200]}
    check(tag + "_retarget_finished", receipt.get("action") is not None, receipt.get("error"))
    elapsed, estimate = state["seconds"][tag]["retarget"], receipt.get("estimate_s")
    ratio = estimate / max(elapsed, 1e-6) if estimate is not None else None
    check(tag + "_the_priced_cost_tracks_the_time_taken", ratio is not None and ESTIMATE_RATIO[0] <= ratio
          <= ESTIMATE_RATIO[1], {"estimate_s": estimate, "elapsed_s": elapsed, "ratio": ratio})
    face = retarget._facing_turn(game_rig.role_map(source)[1], game_rig.role_map(rig)[1])   # As retarget turns it.
    worst, travel = 0.0, 0.0
    per_role = {}
    for frame in SAMPLES:
        bpy.context.scene.frame_set(frame)
        for role in LIMBS:
            if role in roles:
                d_src, _, _ = world_dir(source, SOURCE[role])
                d_rig, _, _ = world_dir(rig, roles[role])
                error = angle(face @ d_src, d_rig)
                worst = max(worst, error)
                per_role[role] = round(max(per_role.get(role, 0.0), error), 3)
            else:
                worst = 180.0
        travel = max(travel, float(np.linalg.norm(evaluated(obj, hand) - rest_hand)))
    check(tag + "_limbs_follow_the_source", worst < LIMB_DEGREES and rig.get("angelo_joint_limits") and
          all(rig.pose.bones[n].get("angelo_twist_on") for n in roles.values()
              if "angelo_twist_on" in rig.pose.bones[n].keys()),
          {"worst_degrees": round(worst, 2), "by_role": per_role, "missing": [r for r in LIMBS if r not in roles]})
    bpy.context.scene.frame_set(SAMPLES[0])
    check(tag + "_source_unchanged", all(source.pose.bones[n].matrix_basis == m for n, m in before.items()))
    height = max(v.co.z for v in obj.data.vertices) - min(v.co.z for v in obj.data.vertices)
    check(tag + "_the_skin_moves_with_it", travel > 0.02 * height, {"hand_travel": round(travel, 4)})
    for engine in ENGINES:
        result = timed(tag, "game_rig_" + engine.lower(), lambda: bpy.ops.angelo.make_game_rig(
            source=rig.name, target_engine=engine))
        games = [o for o in bpy.data.objects if o.type == 'ARMATURE' and o.get("angelo_game_rig_of") == rig.name
                 and o.get("angelo_game_rig_engine", engine) == engine and o.name not in state["details"].get(
                     "games", [])]
        game = games[-1] if result == {'FINISHED'} and games else None
        if game is not None:
            state["details"].setdefault("games", []).append(game.name)
        roots = [b for b in game.data.bones if b.parent is None] if game else []
        check("%s_%s_game_rig_deform_only_one_root" % (tag, engine.lower()), game is not None and len(roots) == 1
              and all(b.use_deform for b in game.data.bones), {"roots": [b.name for b in roots]})
        report = roles_of(game, engine) if game else None
        check("%s_%s_rig_check_passes" % (tag, engine.lower()), report is not None and report["counts"]["fail"] == 0,
              None if report is None else {"verdict": report["verdict"], "fails": [
                  f.get("id") or f.get("title") for f in report["findings"] if f["status"] == "fail"]})
        if engine == "UNREAL" and game is not None:
            # Unreal is the first engine: the actions baked so far are its own (test_blender_retarget reads them so).
            baked = sorted(a.name for a in bpy.data.actions if a.get("angelo_game_rig_of") == rig.name)
            path = OUT / ("%s-clips.glb" % tag)
            result = timed(tag, "clips", lambda: bpy.ops.angelo.export_action_clips(armature=game.name,
                                                                                    filepath=str(path)))
            clips = glb_animations(path) if path.exists() else []
            check(tag + "_clips_one_per_baked_action", result == {'FINISHED'} and baked and sorted(clips) == baked,
                  {"clips": clips, "baked": baked})


def main():
    try:
        bpy.ops.preferences.addon_enable(module="rigify")
        source = humanoid("Mocap", SOURCE, 1.8, 0, clavicles=True, root=False)
        walk(source, SOURCE)
        for tag in CHARACTERS:
            chain(tag, source)
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_RIG_AUTO_ENGINE", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v),
         "count": len(state["checks"]), "seconds": state["seconds"]}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
