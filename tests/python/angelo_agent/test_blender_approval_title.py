# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An approval card's long title is its header, whole, and a chat opened at a tall card shows that card's top.

2.2.0 audit MW-6 (a hidden session revealed on Windows): the card's header drew only the first row its text wrapped
to, cut ("Move HiddenProof to x=3 via the exact scrip…"), the title's end ("app requested") came next as a body
row, and the chat opened with the card's buttons at the bottom, so its chips and title sat under the header. MW-10:
then the pill leading to its buttons covered the card's first row; a tall card now opens just under the pill.

Real default startup; the chat connects through the stand-in ``claude`` CLI (``fake_provider_cli.py``); a script
step is asked for as a provider's MCP call asks (``Controller.request_tool``) with a description longer than one
line; the chat is then opened at it as an app's notice, a hidden session's reveal and a session tile open it
(``approval_wait.request_reveal(start=True)``). Checked from what the chat draws (every ``chat_view.text`` call with
its size) and from where ``approval_wait.place`` puts the transcript, in English, German and Arabic, at the
variant's window size. No account, network or inference.

Run through ``run_native_suites.py --gui --include test_blender_approval_title``; ``approval-title-gui.json``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-approval-title-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402
import qa_look  # noqa: E402  The one way to change the language: the run's own look comes back after.

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default Director startup, as a person gets it.
fake_provider_cli.sign_in(os.environ["HOME"], "claude")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "approval-title-gui.json"
TITLE = ("Move the default cube to x=3 with the exact script the connected app asked for, then frame it in the "
         "active camera so the change can be checked")
SCRIPT = {"description": TITLE, "code": "import bpy\nresult = {'objects': len(bpy.data.objects)}\n"}
# A build without languages draws English only and its language enum has DEFAULT alone (assigning en_US raises):
# it keeps its own look for the English pass and takes no translated ones (Codex 5c943aa4dd4 MUST 8; the busy-card
# suite does the same).
LANGUAGES = ((("en_US", "en"), ("de_DE", "de"), ("ar_EG", "ar"))
             if getattr(bpy.app.build_options, "international", False) else ((None, "en"),))
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "drawn": {}, "placed": [],
         "fixture": "Stand-in claude CLI for the connection; a script step requested as a provider's MCP call does; "
                    "no account, network or inference"}
started = time.monotonic()
drawn_now = []


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view_state():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def actions():
    return [(action, value) for _, action, value in view_state().get("hits", [])]


def install_recorders():
    from angelo_agent import approval_wait, chat_view
    if getattr(chat_view.text, "_title_recorder", False):
        return
    original_text, original_place = chat_view.text, approval_wait.place

    def text(value, x, y, size=14, *args, **kwargs):
        drawn_now.append((str(value), size))
        return original_text(value, x, y, size, *args, **kwargs)

    def place(state_, controller, blocks, scroll, visible, clip=None):   # chat_view passes its painted clip too.
        result = original_place(state_, controller, blocks, scroll, visible, clip)
        waiting = approval_wait.awaiting(controller)
        below, height = 0, None
        for block in reversed(blocks):
            if waiting is not None and block[0] in approval_wait.CARD_ROLES and block[4] == waiting.id:
                height = block[3]
                break
            below += block[3]
        state["last_place"] = {"scroll": result, "visible": visible, "clip": visible if clip is None else clip,
                               "below": below, "height": height}
        return result
    text._title_recorder = True
    chat_view.text, approval_wait.place = text, place


def capture(name):
    drawn_now.clear()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        state["drawn"][name] = list(drawn_now)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)
    state["placed"].append(dict(state.get("last_place") or {}, capture=name))
    return state["drawn"][name]


