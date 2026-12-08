# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The External AI apps card and the organization's policy as the person sees them (UI/UX audit 2.2.0, MP-1..MP-4):
a locked row says why once, under a "Managed" chip; each app has its own drawn mark; the Copy setup sentence is said
once and the card has at most one primary button; the managed notice's locks that this card explains are buttons to
it; and an add-on server the policy stopped gets Angelo's notice naming the add-on, the policy and whom to ask."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import errno
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_stand_in import StandIn  # noqa: E402
from test_native_notice_cards import FakeView  # noqa: E402

# providers_page_external imports external_ui, which imports bpy: alone on a host (slot runs of 11278f0babf and
# 1425b0ea16b) this file failed to import. Blender's modules are stood in for the module's tests, and every Angelo
# module here comes from that one import, so a patch reaches the code that reads it.
MODULES = ("addon_server_notice", "addon_servers", "app_marks", "app_notices", "app_policy", "card_host", "card_kit",
           "external_clients", "external_setup", "managed_policy", "providers_page_external", "providers_page_jump",
           "providers_page_layout")


def setUpModule():
    global addon_server_notice, addon_servers, app_marks, app_notices, app_policy, card_host, kit, external_setup
    global managed_policy, providers_page_external, providers_page_jump, page, APP_NAMES, AppRegistry, Policy
    stand_in = StandIn(MODULES)
    unittest.addModuleCleanup(stand_in.__exit__, None, None, None)   # Even when entering it fails part way.
    m = stand_in.__enter__()
    addon_server_notice, addon_servers, app_marks = m["addon_server_notice"], m["addon_servers"], m["app_marks"]
    app_notices, app_policy, card_host, kit = m["app_notices"], m["app_policy"], m["card_host"], m["card_kit"]
    external_setup, managed_policy = m["external_setup"], m["managed_policy"]
    providers_page_external, providers_page_jump = m["providers_page_external"], m["providers_page_jump"]
    page = m["providers_page_layout"]
    APP_NAMES, AppRegistry = m["external_clients"].APP_NAMES, m["external_clients"].AppRegistry
    Policy = managed_policy.Policy


def app_rows(policy=None, connected=("claude_code",)):
    policy = Policy() if policy is None else policy
    with tempfile.TemporaryDirectory() as state:
        registry = AppRegistry(state)
        for app in connected:
            registry.connect(app)
        with mock.patch.object(external_setup, "installed", lambda app: False):
            rows = providers_page_external._app_rows(state, False)
    return app_policy.lock_rows(rows, policy)


