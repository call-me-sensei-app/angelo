# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector on Angelo's own IK rig and an arbitrary chain. No worker, account, model or network."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
import tempfile
import traceback
import bpy
from mathutils import Vector

from angelo_agent import card_host, ik_controls, job_ui, motion_combo_spec as spec, product_env
from angelo_agent.job_store import TERMINAL
from angelo_agent.scene_queries import object_handle

import qa_boot
from motion_gui_jobs import submit
from qa_humanoid import humanoid

product_env.clear("DISABLE_DEFAULT_CHAT")
OUT = Path(os.environ.get("ANGELO_QA_DIR") or tempfile.mkdtemp())
OUT.mkdir(exist_ok=True, parents=True)
state = {"phase": "boot", "checks": {}, "success": False}
checks = state["checks"]
bpy.context.preferences.use_preferences_save = False


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error))
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    (OUT / "motion-combo.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_COMBO", state["success"], state.get("error", ""), flush=True)
    bpy.ops.wm.quit_blender()


def act(action, value=None):
    c = card_host.active_card()
    c.act(action, value, card_host.Host(card_host._active))
    assert not c.error, (action, c.error)


def set_hand(rig, delta):
    hand = rig.pose.bones["IK_LeftHand"]
    hand.location = hand.bone.matrix_local.inverted().to_3x3() @ Vector(delta)
    bpy.context.view_layer.update()
    return list(rig.pose.bones["LeftHand"].head)


def capture(name):
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / (name + ".png")))


def make_autorig():
    """Run the product's Rig from Markers path, including its joint limits, on a bundled body."""
    from angelo_agent import human_base_meshes, rig_auto
    folder = Path(bpy.utils.system_resource("SCRIPTS", path=human_base_meshes.RELATIVE))
    with bpy.data.libraries.load(str(folder / "body_male_stylized.blend")) as (source, dest):
        dest.objects = [n for n in source.objects if "body" in n.lower() and ".eye." not in n]
    obj = max((o for o in dest.objects if o and o.type == 'MESH'), key=lambda o: len(o.data.vertices))
    obj.animation_data_clear()
    bpy.context.scene.collection.objects.link(obj)
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    built = rig_auto.build(bpy.context, obj)
    rig = bpy.data.objects[built["rig"]]
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    state["generated"] = rig.name
    state["drivers"] = len(rig.animation_data.drivers)
    checks["auto_limits"] = bool(built["joint_limits"]["limited"])
    assert 'FINISHED' in bpy.ops.angelo.motion_combo()


def endpoints(rig):
    bones = rig.pose.bones
    return [list(bones["DEF-hand.L"].head), list(bones["DEF-f_index.03.L"].tail)]


def capture_autorig():
    from angelo_agent import rig_auto_limits
    rig = bpy.data.objects[state["generated"]]
    bones = rig.pose.bones
    wrist = bones["hand_ik.L"]
    finger = bones["f_index.01_master.L"]
    bones["upper_arm_parent.L"]["IK_FK"] = 0.0
    state["points"] = []
    for delta, curl in (((0, 0, 0), 1.), ((-.16, -.21, .17), .1), ((-.1, -.15, -.12), .75)):
        wrist.location = wrist.bone.matrix_local.inverted().to_3x3() @ Vector(delta)
        finger.scale.y = curl
        finger[rig_auto_limits.FOLLOW] = .4 + .25 * curl
        rig.update_tag(refresh={'DATA'})
        bpy.context.view_layer.update()
        state["points"].append(endpoints(rig))
        act("capture")
    act("pose", "1")
    act("hold", "5")
    state["bounds"] = card_host.active_card()._timing()
    act("generate")
    state["job"] = card_host.active_card().job
    state["phase"] = "autorig"


