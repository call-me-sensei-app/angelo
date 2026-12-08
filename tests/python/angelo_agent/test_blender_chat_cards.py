# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Readable chat cards: approvals, provider limits, offline errors, voice and snapshot settings.

Real default startup, real clicks on the chat canvas and a real turn through
stand-in CLIs (``fake_provider_cli.py``): ``claude`` is already signed in on
this computer and answers every turn with a session-limit result naming its
reset time; ``codex`` is installed and signed out. No browser, account,
network or inference.

Covered: Connect Claude reuses the existing sign-in (no login runs); a limit
result shows "Usage limit reached · resets …" with Switch connection and
Connect ChatGPT; Switch connection opens the in-chat picker; Connect ChatGPT
signs in and binds the chat; the microphone stays hidden unless the
Experimental voice preference is on (off by default at 1.0), and then shows
only on a Codex connection with audio tools; an offline error gets its own headline; a script approval
has one Approve that never looks disabled (its first click reveals the code
and approves nothing) and, in a new chat's Auto mode, offers Always allow
scripts, which starts off and which an assignment outside the Preferences editor
can't turn on (the chat says so); a native program card (shown in Ask) names objects
instead of handles; Snapshot Settings explains the 2 GiB default.

Run through ``run_native_suites.py --gui --include test_blender_chat_cards``;
check ``chat-cards.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import patch

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-cards-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_provider_cli  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit
import qa_look
import qa_text_draws  # noqa: E402

qa_text_draws.track()   # The GPU scissor followed from the first draw (card text probes).

product_env.clear('DISABLE_DEFAULT_CHAT')  # This suite needs the default Director startup.

fake_provider_cli.sign_in(os.environ["HOME"], "claude")  # An everyday sign-in that already exists.
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5",
                  ANGELO_FAKE_CLI_TURN="limit")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
REPORT = OUT / "chat-cards.json"
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [],
         "fixture": "Stand-in claude/codex CLIs, synthetic clicks; no browser, account, network or inference"}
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


def actions():
    return [(action, value) for _, action, value in view_state().get("hits", [])]


def click(action, value=None):
    area, region = chat()
    rect = next(r for r, a, v in view_state()["hits"] if a == action and (value is None or v == value))
    import qa_input
    from angelo_agent.approval_arming import GRANTS
    if action in GRANTS:   # It takes only a click aimed at it (approval_arming): the suite's tick waits for it.
        from angelo_agent import approval_arming

        def found():   # Read again at the click: the card may have moved meanwhile.
            return next(h for h in view_state()["hits"] if h[1] == action and (value is None or h[2] == value))

        def where():
            return qa_input.chat_rect(chat()[1], found()[0])
        return qa_input.aim(window(), where,
                            ready=lambda: approval_arming.view(view_state()).key_armed(tuple(found()[1:])))
    def fire(rect):   # Once its place has settled (a connection control that just appeared or moved takes no press).
        x, y = qa_input.chat_point(chat()[1], rect)
        if action in qa_input.GRANT_ACTIONS:   # It reaches a grant: only a person's click (move, then press).
            return qa_input.press(window(), x, y)
        for kind, event_value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
            window().event_simulate(type=kind, value=event_value, x=x, y=y)
    qa_input.click_settled(view_state, lambda: next((r for r, a, v in view_state().get("hits", [])
                                                     if a == action and (value is None or v == value)), None), fire)


def hover(action, value=None):
    """Move the pointer onto a drawn control, travelling as a person's pointer does."""
    area, region = chat()
    rect = next(r for r, a, v in view_state()["hits"] if a == action and (value is None or v == value))
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    x, y = chat_point(region, rect)
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x - 4, y=y)
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)


def key_over_chat(kind):
    area, region = chat()
    x, y = region.x + region.width // 2, region.y + 60
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    window().event_simulate(type=kind, value='PRESS', x=x, y=y)
    window().event_simulate(type=kind, value='RELEASE', x=x, y=y)


def preferences_open():
    return any(a.type == 'PREFERENCES' for w in bpy.context.window_manager.windows for a in w.screen.areas)


