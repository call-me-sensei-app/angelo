# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Both motion packs set up from Angelo's mirror through their cards, then a long motion onto a control rig, in the
running app on an NVIDIA GPU (doc/angelo/ai_motion.rst, "Measurement"). Nothing is a stand-in.

``ANGELO_MOTION_DIR`` must be an EMPTY folder: the suite refuses one where either pack or its runtime is already
installed, so the download it proves really happens.

* **Setup, per card** (Motion from Words: the ``kimodo`` pack; In-between: ``motionbricks``): the card opens on the
  selected rig after the real capability check, in its setup state. Its drawn plan names every licence of the pack
  (title and plain summary) with Read, and "Built with Meta Llama 3" where a licence asks for it; Download is off. Each
  licence is accepted by a click on its checkbox (real input); Download comes on and is clicked. The pack downloads
  from the mirror (every file's size and SHA-256 checked by ``motion_install``) with the private runtime, and the card
  reaches its compose state. On disk: the manifest records the pack complete with each licence accepted, and each
  licence's notice file exists with its text. Captured before acceptance, after it, while downloading and when ready.
* **A long control rig**: a generated Rigify rig (IK, as it generates) gets "a person walks forward" (8 s) then "a
  person walks in a circle" (6 s) at 24 fps: 336 frames, more than 300 (until 2.2.0's v6 the playback measured at
  most 300 of them). The job ends done, its receipt's match says every keyed frame was measured and played within the
  match, its published keys are exactly the measured frames, and this suite measures again on every frame of the
  person's rig playing the new action: the job's own measure (motion_control_bake.frame_errors) and an independent one
  in the world (motion_control_qa.world_check: metres, full turns, IK planes).

Run through ``run_native_suites.py --gui --allow-live --include test_blender_motion_setup_live``;
``motion-setup-live.json`` has ``success``, the captures and the timings.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from qa_humanoid import humanoid  # noqa: E402
import motion_control_qa as qa  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-setup-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-setup-live.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "timings": {}}
checks = state["checks"]
started = time.monotonic()
LIMIT_S = 3600   # Two packs from the mirror (about 18 GB) and a 14 s motion.
CARDS = (("ai_motion", "kimodo"), ("ai_inbetween", "motionbricks"))
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
CAUGHT = {}


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / ("setup-%s.png" % name)
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(path.name)


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_SETUP_LIVE", json.dumps({"success": state["success"], "phase": state["phase"],
                                                "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def card_region():
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    return area, next(r for r in area.regions if r.type == 'WINDOW'), active


def drawn():
    """(every text the card's laid-out plan draws, joined; {action: [value]} of the controls a press reaches: a
    disabled button has no hit)."""
    _, _, active = card_region()
    texts = [op[1] for op in active.plan.ops if op[0] in ("text", "mono")]
    texts += [op[2] for op in active.plan.ops if op[0] == "button"]
    controls = {}
    for _rect, action, value in active.plan.hits:
        controls.setdefault(action, []).append(value)
    return " ".join(" ".join(texts).split()), controls


def press(action, value):
    """A real click at the centre of the card's control (action, value), where the draw puts it."""
    import qa_hit
    import qa_input
    _, region, active = card_region()
    rect = next(r for r, a, v in reversed(active.plan.hits) if a == action and v == value)
    qa_input.press(window(), *qa_hit.ipoint(qa_hit.CARD, region, rect))


def setup_checks(card_name, pack):
    from angelo_agent import motion_models
    from angelo_agent.ui_text import iface_
    text, controls = drawn()
    licences = motion_models.pack_licences(pack)
    checks["%s_lists_every_licence" % pack] = set(controls.get("accept", ())) == {l.id for l in licences}
    checks["%s_every_licence_has_read" % pack] = set(controls.get("read", ())) == {l.id for l in licences}
    checks["%s_licence_titles_and_summaries_shown" % pack] = all(
        l.title in text and " ".join(iface_(l.summary).split())[:40] in text for l in licences)
    checks["%s_attributions_shown" % pack] = all(l.attribution in text for l in licences if l.attribution)
    state.setdefault("drawn", {})[pack] = text[:4000]
    return "download" in controls


