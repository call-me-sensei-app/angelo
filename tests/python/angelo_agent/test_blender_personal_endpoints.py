# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's own model server (a personal endpoint) in the real app, with no team sign-in at all.

Two fake model servers on 127.0.0.1 list two models each and answer Responses requests with a tool call and their own
token counts (one per 4 characters of the prompt, a made-up tokenizer): ``roomy`` keeps any request and says nothing
of its window, so the check measures it with a long request (answered after a pause, as a local model does);
``short`` serves its models a 4096-token context and says so through an Ollama-style API (``/api/ps``,
``/api/show``). Then checks and captures:

1. AI Providers shows "Your model servers" with nothing in it; a script's Add is refused;
2. the person's press on the section's Add opens the sheet; Find models on an address where nothing listens says so;
   then the address is typed, Find models lists both models, the second is ticked too, and Add server adds it with no
   key;
3. the new server is tested at once; while it runs, the sheet names the step (the long request) and its time; a tool
   call, its result, streaming and the context check all pass; it is ready, offered in the chat's picker with both
   models labelled untested, and its file holds no key;
4. the ``short`` server lists more models than the add sheet shows: the sheet's tallest add state, captured in the
   run's language and in Arabic; it is added the same way: Test connection reads its window from the server, never
   sends the long request, and names the short window and what to change first in the report; every control of the
   sheet is in its keyboard order; the sheet is captured in Arabic (right to left) and at a large UI scale (narrow);
   its row says a problem was found;
5. the managed policy's AllowPersonalConnections turned off: the section and both connections go; turned on again,
   they come back;
6. the person's Manage on the first server and Remove, confirmed: the server and its connection are gone.