class CardTests(unittest.TestCase):
    def test_a_locked_row_says_why_once_under_a_managed_chip(self):
        rows = app_rows(Policy(external_app_kinds=("codex",)))
        locked = [row for row in rows if row.get("app") != "codex"]
        for row in locked:
            self.assertEqual(row["chip"], (app_policy.MANAGED, "managed", False), row["name"])
            self.assertFalse(row["chip"][0].endswith("."), "a chip is a label, not a sentence")
            set_up = [button[1] for button in row["buttons"]] == ["mcp_disconnect"]
            self.assertEqual(set_up, row.get("app") == "claude_code", row["name"])   # The one with Angelo's record.
            self.assertEqual(row["lines"][1:], [app_policy.SET_UP_BEFORE] if set_up else [],
                             "the reason, said once, then why Disconnect is there (MP-9)")
        self.assertIn("lock", page.GLYPH_TONES["managed"])

    def test_a_card_no_app_may_use_never_says_connected(self):
        """AllowExternalApps (or AllowLocalCLIAccess) off: every row is Managed; only one Angelo still has a record of
        keeps Disconnect, and says that setup is still there (UI/UX audit MP-9)."""
        with tempfile.TemporaryDirectory() as state:
            AppRegistry(state).connect("claude_code")
            with mock.patch.object(external_setup, "installed", lambda app: False):
                rows = providers_page_external._app_rows(state, True)
        for row in rows:
            self.assertEqual(row["chip"], (app_policy.MANAGED, "managed", False), row["name"])
            set_up = row.get("app") == "claude_code"
            actions = [button[1] for button in row["buttons"]]
            self.assertEqual(actions, ["mcp_disconnect"] if set_up else [], row["name"])
            self.assertEqual(row["lines"], [app_policy.SET_UP_BEFORE] if set_up else [], row["name"])

    def test_every_app_has_its_own_drawn_mark(self):
        rows = app_rows(connected=("claude_code", "codex"))
        named = [row for row in rows if row.get("app") != "other"]
        self.assertEqual(len({row["glyph"] for row in named}), len(named), "no two named apps share a mark")
        self.assertTrue(all(row["glyph"] in app_marks.APP_STROKES for row in rows))
        self.assertTrue(all(not row.get("tile") for row in rows), "no single letters")
        self.assertEqual(set(providers_page_external.APP_GLYPHS.values()) - set(app_marks.APP_STROKES), set())

    def test_the_copy_setup_sentence_is_said_once_and_one_button_is_primary(self):
        rows = app_rows(connected=())
        lines = [line for row in rows for line in row.get("lines", ())]
        self.assertFalse(any("Copy Setup connects" in line for line in lines), lines)
        self.assertIn("Copy Setup connects", providers_page_external.INTRO)
        styles = [button[3] for row in rows for button in row.get("buttons", ())]
        self.assertEqual(styles.count("primary"), 1, styles)

    def test_every_chip_is_as_wide_as_its_text_and_glyph_need(self):
        # The placer and chip_width once had two width rules: only "teal" left room for its glyph, so the Managed
        # chip's text ran off its pill (2.2.0 slot capture). Every tone, glyph or not, gets the one width.
        built = {"hero": {"title": "AI Providers", "purpose": "p"}, "attention": [], "team": None, "trust": "t",
                 "sections": [{"title": "Apps", "rows": [
                     {"kind": "connection", "glyph": "app_plug", "name": tone, "lines": ["x"], "buttons": [],
                      "chip": ("Managed " + tone, tone, False)} for tone in ("teal", "managed", "amber", "muted")]}]}
        view = FakeView()
        plan = page.layout(view, built, 900, 2000, 1.0, kit.UiState())
        sizer = page.Page(view, 1.0, 900, kit.UiState())
        chips = [op for op in plan.ops if op[0] == "chip"]
        self.assertEqual(len(chips), 4)
        for _kind, rect, label, tone, _size, spinner in chips:
            self.assertAlmostEqual(rect[2], sizer.chip_width(label, tone, spinner=spinner), places=3, msg=tone)
        self.assertTrue(set(page.GLYPH_TONES) <= {op[3] for op in chips})

    def test_a_connected_app_offers_only_what_still_applies(self):
        # UI/UX audit 2.2.0, MP-7: "Connected" stood beside "Connect Codex". Installed with no Angelo entry in its
        # settings, an app on the connection now reached Angelo anyway (a pasted setup): Connected, nothing to add.
        # Not on it, it can't reach Angelo yet: the row says so and Connect writes the entry.
        def codex(live):
            with tempfile.TemporaryDirectory() as state:
                AppRegistry(state).connect("codex")
                with mock.patch.object(external_setup, "installed", lambda app: app == "codex"), \
                        mock.patch.object(external_setup, "has_entry", lambda app: False), \
                        mock.patch.object(external_setup, "elsewhere", lambda *args, **kw: ""), \
                        mock.patch.object(providers_page_external, "_live_clients", lambda: live):
                    rows = providers_page_external._app_rows(state, False)
            return next(row for row in rows if row.get("app") == "codex")
        on = codex({"codex"})
        self.assertEqual(on["chip"][0], "Connected")
        self.assertEqual([button[1] for button in on["buttons"]], ["mcp_copy", "mcp_disconnect"])
        off = codex(set())
        self.assertEqual(off["chip"][0], "Not set up in Codex")
        self.assertNotIn("Connected", str(off))
        self.assertEqual([button[1] for button in off["buttons"]], ["mcp_connect", "mcp_copy", "mcp_disconnect"])

    def test_product_names_are_never_translated(self):
        # Blender's catalogue has "Cursor" (the 3D cursor): a product name through iface_ became that word in Arabic.
        with mock.patch.object(providers_page_external, "iface_", lambda text, **fields: "<" + text + ">"):
            rows = app_rows(connected=())
        names = {row["app"]: row["name"] for row in rows if row.get("app")}
        for app, name in names.items():
            if app != "other":
                self.assertEqual(name, APP_NAMES[app])
        self.assertEqual(names.get("other"), "<" + providers_page_external.OTHER_ADD + ">", "a description, translated")

    def test_add_on_servers_refused_are_said_on_this_card(self):
        self.assertIsNone(providers_page_external.addon_row(Policy()))
        row = providers_page_external.addon_row(Policy(allow_add_on_servers=False))
        self.assertEqual((row["chip"][1], row["glyph"]), ("managed", "lock"))
        self.assertIn("Blender MCP", row["lines"][0])

    def test_before_a_required_team_sign_in_the_card_says_to_sign_in(self):
        # Break-it delta review of 1b26e709683, S3: unknown is not the organization refusing.
        awaiting = managed_policy.until_signed_in(Policy(require_team_sign_in=True))
        row = providers_page_external.addon_row(awaiting)
        self.assertEqual(row["lines"], [managed_policy.SIGN_IN_REQUIRED])