def on_disk(pack):
    from angelo_agent import motion_install, motion_models, motion_runtime
    base = motion_install.root()
    manifest = motion_install.read_manifest(base).get("packs", {}).get(pack, {})
    licences = motion_models.pack_licences(pack)
    checks["%s_installed_with_its_runtime" % pack] = motion_install.installed(base, pack) and \
        motion_runtime.installed(base, pack)   # Each pack's engine has its name (motion_engine.WORKERS).
    checks["%s_acceptance_recorded" % pack] = manifest.get("complete") is True and \
        set(manifest.get("accepted", {})) == {l.id for l in licences}
    notices = {l.id: motion_install.models_dir(base) / ("NOTICE-%s.txt" % l.id) for l in licences if l.notice}
    checks["%s_notices_installed" % pack] = all(p.is_file() and l.notice in p.read_text(encoding="utf-8")
                                                for l in licences if l.notice for p in [notices[l.id]])


def catch_matches():
    from angelo_agent import motion_control_transfer as transfer
    real = transfer.matches_steps

    def caught(plan, desired, frames, baked):
        CAUGHT.update(plan=plan, desired=desired, frames=frames, baked=baked)
        return (yield from real(plan, desired, frames, baked))
    transfer.matches_steps = caught


def every_frame(rig):
    """The job's own measure (``frame_errors``) at every frame it measured, run again here on the rig as the job left
    it (``motion_control_qa.job_measure``)."""
    return qa.job_measure(rig, CAUGHT)


