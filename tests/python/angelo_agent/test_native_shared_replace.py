# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared_replace``: a replace that lands while a reader of ours holds the file, retried while another holds it.

Windows refuses ``os.replace`` onto a name any handle holds open (``[WinError 5]``). On a Windows host these tests
hold real handles (``ntfs_sharing.REAL``); elsewhere ``ntfs_sharing`` applies NTFS's sharing rules to the host's
real files. ``test_native_shared_replace_sites`` pins where the add-on calls it; ``..._callers`` its callers.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import session_journal, shared_replace  # noqa: E402
import ntfs_sharing  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
import thread_work  # noqa: E402

ALL_PAUSES = [shared_replace.PAUSE * attempt for attempt in range(1, shared_replace.ATTEMPTS)]


class CheckedWindowsReplaceTests(unittest.TestCase):
    def test_checked_registry_replacement_requires_native_owner_and_writable_target(self):
        owner_type = shared_replace.win32_replace.CheckedReplace
        with (patch.object(shared_replace._owned, 'require_writable', side_effect=PermissionError) as writable,
              patch.object(owner_type, 'replace') as replace):
            with self.assertRaises(TypeError):
                shared_replace.replace_checked('source', 'target', SimpleNamespace(replace=replace))
            with self.assertRaises(PermissionError):
                shared_replace.replace_checked('source', 'target', owner_type())
            writable.assert_called_once_with('target')
            replace.assert_not_called()

    def test_native_close_failure_stops_checked_caller_without_changing_default_protocol(self):
        win32 = shared_replace.win32_replace
        for renamed in (True, False):
            with self.subTest(renamed=renamed):
                closes = []
                native = SimpleNamespace(create=lambda *_: 71, set_info=lambda *_: renamed,
                                         close=lambda handle: closes.append(handle) or False,
                                         last_error=lambda: 87, invalid=-1)
                checked = win32.CheckedReplace()
                with (patch.object(win32, '_bind', return_value=native),
                      patch.object(win32.os, 'replace') as classic,
                      patch.object(win32, 'last'), patch.object(win32, '_logged', True)):
                    for _ in range(2):
                        with self.assertRaises(win32.CloseUnproved):
                            checked.replace('fake-source', 'fake-target')
                    self.assertTrue(checked.uncertain)
                    self.assertEqual(closes, [71])
                    classic.assert_not_called()
                    win32.replace('fake-source', 'fake-target')
                    self.assertEqual(classic.call_count, 0 if renamed else 1)
                    self.assertEqual(closes, [71, 71])

    def test_checked_native_fallback_requires_a_known_close_and_can_be_reused(self):
        win32 = shared_replace.win32_replace
        closes = []
        native = SimpleNamespace(create=lambda *_: 83, set_info=lambda *_: False,
                                 close=lambda handle: closes.append(handle) or True,
                                 last_error=lambda: 87, invalid=-1)
        checked = win32.CheckedReplace()
        with (patch.object(win32, '_bind', return_value=native),
              patch.object(win32.os, 'replace') as classic):
            checked.replace('file-one', 'target-one')
            checked.replace('file-two', 'target-two')
        self.assertEqual(closes, [83, 83])
        self.assertEqual(classic.call_count, 2)
        self.assertFalse(checked.uncertain)


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.target = self.folder / "state.json"
        self.target.write_bytes(b"old")
        self.sharing = ntfs_sharing.Sharing(self)

    def new(self, data=b"new"):
        source = self.folder / ("state.%d.tmp" % len(list(self.folder.iterdir())))
        source.write_bytes(data)
        return source


class WindowsRulesTests(Case):
    """The stand-in is faithful: what the old code did (a bare ``os.replace``) is refused as on NTFS."""

    def test_a_bare_replace_is_refused_while_any_reader_holds_the_file(self):
        for reader in (self.sharing.hold, lambda path: session_journal.open_shared(path)):
            with self.subTest(reader=reader):
                fd = reader(self.target)
                try:
                    with self.assertRaises(PermissionError) as refused:
                        os.replace(self.new(), self.target)
                    self.assertIn(getattr(refused.exception, "winerror", None), (5, 32))
                finally:
                    self.sharing.let_go(fd)
        self.assertEqual(self.target.read_bytes(), b"old")