def compact(text):
    return "".join(str(text).split())


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None and not condition:
        state.setdefault("details", {})[name] = detail


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def judge(name, drawn):
    """The title whole at the title's size, none of it at another; the card's top in view, at the top when tall."""
    first = TITLE.split()[0]
    title_size = next((size for value, size in drawn if value.strip().startswith(first)), None)
    lines = [value for value, size in drawn if size == title_size]
    header = compact("".join(lines[:2]))   # Its header (each redraw draws it again).
    shown = header[:-1] if header.endswith("\u2026") else header
    # Whole, or up to two lines ending in "…" (chat_card_draw.TITLE_LINES) that are the title's own start.
    check(name + "_title_drawn_in_the_header", title_size is not None and bool(shown) and compact(TITLE).startswith(shown)
          and (shown == compact(TITLE) or header.endswith("\u2026")), lines)
    spilled = [value for value, size in drawn if size != title_size and len(compact(value)) >= 6
               and compact(value) in compact(TITLE)]
    check(name + "_no_part_of_the_title_drawn_as_body", not spilled, spilled)
    placed = state.get("last_place") or {}
    if placed.get("height") is None:
        check(name + "_card_placed", False, placed)
        return
    shown_height = placed.get("clip", placed["visible"])
    top, view_top = placed["below"] + placed["height"], placed["scroll"] + shown_height
    check(name + "_card_top_in_view", top <= view_top + 1, placed)
    if placed["height"] > shown_height:   # Its top just under the pill, which never covers it (MW-10).
        from angelo_agent import approval_wait
        check(name + "_tall_card_opens_at_its_top", abs(view_top - top - approval_wait.POINTER_ROOM) <= 1, placed)


def finish(error=None):
    if state.get("finished"):
        return
    state["finished"] = True
    try:
        from angelo_agent import ui
        controller = ui.get_controller()
        controller.cancel_tools("Approval-title GUI fixture ended", persist=False)
        controller.busy = False
        if "look" in state:
            qa_look.restore(state.pop("look"))   # The run's own look, never a fixed English (de/ar variants).
    except Exception:   # noqa: BLE001  The report still gets written.
        state["cleanup_error"] = traceback.format_exc()
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["window"] = [window().width, window().height]
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_APPROVAL_TITLE", json.dumps({"success": state["success"], "phase": state["phase"],
          "failed": [name for name, ok in state["checks"].items() if not ok]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 200, "Approval-title fixture timed out in " + state["phase"]
        from angelo_agent import approval_wait, director, quick_connect, ui
        phase, controller = state["phase"], ui.get_controller()
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: not ui._authentication.running
                        and ("welcome_connect", "claude_subscription") in actions()):
                return .2
            install_recorders()
            area, region = chat()
            rect = next(r for r, a, v in view_state()["hits"] if (a, v) == ("welcome_connect", "claude_subscription"))
            qa_input.press(window(), *qa_input.chat_point(region, rect))
            state["phase"] = "connected"
            return .3
        if phase == "connected":
            if not wait(lambda: quick_connect.flow("claude_subscription") is None and controller.models
                        and ui.connection_available()):
                return .2
            controller.set_options(approval="ASK")
            controller.busy, controller.cancelled = True, False
            controller.request_tool("at-script", "angelo_execute_python", SCRIPT, lambda reply: None)
            state["call"], state["language"] = controller.state["id"] + "/at-script", 0
            state["phase"] = "open"
            return .3
        if phase == "open":
            if not wait(lambda: state["call"] in controller.pending and approval_wait.awaiting(controller)):
                return .2   # Its card waits (its Decline may be scrolled out of a short chat: it opens at its top).
            code, short = LANGUAGES[state["language"]]
            token = qa_look.apply(language=code)
            state.setdefault("look", token)   # The first token is the look the run started in; finish restores it.
            approval_wait.request_reveal(controller.state["id"], approval_wait.awaiting(controller), start=True,
                                         controller=controller)   # As an app's notice, a reveal or a tile opens it.
            chat()[0].tag_redraw()
            state["phase"] = "shown"
            return .8
        if phase == "shown":
            code, short = LANGUAGES[state["language"]]
            name = "approval-title-%s.png" % short
            judge(short, capture(name))
            state["language"] += 1
            state["phase"] = "open" if state["language"] < len(LANGUAGES) else "done"
            return .2
        if phase == "done":
            check("drawn_text_recorded", all(state["drawn"].values()))
            finish()
            return None
    except Exception as error:   # noqa: BLE001
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
