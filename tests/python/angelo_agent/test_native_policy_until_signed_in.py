# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A required team sign-in with no organization policy known: the strictest policy applies, and what it refuses says
to sign in, never that the organization refused (break-it delta review of 1b26e709683, S3); a console's policy that
is there but unusable fails closed (N1); an organization that sends none is known through the kept copy (N2); and a
console that can't be resolved reads no copy at all (N3). Contract: doc/angelo/enterprise_policy.rst."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import app_policy, managed_policy, team_org_policy, team_view  # noqa: E402
from angelo_agent.managed_policy import SIGN_IN_REQUIRED, Policy  # noqa: E402

TEAM = Policy(require_team_sign_in=True)
CONSOLE = "https://console.example"


# The organization's switches a required team sign-in turns off while unknown (managed_organization's maps).
ORG_SWITCHES = ("allow_personal_connections", "allow_personal_media_connections", "allow_local_cli_access",
                "allow_auto_approval", "allow_voice",
                "allow_collaborators", "allow_external_apps", "allow_external_app_steering", "allow_add_on_servers",
                "external_app_kinds", "require_ask_for_edits")
# Helpers that read one of those switches for their caller (delta review of int29, N1: a caller of one reads it too).
SWITCH_READERS = {"personal_allowed", "app_allowed", "_policy_allows"}
ORG_TEXT = re.compile(r"\borganization\b", re.I)
GUARDS = {"off_reason", "is_off_reason", "can_sign_in_now"}
# Texts that are the sign-in wording itself: what off_reason gives, the add-on's, the team row's own prompts.
SIGN_IN_TEXTS = {("managed_policy", "SIGN_IN_REQUIRED"), ("addon_servers", "REFUSED_SIGN_IN"),
                 ("addon_server_notice", "BODY_SIGN_IN"), ("team_account_ui", "INVITE"),
                 ("team_account_ui", "INVITE_REQUIRED")}
# Functions whose organization wording a required team sign-in never reaches, or that choose it themselves.
EXEMPT = {
    "app_policy.reason": "APP_OFF, OTHER_APPS_OFF and LOOK_ONLY come after allow_external_apps is on; the strictest "
                         "never leaves it on (its own refusal goes through off_reason)",
    "app_policy.lock_rows": "the same: only while apps are allowed",
    "addon_servers.build": "why() chooses REFUSED_SIGN_IN from awaiting_sign_in",
    "providers_page_model._attention": "the managed notice's title: RequireTeamSignIn is the organization's own "
                                       "policy, so settings are managed by it; CLAUDE_ROUTE_LINE is no refusal",
    "team_account_ui.draw": "the same managed notice title in Preferences",
    "personal_endpoint_ui.add": "personal_refusal(..., False) names every refusal personal_allowed makes (the switch "
                                "off, or the team sign-in it waits on); OFF is reached only if the policy changed "
                                "between the two reads",
}


def wording_violations(sources):
    """``module.function: what`` for each organization wording a function reading an organization switch says outside
    ``off_reason``; constants are resolved to the module that defines them (names repeat across modules)."""
    trees = {name: ast.parse(text) for name, text in sources.items()}
    constants = {}
    for module, tree in trees.items():
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and \
                    any(isinstance(c, ast.Constant) and isinstance(c.value, str) and ORG_TEXT.search(c.value)
                        for c in ast.walk(node.value)):
                constants[(module, node.targets[0].id)] = True
    found = []
    for module, tree in trees.items():
        names, modules = {}, {}
        for node in ast.walk(tree):   # Imports anywhere in the module, function-local ones included.
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                for alias in node.names:
                    if node.module:
                        names[alias.asname or alias.name] = (node.module, alias.name)
                    else:
                        modules[alias.asname or alias.name] = alias.name

        def says(node):
            if isinstance(node, ast.Name):
                key = (module, node.id) if (module, node.id) in constants else names.get(node.id)
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                key = (modules.get(node.value.id), node.attr)
            else:
                return None
            return key if key in constants and key not in SIGN_IN_TEXTS else None
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or "%s.%s" % (module, fn.name) in EXEMPT:
                continue
            nodes = list(ast.walk(fn))
            if not any(isinstance(n, ast.Attribute) and n.attr in ORG_SWITCHES or isinstance(n, ast.Call) and
                       (getattr(n.func, "attr", None) in SWITCH_READERS or getattr(n.func, "id", None) in SWITCH_READERS)
                       for n in nodes) or \
                    any(isinstance(n, ast.Attribute) and n.attr == "awaiting_sign_in" for n in nodes):
                continue
            inside = {id(sub) for n in nodes if isinstance(n, ast.Call) and
                      (getattr(n.func, "attr", None) in GUARDS or getattr(n.func, "id", None) in GUARDS)
                      for sub in ast.walk(n)}
            doc = fn.body[0].value if fn.body and isinstance(fn.body[0], ast.Expr) else None
            for n in nodes:
                if id(n) in inside or n is doc:
                    continue
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and ORG_TEXT.search(n.value):
                    found.append("%s.%s: %r" % (module, fn.name, n.value[:60]))
                elif says(n):
                    found.append("%s.%s: %s.%s" % ((module, fn.name) + says(n)))
    return sorted(set(found))


class UntilSignedInTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(managed_policy.reset)

    def unknown(self, machine=TEAM):
        managed_policy.reset(machine)
        managed_policy.set_organization_source(lambda: None)
        return managed_policy.current()

    def test_the_strictest_notes_what_it_turned_off_that_this_computer_allows(self):
        policy = self.unknown()
        self.assertFalse(policy.allow_external_apps or policy.allow_add_on_servers or policy.allow_local_cli_access)
        self.assertTrue({"allow_external_apps", "allow_add_on_servers", "allow_local_cli_access", "allow_voice",
                         "allow_auto_approval", "require_ask_for_edits"} <= policy.awaiting_sign_in)
        machine_off = self.unknown(Policy(require_team_sign_in=True, allow_external_apps=False))
        self.assertNotIn("allow_external_apps", machine_off.awaiting_sign_in, "this computer refused it: no sign-in")
        self.assertIn("allow_add_on_servers", machine_off.awaiting_sign_in)
        self.assertIs(managed_policy.current(), managed_policy.current(), "kept while neither policy changes")
        self.assertIn("awaiting_sign_in", managed_policy.DISPLAY_FIELDS, "it decides nothing a process may do")

    def test_a_personal_connection_refused_for_the_awaited_sign_in_says_to_sign_in(self):
        # Delta review of int30, N2: a kept organization copy that allows personal connections, the team sign-in
        # still restoring (offline): personal_allowed refuses, and the Add sheet and the row say to sign in.
        from unittest import mock
        from angelo_agent import personal_endpoint_ui
        managed_policy.reset(TEAM)
        managed_policy.set_organization_source(lambda: {})
        with mock.patch("angelo_agent.connection_access.personal_allowed", return_value=False), \
                mock.patch.object(personal_endpoint_ui, "_allowed", False):
            with self.assertRaises(ValueError) as refused:
                personal_endpoint_ui.add("Local", "http://localhost:11434", "openai-chat", ["m"])
            self.assertEqual(str(refused.exception.args[0]), str(managed_policy.Text(SIGN_IN_REQUIRED)))
            self.assertEqual(str(personal_endpoint_ui.reason({})), str(managed_policy.Text(SIGN_IN_REQUIRED)))

    def test_signed_in_nothing_awaits(self):
        managed_policy.reset(TEAM)
        managed_policy.set_organization_source(lambda: {})
        self.assertEqual(managed_policy.current().awaiting_sign_in, frozenset())
        managed_policy.set_organization_source(lambda: {"allowExternalApps": False})
        self.assertEqual(managed_policy.current().awaiting_sign_in, frozenset())
        refusal = app_policy.refusal(managed_policy.current(), "codex")
        self.assertIn("Your organization doesn't allow AI apps", str(refusal))

    def test_an_app_is_told_to_sign_in_not_to_ask_the_administrator(self):
        refusal = app_policy.refusal(self.unknown(), "codex", "send")
        self.assertEqual(str(refusal), SIGN_IN_REQUIRED, "English for the model, nothing about contacting an admin")
        refused_here = app_policy.refusal(self.unknown(Policy(require_team_sign_in=True, allow_external_apps=False)),
                                          "codex")
        self.assertIn(app_policy.APPS_OFF, str(refused_here))
        self.assertIn("Contact your admin", str(refused_here))

    def test_each_switch_the_sign_in_would_decide_says_so(self):
        policy = self.unknown()
        for name, template in (("allow_local_cli_access", managed_policy.CLI_OFF),
                               ("allow_voice", managed_policy.VOICE_OFF),
                               ("allow_auto_approval", managed_policy.AUTO_APPROVAL_OFF),
                               ("require_ask_for_edits", managed_policy.ASK_REQUIRED)):
            with self.subTest(name):
                self.assertEqual(managed_policy.off_reason(policy, name, template).template, SIGN_IN_REQUIRED)
                self.assertEqual(managed_policy.off_reason(Policy(), name, template).template, template)
                why = managed_policy.off_reason(policy, name, template)
                self.assertTrue(managed_policy.is_off_reason(why, template), "the lock line's own")
        self.assertEqual(managed_policy.personal_refusal(policy, False).template, SIGN_IN_REQUIRED)
        self.assertEqual(managed_policy.personal_refusal(Policy(allow_personal_connections=False), True).template,
                         managed_policy.PERSONAL_OFF)

    def test_no_refusal_of_a_switch_a_sign_in_decides_bypasses_off_reason(self):
        """Every surface: a function that reads one of the organization's switches and says "organization" says it
        through ``off_reason`` (delta reviews of 1b26e709683 S3 and 1cf0673c950 S1: literals and constants alike)."""
        sources = {path.stem: path.read_text(encoding="utf-8")
                   for path in (ROOT / "scripts/addons_core/angelo_agent").glob("*.py")}
        self.assertEqual(wording_violations(sources), [])
        planted = dict(sources, planted="def f(policy):\n    if not policy.allow_voice:\n"
                                         "        return 'Your organization turned voice off.'\n")
        self.assertEqual([v.split(":")[0] for v in wording_violations(planted)], ["planted.f"], "the scan finds one")

    def test_a_refusal_offers_the_sign_in_only_where_signing_in_resolves_it(self):
        # UI/UX audit MP-11: the lock line and the add-on notice offer the team sign-in, only when it can start.
        import types
        from unittest import mock
        policy = self.unknown()
        account = types.SimpleNamespace(account=lambda: object())
        with mock.patch.dict(sys.modules, {"angelo_agent.team_account_ui": account}):
            import angelo_agent
            with mock.patch.object(angelo_agent, "team_account_ui", account, create=True):
                self.assertTrue(managed_policy.can_sign_in_now(policy, "allow_add_on_servers"))
                self.assertFalse(managed_policy.can_sign_in_now(Policy(allow_add_on_servers=False),
                                                                "allow_add_on_servers"), "refused here: no sign-in lifts it")
                broken = managed_policy.until_signed_in(Policy(require_team_sign_in=True,
                                                               console_url=managed_policy.INVALID))
                self.assertFalse(managed_policy.can_sign_in_now(broken, "allow_add_on_servers"),
                                 "this computer's policy makes sign-in unusable")
            none = types.SimpleNamespace(account=lambda: None)
            with mock.patch.object(angelo_agent, "team_account_ui", none, create=True), \
                    mock.patch.dict(sys.modules, {"angelo_agent.team_account_ui": none}):
                self.assertFalse(managed_policy.can_sign_in_now(policy, "allow_add_on_servers"), "no team account")

    def test_the_kept_copy_for_a_process_without_a_sign_in_awaits_too(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = managed_policy.with_kept_organization(TEAM, directory, {})
            self.assertFalse(policy.allow_external_apps)
            self.assertIn("allow_external_apps", policy.awaiting_sign_in)
            self.assertEqual(str(app_policy.refusal(policy, "codex")), SIGN_IN_REQUIRED)


class SentPolicyTests(unittest.TestCase):
    def test_absent_narrows_nothing_but_unusable_fails_closed(self):
        self.assertIsNone(team_view.sent_policy({}), "a console without app policies")
        for value in ("x", None, [], 3):
            with self.subTest(value=value):
                policy = team_view.sent_policy({"policy": value})
                self.assertFalse(policy["allowAddOnServers"] or policy["allowExternalApps"])
        self.assertTrue(team_view.sent_policy({"policy": {}})["allowAddOnServers"], "defaults: on")


class KeptCopyTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(managed_policy.reset)

    def test_a_signed_in_organization_without_a_policy_is_known_after_an_offline_restart(self):
        """Delta review N2: team sign-in, no console policy -> {} -> saved -> read back as known, not the strictest."""
        managed_policy.reset(TEAM)
        with tempfile.TemporaryDirectory() as directory:
            view = SimpleNamespace(signed_in=True, status="signed_in", org_policy=None)
            account = SimpleNamespace(console_url=CONSOLE, view=lambda: view)
            organization = team_org_policy.OrganizationPolicy(account, directory)
            self.assertEqual(organization.current(), {})
            organization.remember(view)
            saved = json.loads(Path(directory, team_org_policy.FILE).read_text(encoding="utf-8"))
            self.assertEqual(saved["console"], CONSOLE)
            offline = SimpleNamespace(console_url=CONSOLE,
                                      view=lambda: SimpleNamespace(signed_in=False, status="offline"))
            restarted = team_org_policy.OrganizationPolicy(offline, directory)
            managed_policy.set_organization_source(restarted.current)
            self.assertIsNotNone(restarted.current())
            self.assertTrue(managed_policy.current().allow_external_apps, "known: it narrows nothing")
            self.assertEqual(managed_policy.current().awaiting_sign_in, frozenset())
            kept = team_org_policy.read_saved(directory, CONSOLE)
            self.assertTrue(kept["allowExternalApps"], "the launcher's and startup's reader agree")
            launched = managed_policy.with_kept_organization(TEAM, directory, {"ANGELO_CONSOLE_URL": CONSOLE})
            self.assertTrue(launched.allow_external_apps and launched.allow_add_on_servers)

    def test_a_console_that_cant_be_resolved_reads_no_copy_under_a_team_sign_in(self):
        """Delta review N3: the window can't sign in there, so no console's copy counts."""
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, team_org_policy.FILE).write_text(json.dumps(
                {"console": CONSOLE, "saved": 1.0, "policy": {"allowExternalApps": True}}), encoding="utf-8")
            broken = {"ANGELO_CONSOLE_URL": "not a console"}
            policy = managed_policy.with_kept_organization(TEAM, directory, broken)
            self.assertFalse(policy.allow_external_apps)
            self.assertIn("allow_external_apps", policy.awaiting_sign_in)
            self.assertTrue(managed_policy.with_kept_organization(Policy(), directory, broken).allow_external_apps,
                            "without a required team sign-in, the copy only narrows")


if __name__ == "__main__":
    unittest.main()
