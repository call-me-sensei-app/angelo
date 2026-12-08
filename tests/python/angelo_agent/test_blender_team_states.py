# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every team surface tells the account's states apart: first launch, signed in, expired, removed member.

A first launch on a computer whose key store can't be read says only that (``team_token_store.STORE_UNREAD``) in AI
Providers, with the chat's plain invitation and no status-bar item: it can't know whether a sign-in was saved.

2.1.0 told a profile that never signed in to a team "Your team · Signed out of your team · sign in again" when
the key store couldn't be read at startup (Linux without a Secret Service or default keyring; a session with no
credential vault; a locked or slow store). This suite starts the real app's team account as a first launch on such
a computer (a key store whose probe says it is unavailable, exactly what ``secret_service_linux.probe`` raises),
then signs in against the in-process fake console (fake_team_console.py: fixture tokens, nothing leaves 127.0.0.1)
with an in-memory key store, lets the console expire the sign-in, signs in again and has the console remove the
member. At each state it checks and captures the chat's connect card, the status-bar item and AI Providers.

Run through ``run_native_suites.py --gui --include test_blender_team_states``; ``team-states.json`` holds the checks.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
import urllib.request
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-team-states-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
from fake_team_console import FakeConsole  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent.key_store import KeyStoreError  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default Director startup and its chat, as a person sees it.
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"))
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.use_preferences_save = False
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
REPORT = OUT / "team-states.json"
console = FakeConsole()
console.error_reasons = True   # The console's machine-readable ``error_reason`` (doc/angelo/ai_providers.rst).
state = {"phase": "early", "success": False, "checks": {}, "screenshots": [], "seen": {},
         "fixture": "Fake console; a key store that is unavailable, then one in memory; stand-in CLIs; no network"}
started = time.monotonic()


def t(message, **fields):
    """The text as the app shows it in the interface language (the suite also runs translated and right to left)."""
    from angelo_agent.ui_text import iface_
    return iface_(message, **fields)


def row_of(note):
    """The team row as the chat records it drawn: message ids (``drawn_options``; the card translates as it paints)."""
    return ("Angelo Team", note)


class NoKeyring:
    """A key-store backend on a computer without one: the probe fails as ``unavailable`` (never prompts)."""

    def probe(self):
        raise KeyStoreError("unavailable", "The default keyring isn't set up")

    def read(self, account, interactive=False):
        raise KeyStoreError("unavailable", "The default keyring isn't set up")

    write = delete = read


class MemoryStore:
    """A working key store, in memory only (never the person's Keychain)."""

    def __init__(self):
        self.items = {}

    def read(self, account, interactive=False):
        return self.items.get(account)

    def write(self, account, secret, label, interactive=False):
        self.items[account] = secret
        return True

    def delete(self, account, interactive=False):
        return self.items.pop(account, None) is not None


def window():
    return bpy.context.window_manager.windows[0]


def chat_view_state():
    from angelo_agent import chat_view, console as chat_console
    area = next((a for a in window().screen.areas if chat_console.is_chat(a)), None)
    return chat_view._views.get(area.session_uid, {}) if area else {}


def team_row_drawn():
    """(label, note) of the connect card's team row as drawn, or None."""
    item = {i[0]: i for i in chat_view_state().get("drawn_options", [])}.get("team")
    return (str(item[1]), str(item[2])) if item else None


def prefs_window():
    return next((w for w in bpy.context.window_manager.windows
                 if any(a.type == 'PREFERENCES' for a in w.screen.areas)), None)


def capture(name, target=None):
    target = target or window()
    path = OUT / name
    for area in target.screen.areas:
        area.tag_redraw()
    with bpy.context.temp_override(window=target):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def surfaces():
    """What each team surface says now: the chat row (model and drawn), the status-bar item, AI Providers."""
    from angelo_agent import managed_policy, providers_page_team, team_account_ui, team_status_bar
    view = team_account_ui.account().view()
    row = team_account_ui.welcome_row()
    page = providers_page_team.model()
    return {"status": view.status, "ended": getattr(view, "ended", None), "message": str(view.message),
            "row": (str(row["label"]), str(row["note"])) if row else None, "drawn": team_row_drawn(),
            "status_bar": list(team_status_bar.status_item(view, managed_policy.current())),
            "page_lines": [str(x) for x in page.get("lines", ())],
            "page_problems": [str(x) for x in page.get("problems", ())], "page_chip": page.get("chip"),
            "page_button": str((page.get("button") or ("",))[0])}


def shown_message(account):
    from angelo_agent.display_text import shown
    return str(shown(account.view().message))


def page_flags_reason(account, seen):
    """AI Providers flags the reason in its own wording (team_errors.at_fix): never the chat's pointer to itself."""
    from angelo_agent.display_text import shown
    from angelo_agent.team_errors import at_fix
    here, chat = str(shown(at_fix(account.view().message))), shown_message(account)
    drawn = seen["page_problems"] + seen["page_lines"]
    return here in seen["page_problems"] and (here == chat or chat not in drawn)


def redraw():
    from angelo_agent import console as chat_console, team_account_ui, ui
    team_account_ui.redraw_status_bars()
    chat_console.redraw_chats(ui._controllers.values())


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_TEAM_STATES", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + phase
    return False


def sign_in(account):
    url = account.begin_sign_in(device="Angelo QA")
    DIRECT.open(console.callback(url), timeout=10).close()


def end_on_refresh(account):
    """The next renewal meets the console's change (as a periodic refresh would)."""
    try:
        account.access_token(stale=account.access_token())
    except Exception as error:  # noqa: BLE001  SignInRequired: the sign-in ended, which is what is checked.
        state.setdefault("refresh_errors", []).append(type(error).__name__)


