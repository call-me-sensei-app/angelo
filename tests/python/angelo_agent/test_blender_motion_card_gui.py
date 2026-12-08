# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Motion from Words card in the running app: every state, in four languages, captured for review
(doc/angelo/ai_motion.rst, "The card").

Real default startup (Director with the chat) and real input for the way in: the chat bar's + menu, its Rig page and
the Motion from Words row, clicked as a person does. The machine and the models are stood in for (the card's own
code runs unchanged), so every state is reached on any machine:

* **unavailable** (no NVIDIA GPU: the missing facts as plain lines), **setup** (each licence with Read, the size,
  Built with Meta Llama 3; Download stays off until every licence is accepted, then on), **downloading** (progress),
  **download failed**, **compose** (empty, then two steps with seconds, "to the door" chosen; Make the Motion off
  while a step is empty; Keep My Key Poses with two keys inside the motion), **not a humanoid**, **no character**, **running**, **done** (the check lines) and
  **failed**;
* each in English, German, Japanese and Arabic (right to left), and the whole run again in a narrow window
  (variant ``narrow``), every capture written for the UI/UX review; the suite checks that every capture exists and
  that no state's plan is empty or wider than its region.

Run through ``run_native_suites.py --gui --include test_blender_motion_card_gui``; ``motion-card.json`` has
``success`` and the captures.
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
import qa_look  # noqa: E402
import qa_plus_menu  # noqa: E402
import qa_waits  # noqa: E402
from qa_humanoid import humanoid  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-card.json"
VARIANT = os.environ.get("ANGELO_MOTION_CARD_VARIANT", "default")
SCALES = {"scale2": 2.0, "scale4": 4.0}   # Interface scale variants: the card scrolls, never shrinks (break-it S13).
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "variant": VARIANT}
checks = state["checks"]
started = time.monotonic()
LANGUAGES = (("en_US", "en"), ("de_DE", "de"), ("ja_JP", "ja"), ("ar_EG", "ar"))
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / ("%s-%s.png" % (VARIANT, name))
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(path.name)
    return path


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_CARD", json.dumps({"success": state["success"], "phase": state["phase"],
                                            "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def chat_view():
    from angelo_agent import chat_view as cv, console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW'), cv._views.get(area.session_uid, {})


def press_rect(rect):
    import qa_input
    area, region, _ = chat_view()
    qa_input.press(window(), *qa_input.chat_point(region, rect))


def stand_ins(capable=True, installed=False):
    from angelo_agent import motion_capability as cap, motion_install, motion_models, motion_runtime
    base = OUT / "motion"
    base.mkdir(parents=True, exist_ok=True)
    motion_install.root = lambda: base
    motion_install.installed = lambda b, pack: installed
    motion_runtime.installed = lambda b, engine: installed
    motion_models.installable = lambda pack: True   # The download offered (Llama 3 pinned at its mirroring).
    if capable:
        cap.probe = lambda root: cap.Facts("win32", "amd64", 64.0, 500.0, (cap.Gpu("NVIDIA GeForce RTX 4070", 12.0,
                                                                                   (560, 94), (8, 9)),))
    else:
        cap.probe = lambda root: cap.Facts("win32", "amd64", 16.0, 30.0, ())


def plan_fits(card_name):
    """The active card has a plan inside its region (nothing drawn outside it, nothing empty)."""
    from angelo_agent import card_host
    active = card_host._active
    if active is None or active.plan is None:
        return False
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    hits = active.plan.hits
    inside = all(0 <= r[0] and r[0] + r[2] <= region.width + 1 for r, _, _ in hits)
    state.setdefault("plans", {})[card_name] = {"hits": len(hits), "region": [region.width, region.height],
                                                "scale": round(float(getattr(active.plan, "scale", 0.0)), 4)}
    return bool(hits) and inside


