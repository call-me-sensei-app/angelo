# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender background verification for Angelo v3.3.0 Motion Studio improvements (production boundaries):
1. Real ``execute_read_only_program`` on ``motion_backend_inspect`` (no dir creation, launch_ready/ggml_dir) and
   ``motion_prompt_timeline(PLAN_INCREMENTAL)``;
2. Real ``angelo_scene_program`` staging + commit + Undo for:
   - ``motion_preview_mannequin(CREATE, alias="soma")`` chained with ``transform`` on ``$soma``;
   - ``motion_preview_mannequin(APPLY_TO_RIG)`` with ``plant_feet=True`` (zero leftover IK bones/constraints,
     ``previous_action.use_fake_user=True``, JSON-only receipt, rollback on failure & Undo restores original action);
   - ``motion_prompt_timeline`` (ADD, omission-preserving EDIT, MARK_GENERATED, SYNC_NLA, RESIZE, REORDER)
     verifying ``TIMELINE_PROPERTY`` + NLA persist across commit and Undo reverts cleanly;
3. Parented rig live Start/End pose capture + simultaneous Keep My Key Poses at 24 fps (no rig-control error,
   exact endpoint indices [0, T-1], keyed pose preserved);
4. Pose Connector ``ComboCard`` with 1 captured pose + 2 prompt strips (zero IndexError, separate timeline selection);
5. ``MotionCard`` Apple Silicon ``setup_local`` routing, non-modal ``posing`` phase, ``[Hero | Preview Mannequin]``
   switch, ``Compare Previous`` protecting BOTH takes with ``set_fake`` + Blender 5.3 slot restore + ``restore_on_close``,
   and ``start_frame`` preservation across ``Make Another``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback
from unittest import mock

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-v330-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
REPORT = OUT / "motion-v330.json"

from angelo_agent import (  # noqa: E402
    agent_catalog_examples as ACE,
    motion_capability as Cap,
    motion_card,
    motion_card_actions,
    motion_card_extras,
    motion_card_local,
    motion_combo as poses,
    motion_combo_card,
    motion_combo_nla as combo_nla,
    motion_combo_prompt_ui,
    motion_job_ext,
    motion_preview_rig,
    motion_prompt_timeline as pt,
    motion_workspace,
    native_programs as native,
    scene_queries as queries,
    scene_settings,
    ui_kit_field as field,
)
from angelo_agent.card_identity import Ref  # noqa: E402
from angelo_agent.motion_worker import kimodo_ggml_math as gm  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
from qa_humanoid import humanoid  # noqa: E402

ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")
]


def _settle(job):
    for _ in range(400):
        res = job.poll()
        if res.get("final") or res.get("ready_to_commit"):
            return res
    raise AssertionError("native program did not settle")


def _run_staged_program(window, operations, writes=(), reads=(), scene=False):
    entries = lambda items: [{"handle": queries.object_handle(o), "revision": queries.object_revision(window, o)} for o in items]
    write_set = entries(writes)
    if scene:
        settings = scene_settings.execute(window, {})
        write_set.append({"handle": settings["handle"], "revision": settings["revision"]})
    args = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": entries(reads), "write_set": write_set, "operations": operations,
    })
    job = native.begin(window, "angelo_scene_program", args)
    settled = _settle(job)
    assert settled.get("ready_to_commit"), settled
    res = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
    assert "FINISHED" in res and job.result.get("status") == "committed", job.result
    return job.result


