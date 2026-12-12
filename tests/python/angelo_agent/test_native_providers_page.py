# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers canvas page: layout (centred column, every control hit-testable, nothing outside the
column, narrow widths) and the pure status-to-chip table. No Blender: a fake measuring view."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import card_kit as kit, providers_page_layout as page  # noqa: E402
from test_native_notice_cards import FakeView  # noqa: E402

SOURCES = ROOT / "scripts/addons_core/angelo_agent"


def model(first_run=False, locked=False):
    connection = {"kind": "connection", "tile": "O", "dot": "teal", "name": "ChatGPT", "tag": "Subscription",
                  "lines": ["OpenAI · Connected to ChatGPT"], "facts": [("model", "GPT-6.1 Sol by default", "muted"),
                                                                       ("list", "8 models in chat", "muted")],
                  "chip": ("Available in chat", "teal", False), "fix": None,
                  "icons": [("pencil", "edit", "c1", "Edit this connection"), ("more", "menu", "c1", "More")]}
    expired = dict(connection, name="Claude", chip=("Sign-in expired", "amber", False), fix=("Sign in again", "reconnect", "c2"),
                   icons=[("pencil", "edit", "c2", "Edit this connection"), ("more", "menu", "c2", "More")])
    switch = {"kind": "switch", "name": "Always allow scripts", "lines": ["Scripts run without asking."], "on": False,
              "action": "toggle", "value": "always_allow_scripts", "enabled": not locked}
    if locked:
        switch["lock"] = "Turned off by your organization."
    return {"hero": {"title": "AI Providers", "purpose": "The accounts Angelo's agent works with.", "add": "Add connection"},
            "attention": [{"title": "Some settings are managed by your organization.", "lines": ["Contact your admin."],
                           "locks": ["Always allow scripts", "Local CLI access"], "glyph": "lock"}] if locked else [],
            "team": {"slim": True, "title": "Angelo team", "lines": ["Sign in with your organization account."],
                     "button": ("Sign In", "team_sign_in", "")},
            "sections": [{"title": "Coding agents", "description": "Models that work in Angelo with you.",
                          "rows": [] if first_run else [connection, expired], "add": ("Add", "add", "CODING"),
                          "empty": "No coding agent yet."},
                         {"title": "Agent permissions", "rows": [switch]}],
            "trust": "Keys are never written to preferences."}


class Layout(unittest.TestCase):
    def plan(self, width=1100, scale=1.0, **kwargs):
        return page.layout(FakeView(), model(**kwargs), width, 2000, scale, kit.UiState())

    def test_the_column_is_centred_and_at_most_720_pixels(self):
        plan = self.plan()
        x, _, w, _ = plan.card
        self.assertEqual(w, page.MAX_WIDTH)
        self.assertAlmostEqual(x, (1100 - w) / 2)
        self.assertEqual(self.plan(scale=2.0, width=3000).card[2], page.MAX_WIDTH * 2)

    def test_every_control_is_reachable_and_inside_the_column(self):
        for width in (1100, 520, 380):
            plan = self.plan(width=width)
            x, y, w, h = plan.card
            actions = {action for _, action, _ in plan.hits}
            self.assertTrue({"add", "edit", "menu", "reconnect", "toggle", "team_sign_in"} <= actions, width)
            for (rx, ry, rw, rh), action, _ in plan.hits:
                self.assertGreaterEqual(rx, x - 1, (width, action))
                self.assertLessEqual(rx + rw, x + w + 7, (width, action))
            self.assertEqual(len(plan.focus_order), len(plan.hits))

    def test_text_stays_in_the_column_at_narrow_widths(self):
        for width in (1100, 520, 380):
            plan = self.plan(width=width)
            x, _, w, _ = plan.card
            for op in plan.ops:
                if op[0] == "text":
                    self.assertLessEqual(op[2] + FakeView.measure(op[1], op[4], 1), x + w + 1, (width, op[1]))

    def test_a_locked_switch_is_not_clickable_and_says_why(self):
        plan = self.plan(locked=True)
        self.assertNotIn("toggle", {action for _, action, _ in plan.hits})
        texts = [op[1] for op in plan.ops if op[0] == "text"]
        self.assertIn("Turned off by your organization.", texts)
        self.assertTrue(any(op[0] == "chip" and op[2] == "Local CLI access" for op in plan.ops))

    def test_the_first_run_page_says_what_to_do(self):
        texts = [op[1] for op in self.plan(first_run=True).ops if op[0] == "text"]
        self.assertIn("No coding agent yet.", texts)

    def test_hover_reaches_the_drawn_control(self):
        plan = self.plan()
        rect, action, value = next(h for h in plan.hits if h[1] == "edit")
        ui = kit.UiState(hover=(action, value))
        hovered = page.layout(FakeView(), model(), 1100, 2000, 1.0, ui)
        states = [op[3] for op in hovered.ops if op[0] == "iconbtn" and op[2] == "pencil"]
        self.assertIn((True, False, False, True), states)


