# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Under a policy that keeps personal connections off, AI Providers shows no personal coding-agent row at all.

One rule (``managed_policy.personal_refusal``) decides every personal coding-agent row the page can show: the
Connect offers, saved subscriptions and API keys, and a provider's own notice row (the Gemini subscription's
"Unavailable" row), in the canvas page (``providers_page_model.build``) and in the native fallback layout
(``team_account_ui.draw_new_connection`` and ``draw``, whose answer decides the personal groups in ``ui.py``).
While it refuses, the canvas has no "Coding agents" section and no Add button; the Attention banner says the
organization manages these settings. The 2.2.0 candidate showed a locked Gemini row in a "Coding agents" section
under such a policy (test_blender_team_account, page_attention_lists_the_policy), while the Claude and ChatGPT rows
followed the rule; the native fallback checked only ``allow_personal_connections``, so a required team sign-in that
was still restoring offered New connection. These cases check EVERY registered personal coding mode, so a provider
added later can't diverge, and check what each one shows while personal connections are allowed (not vacuous).
Host-only: the page's other sections are stand-ins; the coding rows are the real ones.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from angelo_agent import first_run, gemini_subscription as gemini, managed_policy, provider_registry  # noqa: E402
from angelo_agent import providers_page_model as model  # noqa: E402
from angelo_agent.team_view import AccountView  # noqa: E402
from angelo_agent.ui_text import iface_  # noqa: E402

PERSONAL_CODING = sorted(mode for mode, spec in provider_registry.SPECS.items()
                         if spec["group"] == provider_registry.CODING and spec["method"] != provider_registry.TEAM)
REFUSING = {"personal connections off": dict(allow_personal_connections=False),
            "team sign-in required, signed out": dict(require_team_sign_in=True)}
CODING_TITLE = iface_("Coding agents")


def organization(**fields):
    return managed_policy.Policy(keys=frozenset(fields), **fields)   # An organization's file sets them.


class Store:
    """A saved connection of every personal coding mode; nothing dismissed, every sign-in still suggested."""
    def __init__(self):
        self.records = {f"id-{mode}": {"id": f"id-{mode}", "mode": mode, "name": f"saved {mode}",
                                       "provider": provider_registry.SPECS[mode]["provider"],
                                       "method": provider_registry.SPECS[mode]["method"]}
                        for mode in PERSONAL_CODING}
        self.ignored_native_modes = set()

    def suggests_native(self, mode):
        return True


def stand_ins(signed_in):
    """The page's sections that are not coding rows, and the modules that need Blender."""
    account = SimpleNamespace(view=lambda: SimpleNamespace(signed_in=signed_in, seat=signed_in))
    return {
        # signed_in(): what the one eligibility rule asks the team (connection_access.personal_refusal_now).
        "team_account_ui": SimpleNamespace(_account=account, account=lambda: account, signed_in=lambda: signed_in),
        "providers_page_team": SimpleNamespace(model=lambda: None),
        "providers_page_endpoints": SimpleNamespace(section=lambda: None),
        "providers_page_personal": SimpleNamespace(section=lambda: {"title": "own", "rows": []},
                                                   locked=lambda refusal: {"title": "own locked", "rows": []}),
        "saved_keys_ui": SimpleNamespace(storage_label=lambda record, in_memory: None),
        "fab_ui": SimpleNamespace(preferences_section=lambda prefs: {"title": "fab", "rows": []}),
        "providers_page_external": SimpleNamespace(section=lambda ui, prefs, policy: {"title": "external", "rows": []}),
        "welcome_screen": SimpleNamespace(BANNER_PICTURE=SimpleNamespace(failed=False)),
    }


def fake_ui(store):
    every = {mode: "Connected to someone" for mode in first_run.CONNECT}   # Every subscription signed in here.
    return SimpleNamespace(
        connections=lambda: store, state_directory=lambda: None, _authentication=SimpleNamespace(status=every),
        connection_ready=lambda record: True, connection_status=lambda record: "Connected",
        catalogs=lambda: SimpleNamespace(entries={}), _memory_keys={},
        _api_connections=SimpleNamespace(results={}))


