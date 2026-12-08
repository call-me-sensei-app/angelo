# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An organization's AI app and add-on policy in the real app, from sign-in to sign-out (enterprise_policy.rst,
"External AI apps").

Signs in through the app's own loopback listener against the in-process fake console (fake_team_console.py), whose
desktop app policy allows only Codex, lets apps only look and refuses add-on servers. Claude Code and Codex are
connected in Angelo's app registry (never in their own settings). Then checks and captures:

1. AI Providers (captured at the managed notice and at the External AI apps card's top and bottom, in English, in
   the German and Arabic variants, ANGELO_APP_POLICY_QA_LANGUAGE, and in a 1024 x 700 window): Claude Code's row keeps only Disconnect and says the
   organization doesn't allow
   it; Codex's row keeps its buttons; the access row says apps may only look; the "managed by your organization"
   notice lists External AI apps and Add-ons that accept connections;
2. a bind of a listening socket from code outside Angelo's installation (a stand-in add-on file) is refused with the
   policy's sentence; a datagram socket is not;
3. the commands an app sends reach the host's re-authorization and are answered with the reason (Claude Code: every
   command; Codex: a read passes, a send is refused);
   Angelo's own notice of the refused server is captured in the layout the suite starts in and again in Director;
4. sign-out lifts the organization's policy: Claude Code's row and add-on servers are allowed again;
5. this computer's policy then requires the team sign-in (RequireTeamSignIn, set in the running app) with no
   organization policy known: the strictest applies, and every lock it adds says to sign in to the organization's
   team rather than that the organization refused (break-it delta review of 1b26e709683, S3): the card's access lock
   line and add-on row, the refused add-on's error and Angelo's notice of it (no one to ask), the lock line and the
   notice each with the sign-in that resolves it (UI/UX audit MP-11).

Nothing leaves 127.0.0.1, the key store is off, no model runs. Screenshots and ``app-policy.json`` go to
ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import socket
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and not bpy.app.background
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-app-policy-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_team_console import FakeConsole  # noqa: E402
import qa_waits  # noqa: E402

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent import (addon_server_notice, addon_servers, app_policy, card_host, director,  # noqa: E402
                          external_host, managed_policy, providers_page_external, providers_page_host,
                          providers_page_model, team_account_ui, ui)
from angelo_agent.display_text import shown  # noqa: E402
from angelo_agent.external_clients import APP_NAMES, AppRegistry  # noqa: E402
from angelo_agent.ui_text import iface_  # noqa: E402

bpy.context.preferences.view.show_splash = False
LANGUAGE = os.environ.get("ANGELO_APP_POLICY_QA_LANGUAGE", "")   # The Arabic variant's "ar_EG"; English otherwise.
if LANGUAGE:   # Every check below compares with what the app shows in that language (iface_, shown).
    import qa_look   # The one way a suite changes the interface language (test_native_gui_look_pin).
    qa_look.apply(language=LANGUAGE)
WAIT_S = 20   # x the runner's timeout scale
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
state = {"phase": "boot", "success": False, "checks": {},
         "fixture": "In-process fake console on 127.0.0.1; no network, no key store, no model"}
console = FakeConsole()
console.app_policy({"externalApps": ["codex"], "allowExternalAppSteering": False, "allowAddOnServers": False,
                    "adminContact": "it-help@northwind.example"})
ADDON = Path(tempfile.mkdtemp(prefix="angelo-qa-addon-")) / "bridge_addon.py"   # Outside Angelo's installation.
ADDON.write_text("import socket, threading\n\ndef serve(kind):\n    server = socket.socket(socket.AF_INET, kind)\n"
                 "    try:\n        server.bind(('127.0.0.1', 0))\n"
                 "        if kind == socket.SOCK_STREAM:\n            server.listen()\n        return 'bound'\n"
                 "    except PermissionError as error:\n        return str(error)\n    finally:\n        server.close()\n\n"
                 "def serve_in_thread(kind):\n    box = []\n"   # A server kept off Blender's main thread (review M1).
                 "    worker = threading.Thread(target=lambda: box.append(serve(kind)))\n    worker.start()\n"
                 "    worker.join(10)\n    return box[0]\n")


def save():
    (OUT / "app-policy.json").write_text(json.dumps(state, indent=2, default=str))


def capture(file, window):
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / file))


def scroll(prefs, direction, pages):
    area = next(a for a in prefs.screen.areas if a.type == 'PREFERENCES')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=prefs, area=area, region=region):
        for _ in range(pages):
            getattr(bpy.ops.view2d, "scroll_" + direction)(page=True)