class Readiness(unittest.TestCase):
    """The status-to-chip table is pure, and the module's text-free logic is checked from its source."""

    def test_the_table(self):
        source = (SOURCES / "providers_page_model.py").read_text(encoding="utf-8")
        namespace = {}
        start = source.index("def readiness")
        end = source.index("\ndef ", start + 1)
        exec("def n_(text):\n    return text\nCODING, GENAI = 'CODING', 'GENAI'\n" + source[start:end], namespace)
        readiness = namespace["readiness"]
        self.assertEqual(readiness(True, "Connected to ChatGPT", "CODING"), ("Available in chat", "teal", False))
        self.assertEqual(readiness(True, "API key verified", "GENAI"), ("Key verified", "teal", False))
        self.assertEqual(readiness(False, "Checking the key…", "GENAI")[2], True)
        self.assertEqual(readiness(False, "Not connected", "CODING", was_ready=True)[0], "Sign-in expired")
        self.assertEqual(readiness(False, "Not connected", "CODING")[0], "Not connected")
        self.assertEqual(readiness(False, "API key rejected (401)", "GENAI")[1], "coral")
        self.assertEqual(readiness(False, "Key configured · not verified", "GENAI")[0], "Not checked yet")

    def test_the_retained_summary_contains_page_facts_without_mutating_the_model(self):
        import copy
        from angelo_agent.providers_page_model import summary
        data = model()
        data["attention"] = [{"title": "Check a connection"}]
        before = copy.deepcopy(data)
        result = summary(data)
        self.assertEqual(result, {"sections": ["Coding agents", "Agent permissions"],
                                 "rows": ["ChatGPT", "Claude", "Always allow scripts"],
                                 "chips": ["Available in chat", "Sign-in expired"],
                                 "team": data["team"]["title"], "slim_team": True,
                                 "attention": ["Check a connection"], "add": data["hero"].get("add")})
        self.assertEqual(data, before)
        data["sections"][0]["rows"][0]["name"] = "Changed later"
        self.assertEqual(result["rows"][0], "ChatGPT", "Retained facts never alias a live connection row")

    def test_category_groups_nav_bar_media_subgroups_and_dropdown_labels(self):
        from angelo_agent import providers_page_groups as pg
        from angelo_agent.providers_page_model import summary
        pairs = [
            ({"provider": "FAL", "mode": "fal_api", "name": "fal key"}, {"kind": "connection", "name": "fal key", "lines": ["fal"]}),
            ({"provider": "TRIPO", "mode": "tripo_mcp", "name": "Tripo Sub"}, {"kind": "connection", "name": "Tripo Sub", "lines": ["Tripo"]}),
            ({"provider": "MESHY", "mode": "meshy_mcp", "name": "Meshy Sub"}, {"kind": "connection", "name": "Meshy Sub", "lines": ["Meshy"]}),
        ]
        grouped = pg.group_media_rows(pairs)
        self.assertEqual([r["kind"] for r in grouped], ["divider", "connection", "connection", "divider", "connection"])
        self.assertEqual([r["name"] for r in grouped if r["kind"] == "connection"], ["Meshy Sub", "Tripo Sub", "fal key"])
        self.assertIn("3D models", pg.provider_dropdown_label("GENAI", "TRIPO", "Tripo"))
        self.assertEqual(pg.provider_dropdown_label("CODING", "OPENAI", "OpenAI"), "OpenAI")

        data = model()
        data["sections"][0].update(group_id="group_coding", group_title="Chat & coding")
        data["sections"].append({
            "title": "Media generation", "group_id": "group_media", "group_title": "Media Studio & assets",
            "rows": grouped,
        })
        data["nav"] = pg.nav_for(data["sections"])
        self.assertEqual([a for _, a, _ in data["nav"]], ["jump_coding", "jump_media"])
        self.assertNotIn(None, summary(data)["rows"])
        for width in (1100, 380):
            plan = page.layout(FakeView(), data, width, 2000, 1.0, kit.UiState())
            self.assertTrue({"group_coding", "group_media"} <= set(plan.anchors))
            self.assertTrue({"jump_coding", "jump_media"} <= {a for _, a, _ in plan.hits})
            x, _, w, _ = plan.card
            for (rx, _, rw, _), action, _ in plan.hits:
                self.assertGreaterEqual(rx, x - 1, (width, action))
                self.assertLessEqual(rx + rw, x + w + 7, (width, action))

    def test_the_new_modules_stay_small_and_ui_py_does_not_grow(self):
        for name in ("providers_page_layout.py", "providers_page_draw.py", "providers_page_model.py",
                     "providers_page_host.py", "providers_page_team.py"):
            self.assertLessEqual(len((SOURCES / name).read_text(encoding="utf-8").splitlines()), 500, name)
        self.assertLessEqual(len((SOURCES / "ui.py").read_text(encoding="utf-8").splitlines()), 2274)