class JumpTests(unittest.TestCase):
    def built(self, locks, actions):
        notice = {"title": "Some settings are managed by your organization.", "lines": [], "locks": locks,
                  "glyph": "lock", "lock_actions": actions}
        section = {"title": "External AI apps (MCP)", "id": "mcp_apps_card",
                   "rows": [{"kind": "connection", "glyph": "app_plug", "name": "MCP app", "lines": ["x"],
                             "buttons": []}]}
        return {"hero": {"title": "AI Providers", "purpose": "p"}, "attention": [notice], "team": None,
                "sections": [section], "trust": "t"}

    def test_a_lock_the_card_explains_is_a_focusable_button_to_it_and_the_rest_stay_chips(self):
        built = self.built(["External AI apps", "Voice"], {"External AI apps": "jump_external_apps"})
        plan = page.layout(FakeView(), built, 900, 2000, 1.0, kit.UiState())
        self.assertIn(("jump_external_apps", ""), plan.focus_order)
        chips = [op for op in plan.ops if op[0] == "chip"]
        self.assertEqual([op[2] for op in chips], ["Voice"])
        self.assertIn("mcp_apps_card", plan.anchors)

    def test_the_jump_brings_the_section_under_the_regions_top(self):
        anchors = {"mcp_apps_card": -700}   # Region y: 1500 px below a page top at 800.
        self.assertEqual(providers_page_jump.offset(anchors, "mcp_apps_card", 600, 1.0), -700 - (600 - 16))
        self.assertIsNone(providers_page_jump.offset(anchors, "missing", 600, 1.0))
        self.assertIn("jump_external_apps", providers_page_jump.JUMPS)


