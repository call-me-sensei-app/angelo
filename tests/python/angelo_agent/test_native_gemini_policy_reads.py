# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Gemini subscription refuses while this computer's policy is present but unreadable (doc/angelo/ai_providers.rst,
"Gemini subscription"), whatever the source and however reads overlap (r9):

- a Windows policy key that opens before and after a read but refuses during it, or stops partway through its
  listing, is unreadable; a missing key and the listing's normal end are not;
- two reads that overlap while access changes publish snapshot and verdict together, in read order
  (``policy_cache``): an older read finishing last changes neither, so a cached check never pairs one read's
  snapshot with another's verdict.

Nothing starts Angelo, the CLI or Windows: the registry is a fake ``winreg``."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import io
import os
import sys
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits  # noqa: E402
from angelo_agent import gemini_subscription as gemini  # noqa: E402
from angelo_agent import managed_policy, policy_cache, policy_windows, remote_features  # noqa: E402
from angelo_agent.team_view import AccountView  # noqa: E402


class Registry:
    """A fake ``winreg`` holding one policy key per hive. ``refuse`` (an OSError) is raised by opening the key while
    ``refusing`` is set; ``stop`` is raised by the listing at value ``stop_at``; the listing's end raises
    ERROR_NO_MORE_ITEMS as Windows does."""
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER, KEY_READ, KEY_WOW64_64KEY = 1, 2, 1, 0
    REG_SZ, REG_EXPAND_SZ, REG_DWORD, REG_MULTI_SZ = 1, 2, 4, 7

    def __init__(self, values=None, refuse=None, stop=None, stop_at=0):
        self.values, self.refuse, self.stop, self.stop_at = values or {}, refuse, stop, stop_at
        self.refusing = False

    def OpenKey(self, hive, path, *_args):   # noqa: N802 - winreg's name.
        if path == managed_policy.WINDOWS_KEY and hive == self.HKEY_LOCAL_MACHINE:   # The machine's level only.
            if self.refusing and self.refuse is not None:
                raise self.refuse
            return "policy"
        raise FileNotFoundError(2, "missing")

    def EnumValue(self, key, index):   # noqa: N802
        if self.stop is not None and index == self.stop_at:
            raise self.stop
        items = sorted(self.values.items())
        if index >= len(items):
            error = OSError("No more data is available")
            error.winerror = policy_windows.NO_MORE_ITEMS
            raise error
        name, value = items[index]
        return name, value, self.REG_DWORD

    def CloseKey(self, key):   # noqa: N802
        pass


def eligible_otherwise():
    """Everything but the machine policy allows the connection: feed on, no team account."""
    return (patch.object(remote_features, "enabled", return_value=True),
            patch.object(gemini, "_live_team", return_value=AccountView()))


def mac_account(name="tester"):
    """The macOS account lookup on every host (Windows has neither ``pwd`` nor ``os.getuid``): stubbed."""
    import types
    fake = types.SimpleNamespace(getpwuid=lambda _uid: types.SimpleNamespace(pw_name=name))
    return (patch.dict(sys.modules, {"pwd": fake}), patch.object(os, "getuid", lambda: 501, create=True))