class PolicyNotices(unittest.TestCase):
    """AI Providers' attention notices say what the person's own policy file couldn't set with no managed policy at
    all, as the file's (break-it re-read of a92ed1bae16, S2)."""

    @staticmethod
    def managed_title():
        """team_account_ui.MANAGED as its source says it (the module itself needs Blender)."""
        import ast
        tree = ast.parse((SOURCES / "team_account_ui.py").read_text(encoding="utf-8"))
        node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MANAGED")
        return node.value.args[0].value

    def attention(self, policy):
        from types import SimpleNamespace
        from unittest.mock import patch
        from angelo_agent import providers_page_model
        stubs = {"angelo_agent.saved_keys_ui": SimpleNamespace(notices=lambda: []),
                 "angelo_agent.version_carry_over": SimpleNamespace(attention_notices=lambda: []),
                 "angelo_agent.claude_managed": SimpleNamespace(env_overrides=lambda: []),
                 "angelo_agent.connection_access": SimpleNamespace(
                     _team=lambda: SimpleNamespace(signed_in=lambda: False)),
                 "angelo_agent.agent_runtime": SimpleNamespace(override=lambda: None),
                 "angelo_agent.team_account_ui": SimpleNamespace(MANAGED=self.managed_title())}   # It imports bpy.
        import angelo_agent
        with patch.dict(sys.modules, stubs), patch.multiple(angelo_agent, create=True, **{
                name.split(".")[1]: module for name, module in stubs.items()}):
            return providers_page_model._attention(SimpleNamespace(), policy)

    def test_an_unmanaged_policy_shows_the_files_notice(self):
        from angelo_agent import managed_policy
        notices = self.attention(managed_policy.Policy(ignored=("ExtraCACertificates",)))
        titles = [n["title"] for n in notices]
        self.assertTrue(any("Your own policy file (ANGELO_POLICY_FILE)" in t and "ExtraCACertificates" in t
                            for t in titles), titles)
        self.assertFalse(any("managed by your organization" in t for t in titles), titles)

    def test_a_managed_policy_keeps_the_organizations_notice_apart(self):
        from angelo_agent import managed_policy
        policy = managed_policy.with_person_file([(managed_policy.LINUX_FILE, {"ConsoleURL": "ftp://nope"})],
                                                 "policy.json", {"AllowVoice": "maybe"})
        notices = self.attention(policy)
        managed = [n for n in notices if "managed by your organization" in n["title"]]
        self.assertEqual(len(managed), 1)
        self.assertTrue(any("Your organization's Angelo policy has unusable values" in line
                            for line in managed[0]["lines"]))
        self.assertTrue(any("Your own policy file (ANGELO_POLICY_FILE) has unusable values" in n["title"]
                            for n in notices))


