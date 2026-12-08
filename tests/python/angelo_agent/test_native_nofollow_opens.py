# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An open that must not follow a link refuses one on every platform (``angelo_agent.nofollow``).

Windows has no ``O_NOFOLLOW``: ``getattr(os, "O_NOFOLLOW", 0)`` is 0 there, so every open that refused a link on
POSIX followed one on Windows (2.3.0's R3 release run: test_blender_w25_shapekeys' ``preset_symlink_blocked`` on
build5, a shape key preset loaded through a symbolic link). The scan holds the literal spellings ``O_NOFOLLOW`` and
``getattr(os, "O_NOFOLLOW", ...)`` in the add-on's code to ``nofollow`` itself, to ``O_CREAT | O_EXCL`` opens (which
follow nothing anywhere), to ``dir_fd`` opens (POSIX's alone) and to code named POSIX-only with its reason; every
other such open goes through ``nofollow``. It scans those spellings per logical line, nothing more: a flag reached
under another name is not traced. Windows' path is taken on any host by setting ``nofollow.FLAG`` to 0: ``os.open``
then follows links as Windows' does. Only the tests that make a link need a host that can make one.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import errno
import io
import json
import os
import sys
import tempfile
import tokenize
import unittest
import uuid
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from host_test_policy import environment_skip  # noqa: E402
from angelo_agent import (engine_link_protocol, external_cli_protocol, nofollow, private_io,  # noqa: E402
                          session_guard, session_journal, session_lease, sessions, shared_replace, telemetry,
                          win32_replace)

# (path under the add-on, function or None for the whole module): why its O_NOFOLLOW runs on POSIX only.
POSIX_ONLY = {
    ("checkpoint_filesystem.py", "_posix_anchored"): "asks whether POSIX's descriptor-anchored calls exist; Windows "
                                                     "anchors through anchored_windows",
    ("fab_browser_download_file.py", None): "the POSIX download landing (fab_browser_platform takes "
                                            "fab_browser_download_file_windows on Windows)",
    ("fab_browser_linux.py", None): "Linux only",
    ("fbx_textures.py", "_open_at"): "the POSIX branch; Windows opens through anchored_windows.open_plain_read_at",
    ("fbx_textures.py", "held"): "asks whether POSIX's descriptor-anchored opens exist (Windows: its api)",
    ("headless_window_lock.py", "_try"): "an fcntl lock: POSIX only",
    ("session_lease.py", "_open"): "the POSIX branch; Windows opens the lease's own name and refuses a reparse point "
                                   "(_open_windows)",
    ("update_stage_linux.py", None): "Linux only",
}


def _functions(tree):
    """``(first line, last line, name)`` of every ``def`` in ``tree``."""
    return [(node.lineno, node.end_lineno, node.name) for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _function_at(functions, line):
    """The innermost ``def`` whose body holds ``line``; None at module level."""
    holding = [(first, name) for first, last, name in functions if first <= line <= last]
    return max(holding)[1] if holding else None


def flag_uses(path):
    """``(line, function)`` of every logical line of ``path`` that names ``O_NOFOLLOW`` in code (the name, or the
    string passed to ``getattr``; never a comment or docstring), unless that logical line also has the token
    ``O_EXCL`` or ``dir_fd`` (a token check: whether the exclusivity holds, or ``dir_fd`` is set, is not read)."""
    source = path.read_bytes()
    functions = _functions(ast.parse(source))
    found, logical = [], []
    for token in tokenize.tokenize(io.BytesIO(source).readline):
        if token.type == tokenize.ENCODING:
            continue   # Before the first line: never a logical line's start.
        logical.append(token)
        if token.type not in (tokenize.NEWLINE, tokenize.ENDMARKER):
            continue
        names = {t.string for t in logical if t.type == tokenize.NAME}
        flagged = "O_NOFOLLOW" in names or any(
            t.type == tokenize.STRING and t.string.strip("'\"") == "O_NOFOLLOW" for t in logical)
        if flagged and not names & {"O_EXCL", "dir_fd"}:
            line = next(t for t in logical if t.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT,
                                                             tokenize.DEDENT)).start[0]
            found.append((line, _function_at(functions, line)))
        logical = []
    return found


def _modules():
    return [(path.relative_to(ADDON).as_posix(), path) for path in sorted(ADDON.rglob("*.py"))]


def unrouted():
    return [(name, line, function) for name, path in _modules() if name != "nofollow.py"
            for line, function in flag_uses(path)
            if (name, None) not in POSIX_ONLY and (name, function) not in POSIX_ONLY]


class _Nothing:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def windows_path(windows=True):
    """``nofollow.FLAG`` 0: the open follows a link at the name, as Windows' ``os.open`` does."""
    return patch.object(nofollow, "FLAG", 0) if windows else _Nothing()


def make_link(test, path, to):
    """A symbolic link ``path`` -> ``to``; an environment skip of ``test`` on a host that cannot make one."""
    try:
        os.symlink(to, path)
    except (OSError, NotImplementedError) as error:   # Windows without the privilege to make one.
        test.skipTest(environment_skip("this host cannot create a symbolic link: %s" % error))
    return path


class ScanTests(unittest.TestCase):
    def test_every_no_follow_open_goes_through_nofollow(self):
        self.assertEqual(unrouted(), [], "these lines spell O_NOFOLLOW themselves: Windows has no such flag, so the "
                                         "open follows a link there. Use nofollow.open, or open_shared/open_file "
                                         "with nofollow=True; or name the code in POSIX_ONLY with the reason")

    def test_every_posix_only_entry_is_still_needed(self):
        uses = {(name, function) for name, path in _modules() for _line, function in flag_uses(path)}
        for (name, function), reason in POSIX_ONLY.items():
            self.assertTrue(reason)
            self.assertTrue((ADDON / name).is_file(), name)
            self.assertTrue(any(found == name and (function is None or used == function) for found, used in uses),
                            "%s %s no longer spells O_NOFOLLOW: drop its POSIX_ONLY entry" % (name, function))

    def test_the_scan_reads_code_not_prose(self):
        with tempfile.TemporaryDirectory() as folder:
            def scan(text):
                path = Path(folder) / "probe.py"
                path.write_text(text, encoding="utf-8")
                return flag_uses(path)
            self.assertEqual(scan('flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)\n'), [(1, None)])
            self.assertEqual(scan("def f():\n    return os.open(p, os.O_RDONLY | os.O_NOFOLLOW)\n"), [(2, "f")])
            # A use after a function has ended belongs to the module, not to that function.
            self.assertEqual(scan("def f():\n    pass\n\n\nflags = os.O_NOFOLLOW\n"), [(5, None)])
            self.assertEqual(scan('flags = os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)\n'), [])
            self.assertEqual(scan('fd = os.open(n, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),\n'
                                  '             dir_fd=folder)\n'), [])
            self.assertEqual(scan('"""Refuses a link (O_NOFOLLOW)."""\n# O_NOFOLLOW here\nx = 1\n'), [])


class NofollowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.target = self.folder / "target.json"
        self.target.write_bytes(b'{"ok": 1}')
        self.other = self.folder / "other.json"
        self.other.write_bytes(b'{"other": 1}')

    def link(self, to, name="link.json"):
        return make_link(self, self.folder / name if isinstance(name, str) else name, to)

    def assert_refused(self, call):
        with self.assertRaises(OSError) as refused:
            os.close(call())
        self.assertEqual(refused.exception.errno, errno.ELOOP, refused.exception)

    def test_a_link_is_refused_on_both_paths(self):
        link = self.link(self.target)
        self.assert_refused(lambda: nofollow.open(link, os.O_RDONLY))
        with windows_path():
            self.assert_refused(lambda: nofollow.open(link, os.O_RDONLY))

    def test_plain_files_open_and_create_on_windows_path(self):
        with windows_path():
            fd = nofollow.open(self.target, os.O_RDONLY)
            self.assertEqual(os.read(fd, 9), b'{"ok": 1}')
            os.close(fd)
            created = self.folder / "made.txt"
            os.close(nofollow.open(created, os.O_CREAT | os.O_WRONLY, 0o600))   # Decided by the second look.
            self.assertTrue(created.is_file())

    def test_a_link_swapped_in_during_the_open_is_refused_and_closed(self):
        opened = []

        def swap_then_open():   # Between the looks the name becomes a link to another file, which the open follows.
            self.target.unlink()
            self.link(self.other, self.target)
            fd = os.open(self.target, os.O_RDONLY)
            opened.append(fd)
            return fd
        self.assert_refused(lambda: nofollow.guarded(self.target, swap_then_open, flag=0))
        with self.assertRaises(OSError):
            os.fstat(opened[0])   # Closed by the refusal.

    def test_a_link_followed_then_replaced_by_another_plain_file_is_refused(self):
        moved = self.folder / "moved.json"

        def follow_then_replace():
            self.target.rename(moved)
            self.link(self.other, self.target)
            fd = os.open(self.target, os.O_RDONLY)   # The other file, through the link.
            self.target.unlink()
            moved.rename(self.target)   # A plain file again, but not the one the link led to.
            return fd
        self.assert_refused(lambda: nofollow.guarded(self.target, follow_then_replace, flag=0))

    @staticmethod
    def second_look(answer):
        """``nofollow._look`` staged: the first look is the real one, the second is ``answer(path)`` (a deterministic
        stand-in for a writer's replace or a delete, whatever the host's file system allows while a file is open)."""
        looks, real = [], nofollow._look

        def look(path):
            looks.append(path)
            return real(path) if len(looks) == 1 else answer(path)
        return patch.object(nofollow, "_look", look)

    def open_target(self):
        return os.open(self.target, os.O_RDONLY)

    def test_a_writer_replacing_the_file_during_a_read_leaves_the_reader_its_file(self):
        with self.second_look(lambda _path: os.lstat(self.other)):   # Another plain file at the name now.
            fd = nofollow.guarded(self.target, self.open_target, flag=0)
        self.assertEqual(os.read(fd, 9), b'{"ok": 1}')   # The file seen at the first look: never refused.
        os.close(fd)

    def test_a_file_removed_after_the_open_is_still_the_file_opened(self):
        def gone(path):
            raise FileNotFoundError(errno.ENOENT, "gone", str(path))
        with self.second_look(gone):
            os.close(nofollow.guarded(self.target, self.open_target, flag=0))
        with self.second_look(gone), patch.object(nofollow, "_identity", lambda info: None):
            self.assert_refused(lambda: nofollow.guarded(self.target, self.open_target, flag=0))

    def test_a_second_look_that_fails_otherwise_is_no_observation_and_refuses(self):
        """Windows answers "access denied" for a name whose delete is pending, which can hide what is there: refused,
        the descriptor closed, whatever the first look saw."""
        opened = []

        def pending(path):
            raise PermissionError(errno.EACCES, "Access is denied", str(path))

        def open_target():
            opened.append(self.open_target())
            return opened[-1]
        with self.second_look(pending), self.assertRaises(PermissionError):
            nofollow.guarded(self.target, open_target, flag=0)
        with self.assertRaises(OSError):
            os.fstat(opened[0])   # Closed by the refusal.

    def test_a_transient_link_to_the_file_seen_first_is_that_file(self):
        """A link that leads to the very file seen plain at the first look, gone by the second look: the descriptor is
        that first file, so it is kept (nofollow's stated limit)."""
        moved = self.folder / "moved.json"

        def link_then_unlink():
            self.target.rename(moved)
            self.link(moved, self.target)
            fd = os.open(self.target, os.O_RDONLY)   # The original file, through the link.
            self.target.unlink()   # The name is gone again.
            return fd
        fd = nofollow.guarded(self.target, link_then_unlink, flag=0)
        self.assertEqual(os.read(fd, 9), b'{"ok": 1}')
        os.close(fd)

    def test_an_unknown_identity_lets_the_two_looks_decide(self):
        zero = SimpleNamespace(st_dev=0, st_ino=0)
        self.assertIsNone(nofollow._same(zero, zero))   # Equal zeros are no proof of the same file.
        self.assertIsNone(nofollow._same(SimpleNamespace(st_dev=5, st_ino=7), zero))
        self.assertTrue(nofollow._same(SimpleNamespace(st_dev=5, st_ino=7), SimpleNamespace(st_dev=5, st_ino=7)))
        with windows_path(), patch.object(nofollow, "_identity", lambda info: None):   # A zero file index (SMB).
            os.close(nofollow.open(self.target, os.O_RDONLY))
            link = self.link(self.target)
            self.assert_refused(lambda: nofollow.open(link, os.O_RDONLY))

    def test_windows_reparse_points(self):
        self.assertFalse(nofollow.is_link(SimpleNamespace(st_mode=0o100600)))
        self.assertTrue(nofollow.is_link(SimpleNamespace(st_mode=0o100600, st_file_attributes=0x400,
                                                         st_reparse_tag=0xA0000003)))   # A junction.
        self.assertFalse(nofollow.is_link(SimpleNamespace(st_mode=0o100600, st_file_attributes=0x400,
                                                          st_reparse_tag=0x9000001A)))   # A cloud placeholder.

    def test_shared_readers_refuse_a_link_on_both_paths(self):
        link = self.link(self.target)
        for windows in (False, True):
            with self.subTest(windows=windows), windows_path(windows):
                self.assert_refused(lambda: shared_replace.open_shared(link, os.O_RDONLY, nofollow=True))
                with self.assertRaises(OSError) as refused:
                    shared_replace.open_file(link, nofollow=True).close()
                self.assertEqual(refused.exception.errno, errno.ELOOP)
                self.assert_refused(lambda: session_journal.open_shared(link, follow=False))
                with shared_replace.open_file(link) as handle:   # Without the option: as before, it follows.
                    self.assertEqual(handle.read(), b'{"ok": 1}')

    def test_windows_shared_open_is_checked(self):
        """On Windows open_shared reads through session_journal's CreateFileW, which follows a link: the second look
        refuses it (a stand-in opens as that call does; a Windows host runs the real call in the test above)."""
        link = self.link(self.target)
        follows = lambda path, **_named: os.open(path, os.O_RDONLY)   # noqa: E731
        with patch.object(shared_replace, "_WINDOWS", True), patch.object(session_journal, "open_shared", follows):
            self.assert_refused(lambda: shared_replace.open_shared(link, nofollow=True))
            os.close(shared_replace.open_shared(self.target, nofollow=True))

    def test_windows_native_guard_open_shared_respects_nofollow(self):
        """On Windows inside Blender, _angelo_guard.open_shared_read is also guarded by nofollow when nofollow=True."""
        link = self.link(self.target)
        native_calls = []

        def fake_open_shared_read(path, reparse_point=False):
            native_calls.append((Path(path), bool(reparse_point)))
            return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))

        fake_bpy = SimpleNamespace(_angelo_guard=SimpleNamespace(open_shared_read=fake_open_shared_read))
        with patch.object(shared_replace, "_WINDOWS", True), patch.object(shared_replace, "_native_bpy", fake_bpy), \
                patch.object(session_journal, "_WINDOWS", True):
            self.assert_refused(lambda: shared_replace.open_shared(link, nofollow=True))
            with self.assertRaises(OSError) as refused:
                shared_replace.open_file(link, nofollow=True).close()
            self.assertEqual(refused.exception.errno, errno.ELOOP)
            self.assert_refused(lambda: session_journal.open_shared(link, follow=False))
            self.assertEqual(native_calls, [], "first look refuses a link before open_shared_read runs")
            os.close(shared_replace.open_shared(self.target, nofollow=True))
            os.close(session_journal.open_shared(self.target, follow=False))
        self.assertEqual(native_calls, [(self.target, False), (self.target, False)])

    def test_windows_open_shared_nofollow_never_reenters_patched_open_shared(self):
        """Windows session_journal.open_shared(path, follow=False) never recurses through the module global
        open_shared: a 2-arg wrapper (ntfs_sharing.Sharing._open_shared, worker_mirror_reads.recording) is called
        once and never fails with TypeError (VM CI win-2 shared_replace_callers / win-3 worker_mirror_reads)."""
        api = SimpleNamespace(
            create=lambda path, *_a: os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)),
            close=os.close, last_error=lambda: 0, descriptor=lambda h, _f: h, invalid=-1,
        )
        calls = []
        real = session_journal.open_shared

        def two_arg_wrapper(path, follow=True):
            calls.append((Path(path), follow))
            return real(path, follow)

        with patch.object(session_journal, "_WINDOWS", True), \
                patch.object(session_journal, "_win32", return_value=api), \
                patch.object(shared_replace, "_native_bpy", None), \
                patch.object(session_journal, "open_shared", two_arg_wrapper):
            fd = session_journal.open_shared(self.target, follow=False)
            self.assertEqual(os.read(fd, 9), b'{"ok": 1}')
            os.close(fd)
        self.assertEqual(calls, [(self.target, False)])

    def test_windows_chat_collection_and_mirror_tail_reads_with_two_arg_wrapper(self):
        """Simulates both Windows VM CI failures on any host: SessionCollection legacy migration (session_guard
        _open_destination -> open_shared(follow=False)) and MirrorStore whole+tail reads (stat_of ->
        open_shared(follow=False)) under a 2-arg open_shared wrapper on the Windows path."""
        from angelo_agent.worker_mirror_journal import MirrorStore
        api = SimpleNamespace(
            create=lambda path, *_a: os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)),
            close=os.close, last_error=lambda: 0, descriptor=lambda h, _f: h, invalid=-1,
        )
        real = session_journal.open_shared
        calls = []

        def recording(path, follow=True):
            calls.append((Path(path), follow))
            return real(path, follow)

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(session_journal, "_WINDOWS", True), \
                patch.object(session_journal, "_win32", return_value=api), \
                patch.object(shared_replace, "_native_bpy", None), \
                patch.object(session_journal, "open_shared", recording):
            # 1. win-2 shared_replace_callers path: SessionCollection init + save + rewrite via session_guard.
            collection = sessions.SessionCollection(folder)
            collection.save()
            chat_id = collection.active
            writer = sessions.SessionStore(folder, chat_id)
            state = writer.load()
            state["messages"].append({"role": "user", "text": "first"})
            writer.compact(state)
            # 2. win-3 worker_mirror_reads path: MirrorStore whole read (sets _tail via stat_of) then tail read.
            mirror = MirrorStore(folder, chat_id)
            mirror.hint = 0
            first_loaded = mirror.load()
            self.assertEqual(first_loaded["messages"][-1]["text"], "first")
            self.assertEqual(mirror.whole_reads, 1)
            self.assertIsNotNone(mirror._tail)
            state["messages"].append({"role": "assistant", "text": "reply"})
            writer.save(state)
            mirror.hint = writer._writer.records
            second_loaded = mirror.load()
            self.assertEqual(second_loaded["messages"][-1]["text"], "reply")
            self.assertEqual(mirror.tail_reads, 1)
        self.assertTrue(any(follow is False for _, follow in calls))

    def test_held_out_readers_refuse_a_link_where_there_is_no_flag(self):
        """Readers the fix was not developed on: each refuses the link on Windows' path, as on POSIX's."""
        os.chmod(self.target, 0o600)
        link = self.link(self.target)
        for windows in (False, True):
            with self.subTest(windows=windows), windows_path(windows):
                with self.assertRaises(OSError) as refused:
                    os.close(private_io.open_regular(link))
                self.assertEqual(refused.exception.errno, errno.ELOOP)
                self.assertIsNone(engine_link_protocol.read_record(link))
                self.assertIsNone(external_cli_protocol.read_key(link))