def prefs_window():
    return next((w for w in bpy.context.window_manager.windows
                 if any(a.type == 'PREFERENCES' for a in w.screen.areas)), None)


def waited(label):
    deadline = state.setdefault("deadlines", {}).setdefault(label, time.monotonic() + WAIT_S * qa_waits.timeout_scale())
    assert time.monotonic() < deadline, "waited too long for " + label
    return True


def addon_bind(kind=socket.SOCK_STREAM, entry="serve"):
    namespace = {}
    exec(compile(ADDON.read_text(), str(ADDON), "exec"), namespace)   # A frame of the add-on's own file.
    return namespace[entry](kind)


def external_rows():
    model = providers_page_model.build(ui, ui.preferences())
    section = next(s for s in model["sections"] if s.get("title") == iface_("External AI apps (MCP)"))
    rows = {row.get("app") or row.get("kind"): row for row in section["rows"] if row.get("app") != "other"}
    locks = [lock for notice in model.get("attention", ()) for lock in notice.get("locks", ())]
    return rows, locks


def answer(host, label, kind, payload):
    """``ExternalHost.drain``'s policy step for one command (the key check aside: these apps never proved one here)."""
    action = app_policy.action_of(payload) if kind == "agent" else None
    why = app_policy.refusal(host._policy or managed_policy.current(), host.apps()[label].get("app"), action)
    return host.refused(why) if why is not None else {"code": "ok"}