class WindowsPolicyReads(unittest.TestCase):
    """The checked read underneath the presence gate (``machine_policy_present``, which refuses first whenever the key
    exists: test_native_gemini_machine_policy): these cases pin what the read itself decides."""

    def setUp(self):
        self.addCleanup(policy_cache.reset)
        for item in eligible_otherwise() + (patch.object(sys, "platform", "win32"),
                                            patch.object(gemini, "machine_policy_present", return_value=False),
                                            patch.dict(os.environ, {"ANGELO_POLICY_FILE": ""})):
            item.start()
            self.addCleanup(item.stop)

    def run_with(self, registry, during_only=True):
        """Fresh and then cached eligibility with ``registry`` as ``winreg``; ``during_only``: it refuses only inside
        the read's own ``load``, opening cleanly before and after (r9 MUST 2)."""
        real_load = managed_policy.load

        def load(**kwargs):
            registry.refusing = True
            try:
                return real_load(**kwargs)
            finally:
                registry.refusing = not during_only
        with patch.dict(sys.modules, {"winreg": registry}), patch.object(managed_policy, "load", load):
            return gemini.eligibility(fresh_policy=True), gemini.eligibility()

    # Since the third ruling every registry source is a machine source: a key that opens (empty or not), refuses to
    # open or stops listing makes the read itself refuse with MACHINE_POLICY, even with the presence probe missing it.
    def test_a_key_that_refuses_only_during_the_read_refuses(self):
        for error in (PermissionError(13, "access denied"), OSError(5, "access denied")):
            self.assertEqual(self.run_with(Registry(refuse=error)), (gemini.MACHINE_POLICY,) * 2, error)

    def test_a_listing_that_fails_partway_refuses(self):
        registry = Registry(values={"Unrelated": 1, "Unrelated2": 1}, stop=OSError(5, "access denied"), stop_at=1)
        self.assertEqual(self.run_with(registry, during_only=False), (gemini.MACHINE_POLICY,) * 2)

    def test_a_key_missing_throughout_is_no_refusal_and_any_key_that_opens_is_one(self):
        missing = Registry(refuse=FileNotFoundError(2, "missing"))
        missing.refusing = True
        self.assertEqual(self.run_with(missing, during_only=False), (None, None))
        for registry in (Registry(), Registry(values={"Unrelated": 1}), Registry(values={"AllowPersonalConnections": 0}),
                         Registry(values={"Unrelated%03d" % index: 1 for index in range(257)})):
            self.assertEqual(self.run_with(registry), (gemini.MACHINE_POLICY,) * 2, registry.values)

    def test_the_reader_reports_nothing_to_a_caller_that_does_not_ask(self):
        registry = Registry(refuse=PermissionError(13, "denied"))
        registry.refusing = True
        self.assertEqual(policy_windows.sources(managed_policy.WINDOWS_KEY, registry), [])
        failed = []
        policy_windows.sources(managed_policy.WINDOWS_KEY, registry, failed.append)
        self.assertEqual(failed, ["HKEY_LOCAL_MACHINE"])


class FailedProbe(unittest.TestCase):
    def setUp(self):
        self.addCleanup(policy_cache.reset)
        for item in eligible_otherwise():
            item.start()
            self.addCleanup(item.stop)

    def test_a_probe_failing_after_a_finished_load_keeps_its_snapshot_unverified(self):
        managed = managed_policy.Policy(allow_personal_connections=False)
        calls = []

        def load(**_kwargs):   # The first load finishes; a later one meets something unexpected.
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("unexpected")
            return managed
        policy_cache.reset()
        with patch.object(managed_policy, "load", load):
            self.assertEqual(gemini._checked_read(), (managed, True))
            calls.clear()
            self.assertIs(managed_policy.machine(), managed)   # The first lookup: a policy, never None.
        self.assertEqual(managed_policy.machine_checked(), (managed, True))
        self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)

    def test_a_read_that_reads_nothing_still_leaves_a_policy(self):
        policy_cache.reset()
        with patch.object(gemini, "_checked_read", return_value=(None, True)):
            policy_cache.check_reads_with(gemini._checked_read)
            self.assertEqual(managed_policy.machine_checked()[1], True)
            self.assertIsNotNone(managed_policy.machine())
        policy_cache.check_reads_with(gemini._checked_read)


