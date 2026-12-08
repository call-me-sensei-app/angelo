# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Fab approval card in the chat offers Approve only while its acquisition note is whole on screen (Codex review of
c20323b5aa7, MUST 3; approval_disclosure, disclosure_gate).

A short chat (its area split, an Outliner above it) shows an agent's pending Fab import (stand-in review facts: a
listing not in the person's Fab library, so its card says "Also adds it to your Fab library, accepting ..."). For every
interface scale and scroll position swept, what the window really drew (``qa_text_draws``: the glyphs submitted to
``blf.draw`` and the scissor in force) is compared with Approve's hit:

* Approve has a hit only in frames whose note was drawn whole inside the transcript's scissor;
* there are frames where the note is partly scrolled out while the Approve button is on screen: there a real click on
  the drawn button and Return on an Approve focused by Tab approve nothing, and the card says to scroll;
* there are frames with the note whole on screen: there Approve is clickable and Return on it approves (the approval
  itself is a stand-in that records the call: nothing is downloaded);
* the same in Arabic (the canvas mirrored).

Factory-startup GUI, isolated state; no provider, account, network or paid call. Run through
``run_native_suites.py --gui --include test_blender_chat_approval_gate``; ``chat-approval-gate.json`` has ``success``
and ``phase == "complete"``.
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
import fake_provider_cli  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  The one way a suite changes the interface language or scale.
import qa_text_draws  # noqa: E402

qa_text_draws.track()
product_env.clear('DISABLE_DEFAULT_CHAT')   # The default startup with its chat.
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-approval-gate-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "chat-approval-gate.json"
# A chat with a connection, as a person has one (test_blender_chat_cards): a stand-in Claude CLI already signed in.
fake_provider_cli.sign_in(os.environ["HOME"], "claude")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
FACTS = dict(title="Weathered oak chair", license="Fab Standard", access="unverified", attribution=None,
             version="oak_chair_2k.glb", size_bytes=18_400_000, maximum_bytes=500_000_000)
CALL = "fab-gate-probe"
SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
state = {"phase": "boot", "checks": {}, "details": {}, "approved": []}
held = {}   # The interaction's steps in progress, and what they found.
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view_state():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def current_scroll_key():
    from angelo_agent import chat_history
    return chat_history.scroll_key(chat()[0], controller().state["id"])


def send(kind, value, x, y):
    window().event_simulate(type=kind, value=value, x=int(x), y=int(y))


def finish(error=None):
    try:
        controller().busy = False
    except Exception:   # noqa: BLE001 - quitting anyway.
        pass
    if error:
        state.update(error=str(error), traceback=traceback.format_exc())
    else:
        state["phase"] = "complete"
    if "look" in held:   # Back to the look the run started in (qa_look), never a fixed English.
        qa_look.restore(held["look"])
    for name in EXPECTED:   # A check never reached is a red, never a silent absence.
        if name not in state["checks"]:
            verdict(name, False, "this check to run", "never reached (phase %s)" % state["phase"])
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CHAT_APPROVAL_GATE", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


EXPECTED = tuple(prefix + name for prefix in ("ltr", "rtl") for name in (
    "_approve_only_with_the_note_whole_on_screen", "_approve_reachable_at_every_scale_with_room",
    "_a_frame_with_the_note_partly_away_and_approve_on_screen", "_a_frame_with_the_note_whole_offers_approve",
    "_away_frames_say_to_scroll", "_away_return_and_click_approve_nothing",
    "_whole_tab_reaches_approve_and_return_approves")) + (
    "rules_page_over_the_note_withholds_approve", "rules_page_withholds_approve_lying_outside_it",
    "mention_list_over_the_footer_withholds_approve", "mention_list_tab_never_reaches_approve",
    "mention_list_nothing_approved", "real_operator_approves_with_the_note_whole")


def verdict(name, ok, looked_for, found):
    """Record a check with what it looked for and what it found (``state["evidence"]``), so a red is diagnosable from
    the report alone: the frames (scale, scroll, glyph boxes, viewport, covers, focus), the keys and presses and their
    results."""
    state["checks"][name] = bool(ok)
    state.setdefault("evidence", {})[name] = {"pass": bool(ok), "looked_for": looked_for, "found": found}


def brief(sample):
    """A frame as evidence: where it was (scale, scroll), what the window drew and what the chat held."""
    keys = ("scale", "scroll", "note_box", "note_whole", "button", "button_on_screen", "hit", "disclosed", "measured",
            "viewport", "covers", "focus", "hint")
    return None if sample is None else {key: sample.get(key) for key in keys}