def build(policy, signed_in=False, cli=False, reason=None):
    """The real ``build`` with every personal coding row able to show: each mode saved, each other subscription's
    Connect offer available, the Gemini subscription in the feed. ``cli``: its CLI was found; ``reason``: what its
    eligibility answers (None: eligible). Its Connect offer follows the real ``gemini_subscription.offerable``."""
    stubs = stand_ins(signed_in)
    patches = [mock.patch.dict(sys.modules, {f"angelo_agent.{name}": stub for name, stub in stubs.items()})]
    patches += [mock.patch.object(angelo_agent, name, stub, create=True) for name, stub in stubs.items()]
    patches += [mock.patch.object(model, name, lambda *args, _name=name, **kwargs: {"title": _name, "rows": []})
                for name in ("_permissions", "_background_jobs", "_parallel_edit", "_enhance")]
    available = first_run.runtime_available
    patches += [mock.patch.object(model, "_attention", lambda ui, policy: ()),
                mock.patch.object(model, "enabled_in_feed", lambda mode, directory=None: True),
                mock.patch.object(managed_policy, "current", lambda *args: policy),
                mock.patch.object(first_run, "runtime_available",
                                  lambda mode, status: available(mode, status) if mode == gemini.MODE else True),
                mock.patch.object(gemini, "_installed", cli),
                mock.patch.object(gemini, "eligibility", lambda *args, **kwargs: reason)]
    for patch in patches:
        patch.start()
    try:
        return model.build(fake_ui(Store()), prefs=SimpleNamespace())
    finally:
        for patch in reversed(patches):
            patch.stop()


def rows(page):
    return [row for section in page["sections"] for row in section.get("rows", ())]


def names_of(mode):
    """Every name a row of ``mode`` can carry: its saved connection, its Connect offer, its notice row."""
    names = {f"saved {mode}"}
    if mode in first_run.CONNECT:
        names.add(iface_(first_run.CONNECT[mode]["title"]))
    if mode == gemini.MODE:
        names.add(iface_(gemini.NAME))
    return names


def gemini_offer(page):
    """The Connect Gemini row (``connect_rows``): its button runs quick_connect for the mode."""
    return [row for row in rows(page) if (iface_("Connect Gemini"), "quick_connect", gemini.MODE, "primary")
            in row.get("buttons", ())]


def gemini_notice(page):
    """The Gemini notice row (``gemini_row``): a lock, the Unavailable chip and one line per reason."""
    return [row for row in rows(page) if row.get("glyph") == "lock" and row.get("name") == iface_(gemini.NAME)]


class PersonalRowsFollowOnePolicyRule(unittest.TestCase):
    def test_every_personal_coding_mode_is_covered(self):
        # The registry's subscriptions and keys, Gemini's subscription among them; a new provider joins by itself.
        for mode in ("claude_subscription", "codex_subscription", "gemini_subscription", "claude_api", "codex_api"):
            self.assertIn(mode, PERSONAL_CODING)

    def test_allowed_each_mode_shows_its_rows(self):
        page = build(managed_policy.Policy())
        shown = {row.get("name") for row in rows(page)}
        for mode in PERSONAL_CODING:
            with self.subTest(mode=mode):
                self.assertTrue(names_of(mode) & shown, f"{mode} shows no row while personal connections are allowed")
        self.assertIn(CODING_TITLE, [s["title"] for s in page["sections"]])

    def test_allowed_gemini_shows_its_offer_or_its_notice_with_the_reason(self):
        unavailable = (iface_("Unavailable"), "muted", False)
        no_cli = [iface_(gemini.INSTALL), iface_(gemini.MODEL)]
        cases = {   # (policy, team signed in, CLI found, eligibility, the notice's lines or None for the offer)
            "eligible, CLI found": (managed_policy.Policy(), False, True, None, None),
            "eligible, no CLI": (managed_policy.Policy(), False, False, None, no_cli),
            "team seat, personal allowed": (organization(require_team_sign_in=True), True, True,
                                            gemini.INDIVIDUAL_ONLY, [iface_(gemini.INDIVIDUAL_ONLY)]),
            "machine policy, personal allowed": (organization(allow_voice=False), False, True,
                                                 gemini.MACHINE_POLICY, [iface_(gemini.MACHINE_POLICY)]),
        }
        for case, (policy, signed_in, cli, reason, lines) in cases.items():
            with self.subTest(case=case):
                self.assertIsNone(managed_policy.personal_refusal(policy, signed_in))
                page = build(policy, signed_in=signed_in, cli=cli, reason=reason)
                if lines is None:
                    self.assertEqual(len(gemini_offer(page)), 1)
                    self.assertEqual(gemini_notice(page), [])
                else:
                    self.assertEqual(gemini_offer(page), [])
                    [notice] = gemini_notice(page)
                    self.assertEqual(notice["lines"], lines)
                    self.assertEqual(notice["chip"], unavailable)

    def test_refused_no_mode_shows_any_row(self):
        for case, fields in REFUSING.items():
            policy = organization(**fields)
            self.assertIsNotNone(managed_policy.personal_refusal(policy, False))
            for cli, reason in ((False, None), (True, None), (True, gemini.INDIVIDUAL_ONLY)):
                page = build(policy, cli=cli, reason=reason)
                shown = {row.get("name") for row in rows(page)}
                for mode in PERSONAL_CODING:
                    with self.subTest(case=case, cli=cli, reason=reason, mode=mode):
                        self.assertFalse(names_of(mode) & shown, f"{mode} shows a row under '{case}'")
                with self.subTest(case=case, cli=cli, reason=reason):
                    self.assertNotIn(CODING_TITLE, [s["title"] for s in page["sections"]])
                    self.assertNotIn("add", page["hero"])

    def test_a_team_sign_in_that_lifts_the_requirement_shows_them_again(self):
        page = build(organization(require_team_sign_in=True), signed_in=True)
        self.assertEqual(len(gemini_notice(page)), 1)   # The CLI is missing: its notice, in Coding agents.
        self.assertIn(CODING_TITLE, [s["title"] for s in page["sections"]])