def cli_calls():
    path = OUT / "fake-cli" / "calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def capture_approval_header(name, label):
    from angelo_agent import chat_card_draw, chat_view, rtl_text

    original_header, original_text = chat_card_draw._header, chat_view.text
    samples = []

    def header(top, chips, title, width, size, reserve=0):
        drawn = []

        def record(value, *args, **kwargs):
            if len(args) >= 3 and args[2] == size + 3 and kwargs.get("shaped") is False:
                drawn.append(value)
            return original_text(value, *args, **kwargs)

        with patch.object(chat_view, "text", record):
            y = original_header(top, chips, title, width, size, reserve)
        if isinstance(title, tuple):
            room = chat_card_draw.title_room(width, reserve)
            fits = all(isinstance(row, str) and row == rtl_text.strip_isolates(row) and
                       chat_view.measure(row, size + 3, shaped=False) <= room for row in drawn)
            samples.append(0 < len(title) <= 2 and tuple(drawn) == title and fits)
        return y

    with patch.object(chat_card_draw, "_header", header):
        capture(name)
    state["checks"][label + "_draws_prepared_title_within_blf_width"] = bool(samples) and all(samples)


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_CHAT_CARDS", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=40):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def outcome(call_id):
    """What became of a card's call, and its Approve's arming, for the report (the evidence of a failed check)."""
    from angelo_agent import approval_arming, ui
    controller = ui.get_controller()
    call = controller.pending.get(call_id)
    arming = approval_arming.view(view_state())
    control = arming.controls.get(("approve", call_id))
    return {"pending": call is not None, "approved": bool(call and call.approved),
            "generation": getattr(call, "review_generation", 0) if call else None,
            "reviewed": call_id in controller.reviewed_calls,
            "control": [round(control[0], 3), list(control[1]), control[2], control[3]] if control else None,
            "pointer": list(arming.pointer) if isinstance(arming.pointer, tuple) else str(arming.pointer),
            "rows": [m.get("status") or m.get("role") for m in controller.state["messages"][-3:]]}


def stream_rows(state, evaluate=False):
    """A row streams into the chat (pushing its card, as an app's activity or the agent's progress does), and with
    ``evaluate`` the scene is evaluated again with nothing changed, as an app's reads settle it."""
    from angelo_agent import ui
    controller = ui.get_controller()
    now = time.monotonic()
    if now - state.get("row_at", 0) < 0.1:
        return
    state["row_at"], state["rows"] = now, state.get("rows", 0) + 1
    controller.state["messages"].append({"role": "assistant", "text": "Working on it, step %d." % state["rows"]})
    controller.version += 1
    if evaluate:
        bpy.context.view_layer.update()
    chat()[0].tag_redraw()


def plan_notice_rows(checks):
    """The three plan rows as drawn, from stored notices: a plain Done (what every plan whose results prove no change
    now ends with), Changes applied (a result proved a change; native-fbx-220: a read-only script's row said "Changes
    applied"), and the legacy "Done, scene unchanged" that development builds stored before review 13 (still shown). Each headline must be among the glyphs the chat really drew inside its scissor (qa_text_draws); which
    notice a plan's own results choose is pinned through the providers' plan loops on the host
    (test_native_plan_notice_providers)."""
    import qa_text_draws
    from angelo_agent import codex_plan, plan_notice, ui
    from angelo_agent.ui_text import iface_, notice
    controller = ui.get_controller()
    for text in (plan_notice.NOTHING_CHANGED, plan_notice.FINISHED, codex_plan.NOT_CERTIFIED):
        controller.state["messages"].append(dict(notice(text), role="system"))
    controller.version += 1
    recorder = qa_text_draws.Recorder()
    with recorder:
        recorder.recording = True
        chat()[0].tag_redraw()
        with bpy.context.temp_override(window=window()):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
    shown = [d.text for d in recorder.draws if d.inked and d.shown()]
    state["plan_notice_rows"] = [text for text in shown if "Done" in text or "Changes" in text]
    for key, headline in (("read_only", iface_("Done, scene unchanged")), ("unknown", iface_("Done")),
                          ("changed", iface_("Changes applied"))):
        # The headline opens a drawn row, alone or before a separator, never as part of another (Done, scene...).
        opens = re.compile(re.escape(headline) + r"(?![,\w])")
        checks["plan_row_%s_says_%s" % (key, key)] = any(opens.match(text.strip()) for text in shown)


