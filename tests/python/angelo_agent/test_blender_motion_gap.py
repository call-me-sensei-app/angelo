# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert a guide, regenerate one side twice on the real card and reopen it. The worker supplies a fixture walk.
The worker's conditioning tensors are checked separately in test_native_motion_inbetween."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import traceback
from pathlib import Path

import bpy
from angelo_agent import anim_channels, card_host, motion_combo_spec as spec, product_env

import qa_boot
from motion_gui_jobs import build_scene, stand_ins

product_env.clear("DISABLE_DEFAULT_CHAT")
OUT = Path(os.environ["ANGELO_QA_DIR"])
FILE = str(OUT / "gap.blend")
bpy.context.preferences.use_preferences_save = False
checks = {}
report = {"phase": "start", "checks": checks}
outside = {}


def act(action, value=None, refused=False):
    card = card_host.active_card()
    card.act(action, value, card_host.Host(card_host._active))
    assert bool(card.error) == refused, (action, card.error)


def test_pose(scene, rig, frame):
    """World points include the armature's travel, all limbs and edited channels."""
    scene.frame_set(int(frame), subframe=frame - int(frame))
    return [rig.matrix_world @ b.head for b in rig.pose.bones]


def unchanged(scene, rig, reference):
    return max((v - w).length for f, row in reference.items()
               for v, w in zip(row, test_pose(scene, rig, f))) < .0001


def screenshot(name):
    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    bpy.ops.screen.screenshot(filepath=str(OUT / (name + ".png")))


def start(scene):
    stand_ins(OUT)
    scene.render.fps = 24
    hero, _ = build_scene()
    hero.select_set(True)
    bpy.context.view_layer.objects.active = hero
    bpy.ops.ed.undo_push(message="Walk")
    bpy.ops.angelo.motion_combo()


def compose(scene):
    card = card_host.active_card()
    for f in (1, 25, 40):
        scene.frame_set(f)
        act("capture")
    for step in [5] * 6 + [1] * 3:
        act("gap", str(step))
    checks["timing"] = card._timing() == [(1, 1), (25, 25), (73, 73)]
    scene.frame_set(49)
    act("insert", "48", refused=True)
    checks["stale_playhead"] = len(card.entries) == 3
    act("insert", "49")
    checks["draft"] = card._timing() == [(1, 1), (25, 25), (49, 49), (73, 73)]
    act("undo")
    checks["undo_draft"] = card._timing() == [(1, 1), (25, 25), (73, 73)]
    act("redo")
    checks["redo_draft"] = len(card.entries) == 4
    act("undo")
    act("generate")


def key_pose(scene, rig):
    card = card_host.active_card()
    # A hand edit outside the selected gap must survive both inserting and rerolling.
    curve = next(fc for fc in anim_channels.channelbag(rig).fcurves if fc.data_path.endswith(".location")
                 and fc.array_index == 2)
    curve.keyframe_points.insert(9, -.215)
    outside.update({n / 2: test_pose(scene, rig, n / 2) for n in range(2, 51)})
    scene.frame_set(49)
    hips = rig.pose.bones["Hero_Hips"]
    hips.location.x += .14
    bpy.context.view_layer.update()
    report["guide"] = hips.location.x
    report["original"] = rig.animation_data.action.name
    screenshot("key")
    act("insert", "49")
    assert card.phase == "running", card.phase


def verify_insert(scene, rig):
    card = card_host.active_card()
    action = rig.animation_data.action
    checks["original_kept"] = bpy.data.actions[report["original"]].use_fake_user
    checks["edit_survived"] = unchanged(scene, rig, outside)
    checks["keyed"] = card._timing() == [(1, 1), (25, 25), (49, 49), (73, 73)]
    checks["new_marker"] = sorted(m.frame for m in action.pose_markers) == [1, 25, 49, 73]
    outside.update({n / 2: test_pose(scene, rig, n / 2) for n in range(98, 147)})
    scene.frame_set(49)
    checks["guide"] = abs(rig.pose.bones["Hero_Hips"].location.x - report["guide"]) < 1e-5
    report["key_action"] = action.name
    screenshot("split")
    act("refine")


def cycle(scene, rig, stage):
    card = card_host.active_card()
    if not card or card.phase in {"checking", "running"}:
        return False
    if stage == "fill":
        assert card.phase == "compose", card.phase
        act("frame", "last:1")
        act("around")
        checks["range_locked"] = (card.first, card.last) == (25, 49)
        screenshot("range")
        act("generate")
        assert card.phase == "running"
        report["phase"] = "filled"
        return False
    assert card.phase == "done", (stage, card.phase, card.record)
    receipt = card.record["receipt"]
    if stage == "connected":
        key_pose(scene, rig)
        report["phase"] = "inserted"
    elif stage == "inserted":
        checks["receipt"] = receipt["inserted"] == 49
        verify_insert(scene, rig)
        report["phase"] = "fill"
    elif stage in {"filled", "rerolled"}:
        index = int(stage == "rerolled")
        checks[stage + "_selection"] = receipt["between"] == [25, 49] and receipt["seed"] == index
        checks[stage + "_outside"] = unchanged(scene, rig, outside)
        checks[stage + "_retained"] = rig.animation_data.action[spec.gap_seed_key(25, 49)] == index
        if not index:
            report["first_fill"] = receipt["action"]
            screenshot("reroll")
            act("again")
            assert card.phase == "running", card.phase
            report["phase"] = "rerolled"
        else:
            checks["take_kept"] = bpy.data.actions[report["first_fill"]].use_fake_user
            act("edit_gap")
            editing = card_host.active_card()
            checks["back_to_gap"] = (card_host.is_active("motion_combo") and len(editing.entries) == 4 and
                                     editing.selected == 2 and editing._gap(editing._timing()) == (25, 49))
            card_host.close()
            bpy.ops.ed.undo()
            checks["undo"] = bpy.data.objects["Hero"].animation_data.action.name == report["first_fill"]
            bpy.ops.ed.redo()
            checks["redo"] = bpy.data.objects["Hero"].animation_data.action.name == receipt["action"]
            bpy.ops.wm.save_as_mainfile(filepath=FILE, compress=True)
            report["phase"] = "resume"
            bpy.ops.wm.open_mainfile(filepath=FILE, use_scripts=False)
    return False


def tick():
    try:
        phase = report["phase"]
        if phase == "start" and not qa_boot.started():
            return .2
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
            scene = bpy.context.scene
            if phase == "start":
                start(scene)
                report["phase"] = "compose"
            elif phase == "compose":
                compose(scene)
                report["phase"] = "connected"
            elif phase == "resume":
                rig = bpy.data.objects["Hero"]
                checks["reopened"] = unchanged(scene, rig, outside)
                bpy.context.view_layer.objects.active = rig
                bpy.ops.angelo.motion_combo()
                report["phase"] = "load"
            elif phase == "load":
                act("load")
                act("pose", "2")
                checks["four_poses"] = len(card_host.active_card().entries) == 4
                act("refine")
                card = card_host.active_card()
                checks["next_variation"] = (card.first, card.last, card.seed) == (25, 49, 2)
                card_host.close()
                report["phase"] = "complete"
            else:
                cycle(scene, bpy.data.objects["Hero"], phase)
        if report["phase"] != "complete":
            return .25
        report["success"] = all(checks.values())
    except Exception as error:
        report["error"] = "".join(traceback.format_exception(error))[-3500:]
        report["success"] = False
    (OUT / "motion-gap.json").write_text(json.dumps(report, indent=2))
    print("ANGELO_MOTION_GAP", report, flush=True)
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=.25, persistent=True)