def shorten(height=None):
    """Split the chat's area: the half nearest ``height`` pixels (None: the shorter) stays the chat, the other becomes
    an Outliner."""
    area, _region = chat()
    factor = 0.4 if height is None else min(0.9, max(0.1, height / max(1, area.height)))
    before = {a.as_pointer() for a in window().screen.areas}
    with bpy.context.temp_override(window=window(), area=area):
        bpy.ops.screen.area_split(direction='HORIZONTAL', factor=factor)
    halves = [a for a in window().screen.areas if a.type == 'CONSOLE' and (a.as_pointer() not in before
                                                                           or a.as_pointer() == area.as_pointer())]
    keep = min(halves, key=lambda a: a.height if height is None else abs(a.height - height))
    for half in halves:
        if half.as_pointer() != keep.as_pointer():
            half.ui_type = 'OUTLINER'


def setup():
    """A short chat, history above, and the pending Fab card (its review facts and the approval itself stand-ins)."""
    held["look"] = qa_look.current()
    from angelo_agent import approval_review, fab_approval, ui
    from angelo_agent.controller import ToolCall
    shorten()
    from angelo_agent.team_library_files import MAX_BYTES   # The admission cap a real review carries.
    FACTS.update(maximum_bytes=MAX_BYTES["model"], size_bytes=min(FACTS["size_bytes"], MAX_BYTES["model"]))
    fab_approval.review = lambda binding: dict(FACTS)
    held["real_approve"] = approval_review.approve_current_review   # Put back for the one real approval at the end.
    approval_review.approve_current_review = lambda controller_, call_id, view: state["approved"].append(call_id)
    for index in range(6):
        controller().state["messages"].append({"role": "assistant",
                                               "text": "Earlier step %d. " % index + "words " * 20})
    controller().set_options(approval="ASK")   # The person answers every card (as test_blender_chat_cards).
    controller().busy = True   # Inside a turn, as the agent's own calls are (test_blender_chat_cards).
    # The host's Fab precondition (the listing looked up on Fab) is a stand-in: the call waits for the person.
    real = controller()._precondition
    controller()._precondition = lambda call_, executor: "stand-in" if call_.id == CALL else real(call_, executor)
    call = ToolCall(CALL, "angelo_library_import", {"item_id": "fab:weathered-oak-chair",
                                                    "variant_id": "fab:weathered-oak-chair:glb-2k"},
                    ui.document_key(), approval=True)
    call.precondition = "stand-in"
    call.epoch, call.generation = controller()._epoch, controller()._request_generation   # As request_tool admits it.
    controller().pending[call.id] = call
    controller().version += 1
    frame()
    state["details"]["pending_after_one_frame"] = sorted(controller().pending)
    from angelo_agent import console
    state["details"]["chat_height"] = chat()[0].height
    state["details"]["areas"] = [(a.type, a.ui_type, a.height, console.is_chat(a)) for a in window().screen.areas]


VIEWPORT = 230   # Points of transcript at scale 1: the card whole at 1x to 1.5x, cut at the top at 1.75x and 2x.


def fill():
    """The chat sized alike on every display: its transcript about ``VIEWPORT`` points at scale 1 (what the first split
    left, less what the composer and header take, measured), so the card's footer (its note copy right above
    Approve, the card drawn last) is whole at the smaller scales and crosses the viewport's top edge with Approve on
    screen at the larger ones. A taller chat is split once more at the factor that leaves that much (a tick later the
    areas have their sizes). Then history above the card until the transcript scrolls past it by more than its
    viewport. The Mac Retina run's chat kept 378 points after one split, so no left-to-right frame had the note
    partly away and most checks proved nothing; halving it again left 13 (orchestrator, 2026-12-03). True when
    done."""
    from angelo_agent import chat_view
    qa_look.apply(scale=1.0)
    frame()
    viewport = view_state().get("message_viewport")
    if viewport and viewport[3] > VIEWPORT + 30 and not held.get("shortened"):   # One sized split, measured first.
        held["shortened"] = 1
        shorten(chat()[0].height - (viewport[3] - VIEWPORT) * chat_view.ui_scale())
        return False
    for index in range(6, 80):
        frame()
        viewport = view_state().get("message_viewport")
        if viewport and view_state().get("max_scroll", 0) > viewport[3] + 60:
            break
        controller().state["messages"].insert(0, {"role": "assistant",
                                                  "text": "Earlier step %d. " % index + "words " * 20})
        controller().version += 1
    messages = controller().state["messages"]
    state["details"]["filled"] = {"history": sum(1 for m in messages if m.get("role") == "assistant"),
                                  "max_scroll": view_state().get("max_scroll"),
                                  "viewport": view_state().get("message_viewport"), "chat_height": chat()[0].height,
                                  "splits": 1 + held.get("shortened", 0)}
    return True