class Layout:
    """A stand-in Blender layout that records the operators drawn."""
    def __init__(self):
        self.operators = []

    def operator(self, name, **kwargs):
        self.operators.append(name)

    def box(self):
        return self

    row = box

    def label(self, **kwargs):
        pass

    def separator(self):
        pass


class NativeFallbackFollowsTheSameRule(unittest.TestCase):
    """The native AI Providers layout (``ui.py``): New connection and the personal groups."""

    @classmethod
    def setUpClass(cls):
        bpy = ModuleType("bpy")
        bpy.types = SimpleNamespace(Menu=object, Operator=object, Panel=object)
        bpy.props = SimpleNamespace(EnumProperty=lambda **_: None, StringProperty=lambda **_: None)
        bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
        cls.before = dict(vars(angelo_agent))
        with mock.patch.dict(sys.modules, {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props}):
            sys.modules.pop("angelo_agent.team_account_ui", None)
            from angelo_agent import team_account_ui
        cls.ui = team_account_ui

    @classmethod
    def tearDownClass(cls):
        # The stand-in-bpy imports leave sys.modules with patch.dict; drop them from the package too, so a later file
        # in the same process imports the real modules again.
        for name in [name for name in vars(angelo_agent) if name not in cls.before]:
            delattr(angelo_agent, name)
        for name, value in cls.before.items():
            setattr(angelo_agent, name, value)

    def drawn(self, policy, view):
        account = SimpleNamespace(view=lambda: view, console_url="https://console.example")
        layout = Layout()
        with mock.patch.object(managed_policy, "current", lambda *args: policy), \
                mock.patch.object(self.ui, "_account", account), \
                mock.patch.object(self.ui.policy_notes, "lines", lambda policy: []), \
                mock.patch.object(self.ui, "_draw_signed_in", lambda box, view: None):   # Its card needs Blender.
            self.ui.draw_new_connection(layout)
            personal = self.ui.draw(Layout(), SimpleNamespace())
        return "angelo.new_connection" in layout.operators, personal

    def test_new_connection_and_the_personal_groups_follow_personal_refusal(self):
        restoring = AccountView(status="restoring")
        signed_in = AccountView(status="signed_in", org_name="N", email="m@x", seat=True)
        cases = {   # (policy, view, New connection offered and personal groups shown)
            "unmanaged": (managed_policy.Policy(), restoring, True),
            "personal off": (managed_policy.Policy(allow_personal_connections=False), restoring, False),
            # A required sign-in still restoring, the cached organization policy allowing personal ones.
            "required sign-in, restoring": (managed_policy.Policy(require_team_sign_in=True), restoring, False),
            "required sign-in, signed in": (managed_policy.Policy(require_team_sign_in=True), signed_in, True),
        }
        for case, (policy, view, allowed) in cases.items():
            with self.subTest(case=case):
                self.assertEqual(allowed, managed_policy.personal_refusal(policy, view.signed_in) is None)
                self.assertEqual(self.drawn(policy, view), (allowed, allowed))


if __name__ == "__main__":
    unittest.main()
