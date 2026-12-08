# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make Game Rig with a linked legacy source action (W-10; doc/angelo/rigging.rst, "Game rig"), in a background
Blender: Blender's own tests/files/animation/legacy-action-without-idroot.blend holds the one kind of action with an
untyped slot. Played from an NLA strip it is read as it is (its slot stays untyped, its keys unchanged) and baked;
as the control rig's active action with its slot unassigned, the rig's action and empty slot are restored afterwards
(assigning the action back would pick the untyped slot and start it playing). Needs the Git LFS file
(``ANGELO_QA_ANIMATION_FILES``; a checkout of pointers is a skip naming the fetch).
Writes game-rig-legacy-source.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-game-rig-legacy-source"))
OUT.mkdir(parents=True, exist_ok=True)
from qa_humanoid import humanoid, walk  # noqa: E402
from angelo_agent import game_rig  # noqa: E402
from angelo_agent.rig_edit import RigError  # noqa: E402

LEGACY = Path(os.environ.get("ANGELO_QA_ANIMATION_FILES") or Path(__file__).resolve().parents[3] / "tests/files/animation",
              "legacy-action-without-idroot.blend")   # Blender's own file: the one way to get an untyped slot.
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
REPORT = {"success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)[:400]


def keys_of(action):
    return [(c.data_path, c.array_index, tuple(tuple(k.co) for k in c.keyframe_points))
            for layer in action.layers for strip in layer.strips for bag in strip.channelbags for c in bag.fcurves]


def control():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    names = {role: "C_" + role for role in ROLES}
    rig = humanoid("Control", names, 1.6, 0, clavicles=True, root=True)
    walk(rig, names)
    with bpy.data.libraries.load(str(LEGACY), link=True) as (source, target):
        target.actions = list(source.actions)
    return rig, next(a for a in bpy.data.actions if a.library is not None)


def untyped_slot_survives_a_refused_layer_add():
    """An animation layer ADD refused after it found an Action's untyped legacy slot leaves that slot untyped and
    unassigned (doc/angelo/animation_layers.rst): the slot is assigned, and so typed, only once the ADD succeeds."""
    from math import radians
    from mathutils import Quaternion
    from angelo_agent import anim_layers
    from angelo_agent.refusal_codes import RefusalError
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(LEGACY), link=False) as (source, target):
        target.actions = list(source.actions)
    action = next(a for a in bpy.data.actions if a.library is None)
    obj = bpy.data.objects.new("Thing", None)
    bpy.context.scene.collection.objects.link(obj)
    obj.rotation_mode = 'QUATERNION'
    untyped = action.slots[0]
    action.slots.new('MATERIAL', "Paint")   # A second slot: assigning the Action then picks none by itself.
    obj.animation_data_create().action = action
    check("the_legacy_slot_starts_untyped_and_unassigned", untyped.target_id_type == 'UNSPECIFIED'
          and obj.animation_data.action_slot is None,
          [untyped.target_id_type, getattr(obj.animation_data.action_slot, "identifier", None)])
    before = [(s.identifier, s.target_id_type) for s in action.slots]
    action.layers[0].mute = True   # The anchor goes into a 25% Offset layer, which 120 degrees is past.
    quarter = action.layers.new("Quarter")
    anim_layers.keystrip(action, quarter)
    quarter.mix_mode, quarter.influence = 'OFFSET', 0.25
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(120))
    try:
        anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Top", "keys": [
            {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    after = [(s.identifier, s.target_id_type) for s in action.slots]
    check("a_refused_layer_add_leaves_an_untyped_slot_untyped", reason == "ANCHOR_UNREACHABLE" and after == before
          and obj.animation_data.action_slot is None, [reason, before, after])
    handle = untyped.handle
    anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Calm"})   # Succeeds: assigned, so typed.
    slot = obj.animation_data.action_slot
    check("a_layer_add_that_succeeds_assigns_and_types_it", slot is not None and slot.handle == handle
          and slot.target_id_type == 'OBJECT' and "Calm" in [layer.name for layer in action.layers],
          [getattr(slot, "identifier", None), getattr(slot, "handle", None), handle])


def main():
    try:
        rig, legacy = control()
        slots = [(s.identifier, s.target_id_type) for s in legacy.slots]
        check("the_legacy_action_has_one_untyped_slot", len(slots) == 1 and slots[0][1] == 'UNSPECIFIED', slots)
        keys = keys_of(legacy)
        rig.animation_data.nla_tracks.new().strips.new(legacy.name, 1, legacy)
        try:
            receipt = game_rig.make_game_rig(rig, 'UNREAL')
        except RigError as caught:
            receipt = {"error": list(caught.args)}
        check("a_linked_legacy_source_with_an_untyped_slot_is_read", receipt.get("game_rig") is not None
              and any(name.startswith(legacy.name + "_") for name in receipt.get("actions") or ())
              and [(s.identifier, s.target_id_type) for s in legacy.slots] == slots and keys_of(legacy) == keys,
              [receipt.get("actions"), receipt.get("error"), slots])
        # The legacy action active with its slot unassigned (Unassign Slot): restored as it was, not playing.
        rig, legacy = control()
        rig.animation_data.action = legacy
        rig.animation_data.action_slot = None
        hips = rig.pose.bones["C_Hips"]
        hips.location = (0.0, 0.0, 0.05)   # Posed by hand: restored after, never left at a sampled value.
        try:
            receipt = game_rig.make_game_rig(rig, 'UNREAL')
        except RigError as caught:
            receipt = {"error": list(caught.args)}
        check("an_unassigned_slot_stays_unassigned", receipt.get("game_rig") is not None
              and rig.animation_data.action == legacy and rig.animation_data.action_slot is None
              and abs(hips.location.z - 0.05) < 1e-5,
              [receipt.get("error"), getattr(rig.animation_data.action_slot, "identifier", None)])
        untyped_slot_survives_a_refused_layer_add()
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "game-rig-legacy-source.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_GAME_RIG_LEGACY_SOURCE", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
