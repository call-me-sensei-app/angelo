# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread glue of the team account (team_account_ui.py) and the team modules' hygiene.

The glue is imported with a minimal stand-in for ``bpy``. It must mirror a
current grant key into ``ui._memory_keys`` for usable team coding connections
only, renew only when chats are idle (the account's policy receives ``idle``),
withdraw keys and stop idle runtimes on sign-out, and keep team connections out
of the stored connections. The hygiene tests pin the size, license, bpy-free
core and the single loopback listener.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
from dataclasses import replace
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import team_connections  # noqa: E402
from angelo_agent.team_view import AccountView  # noqa: E402

CORE = ("team_account.py", "team_account_keys.py", "team_account_reads.py", "team_connections.py",
        "team_endpoints.py", "team_errors.py", "team_grants.py", "team_http.py", "team_lock.py",
        "team_org_policy.py", "team_page_art.py", "team_pages.py", "team_reads.py", "team_runtime.py",
        "team_signin.py", "team_token_store.py", "team_view.py", "managed_policy.py", "display_text.py",
        "connection_access.py", "team_usage_buffer.py", "team_usage_reports.py")
GRANT_KEY = "agk_" + "g" * 43


def bpy_stub():
    bpy = ModuleType("bpy")
    bpy.types = ModuleType("bpy.types")
    bpy.types.Operator = bpy.types.Panel = object
    bpy.props = ModuleType("bpy.props")
    bpy.props.EnumProperty = bpy.props.StringProperty = lambda **_: None
    bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
    bpy.context = SimpleNamespace(window_manager=SimpleNamespace(windows=[]))
    return {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props}


def fresh(test, *names):
    """``angelo_agent.<names[0]>`` imported afresh, ``names`` dropped first from sys.modules AND from the package: a
    ``from angelo_agent import x`` takes a leftover package attribute, so dropping sys.modules alone could hand back
    an older copy holding another glue (review of rel7, SHOULD). At ``test``'s cleanup both bindings go back as they
    were: the callers import under ``patch.dict(sys.modules)``, which restores sys.modules alone, so the package kept
    the fresh copy while sys.modules held the old one (review of 6a60e573f12, SHOULD 2). Every ``angelo_agent``
    module goes back, not only ``names``: the import can pull in others (the glue imports team_account), whose
    package attribute would otherwise outlive the sys.modules entry (review of a78a028e7ac, SHOULD 1)."""
    import importlib
    import angelo_agent
    package = vars(angelo_agent)
    saved_modules = {key: value for key, value in sys.modules.items() if key.startswith("angelo_agent.")}
    saved_attributes = {key: value for key, value in package.items() if isinstance(value, ModuleType)}

    def restore():
        for key in [key for key in sys.modules if key.startswith("angelo_agent.") and key not in saved_modules]:
            sys.modules.pop(key, None)
        sys.modules.update(saved_modules)
        for key in [key for key, value in package.items() if isinstance(value, ModuleType) and key not in saved_attributes]:
            package.pop(key, None)
        package.update(saved_attributes)
    test.addCleanup(restore)
    for name in names:
        sys.modules.pop("angelo_agent." + name, None)
        vars(angelo_agent).pop(name, None)
    return importlib.import_module("angelo_agent." + names[0])


def import_glue(test):
    with patch.dict(sys.modules, bpy_stub()):
        return fresh(test, "team_account_ui", "team_chat", "preferences_ui")


class FreshImportHygiene(unittest.TestCase):
    def test_every_angelo_agent_binding_goes_back_after_a_fresh_glue(self):
        """The glue's own imports (team_account and the rest) leave neither a sys.modules entry nor a package
        attribute behind once the test that imported it ends (review of a78a028e7ac, SHOULD 1)."""
        import angelo_agent

        def bindings():
            return ({key: value for key, value in sys.modules.items() if key.startswith("angelo_agent.")},
                    {key: value for key, value in vars(angelo_agent).items() if isinstance(value, ModuleType)})
        original, cleanups = bindings(), []
        self.addCleanup(lambda: (sys.modules.update(original[0]), vars(angelo_agent).update(original[1])))
        sys.modules.pop("angelo_agent.team_account", None)   # Absent at first, as the review's failing input.
        vars(angelo_agent).pop("team_account", None)
        before = bindings()
        import_glue(SimpleNamespace(addCleanup=cleanups.append))
        for cleanup in reversed(cleanups):
            cleanup()
        after = bindings()
        self.assertEqual(set(after[0]), set(before[0]), "sys.modules entries")
        self.assertEqual(set(after[1]), set(before[1]), "package attributes")
        self.assertTrue(all(after[0][key] is before[0][key] for key in before[0]))
        self.assertTrue(all(after[1][key] is before[1][key] for key in before[1]))


class FakeAccount:
    console_url = "https://console.angelo.studio"

    def __init__(self):
        self.state = AccountView(status="signed_in", org_id="org-1", org_name="Northwind Studio", user_id="user-1",
                                 seat=True, scopes=frozenset({"api", "generate"}), providers=("anthropic", "openai"),
                                 version=1)
        self.key, self.idle = GRANT_KEY, []

    def view(self):
        return self.state

    def grant_key(self):
        return self.key

    def refused_grant_key(self, key):
        self.refused = key

    def tick(self, idle):
        self.idle.append(idle)

    def refresh_providers(self, older_than=0.0):
        self.rechecks = getattr(self, "rechecks", 0) + 1
        return True

    def close(self):
        pass


class Controller:
    def __init__(self, connection_id, busy=False):
        self.state, self.busy, self.version, self.connection_error = {"connection_id": connection_id}, busy, 0, False
        self.provider, self.api_key, self.closed = SimpleNamespace(close=self.close_provider), GRANT_KEY, False

    def close_provider(self):
        self.closed = True


class Recorder:
    """A layout that records every label drawn in it and in the boxes and rows it hands out."""

    def __init__(self, labels=None):
        self.labels = [] if labels is None else labels

    def label(self, text="", **_):
        self.labels.append(text)

    def __getattr__(self, _name):
        return lambda *args, **kwargs: Recorder(self.labels)


class PolicyNotesDrawn(unittest.TestCase):
    """The Angelo team section of Preferences shows what the person's own policy file couldn't set, in its own
    sentence, with no managed policy at all; the organization's sentence stays the organization's (break-it re-read
    of a92ed1bae16, S2)."""

    def draw(self, policy):
        glue = import_glue(self)
        layout = Recorder()
        with patch.object(glue.managed_policy, "current", lambda: policy), patch.object(glue, "_account", None):
            glue.draw(layout, SimpleNamespace())
        return layout.labels

    def test_an_unmanaged_policy_shows_the_files_note(self):
        from angelo_agent import managed_policy, policy_notes
        policy = managed_policy.Policy(ignored=("ExtraCACertificates",))
        self.assertFalse(policy.managed)
        labels = " ".join(self.draw(policy))
        self.assertIn("Your own policy file (ANGELO_POLICY_FILE)", labels)
        self.assertIn("ExtraCACertificates", labels)
        self.assertNotIn("managed by your organization", labels)
        self.assertNotIn(policy_notes.MANAGED_PROBLEM.split("(")[0], labels)

    def test_the_organizations_problem_keeps_its_sentence(self):
        from angelo_agent import managed_policy
        policy = managed_policy.combine([(managed_policy.LINUX_FILE, {"ConsoleURL": "ftp://nope"})])
        labels = " ".join(self.draw(policy))
        self.assertIn("Your organization's Angelo policy has unusable values", labels)
        self.assertNotIn("Your own policy file", labels)


class GlueTests(unittest.TestCase):
    def setUp(self):
        self.glue = import_glue(self)
        self.account = FakeAccount()
        self.glue.close()
        self.glue._account = self.account
        self.addCleanup(self.glue.close)
        self.invalidated = []
        self.ui = SimpleNamespace(_controllers={}, _memory_keys={"personal": "kept"},
                                  catalogs=lambda: SimpleNamespace(invalidate=self.invalidated.append))
        patcher = patch.object(self.glue.preferences_ui, "redraw", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ids(self):
        return {r["mode"]: r["id"] for r in self.glue.records().values()}

    def test_grant_key_reaches_only_usable_team_coding_connections(self):
        self.assertTrue(self.glue.pump(self.ui))
        ids = self.ids()
        self.assertEqual(set(ids), {"claude_team", "codex_team", "openai_images_team"})
        self.assertEqual(self.ui._memory_keys[ids["claude_team"]], GRANT_KEY)
        self.assertEqual(self.ui._memory_keys[ids["codex_team"]], GRANT_KEY)
        self.assertNotIn(ids["openai_images_team"], self.ui._memory_keys, "Studio uses the access token")
        self.assertEqual(self.ui._memory_keys["personal"], "kept")
        self.assertFalse(self.glue.pump(self.ui), "nothing changed")
        self.assertEqual(self.account.idle, [True, True])
        self.assertTrue(self.glue.ready(next(r for r in self.glue.records().values() if r["mode"] == "claude_team")))
        self.assertIn(ids["openai_images_team"], self.glue.health_results())

    def test_renewal_is_offered_only_when_no_chat_is_running(self):
        self.ui._controllers = {"a": Controller(None, busy=True)}
        self.glue.pump(self.ui)
        self.assertEqual(self.account.idle, [False])

    def test_a_key_the_gateway_refused_mid_chat_is_replaced_once(self):
        self.glue.pump(self.ui)
        chat = Controller(self.ids()["claude_team"])
        chat.connection_error = True
        self.ui._controllers = {"a": chat}
        self.account.refused = None
        self.glue.pump(self.ui)
        self.assertEqual(self.account.refused, GRANT_KEY)
        self.account.refused, self.account.key = None, "agk_" + "n" * 43
        self.glue.pump(self.ui)
        self.assertIsNone(self.account.refused, "the chat still holds the old key until its next request: no loop")

    def test_the_first_run_card_offers_the_team_until_a_team_chat_can_start(self):
        self.glue.pump(self.ui)
        self.assertIsNone(self.glue.welcome_row(), "usable team coding connections: nothing to set up")
        self.account.state = replace(self.account.state, seat=False, version=2)
        self.glue.pump(self.ui)
        # The reason, for a member: contact the admin (team_access has every case).
        self.assertEqual(self.glue.welcome_row(), {"label": "No seat in Northwind Studio", "note": "Contact your admin",
                                                   "action": "welcome_team", "value": ""})
        self.account.state = AccountView(version=3)
        self.glue.pump(self.ui)
        self.assertEqual(self.glue.welcome_row()["note"], "Sign in with your organization account")
        # A first launch whose key store couldn't be read, or a canceled sign-in, has a detail line but nothing
        # ended: never "Signed out of your team" (2.1.0 showed it to people who never had a team).
        self.account.state = AccountView(message="Sign-in canceled.", version=4)
        self.assertEqual(self.glue.welcome_row()["note"], "Sign in with your organization account")
        lost = {"expired", "console", "removed"}
        for ended, note in (("signed_out", "Signed out of your team · sign in again"),
                            ("console", "Signed out of your team · sign in again"),
                            ("expired", "Sign-in expired · sign in again"),
                            ("removed", "No longer a member · ask your admin"),
                            ("unfinished", "Sign-in didn't finish · try again"),
                            ("refused", "This account isn't allowed on this computer · sign in with another")):
            for org in ("", "Northwind Studio"):
                self.account.state = AccountView(message="detail", ended=ended, ended_org=org, version=4)
                row = self.glue.welcome_row()
                self.assertEqual(row["note"], note, ended)
                # TS-1: a lost sign-in says which team and stands out; anything else is the product's one name (TS-2).
                self.assertEqual(row["label"], org if org and ended in lost else "Angelo Team", (ended, org))
                self.assertEqual(row.get("attention", False), ended in lost, ended)
                if org and ended in lost:
                    from angelo_agent.display_text import Verbatim
                    self.assertIsInstance(row["label"], Verbatim, "a team's name is never looked up in a catalogue")
        from angelo_agent import team_chat, team_view
        self.assertEqual(set(team_chat.ENDED_NOTES), set(team_view.ENDS), "every kind has its own note")
        for status, note in (("signing_in", "Finish signing in in your browser"),
                             ("restoring", "Restoring your team sign-in…"),
                             ("offline", "Couldn't reach Angelo · retrying every minute")):
            self.account.state = AccountView(status=status, version=5)
            self.assertEqual(self.glue.welcome_row()["note"], note)

    def test_ai_providers_flags_only_a_sign_in_that_was_lost(self):
        with patch.dict(sys.modules, bpy_stub()):
            providers_page_team = fresh(self, "providers_page_team")
        self.assertIs(providers_page_team.team, self.glue)
        self.account.state = AccountView(version=2)
        first = providers_page_team.model()
        self.assertEqual((first["lines"], first["problems"]), ([self.glue.INVITE], []), "a first launch: the invitation alone")
        for ended, flagged in (("expired", True), ("console", True), ("removed", True),
                               ("signed_out", False), ("unfinished", False), ("refused", False), ("", False)):
            self.account.state = AccountView(message="Why it ended.", ended=ended, version=3)
            data = providers_page_team.model()
            self.assertEqual("Why it ended." in data["problems"], flagged, ended)
            self.assertEqual("Why it ended." in data["lines"], not flagged, ended)
            # The same account can't come back after these: the button offers another (audit TS-3).
            self.assertEqual(data["button"][0], "Sign In with Another Account" if ended in {"removed", "refused"}
                             else "Sign In", ended)

    def test_ai_providers_never_points_the_person_to_ai_providers(self):
        """Both AI Providers drawers show the account's messages without "in Preferences > AI Providers" (they are
        that page, with its own Sign in button); the chat keeps the pointer (team_errors.at_fix)."""
        from angelo_agent import team_errors
        from angelo_agent.display_text import Text
        with patch.dict(sys.modules, bpy_stub()):
            providers_page_team = fresh(self, "providers_page_team")
        pointer = "Preferences > AI Providers"
        states = (AccountView(message=Text(team_errors.ENDED), ended="console", version=2),
                  AccountView(message=Text(team_errors.SIGN_IN_AGAIN), ended="signed_out", version=3),
                  AccountView(status="offline", message=Text(team_errors.HELD_ELSEWHERE), version=4),
                  replace(self.account.state, message=Text(team_errors.DROPPED), version=5))
        for state in states:
            self.account.state = state
            with self.subTest(status=state.status, message=state.message.template):
                layout = Recorder()
                with patch.dict(sys.modules, bpy_stub()):   # Signed in, the canvas reads team_chat, which imports bpy.
                    data = providers_page_team.model()
                    self.glue.draw(layout, SimpleNamespace())
                canvas = [line for row in data.get("rows", [data])
                          for line in row.get("lines", []) + row.get("problems", [])]
                for drawer, lines in (("canvas", canvas), ("classic", layout.labels)):
                    self.assertFalse([line for line in lines if pointer in line], drawer)
                    self.assertIn(str(team_errors.at_fix(state.message)), " ".join(lines), drawer)
        self.assertIn(pointer, str(Text(team_errors.ENDED)), "the message itself, as the chat shows it, keeps it")

    def test_a_team_only_policy_leaves_the_team_row_alone_on_the_card(self):
        from angelo_agent import managed_policy
        rows = [{"id": "team"}, {"id": "claude_subscription"}, {"id": "api_key"}]
        managed_policy.reset(managed_policy.Policy())
        self.addCleanup(managed_policy.reset)
        self.assertEqual(self.glue.team_only_options(rows), rows)
        managed_policy.reset(managed_policy.Policy(allow_personal_connections=False))
        self.assertEqual(self.glue.team_only_options(rows), [{"id": "team"}])

    def required_sign_in(self, status, allow_personal=True):
        """RequireTeamSignIn with personal connections allowed (or not), the team account at ``status``; the one rule
        (connection_access) reads this glue's account."""
        from angelo_agent import connection_access, managed_policy
        managed_policy.reset(managed_policy.Policy(require_team_sign_in=True,
                                                   allow_personal_connections=allow_personal))
        self.addCleanup(managed_policy.reset)
        managed_policy.set_organization_source(lambda: {} if status == "signed_in" else None)
        self.account.state = replace(self.account.state, status=status)
        patcher = patch.object(connection_access, "_team", lambda: self.glue)
        patcher.start()
        self.addCleanup(patcher.stop)
        return connection_access

    def test_a_required_sign_in_offers_personal_rows_once_signed_in(self):
        rows = [{"id": "team"}, {"id": "claude_subscription"}, {"id": "api_key"}]
        access = self.required_sign_in("signed_in")   # 2.2.0 final audit: team_only kept the team row alone.
        self.assertTrue(access.personal_allowed())
        self.assertEqual(self.glue.team_only_options(rows), rows)
        for status in ("offline", "signed_out", "restoring"):
            with self.subTest(status=status):
                access = self.required_sign_in(status)
                self.assertFalse(access.personal_allowed())
                self.assertEqual(self.glue.team_only_options(rows), [{"id": "team"}])

    def offline_labels(self):
        layout = Recorder()
        self.glue.draw(layout, SimpleNamespace())
        return " ".join(str(label) for label in layout.labels)

    def test_offline_says_what_happens_to_personal_connections(self):
        self.required_sign_in("offline")   # Offline is not signed in: personal connections are refused meanwhile.
        labels = self.offline_labels()
        self.assertNotIn("Personal connections keep working", labels)
        self.assertNotIn("reaches your team again", labels)
        self.assertIn("New personal use needs a successful team sign-in", labels)
        self.assertIn("another Angelo window holds an unsaved sign-in", labels)
        self.required_sign_in("offline", allow_personal=False)   # Off: its own line says so; no promise either way.
        labels = self.offline_labels()
        self.assertNotIn("Personal connections keep working", labels)
        self.assertNotIn("New personal use needs", labels)
        from angelo_agent import managed_policy
        managed_policy.reset(managed_policy.Policy())   # No policy: they do keep working.
        self.assertIn("Personal connections keep working", self.offline_labels())

    def test_sign_out_tooltip_does_not_claim_personal_connections_are_always_unaffected(self):
        desc = self.glue.ANGELO_OT_team_sign_out.bl_description
        self.assertNotIn("not affected", desc.lower())
        self.assertNotIn("unaffected", desc.lower())
        self.assertIn("requires a team sign-in", desc)

    def test_the_welcome_and_the_team_chat_never_decide_on_team_only(self):
        for name in ("chat_welcome.py", "team_chat.py", "providers_page_team.py", "team_offline.py",
                     "team_account_ui.py"):
            tree = ast.parse((ADDON / name).read_text())
            used = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                    and node.attr == "team_only" and not isinstance(node.ctx, ast.Store)]
            self.assertEqual(used, [], "%s: personal eligibility is connection_access.personal_allowed" % name)

    def test_a_renewed_key_replaces_the_mirrored_one(self):
        self.glue.pump(self.ui)
        self.account.key = "agk_" + "h" * 43
        self.assertTrue(self.glue.pump(self.ui))
        self.assertEqual(self.ui._memory_keys[self.ids()["claude_team"]], self.account.key)

    def test_sign_out_withdraws_keys_and_stops_idle_team_runtimes(self):
        self.glue.pump(self.ui)
        ids = self.ids()
        idle, busy, personal = Controller(ids["claude_team"]), Controller(ids["codex_team"], busy=True), Controller("personal")
        self.ui._controllers = {"idle": idle, "busy": busy, "personal": personal}
        self.account.state = AccountView(status="signed_out", version=2)
        self.account.key = ""
        self.assertTrue(self.glue.pump(self.ui))
        self.assertEqual(self.glue.records(), {})
        self.assertNotIn(ids["claude_team"], self.ui._memory_keys)
        self.assertEqual(self.ui._memory_keys, {"personal": "kept"})
        self.assertIsNone(idle.provider)
        self.assertEqual(idle.api_key, "")
        self.assertIsNotNone(busy.provider, "a running turn finishes; the gateway refuses the key once revoked")
        self.assertIsNotNone(personal.provider)
        self.assertEqual(set(self.invalidated), set(ids.values()))

    def test_an_organization_policy_turning_personal_connections_off_ends_what_runs_on_them(self):
        from angelo_agent import codex_runtime, managed_policy, runtime_bindings
        managed_policy.reset(managed_policy.Policy())
        self.addCleanup(managed_policy.reset)
        managed_policy.set_organization_source(lambda: self.account.state.org_policy)
        ended, retired = [], []
        self.ui.connections = lambda: SimpleNamespace(records={"personal": {"mode": "codex_api"}})
        with patch.object(runtime_bindings, "end_personal", lambda: ended.append(True) or 1), \
                patch.object(codex_runtime, "retire_connection", retired.append):
            self.glue.pump(self.ui)
            self.assertEqual((ended, retired), ([], []))   # Allowed: nothing ends.
            self.account.state = replace(self.account.state, org_policy={"allowPersonalConnections": False}, version=2)
            self.assertTrue(self.glue.pump(self.ui))
        self.assertEqual((ended, retired), ([True], ["personal"]))   # At once, as a removal: workers' and window's.

    def test_losing_the_seat_keeps_the_rows_but_withdraws_the_key(self):
        self.glue.pump(self.ui)
        ids = self.ids()
        self.account.state = AccountView(**{**self.account.state.__dict__, "seat": False, "version": 3})
        self.glue.pump(self.ui)
        self.assertEqual(self.ids(), ids)
        self.assertNotIn(ids["claude_team"], self.ui._memory_keys)
        record = self.glue.find(ids["claude_team"])
        self.assertIn("don't have a seat", self.glue.status(record))
        with self.assertRaisesRegex(ValueError, "don.t have a seat"):
            self.glue.binding(self.glue.find(ids["openai_images_team"]))

    def test_an_invalid_origin_disables_the_account_with_its_reason(self):
        ui = SimpleNamespace(connection_directory=lambda: tempfile.gettempdir())
        self.assertFalse(self.glue.start(ui, background=True, environ={"ANGELO_CONSOLE_URL": "http://console.test"}))
        self.assertIsNone(self.glue.account())
        self.assertIn("ANGELO_CONSOLE_URL", self.glue.reason({"mode": "claude_team"}))

    def test_background_mode_never_restores(self):
        with tempfile.TemporaryDirectory() as folder:
            ui = SimpleNamespace(connection_directory=lambda: folder)
            self.assertTrue(self.glue.start(ui, background=True, environ={}, platform="darwin"))
            self.assertEqual(self.glue.account().view().status, "signed_out")
            self.assertEqual(self.glue.account().view().stored, "session")


class UiIntegrationTests(unittest.TestCase):
    """ui.py routes team records through team_account_ui (compiled one definition at a time)."""

    TREE = ast.parse((ADDON / "ui.py").read_text())

    def definition(self, name, namespace):
        node = next(n for n in self.TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
        namespace = dict(namespace)
        exec(compile(ast.Module(body=[node], type_ignores=[]), "ui.py", "exec"), namespace)
        return namespace[name]

    def test_team_readiness_needs_the_glue_and_for_coding_a_mirrored_key(self):
        from angelo_agent.provider_registry import HTTP_MODES, is_coding, is_endpoint, is_team
        record = {"id": "t", "mode": "claude_team", "method": "TEAM"}
        glue = SimpleNamespace(ready=lambda r: True)
        namespace = {"is_team": is_team, "is_coding": is_coding, "is_endpoint": is_endpoint, "team_account_ui": glue,
                     "HTTP_MODES": HTTP_MODES,
                     "_memory_keys": {}}
        ready = self.definition("connection_ready", namespace)
        self.assertFalse(ready(record))
        namespace["_memory_keys"]["t"] = GRANT_KEY
        self.assertTrue(self.definition("connection_ready", namespace)(record))
        images = {"id": "i", "mode": "openai_images_team", "method": "TEAM"}
        self.assertTrue(self.definition("connection_ready", namespace)(images))

    def test_team_generation_uses_the_team_binding(self):
        from angelo_agent import connection_access
        record = {"id": "t", "mode": "tripo_team"}
        stored = SimpleNamespace(connections=lambda: SimpleNamespace(records={}))
        team = SimpleNamespace(find=lambda identity: record, binding=lambda r: ("team binding", r["id"]),
                               signed_in=lambda: True)
        with patch.object(connection_access, "_ui", lambda: stored), patch.object(connection_access, "_team", lambda: team):
            self.assertEqual(connection_access.generation_binding("t"), ("team binding", "t"))

    def test_the_preference_enum_never_receives_a_team_mode(self):
        from angelo_agent import connection_access
        prefs = SimpleNamespace(provider="codex_subscription")
        ui = SimpleNamespace(preferences=lambda: prefs, PROVIDERS=[("codex_subscription",), ("claude_api",)])
        with patch.object(connection_access, "_ui", lambda: ui):
            connection_access.remember_preferred_mode("claude_team")
            self.assertEqual(prefs.provider, "codex_subscription")
            connection_access.remember_preferred_mode("claude_api")
        self.assertEqual(prefs.provider, "claude_api")


class SignInChoiceTests(unittest.TestCase):
    """Every sign-in control makes the same choice of label for every way a sign-in ends (review N4, 11-27): the
    operator, AI Providers' short button, a control drawn untranslated and the + menu's row."""

    def test_every_sign_in_control_offers_the_same_account(self):
        from angelo_agent import chat_destinations
        from angelo_agent.team_view import ENDS, OTHER_ACCOUNT_ENDS
        with patch.dict(sys.modules, bpy_stub()):
            glue = fresh(self, "team_account_ui", "team_chat", "preferences_ui")
            for ended in ENDS:
                view = AccountView(status="signed_out", ended=ended)
                other = ended in OTHER_ACCOUNT_ENDS
                usual = lambda label: team_connections.SIGN_IN_OTHER if other else label  # noqa: E731
                with self.subTest(ended=ended), patch.object(glue, "account", lambda v=view: SimpleNamespace(
                        view=lambda: v)):
                    self.assertEqual(team_connections.sign_in_label(view), usual(team_connections.SIGN_IN_TEAM))
                    self.assertEqual(team_connections.sign_in_text(view), usual(team_connections.SIGN_IN_TEAM))
                    self.assertEqual(team_connections.sign_in_short(view), usual(team_connections.SIGN_IN_SHORT))
                    self.assertEqual(chat_destinations._team_sign_in_label(), usual(chat_destinations.TEAM_SIGN_IN))
        self.assertEqual(chat_destinations.TEAM_SIGN_IN, team_connections.SIGN_IN_TEAM)

    def test_a_team_without_a_name_is_called_by_the_features_translated_name(self):
        # Review N3, 11-27: a nameless organization was titled with an English literal, untranslated in every language.
        from angelo_agent import team_access
        from angelo_agent.display_text import Text, Verbatim
        from angelo_agent.team_view import parse_tokens
        # Tokens of the documented shape (16-4096 printable characters), so only the missing name is under test.
        tokens = parse_tokens({"access_token": "fixture-access-token", "refresh_token": "fixture-refresh-token",
                               "expires_in": 3600,
                               "org": {"id": "org-1"}, "user": {"id": "user-1"}})
        self.assertIsNotNone(tokens)
        self.assertEqual(tokens["org_name"], "")
        title = team_access.org_title("")
        self.assertIsInstance(title, Text)
        self.assertEqual(title.template, team_access.TEAM)
        self.assertIsInstance(team_access.org_title("Northwind Studio"), Verbatim)
        view = AccountView(status="signed_in", org_id="org-1", user_id="user-1", seat=True, providers=("anthropic",))
        line = team_access.ready_line(view)
        self.assertIsInstance(line.fields["org"], Text)   # Translated where shown, never "Signed in to ."


class HygieneTests(unittest.TestCase):
    def test_new_modules_are_small_licensed_and_the_core_is_bpy_free(self):
        for name in CORE + ("team_account_ui.py", "team_chat.py", "team_status_bar.py"):
            source = (ADDON / name).read_text()
            with self.subTest(module=name):
                self.assertLessEqual(len(source.splitlines()), 500)
                self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", source)
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", source)
                tree = ast.parse(source)
                imported = {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                            for alias in node.names} | {node.module for node in ast.walk(tree)
                                                        if isinstance(node, ast.ImportFrom) and node.module}
                self.assertFalse(imported & {"subprocess", "logging"})
                calls = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call)
                         and isinstance(node.func, ast.Name)}
                self.assertNotIn("print", calls, "tokens and codes must never reach a log or console")
                if name in CORE:
                    self.assertNotIn("bpy", imported, "Main-thread callers pass Blender data in")

    def test_the_sign_in_callback_is_the_only_network_listener_and_binds_loopback(self):
        listeners = []
        for path in sorted(ADDON.glob("*.py")):
            source = path.read_text()
            # external_cli.py listens on a Unix-domain socket only (its own test forbids AF_INET there).
            if "AF_INET" in source or "TCPServer" in source or "HTTPServer" in source:
                listeners.append(path.name)
        # The sign-in callback, the live web preview's page server (doc/angelo/web_export.rst), the Godot live
        # link's authenticated server (doc/angelo/godot_link.rst) and live face capture's receiver
        # (doc/angelo/face_expressions.rst, "Live"), and a Gemini subscription's tool server (doc/angelo/ai_providers.rst,
        # "Gemini subscription": loopback, a random path and a per-session bearer token).
        self.assertEqual(listeners, ["antigravity_mcp.py", "engine_link_server.py", "face_rig_stream.py",
                                     "team_signin.py", "web_preview_server.py"])
        # The one listener off loopback: a phone on the local network sends face-tracking packets, so it binds every
        # local address, but only UDP, only reading numbers (never code), and only while the person's Go Live (a
        # guarded grant, face_rig_live.start) holds it open; closing the card, a new file or Stop closes it.
        source = (ADDON / "face_rig_stream.py").read_text()
        self.assertIn("SOCK_DGRAM", source)
        self.assertNotIn("SOCK_STREAM", source)
        for forbidden in ("eval(", "exec(", "pickle", "marshal", "subprocess", "import_module"):
            self.assertNotIn(forbidden, source)
        self.assertIn("start = grant_guard.entry(start)", (ADDON / "face_rig_live.py").read_text())
        source = (ADDON / "team_signin.py").read_text()
        self.assertIn('super().__init__(("127.0.0.1", 0), _Handler)', source)
        self.assertNotIn("0.0.0.0", source)
        self.assertNotIn('"localhost"', source)
        source = (ADDON / "web_preview_server.py").read_text()
        self.assertIn('super().__init__(("127.0.0.1", 0), _Handler)', source)
        self.assertNotIn("0.0.0.0", source)
        source = (ADDON / "engine_link_server.py").read_text()
        self.assertIn('self._listener.bind(("127.0.0.1", 0))', source)
        self.assertNotIn("0.0.0.0", source)
        source = (ADDON / "antigravity_mcp.py").read_text()
        self.assertIn('httpd = _Server(("127.0.0.1", 0), _handler(self))', source)
        self.assertNotIn("0.0.0.0", source)

    def test_no_team_connection_can_be_created_through_the_store(self):
        source = (ADDON / "connections.py").read_text()
        self.assertIn('if method == TEAM:\n            raise ValueError', source)
        # A stored TEAM record is skipped on read, wherever the parsing lives (connections._parsed since 1.0.6).
        self.assertRegex(source, r'if record\["method"\] == TEAM:\n\s+continue')