def show(card, phase, name, **fields):
    from angelo_agent import card_host
    for key, value in fields.items():
        setattr(card, key, value)
    card.phase = phase
    card._version += 1
    card_host.pump(lambda: True)
    for _ in range(3):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
    checks["%s_fits" % name] = plan_fits(name)
    capture(name)


def states(lang):
    """Every state of one card, in the current language."""
    from angelo_agent import card_host, motion_capability as cap, ui_kit_field as field
    card = card_host.active_card()
    if lang != "en":   # The card's own words come back in this language: a missing or stale catalogue fails here.
        from angelo_agent import motion_text as words
        from angelo_agent.ui_text import iface_
        checks["%s_card_words_translated" % lang] = all(
            iface_(getattr(words, n)) != getattr(words, n) for n in ('TITLE', 'GENERATE', 'ADD_STEP', 'STEPS'))
    show(card, "unavailable", "%s-unavailable" % lang,
         verdict=cap.assess("kimodo", cap.probe(""), {"kimodo": 17.6}))
    show(card, "setup", "%s-setup-none-accepted" % lang, accepted={})
    from angelo_agent import motion_models
    show(card, "setup", "%s-setup-accepted" % lang,
         accepted={l.id: "2026-11-27T00:00:00Z" for l in motion_models.pack_licences("kimodo")})

    class Fake:   # motion_setup.Setup's state, as the card reads it.
        def __init__(self, **state):
            self.state = dict({"file": "x", "error": ""}, **state)
    show(card, "downloading", "%s-downloading" % lang, setup=Fake(phase="downloading", done=6_400_000_000, total=17_600_000_000))
    show(card, "downloading", "%s-installing-runtime" % lang, setup=Fake(phase="packages", done=12, total=47))
    show(card, "downloading", "%s-verifying-runtime" % lang, setup=Fake(phase="verifying", done=0, total=0))
    show(card, "download_failed", "%s-download-failed" % lang, error="offline", setup=None)
    show(card, "download_failed", "%s-download-busy" % lang, error="busy", setup=None)
    show(card, "confirm_remove", "%s-confirm-remove" % lang, error="")
    show(card, "removing", "%s-removing" % lang)
    show(card, "compose", "%s-compose-empty" % lang, error="", humanoid=True,
         steps=[[field.FieldState(text="", editing=True), 4]])
    show(card, "compose", "%s-compose-two-steps" % lang, steps=[
        [field.FieldState(text="a person walks to the door", editing=False), 4],
        [field.FieldState(text="a person waves with the right hand", editing=True), 3]], _where_choice="reach")
    rig = bpy.data.objects["Hero"]
    if rig.animation_data is None or rig.animation_data.action is None:   # Two key poses inside the motion.
        for frame in (1, 60):
            rig.pose.bones["Hero_Hips"].location = (0.0, 0.0, -0.02 * frame)
            rig.pose.bones["Hero_Hips"].keyframe_insert("location", frame=frame)
    bpy.context.scene.frame_set(1)
    show(card, "compose", "%s-compose-keep-poses" % lang, keep_poses=True)
    checks["%s_keeps_two_key_poses" % lang] = card.pose_keys(rig)[3] == [1, 60]
    card.keep_poses = False
    show(card, "compose", "%s-compose-not-humanoid" % lang, humanoid=False)
    saved_rig = card.rig
    show(card, "compose", "%s-compose-no-character" % lang, rig="", humanoid=True)
    card.rig = saved_rig
    record = {"status": "running", "progress": 0.42}
    show(card, "running", "%s-running" % lang, record=record)
    receipt = {"action": "Hero motion: a person walks to", "checks": {
        "foot_slide": {"ok": True, "worst": 0.012, "labelled_feet": ["LeftFoot"]},
        "ground": {"ok": False, "penetration": 0.045, "float": 0.0},
        "reach": [{"distance": 0.08, "ok": True}]}}
    show(card, "done", "%s-done" % lang, record={"status": "done", "receipt": receipt})
    show(card, "failed", "%s-failed" % lang, record={"status": "failed", "reason": "out_of_memory: CUDA out of memory"})
    card.phase = "compose"