class TruncatedPlist(unittest.TestCase):
    """r11: a macOS policy being rewritten (truncated XML) reads as no policy for that source, never an error, and
    the first lookup with nothing cached still answers: Gemini refuses, the rest read no policy."""

    def setUp(self):
        self.addCleanup(policy_cache.reset)
        # The checked read underneath the presence gate, which would refuse first for this plist.
        for item in eligible_otherwise() + (patch.object(gemini, "machine_policy_present", return_value=False),):
            item.start()
            self.addCleanup(item.stop)

    def test_a_truncated_policy_plist_refuses_gemini_on_a_cold_cache(self):
        import tempfile
        folder = tempfile.mkdtemp(prefix="angelo plist ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        path = Path(folder) / (managed_policy.DOMAIN + ".plist")
        path.write_bytes(b'<?xml version="1.0"?><plist version="1.0"><dict><key>AllowPersonalConn')
        self.assertIsNone(managed_policy._read_plist(str(path)))
        policy_cache.reset()
        pwd_stub, uid_stub = mac_account()
        with patch.object(sys, "platform", "darwin"), patch.object(managed_policy, "MAC_DIRECTORY", folder), \
                patch.object(managed_policy, "_user_name", return_value=""), pwd_stub, uid_stub, \
                patch.dict(os.environ, {"ANGELO_POLICY_FILE": ""}):
            self.assertEqual(gemini.eligibility(), gemini.MACHINE_POLICY)   # Cached path, nothing cached yet.
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)   # A machine plist.
            self.assertEqual(managed_policy.machine(), managed_policy.Policy())

    def test_a_read_that_raises_before_any_snapshot_leaves_no_policy_unverified(self):
        policy_cache.reset()
        with patch.object(managed_policy, "load", side_effect=RuntimeError("unexpected")):
            self.assertEqual(gemini._checked_read(), (None, True))
            self.assertEqual(managed_policy.machine_checked(), (managed_policy.Policy(), True))
            self.assertEqual(managed_policy.reload(), managed_policy.Policy())   # Callers always get a policy.
        self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)


class ReaderOwnOpen(unittest.TestCase):
    """r12: whether a source was present but unreadable is decided by the read's own open, never a later look: a
    policy file opened and found truncated, then briefly absent while replaced, is still an unreadable read."""

    def test_opened_but_unparseable_is_reported_whatever_happens_after(self):
        import tempfile
        folder = tempfile.mkdtemp(prefix="angelo reader ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        for name, read, body in (("p.plist", managed_policy._read_plist, b"<?xml version='1.0'?><plist><dict><key>"),
                                 ("p.json", managed_policy._read_json, b'{"AllowPersonal'),
                                 ("list.json", managed_policy._read_json, b"[1, 2]")):
            path = Path(folder) / name
            path.write_bytes(body)
            failed = []
            real_open = open

            def opening(target, *args, **kwargs):   # The file goes away right after this open (a replacement).
                if str(target) != str(path):
                    return real_open(target, *args, **kwargs)
                with real_open(target, "rb") as handle:   # Closed before the removal: Windows allows it then.
                    data = handle.read()
                os.unlink(path)
                return io.BytesIO(data)
            with patch("builtins.open", opening):
                self.assertIsNone(read(str(path), failed=failed.append))
            self.assertEqual(failed, [str(path)], name)
            self.assertFalse(path.exists())

    def test_an_error_after_the_open_is_a_present_unreadable_file(self):
        class Vanishing(io.BytesIO):
            def read(self, *_args):
                raise FileNotFoundError(2, "gone mid-read")
        failed = []
        with patch("builtins.open", lambda *_a, **_k: Vanishing()):
            self.assertIsNone(managed_policy._read_json("/somewhere/policy.json", failed=failed.append))
        self.assertEqual(failed, ["/somewhere/policy.json"])

    def test_a_link_pointing_nowhere_is_a_present_unreadable_file(self):
        # The open finds nothing behind the entry, yet the entry is there (a link whose target was replaced).
        # Patched rather than a real link, which needs a privilege on Windows: every platform runs it.
        def opening(*_args, **_kwargs):
            raise FileNotFoundError(2, "No such file or directory")
        failed = []
        with patch("builtins.open", opening), patch("os.path.lexists", return_value=True):
            self.assertIsNone(managed_policy._read_json("/etc/angelo/policy.json", failed=failed.append))
        self.assertEqual(failed, ["/etc/angelo/policy.json"])
        with patch("builtins.open", opening), patch("os.path.lexists", return_value=False):
            self.assertIsNone(managed_policy._read_json("/etc/angelo/policy.json", failed=failed.append))
        self.assertEqual(len(failed), 1)   # No entry at all: missing, not a failure.

    def test_a_missing_file_is_not_a_failure(self):
        failed = []
        self.assertIsNone(managed_policy._read_json("/nonexistent-angelo-policy/p.json", failed=failed.append))
        self.assertEqual(failed, [])