class ReplaceTests(Case):
    def test_a_reader_of_ours_never_refuses_it_and_keeps_the_file_it_opened(self):
        fd = shared_replace.open_shared(self.target)
        try:
            shared_replace.replace(self.new(), self.target)
            with open(fd, "rb", closefd=False) as handle:
                self.assertEqual(handle.read(), b"old")   # POSIX semantics: the reader's file, unchanged.
        finally:
            os.close(fd)
        self.assertEqual((self.target.read_bytes(), self.sharing.pauses), (b"new", []))

    def test_a_moment_held_by_another_program_is_waited_out(self):
        self.sharing.hold(self.target, refusals=2)
        shared_replace.replace(self.new(), self.target)
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(self.sharing.pauses, ALL_PAUSES[:2])

    def test_one_held_for_good_is_raised_after_bounded_tries_and_the_old_file_stays(self):
        self.sharing.hold(self.target)
        source = self.new()
        with self.assertRaises(PermissionError):
            shared_replace.replace(source, self.target)
        self.assertEqual(self.sharing.pauses, ALL_PAUSES)   # 4 pauses, 100 ms in all: bounded.
        self.assertEqual((self.target.read_bytes(), source.read_bytes()), (b"old", b"new"))

    def test_every_save_gets_its_retries_and_a_refusal_is_told_apart(self):
        """No memory of earlier refusals: a save that must land (a finished job's) gets its retries even right after
        one was refused; ``Refused`` (a ``PermissionError``) tells a holder's refusal from any other error, so a
        caller that tries again from a tick can wait ``RETRY_SECONDS`` first."""
        held = self.sharing.hold(self.target)
        for _ in range(2):
            del self.sharing.pauses[:]
            with self.assertRaises(shared_replace.Refused) as refused:
                shared_replace.replace(self.new(), self.target)
            self.assertIsInstance(refused.exception, PermissionError)
            self.assertEqual(self.sharing.pauses, ALL_PAUSES)
        self.sharing.let_go(held)
        self.sharing.hold(self.target, refusals=1)
        shared_replace.replace(self.new(), self.target)
        self.assertEqual(self.target.read_bytes(), b"new")

    def test_a_folder_never_moves_onto_a_name_in_use(self):
        """Windows' ``MoveFileExW`` replaces files only: a folder onto any existing name is refused for good."""
        for existing in ("file", "folder"):
            with self.subTest(onto=existing):
                folder = self.folder / ("plugin.%s.new" % existing)
                folder.mkdir()
                taken = self.folder / ("taken.%s" % existing)
                taken.mkdir() if existing == "folder" else taken.write_bytes(b"x")
                del self.sharing.pauses[:]
                with self.assertRaises(FileExistsError):
                    shared_replace.replace(folder, taken)
                self.assertEqual((self.sharing.pauses, folder.is_dir()), ([], True))

    def test_a_folder_moves_and_a_folder_in_a_files_place_is_never_waited_for(self):
        folder = self.folder / "plugin.new"
        folder.mkdir()
        (folder / "a.txt").write_text("a")
        shared_replace.replace(folder, self.folder / "plugin")
        self.assertEqual((self.folder / "plugin" / "a.txt").read_text(), "a")
        in_the_way = self.folder / "taken.json"
        in_the_way.mkdir()
        with self.assertRaises(IsADirectoryError):   # Windows answers access denied: never waited for.
            shared_replace.replace(self.new(), in_the_way)
        self.assertEqual(self.sharing.pauses, [])

    def test_a_folder_with_a_file_held_inside_is_waited_out(self):
        folder = self.folder / "plugin.new"
        folder.mkdir()
        (folder / "a.txt").write_text("a")
        self.sharing.hold(folder / "a.txt", refusals=1)
        shared_replace.replace(folder, self.folder / "plugin")
        self.assertTrue((self.folder / "plugin" / "a.txt").is_file())
        self.assertEqual(self.sharing.pauses, ALL_PAUSES[:1])

    def test_retried_gives_another_rename_the_same_bounded_tries(self):
        calls = []

        def anchored(source, target):
            calls.append((source, target))
            if len(calls) < 3:
                raise PermissionError(13, "[WinError 32] in use")
        shared_replace.retried(anchored, "a", "b")
        self.assertEqual((len(calls), self.sharing.pauses), (3, ALL_PAUSES[:2]))

    def test_without_posix_semantics_even_a_shared_reader_is_waited_for_then_raised(self):
        """FAT, exFAT, some shares: ``win32_replace`` falls back to ``MoveFileExW``, which any handle refuses."""
        if ntfs_sharing.REAL:
            self.skipTest(environment_skip("the stand-in's fallback; a Windows runner's NTFS has POSIX semantics"))
        fd = shared_replace.open_shared(self.target)
        with patch.object(shared_replace.win32_replace, "_posix",
                          side_effect=shared_replace.win32_replace.Unsupported("Windows error 87")):
            with self.assertRaises(PermissionError):
                shared_replace.replace(self.new(), self.target)
        self.sharing.let_go(fd)
        self.assertEqual((self.target.read_bytes(), self.sharing.pauses), (b"old", ALL_PAUSES))

    @unittest.skipUnless(hasattr(os, "symlink"), environment_skip("no symbolic links on this host"))
    def test_a_link_moved_into_place_is_the_link_never_the_file_it_names(self):
        """Meaningful on a Windows host (``win32_replace`` opens the link itself); elsewhere ``os.replace``'s own."""
        named = self.folder / "named.txt"
        named.write_text("kept")
        link = self.folder / "link.tmp"
        try:
            os.symlink(named, link)
        except OSError as error:   # Windows without the privilege to make links.
            self.skipTest(environment_skip("links cannot be made here: %s" % error))
        shared_replace.replace(link, self.target)
        self.assertTrue(self.target.is_symlink())
        self.assertEqual((named.read_text(), self.target.read_text()), ("kept", "kept"))

    def test_the_readers_read_through_the_shared_handle(self):
        with patch.object(session_journal, "open_shared", wraps=session_journal.open_shared) as shared:
            self.assertEqual(shared_replace.read_bytes(self.target), b"old")
            self.assertEqual(shared_replace.read_text(self.target), "old")
            with shared_replace.open_file(self.target) as handle:
                self.assertEqual(handle.read(), b"old")
        self.assertEqual(shared.call_count, 3)