def replaced_at_second_look(looks, path, fresh, target, real):
    """``nofollow``'s second look, after a writer's replace of ``target`` by ``fresh``. On Windows ``os.replace``
    (``MoveFileExW``) refuses a target any handle holds open, the reader's own included though it shares delete, so
    the look is staged there instead (it sees ``fresh``) and the test's assertions still run. POSIX replaces for real."""
    if len(looks) != 2:
        return real(path)
    try:
        os.replace(fresh, target)
    except PermissionError:
        return real(fresh)
    return real(path)


class HeldFileJudgedTests(unittest.TestCase):
    """A reader that judges the file it opened judges the descriptor whose bytes it reads, never the name, which a
    writer's replace may point at another file by the second look (nofollow keeps the file seen first)."""

    @unittest.skipIf(os.name == "nt", "[environment] POSIX mode bits (Windows judges the handle's access list)")
    def test_an_app_key_is_judged_by_the_file_read_never_by_the_name(self):
        with tempfile.TemporaryDirectory() as folder:
            key, fresh = Path(folder) / "app.key", Path(folder) / "fresh.key"
            for held, named, expected in ((0o644, 0o600, None), (0o600, 0o644, bytes.fromhex("ab" * 32))):
                with self.subTest(held=oct(held), named=oct(named)):
                    key.write_text("ab" * 32, encoding="ascii")
                    os.chmod(key, held)
                    fresh.write_text("cd" * 32, encoding="ascii")
                    os.chmod(fresh, named)
                    looks, real = [], nofollow._look

                    def look(path):   # A writer replaces the key between the open and the second look.
                        looks.append(path)
                        return replaced_at_second_look(looks, path, fresh, key, real)
                    with windows_path(), patch.object(nofollow, "_look", look):
                        self.assertEqual(external_cli_protocol.read_key(key), expected)
                    self.assertEqual(len(looks), 2)


    def test_on_windows_branch_an_app_key_is_judged_by_its_handles_access_list(self):
        """Where owner ids do not exist (Windows), the key's privacy comes from the handle whose bytes are read
        (windows_private.private_descriptor): a replace between the open and the second look never lends the new
        file's verdict to the old file's bytes, either way."""
        saved = getattr(os, "geteuid", None)

        def windows_rules():   # As Windows has it: no owner ids, the access-list verdict per handle.
            if saved is not None:
                del os.geteuid
            return patch.object(external_cli_protocol.windows_private, "private_descriptor",
                                lambda fd: os.fstat(fd).st_ino == private[0])
        with tempfile.TemporaryDirectory() as folder:
            key, fresh = Path(folder) / "app.key", Path(folder) / "fresh.key"
            for held_private, expected in ((False, None), (True, bytes.fromhex("ab" * 32))):
                with self.subTest(held_private=held_private):
                    key.write_text("ab" * 32, encoding="ascii")
                    fresh.write_text("cd" * 32, encoding="ascii")
                    private = [os.stat(key if held_private else fresh).st_ino]   # The file its access list allows.
                    looks, real = [], nofollow._look

                    def look(path):   # A writer replaces the key between the open and the second look.
                        looks.append(path)
                        return replaced_at_second_look(looks, path, fresh, key, real)
                    try:
                        with windows_rules(), windows_path(), patch.object(nofollow, "_look", look):
                            self.assertEqual(external_cli_protocol.read_key(key), expected)
                    finally:
                        if saved is not None:
                            os.geteuid = saved
                    self.assertEqual(len(looks), 2)

    def test_telemetry_judges_the_file_it_read_not_only_the_name_it_looked_at(self):
        """Its single-link rule on the descriptor too: a second link made after its first look is seen."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "performance.json"
            receipt = {"status": "ok", "phases": {"total_ms": 5}}   # A receipt it keeps (telemetry.clean_receipt).
            path.write_text(json.dumps({"version": 1, "requests": [receipt]}), encoding="utf-8")
            self.assertEqual(len(telemetry.TelemetryStore(folder).receipts), 1)   # Control: it loads.
            looks, real = [], nofollow._look

            def look(name):   # Between the open and nofollow's second look, the file gains a second name.
                looks.append(name)
                if len(looks) == 2:
                    os.link(path, Path(folder) / "other.json")
                return real(name)
            with windows_path(), patch.object(nofollow, "_look", look):
                self.assertEqual(len(telemetry.TelemetryStore(folder).receipts), 0)
            self.assertEqual(len(looks), 2)
            self.assertTrue((Path(folder) / "other.json").exists(), "the second link was made: fstat judged it")


class JournalRecoveryTests(unittest.TestCase):
    """A chat's rewrite after a replace whose stat failed (``session_guard.WRITTEN``) trusts the CRC of the file it
    holds: only when that file is the one at the name. Replaced between the open and the lock, the destination is
    another writer's and is never written over (nofollow keeps the file seen first; POSIX had the same window)."""

    def test_a_replacement_between_the_open_and_the_lock_survives_a_recovery_rewrite(self):
        with tempfile.TemporaryDirectory() as folder:
            store = sessions.SessionStore(folder, str(uuid.uuid4()))
            state = store.load()
            state["messages"].append({"role": "user", "text": "first"})
            store.save(state)
            path, writer = store.path, store._writer
            writer.expected, writer.crc = session_guard.WRITTEN, zlib.crc32(path.read_bytes())
            theirs = path.read_bytes() + b"\n"   # Another writer's file, published at the name by a replace.
            real = session_journal.open_shared

            opened, locked, replaced = [], [], []

            def open_then_replaced(name, *args, **kwargs):   # Once: later opens find their file at the name.
                fd = real(name, *args, **kwargs)
                opened.append(os.fstat(fd).st_ino)
                if not replaced:
                    staged = Path(folder) / "theirs.tmp"
                    staged.write_bytes(theirs)
                    # The journal's readers share delete: the shared replace lands while one is open (Windows'
                    # POSIX-semantics rename). A volume that only has the classic rename refuses it: the window this
                    # test closes cannot open there.
                    tried = []   # The rename path of each try, in order: the last one is the refusal raised.

                    def classic(*a, real=win32_replace._classic):
                        tried.append("classic")
                        return real(*a)

                    def posix(*a, real=win32_replace._posix, **k):
                        tried.append("posix")
                        return real(*a, **k)
                    try:
                        with patch.object(win32_replace, "_classic", classic), \
                                patch.object(win32_replace, "_posix", posix):
                            shared_replace.replace(staged, path, told=False)
                    except PermissionError:
                        os.close(fd)   # Still the fixture's: closed before the refusal goes anywhere.
                        if tried[-1:] != ["classic"]:
                            raise   # Refused on the POSIX-semantics path: a failure, never an environment.
                        self.skipTest(environment_skip("this volume has only the classic rename, which refuses a "
                                                       "replace while the journal is open"))
                    replaced.append(os.stat(path).st_ino)
                return fd
            flock = getattr(session_guard.fcntl, "flock", None) if session_guard.fcntl is not None else None

            def recorded_flock(fd, operation):
                locked.append(os.fstat(fd).st_ino)
                return flock(fd, operation)
            real_destination, destination = session_guard.GuardedWriter._open_destination, []

            def recorded_destination(writer):   # What the rewrite holds once its open settles (identity_of opens too).
                fd, current, vouching = real_destination(writer)
                destination.append(os.fstat(fd).st_ino if fd is not None else None)
                return fd, current, vouching
            state["messages"].append({"role": "user", "text": "mine"})
            with patch.object(session_journal, "open_shared", open_then_replaced), \
                    patch.object(session_guard.GuardedWriter, "_open_destination", recorded_destination), \
                    patch.object(session_guard.fcntl, "flock", recorded_flock) if flock else contextlib.nullcontext(), \
                    self.assertRaises(session_guard.JournalTaken):
                store.compact(state)
            self.assertEqual(path.read_bytes(), theirs)
            # The rewrite let the replaced file go and held the replacement itself; on POSIX under that inode's lock.
            self.assertEqual(destination, [replaced[0]])
            self.assertIn(replaced[0], opened)
            if flock:
                self.assertIn(replaced[0], locked)