class GoneOnlyDuringTheLoad(unittest.TestCase):
    """r13/r14 (ruling: exact-timing cases fail closed): a source that vanishes, appears or changes during part of a
    checked read (a file renamed over, a link briefly dangling, a registry key recreated or given a value, a file
    rewritten at the same path) makes its loads disagree: unverified, whatever made it move."""

    def setUp(self):
        self.addCleanup(policy_cache.reset)
        for item in eligible_otherwise():
            item.start()
            self.addCleanup(item.stop)

    def test_a_policy_file_missing_only_while_the_load_reads(self):
        import tempfile
        folder = tempfile.mkdtemp(prefix="angelo gone ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        policy, aside = Path(folder) / "policy.json", Path(folder) / "aside.json"
        policy.write_text('{"AllowPersonalConnections": false}')
        real_load = managed_policy.load

        calls = []

        def load(**kwargs):
            calls.append(1)
            if len(calls) % gemini.LOADS != 2:
                return real_load(**kwargs)
            os.replace(policy, aside)   # Gone just while one of the loads reads...
            try:
                return real_load(**kwargs)
            finally:
                os.replace(aside, policy)   # ...and back for the next.
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": str(policy)}), patch.object(managed_policy, "load", load):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.INDIVIDUAL_ONLY)
            self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)

    def test_a_file_rewritten_at_the_same_path_during_the_read(self):
        import tempfile
        folder = tempfile.mkdtemp(prefix="angelo rewrite ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        policy, real_load, calls = Path(folder) / "policy.json", managed_policy.load, []
        policy.write_text("{}")

        def load(**kwargs):   # The last load sees the administrator's new, restrictive file.
            calls.append(1)
            if len(calls) == gemini.LOADS:
                policy.write_text('{"AllowPersonalConnections": false}')
            return real_load(**kwargs)
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": str(policy)}), patch.object(managed_policy, "load", load):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.INDIVIDUAL_ONLY)

    def test_a_restriction_seen_by_one_load_only_refuses(self):
        import tempfile
        folder = tempfile.mkdtemp(prefix="angelo blink ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        policy, real_load, calls = Path(folder) / "policy.json", managed_policy.load, []
        policy.write_text("{}")

        def load(**kwargs):   # The middle load alone sees a restrictive file (written, then rolled back).
            calls.append(1)
            policy.write_text('{"AllowPersonalConnections": false}' if len(calls) == 2 else "{}")
            return real_load(**kwargs)
        with patch.dict(os.environ, {"ANGELO_POLICY_FILE": str(policy)}), patch.object(managed_policy, "load", load):
            self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.INDIVIDUAL_ONLY)
            self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)

    def machine_file(self, text):
        import tempfile
        folder = tempfile.mkdtemp(prefix="angelo machine ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        path = Path(folder) / "policy.json"
        path.write_text(text)
        return str(path)

    def test_a_personal_file_that_is_the_machine_file_cannot_mask_a_missed_machine_read(self):
        # r15/r16: ANGELO_POLICY_FILE names the machine's own file, by its own path or another spelling of it; every
        # machine-role open misses it and every personal-role open finds it. The merged loads agree, but that one
        # file was seen two ways.
        machine = self.machine_file('{"AdminContact": "it@example.org"}')
        for personal in (machine, os.path.join(os.path.dirname(machine), ".", "policy.json")):
            opens, real_open = [], open

            def opening(target, *args, **kwargs):
                if os.path.realpath(str(target)) == os.path.realpath(machine):
                    opens.append(target)
                    if len(opens) % 2:   # The machine role reads first in every load.
                        raise FileNotFoundError(2, "No such file or directory")
                return real_open(target, *args, **kwargs)
            with patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", machine), \
                    patch.dict(os.environ, {"ANGELO_POLICY_FILE": personal}), \
                    patch("os.path.lexists", return_value=False), patch("builtins.open", opening):
                self.assertTrue(gemini._checked_read()[1], personal)
            self.assertEqual(len(opens), 2 * gemini.LOADS)

    def test_one_configured_path_whose_target_differs_between_roles_is_unverified(self):
        # r17/r18: one configured path (a link) that yields different bytes from read to read. Since the third ruling a
        # machine path is refused by its presence alone, so this is the person's own ANGELO_POLICY_FILE (the machine
        # path absent). Simulated by the opens (a real link needs a privilege on Windows). Resolution and open agree on
        # each read, so every file identity is known and only the configured path's digests show the conflict.
        from angelo_agent import policy_files
        link = os.path.join(os.path.dirname(self.machine_file("{}")), "link.json")
        first = self.machine_file("{}")
        second = self.machine_file('{"AdminContact": "it@example.org"}')
        target, resolutions, real_open, real_realpath = [first], [], open, os.path.realpath

        def realpath(path, *args, **kwargs):
            if str(path) != link:
                return real_realpath(path, *args, **kwargs)
            answer = target[0]
            resolutions.append(answer)
            if len(resolutions) % 2 == 0:   # Before and after each read agree; the next read sees the other one.
                target[0] = second if target[0] == first else first
            return answer

        def opening(path, *args, **kwargs):
            return real_open(target[0] if str(path) == link else path, *args, **kwargs)
        absent = os.path.join(os.path.dirname(link), "no-machine-policy.json")
        with patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", absent), \
                patch.dict(os.environ, {"ANGELO_POLICY_FILE": link}), patch("builtins.open", opening), \
                patch.object(policy_files.os.path, "realpath", realpath):
            policy, unverified = gemini._checked_read()
        self.assertIs(unverified, True)   # A disagreement, not a machine source.
        self.assertEqual(len(resolutions), 2 * gemini.LOADS)

    def test_a_path_that_cannot_be_resolved_still_publishes_what_was_read(self):
        # r17: no working folder (realpath raises): Gemini can't tell which file it read, yet the machine policy it
        # did read reaches every other feature.
        from angelo_agent import policy_files
        machine = self.machine_file('{"AllowPersonalConnections": false}')

        def realpath(*_args, **_kwargs):
            raise FileNotFoundError(2, "the working folder was removed")
        with patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", machine), \
                patch.dict(os.environ, {"ANGELO_POLICY_FILE": "personal.json"}), \
                patch.object(policy_files.os.path, "realpath", realpath):
            policy, unverified = gemini._checked_read()
            self.assertTrue(unverified)
            self.assertTrue(policy.team_only)   # The machine's denial is in the snapshot others read.
            policy_cache.reset()
            self.assertTrue(managed_policy.reload().team_only)

    def test_an_observer_that_raises_never_stops_a_read(self):
        machine = self.machine_file('{"AllowPersonalConnections": false}')

        def observe(*_args):
            raise MemoryError("observer")
        failed = []
        self.assertEqual(managed_policy._read_json(machine, failed=failed.append, observe=observe),
                         {"AllowPersonalConnections": False})
        self.assertEqual(failed, [machine])   # What it couldn't record is not a clean read (r18).

    def test_a_link_retargeted_after_the_open_is_not_the_files_bytes(self):
        # r18: resolved before the open, retargeted before the read finished: the bytes are not provably that file's.
        from angelo_agent import policy_files
        first, second = self.machine_file("{}"), self.machine_file("{}")
        with open(first, "rb") as handle:
            self.assertIsNotNone(policy_files._held(handle, first, os.path.realpath(first)))
            with patch.object(policy_files, "_resolved", return_value=os.path.realpath(second)):
                self.assertIsNone(policy_files._held(handle, first, os.path.realpath(first)))

    def test_a_case_sensitive_folder_keeps_the_files_own_spelling(self):
        # r18: on Windows normcase lowercases; a case-sensitive folder holds Policy.JSON and no policy.json.
        from angelo_agent import policy_files
        folder = os.path.dirname(self.machine_file("{}"))
        spelled = os.path.join(folder, "Policy.JSON")
        with open(spelled, "w") as handle:
            handle.write("{}")
        seen, failed = [], []
        with patch.object(policy_files.os.path, "normcase", str.lower):
            self.assertEqual(policy_files._read_json(spelled, failed=failed.append,
                                                     observe=lambda *args: seen.append(args)), {})
        self.assertEqual(failed, [])
        self.assertEqual(seen[0][2], os.path.realpath(spelled).lower())   # Known identity, folded only as a key.

    def test_a_machine_file_read_under_any_spelling_is_a_machine_source(self):
        # Since the third ruling: the machine file, read in either role and under any spelling, refuses as one.
        machine = self.machine_file("{}")
        personal = os.path.join(os.path.dirname(machine), ".", "policy.json")
        with patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", machine), \
                patch.dict(os.environ, {"ANGELO_POLICY_FILE": personal}):
            self.assertEqual(gemini._checked_read()[1], gemini.MACHINE_POLICY)

    def test_the_persons_own_file_read_cleanly_is_verified(self):
        personal = self.machine_file("{}")
        absent = os.path.join(os.path.dirname(personal), "no-machine-policy.json")
        with patch.object(sys, "platform", "linux"), patch.object(managed_policy, "LINUX_FILE", absent), \
                patch.dict(os.environ, {"ANGELO_POLICY_FILE": personal}):
            self.assertIs(gemini._checked_read()[1], False)

    def test_a_plist_of_shared_references_is_compared_by_its_bytes(self):
        # r16: a small binary plist whose ignored value nests one shared child 30 deep: expanded, 2**30 leaves.
        import plistlib
        import tempfile
        nested = []
        for _ in range(30):
            nested = [nested, nested]
        data = plistlib.dumps({"DisableCrashReporting": True, "Meta": nested}, fmt=plistlib.FMT_BINARY)
        self.assertLess(len(data), managed_policy.MAX_FILE)
        folder = tempfile.mkdtemp(prefix="angelo plist refs ")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        (Path(folder) / (managed_policy.DOMAIN + ".plist")).write_bytes(data)
        pwd_stub, uid_stub = mac_account()
        with patch.object(sys, "platform", "darwin"), patch.object(managed_policy, "MAC_DIRECTORY", folder), \
                patch.object(managed_policy, "_user_name", return_value=""), pwd_stub, uid_stub, \
                patch.dict(os.environ, {"ANGELO_POLICY_FILE": ""}):
            policy, unverified = gemini._checked_read()
        self.assertEqual(unverified, gemini.MACHINE_POLICY)   # Read whole and promptly: a machine source.
        self.assertTrue(policy.managed)

    def test_a_registry_key_present_during_one_load_only_refuses(self):
        # Group Policy writing the key while the read runs: only the middle load sees it.
        registry, real_load, calls = Registry(values={"AllowPersonalConnections": 1}), managed_policy.load, []
        registry.refuse = FileNotFoundError(2, "not written yet")

        def load(**kwargs):
            calls.append(1)
            registry.refusing = len(calls) % gemini.LOADS != 2
            try:
                return real_load(**kwargs)
            finally:
                registry.refusing = True
        registry.refusing = True
        with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"ANGELO_POLICY_FILE": ""}), \
                patch.dict(sys.modules, {"winreg": registry}):
            with patch.object(managed_policy, "load", load):
                self.assertEqual(gemini.eligibility(fresh_policy=True), gemini.MACHINE_POLICY)   # Met by a load.
            self.assertIsNone(gemini.eligibility(fresh_policy=True))   # Missing throughout: a clean read.

    def test_a_reset_during_a_failed_read_still_answers_with_a_policy(self):
        real_publish = policy_cache.publish

        def publish(seq, policy, unverified=None):
            policy_cache.reset()   # A reset lands while the read is in flight.
            return real_publish(seq, policy, unverified)
        with patch.object(policy_cache, "publish", publish), \
                patch.object(managed_policy, "load", side_effect=RuntimeError("unreadable")):
            self.assertEqual(managed_policy.reload(), managed_policy.Policy())