class StaleMenuHits(unittest.TestCase):
    """A Remove hit acted on after its ⋯ menu has closed (a quick second click, a press on hits drawn a frame ago)
    does nothing: it never reads the closed menu (gcp-kit: TypeError 'NoneType' object is not subscriptable at
    providers_page_host._act, Linux and Mac GUI)."""

    def act(self, action, menu=None):
        import ast
        import contextlib
        from types import SimpleNamespace
        from unittest.mock import patch
        path = SOURCES / "providers_page_host.py"
        node = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
                    if isinstance(n, ast.FunctionDef) and n.name == "_act")
        removed = []
        ops = SimpleNamespace(connection_remove=lambda *args, **kwargs: removed.append(kwargs))
        scope = {"__package__": "angelo_agent", "__name__": "angelo_agent.providers_page_host", "_menu": menu,
                 "_open_menu": lambda record_id: scope.update(_menu=None), "_model_cache": [1.0, "model"],
                 "preferences_ui": SimpleNamespace(redraw=lambda: None),
                 "MENU_OPERATORS": {}, "SIMPLE_OPERATORS": {},
                 "providers_page_external": SimpleNamespace(ACTIONS=()), "providers_page_rail": SimpleNamespace(ACTIONS=()),
                 "providers_page_actions": SimpleNamespace(OWN=()),
                 "bpy": SimpleNamespace(ops=SimpleNamespace(angelo=ops),
                                        context=SimpleNamespace(temp_override=lambda **k: contextlib.nullcontext()))}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
        stubs = {"angelo_agent.ui": SimpleNamespace(preferences=lambda: None),
                 "angelo_agent.providers_sheet": SimpleNamespace(ConnectionSheet=object)}
        package = sys.modules["angelo_agent"]   # ``from . import ui`` reads the package attribute first.
        with patch.dict(sys.modules, stubs), patch.object(package, "ui", stubs["angelo_agent.ui"], create=True), \
                patch.object(package, "providers_sheet", stubs["angelo_agent.providers_sheet"], create=True):
            scope["_act"](action, None, None, None, None)
        return scope["_menu"], removed

    def test_remove_with_no_menu_open_does_nothing(self):
        for action in ("menu_remove", "menu_remove_confirm"):
            with self.subTest(action=action):
                self.assertEqual(self.act(action), (None, []))

    def test_remove_in_the_open_menu_still_removes(self):
        menu, removed = self.act("menu_remove_confirm", {"id": "c1", "confirm": True})
        self.assertEqual((menu, removed), (None, [{"connection_id": "c1"}]))

    def test_direct_act_propagates_runtime_error_while_modal_catches_it(self):
        import ast
        import contextlib
        from types import SimpleNamespace
        from unittest.mock import patch
        path = SOURCES / "providers_page_host.py"
        node = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
                    if isinstance(n, ast.FunctionDef) and n.name == "_act")

        def refuse(*_args, **_kwargs):
            raise RuntimeError("grant_guard refused")

        scope = {"__package__": "angelo_agent", "__name__": "angelo_agent.providers_page_host", "_menu": {"id": "c1"},
                 "_open_menu": lambda _id: None, "_model_cache": [1.0, "model"],
                 "preferences_ui": SimpleNamespace(redraw=lambda: None),
                 "MENU_OPERATORS": {}, "SIMPLE_OPERATORS": {},
                 "providers_page_external": SimpleNamespace(ACTIONS=()), "providers_page_rail": SimpleNamespace(ACTIONS=()),
                 "providers_page_actions": SimpleNamespace(OWN=()),
                 "bpy": SimpleNamespace(ops=SimpleNamespace(angelo=SimpleNamespace(connection_remove=refuse)),
                                        context=SimpleNamespace(temp_override=lambda **k: contextlib.nullcontext()))}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
        stubs = {"angelo_agent.ui": SimpleNamespace(preferences=lambda: None),
                 "angelo_agent.providers_sheet": SimpleNamespace(ConnectionSheet=object)}
        package = sys.modules["angelo_agent"]
        with patch.dict(sys.modules, stubs), patch.object(package, "ui", stubs["angelo_agent.ui"], create=True), \
                patch.object(package, "providers_sheet", stubs["angelo_agent.providers_sheet"], create=True):
            with self.assertRaisesRegex(RuntimeError, "grant_guard refused"):
                scope["_act"]("menu_remove_confirm", None, None, None, None)

if __name__ == "__main__":
    unittest.main()