def tick():
    try:
        window = bpy.context.window_manager.windows[0]
        ui.pump()
        account = team_account_ui.account()
        phase = state["phase"]
        if phase == "boot":
            registry = AppRegistry(ui.state_directory())
            for app in ("claude_code", "codex"):
                registry.connect(app)
            environ = dict(os.environ, ANGELO_CONSOLE_URL=console.url, ANGELO_GATEWAY_URL="http://127.0.0.1:9")
            assert team_account_ui.start(ui, background=False, environ=environ)
            account = team_account_ui.account()
            DIRECT.open(console.callback(account.begin_sign_in(device="Angelo QA")), timeout=10).close()
            state["checks"]["add_on_servers_allowed_before_sign_in"] = addon_bind() == "bound"
            from angelo_agent import grant_guard   # The person's switch: apps on this computer may reach Angelo.
            grant_guard.harness(setattr, ui.preferences(), "allow_local_cli", True)
            state["phase"] = "signing_in"
            return .2
        if phase == "signing_in":
            policy = managed_policy.current()
            host = external_host._host
            listening = host is not None and {"claude-code", "codex"} <= set(host.apps())
            if not (account.view().signed_in and policy.external_app_kinds == ("codex",) and listening) \
                    and waited("sign-in"):
                account.tick(idle=True)
                return .2
            external_host.pump(ui)   # The tick that follows the policy (ExternalHost.follow_policy).
            with bpy.context.temp_override(window=window):
                bpy.ops.angelo.settings()
            state["phase"] = "page"
            return .6
        if phase == "page":
            prefs = prefs_window()
            capture("1-ai-providers-managed-notice.png", prefs)
            scroll(prefs, "down", 40)   # The External AI apps card is the page's last section: to the bottom.
            state["phase"] = "card"
            return .8
        if phase == "card":
            prefs = prefs_window()
            capture("2-external-apps-card-locked.png", prefs)
            scroll(prefs, "up", 1)   # The card's top: the access row (apps may only look) and the connected apps.
            capture("2a-external-apps-card-top-locked.png", prefs)
            rows, locks = external_rows()
            claude, codex, access = rows["claude_code"], rows["codex"], rows["switch"]
            state["rows"] = {name: {k: row.get(k) for k in ("chip", "lines", "buttons", "facts")} for name, row in
                             rows.items()}
            state["checks"]["claude_code_keeps_only_disconnect"] = [b[1] for b in claude["buttons"]] == ["mcp_disconnect"]
            # Set up before the policy: it says so beside Disconnect, never reads as connected (UI/UX audit MP-9).
            state["checks"]["claude_code_says_its_setup_is_still_there"] = claude["lines"][-1:] == [
                iface_(app_policy.SET_UP_BEFORE)] and claude["chip"][1] == "managed"
            policy = managed_policy.current()
            state["checks"]["claude_code_says_why"] = shown(app_policy.reason(policy, "claude_code")) in claude["lines"]
            state["checks"]["codex_keeps_its_buttons"] = "mcp_copy" in [b[1] for b in codex["buttons"]]
            state["checks"]["access_row_says_look_only"] = any(iface_(app_policy.LOOK_ONLY_SHORT) == fact[1]
                                                               for fact in access.get("facts", ()))
            state["checks"]["managed_notice_lists_both"] = {iface_("External AI apps"),
                                                           iface_("Add-ons that accept connections")} <= set(locks)
            # Product names stay as written in every language (Blender's own "Cursor" is the 3D cursor).
            state["checks"]["app_names_as_written"] = all(row["name"] == APP_NAMES[key] for key, row in rows.items()
                                                          if key in APP_NAMES)
            # The Arabic variant proves the app's catalogue has this card's text, not English passed through.
            card_text = (app_policy.MANAGED, app_policy.SET_UP_BEFORE, app_policy.APP_OFF, app_policy.OTHER_APPS_OFF,
                         providers_page_external.INTRO, providers_page_external.ADDONS_OFF, addon_server_notice.TITLE,
                         addon_server_notice.BODY, addon_server_notice.SOMEONE, addon_server_notice.SHOW,
                         addon_server_notice.BODY_SIGN_IN, addon_servers.REFUSED_SIGN_IN, managed_policy.SIGN_IN_REQUIRED)
            state["untranslated"] = [text for text in card_text if LANGUAGE and iface_(text) == text]
            state["checks"]["card_text_in_the_persons_language"] = not state["untranslated"]
            host = external_host._host
            claude_label, codex_label = "claude-code", "codex"
            refused = answer(host, claude_label, "agent", {"action": "read"})
            state["answers"] = {"claude_read": refused,
                                "codex_read": answer(host, codex_label, "agent", {"action": "read"}),
                                "codex_send": answer(host, codex_label, "agent", {"action": "send", "message": "x"})}
            state["checks"]["claude_code_refused_with_the_reason"] = (
                refused["code"] == "refused" and refused["result"]["reason"] == "organization_policy"
                and "it-help@northwind.example" in refused["message"])
            state["checks"]["codex_reads"] = state["answers"]["codex_read"]["code"] == "ok"
            state["checks"]["codex_send_refused"] = "only look" in state["answers"]["codex_send"].get("message", "")
            state["checks"]["add_on_server_refused"] = addon_servers.message() in addon_bind()   # In the person's language.
            threaded = addon_bind(entry="serve_in_thread")
            state["checks"]["add_on_thread_server_refused"] = addon_servers.message() in threaded
            state["checks"]["add_on_datagram_allowed"] = addon_bind(socket.SOCK_DGRAM) == "bound"
            state["checks"]["hook_armed"] = addon_servers.refused()
            state["phase"] = "blocked"
            return .4
        if phase == "blocked":   # Angelo's own notice of the refused add-on server (UI/UX audit 2.2.0, MP-2).
            external_host.pump(ui)
            card = card_host.active_card()
            capture("4-addon-server-blocked-notice.png", window)
            title, body = addon_server_notice.shown or ("", "")
            state["notice"] = {"title": title, "body": body}
            state["checks"]["add_on_notice_shown"] = card is not None and card.kind == "addon_server_refused"
            state["checks"]["add_on_notice_says_what_whose_and_whom"] = (
                title == iface_(addon_server_notice.TITLE) and iface_(addon_server_notice.SOMEONE) in body
                and "it-help@northwind.example" in body)
            if qa_boot.started() and not director.is_director(window):   # The default view too (UI/UX audit MP-8).
                director.request_mode(window, "DIRECTOR", persist=False)
            state["phase"] = "director"
            return .4
        if phase == "director":   # The same notice over Director's layout, once Director has settled.
            external_host.pump(ui)   # The notice's own tick: Director took its 3D view, so it shows again there.
            card = card_host.active_card()
            settled = director.is_director(window) and qa_boot.started() and card is not None
            if not settled and waited("the notice in Director"):
                return .2
            capture("4b-addon-server-blocked-notice-director.png", window)
            state["checks"]["add_on_notice_shown_in_director"] = card is not None and card.kind == "addon_server_refused"
            if card is not None:   # Its Show Policy: AI Providers, at the External AI apps card.
                card.act("show", "", card_host.Host(card_host._active))   # As its button's press runs it.
            state["phase"] = "jumped"
            return 1.0
        if phase == "jumped":
            prefs = prefs_window()
            capture("5-ai-providers-at-the-policy.png", prefs)
            area = next(a for a in prefs.screen.areas if a.type == 'PREFERENCES')
            region = next(r for r in area.regions if r.type == 'WINDOW')
            plan = providers_page_host.plan_for(region)
            top = plan.anchors.get("mcp_apps_card", -1e9)   # The section's top, region y.
            state["jump"] = {"section_top": top, "region_height": region.height}
            state["checks"]["show_policy_brings_the_card_into_view"] = 0 <= top <= region.height
            state["checks"]["managed_locks_are_keyboard_reachable"] = ("jump_external_apps", "") in plan.focus_order
            account.sign_out()
            state["phase"] = "signed_out"
            return .4
        if phase == "signed_out":
            if managed_policy.current().external_app_kinds is not None and waited("sign-out"):
                return .2
            external_host.pump(ui)
            capture("3-external-apps-card-after-sign-out.png", prefs_window())
            scroll(prefs_window(), "down", 40)
            capture("3a-external-apps-card-bottom-after-sign-out.png", prefs_window())
            rows, _locks = external_rows()
            state["checks"]["claude_code_allowed_again"] = "mcp_copy" in [b[1] for b in rows["claude_code"]["buttons"]]
            threaded = addon_bind(entry="serve_in_thread")
            state["checks"]["add_on_servers_allowed_again"] = addon_bind() == threaded == "bound"
            # This computer's policy now requires the team sign-in; signed out, no organization policy is known.
            from dataclasses import replace as replaced
            managed_policy.reset(replaced(managed_policy.machine(), require_team_sign_in=True))
            state["phase"] = "awaiting_sign_in"
            return .4
        if phase == "awaiting_sign_in":
            external_host.pump(ui)   # The tick that follows the policy: refused until a sign-in (delta review S3).
            policy = managed_policy.current()
            refused = addon_bind()
            state["checks"]["awaiting_sign_in_is_the_strictest"] = (not policy.allow_external_apps and not
                                                                    policy.allow_add_on_servers)
            state["checks"]["awaiting_add_on_error_says_sign_in"] = addon_servers.message(
                addon_servers.REFUSED_SIGN_IN) in refused
            rows, _locks = external_rows()
            state["awaiting_rows"] = {name: {k: row.get(k) for k in ("chip", "lines", "lock")} for name, row in
                                      rows.items()}
            state["checks"]["awaiting_lock_says_sign_in"] = rows["switch"].get("lock") == iface_(
                managed_policy.SIGN_IN_REQUIRED)
            # Its way out on the lock line: the page's own Sign in (UI/UX audit MP-11).
            state["checks"]["awaiting_lock_offers_sign_in"] = [b[1] for b in rows["switch"].get("buttons", ())] == [
                "team_sign_in"]
            addons = next((row for row in rows.values() if row.get("name") == iface_(
                "Add-ons that accept connections")), {})
            state["checks"]["awaiting_add_on_row_says_sign_in"] = addons.get("lines") == [
                iface_(managed_policy.SIGN_IN_REQUIRED)]
            scroll(prefs_window(), "down", 40)
            capture("6-external-apps-card-awaiting-team-sign-in.png", prefs_window())
            scroll(prefs_window(), "up", 1)   # The card's top: the access row's lock line and its Sign in (MP-11).
            capture("6b-external-apps-card-top-awaiting-team-sign-in.png", prefs_window())
            state["phase"] = "awaiting_notice"
            return .4
        if phase == "awaiting_notice":
            external_host.pump(ui)   # Angelo's notice of the refused add-on: to sign in, with no one to ask.
            title, body = addon_server_notice.shown or ("", "")
            state["awaiting_notice"] = {"title": title, "body": body}
            state["checks"]["awaiting_notice_says_sign_in"] = (
                body == iface_(addon_server_notice.BODY_SIGN_IN, addon=iface_(addon_server_notice.SOMEONE))
                and "it-help@northwind.example" not in body)
            card = addon_server_notice._card
            state["awaiting_notice"]["buttons"] = [button[:2] for button in getattr(card, "buttons", ())]
            state["checks"]["awaiting_notice_offers_sign_in"] = [b[0] for b in getattr(card, "buttons", ())] == [
                "sign_in", "show"]   # Sign in first (primary), then Show Policy (MP-11).
            capture("6a-addon-server-notice-awaiting-team-sign-in.png", bpy.context.window_manager.windows[0])
            state.pop("deadlines", None)
            state["success"] = all(state["checks"].values())
            state["phase"] = "complete"
            save()
            print("ANGELO_APP_POLICY_GUI", json.dumps(state, default=str), flush=True)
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


bpy.app.timers.register(qa_boot.gated(tick), first_interval=1)
