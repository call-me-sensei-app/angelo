# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription refuses whenever this computer has a machine policy source at all (coordinator ruling,
2026-12-01; doc/angelo/ai_providers.rst, "Gemini subscription", Individuals only): an entry at the machine policy
path judged by ``lstat`` (an empty file, a link, a link pointing nowhere, a folder that can't be searched), or the
Windows policy key existing or refusing to open. Nothing starts Angelo, the CLI or Windows."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import gemini_subscription as gemini  # noqa: E402
from angelo_agent import managed_policy, policy_cache  # noqa: E402
from test_native_gemini_policy_reads import Registry, eligible_otherwise  # noqa: E402
from antigravity_fixtures import Accounts  # noqa: E402


class MachinePolicyPresence(unittest.TestCase):
    """Coordinator ruling (2026-12-01): a machine policy source that is present at all refuses Gemini, whatever it
    holds, judged by ``lstat`` (never following a link or reading the file) or by the Windows key existing."""

    def setUp(self):
        import tempfile
        self.addCleanup(policy_cache.reset)
        self.folder = tempfile.mkdtemp(prefix="angelo presence ")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.machine = os.path.join(self.folder, "policy.json")
        for item in eligible_otherwise() + (patch.object(sys, "platform", "linux"),
                                            patch.object(managed_policy, "LINUX_FILE", self.machine),
                                            patch.dict(os.environ, {"ANGELO_POLICY_FILE": ""})):
            item.start()
            self.addCleanup(item.stop)

    def link(self, target):
        """A real link where this account may make one, else the same entry as ``lstat`` sees it (never a skip)."""
        try:
            os.symlink(target, self.machine)
            return None
        except (OSError, NotImplementedError):
            real = os.lstat
            info = real(self.folder)

            def lstat(path, *args, **kwargs):
                return info if str(path) == self.machine else real(path, *args, **kwargs)
            simulated = patch("os.lstat", lstat)
            simulated.start()
            self.addCleanup(simulated.stop)
            return simulated

    def assert_refused(self):
        def no_open(path, *args, **kwargs):   # The presence check reads nothing.
            raise AssertionError("opened %s" % path)
        read = AssertionError("read the policy before refusing")
        with patch.object(managed_policy, "reload_checked", side_effect=read), \
                patch.object(managed_policy, "machine_checked", side_effect=read), \
                patch.object(gemini, "_checked_read", side_effect=read):   # Refused before any policy read.
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)
            self.assertEqual(gemini.eligibility(), gemini.MACHINE_POLICY)
            self.assertEqual(gemini.eligibility(policy=managed_policy.Policy()), gemini.MACHINE_POLICY)   # Passed.
        with patch("builtins.open", no_open):
            self.assertTrue(gemini.machine_policy_present())

    def test_no_machine_policy_is_no_refusal(self):
        self.assertFalse(gemini.machine_policy_present())
        self.assertIsNone(gemini.eligibility(fresh_policy=True))

    def test_an_empty_policy_file_refuses(self):
        Path(self.machine).write_text("{}")
        self.assert_refused()

    def test_a_link_to_a_policy_refuses(self):
        target = os.path.join(self.folder, "real.json")
        Path(target).write_text("{}")
        self.link(target)
        self.assert_refused()

    def test_a_link_pointing_nowhere_refuses(self):
        self.link(os.path.join(self.folder, "gone.json"))
        self.assert_refused()

    def test_a_folder_that_cannot_be_searched_refuses(self):
        def lstat(path, *args, **kwargs):
            raise PermissionError(13, "search denied")
        with patch("os.lstat", lstat):
            self.assertTrue(gemini.machine_policy_present())

    def test_the_persons_own_file_is_not_a_machine_source(self):
        personal = os.path.join(self.folder, "mine.json")
        Path(personal).write_text("{}")
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": personal}):
            self.assertFalse(gemini.machine_policy_present())
            self.assertIsNone(gemini.eligibility(fresh_policy=True))

    def test_the_windows_key(self):
        class Hives(Registry):
            def __init__(self, machine=None, user=None):
                super().__init__()
                self.answers = {self.HKEY_LOCAL_MACHINE: machine, self.HKEY_CURRENT_USER: user}

            def OpenKey(self, hive, path, *_args):   # noqa: N802
                answer = self.answers[hive]
                if answer is None:
                    raise FileNotFoundError(2, "missing")
                if isinstance(answer, BaseException):
                    raise answer
                return "key"
        cases = ((Hives(), False), (Hives(machine=True), True), (Hives(user=True), True),
                 (Hives(machine=PermissionError(5, "denied")), True), (Hives(user=OSError(5, "denied")), True))
        for registry, present in cases:
            self.assertEqual(gemini.machine_policy_present("win32", registry), present, registry.answers)
        with patch.object(sys, "platform", "win32"), patch.dict(sys.modules, {"winreg": Hives(machine=True)}):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)
        with patch.object(sys, "platform", "win32"), patch.dict(sys.modules, {"winreg": None}):
            self.assertTrue(gemini.machine_policy_present())   # A registry that can't be read can't tell.

    def test_a_source_installed_while_the_policy_is_read_refuses(self):
        real_load = managed_policy.load

        def load(**kwargs):   # An administrator deploys the policy (even {}) while the read runs.
            Path(self.machine).write_text("{}")
            return real_load(**kwargs)
        with patch.object(managed_policy, "load", load):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)

    def test_a_mac_account_whose_name_cant_be_looked_up_refuses(self):
        # The macOS branch on every host (Windows has neither pwd nor os.getuid): both are stubbed.
        import types

        def lookup(error=None, name="tester"):
            def getpwuid(_uid):
                if error is not None:
                    raise error
                return types.SimpleNamespace(pw_name=name)
            return patch.dict(sys.modules, {"pwd": types.SimpleNamespace(getpwuid=getpwuid)})
        uid = patch.object(os, "getuid", lambda: 501, create=True)
        uid.start()
        self.addCleanup(uid.stop)
        for refused in (lookup(KeyError("no directory record")), lookup(OSError(5, "directory down")),
                        lookup(name=""), lookup(name="a/b"), lookup(name=".."),
                        patch.dict(sys.modules, {"pwd": None})):
            with refused:
                self.assertTrue(gemini.machine_policy_present("darwin"))
        with patch.object(managed_policy, "MAC_DIRECTORY", self.folder), lookup():
            self.assertFalse(gemini.machine_policy_present("darwin"))   # Looked up, nothing there.
            os.makedirs(os.path.join(self.folder, "tester"))
            Path(os.path.join(self.folder, "tester", managed_policy.DOMAIN + ".plist")).write_bytes(b"")
            self.assertTrue(gemini.machine_policy_present("darwin"))   # The per-user plist alone.

    def test_connect_sign_in_and_the_prompt_say_the_real_reason(self):
        import host_file_modules
        import importlib
        import types
        from angelo_agent import antigravity_signin, antigravity_turns
        bpy = types.ModuleType("bpy")   # The host has no Blender: just what quick_connect's module level needs.
        bpy.props = types.SimpleNamespace(IntProperty=lambda **_k: None, StringProperty=lambda **_k: None)
        bpy.types = types.SimpleNamespace(Operator=object)
        kept = host_file_modules.kept_whole("quick_connect", report=lambda line: None)
        kept.__enter__()   # Imported here: every module it touched is put back as before, afterwards.
        self.addCleanup(kept.__exit__, None, None, None)
        with patch.dict(sys.modules, {"bpy": bpy, "bpy.props": bpy.props, "bpy.types": bpy.types}):
            quick_connect = importlib.import_module("angelo_agent.quick_connect")
        Path(self.machine).write_text("{}")
        self.assertEqual(quick_connect._unavailable(gemini.MODE, None), gemini.MACHINE_POLICY)
        with self.assertRaises(Exception) as raised:
            antigravity_signin._require_eligible()
        self.assertEqual(str(raised.exception), gemini.MACHINE_POLICY)
        self.assertEqual(str(antigravity_signin._stopped("any-connection")), gemini.MACHINE_POLICY)   # A sign-in the poll ended.
        os.unlink(self.machine)
        self.assertEqual(str(antigravity_signin._stopped("any-connection")), gemini.SIGN_IN_FAILED)   # Nothing else: a retry.

    def test_a_source_the_read_meets_refuses_even_when_both_probes_miss_it(self):
        # r20: the probes before and after see nothing; one of the loads meets a machine source (an empty key,
        # a machine file) all the same.
        real_load = managed_policy.load
        calls = []

        def load(**kwargs):
            calls.append(1)
            if len(calls) == 2:
                Path(self.machine).write_text("{}")
                try:
                    return real_load(**kwargs)
                finally:
                    os.unlink(self.machine)
            return real_load(**kwargs)
        with patch.object(managed_policy, "load", load):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)
            self.assertEqual(gemini.eligibility(), gemini.MACHINE_POLICY)   # Kept with the snapshot.
        empty_key = Registry()   # Opens (HKLM), holds nothing: the reader keeps no source, the read still saw it.
        empty_key.refuse, empty_key.refusing = FileNotFoundError(2, "missing"), True

        def windows_load(**kwargs):
            empty_key.refusing = False
            try:
                return real_load(**kwargs)
            finally:
                empty_key.refusing = True
        with patch.object(sys, "platform", "win32"), patch.dict(sys.modules, {"winreg": empty_key}), \
                patch.object(managed_policy, "load", windows_load):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)

    def test_a_mac_account_lookup_that_fails_during_the_read_refuses(self):
        # r21: present-checks pass (stubbed), then the lookup fails inside the read itself.
        calls = []

        def lookup():
            calls.append(1)
            return None   # The account can't be looked up now.
        with patch.object(gemini, "machine_policy_present", return_value=False), \
                patch.object(gemini, "_mac_user", lookup), patch.object(sys, "platform", "darwin"):
            self.assertEqual(gemini._checked_read()[1], gemini.MACHINE_POLICY)
        self.assertEqual(calls, [1])   # One lookup for the whole read.

    def test_the_mac_reader_reads_with_the_reads_own_lookup(self):
        # r22: managed_policy's own lookup failing inside a load must not skip the per-user plist.
        os.makedirs(os.path.join(self.folder, "tester"))
        Path(os.path.join(self.folder, "tester", managed_policy.DOMAIN + ".plist")).write_bytes(
            b'<?xml version="1.0"?><plist version="1.0"><dict/></plist>')
        with patch.object(gemini, "_mac_user", return_value="tester"), patch.object(sys, "platform", "darwin"), \
                patch.object(managed_policy, "MAC_DIRECTORY", self.folder), \
                patch.object(managed_policy, "_user_name", side_effect=KeyError("no directory record")):
            self.assertEqual(gemini._checked_read()[1], gemini.MACHINE_POLICY)

    def test_a_failed_lookup_refuses_gemini_but_never_relaxes_the_policy_others_read(self):
        # r23: Gemini's own lookup fails; the ordinary load still looks the account up itself and reads its plist.
        import plistlib
        os.makedirs(os.path.join(self.folder, "tester"))
        Path(os.path.join(self.folder, "tester", managed_policy.DOMAIN + ".plist")).write_bytes(
            plistlib.dumps({"AllowLocalCLIAccess": False}))
        lookups = ["tester", "tester", ""]   # r24: the fallback lookup flickers between loads: resolved once per read.
        with patch.object(gemini, "_mac_user", return_value=None), patch.object(sys, "platform", "darwin"), \
                patch.object(managed_policy, "MAC_DIRECTORY", self.folder), \
                patch.object(managed_policy, "_user_name", side_effect=lambda: lookups.pop(0) if lookups else ""):
            policy, verdict = gemini._checked_read()
        self.assertEqual(verdict, gemini.MACHINE_POLICY)
        self.assertFalse(policy.allow_local_cli_access)   # The per-user plist reached every other feature.
        self.assertEqual(lookups, ["tester", ""])          # One fallback lookup for the whole read.

    def test_every_plist_the_mac_reader_reads_is_a_machine_source(self):
        # r21: whatever account the reader itself found (a different one than any list made before), its reads count.
        plist = os.path.join(self.folder, "anything.plist")
        Path(plist).write_bytes(b'<?xml version="1.0"?><plist version="1.0"><dict/></plist>')
        with patch.object(gemini, "_mac_user", return_value="tester"), patch.object(sys, "platform", "darwin"), \
                patch.object(managed_policy, "mac_sources",
                             lambda read=None, user=None: [(plist, value) for value in [read(plist)] if value]):
            self.assertEqual(gemini._checked_read()[1], gemini.MACHINE_POLICY)

    def test_the_refusal_is_translated_and_whole(self):
        self.assertIn(gemini.MACHINE_POLICY, gemini.MESSAGES)
        self.assertEqual(gemini.own_refusal(gemini.MACHINE_POLICY), gemini.MACHINE_POLICY)
        self.assertIn("An organization policy is installed on this computer", gemini.MACHINE_POLICY)