class OverlappingReads(unittest.TestCase):
    """Read A starts first and pauses before publishing; read B starts later and publishes; then A finishes."""

    def setUp(self):
        self.addCleanup(policy_cache.reset)
        for item in eligible_otherwise():
            item.start()
            self.addCleanup(item.stop)

    def overlap(self, older, newer):
        """``older``/``newer``: ``(policy, unreadable)`` each read sees. Returns both fresh answers and the cached
        one."""
        mine, paused, resume = threading.local(), threading.Event(), threading.Event()
        real_publish = policy_cache.publish

        def publish(seq, policy, unverified=None):
            if getattr(mine, "older", False):
                paused.set()
                resume.wait(host_waits.CAP_S)
            return real_publish(seq, policy, unverified)

        counts = {}

        def load(**_kwargs):   # An unreadable read: its loads disagree (as a source that moves while read does).
            who = "older" if getattr(mine, "older", False) else "newer"
            policy, unreadable = older if who == "older" else newer
            counts[who] = counts.get(who, 0) + 1
            return replace(policy, admin_contact="read %d" % counts[who]) if unreadable else policy
        answers = {}

        def read_older():
            mine.older = True
            answers["older"] = gemini.eligibility(fresh_policy=True, feed=True)   # Off the main thread.
        with patch.object(policy_cache, "publish", publish), patch.object(managed_policy, "load", load):
            thread = threading.Thread(target=read_older, daemon=True)
            thread.start()
            self.assertTrue(paused.wait(host_waits.CAP_S), "the older read reached its publication")
            answers["newer"] = gemini.eligibility(fresh_policy=True)
            resume.set()
            thread.join(host_waits.CAP_S)
            self.assertFalse(thread.is_alive())
            answers["cached"] = gemini.eligibility()
        return answers

    def test_an_older_unreadable_read_finishing_last_leaves_the_newer_managed_policy(self):
        managed = managed_policy.Policy(allow_personal_connections=False)
        answers = self.overlap((managed_policy.Policy(), True), (managed, False))
        self.assertEqual(answers, {"older": gemini.INDIVIDUAL_ONLY, "newer": gemini.INDIVIDUAL_ONLY,
                                   "cached": gemini.INDIVIDUAL_ONLY})
        self.assertEqual(managed_policy.machine_checked(), (managed, False))

    def test_an_older_clean_read_finishing_last_leaves_the_newer_unreadable_verdict(self):
        answers = self.overlap((managed_policy.Policy(), False), (managed_policy.Policy(), True))
        self.assertEqual((answers["older"], answers["newer"], answers["cached"]),
                         (None, gemini.INDIVIDUAL_ONLY, gemini.INDIVIDUAL_ONLY))

    def test_a_read_that_checks_nothing_keeps_the_last_checked_verdict(self):
        policy_cache.publish(policy_cache.begin_read(), managed_policy.Policy(), True)
        managed_policy.reload(read_json=lambda path: None)   # A caller's own readers: an unchecked read.
        self.assertTrue(managed_policy.machine_checked()[1])
        self.assertEqual(gemini.eligibility(), gemini.INDIVIDUAL_ONLY)


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