def tick():
    try:
        assert time.monotonic() - started < 240, "Team-states fixture timed out in " + state["phase"]
        checks, phase = state["checks"], state["phase"]
        from angelo_agent import team_account_ui, ui
        account = team_account_ui.account()
        if phase == "early":
            x, y = window().width // 4, window().height // 2
            window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
            state["phase"] = "boot"
            return .2
        if phase == "boot":
            if not qa_boot.started() or not chat_view_state().get("hits"):
                return .2
            environ = dict(os.environ, ANGELO_CONSOLE_URL=console.url, ANGELO_GATEWAY_URL="http://127.0.0.1:9")
            state["environ"] = environ
            assert team_account_ui.start(ui, background=False, environ=environ, backend=NoKeyring())
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.settings()   # AI Providers stays open beside the chat for every capture.
            state["phase"] = "first_launch"
            return .3
        if phase == "first_launch":
            if not wait(phase, lambda: account.view().status == "signed_out" and team_row_drawn() is not None):
                return .1
            redraw()
            seen = state["seen"]["first_launch"] = surfaces()
            checks["first_launch_row_is_the_plain_invitation"] = seen["drawn"] == row_of("Sign in with your organization account")
            # The store couldn't be read: said plainly, never a lost or ended sign-in (nothing flagged anywhere).
            from angelo_agent.team_token_store import STORE_UNREAD
            unread = account.view().message
            checks["first_launch_claims_nothing_lost"] = seen["ended"] == "" and getattr(unread, "template", None) == STORE_UNREAD
            checks["first_launch_has_no_status_bar_item"] = seen["status_bar"] == ["", "NONE"]
            checks["first_launch_ai_providers_invites_and_says_the_store"] = (
                not seen["page_problems"] and len(seen["page_lines"]) == 2 and seen["page_lines"][1] == shown_message(account))
            state["phase"] = "first_launch_capture"
            return .4
        if phase == "first_launch_capture":
            capture("states-1-first-launch.png")
            capture("states-1-first-launch-ai-providers.png", prefs_window())
            # The same computer with a working key store, signing in to a team with keys.
            assert team_account_ui.start(ui, background=False, environ=state["environ"], backend=MemoryStore())
            sign_in(team_account_ui.account())
            state["phase"] = "signed_in"
            return .3
        if phase == "signed_in":
            if not wait(phase, lambda: account.view().signed_in and account.view().providers is not None
                        and ui.connection_available()):
                ui.pump()
                return .2
            redraw()
            seen = state["seen"]["signed_in"] = surfaces()
            checks["signed_in_chat_is_ready_on_the_team"] = seen["row"] is None and bool(
                chat_view_state().get("team_ready_line"))
            checks["signed_in_status_bar_names_team_and_person"] = seen["status_bar"] == [
                t("{org} · {name}", org="Northwind Studio", name="mika"), "COMMUNITY"]
            state["phase"] = "signed_in_capture"
            return .5
        if phase == "signed_in_capture":
            capture("states-2-signed-in.png")
            capture("states-2-signed-in-ai-providers.png", prefs_window())
            with console.lock:   # Unused past the console's limit: the next renewal is refused as expired.
                for entry in console.refresh.values():
                    entry["expires"] = 0.0
            end_on_refresh(account)
            state["phase"] = "expired"
            return .3
        if phase == "expired":
            if not wait(phase, lambda: account.view().status == "signed_out" and team_row_drawn() is not None):
                ui.pump()
                redraw()
                return .2
            redraw()
            seen = state["seen"]["expired"] = surfaces()
            checks["expired_row_says_expired"] = seen["drawn"] == ("Northwind Studio", "Sign-in expired · sign in again")
            checks["expired_status_bar_flags_it"] = seen["status_bar"] == [t("Team: Sign In Again"), "ERROR"]
            checks["expired_ai_providers_signs_in_again"] = seen["page_button"] == t("Sign In")
            checks["expired_ai_providers_flags_the_reason"] = page_flags_reason(account, seen)
            state["phase"] = "expired_capture"
            return .4
        if phase == "expired_capture":
            capture("states-3-expired.png")
            capture("states-3-expired-ai-providers.png", prefs_window())
            sign_in(account)
            state["phase"] = "signed_in_again"
            return .3
        if phase == "signed_in_again":
            if not wait(phase, lambda: account.view().signed_in and account.view().providers is not None):
                return .2
            console.remove_member()   # An admin removed the person: the next renewal says so.
            end_on_refresh(account)
            state["phase"] = "removed"
            return .3
        if phase == "removed":
            if not wait(phase, lambda: account.view().status == "signed_out" and team_row_drawn() is not None):
                ui.pump()
                redraw()
                return .2
            redraw()
            seen = state["seen"]["removed"] = surfaces()
            checks["removed_row_says_no_longer_a_member"] = seen["drawn"] == ("Northwind Studio",
                                                                               "No longer a member · ask your admin")
            # The same account can't come back (audit TS-3): no "sign in again", another account instead.
            checks["removed_status_bar_says_no_access"] = seen["status_bar"] == [t("Team: No Access"), "ERROR"]
            checks["removed_ai_providers_offers_another_account"] = (seen["page_button"]
                                                                    == t("Sign In with Another Account"))
            checks["removed_ai_providers_flags_the_reason"] = page_flags_reason(account, seen)
            state["phase"] = "removed_capture"
            return .4
        if phase == "removed_capture":
            capture("states-4-removed.png")
            capture("states-4-removed-ai-providers.png", prefs_window())
            from angelo_agent import chat_view
            checks["no_chat_draw_error"] = chat_view.last_error is None
            finish()
            return None
    except Exception as error:  # noqa: BLE001
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (a click on its way holds the tick: qa_input.after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.05)