def tick():
    from angelo_agent import card_host, director
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            if VARIANT in SCALES:
                state["scale_token"] = qa_look.apply(scale=SCALES[VARIANT])   # Put back as found at the end.
            stand_ins(capable=True, installed=True)
            names = {role: "Hero_" + role for role in ROLES}
            hero = humanoid("Hero", names, 1.7, 40, clavicles=True, root=False)
            door = bpy.data.objects.new("Door", None)
            bpy.context.scene.collection.objects.link(door)
            door.location = (3, -4, 0)
            for obj in bpy.context.view_layer.objects:
                obj.select_set(obj in (hero, door))
            bpy.context.view_layer.objects.active = hero
            if VARIANT != "default":
                # The + menu's way in is the default window's proof; at 900 x 760 the Rig tile is below the menu's
                # fold (a person scrolls; qa_plus_menu reaches only rows inside a page), so this run opens the card
                # by its operator, on the same selection, to review the card's narrow layout.
                with bpy.context.temp_override(window=window()):
                    bpy.ops.angelo.ai_motion()
                state["phase"] = "card"
                return .8
            rect = next((r for r, a, v in chat_view()[2].get("hits", []) if a == "attach"), None)
            if rect is not None:
                press_rect(rect)
            state["phase"] = "plus"
            return .6
        if phase == "plus":
            view = chat_view()[2]
            if not qa_plus_menu.is_open(view):
                assert time.monotonic() - started < 60, "the + menu never opened"
                return .3
            kind, rect = qa_plus_menu.step(view, "popup_add_open", "ai_motion")
            state.setdefault("plus_steps", []).append([round(time.monotonic() - started, 2), kind])
            if kind == "missing":
                state["plus_missing"] = qa_plus_menu.miss(view, "popup_add_open", "ai_motion")
            if kind in ("open", "back", "scroll", "scroll_up", "wait"):
                if rect is not None and kind in ("scroll", "scroll_up"):   # A short window: the row is below.
                    import qa_input
                    x, y = qa_input.chat_point(chat_view()[1], rect)
                    wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
                    for value in ('PRESS', 'RELEASE'):
                        window().event_simulate(type=wheel, value=value, x=x, y=y)
                elif rect is not None and kind in ("open", "back"):
                    press_rect(rect)
                assert time.monotonic() - started < 90, "the row never came: " + kind
                return .4
            capture("plus-menu-rig-page")
            checks["the_rig_page_lists_motion_from_words"] = kind == "click"
            if kind == "click":
                press_rect(rect)
            state["phase"] = "card"
            return .8
        if phase == "card":
            if not (card_host.is_active("ai_motion") and card_host._active.plan is not None):
                assert time.monotonic() - started < 120, "the card never opened"
                return .2
            card = card_host.active_card()
            if card.phase == "checking":
                return .2
            checks["opens_on_the_selected_rig_and_its_destination"] = card.rig == "Hero" and \
                card.where_kind == "reach" and card.where == "Door"
            checks["opens_ready_when_installed"] = card.phase == "compose"
            for code, lang in LANGUAGES:
                with qa_look.look(language=code):   # Back to the run's own language after each (qa_look).
                    states(lang)
            if VARIANT in SCALES:
                qa_look.restore(state["scale_token"])
            scales = [p["scale"] for p in state.get("plans", {}).values() if p.get("scale")]
            checks["no_state_shrinks_below_the_interface_scale"] = bool(scales) and min(scales) >= max(scales) - 1e-3
            missing = [name for name in state["screenshots"] if not (OUT / name).exists()]
            checks["every_capture_written"] = not missing and len(state["screenshots"]) >= 18 * len(LANGUAGES)
            if VARIANT == "default" and "the_rig_page_lists_motion_from_words" not in checks:
                checks["the_rig_page_lists_motion_from_words"] = False
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402,F401
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