class AgentOrganizationLabel(unittest.TestCase):
    def test_an_agent_result_names_an_unnamed_organization_as_before(self):
        """Review of 6a60e573f12, SHOULD 1: a token response with org.id and no org.name left team-library tool results
        with "organization": "" (2.2.0 and R2 said "Angelo team"). ``org_name`` stays "" so the interface can say it in
        the person's language; agent-facing results fall back to the English label, as before."""
        from angelo_agent import team_view
        self.assertEqual(team_view.AGENT_ORG_FALLBACK, "Angelo team")
        source = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/team_library_host.py").read_text(
            encoding="utf-8")
        self.assertEqual(source.count('"organization": client.org_name or AGENT_ORG_FALLBACK'), 2,
                         "library search and IP listing both")
        self.assertNotIn('"organization": client.org_name,', source)

    def test_a_team_connection_of_an_unnamed_organization_still_says_team(self):
        """Review of 5c2faa9c03e (SHOULD): the team's connection names (AI Enhance and model choices, beside personal
        ones) kept 2.2.0's "Claude · Angelo team" for an organization the console sent no name for."""
        from angelo_agent import team_connections
        from angelo_agent.provider_registry import SPECS
        for org_name, expected in (("", "Angelo team"), ("Studio Nine", "Studio Nine")):
            with self.subTest(org_name=org_name):
                view = SimpleNamespace(signed_in=True, providers=None, org_id="org-1", user_id="u-1", org_name=org_name)
                view.providers = {SPECS[mode]["team_provider"] for mode in team_connections.TEAM_MODES_IN_ORDER}
                names = [record["name"] for record in team_connections.records(view, "https://console.example").values()]
                self.assertTrue(names)
                self.assertTrue(all(name.endswith(" · " + expected) for name in names), names)

if __name__ == "__main__":
    unittest.main()