class JournalCreatedBehindTheOpenTests(unittest.TestCase):
    """A journal created between the rewrite's failed open and its look at the name (review r7 SHOULD 1): the rewrite
    opens and locks that file before anything is decided, so an append that locks it waits for the rewrite."""

    def test_a_journal_created_after_the_failed_open_is_opened_and_locked(self):
        with tempfile.TemporaryDirectory() as folder:
            store = sessions.SessionStore(folder, str(uuid.uuid4()))
            state = store.load()
            state["messages"].append({"role": "user", "text": "mine"})
            path, writer = store.path, store._writer
            writer.expected = session_guard.UNCLAIMED   # A first save: whatever is at the name may be written over.
            real, created, destination, locked = session_journal.open_shared, [], [], []

            def created_behind(name, *args, **kwargs):
                if not created and not os.path.exists(path):
                    path.write_bytes(b"")   # Another writer creates the journal just after this open failed.
                    created.append(os.stat(path).st_ino)
                    raise FileNotFoundError(errno.ENOENT, "no journal yet", str(path))
                return real(name, *args, **kwargs)
            flock = getattr(session_guard.fcntl, "flock", None) if session_guard.fcntl is not None else None

            def recorded_flock(fd, operation):
                locked.append(os.fstat(fd).st_ino)
                return flock(fd, operation)
            real_destination = session_guard.GuardedWriter._open_destination

            def recorded_destination(writer):
                fd, current, vouching = real_destination(writer)
                destination.append(os.fstat(fd).st_ino if fd is not None else None)
                return fd, current, vouching
            with patch.object(session_journal, "open_shared", created_behind), \
                    patch.object(session_guard.GuardedWriter, "_open_destination", recorded_destination), \
                    patch.object(session_guard.fcntl, "flock", recorded_flock) if flock else contextlib.nullcontext():
                store.compact(state)
            self.assertTrue(created, "the hook ran: the journal appeared behind the failed open")
            self.assertEqual(destination, [created[0]])   # The rewrite held the journal that appeared...
            if flock:
                self.assertIn(created[0], locked)          # ...under its lock (POSIX).
            self.assertIn(b"mine", path.read_bytes())