def note_text():
    from angelo_agent import fab_ui
    return fab_ui.acquisition_note(FACTS["license"])


def _plain(text):
    from angelo_agent import rtl_text
    return "".join(rtl_text.strip_isolates(text).split())


def frame():
    """Draw the window once and read it (the independent oracle: the glyphs submitted to ``blf.draw`` and the scissor
    in force). The card draws its disclosure again right above Approve and gates on that copy: the copy is the inked
    draws just before the Approve label, as many as hold every character of the note (any order: right-to-left rows
    are drawn in visual order); whole when every one of them lies inside its scissor. Also Approve's hit and the drawn
    button's glyph box (region pixels)."""
    from collections import Counter
    from angelo_agent.ui_text import iface_
    recorder = qa_text_draws.Recorder()
    with recorder:
        recorder.recording = True
        chat()[0].tag_redraw()
        with bpy.context.temp_override(window=window()):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
    target = Counter(_plain(note_text()))
    draws = [d for d in recorder.draws if d.inked]
    label = iface_("Approve")
    at = max((i for i, d in enumerate(draws) if d.text.strip() == label), default=None)
    copy, held = [], Counter()
    for d in reversed(draws[:at] if at is not None else []):
        copy.insert(0, d)
        held += Counter(_plain(d.text))
        if not target - held:
            break
    drawn = bool(copy) and not (target - held)
    hit = next((h for h in view_state().get("hits", []) if h[1] == "approve" and h[2] == CALL), None)
    boxes = [d.box for d in copy] if drawn else []
    note_box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                max(b[3] for b in boxes)) if boxes else None
    button = draws[at] if at is not None else None
    return {"note_whole": drawn and all(d.shown() for d in copy), "note_drawn": drawn, "hit": hit is not None,
            "note_box": note_box, "button": button.box if button else None,
            "button_on_screen": button is not None and button.shown(), "viewport": view_state().get("message_viewport"),
            "disclosed": (view_state().get("approval_disclosed") or {}).get(CALL),
            "measured": (view_state().get("approval_measured") or {}).get(CALL),
            "hint": any(d.text.strip() == iface_("Scroll for more") for d in recorder.draws),
            "covers": [list(c) for c in _live_covers()], "focus": view_state().get("focus")}


def _live_covers():
    """What is drawn over the transcript this frame (``chat_covers``); none on a build without it (the negative
    control on a base without the gate, where the suite must reach every check and fail them, not crash)."""
    try:
        from angelo_agent import chat_covers
    except ImportError:
        return []
    return chat_covers.live(view_state())


def sweep():
    """Every scroll position at each scale (every 6 points, then every point between two frames that differ: the
    boundaries), and the scale and scroll that made each frame. Measured with the pointer off the chat
    (``canvas_controls.leave``, what the chat does when the pointer leaves it): a still pointer over the chat hovers
    whatever control a new scale or scroll moves under it, and that control's tooltip is a cover that rightly
    withholds Approve beneath it (phase 33, right to left at 1.5x: a composer control's tooltip over the footer in
    every frame). Tooltips over the card are the interaction's to meet (``quiet_point``), not the sweep's."""
    from angelo_agent import canvas_controls, chat_view
    samples = []
    for scale in SCALES:
        qa_look.apply(scale=scale)
        canvas_controls.leave(lambda: None, view_state())
        frame()
        identity = current_scroll_key()
        top = int(view_state().get("max_scroll", 0))
        coarse = []
        for scroll in range(0, top + 1, 6):
            chat_view._scroll[identity] = scroll
            coarse.append(dict(frame(), scale=scale, scroll=scroll))
        samples += coarse
        for before, after in zip(coarse, coarse[1:]):
            if (before["hit"], before["note_whole"]) != (after["hit"], after["note_whole"]):
                for scroll in range(before["scroll"] + 1, after["scroll"]):
                    chat_view._scroll[identity] = scroll
                    samples.append(dict(frame(), scale=scale, scroll=scroll, boundary=True))
    return samples