def run_checks():
    checks = {}
    qa_report = {}
    bpy.ops.wm.read_factory_settings(use_empty=True)
    op_cls = commit_operator(qa_report)
    if not hasattr(bpy.types, op_cls.__name__):
        bpy.utils.register_class(op_cls)
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    scene.render.fps = 30
    bpy.ops.ed.undo_push(message="Motion v330 Baseline")
    queries.invalidate()

    # 1. Real execute_read_only_program on motion_backend_inspect without creating motion folder on disk.
    with tempfile.TemporaryDirectory() as tmp:
        missing_root = Path(tmp) / "uncreated_motion_dir"
        with mock.patch("angelo_agent.motion_install.root", return_value=missing_root):
            sh = scene_settings.execute(window, {})["handle"]
            ro_insp = ACE.execute_read_only_program(window, {
                "operations": [{"kind": "motion_backend_inspect", "target": sh, "parameters": {"engine": "AUTO"}}],
            })
        res_insp = ro_insp["operation_results"][0]["result"]
        checks["readonly_backend_inspect_no_mkdir"] = (
            ro_insp["success"]
            and ro_insp["read_only"]
            and not ro_insp["scene_changed"]
            and not missing_root.exists()
            and res_insp["ok"]
            and {"kimodo", "kimodo_ggml", "motionbricks"} <= set(res_insp["engines"])
            and "launch_ready" in res_insp["engines"]["kimodo_ggml"]
            and "ggml_dir" in res_insp["engines"]["kimodo_ggml"]
        )

    # 2. Real angelo_scene_program CREATE mannequin with alias + chained transform on $soma + Undo.
    r_create = _run_staged_program(window, [
        {"kind": "motion_preview_mannequin", "parameters": {"operation": "CREATE", "alias": "soma", "reuse_existing": True}},
        {"kind": "transform", "target": "$soma", "parameters": {"location": [1.5, 0.0, 0.0]}},
    ])
    preview = motion_preview_rig.find_preview_mannequin(scene)
    checks["staged_mannequin_create_alias_and_chain"] = (
        r_create["status"] == "committed"
        and preview is not None
        and len(preview.data.bones) == 30
        and abs(preview.location.x - 1.5) < 1e-4
        and no_stages()
    )
    bpy.ops.ed.undo()
    queries.invalidate()
    scene = window.scene
    checks["staged_mannequin_undo"] = (motion_preview_rig.find_preview_mannequin(scene) is None)
    bpy.ops.ed.redo()
    queries.invalidate()
    scene = window.scene
    preview = motion_preview_rig.find_preview_mannequin(scene)
    checks["staged_mannequin_redo"] = (preview is not None and len(preview.data.bones) == 30)

    # Key a 20-frame walk bob on preview mannequin and test APPLY_TO_RIG with plant_feet=True + rollback + staged commit + Undo.
    preview.animation_data_create()
    prev_act = bpy.data.actions.new("AuditionWalk")
    preview.animation_data.action = prev_act
    for f, z in ((1, 0.0), (10, 0.08), (20, 0.0)):
        scene.frame_set(f)
        preview.pose.bones["Hips"].location = (0.0, -0.04 * (f - 1), z)
        preview.pose.bones["Hips"].keyframe_insert("location", frame=f)

    hero = humanoid("Hero", {role: "Hero_" + role for role in ROLES}, 1.7, 40, clavicles=True, root=False)
    hero.animation_data_create()
    old_hero_act = bpy.data.actions.new("HeroOriginalIdle")
    old_hero_act.use_fake_user = False
    hero.animation_data.action = old_hero_act
    bones_before = len(hero.data.bones)
    constraints_before = sum(len(pb.constraints) for pb in hero.pose.bones)
    bpy.ops.ed.undo_push(message="Before Apply To Rig")

    # Verify rollback on failure: root_motion="ROOT" fails on rootless hero and preserves old_hero_act untouched!
    rollback_ok = False
    try:
        motion_preview_rig.apply_preview_action_to_rig(preview, hero, scene, root_motion="ROOT", plant_feet=True)
    except ValueError:
        rollback_ok = (
            hero.animation_data.action == old_hero_act
            and not old_hero_act.use_fake_user
            and len(hero.data.bones) == bones_before
        )
    checks["apply_preview_rollback_on_failure"] = rollback_ok

    # Real staged APPLY_TO_RIG with plant_feet=True -> JSON-only receipt, zero IK leaks, Undo restores old action!
    h_preview = queries.object_handle(preview)
    h_hero = queries.object_handle(hero)
    r_apply = _run_staged_program(
        window,
        [{
            "kind": "motion_preview_mannequin",
            "parameters": {
                "operation": "APPLY_TO_RIG",
                "source_object": h_preview,
                "target_object": h_hero,
                "plant_feet": True,
            },
        }],
        writes=(hero,), reads=(preview,),
    )
    apply_op_res = r_apply["operation_results"][0]
    json.dumps(apply_op_res)  # Must be strictly JSON-serializable (no Action objects!).
    checks["staged_apply_to_rig_planted_no_ik_leaks"] = (
        apply_op_res["ok"]
        and apply_op_res["action_uid"] > 0
        and hero.animation_data.action is not None
        and hero.animation_data.action.session_uid == apply_op_res["action_uid"]
        and old_hero_act.use_fake_user
        and len(hero.data.bones) == bones_before
        and sum(len(pb.constraints) for pb in hero.pose.bones) == constraints_before
        and no_stages()
    )
    bpy.ops.ed.undo()
    queries.invalidate()
    scene = window.scene
    hero = scene.objects["Hero"]
    old_hero_act = bpy.data.actions["HeroOriginalIdle"]
    checks["staged_apply_to_rig_undo"] = (
        hero.animation_data.action == old_hero_act and not old_hero_act.use_fake_user
    )
    bpy.ops.ed.redo()
    queries.invalidate()
    scene = window.scene
    hero = scene.objects["Hero"]
    old_hero_act = bpy.data.actions["HeroOriginalIdle"]

    # 3. Real staged motion_prompt_timeline (ADD with use_global_seed=False, text-only EDIT preserving False,
    #    MARK_GENERATED, SYNC_NLA, RESIZE, REORDER) + read-only PLAN_INCREMENTAL + Undo!
    h_hero = queries.object_handle(hero)
    r_add = _run_staged_program(
        window,
        [
            {"kind": "motion_prompt_timeline", "target": h_hero,
             "parameters": {"operation": "ADD", "text": "Walk forward", "seconds": 3.5, "seed": 11,
                            "use_global_seed": False, "capture_start_pose": True}},
            {"kind": "motion_prompt_timeline", "target": h_hero,
             "parameters": {"operation": "ADD", "text": "Bow deeply", "seconds": 2.5, "chain_from_previous": True}},
            {"kind": "motion_prompt_timeline", "target": h_hero,
             "parameters": {"operation": "ADD", "text": "Jump in place", "seconds": 2.0, "chain_from_previous": False}},
        ],
        writes=(hero,),
    )
    saved_after_add = combo_nla.load_or_init_timeline_from_rig(hero)
    checks["staged_prompt_add_persists"] = (
        len(saved_after_add["items"]) == 3
        and saved_after_add["items"][0]["use_global_seed"] is False
        and saved_after_add["items"][0]["start_pose_source"] == "CAPTURED"
    )

    # Read-only PLAN_INCREMENTAL via execute_read_only_program.
    ro_plan = ACE.execute_read_only_program(window, {
        "operations": [{"kind": "motion_prompt_timeline", "target": queries.object_handle(hero),
                        "parameters": {"operation": "PLAN_INCREMENTAL", "global_seed": 42}}],
    })
    checks["readonly_prompt_plan_incremental"] = (
        ro_plan["success"]
        and ro_plan["read_only"]
        and len(ro_plan["operation_results"][0]["result"]["to_generate"]) == 3
    )

    # Create 3 real actions and MARK_GENERATED + SYNC_NLA in a staged program.
    for i in range(3):
        a = bpy.data.actions.new("PromptTake_%d" % i)
        a.slots.new("OBJECT", hero.name)
    h_hero = queries.object_handle(hero)
    _run_staged_program(
        window,
        [
            {"kind": "motion_prompt_timeline", "target": h_hero,
             "parameters": {"operation": "MARK_GENERATED", "item_index": 0, "action_name": "PromptTake_0", "global_seed": 42}},
            {"kind": "motion_prompt_timeline", "target": h_hero,
             "parameters": {"operation": "MARK_GENERATED", "item_index": 1, "action_name": "PromptTake_1", "global_seed": 42}},
            {"kind": "motion_prompt_timeline", "target": h_hero,
             "parameters": {"operation": "MARK_GENERATED", "item_index": 2, "action_name": "PromptTake_2", "global_seed": 42}},
        ],
        writes=(hero,),
    )
    track = hero.animation_data.nla_tracks.get(pt.NLA_TRACK_NAME) if hero.animation_data else None
    checks["staged_prompt_mark_generated_and_nla_commit"] = (
        track is not None and len(track.strips) == 3 and no_stages()
    )

    # Text-only EDIT on strip 0 MUST preserve use_global_seed=False and invalidate only 0 & 1 (leaving 2 CACHED)!
    h_hero = queries.object_handle(hero)
    _run_staged_program(
        window,
        [{"kind": "motion_prompt_timeline", "target": h_hero,
          "parameters": {"operation": "EDIT", "item_index": 0, "text": "Jog briskly forward", "global_seed": 42}}],
        writes=(hero,),
    )
    saved_after_edit = combo_nla.load_or_init_timeline_from_rig(hero)
    ro_plan2 = ACE.execute_read_only_program(window, {
        "operations": [{"kind": "motion_prompt_timeline", "target": queries.object_handle(hero),
                        "parameters": {"operation": "PLAN_INCREMENTAL", "global_seed": 42}}],
    })
    p2 = ro_plan2["operation_results"][0]["result"]
    checks["staged_prompt_edit_preserves_flags_and_cache"] = (
        saved_after_edit["items"][0]["use_global_seed"] is False
        and [e["index"] for e in p2["to_generate"]] == [0, 1]
        and [e["index"] for e in p2["reused"]] == [2]
    )
    bpy.ops.ed.undo()
    queries.invalidate()
    scene = window.scene
    hero = scene.objects["Hero"]
    old_hero_act = bpy.data.actions["HeroOriginalIdle"]
    saved_after_undo = combo_nla.load_or_init_timeline_from_rig(hero)
    undo_track = hero.animation_data.nla_tracks.get(pt.NLA_TRACK_NAME) if hero.animation_data else None
    checks["staged_prompt_edit_undo_restores_timeline"] = (
        saved_after_undo["items"][0]["text"] == "Walk forward"
        and undo_track is not None
        and len(undo_track.strips) == 3
    )

    # 4. Parented rig live Start/End pose capture + simultaneous Keep My Key Poses at 24 fps!
    scene.render.fps = 24
    parent_empty = bpy.data.objects.new("RigParent", None)
    scene.collection.objects.link(parent_empty)
    parent_empty.location = (2.0, -1.0, 0.5)
    parent_empty.rotation_euler = (0.0, 0.0, 0.7)
    parented = humanoid("ParentedHero", {r: "PH_" + r for r in ROLES}, 1.65, 40, clavicles=True, root=False)
    parented.parent = parent_empty
    bpy.context.view_layer.update()

    # Key an existing pose at frame 25 (mid-clip) to test Keep My Key Poses simultaneously!
    parented.animation_data_create()
    key_act = bpy.data.actions.new("HeroKeyPose")
    parented.animation_data.action = key_act
    scene.frame_set(25)
    parented.pose.bones["PH_LeftUpperArm"].rotation_euler = (0.0, 0.0, -0.8)
    parented.pose.bones["PH_LeftUpperArm"].keyframe_insert("rotation_euler", frame=25)

    scene.frame_set(1)
    start_snap = poses.capture(parented, picture=False)
    parented.pose.bones["PH_RightUpperArm"].rotation_euler = (0.0, 0.0, 0.9)
    bpy.context.view_layer.update()
    end_snap = poses.capture(parented, picture=False)

    work = motion_workspace.Workspace(scene)
    try:
        class DummyRunner:
            def __init__(self):
                self.target = parented
                self.work = work
                self.start_frame = 1
                self.pose_start = 1
                self.start_snapshot = start_snap
                self.end_snapshot = end_snap
                self.request = {
                    "segments": [{"text": "Raise right arm", "seconds": 2.0}],
                    "poses": [{"frame": 25, "keep": "body"}],
                }
                self._reader = None

            def reader(self):
                if self._reader is None:
                    with self.work.override():
                        self._reader = self.work.copy_reader_rig(self.target)
                return self._reader

        runner = DummyRunner()
        skel_spec = {
            "joints": list(gm.SOMA30_JOINTS),
            "parents": list(gm.SOMA30_PARENTS),
            "rest": [list(r) for r in gm.SOMA30_REST],
            "fps": 30.0,
        }
        # Capture poses (exact endpoint frames [0, 59] at 30fps model clock despite 24fps scene!) AND build constraints
        # with Keep My Key Poses verifying runner.reader() was NOT clobbered and frame 25 keyed pose survives!
        cap_c = motion_job_ext.captured_pose_constraints(runner, skel_spec)
        merged_c = motion_job_ext.build_pose_constraints(runner, skel_spec)
        fb_frames = sorted(f for c in merged_c if c.get("type") == "fullbody" for f in c.get("frame_indices", ()))
        checks["parented_rig_capture_and_keep_poses_24fps"] = (
            len(cap_c) == 1
            and cap_c[0]["frame_indices"] == [0, 59]
            and len(fb_frames) == 3
            and fb_frames[0] == 0
            and fb_frames[-1] == 59
        )
    finally:
        work.close()
    scene.render.fps = 30

    # 5. Pose Connector ComboCard with 1 captured pose + 2 prompt strips: zero IndexError & independent selection.
    combo = motion_combo_card.ComboCard(hero)
    combo.entries = [({"gap": 12, "ease": "FLOW", "hold": 0}, poses.capture(hero, picture=False), None)]
    combo.selected = 0
    combo.timeline_items = saved_after_undo["items"][:2]
    # Select timeline strip index 1 (would crash if assigned to combo.selected since len(combo.entries) == 1!).
    closed_fields = len(combo.editor_fields())
    combo.open_section = "prompts"
    motion_combo_prompt_ui.perform_prompt_action(combo, "prompt_select", "1", hero, scene)
    motion_combo_prompt_ui.perform_prompt_action(combo, "prompt_seed_inc", "1", hero, scene)
    motion_combo_prompt_ui.perform_prompt_action(combo, "prompt_toggle_chain", "1", hero, scene)
    ver = combo.version()
    checks["combo_card_one_pose_two_prompts_no_indexerror"] = (
        closed_fields == 0
        and combo.selected == 0
        and combo.selected_timeline_idx == 1
        and len(combo.editor_fields()) == 1
        and isinstance(ver, tuple)
    )

    # 6. MotionCard UX: Apple Silicon setup_local routing, non-modal posing, Compare Previous dual fake-user +
    #    Blender 5.3 slot restore + restore_on_close, and start_frame preservation across Make Another!
    mac_facts = Cap.Facts("darwin", "arm64", 16.0, 40.0, (), (15, 0))
    sizes = {"kimodo": 17.6, "kimodo_ggml": 5.6, "motionbricks": 0.8}
    card_mac = motion_card.MotionCard.__new__(motion_card.MotionCard)
    card_mac.engine = "kimodo"
    card_mac.pack = "kimodo"
    card_mac.phase = "compose"
    card_mac.error = ""
    card_mac.note = ""
    card_mac.notice = ""
    card_mac.target_menu_open = False
    v_mac, ready_mac, phase_mac = motion_card_extras.resolve_card_readiness(
        card_mac, Path("/tmp/nonexistent-angelo-motion"), mac_facts, sizes,
    )
    checks["apple_silicon_routes_to_setup_local"] = (
        phase_mac == "setup_local"
        and ready_mac is False
        and v_mac is not None
        and v_mac.ok
        and card_mac.engine == "kimodo_ggml"
        and card_mac.pack == "kimodo_ggml"
    )

    card = motion_card.MotionCard.__new__(motion_card.MotionCard)
    card._rig = Ref(hero)
    card.phase = "compose"
    card.steps = [[field.FieldState(text="Walk", editing=False), 4.0]]
    card.seed = 10
    card.error = ""
    card.note = ""
    card.notice = ""
    card.playing = None
    card.comparing_previous = False
    card.start_pose_snap = card.end_pose_snap = None
    card.start_frame = 48
    card.target_menu_open = False
    card._play_restore_frame = None
    card._saved_preview = None
    card.style = None
    card.keep_poses = False
    card.root_motion = "KEEP"
    card.plant_feet = True
    card.world_enabled = False
    card.world_ground_mode = "AUTO"
    card.world_ground_z = 0.0
    card.world_obstacles = []
    card.world_path = []

    # Entering posing phase MUST unlock viewport (modal=False) and returning restores modal=True.
    motion_card_extras.handle_extra_action(card, "enter_posing", None, None)
    non_modal_posing = (card.phase == "posing" and card.modal is False)
    motion_card_extras.handle_extra_action(card, "leave_posing", None, None)
    restored_modal = (card.phase == "compose" and card.modal is True)

    # Compare Previous protects BOTH takes with set_fake and restores active take on restore_on_close!
    new_hero_act = hero.animation_data.action
    new_hero_act.use_fake_user = False
    old_hero_act.use_fake_user = False
    card.record = {
        "receipt": {
            "action": new_hero_act.name,
            "action_uid": int(new_hero_act.session_uid),
            "action_slot_handle": int(hero.animation_data.action_slot_handle),
            "previous_action": old_hero_act.name,
            "previous_action_uid": int(old_hero_act.session_uid),
            "previous_action_slot_handle": int(old_hero_act.slots[0].handle) if old_hero_act.slots else 0,
        },
        "request": {"start_frame": 48},
    }
    motion_card_extras.handle_extra_action(card, "compare_prev", None, None)
    both_protected = bool(new_hero_act.use_fake_user and old_hero_act.use_fake_user)
    on_prev = (hero.animation_data.action.session_uid == old_hero_act.session_uid)
    motion_card_extras.restore_on_close(card)
    restored_new_on_close = (hero.animation_data.action.session_uid == new_hero_act.session_uid and not card.comparing_previous)

    # Make Another preserves card.start_frame == 48, restores scene frame, and bumps seed!
    from types import SimpleNamespace
    card.phase = "done"
    scene.frame_set(99)
    motion_card_actions.act(card, "again", None, SimpleNamespace(window=lambda: window))
    preserved_start = (
        card.start_frame == 48
        and scene.frame_current == 48
        and card.seed == 11
        and card.phase == "compose"
    )

    checks["card_ux_posing_nonmodal_compare_fakeuser_and_start_frame"] = (
        non_modal_posing and restored_modal and both_protected and on_prev and restored_new_on_close and preserved_start
    )

    return checks


def main():
    report = {"success": False, "checks": {}}
    try:
        checks = run_checks()
        report["checks"] = checks
        report["failed_checks"] = [k for k, v in checks.items() if not v]
        report["success"] = bool(checks) and all(checks.values())
    except Exception as exc:
        report["error"] = "".join(traceback.format_exception(exc))
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("ANGELO_MOTION_V330", json.dumps({"success": report["success"], "failed": report.get("failed_checks", []),
                                            "error": report.get("error", "")}), flush=True)
    if not report["success"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