class WindowsLeaseTests(unittest.TestCase):
    """The chat lease's Windows open: its own name with FILE_FLAG_OPEN_REPARSE_POINT, a reparse point refused before
    anything locks or writes it. A stand-in CreateFileW opens as the real one does with that flag (the link itself)."""

    def test_the_lease_opens_its_own_name_and_refuses_a_link_before_writing(self):
        link_flags = (os.O_PATH | os.O_NOFOLLOW) if hasattr(os, "O_PATH") else getattr(os, "O_SYMLINK", 0)
        if not link_flags:
            self.skipTest(environment_skip("this host cannot open a symbolic link itself"))
        calls = []

        def create(name, _access, _share, _security, _disposition, attributes, _template):
            calls.append(attributes)
            follow = not attributes & session_lease._OPEN_REPARSE_POINT
            return os.open(name, os.O_RDWR) if follow or not os.path.islink(name) else os.open(name, link_flags)
        api = (create, os.close, lambda: 0, lambda handle, _flags: handle, -1)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "somewhere-else.txt"
            target.write_bytes(b"untouched")
            lease = make_link(self, Path(folder) / "chat.lease", target)
            with patch.object(session_lease, "_windows_api", api):
                with self.assertRaises(OSError) as refused:
                    session_lease._open_windows(lease, True)
            self.assertEqual(refused.exception.errno, errno.ELOOP)
            self.assertTrue(calls and all(flags & session_lease._OPEN_REPARSE_POINT for flags in calls))
            self.assertEqual(target.read_bytes(), b"untouched")
            plain = Path(folder) / "plain.lease"
            plain.write_bytes(b"")
            with patch.object(session_lease, "_windows_api", api):
                os.close(session_lease._open_windows(plain, True))


    @unittest.skipUnless(os.name == "nt", "[environment] the real CreateFileW lease open is Windows' alone")
    def test_on_windows_both_lease_modes_open_a_plain_lease(self):
        """Needs no privilege: recorded even where the link test below skips (no symbolic-link right)."""
        with tempfile.TemporaryDirectory() as folder:
            plain = Path(folder) / "plain.lease"
            os.close(session_lease._open_windows(plain, True))   # Made when missing.
            os.close(session_lease._open_windows(plain, False))

    @unittest.skipUnless(os.name == "nt", "[environment] the real CreateFileW lease open is Windows' alone")
    def test_on_windows_both_lease_modes_refuse_a_link(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "somewhere-else.txt"
            target.write_bytes(b"untouched")
            lease = make_link(self, Path(folder) / "chat.lease", target)
            for make in (True, False):
                with self.subTest(make=make):
                    with self.assertRaises(OSError) as refused:
                        os.close(session_lease._open_windows(lease, make))
                    self.assertEqual(refused.exception.errno, errno.ELOOP)
            self.assertEqual(target.read_bytes(), b"untouched")


if __name__ == "__main__":
    unittest.main()