def quiet_point():
    """A window point on the composer's text, clear of every control: no hover there, so no tooltip (a tooltip is a
    cover, and one over the card's footer withholds Approve as it should). Phase 33: a fixed point 40 pixels up the
    region rested on a composer control, and its tooltip covered the footer, so Tab never reached Approve. The chat
    keeps its last pointer, so the pointer is moved here, never out of the region (a move outside never reaches it)."""
    import qa_input
    _area, region = chat()
    card = view_state().get("composer_card")
    controls = [h[0] for h in view_state().get("hits", []) if h[1] != "inert" and h[0][2] != float("inf")]
    if card:
        x0, y0, w, h = card[:4]
        for fy in (0.75, 0.6, 0.85, 0.5, 0.4):
            for fx in (0.5, 0.35, 0.65):
                px, py = x0 + w * fx, y0 + h * fy
                if not any(r[0] - 4 <= px <= r[0] + r[2] + 4 and r[1] - 4 <= py <= r[1] + r[3] + 4 for r in controls):
                    return qa_input.chat_point(region, (px - 1, py - 1, 2, 2))
    return qa_input.chat_point(region, (8, 8, 2, 2))


def press_key(kind):
    """A key with the pointer resting on the composer's text (``quiet_point``)."""
    x, y = quiet_point()
    send('MOUSEMOVE', 'NOTHING', x, y)
    send(kind, 'PRESS', x, y)
    send(kind, 'RELEASE', x, y)


def click_at(box):
    """A click at the middle of a drawn glyph box: the recorder's boxes are the region's pixels with scale and
    mirroring already applied (``qa_hit.RAW``: no scale, no mirror)."""
    import qa_hit
    _area, region = chat()
    x, y = qa_hit.ipoint(qa_hit.RAW, region, as_rect(box))
    for kind, value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        send(kind, value, x, y)


def put(sample):
    """Back to a frame's scale and scroll."""
    from angelo_agent import chat_view
    qa_look.apply(scale=sample["scale"])
    frame()
    chat_view._scroll[current_scroll_key()] = sample["scroll"]
    return frame()


def on_approve():
    return view_state().get("focus") == ("approve", CALL)