def check_autorig(scene):
    from angelo_agent import anim_channels, rig_auto_limits
    rig = bpy.data.objects[state["generated"]]
    checks["drivers"] = len(rig.animation_data.drivers) == state["drivers"] > 0
    limits = rig.pose.bones["ORG-f_index.02.L"].constraints
    checks["limited"] = rig[rig_auto_limits.SWITCH] and rig_auto_limits.NAME in limits
    checks["wrist_moved"] = (Vector(state["points"][1][0]) - Vector(state["points"][0][0])).length > .05
    for i, pair in enumerate(state["bounds"]):
        for frame in pair:
            scene.frame_set(frame)
            error = max((Vector(a) - Vector(b)).length for a, b in zip(endpoints(rig), state["points"][i]))
            checks["autorig_%d" % frame] = error < 1e-4
    curves = anim_channels.channelbag(rig).fcurves
    paths = {fc.data_path for fc in curves}
    checks["hand_control"] = rig.pose.bones["hand_ik.L"].path_from_id("location") in paths
    keyed = {(fc.data_path, fc.array_index) for fc in curves}
    checks["no_driver_keys"] = keyed.isdisjoint((fc.data_path, fc.array_index) for fc in rig.animation_data.drivers)
    checks["no_mechanism_bake"] = not any('pose.bones["MCH-' in p for p in paths)
    checks["no_deform_bake"] = not any('pose.bones["DEF-' in p for p in paths)
    state["autorig_paths"] = sorted(paths)[:12]