class NoticeTests(unittest.TestCase):
    def test_the_notice_names_the_add_on_the_policy_and_whom_to_ask(self):
        modules = ("socketserver", "bl_ext.user_default.blender_mcp.server", "bl_ext.user_default.blender_mcp",
                   "angelo_agent.external_host")
        enabled = {"bl_ext.user_default.blender_mcp", "angelo_agent"}
        self.assertEqual(addon_server_notice.addon_of(modules, enabled), "bl_ext.user_default.blender_mcp")
        self.assertEqual(addon_server_notice.addon_of(("asyncio.base_events", "threading"), enabled), None)
        self.assertEqual(addon_server_notice.addon_of(("angelo_agent.web_preview_server",), enabled), None)
        self.assertEqual(addon_server_notice.addon_of(("bridge.server",), {"bridge"}), "bridge")
        with mock.patch("angelo_agent.safe_start_notice.display_names", lambda modules: ["Blender MCP"]):
            title, body = addon_server_notice.text(modules, enabled, "Contact your admin for access: it@x.example")
        self.assertEqual(title, addon_server_notice.TITLE)
        self.assertTrue(body.startswith("Blender MCP tried to accept connections from other programs. Your "
                                        "organization"), body)
        self.assertIn("in Angelo, so its server didn't start.", body, "the policy is the reason, not the attempt")
        self.assertTrue(body.endswith("it@x.example"))
        _title, body = addon_server_notice.text(("asyncio",), enabled, managed_policy.CONTACT_ADMIN)
        self.assertTrue(body.startswith("An add-on tried"), body)

    def test_before_a_required_team_sign_in_the_notice_and_the_refusal_say_to_sign_in(self):
        _title, body = addon_server_notice.text(("asyncio",), set(), managed_policy.CONTACT_ADMIN, sign_in=True)
        self.assertEqual(body, addon_server_notice.BODY_SIGN_IN.format(addon=addon_server_notice.SOMEONE))
        self.assertNotIn("admin", body, "signing in is the fix, not asking the administrator")
        Socket = type("Socket", (socket.socket,), {})
        guard = addon_servers.build(install=lambda hook: None, socket_class=Socket, genuine=lambda frame: True,
                                    log=[].append)
        guard.arm(Policy(require_team_sign_in=True),
                  managed_policy.until_signed_in(Policy(require_team_sign_in=True)))
        self.assertEqual(guard.why(), addon_servers.REFUSED_SIGN_IN)
        sock = Socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        with self.assertRaises(PermissionError) as refused:
            sock.listen()
        self.assertEqual(refused.exception.strerror, addon_servers.REFUSED_SIGN_IN)
        guard.follow(Policy(require_team_sign_in=True, allow_add_on_servers=False))
        self.assertEqual(guard.why(), addon_servers.REFUSED, "the organization's own refusal")
        machine = addon_servers.build(install=lambda hook: None, socket_class=Socket, genuine=lambda frame: True)
        machine.arm(Policy(allow_add_on_servers=False), None)
        machine.follow(managed_policy.until_signed_in(Policy(require_team_sign_in=True, allow_add_on_servers=False)))
        self.assertEqual(machine.why(), addon_servers.REFUSED, "this computer refuses them: no sign-in lifts it")

    def test_each_refusal_is_logged_with_the_code_that_listened(self):
        log = []
        Socket = type("Socket", (socket.socket,), {})
        guard = addon_servers.build(install=lambda hook: None, socket_class=Socket, genuine=lambda frame: True,
                                    log=log.append)
        guard.arm(Policy(allow_add_on_servers=False), None)
        sock = Socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        with self.assertRaises(PermissionError) as refused:
            sock.listen()
        self.assertEqual(refused.exception.errno, errno.EACCES)
        self.assertEqual(log[0][0], __name__, "innermost first: the code that listened")

    def test_a_guard_built_elsewhere_never_fills_the_apps_notice_queue(self):
        # VM CI on 11278f0babf: test guards logged into the module's one deque, so every later ExternalHost tick in that
        # process raised the notice (no bpy on a host) and ~100 unrelated tests errored. Each guard keeps its own log.
        Socket = type("Socket", (socket.socket,), {})
        guard = addon_servers.build(install=lambda hook: None, socket_class=Socket, genuine=lambda frame: True)
        guard.arm(Policy(allow_add_on_servers=False), None)
        sock = Socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        before = len(addon_servers.refusals)
        with self.assertRaises(PermissionError):
            sock.listen()
        self.assertEqual(len(guard.refusals), 1)
        self.assertEqual(len(addon_servers.refusals), before)
        self.assertIs(addon_servers.refusals, addon_servers._guard.refusals)

    def test_a_layout_change_never_loses_the_notice(self):
        # The GUI suite on 1425b0ea16b (MP-8): Manual to Director took the card's 3D view, card_host closed it as lost
        # and dropped it, so Director never showed it and Show Policy was unreachable. It waits and comes back.
        source = Path(addon_server_notice.__file__).read_text(encoding="utf-8")
        self.assertIn("retry_when_lost = True", source)
        card, state, events = object(), {"active": True, "queued": False}, []

        def check_area():   # card_host.close("lost") of a card that asks to retry: queued again.
            events.append("check")
            state.update(active=False, queued=True)

        def pump(ready):
            events.append(("pump", ready))
            state.update(active=True, queued=False)

        with mock.patch.object(addon_server_notice, "_card", card), \
                mock.patch.object(addon_servers, "refusals", __import__("collections").deque()), \
                mock.patch.object(card_host, "is_active", lambda kind=None: state["active"]), \
                mock.patch.object(card_host, "queued", lambda kind=None: [card] if state["queued"] else []), \
                mock.patch.object(card_host, "check_area", check_area), mock.patch.object(card_host, "pump", pump):
            addon_server_notice.pump()
            self.assertEqual(events, ["check", ("pump", app_notices.ready)], "shown again once the layout settled")
            self.assertIs(addon_server_notice._card, card)
            state.update(active=False, queued=False)   # The person closed it: forgotten, never shown again.
            addon_server_notice.pump()
            self.assertIsNone(addon_server_notice._card)
            self.assertEqual(len(events), 2)


if __name__ == "__main__":
    unittest.main()