class NativeGuardSharedReadTests(unittest.TestCase):
    def test_windows_readers_prefer_native_guard_open_shared_read_without_ctypes(self):
        import types
        calls = []

        def _fake_open(path, reparse_point=False):
            calls.append((Path(path), bool(reparse_point)))
            return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))

        fake_bpy = types.ModuleType("_bpy")
        fake_bpy._angelo_guard = types.SimpleNamespace(open_shared_read=_fake_open)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "state.json"
            target.write_bytes(b"old")
            with patch.object(shared_replace, "_WINDOWS", True), \
                    patch.object(shared_replace, "_native_bpy", fake_bpy), \
                    patch.object(session_journal, "_WINDOWS", True), \
                    patch.object(session_journal, "_win32", side_effect=PermissionError("ctypes refused")):
                self.assertEqual(shared_replace.read_bytes(target), b"old")
                fd = shared_replace.open_shared(target, reparse_point=True)
                os.close(fd)
                fd2 = session_journal.open_shared(target)
                os.close(fd2)
        self.assertEqual(calls, [(target, False), (target, True), (target, False)])

    def test_windows_replace_prefers_native_guard_replace_shared_without_ctypes(self):
        import types
        calls = []

        def _fake_replace(source, target):
            calls.append((Path(source), Path(target)))
            os.replace(source, target)
            return shared_replace.win32_replace.POSIX

        fake_bpy = types.ModuleType("_bpy")
        fake_bpy._angelo_guard = types.SimpleNamespace(replace_shared=_fake_replace)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "state.tmp"
            target = root / "state.json"
            source.write_bytes(b"new")
            target.write_bytes(b"old")
            with patch.object(shared_replace, "_WINDOWS", True), \
                    patch.object(shared_replace, "_native_bpy", fake_bpy), \
                    patch.object(shared_replace.win32_replace, "replace",
                                 side_effect=AssertionError("ctypes fallback must not run")), \
                    patch.object(shared_replace.win32_replace, "last", None):
                shared_replace.replace(source, target)
                self.assertEqual(shared_replace.win32_replace.last, shared_replace.win32_replace.POSIX)
            self.assertEqual(target.read_bytes(), b"new")
            self.assertFalse(source.exists())
        self.assertEqual(calls, [(source, target)])

    def test_verified_windows_retry_rechecks_witness_before_second_native_call(self):
        import types
        from angelo_agent import sibling_files

        calls = []

        def _refuse_once(source, target):
            calls.append((Path(source), Path(target)))
            raise PermissionError(13, "[WinError 32] held by reader")

        fake_bpy = types.ModuleType("_bpy")
        fake_bpy._angelo_guard = types.SimpleNamespace(replace_shared=_refuse_once)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "palette.part"
            target = root / "palette.gpl"
            other = root / "other.gpl"
            source.write_bytes(b"new")
            target.write_bytes(b"approved")
            other.write_bytes(b"intervening file")
            expected = sibling_files.observe(target)

            def pause(_seconds):
                other.replace(target)

            with patch.object(shared_replace, "_WINDOWS", True), \
                    patch.object(shared_replace, "_native_bpy", fake_bpy), \
                    patch.object(shared_replace.time, "sleep", side_effect=pause), \
                    patch.object(shared_replace.win32_replace, "replace",
                                 side_effect=AssertionError("ctypes fallback must not run")):
                with self.assertRaises(sibling_files.EntryChanged):
                    shared_replace.replace(source, target, verify=expected.verify, told=False)
            self.assertEqual(calls, [(source, target)])
            self.assertEqual(target.read_bytes(), b"intervening file")

    def test_script_confined_refusal_propagates_without_retry_or_refused_wrapper(self):
        import types

        class _FakeScriptConfined(PermissionError):
            def __init__(self, reason, what=""):
                super().__init__("%s (%s)" % (reason, what))
                self.reason = reason
                self.what = what

        calls = []
        told = []

        def _refuse_replace(source, target):
            calls.append((Path(source), Path(target)))
            raise _FakeScriptConfined("private", str(target))

        fake_bpy = types.ModuleType("_bpy")
        fake_bpy._angelo_guard = types.SimpleNamespace(
            ScriptConfined=_FakeScriptConfined,
            replace_shared=_refuse_replace,
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "state.tmp"
            target = root / "state.json"
            source.write_bytes(b"new")
            target.write_bytes(b"old")
            with patch.object(shared_replace, "_WINDOWS", True), \
                    patch.object(shared_replace, "_native_bpy", fake_bpy), \
                    patch.object(shared_replace.time, "sleep", side_effect=AssertionError("must not sleep")), \
                    patch.object(shared_replace, "on_refused", told.append):
                with self.assertRaises(_FakeScriptConfined) as raised:
                    shared_replace.replace(source, target)
            self.assertNotIsInstance(raised.exception, shared_replace.Refused)
            self.assertEqual(raised.exception.reason, "private")
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(source.read_bytes(), b"new")
        self.assertEqual(len(calls), 1)
        self.assertEqual(told, [])


class FolderAtTheNameTests(unittest.TestCase):
    @unittest.skipUnless(os.path.isdir("/dev/fd"), environment_skip("descriptors are counted through /dev/fd"))
    def test_a_read_of_a_folder_names_it_and_leaks_no_descriptor(self):
        with tempfile.TemporaryDirectory() as folder:
            before = len(os.listdir("/dev/fd"))
            for _ in range(20):
                with self.assertRaises(OSError) as raised:
                    shared_replace.read_bytes(folder)
                self.assertEqual(raised.exception.filename, folder)
            self.assertLessEqual(len(os.listdir("/dev/fd")), before)


class SuccessPathCostTests(unittest.TestCase):
    """The success path's cost, counted (the helper is on save paths): POSIX, its own call and C's write check
    (``owned_paths.require_writable``, two calls) over ``os.replace``. Outside the app the check reads the value as a
    path (``os.fspath``, one C call, as it does in the app before C answers) and asks nothing else."""

    @unittest.skipIf(os.name == "nt",
                     environment_skip("Windows renames through win32_replace: its cost is its own module's"))
    def test_posix_adds_one_call_and_no_system_call(self):
        with tempfile.TemporaryDirectory() as folder:
            target, sources = os.path.join(folder, "t"), [os.path.join(folder, "s%d" % index) for index in range(4)]
            for source in sources:
                Path(source).write_bytes(b"x")
            os.replace(sources[2], target)   # Warm: both measured calls find everything as it will be.
            shared_replace.replace(sources[3], target)
            _value, bare = thread_work.count(lambda: os.replace(sources[0], target))
            _value, helper = thread_work.count(lambda: shared_replace.replace(sources[1], target))
        self.assertEqual((helper.calls - bare.calls, helper.c_calls - bare.c_calls), (3, 1))
        self.assertLessEqual(helper.instructions - bare.instructions, 40)


class StandaloneTests(unittest.TestCase):
    def test_a_background_angelos_plain_script_imports_it_as_a_sibling(self):
        """``studio_assets_convert`` runs outside the add-on package, with its folder on ``sys.path``."""
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import shared_replace; "
                "print(shared_replace.win32_replace.__name__)")
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ADDON)], capture_output=True, text=True,
                                timeout=60)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "win32_replace"), result.stderr)