def approval_call(identity, name, arguments):
    from angelo_agent import ui
    from angelo_agent.controller import ToolCall
    from angelo_agent.tool_specs import validate_call
    controller = ui.get_controller()
    call = ToolCall(identity, name, validate_call(name, arguments), ui.document_key(), approval=True)
    if name == "angelo_scene_program":
        # This display-only fixture inserts a pending card without the tool
        # queue. Reproduce its normal admission/review preparation; drawing
        # deliberately never constructs missing program review snapshots.
        from angelo_agent.blender_tools import BlenderExecutor
        from angelo_agent.approval_review import prepare_review
        executor = BlenderExecutor(window())
        executor.studio_context = controller
        call.precondition = prepare_review(call, controller._precondition(call, executor))
    controller.pending[call.id] = call
    chat()[0].tag_redraw()
    return call


def tick():
    try:
        assert time.monotonic() - started < 240, "Chat-cards fixture timed out in " + state["phase"]
        from angelo_agent import director, ui, quick_connect, chat_view, voice
        checks, phase = state["checks"], state["phase"]
        controller = ui.get_controller()
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: not ui._authentication.running and ("welcome_connect", "claude_subscription") in actions()):
                return .2
            click("welcome_connect", "claude_subscription")
            state["phase"] = "claude_ready"
            return .3
        if phase == "claude_ready":
            if not wait(lambda: quick_connect.flow("claude_subscription") is None and controller.models and ui.connection_available()):
                return .2
            record = ui.connections().records[controller.state["connection_id"]]
            checks["signed_in_cli_reused_without_a_login"] = record["reuse_native"] and not any(
                c["tool"] == "claude" and c["arguments"][:2] == ["auth", "login"] for c in cli_calls())
            checks["no_microphone_on_claude"] = not any(a == "voice" for a, _ in actions())
            area, _ = chat()
            area.spaces.active.history[-1].body = "Make the cube red"
            key_over_chat('RET')
            state["phase"] = "limit"
            return .3
        if phase == "limit":
            if not wait(lambda: not controller.busy and any(m["role"] == "error" for m in controller.state["messages"])
                        and ("welcome_switch", None) in actions()):
                return .2
            capture("cards-1-usage-limit.png")
            error = next(m for m in controller.state["messages"] if m["role"] == "error")
            from angelo_agent import first_run
            notice = first_run.notice(error["text"])
            checks["limit_notice_names_the_reset_time"] = notice and notice["kind"] == "limit" and notice["reset"] == "4:30pm (UTC)"
            checks["stored_error_text_unchanged"] = error["text"].startswith("You've hit your session limit")
            checks["limit_offers_switch_and_other_provider"] = ("welcome_connect", "codex_subscription") in actions()
            checks["limit_never_opens_preferences"] = not preferences_open()
            hover("welcome_switch")
            state["phase"] = "limit_hover"
            return .3
        if phase == "limit_hover":
            capture("cards-1b-notice-action-hover.png")
            checks["notice_action_hovers_with_a_hand"] = (view_state().get("hover") == ("welcome_switch", None)
                                                          and view_state().get("cursor") == 'HAND_POINT')
            click("welcome_switch")
            state["phase"] = "switch"
            return .4
        if phase == "switch":
            popover = view_state().get("popover")
            if not wait(lambda: view_state().get("popover")):
                return .2
            capture("cards-2-switch-connection-picker.png")
            checks["switch_connection_opens_the_in_chat_picker"] = popover["kind"] == "models" and not preferences_open()
            key_over_chat('ESC')
            state["phase"] = "connect_chatgpt"
            return .3
        if phase == "connect_chatgpt":
            if not wait(lambda: not view_state().get("popover") and ("welcome_connect", "codex_subscription") in actions()):
                return .2
            click("welcome_connect", "codex_subscription")
            state["phase"] = "chatgpt_ready"
            return .3
        if phase == "chatgpt_ready":
            if not wait(lambda: quick_connect.flow("codex_subscription") is None and controller.selection_provider == "codex_subscription"
                        and controller.selection_models):
                return .2
            checks["chatgpt_connected_from_the_notice"] = any(c["tool"] == "codex" and c["arguments"][-1:] == ["login"] for c in cli_calls())
            voice._audio_tools_ready = True  # As on a Mac with ffmpeg and ffplay installed.
            chat()[0].tag_redraw()
            state["phase"] = "voice_default_off"
            return .4
        if phase == "voice_default_off":
            # Hidden at 1.0 unless the person opts in, even where it could work.
            checks["microphone_hidden_by_default_even_where_voice_works"] = (
                not ui.preferences().experimental_voice and not any(a == "voice" for a, _ in actions()))
            ui.preferences().experimental_voice = True
            chat()[0].tag_redraw()
            state["phase"] = "voice_on"
            return .3
        if phase == "voice_on":
            # Voice is macOS-only (its check below says so); elsewhere the control never appears, so waiting for it
            # timed out every Linux run before the later phases (the single-click ones) were reached.
            if sys.platform == "darwin" and not wait(lambda: any(a == "voice" for a, _ in actions())):
                return .2
            capture("cards-3-codex-microphone.png")
            checks["microphone_on_codex_with_audio_tools"] = sys.platform != "darwin" or any(a == "voice" for a, _ in actions())
            voice._audio_tools_ready = False  # No ffmpeg: the control disappears instead of failing on click.
            chat()[0].tag_redraw()
            state["phase"] = "voice_off"
            return .3
        if phase == "voice_off":
            if not wait(lambda: not any(a == "voice" for a, _ in actions())):
                return .2
            checks["no_microphone_without_audio_tools"] = True
            ui.preferences().experimental_voice = False
            controller.state["messages"].append({"role": "error", "text": "API Error: Connection error."})
            controller.version += 1
            state["phase"] = "offline"
            return .4
        if phase == "offline":
            capture("cards-4-offline.png")
            from angelo_agent import first_run
            checks["offline_error_gets_a_plain_headline"] = first_run.notice("API Error: Connection error.")["kind"] == "offline"
            checks["offline_offers_switch_connection"] = ("welcome_switch", None) in actions()
            state["script"] = approval_call("fixture-script", "angelo_execute_python",
                {"description": "Bevel the cube", "code": "import bpy\nbpy.ops.object.modifier_add(type='BEVEL')"}).id
            state["phase"] = "script"
            return .4
        if phase == "script":
            if not wait(lambda: ("approve", state["script"]) in actions()):
                return .2
            capture("cards-5-script-approval.png")
            checks["one_approve_button"] = sum(a == "approve" for a, _ in actions()) == 1
            # A new chat is in Auto, so the script card also offers Always allow scripts, which starts off.
            checks["script_card_offers_always_allow_in_auto"] = ("script_always_allow", state["script"]) in actions()
            # 2.0.1: Run once, Allow for this session and Always allow, all on the card.
            checks["script_card_offers_allow_for_this_session"] = ("script_session_allow", state["script"]) in actions()
            checks["always_allow_scripts_starts_off"] = ui.preferences().always_allow_scripts is False
            # Not the Preferences editor (as a script, an add-on or a keymap would): the real setter changes nothing.
            ui.preferences().always_allow_scripts = True
            checks["only_the_person_turns_always_allow_on"] = ui.preferences().always_allow_scripts is False
            view = bpy.context.preferences.view
            languages = {item.identifier for item in view.bl_rna.properties["language"].enum_items}
            state["card_languages"] = [code for code in ("de_DE", "ar_EG")
                                       if bpy.app.build_options.international and code in languages]
            state["phase"] = "script_languages"
            return .1
        if phase == "script_languages":
            shown = state.pop("card_shown", None)
            if shown:
                if not wait(lambda: ("approve", state["script"]) in actions()):
                    state["card_shown"] = shown
                    return .2
                capture_approval_header(f"cards-5-script-approval-{shown[:2]}.png", shown)
                checks[f"script_card_keeps_its_actions_in_{shown}"] = all(
                    (action, state["script"]) in actions()
                    for action in ("approve", "script_session_allow", "script_always_allow"))
                checks[f"script_card_labels_are_translated_in_{shown}"] = all(
                    bpy.app.translations.pgettext_iface(label) != label
                    for label in ("Allow for this session", "Always allow"))
                qa_look.restore(state.pop("card_look"))
            if state["card_languages"]:
                state["card_shown"] = state["card_languages"].pop(0)
                state["card_look"] = qa_look.apply(language=state["card_shown"])
                chat()[0].tag_redraw()
                return .6
            chat()[0].tag_redraw()
            state["phase"] = "script_original_look"
            return .3
        if phase == "script_original_look":
            if not wait(lambda: ("approve", state["script"]) in actions()):
                return .2
            click("approve", state["script"])
            state["phase"] = "script_reviewed"
            return .4
        if phase == "script_reviewed":
            call = controller.pending.get(state["script"])
            if not wait(lambda: state["script"] in controller.reviewed_calls):
                return .2
            capture("cards-6-script-code-shown.png")
            checks["first_approve_click_reveals_the_code"] = ("approval", state["script"]) in view_state().get("expanded", set())
            checks["first_approve_click_runs_nothing"] = call is not None and call.approval and not call.approved
            checks["the_chat_says_the_change_was_ignored"] = any(
                "only you can change it" in (m.get("text") or "") for m in controller.state["messages"])
            click("decline", state["script"])
            state["phase"] = "session_card"
            return .4
        if phase == "session_card":   # 2.0.1: Allow for this session, the chat's line, and its Turn off.
            if not wait(lambda: state["script"] not in controller.pending):
                return .2
            controller.set_options(approval="AUTO_BOUNDED")
            state["session"] = approval_call("fixture-session", "angelo_execute_python",
                                             {"description": "Read a value", "code": "result = 1"}).id
            state["phase"] = "session_press"
            return .4
        if phase == "session_press":
            if not wait(lambda: ("script_session_allow", state["session"]) in actions()):
                return .2
            click("script_session_allow", state["session"])   # Aimed: it arms first (approval_arming).
            state["phase"] = "session_line"
            return .4
        if phase == "session_line":
            if not wait(lambda: controller.trusted_scripts and view_state().get("standing_line")):
                return .2
            capture("cards-6b-session-allowed-line.png")
            checks["allow_for_this_session_trusts_this_chat"] = controller.trusted_scripts
            checks["the_chat_says_scripts_run_without_asking"] = "without asking" in view_state()["standing_line"]
            checks["the_line_offers_turn_off"] = ("script_standing_off", "session") in actions()
            click("script_standing_off", "session")
            state["phase"] = "session_off"
            return .4
        if phase == "session_off":
            if not wait(lambda: not controller.trusted_scripts):
                return .2
            capture("cards-6c-session-turned-off.png")
            checks["turn_off_ends_the_session_consent"] = not controller.trusted_scripts
            checks["the_line_is_gone"] = ("script_standing_off", "session") not in actions()
            if state["session"] in controller.pending:
                controller.decline_tool(state["session"])
            state["phase"] = "program"
            return .4
        if phase == "program":
            if not wait(lambda: state["script"] not in controller.pending):
                return .2
            program = {"mode": "APPLY", "read_set": [], "write_set": [], "expected_checks": [],
                       "operations": [{"kind": "create_primitive", "target": None,
                                       "parameters": {"primitive": "CUBE", "alias": "ui_cube", "name": "Cube.001", "size": 2}},
                                      {"kind": "material_principled", "target": "$ui_cube",
                                       "parameters": {"name": "Fixture Red", "inputs": {"Base Color": [0.8, 0.1, 0.1, 1]}}}]}
            # Auto would approve a bounded program at once (with no turn running, cancel it): show its card in Ask.
            controller.set_options(approval="ASK")
            call = approval_call("fixture-program", "angelo_scene_program", program)
            call.target_labels, call._target_labels_prepared = {"$ui_cube": "Cube.001"}, True
            state["program"] = call.id
            state["phase"] = "program_card"
            return .4
        if phase == "program_card":
            if not wait(lambda: ("approve", state["program"]) in actions()):
                return .2
            capture("cards-7-program-approval.png")
            from angelo_agent.approvals import approval_message, review_arguments
            call = controller.pending[state["program"]]
            checks["program_card_preparation_runs_nothing"] = (
                not call.approved and not call.authorized
                and "Cube.001" not in bpy.data.objects and "Fixture Red" not in bpy.data.materials)
            message = approval_message(call.name, review_arguments(call), target_labels=call.target_labels)
            shown = message["title"] + message["body"] + message["warning"]
            checks["program_card_has_no_jargon_or_handles"] = not any(word in shown for word in (
                "$ui_cube", "declared revision", "journaled", "native action", "Native action"))
            checks["program_card_names_the_object"] = "“Cube.001”" in shown
            hover("approve", state["program"])
            state["phase"] = "program_hover"
            return .3
        if phase == "program_hover":
            capture("cards-7b-approve-hover.png")
            checks["approve_hovers_with_a_hand"] = (view_state().get("hover") == ("approve", state["program"])
                                                    and view_state().get("cursor") == 'HAND_POINT')
            # The same card's Details, opened: the complete exact review in a framed mono block.
            view_state()["expanded"].add(("approval", state["program"]))
            chat()[0].tag_redraw()
            state["phase"], state["details_waits"] = "program_details", 0
            return .4
        if phase == "program_details":
            state["details_waits"] += 1
            if not view_state().get("last_detail_rows") and state["details_waits"] < 20:
                chat()[0].tag_redraw()
                return .2
            from angelo_agent import chat_card_draw, chat_view
            import qa_text_draws
            blocks, code, card_draw = [], chat_card_draw._code, chat_card_draw.draw
            recorder, live = qa_text_draws.Recorder(), {"mine": False}

            def matching(role, message, rows, key, top, bottom, ctx):   # The program call's own card only.
                live["mine"] = key == state["program"]
                try:
                    return card_draw(role, message, rows, key, top, bottom, ctx)
                finally:
                    live["mine"] = False

            def details(rows, y, width, size, line_height, band, font):
                """That card's Details block: the glyphs it submitted to blf (qa_text_draws), and the geometry the rows
                that should show are read with (each baseline inside the band, as the chat draws its transcript)."""
                if not live["mine"]:
                    return code(rows, y, width, size, line_height, band, font)
                start, recorder.recording = len(recorder.draws), True
                try:
                    return code(rows, y, width, size, line_height, band, font)
                finally:
                    recorder.recording = False
                    blocks.append({"draws": recorder.draws[start:], "top": y - 8 - line_height + 6,
                                   "line_height": line_height, "band": band,   # The scissor it is meant to draw in:
                                   "viewport": qa_text_draws.intended(view_state()["message_viewport"],
                                                                      chat_view._scale), "scale": chat_view._scale})
            with recorder, patch.object(chat_card_draw, "draw", matching), \
                    patch.object(chat_card_draw, "_code", details):
                capture("cards-7c-program-details.png")
            rows = view_state().get("last_detail_rows", ())
            checks["program_details_drawn_in_mono"] = bool(rows) and view_state().get("last_detail_font") == chat_view._mono
            # The rows that should show are read from the call's whole published review (never from what reached
            # _code), and must be exactly the inked rows this card's Details block handed to blf, in order, in mono;
            # each row whole, cut or past the transcript's band as the layout places it (qa_text_draws.placement,
            # judge_rows; the reviews of a8e4be4adc2 .. a428a4e5999, MUST 6).

            def judged(block):
                top, line, band = block["top"], block["line_height"], block["band"]
                kept = [(str(row).rstrip(), top - index * line) for index, row in enumerate(rows)
                        if band[0] - line <= top - index * line <= band[1] and str(row).strip()]
                wanted = [text for text, _baseline in kept]
                places = [qa_text_draws.placement(baseline, line, band) for _text, baseline in kept]
                at = [baseline * block["scale"] for _text, baseline in kept]   # Where the layout put each row.
                rows_judged = qa_text_draws.judge_rows(block["draws"], wanted, places, block["viewport"], at)
                return {"wanted": len(wanted), "drawn": len(rows_judged["seen"]), "places": places,
                        "same": rows_judged["submitted"] and bool(rows_judged["seen"]),
                        "mono": all(d.font == chat_view._mono for d in block["draws"] if d.inked),
                        "in_clip": rows_judged["placed"]}
            state["details_rows_painted"] = [judged(b) for b in blocks]
            checks["program_details_rows_painted"] = bool(blocks) and all(
                j["wanted"] and j["same"] and j["mono"] and j["in_clip"] for j in state["details_rows_painted"])
            checks["program_details_keep_one_action_row"] = all(
                (a, state["program"]) in actions() for a in ("approve", "decline", "review"))
            view = bpy.context.preferences.view
            languages = {item.identifier for item in view.bl_rna.properties["language"].enum_items}
            if bpy.app.build_options.international and "ar_EG" in languages:
                view.language, view.use_translate_interface = "ar_EG", True
                chat()[0].tag_redraw()
                state["phase"], state["details_waits"] = "program_arabic", 0
                return .6
            click("decline", state["program"])
            state["phase"] = "stream_program"
            return .4
        if phase == "program_arabic":
            state["details_waits"] += 1
            if not view_state().get("last_detail_rows") and state["details_waits"] < 20:
                chat()[0].tag_redraw()
                return .2
            if not wait(lambda: ("decline", state["program"]) in actions()):
                return .2
            capture_approval_header("cards-7d-program-details-arabic.png", "arabic_program")
            from angelo_agent import chat_view
            # Arabic detail text uses the shaping font (the mono font has no Arabic forms), never reversed mono.
            checks["arabic_details_use_the_shaping_font"] = view_state().get("last_detail_font") == chat_view._font
            checks["arabic_card_keeps_its_actions"] = all(
                (a, state["program"]) in actions() for a in ("approve", "decline", "review"))
            bpy.context.preferences.view.language = "en_US"
            bpy.context.preferences.view.ui_scale = 1.5  # The card at the canvas's one scale factor.
            chat()[0].tag_redraw()
            state["phase"] = "program_scaled"
            return .6
        if phase == "program_scaled":
            if not wait(lambda: ("decline", state["program"]) in actions()):
                return .2
            capture_approval_header("cards-7e-program-details-scale-1.5.png", "scaled_program")
            checks["scaled_card_keeps_its_actions"] = all(
                (a, state["program"]) in actions() for a in ("approve", "decline", "review"))
            bpy.context.preferences.view.ui_scale = 1.0
            chat()[0].tag_redraw()
            state["phase"] = "program_decline"
            return .6
        if phase == "program_decline":
            if not wait(lambda: ("decline", state["program"]) in actions()):
                return .2
            click("decline", state["program"])
            state["phase"] = "stream_program"
            return .4
        # 2.0.1 (the maintainer: "I have to double click approve", then 5, then 6-8 clicks while an app drove the
        # chat): ONE aimed click approves while rows stream in and push the card, and a reviewed script runs on one
        # click while the scene keeps re-evaluating (no "Asked again").
        if phase == "stream_program":
            if not wait(lambda: state["program"] not in controller.pending):
                return .2
            bpy.context.preferences.view.language = "en_US"
            controller.set_options(approval="ASK")
            controller.busy = True   # Inside a turn, as the agent's own calls are: an approved call runs.
            controller.request_checkpoint = "9cf4e420-dcdb-4f45-bc8a-d9d439ce9aac"
            for index in range(40):   # A working session: the transcript fills the chat, as it does after a while.
                controller.state["messages"].append({"role": "assistant", "text": "Earlier step %d." % index})
            controller.version += 1
            program = {"mode": "APPLY", "read_set": [], "write_set": [], "expected_checks": [],
                       "operations": [{"kind": "create_primitive", "target": None,
                                       "parameters": {"primitive": "CUBE", "alias": "s", "name": "Stream", "size": 1}}]}
            # The controller's own pending-call path, as a turn's call takes it (request_tool, then the pump shows
            # its card): a detached ToolCall has no invocation digest, so its Approve can never authorize it.
            state["results"] = {}
            controller.request_tool("fixture-stream", "angelo_scene_program", program,
                                    lambda result: state["results"].__setitem__("stream", result))
            state.update(stream=controller.state["id"] + "/fixture-stream", rows=0, clicks=0)
            state["phase"] = "stream_click"
            return .2
        if phase in ("stream_click", "stream_wait"):
            stream_rows(state)
            if phase == "stream_click":
                if not wait(lambda: ("approve", state["stream"]) in actions()):
                    return .1
                state["stream_before"] = outcome(state["stream"])
                click("approve", state["stream"])   # One aimed click; rows keep streaming meanwhile.
                state["clicks"] += 1
                state["phase"], state["stream_since"] = "stream_wait", time.monotonic()
                return .1
            call = controller.pending.get(state["stream"])
            if "stream" not in state["results"] and time.monotonic() - state["stream_since"] < 8:
                return .1
            capture("cards-7c-one-click-while-streaming.png")
            state["stream_outcome"] = outcome(state["stream"])
            result = state["results"].get("stream") or {}
            checks["one_click_approves_while_rows_stream_in"] = (state["clicks"] == 1 and state["rows"] >= 3
                and (call is None or call.approved) and "error" not in result
                and (result.get("live_revisions") or {}).get("status") == "COMMITTED")
            state["phase"] = "stream_script"
            return .2
        if phase == "stream_script":
            controller.set_options(approval="ASK")
            controller.request_tool("fixture-stream-script", "angelo_execute_python",
                                    {"description": "Read a value", "code": "result = 1"},
                                    lambda result: state["results"].__setitem__("script", result))
            state["sscript"] = controller.state["id"] + "/fixture-stream-script"
            state["phase"] = "stream_script_review"
            return .3
        if phase == "stream_script_review":
            if not wait(lambda: ("approve", state["sscript"]) in actions()):
                return .2
            click("approve", state["sscript"])   # Review & run once: its first press opens the code (by design).
            state["phase"] = "stream_script_click"
            return .4
        if phase in ("stream_script_click", "stream_script_wait"):
            stream_rows(state, evaluate=True)
            if phase == "stream_script_click":
                if not wait(lambda: state["sscript"] in controller.reviewed_calls):
                    return .1
                click("approve", state["sscript"])   # Run once: one press, the scene re-evaluating meanwhile.
                state["phase"], state["stream_since"] = "stream_script_wait", time.monotonic()
                return .1
            call = controller.pending.get(state["sscript"])
            if call is not None and time.monotonic() - state["stream_since"] < 8:
                return .1
            capture("cards-7d-one-click-runs-the-reviewed-script.png")
            state["stream_script_outcome"] = outcome(state["sscript"])
            controller.busy = False
            checks["one_click_runs_a_reviewed_script_while_the_scene_updates"] = (call is None
                and bool((state["results"].get("script") or {}).get("success")) and not any(
                "asking again" in (m.get("text") or "") for m in controller.state["messages"][-40:]))
            state["phase"] = "snapshot_settings"
            return .4
        if phase == "snapshot_settings":
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.checkpoint_settings('INVOKE_DEFAULT')
            checks["restore_operator_named_plainly"] = bpy.types.ANGELO_OT_restore_checkpoint.bl_label == "Restore Snapshot"
            state["phase"] = "snapshot_dialog"
            return .6
        if phase == "snapshot_dialog":
            capture("cards-8-snapshot-settings.png")
            window().event_simulate(type='ESC', value='PRESS', x=20, y=20)
            window().event_simulate(type='ESC', value='RELEASE', x=20, y=20)
            checks["never_opened_preferences"] = not preferences_open()
            state["phase"] = "translation"
            return .4
        if phase == "translation":
            # The display-time path: a language switch, and a template translated by the shipped catalogue
            # (locale/angelo) with its value kept. Needs a build with WITH_INTERNATIONAL and the catalogues.
            from angelo_agent.ui_text import iface_
            view = bpy.context.preferences.view
            languages = {item.identifier for item in view.bl_rna.properties["language"].enum_items}
            if bpy.app.build_options.international and "fr_FR" in languages:
                view.language, view.use_translate_interface = "fr_FR", True
                template = "Usage limit reached · resets {time}"
                french = bpy.app.translations.pgettext_iface(template)
                shown = iface_(template, time="4:30pm (UTC)")
                state["translated_template"] = shown
                checks["templates_translate_at_display_time"] = (
                    french != template and shown == french.format(time="4:30pm (UTC)") and "4:30pm (UTC)" in shown)
                chat()[0].tag_redraw()
                state["phase"] = "translated"
                return .4
            state["translation_runtime"] = ("not available in this build (international=%s, fr_FR listed=%s); "
                                            "extraction readiness is pinned by test_native_first_run" %
                                            (bpy.app.build_options.international, "fr_FR" in languages))
            state["phase"] = "plan_notices"
            return .2
        if phase == "translated":
            capture("cards-9-translated-notice.png")
            bpy.context.preferences.view.language = "en_US"
            state["phase"] = "plan_notices"
            return .2
        if phase == "plan_notices":   # A plan's closing row says what its operations did (plan_notice).
            plan_notice_rows(checks)
            capture("cards-10-plan-notices.png")
            state["phase"] = "done"
            return .2
        if phase == "done":
            finish()
            return None
    except Exception as error:
        if "card_look" in state:
            qa_look.restore(state.pop("card_look"))
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (aimed clicks: qa_input.aim)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)   # An aimed click lands first.