def tick():
    try:
        phase = state["phase"]
        scene = bpy.context.scene
        win = bpy.context.window_manager.windows[0]
        if phase == "boot":
            if not qa_boot.started():
                return .2
            scene.frame_start = 0
            scene.frame_set(0)
            scene.render.fps = 30
            rig = humanoid("Artist", {}, 1.85, 0, clavicles=True, root=True, full=True)
            rig.select_set(True)
            with bpy.context.temp_override(window=win):
                bpy.ops.angelo.add_ik_controls(armature=rig.name)
                carrier = bpy.data.objects.new("Stage", None)
                scene.collection.objects.link(carrier)
                carrier.location = (1.25, .5, .4)
                carrier.rotation_euler.z = .7
                carrier.scale = (1.2, .8, 1.)
                rig.parent = carrier
                rig.rotation_euler.z = -.35
                rig.scale = (.9, 1.1, 1.)
                rig.driver_add("location", 0).driver.expression = "0.5"
                bpy.context.view_layer.update()
                bpy.ops.ed.undo_push(message="Original IK")
                from angelo_agent import studio_command_palette as palette
                checks["palette"] = any(c["id"] == "motion_combo" for c in palette.search_studio_commands("pose connector"))
                assert palette.open_studio_command("motion_combo")["invoked"]
            state["phase"] = "compose"
            return .6
        if phase == "compose":
            c = card_host.active_card()
            assert card_host.is_active("motion_combo") and c.rig == "Artist"
            rig = bpy.data.objects["Artist"]
            checks["empty"] = not c.entries and not c.modal
            act("mode")
            checks["pose_mode"] = rig.mode == "POSE"
            state["hands"] = []
            for delta in ((-.24, -.18, -.39), (-.37, -.33, .26), (-.14, -.2, .18)):
                rig.location.y = -.75 * len(state["hands"])
                state["hands"].append(set_hand(rig, delta))
                act("capture")
            checks["unkeyed"] = not rig.animation_data or not rig.animation_data.action
            act("copy")
            act("remove")
            act("pose", "1")
            act("hold", "5")
            act("gap", "-5")
            act("ease", "LINEAR")
            act("pose", "2")
            act("ease", "EASE")
            from angelo_agent.card_host_input import release_action
            gesture = release_action(card_host._active, ("pose", "0"), ("pose", "2"))
            checks["safe_drop"] = release_action(card_host._active, ("pose", "1"), ("generate", None)) is None
            act(*gesture)
            checks["reorder"] = c.selected == 2 and c.entries[0][0]["hold"] == 5
            act("undo")
            act("redo")
            act("undo")
            checks["timing"] = c._timing() == [(0, 0), (16, 21), (42, 42)]
            act("pose", "0")
            act("recall")
            checks["recall"] = (rig.pose.bones["LeftHand"].head - Vector(state["hands"][0])).length < 1e-4
            checks["recall_travel"] = abs(rig.location.y) < 1e-5
            checks["draft_playhead"] = scene.frame_current == 0
            act("replace")
            act("pose", "2")
            capture("card")
            with bpy.context.temp_override(window=win):
                bpy.ops.ed.undo_push(message="Before connecting")
            act("generate")
            assert c.job, c.error
            state["job"], state["phase"] = c.job, "done"
            return .3
        if phase == "pose_autorig":
            capture_autorig()
            return .2
        manager = job_ui.manager()
        record = manager.record(state["job"])
        if not record or record["status"] not in TERMINAL:
            return .1
        state[phase] = record
        if phase == "cancel":
            checks["cancel"] = record["status"] == "cancelled" and sorted(bpy.data.actions.keys()) == state["actions"]
            with bpy.context.temp_override(window=win):
                make_autorig()
            state["phase"] = "pose_autorig"
            return .5
        if phase == "identical":
            c = card_host.active_card()
            if c.phase == "running":
                return .1
            rig = bpy.data.objects[state["generated"]]
            checks["blocked_identical"] = record["status"] == "failed" and bool(c.error)
            checks["draft_survived"] = c.phase == "compose" and c.dirty and len(c.entries) == 2
            checks["previous_take"] = rig.animation_data.action.name == state["autorig"]["receipt"]["action"]
            act("replace")
            act("close")
            checks["confirm_discard"] = c.closing and card_host.active_card() is c
            act("keep")
            checks["keep_draft"] = not c.closing and len(c.entries) == 2
            state["phase"] = "complete"
            finish()
            return None
        assert record["status"] == "done", record
        if phase == "autorig":
            c = card_host.active_card()
            if c.phase == "running":
                return .1
            check_autorig(scene)
            act("again")
            act("pose", "1")
            act("recall")
            checks["seek_take"] = scene.frame_current == state["bounds"][1][0]
            act("gap", "5")
            act("recall")
            checks["edited_playhead"] = scene.frame_current == state["bounds"][1][0]
            act("undo")
            checks["undo_timing"] = c._recall_frame(bpy.data.objects[state["generated"]]) == state["bounds"][1][0]
            act("remove")
            act("remove")
            act("copy")
            act("generate")
            state["job"], state["phase"] = c.job, "identical"
            return .2
        receipt = record["receipt"]
        if phase == "done":
            c = card_host.active_card()
            if c.phase == "running":
                return .1
            assert c.phase == "done"
            rig = bpy.data.objects["Artist"]
            capture("done")
            action = rig.animation_data.action
            checks["action"] = action.name == receipt["action"] and not c.dirty
            checks["markers"] = [m.frame for m in action.pose_markers] == [0, 16, 42]
            checks["saved"] = [p["frame"] for p in spec.saved(action)["poses"]] == [0, 16, 42]
            checks["ik"] = len(ik_controls.limbs(rig)) == 4
            from angelo_agent import anim_channels
            checks["ik_inputs"] = {fc.data_path for fc in anim_channels.channelbag(rig).fcurves} == {
                rig.pose.bones["IK_LeftHand"].path_from_id("location"), "location"}
            axes = {fc.array_index for fc in anim_channels.channelbag(rig).fcurves if fc.data_path == "location"}
            checks["object_axis"] = axes == {1} and abs(rig.location.x - .5) < 1e-5
            for frame, i in ((0, 0), (16, 1), (19, 1), (21, 1), (42, 2)):
                scene.frame_set(frame)
                expected = rig.parent.matrix_world @ Vector((.5, -.75 * i, 0))
                checks["location_%d" % frame] = (rig.matrix_world.translation - expected).length < 1e-4
                checks["wrist_%d" % frame] = (rig.pose.bones["LeftHand"].head - Vector(state["hands"][i])).length < 1e-4
            scene.frame_set(8)
            checks["midpoint_object"] = abs(rig.location.y + .375) < 1e-5
            checks["midpoint"] = all((rig.pose.bones["LeftHand"].head - Vector(h)).length > .03 for h in state["hands"])
            act("refine")
            between = card_host.active_card()
            checks["refine"] = (card_host.is_active("ai_inbetween") and between.span_ok() and
                                (between.first, between.last) == (21, 42) and not between.job)
            card_host.close()
            with bpy.context.temp_override(window=win):
                bpy.ops.ed.undo()
                rig = bpy.data.objects["Artist"]
                checks["undo"] = not rig.animation_data or not rig.animation_data.action
                bpy.ops.ed.redo()
                rig = bpy.data.objects["Artist"]
                checks["redo"] = rig.animation_data.action.name == receipt["action"]
                if rig.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
            state["old"] = rig.animation_data.action.name
            state["job"] = submit({"kind": "MOTION", "target": object_handle(rig),
                                   "combo": {"poses": [{"frame": 42}, {"frame": 0, "gap": 25}],
                                             "start": 5, "effects": list(spec.EFFECTS)}})["id"]
            state["phase"] = "effects"
        elif phase == "effects":
            rig = bpy.data.objects["Artist"]
            checks["kept"] = bpy.data.actions[state["old"]].use_fake_user
            checks["effects"] = bpy.data.objects[receipt["shot"]["camera"]].type == "CAMERA"
            anchor = bpy.data.objects[receipt["shot"]["camera"]].parent
            checks["effect_parent"] = anchor.parent == rig
            for frame, i in ((5, 2), (30, 0)):
                scene.frame_set(frame)
                checks["source_travel_%d" % frame] = abs(rig.location.y + .75 * i) < 1e-4
                start = rig.parent.matrix_world @ Vector((.5, -1.5, 0))
                checks["fixed_trails_%d" % frame] = (anchor.matrix_world.translation - start).length < 1e-4
                checks["source_%d" % frame] = (rig.pose.bones["LeftHand"].head - Vector(state["hands"][i])).length < 1e-4
            with bpy.context.temp_override(window=win):
                bpy.ops.object.armature_add()
                tail = bpy.context.object
                tail.name = "Tail"
                bone = tail.pose.bones[0]
                bone.rotation_mode = 'XYZ'
                bone.driver_add("location", 0).driver.expression = "0.25"
                for frame, value in ((1, .2), (21, 6.7)):
                    bone.rotation_euler.x = value
                    bone.keyframe_insert("rotation_euler", frame=frame)
                    bone.location.y = frame * .01
                    bone.keyframe_insert("location", index=1, frame=frame)
                    bone["Bend"] = float(frame)
                    bone["Switch"] = int(frame == 21)
                    for name in ("Bend", "Switch"):
                        bone.keyframe_insert('["%s"]' % name, frame=frame)
            state["job"] = submit({"kind": "MOTION", "target": object_handle(tail),
                                   "combo": {"poses": [{"frame": 1}, {"frame": 21, "ease": "LINEAR"}]}})["id"]
            state["phase"] = "chain"
        elif phase == "chain":
            tail = bpy.data.objects["Tail"]
            scene.frame_set(11)
            checks["turn"] = abs(tail.pose.bones[0].rotation_euler.x - 3.45) < 1e-5
            bone = tail.pose.bones[0]
            from angelo_agent import anim_channels
            curves = anim_channels.channelbag(tail).fcurves
            keyed = {fc.array_index for fc in curves if fc.data_path == bone.path_from_id("location")}
            checks["driver_axis"] = 0 not in keyed and abs(bone.location.x - .25) < 1e-5
            checks["free_axis"] = 1 in keyed and abs(bone.location.y - .11) < 1e-5
            checks["custom"] = abs(bone["Bend"] - 11) < 1e-4
            checks["discrete"] = bone["Switch"] == 0
            scene.frame_set(21)
            checks["switched"] = bone["Switch"] == 1
            checks["static_placement"] = all(fc.data_path != "location" for fc in curves)
            state["actions"] = sorted(bpy.data.actions.keys())
            state["job"] = submit({"kind": "MOTION", "target": object_handle(tail),
                                   "combo": {"poses": [{"frame": 1}, {"frame": 21}]}})["id"]
            manager.cancel(state["job"], by="person")
            state["phase"] = "cancel"
        return .15
    except Exception as error:
        finish(error)
        return None


bpy.app.timers.register(tick, first_interval=.25)
