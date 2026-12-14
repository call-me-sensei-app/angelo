# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Python stand-in parity in ``script_confinement_hook`` and ``write_roots_standin``.

Covers both unit-level ``StandinWriteRoots`` semantics and end-to-end PEP 578 audit-hook enforcement in
fresh child interpreters (because ``sys.addaudithook`` is permanent per process).
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDONS = ROOT / "scripts/addons_core"
sys.path.insert(0, str(ADDONS))

import host_waits  # noqa: E402
from angelo_agent import script_confinement_paths  # noqa: E402
from angelo_agent import write_roots_policy as policy  # noqa: E402
from angelo_agent.write_roots_standin import StandinWriteRoots, outside_reason  # noqa: E402


class StandinUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.work = self.home / "work"
        self.outside = self.home / "outside"
        self.desktop = self.home / "Desktop"
        self.docs = self.home / "Documents"
        self.docs_ps = self.docs / "PowerShell"
        for d in (self.work, self.outside, self.desktop, self.docs_ps):
            d.mkdir(parents=True)
        self.checks = script_confinement_paths.make()
        self.confined_flag = [False]

        def refuse(reason, what=""):
            raise PermissionError(reason + ((" (" + what + ")") if what else ""))

        self.standin = StandinWriteRoots(
            self.checks, lambda: self.confined_flag[0], refuse, "GUARD", home=str(self.home), environ={})

    def _root(self, kind, path, recursive=True, missing=False):
        ident = None if missing else policy.stat_dir_identity(str(path))
        return (kind, str(path), recursive, ident)

    def test_set_write_roots_and_writes_refused_are_refused_while_confined(self):
        self.confined_flag[0] = True
        with self.assertRaises(PermissionError):
            self.standin.set_write_roots("c1", [self._root("workspace", self.work)])
        with self.assertRaises(PermissionError):
            self.standin.writes_refused()

    def test_judge_path_returns_outside_and_never_leaks_folder_name(self):
        self.standin.set_write_roots("c1", [self._root("workspace", self.work)])
        self.assertIsNone(self.standin.judge_path(str(self.work / "mesh.obj"), write=True, chat_id="c1"))
        self.assertEqual(self.standin.judge_path(str(self.outside / "mesh.obj"), write=True, chat_id="c1"), "outside")
        self.assertIsNone(self.standin.judge_path(str(self.outside / "mesh.obj"), write=False, chat_id="c1"))
        with self.assertRaises(PermissionError) as caught:
            self.standin.check_write(str(self.outside / "mesh.obj"), "open", self.standin.pin("c1/call-1"))
        self.assertEqual(str(caught.exception), outside_reason())
        self.assertNotIn(self.outside.name, str(caught.exception))
        (refusal,) = self.standin.writes_refused()
        self.assertEqual(refusal[1], "c1/call-1")
        self.assertEqual(refusal[2], str(self.outside))
        self.assertEqual(refusal[3], policy.stat_dir_identity(str(self.outside)))
        self.assertTrue(refusal[4])   # grantable
        self.assertTrue(refusal[5])   # recursive

    def test_pinning_narrowing_applies_immediately_widening_on_next_entry(self):
        self.standin.set_write_roots("c1", [self._root("workspace", self.work)])
        pin1 = self.standin.pin("c1/call-1")
        self.assertIsNone(self.standin.evaluate_write(str(self.work / "a.txt"), pin=pin1, record=False))

        # Widening while pin1 is active: outside stays refused for pin1, allowed for next entry (pin2).
        self.standin.set_write_roots("c1", [self._root("workspace", self.work), self._root("grant", self.outside)])
        self.assertEqual(self.standin.evaluate_write(str(self.outside / "a.txt"), pin=pin1, record=False), "outside")
        pin2 = self.standin.pin("c1/call-2")
        self.assertIsNone(self.standin.evaluate_write(str(self.outside / "a.txt"), pin=pin2, record=False))

        # Narrowing while pin2 is active: revoking self.outside applies IMMEDIATELY to pin2!
        self.standin.set_write_roots("c1", [self._root("workspace", self.work)])
        self.assertEqual(self.standin.evaluate_write(str(self.outside / "a.txt"), pin=pin2, record=False), "outside")

    def test_identity_recheck_drops_moved_or_replaced_root(self):
        target_dir = self.home / "swap_me"
        target_dir.mkdir()
        self.standin.set_write_roots("c1", [self._root("grant", target_dir)])
        pin = self.standin.pin("c1/1")
        self.assertIsNone(self.standin.evaluate_write(str(target_dir / "ok.txt"), pin=pin, record=False))

        # Rename away and recreate a different directory at the same path -> identity mismatch -> dropped!
        target_dir.rename(self.home / "moved_away")
        target_dir.mkdir()
        self.assertEqual(self.standin.evaluate_write(str(target_dir / "ok.txt"), pin=pin, record=False), "outside")

    def test_missing_folder_admitted_only_once_created_inside_recursive_root(self):
        sub_inside = self.work / "future_exports"
        sub_outside = self.outside / "future_outside"
        self.standin.set_write_roots("c1", [
            self._root("workspace", self.work, recursive=True),
            self._root("derived", sub_inside, recursive=False, missing=True),
            self._root("derived", sub_outside, recursive=False, missing=True),
        ])
        pin = self.standin.pin("c1/1")
        # Not created yet: outside missing root is refused.
        self.assertEqual(self.standin.evaluate_write(str(sub_outside / "x.txt"), pin=pin, record=False), "outside")
        sub_outside.mkdir()
        # Created outside any recursive root -> STILL refused!
        self.assertEqual(self.standin.evaluate_write(str(sub_outside / "x.txt"), pin=pin, record=False), "outside")
        # Created inside recursive root -> admitted!
        sub_inside.mkdir()
        self.assertIsNone(self.standin.evaluate_write(str(sub_inside / "x.txt"), pin=pin, record=False))

    def test_held_out_inner_rules_and_broad_base_clamping(self):
        self.standin.set_write_roots("c1", [
            self._root("workspace", self.work, recursive=True),
            self._root("document", self.docs, recursive=True),   # Broad base -> clamped non-recursive!
            self._root("grant", self.desktop, recursive=True),   # Broad base -> clamped non-recursive!
        ])
        pin = self.standin.pin("c1/edge")

        # Direct plain file in Documents / Desktop allowed; existing subfolder refused!
        self.assertIsNone(self.standin.evaluate_write(str(self.docs / "notes.txt"), pin=pin, record=False))
        self.assertIsNone(self.standin.evaluate_write(str(self.desktop / "render.png"), pin=pin, record=False))
        self.assertEqual(self.standin.evaluate_write(str(self.docs_ps / "profile.txt"), pin=pin, record=False),
                         "outside")

        # Held-out inner rules inside recursive workspace -> ALL refused & grantable=False!
        forbidden = [
            self.work / ".git" / "config",
            self.work / "nested" / ".GIT" / "HEAD",
            self.work / "GIT~1" / "config",
            self.work / ".git." / "config",
            self.work / "sub" / "pre-commit",
            self.work / "sub" / "post-checkout",
            self.work / "sub" / "fsmonitor-watchman",
            self.work / ".vscode" / "tasks.json",
            self.work / ".envrc",
            self.work / "sub" / ".\u200bhidden" / "x.txt",
            self.work / "houdini.env",
            self.work / "init_unreal.py",
            self.work / "run.sh",
            self.work / "profile.ps1",
            self.work / "helper.bat",
            self.work / "lib.dylib",
            self.work / "mod.so",
            self.work / "mod.dll",
            self.work / "macro.docm",
            self.work / "Evil.app" / "Contents",
            self.work / "script.py.",
        ]
        for path in forbidden:
            with self.subTest(path=str(path)):
                verdict = self.standin.evaluate_write(str(path), pin=pin, record=True)
                self.assertEqual(verdict, "outside")
                latest = self.standin.writes_refused()[-1]
                self.assertFalse(latest[4], f"{path} must be non-grantable")

        # POSIX execute bit & extra hard link -> refused & non-grantable.
        if os.name == "posix":
            exe_file = self.work / "binary_data"
            exe_file.write_text("hi")
            os.chmod(exe_file, 0o755)
            self.assertEqual(self.standin.evaluate_write(str(exe_file), pin=pin, record=True), "outside")
            self.assertFalse(self.standin.writes_refused()[-1][4])

            plain = self.work / "plain.txt"
            plain.write_text("hi")
            self.assertEqual(
                self.standin.evaluate_write(str(plain), event="os.chmod", pin=pin, mode=0o755, record=True),
                "outside")
            self.assertFalse(self.standin.writes_refused()[-1][4])

            src = self.outside / "target.txt"
            src.write_text("outside")
            linked = self.work / "linked.txt"
            os.link(src, linked)
            self.assertEqual(self.standin.evaluate_write(str(linked), pin=pin, record=True), "outside")
            self.assertFalse(self.standin.writes_refused()[-1][4])

        # Refusal on Desktop gives grantable=True, recursive=False!
        self.standin.set_write_roots("c2", [self._root("workspace", self.work)])
        self.assertEqual(self.standin.evaluate_write(str(self.desktop / "shot.png"), pin=self.standin.pin("c2/1")),
                         "outside")
        last = self.standin.writes_refused()[-1]
        self.assertTrue(last[4])
        self.assertFalse(last[5])

        # Refusal inside hidden/config base gives grantable=False!
        cfg_dir = self.home / ".config" / "tool"
        cfg_dir.mkdir(parents=True)
        self.assertEqual(self.standin.evaluate_write(str(cfg_dir / "a.txt"), pin=self.standin.pin("c2/2")), "outside")
        self.assertFalse(self.standin.writes_refused()[-1][4])

    def test_writes_refused_ring_buffer_keeps_last_16(self):
        self.standin.set_write_roots("c1", [self._root("workspace", self.work)])
        pin = self.standin.pin("c1/ring")
        for idx in range(20):
            folder = self.home / f"out_{idx:02d}"
            folder.mkdir()
            self.standin.evaluate_write(str(folder / "f.txt"), pin=pin, record=True)
        recorded = self.standin.writes_refused()
        self.assertEqual(len(recorded), 16)
        self.assertEqual([item[0] for item in recorded], list(range(5, 21)))

    def test_must1_windows_hidden_below_root_volume_root_and_own_root_exemption(self):
        # Simulated Windows paths: C:\ volume root and C:\Users\a\AppData are hidden; C:\work\HiddenSub is hidden.
        hidden_set = {r"c:", r"\\server\share", r"c:\users\a\appdata", r"c:\work\hiddensub", r"c:\hiddenroot"}
        attr_fn = lambda p: p.lower().rstrip("\\") in hidden_set

        # Volume root hidden attribute never blocks normal files below C:\work or \\server\share\work.
        self.assertIsNone(policy.inner_rule_refusal(
            ("sub", "out.png"), r"C:\work\sub\out.png", root_path=r"C:\work", windows=True, hidden_attr_fn=attr_fn))
        self.assertIsNone(policy.inner_rule_refusal(
            ("out.png",), r"\\server\share\work\out.png", root_path=r"\\server\share\work",
            windows=True, hidden_attr_fn=attr_fn))

        # Hidden ancestor ABOVE an own root (AppData above temp/workspace) does not block writes below the own root.
        self.assertIsNone(policy.inner_rule_refusal(
            ("job", "frame.exr"), r"C:\Users\a\AppData\Local\Temp\job\frame.exr",
            root_path=r"C:\Users\a\AppData\Local\Temp", windows=True, hidden_attr_fn=attr_fn))

        # Hidden folder strictly BELOW the matched root blocks both normal writes and removals inside it.
        self.assertEqual(policy.inner_rule_refusal(
            ("HiddenSub", "out.txt"), r"C:\work\HiddenSub\out.txt", root_path=r"C:\work",
            windows=True, hidden_attr_fn=attr_fn), "hidden")
        self.assertEqual(policy.inner_rule_refusal(
            ("HiddenSub", "Thumbs.db"), r"C:\work\HiddenSub\Thumbs.db", root_path=r"C:\work",
            windows=True, is_remove=True, hidden_attr_fn=attr_fn), "hidden")

        # Admission in StandinWriteRoots drops non-own roots with hidden ancestors (dot or Windows attr),
        # while admitting own roots (workspace, temp) even inside hidden/config ancestors.
        dot_parent = self.base / ".hidden_parent" / "proj"
        dot_parent.mkdir(parents=True)
        ws_hidden = self.base / ".hidden_parent" / "ws"
        ws_hidden.mkdir(parents=True)
        self.standin.set_write_roots("c-m1", [
            self._root("document", dot_parent),
            self._root("grant", dot_parent),
            self._root("workspace", ws_hidden),
        ])
        pin = self.standin.pin("c-m1/1")
        self.assertEqual(self.standin.evaluate_write(str(dot_parent / "a.txt"), pin=pin, record=True), "outside")
        self.assertFalse(self.standin.writes_refused()[-1][4], "hidden-ancestor folder is non-grantable")
        self.assertIsNone(self.standin.evaluate_write(str(ws_hidden / "ok.txt"), pin=pin, record=False))

    def test_must4_removable_hidden_regular_files_and_refusals(self):
        self.standin.set_write_roots("c-m4", [self._root("workspace", self.work)])
        pin = self.standin.pin("c-m4/1")
        sub = self.work / "staging"
        sub.mkdir()
        ds_store = sub / ".DS_Store"
        ds_store.write_bytes(b"finder")

        # Removing a plain hidden regular file inside a writable root is allowed; creating/changing stays refused.
        self.assertIsNone(self.standin.evaluate_write(str(ds_store), event="os.remove", pin=pin,
                                                      raw_path=str(ds_store), record=False))
        for mut_event in ("open", "os.truncate", "os.chmod", "os.rename", "os.utime"):
            self.assertEqual(self.standin.evaluate_write(str(ds_store), event=mut_event, pin=pin,
                                                         raw_path=str(ds_store), record=False), "outside", mut_event)

        # Windows hidden-attribute regular file (non-dot name) is removable on os.remove, refused on open/modify,
        # and refused when reached through a Windows reparse point (0x400) or inside a Windows-hidden folder.
        thumbs = sub / "Thumbs.db"
        thumbs.write_bytes(b"db")
        win_hidden = {str(thumbs).replace("/", "\\").lower(), str(thumbs).lower()}
        win_lstat = lambda p: os.lstat(p.replace("\\", "/")) if os.name != "nt" else os.lstat(p)
        win_standin = StandinWriteRoots(
            self.checks, lambda: False, lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
            "guard", home=str(self.home), environ={}, platform="win32",
            hidden_attr_fn=lambda p: p.lower() in win_hidden, lstat_fn=win_lstat,
        )
        win_standin.set_write_roots("c-win", [self._root("workspace", self.work)])
        win_pin = win_standin.pin("c-win/1")
        self.assertIsNone(win_standin.evaluate_write(str(thumbs), event="os.remove", pin=win_pin,
                                                     raw_path=str(thumbs), record=False))
        self.assertEqual(win_standin.evaluate_write(str(thumbs), event="open", pin=win_pin,
                                                    raw_path=str(thumbs), record=False), "outside")
        # Windows reparse point (FILE_ATTRIBUTE_REPARSE_POINT = 0x400) on leaf or intermediate folder -> refused.
        from types import SimpleNamespace
        win_dir_st = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_nlink=1, st_dev=1, st_ino=10,
                                     st_file_attributes=0x10)
        win_reparse_st = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_nlink=1, st_dev=1, st_ino=11,
                                         st_file_attributes=0x410)
        win_file_st = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_nlink=1, st_dev=1, st_ino=12,
                                      st_file_attributes=0x2)
        fake_stats = {
            r"C:\work": win_dir_st,
            r"C:\work\junc": win_reparse_st,
            r"C:\work\junc\Thumbs.db": win_file_st,
            r"C:\work\Thumbs.db": win_file_st,
        }
        self.assertIsNone(policy.inner_rule_refusal(
            ("Thumbs.db",), r"C:\work\Thumbs.db", root_path=r"C:\work", root_id=(1, 10),
            raw_path=r"C:\work\Thumbs.db", is_remove=True, windows=True,
            hidden_attr_fn=lambda p: p.lower().endswith("thumbs.db"),
            lstat_fn=lambda p: fake_stats[p]))
        self.assertEqual(policy.inner_rule_refusal(
            ("junc", "Thumbs.db"), r"C:\work\junc\Thumbs.db", root_path=r"C:\work", root_id=(1, 10),
            raw_path=r"C:\work\junc\Thumbs.db", is_remove=True, windows=True,
            hidden_attr_fn=lambda p: p.lower().endswith("thumbs.db"),
            lstat_fn=lambda p: fake_stats[p]), "hidden")

        # Refused cases for MUST-4: .git file, non-hidden code file, executable, hard link,
        # hidden parent folder, outside root, missing file, symlink leaf, and symlinked directory ancestor.
        gitfile = sub / ".git"
        gitfile.write_text("gitdir: ../real")
        self.assertEqual(self.standin.evaluate_write(str(gitfile), event="os.remove", pin=pin,
                                                     raw_path=str(gitfile), record=False), "outside")
        non_hidden_code = sub / "evil.py"
        non_hidden_code.write_text("x")
        self.assertEqual(self.standin.evaluate_write(str(non_hidden_code), event="os.remove", pin=pin,
                                                     raw_path=str(non_hidden_code), record=False), "outside")
        # Creating, modifying, AND removing hidden code-suffix files (.env, .hidden.py, .hidden.nu) stay refused!
        for hidden_name in (".env", ".hidden.py", ".hidden.sh", ".hidden.nu"):
            hf = sub / hidden_name
            hf.write_text("x")
            self.assertEqual(self.standin.evaluate_write(str(hf), event="open", pin=pin,
                                                         raw_path=str(hf), record=False), "outside", hidden_name)
            self.assertEqual(self.standin.evaluate_write(str(hf), event="os.remove", pin=pin,
                                                         raw_path=str(hf), record=False), "outside", hidden_name)

        if os.name == "posix":
            exec_dot = sub / ".runme"
            exec_dot.write_text("bin")
            os.chmod(exec_dot, 0o755)
            self.assertEqual(self.standin.evaluate_write(str(exec_dot), event="os.remove", pin=pin,
                                                         raw_path=str(exec_dot), record=False), "outside")

            plain = sub / "plain.txt"
            plain.write_text("data")
            hard_dot = sub / ".hard_dot"
            os.link(plain, hard_dot)
            self.assertEqual(self.standin.evaluate_write(str(hard_dot), event="os.remove", pin=pin,
                                                         raw_path=str(hard_dot), record=False), "outside")

            # Hidden symlink leaf pointing to a normal file inside work -> refused on os.remove AND open.
            sym_dot = sub / ".sym_dot"
            os.symlink(plain, sym_dot)
            self.assertEqual(self.standin.evaluate_write(str(plain), event="os.remove", pin=pin,
                                                         raw_path=str(sym_dot), record=False), "outside")
            self.assertEqual(self.standin.evaluate_write(str(plain), event="open", pin=pin,
                                                         raw_path=str(sym_dot), record=False), "outside")

            # Hidden regular file reached through a symlinked directory -> refused on os.remove.
            link_dir = self.work / "link_staging"
            os.symlink(sub, link_dir)
            self.assertEqual(self.standin.evaluate_write(str(ds_store), event="os.remove", pin=pin,
                                                         raw_path=str(link_dir / ".DS_Store"), record=False), "outside")

        # Parent folder still judged: hidden parent dir -> refused on os.remove and rmdir.
        hidden_dir = sub / ".hidden_sub"
        hidden_dir.mkdir()
        in_hidden = hidden_dir / ".DS_Store"
        in_hidden.write_bytes(b"nested")
        self.assertEqual(self.standin.evaluate_write(str(in_hidden), event="os.remove", pin=pin,
                                                     raw_path=str(in_hidden), record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(str(hidden_dir), event="os.rmdir", pin=pin,
                                                     raw_path=str(hidden_dir), record=False), "outside")

        # Outside root -> refused even on os.remove of a plain .DS_Store.
        out_ds = self.outside / ".DS_Store"
        out_ds.write_bytes(b"outside")
        self.assertEqual(self.standin.evaluate_write(str(out_ds), event="os.remove", pin=pin,
                                                     raw_path=str(out_ds), record=False), "outside")

        # Missing hidden file -> refused on os.remove.
        self.assertEqual(self.standin.evaluate_write(str(sub / ".does_not_exist"), event="os.remove", pin=pin,
                                                     raw_path=str(sub / ".does_not_exist"), record=False), "outside")

    def test_must7_platform_native_open_flags_allow_nonblocking_reads_and_refuse_writes(self):
        # Running platform: O_RDONLY | O_NONBLOCK and O_RDONLY | O_NOFOLLOW are reads, never writes.
        ro = getattr(os, "O_RDONLY", 0)
        self.assertFalse(self.standin.flags_write(ro))
        if hasattr(os, "O_NONBLOCK"):
            self.assertFalse(self.standin.flags_write(ro | os.O_NONBLOCK))
        if hasattr(os, "O_NOFOLLOW"):
            self.assertFalse(self.standin.flags_write(ro | os.O_NOFOLLOW))
        self.assertTrue(self.standin.flags_write(os.O_WRONLY))
        self.assertTrue(self.standin.flags_write(os.O_RDWR))
        self.assertTrue(self.standin.flags_write(ro | os.O_CREAT))
        self.assertTrue(self.standin.flags_write(ro | os.O_TRUNC))
        # Simulated Linux flags where O_NONBLOCK == 0x800 (previously overlapped hard-coded WRITE_FLAGS!).
        linux_standin = StandinWriteRoots(
            self.checks, lambda: False, lambda r, w="": None, "guard", home=str(self.home), environ={})
        linux_standin._o_accmode, linux_standin._o_waccess = 0x3, (1, 2)
        linux_standin._o_creat, linux_standin._o_wmod = 0x40, (0x40 | 0x200 | 0x400)
        self.assertFalse(linux_standin.flags_write(0x0 | 0x800), "Linux O_RDONLY | O_NONBLOCK must be a read")
        self.assertTrue(linux_standin.flags_write(0x1 | 0x800), "Linux O_WRONLY | O_NONBLOCK must be a write")
        self.assertTrue(linux_standin.flags_write(0x0 | 0x200), "Linux O_RDONLY | O_TRUNC must be a write")
        self.assertTrue(linux_standin.flags_write(0x0 | 0x40), "Linux O_RDONLY | O_CREAT must be a write")

    def test_must5_clear_write_roots_permanently_invalidates_live_pins(self):
        lib = self.home / "SharedLib"
        lib.mkdir()
        self.standin.set_write_roots("", [self._root("library", lib)])
        self.standin.set_write_roots("c-m5", [self._root("workspace", self.work)])
        pin = self.standin.pin("c-m5/1")
        self.assertIsNone(self.standin.evaluate_write(str(self.work / "a.txt"), pin=pin, record=False))
        self.assertIsNone(self.standin.evaluate_write(str(lib / "a.txt"), pin=pin, record=False))
        # Unconditional teardown drops all snapshots and permanently invalidates live pins.
        self.standin.clear_write_roots()
        self.assertEqual(self.standin.evaluate_write(str(self.work / "b.txt"), pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(str(lib / "b.txt"), pin=pin, record=False), "outside")
        # Even after re-publishing shared/chat roots (re-enable), the pre-teardown pin stays refused!
        self.standin.set_write_roots("", [self._root("library", lib)])
        self.standin.set_write_roots("c-m5", [self._root("workspace", self.work)])
        self.assertEqual(self.standin.evaluate_write(str(self.work / "c.txt"), pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(str(lib / "c.txt"), pin=pin, record=False), "outside")
        # A fresh pin created after re-enable works normally.
        pin_fresh = self.standin.pin("c-m5/2")
        self.assertIsNone(self.standin.evaluate_write(str(self.work / "d.txt"), pin=pin_fresh, record=False))
        self.assertIsNone(self.standin.evaluate_write(str(lib / "d.txt"), pin=pin_fresh, record=False))

    def test_r5_must1_and_must3_main_live_validation_and_job_scoped_background_writers(self):
        """r5 MUST 1 + MUST 3: main thread validates live; background jobs keep job-start verified roots."""
        derived_keep = self.home / "DerivedKeep"
        derived_stale = self.home / "DerivedStale"
        lib_dir = self.home / "LiveLib"
        for d in (derived_keep, derived_stale, lib_dir):
            d.mkdir()
        live_state = {
            ("derived", str(derived_keep)): True,
            ("derived", str(derived_stale)): False,  # Already stale before job starts.
            ("library", str(lib_dir)): True,
        }
        self.standin.set_live_verifier(lambda kind, path: bool(live_state.get((kind, path), False)))
        self.addCleanup(self.standin.set_live_verifier, None)
        self.standin.set_write_roots("", [self._root("library", lib_dir)])
        self.standin.set_write_roots("c-bg", [
            self._root("workspace", self.work),
            self._root("derived", derived_keep, False),
            self._root("derived", derived_stale, False),
        ])
        pin = self.standin.pin("c-bg/1")

        # Main thread validate-on-use (MUST 1): live derived/lib allowed, stale derived refused immediately!
        self.assertIsNone(self.standin.evaluate_write(str(derived_keep / "a.png"), pin=pin, record=False))
        self.assertIsNone(self.standin.evaluate_write(str(lib_dir / "a.blend"), pin=pin, record=False))
        self.assertEqual(self.standin.evaluate_write(str(derived_stale / "stale.png"), pin=pin, record=False), "outside")

        # Freeze job-scoped roots on main thread at job start: keeps ONLY currently verified roots.
        job_pin = self.standin.freeze_job_pin(pin)
        self.assertTrue(job_pin.job_scoped)

        # Unrelated edit + mid-job revocation of derived_keep & lib_dir on main thread:
        live_state[("derived", str(derived_keep))] = False
        live_state[("library", str(lib_dir))] = False

        # Background worker thread MUST STILL succeed on its job-start roots (MUST 3), while staying confined!
        worker_results = {}

        def _worker():
            worker_results["keep"] = self.standin.evaluate_write(
                str(derived_keep / "job_out.png"), pin=job_pin, record=False)
            worker_results["lib"] = self.standin.evaluate_write(
                str(lib_dir / "job_asset.blend"), pin=job_pin, record=False)
            worker_results["ws"] = self.standin.evaluate_write(
                str(self.work / "job_ws.txt"), pin=job_pin, record=False)
            worker_results["stale_at_start"] = self.standin.evaluate_write(
                str(derived_stale / "nope.png"), pin=job_pin, record=False)
            worker_results["outside"] = self.standin.evaluate_write(
                str(self.outside / "escape.txt"), pin=job_pin, record=False)

        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=host_waits.CAP_S)
        self.assertEqual(worker_results["keep"], None, "mid-job revocation/edits must NOT block running job")
        self.assertEqual(worker_results["lib"], None, "job-start verified library stays writable for job lifetime")
        self.assertEqual(worker_results["ws"], None)
        self.assertEqual(worker_results["stale_at_start"], "outside",
                         "roots already stale at job start MUST NOT enter the job pin")
        self.assertEqual(worker_results["outside"], "outside", "job pin must remain strictly confined")

        # Next main-thread decision immediately enforces the mid-job revocation!
        self.assertEqual(self.standin.evaluate_write(str(derived_keep / "after.png"), pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(str(lib_dir / "after.blend"), pin=pin, record=False), "outside")
        self.assertIsNone(self.standin.evaluate_write(str(self.work / "still_ok.txt"), pin=pin, record=False))

        # Person-started job pin (pin=None) freezes verified roots across chats and skips stale ones.
        live_state[("derived", str(derived_keep))] = True
        person_job = self.standin.freeze_job_pin(None)
        self.assertTrue(person_job.job_scoped and person_job.person_job)
        live_state[("derived", str(derived_keep))] = False
        self.assertIsNone(self.standin.evaluate_write(str(derived_keep / "p.png"), pin=person_job, record=False))
        self.assertEqual(self.standin.evaluate_write(str(derived_stale / "p.png"), pin=person_job, record=False), "outside")

        # MUST 2: an unfrozen non-main thread MUST NOT bypass live validation for derived/library roots,
        # and freezing off the main thread fails closed on derived/library roots while keeping workspace.
        live_state[("derived", str(derived_keep))] = True
        unfrozen_results = {}

        def _unfrozen_worker():
            unfrozen_results["derived"] = self.standin.evaluate_write(
                str(derived_keep / "bypass.png"), pin=pin, record=False)
            unfrozen_results["ws"] = self.standin.evaluate_write(
                str(self.work / "worker_ws.txt"), pin=pin, record=False)
            off_main_pin = self.standin.freeze_job_pin(pin)
            unfrozen_results["off_main_frozen_derived"] = self.standin.evaluate_write(
                str(derived_keep / "off_main.png"), pin=off_main_pin, record=False)
            unfrozen_results["off_main_frozen_ws"] = self.standin.evaluate_write(
                str(self.work / "off_main_ws.txt"), pin=off_main_pin, record=False)

        t2 = threading.Thread(target=_unfrozen_worker)
        t2.start()
        t2.join(timeout=host_waits.CAP_S)
        self.assertEqual(unfrozen_results["derived"], "outside")
        self.assertIsNone(unfrozen_results["ws"])
        self.assertEqual(unfrozen_results["off_main_frozen_derived"], "outside")
        self.assertIsNone(unfrozen_results["off_main_frozen_ws"])

    def test_null_device_content_write_allowed_while_remove_and_metadata_refused(self):
        self.standin.set_write_roots("c-null", [self._root("workspace", self.work)])
        pin = self.standin.pin("c-null/1")
        devnull = os.devnull
        self.assertIsNone(self.standin.evaluate_write(devnull, event="open", pin=pin, record=False))
        self.assertIsNone(self.standin.evaluate_write(devnull, event="os.open", pin=pin, record=False))
        self.assertEqual(self.standin.evaluate_write(devnull, event="os.remove", pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(devnull, event="os.chmod", pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(devnull, event="os.link", pin=pin, record=False), "outside")
        if os.name == "posix":
            link = self.work / "null_link"
            link.symlink_to("/dev/null")
            self.assertEqual(
                self.standin.evaluate_write("/dev/null", event="open", pin=pin, raw_path=str(link), record=False),
                "outside")
        # Python 3.13 NamedTemporaryFile calls _io.open(dir, "w+b", opener=opener) on the work root itself.
        self.assertIsNone(self.standin.evaluate_write(str(self.work), event="open", pin=pin, record=False))
        self.assertEqual(self.standin.evaluate_write(str(self.outside), event="open", pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(str(self.work), event="os.rmdir", pin=pin, record=False), "outside")
        self.assertEqual(self.standin.evaluate_write(str(self.work), event="os.chmod", pin=pin, record=False), "outside")


_SUBPROCESS_DRIVER = r"""
import json, os, sys
from pathlib import Path

root = Path(sys.argv[1])
work = Path(sys.argv[2])
sys.path.insert(0, str(root / "scripts/addons_core"))
from angelo_agent import script_confinement as sc
from angelo_agent import write_roots_policy as policy

home = work / "home"
ws_a = work / "ws_a"
ws_b = work / "ws_b"
ext = home / "exports"
for d in (home, ws_a, ws_b, ext):
    d.mkdir(parents=True, exist_ok=True)
policy._HOME = str(home)
policy._ENVIRON = {}

sc.install(private=(), write_only=(), trusted=[sys.prefix, sys.base_prefix, str(root / "scripts/addons_core")])
hook = sc._hook
hook["set_write_roots"]("chat-a", [("workspace", str(ws_a), True, policy.stat_dir_identity(str(ws_a)))])
hook["set_write_roots"]("chat-b", [("workspace", str(ws_b), True, policy.stat_dir_identity(str(ws_b)))])

def run_in(chat_id, code, extra=None):
    ns = {"WS_A": str(ws_a), "WS_B": str(ws_b), "EXT": str(ext), **(extra or {})}
    try:
        sc.run_confined(code, ns, None, chat_id + "/call-1")
        return {"ok": True, "ns_out": ns.get("out")}
    except sc.ScriptConfined as err:
        return {"ok": False, "reason": sc.reason_of(err), "text": str(err), "what": getattr(err, "what", "")}

res = {}
res["ws_a_write"] = run_in("chat-a", 'open(WS_A + "/ok.txt", "w").write("yes")')
res["ext_before_grant"] = run_in("chat-a", 'open(EXT + "/bad.txt", "w").write("no")')
res["code_suffix_in_ws"] = run_in("chat-a", 'open(WS_A + "/evil.py", "w").write("1")')
res["git_in_ws"] = run_in("chat-a", 'import os; os.mkdir(WS_A + "/.git")')
res["set_roots_confined"] = run_in("chat-a", 'HOOK["set_write_roots"]("chat-a", [])', {"HOOK": hook})
res["refusals_before_grant"] = hook["writes_refused"]()

# Defer a callback while ws_a + ext are granted, then revoke ext before firing the callback!
hook["set_write_roots"]("chat-a", [
    ("workspace", str(ws_a), True, policy.stat_dir_identity(str(ws_a))),
    ("grant", str(ext), True, policy.stat_dir_identity(str(ext))),
])
res["ext_after_grant_a"] = run_in("chat-a", 'open(EXT + "/good.txt", "w").write("ok")')
res["ext_stays_refused_b"] = run_in("chat-b", 'open(EXT + "/other.txt", "w").write("no")')

callbacks = []
run_in("chat-a", 'CB.append(DEFER(lambda: open(EXT + "/deferred.txt", "w").write("late")))',
       {"CB": callbacks, "DEFER": sc.defer})
# Revoke ext immediately before deferred callback runs -> narrowing applies immediately!
hook["set_write_roots"]("chat-a", [("workspace", str(ws_a), True, policy.stat_dir_identity(str(ws_a)))])
try:
    callbacks[0]()
    res["deferred_after_revoke"] = {"ok": True}
except sc.ScriptConfined as err:
    res["deferred_after_revoke"] = {"ok": False, "text": str(err)}

# Also test os.open with execute bit on POSIX.
if os.name == "posix":
    res["os_open_exec"] = run_in(
        "chat-a", 'import os; fd = os.open(WS_A + "/runme", os.O_WRONLY | os.O_CREAT, 0o755); os.close(fd)')

# Live PEP 578 MUST-4 tests: removing plain hidden regular files & shutil.rmtree vs refused hidden mutations.
import shutil
stage_ok = ws_a / "stage_ok"
(stage_ok / "nested").mkdir(parents=True)
(stage_ok / ".DS_Store").write_bytes(b"finder")
(stage_ok / "nested" / ".keep").write_bytes(b"k")
(stage_ok / "nested" / "mesh.obj").write_text("v 0 0 0\n")
single_dot = ws_a / ".single_tmp"
single_dot.write_bytes(b"tmp")
keep_dot = ws_a / ".keep_ro"
keep_dot.write_bytes(b"stay")
git_file = ws_a / ".git"
git_file.write_text("gitdir: ../x")
hidden_py = ws_a / ".hidden.py"
hidden_py.write_text("print(1)")
hidden_env = ws_a / ".env"
hidden_env.write_text("SECRET=1")
hidden_dir = ws_a / ".hidden_dir"
hidden_dir.mkdir()
(hidden_dir / "file.txt").write_text("secret")

res["remove_hidden_file"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.single_tmp")')
res["rmtree_with_hidden_files"] = run_in("chat-a", 'import shutil; shutil.rmtree(WS_A + "/stage_ok")')
res["stage_ok_gone"] = not stage_ok.exists()
res["write_hidden_refused"] = run_in("chat-a", 'open(WS_A + "/.keep_ro", "w").write("mut")')
res["create_hidden_refused"] = run_in("chat-a", 'open(WS_A + "/.new_dot", "w").write("new")')
res["rename_onto_hidden_refused"] = run_in("chat-a", 'import os; os.rename(WS_A + "/ok.txt", WS_A + "/.keep_ro")')
res["remove_gitfile_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.git")')
res["remove_hidden_py_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.hidden.py")')
res["remove_hidden_env_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.env")')
res["rmtree_hidden_dir_refused"] = run_in("chat-a", 'import shutil; shutil.rmtree(WS_A + "/.hidden_dir")')
if os.name == "posix":
    exec_dot = ws_a / ".exec_dot"
    exec_dot.write_text("bin")
    os.chmod(exec_dot, 0o755)
    hard_dot = ws_a / ".hard_dot"
    os.link(ws_a / "ok.txt", hard_dot)
    sym_dot = ws_a / ".sym_dot"
    os.symlink(ws_a / "ok.txt", sym_dot)
    real_sub = ws_a / "real_sub"
    real_sub.mkdir()
    (real_sub / ".DS_Store").write_bytes(b"x")
    os.symlink(real_sub, ws_a / "link_sub")
    res["remove_exec_dot_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.exec_dot")')
    res["remove_hard_dot_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.hard_dot")')
    res["remove_sym_dot_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/.sym_dot")')
    res["remove_via_link_dir_refused"] = run_in("chat-a", 'import os; os.remove(WS_A + "/link_sub/.DS_Store")')
    # Live MUST-7: nonblocking read of an outside plain file succeeds while write/truncate to same file is refused!
    ref_file = ext / "reference_readonly.txt"
    ref_file.write_text("read-me")
    res["nonblock_read_outside"] = run_in(
        "chat-a",
        'import os; fd = os.open(EXT + "/reference_readonly.txt", os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)); '
        'out = os.read(fd, 16).decode(); os.close(fd)')
    res["write_same_outside_refused"] = run_in(
        "chat-a", 'import os; fd = os.open(EXT + "/reference_readonly.txt", os.O_WRONLY); os.close(fd)')
    res["trunc_same_outside_refused"] = run_in(
        "chat-a", 'import os; fd = os.open(EXT + "/reference_readonly.txt", os.O_RDONLY | os.O_TRUNC); os.close(fd)')

print(json.dumps(res))
"""


class StandinAuditHookSubprocessTests(unittest.TestCase):
    def test_live_python_audit_hook_enforces_allow_list_inner_rules_pinning_and_cross_chat(self):
        with tempfile.TemporaryDirectory(prefix="write-roots-hook-") as tmp:
            done = subprocess.run(
                [sys.executable, "-I", "-c", _SUBPROCESS_DRIVER, str(ROOT), tmp],
                capture_output=True, text=True, timeout=60, cwd=tmp,
            )
            self.assertEqual(done.returncode, 0, done.stdout[-2000:] + "\n" + done.stderr[-2000:])
            res = json.loads(done.stdout.strip().splitlines()[-1])

        self.assertTrue(res["ws_a_write"]["ok"], res["ws_a_write"])
        self.assertFalse(res["ext_before_grant"]["ok"], res["ext_before_grant"])
        self.assertEqual(res["ext_before_grant"]["what"], "")
        self.assertNotIn("exports", res["ext_before_grant"]["text"])
        self.assertFalse(res["code_suffix_in_ws"]["ok"])
        self.assertFalse(res["git_in_ws"]["ok"])
        self.assertFalse(res["set_roots_confined"]["ok"])
        self.assertTrue(res["ext_after_grant_a"]["ok"], res["ext_after_grant_a"])
        self.assertFalse(res["ext_stays_refused_b"]["ok"], res["ext_stays_refused_b"])
        self.assertFalse(res["deferred_after_revoke"]["ok"], res["deferred_after_revoke"])
        if os.name == "posix":
            self.assertFalse(res["os_open_exec"]["ok"], res["os_open_exec"])

        # Live MUST-4 checks.
        self.assertTrue(res["remove_hidden_file"]["ok"], res["remove_hidden_file"])
        self.assertTrue(res["rmtree_with_hidden_files"]["ok"], res["rmtree_with_hidden_files"])
        self.assertTrue(res["stage_ok_gone"])
        self.assertFalse(res["write_hidden_refused"]["ok"], res["write_hidden_refused"])
        self.assertFalse(res["create_hidden_refused"]["ok"], res["create_hidden_refused"])
        self.assertFalse(res["rename_onto_hidden_refused"]["ok"], res["rename_onto_hidden_refused"])
        self.assertFalse(res["remove_gitfile_refused"]["ok"], res["remove_gitfile_refused"])
        self.assertFalse(res["remove_hidden_py_refused"]["ok"], res["remove_hidden_py_refused"])
        self.assertFalse(res["remove_hidden_env_refused"]["ok"], res["remove_hidden_env_refused"])
        self.assertFalse(res["rmtree_hidden_dir_refused"]["ok"], res["rmtree_hidden_dir_refused"])
        if os.name == "posix":
            self.assertFalse(res["remove_exec_dot_refused"]["ok"], res["remove_exec_dot_refused"])
            self.assertFalse(res["remove_hard_dot_refused"]["ok"], res["remove_hard_dot_refused"])
            self.assertFalse(res["remove_sym_dot_refused"]["ok"], res["remove_sym_dot_refused"])
            self.assertFalse(res["remove_via_link_dir_refused"]["ok"], res["remove_via_link_dir_refused"])
            self.assertTrue(res["nonblock_read_outside"]["ok"], res["nonblock_read_outside"])
            self.assertEqual(res["nonblock_read_outside"]["ns_out"], "read-me")
            self.assertFalse(res["write_same_outside_refused"]["ok"], res["write_same_outside_refused"])
            self.assertFalse(res["trunc_same_outside_refused"]["ok"], res["trunc_same_outside_refused"])

        # Refusal ring recorded both grantable (exports) and non-grantable (evil.py, .git).
        refusals = res["refusals_before_grant"]
        self.assertTrue(any(r[2].endswith("exports") and r[4] is True and r[5] is True for r in refusals), refusals)
        self.assertTrue(any(r[4] is False for r in refusals), refusals)


if __name__ == "__main__":
    unittest.main()
