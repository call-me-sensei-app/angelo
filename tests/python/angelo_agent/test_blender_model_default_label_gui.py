# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat composer names the runtime's own default model entry itself, translated and whole, in Director.

Claude Code lists a "use your default" entry (id ``default``) whose display name is its own English, "Default
(recommended)". The composer's model chip showed that text in German and Japanese, and cut it in Japanese beside the
effort (uiux-audit-220 CM-1), while the model list said "Provider default". ``chat_popovers.model_name`` now names the
entry for every surface.

Default Director startup, the stand-in claude CLI (``fake_provider_cli``, its model list holds that entry), the
person's Connect click on the welcome card, no explicit model chosen (the catalog's default):

* the chip shows Angelo's "Provider default", never the provider's "Default (recommended)", in English, German,
  Japanese and Arabic, each the interface language's own translation;
* the chip's label is whole (no ellipsis) in each; a screenshot of each.

Run through ``run_native_suites.py --gui --include test_blender_model_default_label_gui``; check
``model-default-label-gui.json`` for ``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-model-default-label-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402
import qa_look  # noqa: E402  (the one way a suite changes the language or scale)
START = qa_look.current()   # The run's own look (its variant's language and scale), put back after each change.
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
fake_provider_cli.sign_in(os.environ["HOME"], "claude")   # An everyday sign-in that already exists.
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "model-default-label-gui.json"
PROVIDERS_OWN = "Default (recommended)"   # fake_provider_cli's entry, as Claude Code writes it.
LANGUAGES = (("en", "en_US"), ("de", "de_DE"), ("ja", "ja_JP"), ("ar", "ar_EG"))
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": [],
         "fixture": "Stand-in claude CLI; no browser, account, network or inference"}
checks, started = state["checks"], time.monotonic()


def check(name, ok, detail=None):
    checks[name] = bool(ok)
    if detail is not None:
        state["details"][name] = detail


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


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


def click(action, value=None):
    region = chat()[1]
    rect = next(r for r, a, v in view_state()["hits"] if a == action and (value is None or v == value))
    from angelo_agent.approval_arming import GRANTS
    if action in GRANTS:   # It takes only a click aimed at it (approval_arming): the suite's tick waits for it.
        from angelo_agent import approval_arming

        def found():   # Read again at the click: the card may have moved meanwhile.
            return next(h for h in view_state()["hits"] if h[1] == action and (value is None or h[2] == value))

        return qa_input.aim(window(), lambda: qa_input.chat_rect(chat()[1], found()[0]),
                            ready=lambda: approval_arming.view(view_state()).key_armed(tuple(found()[1:])))
    x, y = qa_input.chat_point(region, rect)
    if action in qa_input.GRANT_ACTIONS:   # It reaches a grant: only a person's click (move, then press).
        return qa_input.press(window(), x, y)
    for kind, event_value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        window().event_simulate(type=kind, value=event_value, x=x, y=y)


def capture(name):
    chat()[0].tag_redraw()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
        try:
            capture("failure.png")
        except Exception as failure:   # noqa: BLE001 - a diagnosis never hides the error
            state["diagnosis_error"] = repr(failure)
    else:
        state["phase"] = "complete"
        state["success"] = bool(checks) and all(checks.values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    qa_look.restore(START)
    save()
    print("ANGELO_MODEL_DEFAULT_LABEL_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def go(phase, delay=.3):
    state["phase"] = phase
    save()
    return delay


def tick():
    try:
        assert time.monotonic() - started < 240, "Model default label fixture timed out in " + state["phase"]
        from angelo_agent import director, quick_connect, ui, ui_text
        from angelo_agent.chat_popovers import PROVIDER_DEFAULT
        phase = state["phase"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: not ui._authentication.running
                        and ("welcome_connect", "claude_subscription") in actions()):
                return .2
            click("welcome_connect", "claude_subscription")
            return go("connected")
        if phase == "connected":
            controller = ui.get_controller()
            if not wait(lambda: quick_connect.flow("claude_subscription") is None and controller.models
                        and ui.connection_available()):
                return .2
            check("the_catalog_lists_the_runtime_default",
                  any(m.get("runtime_default_alias") and m["name"] == PROVIDERS_OWN for m in controller.models))
            check("no_model_was_chosen", not controller.state["options"].get("model"))
            state["language"] = 0
            return go("language")
        if phase == "language":
            code, locale = LANGUAGES[state["language"]]
            if state.get("applied") != code:   # Each capture names its own language (model-default-<code>).
                qa_look.apply(language=locale)
                state["applied"] = code
                chat()[0].tag_redraw()
                return .5
            expected = ui_text.iface_(PROVIDER_DEFAULT)
            if not wait(lambda: str(view_state().get("model_label", "")).startswith(expected)):
                chat()[0].tag_redraw()
                return .2
            shown, chosen = view_state().get("model_label_shown", ""), view_state().get("model_label", "")
            check("%s_names_the_default_itself" % code, PROVIDERS_OWN not in chosen and PROVIDERS_OWN not in shown,
                  chosen)
            # Whole: the entry's name, or its compact name only where the chip has no room for that name whole
            # (measured here, apart from footer_fit's choice), never cut.
            from angelo_agent import chat_composer, chat_view
            needs = chat_view.measure(expected, 13) + view_state().get("model_label_inset", 9) + 23
            room = min(chat_composer.CHIP_MAX, view_state().get("model_chip_room", 0))
            whole = shown.startswith(expected) or (needs > room and shown == ui_text.iface_("Default"))
            state["details"]["%s_chip_room" % code] = "needs %d of %d" % (needs, room)
            check("%s_label_is_whole" % code, "…" not in shown and whole, shown)
            if code != "en":   # The interface language's own translation (WITH_INTERNATIONAL builds).
                check("%s_is_translated" % code, not bpy.app.build_options.international or expected != "Provider default",
                      expected)
            capture("model-default-%s.png" % code)
            state["language"] += 1
            if state["language"] < len(LANGUAGES):
                return .2
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)