def offering(whole):
    """A scale and scroll that offer Approve with the note whole in the layout as it is now (the pointer resting on
    the composer, the draft as it is), in the middle of the run of such scrolls at that scale: the sweep's frames
    were taken before the interaction moved the pointer, and a frame at the edge of the run can lose a few points of
    viewport (phase 33: 106 to 93 at 1.5x) and rightly withhold Approve. Scale 1 when the sweep found it there."""
    from angelo_agent import chat_view
    start = next((s for s in whole if s["scale"] == 1.0), whole[-1])
    identity, found = current_scroll_key(), []
    for scroll in range(0, int(view_state().get("max_scroll", 0)) + 1, 2):
        chat_view._scroll[identity] = scroll
        sample = frame()
        if sample["hit"] and sample["note_whole"] and sample["button_on_screen"]:
            found.append(scroll)
    return dict(start, scroll=found[len(found) // 2]) if found else start


def focus_approve(sample):
    """Steps (a generator: events are handled between them): back to a frame that offers Approve with its note whole
    (``offering``), Tab until the keyboard focus is on Approve, then wait until a key on it may grant
    (approval_arming). Sets ``held["focused"]`` and ``held["target"]`` (the frame it held)."""
    from angelo_agent import approval_arming
    put(next((s for s in sample if s["scale"] == 1.0), sample[-1]))
    send('MOUSEMOVE', 'NOTHING', *quiet_point())   # Handled before the layout is read (events queue).
    yield 0.3
    sample = held["target"] = offering(sample)
    put(sample)
    yield 0.3
    held["tabbed"] = []
    for _ in range(24):
        if on_approve():
            break
        put(sample)   # Held in place: the composer or a redraw never scrolls it away meanwhile.
        press_key('TAB')
        yield 0.15
        held["tabbed"].append(str(view_state().get("focus")))
    held["focused"] = on_approve()
    held["focus_frame"] = brief(frame())
    armed = time.monotonic()
    while held["focused"] and not approval_arming.view(view_state()).key_armed(("approve", CALL)) \
            and time.monotonic() - armed < 3:
        yield 0.2


def interact(phase, away, whole):
    """Keyboard and pointer, as a person: Approve focused by Tab while the note is whole, then the view scrolled until
    the note is partly away: Return there, and a click on the drawn button, approve nothing (and decline nothing: the
    call waits). Whole on screen again: Return on the focused Approve approves (the stand-in records it)."""
    yield from focus_approve(whole)
    focused, tabbed = held["focused"], list(held["tabbed"])
    sample = put(away[0])
    yield 0.3
    put(away[0])
    if focused:   # Never Return on anything else (it could be the turn's Stop).
        press_key('RET')
        yield 0.3
    click_at(sample["button"])
    yield 0.3
    put(away[0])
    state["details"][phase + "_away_focus"] = view_state().get("focus")
    verdict(phase + "_away_return_and_click_approve_nothing", focused and state["approved"] == [] and CALL in
            controller().pending,
            "Approve focused by Tab with the note whole; then, the note partly away, Return and a click on the drawn "
            "button approve nothing and the call still waits",
            {"focused": focused, "tab_focus_seen": tabbed, "focus_frame": held["focus_frame"],
             "away_frame": brief(sample), "click_box": sample["button"], "approved": list(state["approved"]),
             "pending": CALL in controller().pending, "focus_after": str(view_state().get("focus"))})
    yield from focus_approve(whole)
    focused, tabbed = held["focused"], list(held["tabbed"])
    armed = False
    if focused:
        from angelo_agent import approval_arming
        put(held["target"])
        armed = approval_arming.view(view_state()).key_armed(("approve", CALL))
        press_key('RET')
        yield 0.5
    verdict(phase + "_whole_tab_reaches_approve_and_return_approves", focused and CALL in state["approved"],
            "Tab reaches Approve with the note whole, and Return on it approves",
            {"focused": focused, "tab_focus_seen": tabbed, "focus_frame": held["focus_frame"], "key_armed": armed,
             "approved": list(state["approved"]), "pending": CALL in controller().pending,
             "target": {"scale": held["target"]["scale"], "scroll": held["target"]["scroll"]}})
    state["approved"].clear()
    if phase == "ltr":
        yield from rules_page(whole)
        yield from mention_list(whole)
    else:   # Last: the real approval takes the card out of the queue, so nothing may need it after.
        yield from real_approval(whole)


def overlaps(a, b):
    return a is not None and b is not None and a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] \
        and b[1] < a[1] + a[3]


def as_rect(box):
    return None if box is None else (box[0], box[1], box[2] - box[0], box[3] - box[1])


def rules_page(whole):
    """The Rules page over the transcript, every scroll where the page covers the note's copy while the Approve
    button lies outside it: Approve withheld (no hit, ``approval_disclosed`` False). Any frame with the page over the
    copy counts. The page's cover is in the chat's layout points and the recorder's boxes are framebuffer pixels:
    the cover is compared in pixels (``qa_text_draws.intended``, the chat's scale). Interface scale 1 is not pixel
    scale 1 (the display's DPI: 1.04 on the Xvfb VM), so comparing the two unconverted reported a cover the page
    never drew over the note (phase 32: the note's top 186.9 px, the page's bottom 180.32 points = 187.8 px)."""
    from angelo_agent import chat_view, rules_sheet
    put(next((s for s in whole if s["scale"] == 1.0), whole[0]))
    rules_sheet.open_sheet(view_state(), controller())
    yield 0.3
    identity = current_scroll_key()
    covered, outside = [], []
    for scroll in range(0, int(view_state().get("max_scroll", 0)) + 1, 2):
        chat_view._scroll[identity] = scroll
        sample = frame()
        page = next(iter(_live_covers()), None)
        page = None if page is None else qa_text_draws.intended(page, chat_view.ui_scale())   # Framebuffer pixels.
        if overlaps(as_rect(sample["note_box"]), page):
            covered.append(dict(sample, page=page))
            if sample["button"] is not None and not overlaps(as_rect(sample["button"]), page):
                outside.append(covered[-1])
    state["details"]["rules_page"] = {"covered_frames": len(covered), "approve_outside": len(outside),
                                      "offered": sum(s["hit"] for s in covered),
                                      "offered_frames": [{k: s.get(k) for k in ("note_box", "button", "page", "covers",
                                                                                 "viewport", "disclosed", "measured")}
                                                         for s in covered if s["hit"]][:2]}
    verdict("rules_page_over_the_note_withholds_approve", bool(covered) and not any(s["hit"] for s in covered),
            "at least one scroll with the Rules page over the note's copy (pixels), and Approve with no hit in each",
            {"scale": chat_view.ui_scale(), "covered_frames": len(covered),
             "offered_frames": [dict(brief(s), page=s["page"]) for s in covered if s["hit"]][:3],
             "first_covered": dict(brief(covered[0]), page=covered[0]["page"]) if covered else None})
    verdict("rules_page_withholds_approve_lying_outside_it", bool(outside) and all(
        not s["hit"] and s["disclosed"] is False for s in outside),
            "at least one such scroll with Approve's button outside the page, and there no hit and not disclosed",
            {"outside_frames": len(outside),
             "failing": [dict(brief(s), page=s["page"]) for s in outside if s["hit"] or s["disclosed"] is not False][:3]})
    rules_sheet.close_sheet(view_state(), controller())
    yield 0.3


def mention_list(whole):
    """The @-mention list (what typing "@" opens) rising from the composer over the card's footer, its disclosure's
    copy and Approve: Approve withheld for the pointer, Tab never reaches it, Return approves nothing (Codex review of
    6a7d3ba4f72, MUST)."""
    from angelo_agent import chat_view
    put(next((s for s in whole if s["scale"] == 1.0), whole[0]))
    chat_view._scroll[current_scroll_key()] = 0   # The card on the composer.
    view_state()["mention"] = {"start": 0, "query": "", "cursor": 0,
                               "rows": [("OBJECT", name, "qa-" + name) for name in
                                        ("Cube", "Light", "Camera", "Floor", "Wall", "Lamp", "Chair")]}
    yield 0.3
    sample = frame()
    tabbed, mention, opened = [], dict(view_state()["mention"]), []
    for _ in range(10):   # Each key with the list open (a pick closes it; typing "@" again would reopen it).
        view_state()["mention"] = dict(mention)
        before = frame()
        opened.append({"list_open": bool(view_state().get("mention")), "hit": before["hit"],
                       "covers": before["covers"], "focus_before": str(before["focus"])})
        press_key('TAB')
        yield 0.15
        tabbed.append(view_state().get("focus"))
        opened[-1].update(list_open_after=bool(view_state().get("mention")), focus_after=str(tabbed[-1]))
    view_state()["mention"] = dict(mention)
    frame()
    press_key('RET')   # The list's Return picks a row; never Approve.
    yield 0.3
    state["details"]["mention_list"] = {"hit": sample["hit"], "disclosed": sample["disclosed"],
                                        "focus_seen": [str(f) for f in tabbed]}
    verdict("mention_list_over_the_footer_withholds_approve",
            sample["note_drawn"] and not sample["hit"] and sample["disclosed"] is False,
            "with the @ list open over the card's footer: the note drawn, Approve with no hit, not disclosed",
            {"frame": brief(sample), "note_drawn": sample["note_drawn"]})
    verdict("mention_list_tab_never_reaches_approve", ("approve", CALL) not in tabbed,
            "ten Tabs, each with the @ list open: focus never on Approve",
            {"focus_seen": [str(f) for f in tabbed], "before_each_key": opened})
    verdict("mention_list_nothing_approved", state["approved"] == [] and CALL in controller().pending,
            "Return with the list open approves nothing; the call still waits",
            {"approved": list(state["approved"]), "pending": CALL in controller().pending})
    view_state().pop("mention", None)
    yield 0.3


def real_approval(whole):
    """Once through the real approval: the approve operator in its click's C ticket (grant_guard), as a person's aimed
    click (approval_arming), with the note whole. The import then refuses (no Fab account here): what is checked is
    that the call was approved and left the queue, not that anything was downloaded."""
    import qa_input
    from angelo_agent import approval_arming, approval_review
    approval_review.approve_current_review = held["real_approve"]
    controller().state.pop("draft", None)
    from angelo_agent import chat_view
    put(next((s for s in whole if s["scale"] == 1.0), whole[0]))
    send('MOUSEMOVE', 'NOTHING', *quiet_point())   # On the composer's text: no tooltip resting over the card.
    yield 0.5
    # The draft gone, the layout is not the sweep's: find a scroll that offers Approve with the note whole now.
    identity, before = current_scroll_key(), None
    for scroll in range(0, int(view_state().get("max_scroll", 0)) + 1, 2):
        chat_view._scroll[identity] = scroll
        before = frame()
        if before["hit"] and before["note_whole"] and before["button_on_screen"]:
            break
    state["details"]["real_approval_before"] = {"hit": before["hit"], "whole": before["note_whole"],
                                                "pending": CALL in controller().pending}
    looked_for = ("with the note whole and Approve offered, a person's aimed click through the real approve "
                  "operator approves the call and it leaves the queue")
    if not before["hit"]:
        verdict("real_operator_approves_with_the_note_whole", False, looked_for,
                {"before": brief(before), "hits": [list(h[1:]) for h in view_state().get("hits", [])][:20],
                 "reason": "no Approve hit before the aim"})
        return

    def found():
        return next(h for h in view_state()["hits"] if h[1] == "approve" and h[2] == CALL)

    qa_input.aim(window(), lambda: qa_input.chat_rect(chat()[1], found()[0]),
                 ready=lambda: approval_arming.view(view_state()).key_armed(("approve", CALL)))
    for _ in range(40):
        yield 0.25
        if CALL not in controller().pending:
            break
    rows = []
    for _ in range(20):   # Its result row follows the call out of the queue a tick or more later: waited for.
        rows = [m for m in controller().state["messages"] if m.get("call_id") == CALL]
        if rows or CALL in controller().pending:
            break
        yield 0.25
    call = controller().pending.get(CALL)
    state["details"]["real_approval"] = {"rows": [str(m)[:300] for m in rows[-2:]],
                                         "approved": bool(call and call.approved), "pending": call is not None}
    verdict("real_operator_approves_with_the_note_whole", CALL not in controller().pending and bool(rows),
            looked_for, {"before": brief(before), "rows": [str(m)[:300] for m in rows[-2:]],
                         "approved": bool(call and call.approved), "pending": call is not None})


def capture(name):
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state.setdefault("screenshots", []).append(name)


def judge(prefix, samples):
    wrong = [s for s in samples if s["hit"] and not s["note_whole"]]
    away = [s for s in samples if s["note_drawn"] and not s["note_whole"] and s["button_on_screen"]]
    whole = [s for s in samples if s["note_whole"] and s["hit"]]
    state["details"][prefix + "_counts"] = {"frames": len(samples), "wrong": len(wrong), "away": len(away),
                                            "whole_and_offered": len(whole),
                                            "drawn": sum(s["note_drawn"] for s in samples),
                                            "whole": sum(s["note_whole"] for s in samples),
                                            "hit": sum(s["hit"] for s in samples),
                                            "button_on_screen": sum(s["button_on_screen"] for s in samples)}
    state["details"][prefix + "_wrong"] = wrong[:3]
    state["details"][prefix + "_first"] = {k: v for k, v in samples[0].items()} if samples else None
    state["details"][prefix + "_hits"] = sorted({h[1] for h in view_state().get("hits", [])})
    state["details"][prefix + "_pending"] = sorted(controller().pending)
    state["details"][prefix + "_disclosed"] = view_state().get("approval_disclosed")
    state["details"][prefix + "_messages"] = [str(m)[:400] for m in controller().state["messages"][-3:]]
    try:   # What the card found to gate on (its disclosure and the rows that draw it).
        from angelo_agent import chat_card_draw
        block = chat_card_draw.approval_block(controller(), controller().pending[CALL], chat()[0], 600, 13, 20, set(),
                                              {})
        state["details"][prefix + "_card"] = {"disclosure": repr(block[1].get("disclosure")),
                                               "rows_found": block[1].get("disclosure_rows"),
                                               "rows": [repr(getattr(r, "logical", r)) for r in block[2]]}
    except Exception as error:   # noqa: BLE001 - recorded.
        state["details"][prefix + "_card"] = repr(error)
    verdict(prefix + "_approve_only_with_the_note_whole_on_screen", bool(samples) and not wrong,
            "no swept frame offers Approve (a hit) unless the note's copy is whole on screen",
            {"frames": len(samples), "wrong": [brief(s) for s in wrong[:3]]})
    # Reach, per scale: wherever the viewport can hold the disclosure's copy and Approve together (both drawn, their
    # span against the viewport's height, region pixels), some frame offers Approve with the copy whole. Where it
    # cannot (a chat shorter than that span), nothing can show both: Approve is never offered (``wrong`` above).
    reach, room = {}, {}
    for scale in SCALES:
        mine = [s for s in samples if s["scale"] == scale]
        spans = [s["note_box"][3] - s["button"][1] for s in mine if s["note_box"] and s["button"]]
        heights = [s["viewport"][3] * scale for s in mine if s["viewport"]]
        fits = bool(spans and heights) and max(heights) >= max(spans) + 2
        room[scale] = {"span": round(max(spans), 1) if spans else None,
                       "viewport": round(max(heights), 1) if heights else None, "fits": fits}
        reach[scale] = any(s["note_whole"] and s["hit"] for s in mine) if fits else None
    state["details"][prefix + "_reach"], state["details"][prefix + "_room"] = reach, room
    state["details"][prefix + "_boundary_frames"] = sum(1 for s in samples if s.get("boundary"))
    verdict(prefix + "_approve_reachable_at_every_scale_with_room",
            all(value for value in reach.values() if value is not None) and reach.get(1.0) is not None,
            "at every scale whose viewport holds the note's copy and Approve together (scale 1 always), some frame "
            "offers Approve with the copy whole",
            {"reach": reach, "room": room,
             "unreached": {str(scale): [brief(s) for s in samples if s["scale"] == scale][:2]
                           for scale, value in reach.items() if value is False}})
    verdict(prefix + "_a_frame_with_the_note_partly_away_and_approve_on_screen", bool(away),
            "some frame with the note drawn but not whole while Approve's button is on screen",
            {"counts": state["details"][prefix + "_counts"]})
    verdict(prefix + "_a_frame_with_the_note_whole_offers_approve", bool(whole),
            "some frame with the note whole and Approve offered", {"counts": state["details"][prefix + "_counts"]})
    verdict(prefix + "_away_frames_say_to_scroll", bool(away) and all(s["hint"] for s in away),
            "every such frame draws Scroll for more", {"without_hint": [brief(s) for s in away if not s["hint"]][:3]})
    return away, whole


def tick():
    try:
        if time.monotonic() - started > 600:
            raise RuntimeError("timed out in " + state["phase"])
        phase = state["phase"]
        if phase == "boot":
            from angelo_agent import connect_hero, director
            from angelo_agent import console
            if not qa_boot.started() or not director.is_director(window()) \
                    or not any(console.is_chat(a) for a in window().screen.areas):
                return 0.2
            connect_hero._dismissed = True
            from angelo_agent import ui
            if ui._authentication.running or not any(h[1] == "welcome_connect" for h in view_state().get("hits", [])):
                return 0.2
            import qa_input

            def find():
                return next((r for r, a, v in view_state().get("hits", [])
                             if a == "welcome_connect" and v == "claude_subscription"), None)

            def fire(rect):   # Connect reaches a grant: only a person's click, moved onto it first (qa_input.press).
                x, y = qa_input.chat_point(chat()[1], rect)
                return qa_input.press(window(), x, y)
            qa_input.click_settled(view_state, find, fire)
            state["connect_asked"] = time.monotonic()
            state["phase"] = "connecting"
            return 0.3
        if phase == "connecting":
            from angelo_agent import quick_connect, ui
            if not (quick_connect.flow("claude_subscription") is None and controller().models
                    and ui.connection_available()):
                if time.monotonic() - state["connect_asked"] > 15:   # A press the chat dropped (unsettled): again.
                    state["phase"] = "boot"
                return 0.2
            setup()
            state["phase"] = "fill"
            return 0.5
        if phase == "fill":   # A tick after each split: the areas have their sizes then.
            if not fill():
                return 0.3
            state["phase"] = "ltr"
            return 0.3
        if phase in {"ltr", "rtl"}:
            if not held.get("quiet_" + phase):   # The pointer on the composer's text in this layout (a mirrored one
                held["quiet_" + phase] = True     # puts a control where the text was), the move handled first.
                frame()
                send('MOUSEMOVE', 'NOTHING', *quiet_point())
                return 0.5
            if "steps" not in held:
                capture(phase + "-start.png")
                away, whole = judge(phase, sweep())
                held["steps"] = interact(phase, away, whole) if away and whole else iter(())
            try:
                return next(held["steps"])
            except StopIteration:
                held.pop("steps")
            if phase == "ltr":
                qa_look.apply(language='ar_EG')   # Right to left whatever the variant (qa_look keeps the rest).
                state["phase"] = "rtl"
                return 0.5
            finish()
            return None
        return None
    except Exception as error:   # noqa: BLE001 - the report says why.
        finish(error)
        return None


import qa_input  # noqa: E402  Each tick waits while a press is on its way (qa_input.after_clicks).

bpy.app.timers.register(qa_boot.gated(qa_input.after_clicks(tick)), first_interval=0.5, persistent=True)