def capture_rig(rig, frames):
    """The 3D view framed on ``rig`` (the startup cube hidden), captured at each of ``frames``, for looking at it."""
    scene = bpy.context.scene
    keep = scene.frame_current
    cube = bpy.data.objects.get("Cube")
    if cube is not None:
        cube.hide_set(True)
    area = next(a for a in window().screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for frame in frames:
        scene.frame_set(frame)
        for obj in scene.objects:
            obj.select_set(obj == rig)
        bpy.context.view_layer.objects.active = rig
        with bpy.context.temp_override(window=window(), area=area, region=region):
            bpy.ops.view3d.view_selected()
        capture("long-control-rig-frame-%d" % frame)
    scene.frame_set(keep)


def submit(arguments):
    from angelo_agent import job_host, job_ui, ui
    controller = ui.get_controller()
    request, runner = job_host._admit(controller, window(), arguments, person=True)
    return job_ui.manager().submit(controller.state["id"], "", request, runner)


def tick():
    from angelo_agent import card_host, motion_install, motion_runtime
    phase = state["phase"]
    try:
        assert time.monotonic() - started < LIMIT_S * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not qa_boot.started():
                return .3
            base = motion_install.root()
            assert base is not None, "set ANGELO_MOTION_DIR to an empty folder"
            assert not base.exists() or not any(base.iterdir()), \
                "ANGELO_MOTION_DIR is not empty: this suite proves the download from the mirror; give it an empty one"
            bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 24, 1.0
            hero = humanoid("Hero", {r: "Hero_" + r for r in ROLES}, 1.7, 40, clavicles=True, root=False)
            for frame in (1, 30):   # Two keyed poses, so the In-between card opens on an animated rig.
                hero.pose.bones["Hero_Hips"].location = (0.0, 0.0, 0.01 * frame)
                hero.pose.bones["Hero_Hips"].keyframe_insert("location", frame=frame)
            for obj in bpy.context.view_layer.objects:
                obj.select_set(obj == hero)
            bpy.context.view_layer.objects.active = hero
            state["cards"], state["phase"] = list(CARDS), "open"
            return .3
        if phase == "open":
            card_name, pack = state["cards"][0]
            with bpy.context.temp_override(window=window()):
                getattr(bpy.ops.angelo, card_name)()
            state["phase"], state["t_card"] = "setup", time.monotonic()
            return .5
        card_name, pack = state["cards"][0] if state.get("cards") else (None, None)
        if phase == "setup":
            if not (card_host.is_active(card_name) and card_host._active.plan is not None):
                return .3
            card = card_host.active_card()
            if card.phase == "checking":
                return .3
            checks["%s_opens_in_setup" % pack] = card.phase == "setup"
            if card.phase != "setup":
                state["%s_phase" % pack] = card.phase
                raise AssertionError("%s opened in %s, not setup" % (card_name, card.phase))
            if "accept" not in drawn()[1] and time.monotonic() - state["t_card"] < 30:
                return .3   # The phase changed; wait for the draw of it (the plan is laid out at the next redraw).
            download = setup_checks(card_name, pack)
            checks["%s_download_off_before_accepting" % pack] = not download
            capture("%s-licences" % pack)
            state["to_accept"], state["phase"] = list(drawn()[1].get("accept", ())), "accepting"
            return .3
        if phase == "accepting":   # One click per checkbox, each after the card redrew from the last.
            if state.get("clicked"):   # Download stays off until the last licence is accepted.
                partial = bool(state["to_accept"])
                state.setdefault("partial_download", []).append("download" in drawn()[1])
                if partial and state["partial_download"][-1]:
                    checks["%s_download_off_until_every_licence" % pack] = False
            if state["to_accept"]:
                press("accept", state["to_accept"].pop(0))
                state["clicked"] = True
                return .8
            checks.setdefault("%s_download_off_until_every_licence" % pack, True)
            state["clicked"], state["phase"] = False, "accepted"
            return .6
        if phase == "accepted":
            checks["%s_download_on_once_accepted" % pack] = "download" in drawn()[1]
            capture("%s-accepted" % pack)
            press("download", None)
            state["phase"], state["t_download"] = "downloading", time.monotonic()
            return 1.0
        if phase == "downloading":
            card = card_host.active_card()
            if card.phase == "downloading":
                if "shot_%s" % pack not in state and time.monotonic() - state["t_download"] > 20:
                    state["shot_%s" % pack] = True
                    capture("%s-downloading" % pack)
                return 2.0
            state["timings"]["%s_setup_s" % pack] = round(time.monotonic() - state["t_download"], 1)
            checks["%s_ready_after_download" % pack] = card.phase == "compose"
            state["%s_error" % pack] = getattr(card, "error", "")
            capture("%s-ready" % pack)
            on_disk(pack)
            card_host.close()
            state["cards"].pop(0)
            state["phase"] = "open" if state["cards"] else "rigify"
            return .5
        if phase == "rigify":
            import motion_job_harness as harness
            from angelo_agent.scene_queries import object_handle
            bpy.ops.object.mode_set(mode='OBJECT') if bpy.context.mode != 'OBJECT' else None
            rig, _ = harness.generate_rigify()
            for obj in bpy.context.view_layer.objects:
                obj.select_set(obj == rig)
            bpy.context.view_layer.objects.active = rig
            catch_matches()
            state["t_job"] = time.monotonic()
            state["job"] = submit({"kind": "MOTION", "target": object_handle(rig), "seed": 0,
                                   "segments": [{"text": "a person walks forward", "seconds": 8},
                                                {"text": "a person walks in a circle", "seconds": 6}]})["id"]
            state["rig"], state["phase"] = rig.name, "long"
            return 1.0
        if phase == "long":
            from angelo_agent import job_ui
            from angelo_agent.job_store import TERMINAL
            record = job_ui.manager().record(state["job"])
            if record is None or record["status"] not in TERMINAL:
                return 1.0
            receipt = record.get("receipt") or {}
            state["timings"]["long_job_s"] = round(time.monotonic() - state["t_job"], 1)
            state["long"] = {"status": record["status"], "reason": record.get("reason"), "match": receipt.get("match"),
                             "frames": receipt.get("frames"), "timing": receipt.get("timing")}
            checks["long_job_done"] = record["status"] == "done"
            baked = CAUGHT.get("baked") or {}
            match = receipt.get("match") or {}
            checks["long_336_frames_keyed_measured_and_played"] = (
                baked.get("frames") == 336 and match.get("frames_measured") == 336 and match.get("frames_played") == 336
                and qa.key_times(bpy.data.objects[state["rig"]]) == [float(f) for f in CAUGHT.get("frames", ())])
            if record["status"] == "done" and CAUGHT:
                measured = every_frame(bpy.data.objects[state["rig"]])
                state["long"]["every_frame"] = measured
                checks["long_every_frame_within_the_match"] = measured["within"]
                world = qa.world_check(bpy.data.objects[state["rig"]], CAUGHT["plan"], CAUGHT["desired"])
                state["long"]["world"] = world   # Independent: world metres, full turns and IK planes, every key.
                checks["long_every_key_within_1cm_1deg_and_its_planes_in_the_world"] = (
                    world["frames"] == 336 and not world["missing"] and world["worst_m"] <= 0.01 + 1e-6 and
                    world["worst_deg"] <= 1.0 + 1e-6 and world["worst_plane_deg"] <= 1.0 + 1e-6)
            if record["status"] == "done" and CAUGHT:   # The motion's first, middle and last frames.
                frames = CAUGHT["frames"]
                capture_rig(bpy.data.objects[state["rig"]],
                            (int(frames[0]), int(frames[len(frames) // 2]), int(frames[-1])))
            checks["every_capture_written"] = all((OUT / n).exists() for n in state["screenshots"])
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .3


import qa_input  # noqa: E402,F401
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