class FinalGate(Accounts):
    """The prompt's own last check, inside its admission lock: a machine policy installed after every earlier check
    stops it there with its reason, the message goes back unsent, and nothing reaches Antigravity (r20 SHOULD)."""

    def test_the_last_check_at_the_queue_refuses_with_the_reason(self):
        import tempfile
        from angelo_agent import antigravity_home as homes
        from angelo_agent.antigravity_provider import AntigravityProvider
        from angelo_agent.claude_transport import ClaudeRequest
        from antigravity_fixtures import Context
        folder = tempfile.mkdtemp(prefix="angelo gate ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        machine = os.path.join(folder, "policy.json")
        for item in (patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", machine)):
            item.start()
            self.addCleanup(item.stop)
        self.sign_in()
        self.launcher.agents.clear()
        context = Context(self.directory, self.identity)
        provider = AntigravityProvider(context, context.settings)
        self.addCleanup(provider.close)
        session, owner = provider.connect(), ClaudeRequest(context)
        agent = [a for a in self.launcher.agents if a.home == str(homes.home(self.directory, self.identity))][-1]
        prompts = []
        agent.turn = lambda agent, session_id, params, reply: (prompts.append(params),
                                                               reply({"stopReason": "end_turn"}))
        real_fence = homes.fence

        def fence(state_dir, connection_id):   # The administrator deploys it just as the prompt reaches the queue.
            Path(machine).write_text("{}")
            return real_fence(state_dir, connection_id)
        with patch.object(homes, "fence", fence), self.assertRaises(Exception) as raised:
            provider._turn(session, "Go", owner=owner)
        self.assertEqual(str(raised.exception), gemini.MACHINE_POLICY)
        self.assertTrue(getattr(raised.exception, "message_not_sent", False))
        self.assertEqual(prompts, [])


class HostIsolation(unittest.TestCase):
    """VM CI c4d1d91d87c: the Windows CI VM's own registry held an Angelo policy key (another test's leftover), and every
    test that reached eligibility read it. ``isolate_policy_sources`` makes the host's sources absent for a module,
    while a test's own stand-in still applies."""

    def test_the_hosts_registry_key_is_hidden_and_a_tests_own_still_applies(self):
        import types
        from antigravity_fixtures import isolate_policy_sources
        from angelo_agent import policy_windows
        host = Registry(values={"AllowPersonalConnections": 0})   # The "host": a policy key with a value in it.
        native = types.ModuleType("winreg")   # The host's winreg is a module object; tests' stand-ins are not.
        for name in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER", "KEY_READ", "KEY_WOW64_64KEY", "REG_SZ",
                     "REG_EXPAND_SZ", "REG_DWORD", "REG_MULTI_SZ", "OpenKey", "EnumValue", "CloseKey"):
            setattr(native, name, getattr(host, name))
        had = sys.modules.get("winreg", None)
        self.addCleanup(lambda: sys.modules.__setitem__("winreg", had) if had is not None else
                        sys.modules.pop("winreg", None))
        module = globals()
        module["_restore_policy_sources"]()   # This module's own isolation, lifted to see the host unisolated...
        self.addCleanup(lambda: module.__setitem__("_restore_policy_sources", isolate_policy_sources()))   # ...again.
        sys.modules.pop("winreg", None)   # Not imported yet when the module sets up.
        undo = isolate_policy_sources()
        try:
            sys.modules["winreg"] = native   # The host's native winreg, first imported after setup.
            self.assertFalse(gemini.machine_policy_present("win32"))   # Hidden: presence...
            self.assertEqual(managed_policy.windows_sources(), [])     # ...and the values, through either loader.
            self.assertEqual(managed_policy.load("win32", {}), managed_policy.Policy())
            own = Registry(values={"AllowPersonalConnections": 0})   # A test's own stand-in still counts.
            with patch.dict(sys.modules, {"winreg": own}):
                self.assertTrue(gemini.machine_policy_present("win32"))
                self.assertEqual(len(managed_policy.windows_sources()), 1)
            with patch.dict(sys.modules, {"winreg": None}):
                self.assertTrue(gemini.machine_policy_present("win32"))   # "No winreg": can't tell.
        finally:
            undo()
        self.assertTrue(gemini.machine_policy_present("win32"))   # Undone: the host's own key and value again.
        self.assertFalse(managed_policy.load("win32", {}).allow_personal_connections)

    def test_every_spelling_of_the_persons_own_policy_file_variable_is_cleared_and_restored(self):
        from antigravity_fixtures import isolate_policy_sources
        from angelo_agent import product_env
        names = product_env.names(managed_policy.TEST_FILE_VARIABLE)
        seeded = {name: "/somewhere/policy-%d.json" % index for index, name in enumerate(names)}   # Distinct values.
        self.assertGreater(len(seeded), 1, names)
        with patch.dict(os.environ, seeded):
            undo = isolate_policy_sources()
            try:
                self.assertEqual({name: os.environ.get(name) for name in names}, dict.fromkeys(names))
                self.assertEqual(product_env.lookup(managed_policy.TEST_FILE_VARIABLE), (None, None))
            finally:
                undo()
            self.assertEqual({name: os.environ.get(name) for name in names}, seeded)   # Each back, exactly.

    def test_the_hosts_account_lookup_is_fixed_and_a_tests_own_still_applies(self):
        """r28: on a host whose directory service can't name the account, the per-user plist path can't be told and
        every eligibility check reads a machine policy. Under isolation the host's own ``pwd`` answers a fixed name; a
        test's own stand-in (or no ``pwd`` at all) still decides, so the lookup-failure tests keep their meaning."""
        import types
        from antigravity_fixtures import HOST_TEST_ACCOUNT, isolate_policy_sources

        def refuse(_uid):
            raise KeyError("no directory record for this uid")
        native = types.ModuleType("pwd")   # The "host's" own pwd, whose lookup fails.
        native.getpwuid = refuse
        module = globals()
        module["_restore_policy_sources"]()   # This module's own isolation lifted, to set up over the "host"...
        self.addCleanup(lambda: module.__setitem__("_restore_policy_sources", isolate_policy_sources()))   # ...again.
        with patch.dict(sys.modules, {"pwd": native}), patch.object(os, "getuid", lambda: 501, create=True), \
                patch.object(sys, "platform", "darwin"):
            self.assertIsNone(gemini._mac_user())   # Unisolated: the host can't name the account...
            self.assertTrue(gemini.machine_policy_present())   # ...so a machine policy can't be ruled out.
            undo = isolate_policy_sources()
            try:
                self.assertEqual(gemini._mac_user(), HOST_TEST_ACCOUNT)
                self.assertEqual(managed_policy._user_name(), HOST_TEST_ACCOUNT)
                self.assertFalse(gemini.machine_policy_present())
                self.assertEqual(gemini._checked_read(), (managed_policy.Policy(), False))
                stand_in = types.SimpleNamespace(getpwuid=refuse)   # A test's own failing lookup still fails...
                with patch.dict(sys.modules, {"pwd": stand_in}):
                    self.assertIsNone(gemini._mac_user())
                    self.assertEqual(managed_policy._user_name(), "")   # The shared loader's lookup too.
                    self.assertTrue(gemini.machine_policy_present())
                with patch.dict(sys.modules, {"pwd": None}):   # ...and so does a test's "no pwd here".
                    self.assertIsNone(gemini._mac_user())
                    self.assertEqual(managed_policy._user_name(), "")
            finally:
                undo()
            self.assertIsNone(gemini._mac_user())   # Undone: the host's own lookup again.


class SignInEndedByThePoll(Accounts):
    """r21: a machine policy deployed while the sign-in runs; the real eligibility poll
    (``antigravity_provider.end_ineligible``) ends the sign-in's process, during ``authenticate`` or during the
    ``session/new`` after it. The Connect card gets the poll's reason, and no sign-in mark is left."""

    def setUp(self):
        import tempfile
        super().setUp()
        folder = tempfile.mkdtemp(prefix="angelo poll ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        self.machine = os.path.join(folder, "policy.json")
        for item in (patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", self.machine)):
            item.start()
            self.addCleanup(item.stop)

    def poll_in(self, method, nth=1):
        """Deploy the policy at the ``nth`` call of ``method`` and run the real poll, leaving that request unanswered:
        the poll must end the process (bounded), and the page gets the translated reason, with no mark left."""
        import threading
        import host_waits
        from angelo_agent import antigravity_provider, antigravity_signin, authentication
        from fake_acp_agent import FakeAgent
        real, calls, polled = getattr(FakeAgent, method), [], []

        def hook(agent, identity, params):
            calls.append(method)
            if len(calls) != nth:
                return real(agent, identity, params)
            Path(self.machine).write_text("{}")   # Deployed now; the poll runs and ends the process, unanswered.
            antigravity_provider._policy_read[0] = 0.0
            worker = threading.Thread(target=lambda: polled.append(antigravity_provider.end_ineligible()), daemon=True)
            worker.start()
        answers = []   # The exchange runs off the main thread, as the app's sign-in page does: its state folder known.
        with patch.object(FakeAgent, method, hook), patch.object(gemini, "_state_directory", self.directory):
            exchange = threading.Thread(target=lambda: answers.append(
                authentication.gemini_exchange(self.settings, self.directory, True)), daemon=True)
            exchange.start()
            exchange.join(host_waits.CAP_S)   # Bounded: a poll that ends nothing fails here, never in 600 s.
            if exchange.is_alive():
                for agent in list(self.launcher.agents):
                    agent.terminate()
                exchange.join(host_waits.CAP_S)
                self.fail("the poll did not end the sign-in's process")
        text, logged_in = answers[0]
        host_waits.until(lambda: polled, what="the poll")
        self.assertGreaterEqual(polled[0], 1)   # The poll itself ended the sign-in's process (the join above is bounded
        #                                        by host_waits.CAP_S, far below the sign-in's own 600 s timeout).
        self.assertEqual((getattr(text, "template", None), logged_in), (gemini.MACHINE_POLICY, False))
        self.assertFalse(antigravity_signin.signed_in_here(self.directory, self.identity))
        self.assertNotIn(self.identity, antigravity_signin._ended)   # Cleared with the attempt.

    def test_the_reason_of_the_check_that_ended_it_is_kept(self):
        # r21 NIT: the poll ends the attempt for a policy that is gone again by the time the attempt reports.
        from angelo_agent import antigravity_signin
        token = object()
        with antigravity_signin._lock:
            antigravity_signin._attempts[self.identity] = (self.directory, None, token)
        self.addCleanup(antigravity_signin._ended.pop, self.identity, None)
        self.addCleanup(setattr, antigravity_signin._attempt, "token", None)
        antigravity_signin.end_all(gemini.MACHINE_POLICY)
        self.assertFalse(os.path.exists(self.machine))   # Nothing installed now.
        antigravity_signin._attempt.token = object()   # r23: a stale worker of another attempt takes nothing...
        self.assertEqual(str(antigravity_signin._stopped(self.identity)), gemini.SIGN_IN_FAILED)
        antigravity_signin._attempt.token = token      # ...the attempt it ended gets its reason, once.
        self.assertEqual(str(antigravity_signin._stopped(self.identity)), gemini.MACHINE_POLICY)
        self.assertEqual(str(antigravity_signin._stopped(self.identity)), gemini.SIGN_IN_FAILED)

    def test_a_poll_in_the_cleanup_gap_leaves_nothing_behind(self):
        # r24/r25 NIT: a registered attempt fails; the poll runs right after the attempt took its reason and before
        # it unregistered (the old gap). Neither its reason nor its registration may survive.
        from angelo_agent import antigravity_signin
        real_take, takes = antigravity_signin._take_ended, []

        def take_then_poll(connection_id):   # The poll lands after a second take: the old cleanup's own take.
            answer = real_take(connection_id)
            takes.append(answer)
            if len(takes) == 2:
                antigravity_signin.end_all(gemini.MACHINE_POLICY)
            return answer

        def failing(*_args):
            raise RuntimeError("the attempt failed after registering")
        with patch.object(antigravity_signin, "_sign_in", failing), \
                patch.object(antigravity_signin, "_take_ended", take_then_poll), self.assertRaises(RuntimeError):
            self.sign_in()
        self.assertNotIn(self.identity, antigravity_signin._ended)
        self.assertNotIn(self.identity, antigravity_signin._attempts)

    def test_during_authenticate(self):
        self.poll_in("_on_authenticate")

    def test_during_the_session_after_it(self):
        self.poll_in("_on_session_new", nth=2)   # 1: the check before the browser; 2: the signed-in session.

    def test_during_the_isolation_probe_after_it(self):
        self.poll_in("_on_session_new", nth=3)   # 3: the fresh home's own probe after the sign-in.

    def test_a_sign_in_the_cli_answers_with_an_error_says_it_did_not_finish(self):
        # Live proof 2026-12-01 23:13: agy 1.5.21 answered `authenticate` with an error when nobody finished the
        # browser sign-in; the page said the CLI "answered in a way Angelo doesn't support". It didn't finish.
        from angelo_agent import authentication
        from fake_acp_agent import FakeAgent
        for kind, code, message in (("timed out", -32603, "login timed out"),
                                    ("cancelled", -32800, "Request cancelled"),
                                    ("browser closed", -32603, "the browser was closed before the login finished"),
                                    ("declined consent", -32000, "access_denied"),
                                    ("any other answer", -32602, "Invalid params")):
            with self.subTest(kind), patch.object(FakeAgent, "_on_authenticate",
                                                  lambda agent, identity, params, c=code, m=message:
                                                  agent._error(identity, c, m)):
                text, logged_in = authentication.gemini_exchange(self.settings, self.directory, True)
                self.assertEqual((getattr(text, "template", None), logged_in), (gemini.SIGN_IN_FAILED, False))

    def test_a_protocol_answer_keeps_its_diagnostic(self):
        # r22: eligibility unchanged; the signed-in session/new answers an ACP error: "update Antigravity", not retry.
        from angelo_agent import authentication
        from fake_acp_agent import FakeAgent
        real = FakeAgent._on_session_new

        def hook(agent, identity, params):
            if agent.credentials.signed_in(agent.home):
                return agent._error(identity, -32602, "Invalid params")
            return real(agent, identity, params)
        with patch.object(FakeAgent, "_on_session_new", hook):
            text, logged_in = authentication.gemini_exchange(self.settings, self.directory, True)
        self.assertEqual((getattr(text, "template", None), logged_in), (gemini.PROTOCOL, False))


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