Nothing leaves 127.0.0.1, the key store is off, no model runs. Screenshots and ``personal-endpoints.json`` go to
ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and not bpy.app.background
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-personal-endpoints-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_waits  # noqa: E402
import qa_look  # noqa: E402  (the one way a suite changes the language or scale)
START = qa_look.current()   # The run's own look (its variant's language and scale), put back after each change.

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402  (the person's press, which C mints a ticket for)
import qa_hit  # noqa: E402  (surface points to window pixels)
from angelo_agent import (chat_view, endpoint_check_context, endpoint_connections, managed_policy,  # noqa: E402
                          personal_endpoint_ui as personal, personal_endpoints, providers_page_host as page,
                          providers_page_personal,
                          team_account_ui, ui, ui_kit_field, ui_text)
from angelo_agent.personal_endpoint_sheet import MAX_SHOWN, PersonalEndpointSheet  # noqa: E402

bpy.context.preferences.view.show_splash = False
WAIT_S = 30   # x the runner's timeout scale
state = {"phase": "boot", "success": False, "checks": {},
         "fixture": "Two fake model servers on 127.0.0.1; no team, no network, no key store, no model"}
seen = {"roomy": [], "short": []}   # (method, path, an authorization header was sent, prompt tokens) per request.
LONG_TOKENS = 2000   # ``roomy`` holds a request longer than this until the suite has captured its testing step.
step_captured = threading.Event()   # Set by the suite once the step is captured; the held request is then answered.
CLOSED = "http://127.0.0.1:9"        # Nothing listens there (the discard port).


def server_for(name, window, reports=False, models=("family-a:7b", "family-b-instruct")):
    class ModelServer(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send(self, status, body, kind="application/json"):
            data = body.encode()
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            seen[name].append(("GET", self.path, bool(self.headers.get("authorization")), 0))
            if reports and self.path == "/api/ps":   # Ollama's loaded models, each with the context it serves.
                return self._send(200, json.dumps({"models": [{"name": m, "model": m, "context_length": window}
                                                              for m in ("family-a:7b", "family-b-instruct:latest")]}))
            self._send(200, json.dumps({"data": [{"id": m} for m in models]}))

        def do_POST(self):  # noqa: N802
            request = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            text = json.dumps(request.get("input"))
            seen[name].append(("POST", self.path, bool(self.headers.get("authorization")), len(text) // 4 + 7))
            if reports and self.path == "/api/show":   # The model's own maximum.
                return self._send(200, json.dumps({"model_info": {"family.context_length": 131072}}))
            tokens = min(len(text) // 4 + 7, window)
            if len(text) // 4 > LONG_TOKENS:   # The step shows while the request is held (capped: never a bet).
                step_captured.wait(WAIT_S * qa_waits.timeout_scale())
            answered = "function_call_output" in text
            if request.get("tools") and not answered:
                events = [{"type": "response.output_item.done", "item": {
                    "type": "function_call", "call_id": "c1", "name": "angelo_check", "arguments": '{"ok": true}'}}]
            else:
                events = [{"type": "response.output_text.delta", "delta": "%d\n" % n} for n in range(1, 30)]
            events.append({"type": "response.completed", "response": {"status": "completed",
                                                                        "usage": {"input_tokens": tokens}}})
            body = "".join("data: %s\n\n" % json.dumps(e) for e in events)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("connection", "close")
            self.end_headers()
            for chunk in body.split("\n\n")[:-1]:   # Spaced pieces: the streaming check sees them arrive.
                self.wfile.write((chunk + "\n\n").encode())
                self.wfile.flush()
                time.sleep(0.02)

    server = ThreadingHTTPServer(("127.0.0.1", 0), ModelServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % server.server_address[1]


# ``short`` lists more models than the add sheet shows (a busy Ollama): the sheet's tallest add state.
CROWD = ("family-a:7b", "family-b-instruct") + tuple("family-c-%02d:3b" % i for i in range(MAX_SHOWN + 1))
ROOMY, SHORT = server_for("roomy", 10 ** 9), server_for("short", 4096, reports=True, models=CROWD)


def save():
    (OUT / "personal-endpoints.json").write_text(json.dumps(state, indent=2))


def capture(file, window):
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / file))


def prefs_window():
    return next((w for w in bpy.context.window_manager.windows
                 if any(a.type == 'PREFERENCES' for a in w.screen.areas)), None)


def template(text):
    return getattr(text, "template", text)


def waited(label):
    """True while ``label``'s bounded wait lasts; the wait's end fails the suite with its name."""
    deadline = state.setdefault("deadlines", {}).setdefault(label, time.monotonic() + WAIT_S * qa_waits.timeout_scale())
    assert time.monotonic() < deadline, "waited too long for " + label
    return True


def heading_drawn():
    """The last drawing lists the section under its title in the interface's current language."""
    from angelo_agent import providers_page_personal, ui_text
    drawn = page.states_drawn[-1] if page.states_drawn else {}
    return ui_text.iface_(providers_page_personal.TITLE) in (drawn.get("sections") or ())


def drawn_page():
    drawn = page.states_drawn[-1] if page.states_drawn else {}
    return json.dumps({k: list(v) if isinstance(v, (list, tuple)) else v for k, v in drawn.items()
                       if isinstance(v, (list, tuple, str, int, bool))}, ensure_ascii=False)   # Read as drawn.


def press(action, value, label):
    """The person's press on the page's control ``(action, value)``, scrolled into view first; False until pressed.
    ``label`` names this press's own bounded wait."""
    prefs = prefs_window()
    area = next(a for a in prefs.screen.areas if a.type == 'PREFERENCES')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    plan = page.plan_for(region)
    rect = next((r for r, a, v in (plan.hits if plan else ()) if a == action and v == value), None)
    if rect is None or not (24 <= rect[1] and rect[1] + rect[3] <= region.height - 24):
        if waited(label + " in view"):   # Below the page's view (its plan places only what shows): scroll down.
            scroll = bpy.ops.view2d.scroll_down if rect is None or rect[1] < 24 else bpy.ops.view2d.scroll_up
            with bpy.context.temp_override(window=prefs, area=area, region=region):
                scroll()
        return False
    qa_input.press(prefs, *qa_hit.point(qa_hit.PIXELS, region, rect))
    return True


def framed(label):
    """True once the page shows the "Your model servers" section's top in the upper part of its view, found by the
    section's id (``Plan.anchors``), so in any interface language; scrolls toward it until then (``label`` names this
    bounded wait)."""
    prefs = prefs_window()
    area = next(a for a in prefs.screen.areas if a.type == 'PREFERENCES')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    plan = page.plan_for(region)
    y = (plan.anchors if plan else {}).get(providers_page_personal.SECTION_ID)
    if y is not None and region.height * 0.5 <= y <= region.height - 30:
        return True
    if waited(label):
        scroll = bpy.ops.view2d.scroll_up if y is not None and y > region.height - 30 else bpy.ops.view2d.scroll_down
        with bpy.context.temp_override(window=prefs, area=area, region=region):
            scroll()
    return False


def drawn_text():
    """Every line of text the page draws now, joined (what the person can read in its view)."""
    prefs = prefs_window()
    area = next(a for a in prefs.screen.areas if a.type == 'PREFERENCES')
    plan = page.plan_for(next(r for r in area.regions if r.type == 'WINDOW'))
    return " ".join(op[1] for op in (plan.ops if plan else ()) if op[0] == "text")


def by_address(address):
    return next((e for e in personal.endpoints() if e.base_url == address), None)


def records_of(endpoint):
    return [r for r in ui.connection_records().values() if r.get("endpoint") == endpoint.id] if endpoint else []


def tick():
    try:
        ui.pump()
        phase = state["phase"]
        if phase == "boot":
            window = bpy.context.window_manager.windows[0]
            state["checks"]["no_team_signed_in"] = not team_account_ui.signed_in()
            with bpy.context.temp_override(window=window):
                bpy.ops.angelo.settings()
            state["phase"] = "page"
            return .6
        if phase == "page":
            if not framed("the section in view"):
                return .3
            capture("1-ai-providers-your-model-servers.png", prefs_window())
            qa_look.apply(language="de_DE")
            state["phase"] = "page_de"
            return .6
        if phase in ("page_de", "page_ar"):   # Found by its id in every language (Plan.anchors).
            if not framed("the section in view, " + phase):
                return .3
            code = phase[-2:]
            capture("1-ai-providers-your-model-servers-%s.png" % code, prefs_window())
            state["checks"]["section_found_in_" + code] = True
            qa_look.apply(language="ar_EG") if code == "de" else qa_look.restore(START)
            state["phase"] = "page_ar" if code == "de" else "page_checks"
            return .6
        if phase == "page_checks":
            # Back in the run's own language: the page is laid out again first. Read before that, its last drawing
            # is still Arabic, and the Add control just moved, so C takes a press on it as unarmed (grant_hints) and
            # nothing opens.
            state.setdefault("details", {})["page_drawn_at_checks"] = drawn_page()   # What a failure read.
            if not heading_drawn() and waited("the page drawn in the run's language again"):
                next(a for a in prefs_window().screen.areas if a.type == 'PREFERENCES').tag_redraw()
                return .2
            prefs = prefs_window()
            state["checks"]["section_drawn_empty"] = (heading_drawn()
                                                      and not personal.endpoints())
            area = next(a for a in prefs.screen.areas if a.type == 'PREFERENCES')
            from angelo_agent import grant_guard
            with bpy.context.temp_override(window=prefs, area=area):
                try:   # A script's Add (no press C saw): refused.
                    scripted = str(bpy.ops.angelo.personal_endpoint('INVOKE_DEFAULT', endpoint=""))
                except RuntimeError as error:
                    scripted = str(error)
            refusal = (grant_guard.NOT_YOURS, ui_text.rpt_(grant_guard.NOT_YOURS))   # As shown in any language.
            state["checks"]["a_scripted_add_is_refused"] = any(r in scripted for r in refusal) and page._sheet is None
            state["phase"], state["adding"] = "add_press", ROOMY
            return .2
        if phase == "add_press":
            if press("personal_endpoint", "", "Add for " + state["adding"]):
                state["phase"] = "add_sheet"
                return .5
            return .2
        if phase == "add_sheet":
            if not isinstance(page._sheet, PersonalEndpointSheet) and waited("the add sheet the person's press opens"):
                return .2
            sheet, host = page._sheet, page._SheetHost(page._sheet)
            sheet.act("field", "address", host)
            if state["adding"] == ROOMY and "nothing_there_said" not in state["checks"]:
                ui_kit_field.paste(sheet.address, CLOSED)
                sheet.act("find", None, host)
                state["phase"] = "finding_nothing"
                return .3
            ui_kit_field.field_key(sheet.address, 'BACK_SPACE', command=True)   # The whole address, as Cmd+Delete.
            ui_kit_field.paste(sheet.address, state["adding"])
            sheet.act("find", None, host)
            state["phase"] = "finding"
            return .3
        if phase == "finding_nothing":
            search = personal.discovery(page._sheet.token)
            if (not search or search[0] == "running") and waited("Find models where nothing listens"):
                return .2
            capture("2a-add-sheet-nothing-there.png", prefs_window())
            state["checks"]["nothing_there_said"] = search[0] == "failed" and not page._sheet.found
            state["phase"] = "add_sheet"
            return .2
        if phase == "finding":
            sheet, host = page._sheet, page._SheetHost(page._sheet)
            if not sheet.found and waited("models found"):
                return .2
            first = state["adding"] == ROOMY
            if first:
                state["checks"]["models_listed_in_the_servers_order"] = sheet.found == ["family-a:7b", "family-b-instruct"]
                state["checks"]["first_model_ticked"] = sheet.chosen == ["family-a:7b"]
                sheet.act("model", "family-b-instruct", host)
                state["checks"]["second_model_ticked"] = sheet.chosen == ["family-a:7b", "family-b-instruct"]
                capture("2-add-sheet-models-found.png", prefs_window())
            elif "long_list_found" not in state["checks"]:   # The tallest add state: a list longer than it shows.
                state["checks"]["long_list_found"] = sheet.found == list(CROWD) and len(sheet.found) > MAX_SHOWN
                capture("2c-add-sheet-many-models.png", prefs_window())
                qa_look.apply(language="ar_EG")
                state["phase"] = "finding_rtl"
                return .6
            sheet.act("submit", None, host)
            state["phase"] = "testing"
            return .3
        if phase == "finding_rtl":   # Language changes reach the screen a frame later.
            capture("2d-add-sheet-many-models-arabic.png", prefs_window())
            qa_look.restore(START)
            state["phase"] = "finding"
            return .6
        if phase == "testing":
            endpoint = by_address(state["adding"])
            step = personal.check_step(endpoint.id) if endpoint is not None and personal.checking(endpoint.id) else None
            if step and template(step[0]) == endpoint_check_context.STEP_LONG and "testing_shows_its_step" not in state["checks"]:
                capture("2b-add-sheet-testing.png", prefs_window())
                state["checks"]["testing_shows_its_step"] = step[0].fields.get("tokens") == personal.CONTEXT_TOKENS["codex"]
                step_captured.set()
            if (endpoint is None or personal.checking(endpoint.id) or personal.check_report(endpoint.id) is None) \
                    and waited("the new server's Test connection"):
                return .3
            report = personal.check_report(endpoint.id)
            findings = [(f.level, template(f.text)) for f in report.findings]
            state.setdefault("reports", {})[state["adding"]] = [str(f.text) for f in report.findings]
            if state["adding"] == ROOMY:
                capture("3-add-sheet-tested.png", prefs_window())
                state["checks"]["test_connection_works"] = report.ok
                state["checks"]["context_kept"] = ("ok", endpoint_check_context.CONTEXT_OK) in findings
                state["checks"]["no_key_was_sent"] = not any(carried for _m, _p, carried, _t in seen["roomy"])
                (record, ) = records_of(endpoint)
                state["checks"]["ready_without_a_team"] = ui.connection_ready(record)
                state["checks"]["offered_in_chat"] = any(r["id"] == record["id"] for r in ui.ready_connections())
                models = endpoint_connections.spec(record["mode"])["models"]
                state["checks"]["both_models_untested"] = ([m["id"] for m in models] == ["family-a:7b",
                                                                                         "family-b-instruct"]
                                                           and all(m["untested"] for m in models))
                stored = personal_endpoints.path_in(ui.connection_directory()).read_text()
                state["checks"]["stored_per_user_without_a_key"] = ROOMY in stored and "Bearer" not in stored
                page.close_sheet("done")
                state["phase"], state["adding"] = "add_press", SHORT
                return .4
            state["checks"]["short_window_read_from_the_server"] = (
                ("error", endpoint_check_context.CONTEXT_SERVED_SHORT) in findings)
            state["checks"]["short_context_says_what_to_change"] = any("4096" in line and "context length" in line
                                                                       for line in state["reports"][SHORT])
            state["checks"]["no_long_request_when_the_server_says"] = max(t for *_x, t in seen["short"]) < LONG_TOKENS
            plan = page._sheet_plan
            unreachable = sorted({(a, str(v)) for _r, a, v in plan.hits} - {(a, str(v)) for a, v in plan.focus_order})
            state["checks"]["every_control_in_the_keyboard_order"] = not unreachable
            state["unreachable_by_keyboard"] = unreachable
            capture("4-add-sheet-short-context.png", prefs_window())
            qa_look.apply(language="ar_EG")
            state["phase"] = "short_rtl"
            return .6
        if phase == "short_rtl":   # Language and scale changes reach the screen a frame later.
            capture("4a-add-sheet-short-context-arabic.png", prefs_window())
            qa_look.restore(START)
            qa_look.apply(scale=1.7)
            state["phase"] = "short_narrow"
            return .6
        if phase == "short_narrow":
            capture("4b-add-sheet-short-context-large-scale.png", prefs_window())
            # The sheet keeps the interface scale and scrolls its report, never shrinks below the page (PE-11).
            scale, plan = bpy.context.preferences.system.ui_scale, page._sheet_plan
            area = next(a for a in prefs_window().screen.areas if a.type == 'PREFERENCES')
            height = next(r for r in area.regions if r.type == 'WINDOW').height
            # Shrunk only when even its scrolled form can't fit the region (card_kit.fit), then filling it.
            state["checks"]["sheet_keeps_the_interface_scale"] = (abs(plan.scale - scale) < 0.01
                                                                  or plan.card[3] >= height - 48 * plan.scale)
            state["sheet_scale"] = {"sheet": plan.scale, "interface": scale, "card_h": plan.card[3], "region_h": height}
            qa_look.restore(START)
            page.close_sheet("done")
            state["phase"] = "rows"
            return .5
        if phase == "rows":
            if not framed("the two rows in view"):
                return .3
            capture("5-ai-providers-two-servers.png", prefs_window())
            text = drawn_page()
            # Every expected text is the product's own, translated as drawn (a --language run draws its language).
            state["checks"]["rows_drawn"] = (ui_text.iface_("Problem found") in text
                                             and ui_text.iface_("Available in chat") in text)
            from angelo_agent import providers_page_personal
            short = providers_page_personal._row(by_address(SHORT))
            state["checks"]["problem_row_says_it_in_one_line"] = any(
                line.startswith(ui_text.iface_("Context too short: {window} of {tokens} tokens",
                                               window=ui_text.grouped(4096), tokens=ui_text.grouped(65536)))
                for line in short["lines"])
            state["checks"]["problem_row_dot_is_not_ready_green"] = short["dot"] == "amber"
            # The label's own words around a model name, as drawn in the run's language.
            unrated = ui_text.iface_(endpoint_connections.MODEL_UNRATED, model="\u2063").split("\u2063")
            state["checks"]["models_not_rated_by_angelo"] = all(part.strip() in drawn_text() for part in unrated) \
                and "untested" not in drawn_text()
            managed_policy.reset(managed_policy.Policy(allow_personal_connections=False))
            state["phase"] = "policy_off"
            return .4
        if phase == "policy_off":
            gone = not any(r.get("personal_endpoint") for r in ui.connection_records().values())
            if (personal.allowed() or not gone) and waited("the policy turning them off"):
                return .2
            for area in prefs_window().screen.areas:
                area.tag_redraw()
            state["phase"] = "policy_off_capture"
            return .5
        if phase == "policy_off_capture":
            if not framed("the locked section in view"):
                return .3
            capture("6-ai-providers-policy-off.png", prefs_window())
            text = drawn_text()
            from angelo_agent.display_text import shown as shown_text
            from angelo_agent.display_text import Text as DisplayText
            off = shown_text(DisplayText(managed_policy.PERSONAL_OFF))
            state["checks"]["policy_says_why_in_the_sections_place"] = (off[:40] in text and not any(
                r.get("personal_endpoint") for r in ui.connection_records().values()))
            state["checks"]["policy_refuses_a_launch"] = not endpoint_connections.admits(
                endpoint_connections.mode_for(by_address(ROOMY).id, "openai-responses", personal=True))
            managed_policy.reset(managed_policy.Policy())
            state["phase"] = "policy_on"
            return .4
        if phase == "policy_on":
            if not (personal.allowed() and records_of(by_address(ROOMY))) and waited("the policy turning them on"):
                return .2
            state["checks"]["policy_on_brings_them_back"] = ui.connection_ready(records_of(by_address(ROOMY))[0])
            state["phase"], state["removing"] = "manage_press", by_address(ROOMY).id
            return .4
        if phase == "manage_press":
            if press("personal_endpoint", state["removing"], "Manage"):
                state["phase"] = "manage_sheet"
                return .5
            return .2
        if phase == "manage_sheet":
            if not isinstance(page._sheet, PersonalEndpointSheet) and waited("the manage sheet"):
                return .2
            sheet, host = page._sheet, page._SheetHost(page._sheet)
            sheet.act("remove", None, host)
            capture("7-manage-sheet-remove-asks.png", prefs_window())
            state["checks"]["remove_asks_once_more"] = sheet.confirm_remove
            sheet.act("remove_confirm", None, host)
            state["phase"] = "removed"
            return .4
        if phase == "removed":
            endpoint_id = state["removing"]
            state["checks"]["removed_from_the_file_and_the_chat"] = (
                endpoint_connections.find_personal(endpoint_id) is None
                and not any(r.get("endpoint") == endpoint_id for r in ui.connection_records().values())
                and endpoint_id not in personal_endpoints.path_in(ui.connection_directory()).read_text())
            for area in prefs_window().screen.areas:
                area.tag_redraw()
            state["phase"] = "removed_capture"
            return .5
        if phase == "removed_capture":
            if not framed("the remaining row in view"):
                return .3
            capture("8-ai-providers-one-left.png", prefs_window())
            state["checks"]["no_chat_draw_error"] = chat_view.last_error is None
            state.pop("deadlines", None)
            state["success"] = all(state["checks"].values())
            state["phase"] = "complete"
            save()
            print("ANGELO_PERSONAL_ENDPOINTS_GUI", json.dumps(state), flush=True)
            bpy.ops.wm.quit_blender()
            return None
        return .2
    except Exception as error:
        state.update(success=False, phase="failed", error=str(error), traceback=traceback.format_exc())
        state.pop("deadlines", None)
        save()
        print(state["traceback"], flush=True)
        bpy.ops.wm.quit_blender()
        return None


# Held until Angelo's start-up is over: qa_boot.gated.
bpy.app.timers.register(qa_boot.gated(qa_input.after_clicks(tick)), first_interval=1)   # Never ahead of a press.