@unittest.skipUnless(ntfs_sharing.REAL, environment_skip("real NTFS handles: a Windows host"))
class RealWindowsTests(unittest.TestCase):
    """On a Windows host, outside the stand-in: Python's own ``open`` refuses a bare replace; the helper lands."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / "state.json"
        self.target.write_bytes(b"old")
        self.source = Path(folder.name) / "state.tmp"
        self.source.write_bytes(b"new")

    def test_a_python_reader_refuses_os_replace_but_not_a_shared_one(self):
        with open(self.target, "rb"):
            with self.assertRaises(PermissionError):
                os.replace(self.source, self.target)
        fd = shared_replace.open_shared(self.target)
        try:
            shared_replace.replace(self.source, self.target)
        finally:
            os.close(fd)
        self.assertEqual(self.target.read_bytes(), b"new")

    def test_the_success_path_costs_about_what_os_replace_does(self):
        """A receipt in the log (no bound: a shared runner's clock): the helper's rename against ``os.replace``."""
        import statistics
        import time

        def timed(function):
            spans = []
            for index in range(200):
                self.source.write_bytes(b"%d" % index)
                start = time.perf_counter_ns()
                function(self.source, self.target)
                spans.append(time.perf_counter_ns() - start)
            return statistics.median(spans) / 1000.0
        bare, helper = timed(os.replace), timed(shared_replace.replace)
        print("shared_replace success path on this host: %.1f us median, os.replace %.1f us (200 each)"
              % (helper, bare), file=sys.stderr)
        self.assertEqual(self.target.read_bytes(), b"199")

    def test_a_python_reader_held_for_good_is_raised_after_the_retries(self):
        with patch.object(shared_replace.time, "sleep"), open(self.target, "rb"):
            with self.assertRaises(PermissionError):
                shared_replace.replace(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"old")


class TellingTests(Case):
    """A refusal the retries could not wait out is told to the person once per file name and pause."""

    def test_a_refusal_is_told_with_its_file_and_a_card_names_it_once_per_pause(self):
        from angelo_agent import refused_saves
        told = []
        self.sharing.hold(self.target)
        with patch.object(shared_replace, "on_refused", told.append):
            with self.assertRaises(shared_replace.Refused):
                shared_replace.replace(self.new(), self.target)
        self.assertEqual([os.fspath(target) for target in told], [os.fspath(self.target)])
        aside = self.folder / "state.previous"
        with patch.object(shared_replace, "on_refused", told.append), self.assertRaises(shared_replace.Refused):
            shared_replace.replace(self.target, aside, shown=self.target)   # A move aside names the file it moves.
        self.assertEqual(os.fspath(told[-1]), os.fspath(self.target))
        source = (ADDON / "refused_saves.py").read_text(encoding="utf-8")
        self.assertIn("card.kind = KIND + name", source, "a card per file: never in place of another notice")
        told.clear()
        self.sharing.let_go_all()
        held = self.sharing.hold(self.target)
        with patch.object(shared_replace, "on_refused", told.append), self.assertRaises(shared_replace.Refused):
            shared_replace.replace(self.new(), self.target, told=False)   # Its caller tells the person itself.
        self.sharing.let_go(held)
        self.assertEqual(told, [])
        with patch.dict(refused_saves._told, clear=True), patch.object(
                refused_saves, "_heard", type(refused_saves._heard)(maxlen=refused_saves._heard.maxlen)):
            for _ in range(3):
                refused_saves.heard(self.target)
            self.assertEqual(refused_saves.due(now=1000.0), ["state.json"], "once, however often refused")
            refused_saves.heard(self.target)
            self.assertEqual(refused_saves.due(now=1001.0), [])
            refused_saves.heard(self.target)
            self.assertEqual(refused_saves.due(now=1000.0 + refused_saves.AGAIN), ["state.json"])
            for number in range(5):
                refused_saves.heard(self.folder / ("job-%d.json" % number))
            self.assertEqual(refused_saves.due(now=5000.0, limit=3), ["job-0.json", "job-1.json", "job-2.json"])
            self.assertEqual(refused_saves.due(now=5001.0), ["job-3.json", "job-4.json"], "told later, never lost")

    def test_a_save_that_lands_or_any_other_error_is_never_told(self):
        told = []
        self.sharing.hold(self.target, refusals=1)
        with patch.object(shared_replace, "on_refused", told.append):
            shared_replace.replace(self.new(), self.target)   # Waited out: landed.
            with self.assertRaises(FileNotFoundError):
                shared_replace.replace(self.folder / "missing.tmp", self.target)
        self.assertEqual(told, [])


class PublishNewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    @unittest.skipIf(os.name == "nt", environment_skip("POSIX link-and-unlink publish_new path"))
    def test_publish_new_posix_is_atomic_after_verify_and_falls_back_when_hard_links_unsupported(self):
        import errno
        source = self.folder / "staged.part"
        target = self.folder / "fresh.png"
        source.write_bytes(b"fresh payload")
        verified = []
        shared_replace.publish_new(source, target, verify=lambda: verified.append(1))
        self.assertEqual(verified, [1])
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), b"fresh payload")
        self.assertEqual(os.lstat(target).st_nlink, 1)

        # Arrived entry created at os.link itself must fail atomically without touching os.replace.
        arrived_target = self.folder / "raced.png"
        source2 = self.folder / "staged2.part"
        source2.write_bytes(b"overwrite attempt")
        real_link = os.link
        link_calls = []

        def arrive_at_link(src, dst, *args, **kwargs):
            link_calls.append((Path(src), Path(dst)))
            self.assertFalse(arrived_target.exists())
            arrived_target.write_bytes(b"arrived at link")
            return real_link(src, dst, *args, **kwargs)

        with patch.object(os, "link", side_effect=arrive_at_link), \
                patch.object(os, "replace", side_effect=AssertionError("exclusive publish must not call os.replace")):
            with self.assertRaises(FileExistsError):
                shared_replace.publish_new(source2, arrived_target, verify=lambda: None)
        self.assertEqual(link_calls, [(source2, arrived_target)])
        self.assertEqual(arrived_target.read_bytes(), b"arrived at link")
        self.assertTrue(source2.exists())

        # Filesystem without hard links (FAT32/exFAT): exclusive O_CREAT|O_EXCL copy (never os.replace, RC1-07).
        target2 = self.folder / "fat.png"
        with patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no hard links")), \
                patch.object(os, "replace", side_effect=AssertionError("RC1-07: fallback must not call os.replace")):
            verified.clear()
            new_ident = shared_replace.publish_new(source2, target2, verify=lambda: verified.append(1))
            self.assertEqual(verified, [1, 1])
            self.assertEqual(target2.read_bytes(), b"overwrite attempt")
            self.assertFalse(source2.exists())
            st2 = os.lstat(target2)
            self.assertEqual(new_ident, (st2.st_dev, st2.st_ino))

            source3 = self.folder / "staged3.part"
            source3.write_bytes(b"should not overwrite")
            with self.assertRaises(FileExistsError):
                shared_replace.publish_new(source3, target2)
            self.assertEqual(target2.read_bytes(), b"overwrite attempt")
            self.assertTrue(source3.exists())

    @unittest.skipIf(sys.platform == "win32", environment_skip("POSIX no-hard-link exclusive copy fallback"))
    def test_publish_new_posix_no_hardlink_blocks_concurrent_arrival_and_cleans_up_copy_error(self):
        import errno
        # RC1-07: A file created concurrently AFTER verify() and BEFORE os.open(O_CREAT|O_EXCL) MUST NOT be overwritten.
        source = self.folder / "staged_race.part"
        target = self.folder / "raced_fat.png"
        source.write_bytes(b"new payload")
        real_open = os.open

        def race_before_excl_open(path, flags, *args, **kwargs):
            if Path(path) == target and (flags & os.O_EXCL):
                target.write_bytes(b"concurrent survivor")
            return real_open(path, flags, *args, **kwargs)

        with patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no hard links")), \
                patch.object(os, "replace", side_effect=AssertionError("must never call os.replace")), \
                patch.object(os, "open", side_effect=race_before_excl_open):
            with self.assertRaises(FileExistsError):
                shared_replace.publish_new(source, target, verify=lambda: None)
        self.assertEqual(target.read_bytes(), b"concurrent survivor")
        self.assertTrue(source.exists())

        # Symlink arriving at target before O_CREAT|O_EXCL must also be refused without touching the link target.
        secret = self.folder / "secret.txt"
        secret.write_bytes(b"untouched")
        sym_target = self.folder / "raced_sym.png"

        def symlink_before_excl_open(path, flags, *args, **kwargs):
            if Path(path) == sym_target and (flags & os.O_EXCL):
                os.symlink(secret, sym_target)
            return real_open(path, flags, *args, **kwargs)

        with patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no hard links")), \
                patch.object(os, "open", side_effect=symlink_before_excl_open):
            with self.assertRaises(FileExistsError):
                shared_replace.publish_new(source, sym_target, verify=lambda: None)
        self.assertEqual(secret.read_bytes(), b"untouched")
        self.assertTrue(source.exists())

        # Mid-copy write/fsync failure removes the partial exclusive file and preserves source.
        fail_target = self.folder / "fail_copy.png"
        with patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no hard links")), \
                patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError) as caught:
                shared_replace.publish_new(source, fail_target, verify=lambda: None)
        self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertFalse(fail_target.exists())
        self.assertTrue(source.exists())

    def test_publish_new_windows_retries_transient_error_and_refuses_arrived_file_after_verify(self):
        source = self.folder / "staged.part"
        target = self.folder / "fresh.png"
        source.write_bytes(b"win payload")
        calls = {"n": 0}
        verified = []

        def flaky_rename(src, dst):
            calls["n"] += 1
            if calls["n"] == 1:
                raise PermissionError(13, "[WinError 32] transient scanner")
            os.replace(src, dst)

        with patch.object(shared_replace, "_WINDOWS", True), \
                patch.object(os, "rename", side_effect=flaky_rename), \
                patch.object(shared_replace.time, "sleep"):
            shared_replace.publish_new(source, target, verify=lambda: verified.append(1))
        self.assertEqual((calls["n"], len(verified)), (2, 2))
        self.assertEqual(target.read_bytes(), b"win payload")

        # Entry arriving at os.rename itself fails immediately without sleeping, calling on_refused, or os.replace.
        raced_target = self.folder / "win-raced.png"
        source2 = self.folder / "staged2.part"
        source2.write_bytes(b"late")
        told = []
        rename_calls = []

        def arrive_at_rename(src, dst):
            rename_calls.append((Path(src), Path(dst)))
            self.assertFalse(raced_target.exists())
            raced_target.write_bytes(b"arrived at rename")
            raise PermissionError(13, "[WinError 5] access denied")

        with patch.object(shared_replace, "_WINDOWS", True), \
                patch.object(os, "rename", side_effect=arrive_at_rename), \
                patch.object(os, "replace", side_effect=AssertionError("exclusive publish must not call os.replace")), \
                patch.object(shared_replace.time, "sleep", side_effect=AssertionError("must not retry")), \
                patch.object(shared_replace, "on_refused", told.append):
            with self.assertRaises(FileExistsError):
                shared_replace.publish_new(source2, raced_target, verify=lambda: None)
        self.assertEqual(rename_calls, [(source2, raced_target)])
        self.assertEqual(told, [])
        self.assertEqual(raced_target.read_bytes(), b"arrived at rename")

    def test_discard_on_missing_path_never_calls_disown(self):
        missing = self.folder / "already-moved.tmp"
        with patch.object(shared_replace, "_WINDOWS", True), \
                patch.object(shared_replace._owned, "disown",
                             side_effect=AssertionError("missing-name discard must never disown")):
            shared_replace.discard(missing)


if __name__ == "__main__":
    unittest.main()
