# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The shared browser and derived-file claim from Pixel Art review r1 part C, without Blender.

Coverage limit: real NTFS junctions, cloud-provider placeholders, and real NTFS path-vs-handle
``st_ctime_ns`` / ``st_birthtime_ns`` divergence (CPython 3.13 ``win32_xstat`` vs ``_Py_fstat_noraise``)
are exercised via host stand-ins rather than real NTFS on disk.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import importlib
import os
import stat
import sys
import tempfile
import types
import unittest
from collections import OrderedDict
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from angelo_agent import clip_paths, owned_paths, shared_replace, sibling_files  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_operator import stand_in  # noqa: E402


class Properties(SimpleNamespace):
    def as_pointer(self):
        return id(self)


class _StatProxy:
    """Stand-in ``os.stat_result`` overriding selected attributes while delegating the rest."""

    def __init__(self, info, **overrides):
        self._info = info
        self._overrides = overrides

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._info, name)


def _load_pixel_art_export(stack):
    """Import real ``pixel_art_export`` without Blender, restoring ``sys.modules`` and ``angelo_agent`` on exit."""
    before_sys = dict(sys.modules)
    before_attrs = dict(vars(angelo_agent))

    def restore():
        for key in list(sys.modules):
            if key not in before_sys:
                sys.modules.pop(key, None)
            elif sys.modules[key] is not before_sys[key]:
                sys.modules[key] = before_sys[key]
        for key, value in list(vars(angelo_agent).items()):
            if key not in before_attrs:
                delattr(angelo_agent, key)
            elif value is not before_attrs[key]:
                setattr(angelo_agent, key, before_attrs[key])

    stack.callback(restore)

    def stub_module(name, **attrs):
        mod = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        return mod

    bpy_props = SimpleNamespace(
        StringProperty=lambda **kwargs: kwargs,
        IntProperty=lambda **kwargs: kwargs,
        BoolProperty=lambda **kwargs: kwargs,
    )
    bpy_types = SimpleNamespace(Operator=type("Operator", (), {}))
    bpy_path = SimpleNamespace(abspath=os.path.abspath)
    bpy_mod = stub_module("bpy", types=bpy_types, props=bpy_props, path=bpy_path)
    io_utils = stub_module("bpy_extras.io_utils", ExportHelper=type("ExportHelper", (), {}))
    bpy_extras = stub_module("bpy_extras", io_utils=io_utils)
    mathutils = stub_module("mathutils", Color=type("Color", (), {}))
    pixel_art_stub = stub_module("angelo_agent.pixel_art", pixel_image=lambda _obj: (None, None),
                                 bound_uv_map=lambda _obj, _node: None)
    pixel_art_ui_stub = stub_module("angelo_agent.pixel_art_ui", _receipt=lambda *_a, **_kw: None)
    for key, mod in (
        ("bpy", bpy_mod),
        ("bpy_extras", bpy_extras),
        ("bpy_extras.io_utils", io_utils),
        ("mathutils", mathutils),
        ("angelo_agent.pixel_art", pixel_art_stub),
        ("angelo_agent.pixel_art_ui", pixel_art_ui_stub),
    ):
        sys.modules[key] = mod
    sys.modules.pop("angelo_agent.pixel_art_export_io", None)
    sys.modules.pop("angelo_agent.pixel_art_export", None)
    px = importlib.import_module("angelo_agent.pixel_art_export")
    # Provide deterministic RGBA texels without Blender's native _angelo_texels C module.
    texels = np.array(
        [[[0.2, 0.4, 0.6, 1.0], [0.8, 0.1, 0.3, 1.0]],
         [[0.1, 0.9, 0.2, 1.0], [0.5, 0.5, 0.5, 1.0]]],
        dtype=np.float32,
    )
    stack.enter_context(mock.patch.object(px.pixel_art_colour, "read_pixels", return_value=texels))
    return px


class SiblingFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.png = self.folder / "tiles.PNG"
        self.palette = self.folder / "tiles.gpl"
        self.picked = sibling_files.observe(self.png)
        self.enterContext(mock.patch.object(sibling_files, "_MADE", OrderedDict()))

    def claim(self, path=None, approved=()):
        return sibling_files.claim(self.picked, [self.palette if path is None else path], approved)[0]

    def test_a_missing_sibling_is_created_exclusively_and_filled_through_that_descriptor(self):
        with mock.patch.object(owned_paths, "vouch", side_effect=AssertionError("claim never vouches")):
            entry = self.claim()
            self.assertIsNone(entry.file)
            self.assertFalse(self.palette.exists())
            fd, reservation = sibling_files.reserve(entry, self.picked)
        moved = self.folder / "moved.gpl"
        with os.fdopen(fd, "wb") as out:
            self.palette.rename(moved)
            self.palette.write_bytes(b"the person's replacement")
            out.write(b"the export")
        with self.assertRaises(sibling_files.EntryChanged):
            reservation.entry()
        reservation.remove()
        self.assertEqual(self.palette.read_bytes(), b"the person's replacement")
        self.assertEqual(moved.read_bytes(), b"the export")

    def test_exclusive_open_refuses_an_entry_arriving_after_the_last_lookup(self):
        real_open = sibling_files._open_new
        alias = self.palette.with_suffix(".GPL")
        alias.touch()
        same_entry = self.palette.exists()
        alias.unlink()
        # Exercise the real volume's name matching, holding the exact-name case on a case-sensitive volume.
        for path in (self.palette, alias) if same_entry else (self.palette,):
            with self.subTest(name=path.name):
                entry = self.claim()

                def arrive(*args):
                    path.write_bytes(b"arrived at the exclusive open")
                    return real_open(*args)

                with mock.patch.object(sibling_files, "_open_new", side_effect=arrive), \
                        self.assertRaises(sibling_files.EntryChanged):
                    sibling_files.reserve(entry, self.picked)
                self.assertEqual(path.read_bytes(), b"arrived at the exclusive open")
                path.unlink()

    def test_a_user_hard_link_is_not_the_created_entry_even_when_the_original_name_is_removed(self):
        fd, reservation = sibling_files.reserve(self.claim(), self.picked)
        os.close(fd)
        sibling_files.remember(reservation.entry())
        self.assertIsNotNone(self.claim().file)   # The original entry can be used again.
        alias = self.folder / "handmade.gpl"
        os.link(self.palette, alias)
        for removed in (False, True):
            if removed:
                self.palette.unlink()
            with self.subTest(removed=removed), self.assertRaises(sibling_files.ReplaceUnconfirmed):
                self.claim(alias)

    def test_a_user_edit_to_a_previously_generated_palette_requires_new_consent(self):
        fd, reservation = sibling_files.reserve(self.claim(), self.picked)
        with os.fdopen(fd, "wb") as out:
            out.write(b"generated")
        sibling_files.remember(reservation.entry())
        self.palette.write_bytes(b"an edited palette")
        with self.assertRaises(sibling_files.ReplaceUnconfirmed):
            self.claim()

    def test_links_and_folders_are_ineligible_for_consent(self):
        target = self.folder / "elsewhere.txt"
        target.write_bytes(b"kept")
        self.palette.symlink_to(target)
        self.assertEqual(sibling_files.to_replace([self.palette]), [])
        with self.assertRaises(sibling_files.NotAFile):
            self.claim(approved=[str(self.palette)])
        self.palette.unlink()
        self.palette.mkdir()
        with self.assertRaises(sibling_files.NotAFile):
            self.claim()
        self.assertEqual(target.read_bytes(), b"kept")

    def test_windows_reparse_points_are_classified_with_other_non_files_and_break_verification(self):
        """Windows sets FILE_ATTRIBUTE_REPARSE_POINT on both name surrogates (symlinks, junctions) and data reparse
        points (cloud-provider placeholders, CPython tag-0 resolved data reparse points): only name surrogates are
        non-regular and break verify()/Reservation, while data reparse points with S_IFREG stay ordinary files."""
        folder = self.folder / "dir.gpl"
        folder.mkdir()
        target = self.folder / "elsewhere.txt"
        target.write_bytes(b"kept")
        link = self.folder / "link.gpl"
        link.symlink_to(target)
        surrogate = self.folder / "surrogate.gpl"
        surrogate.write_bytes(b"name surrogate with S_IFREG")
        junction = self.folder / "junction.gpl"
        junction.mkdir()
        placeholder = self.folder / "cloud.gpl"
        placeholder.write_bytes(b"placeholder")
        resolved = self.folder / "resolved.gpl"
        resolved.write_bytes(b"resolved data reparse")
        normal = self.folder / "normal.gpl"
        normal.write_bytes(b"regular")
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        directory = getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0x10)
        meta = {
            os.path.abspath(link): (reparse, 0xA000000C),             # IO_REPARSE_TAG_SYMLINK (name surrogate)
            os.path.abspath(surrogate): (reparse, 0xA000000C),        # name surrogate even with S_IFREG
            os.path.abspath(junction): (reparse | directory, 0xA0000003),  # IO_REPARSE_TAG_MOUNT_POINT (junction)
            os.path.abspath(placeholder): (reparse, 0x9000101A),      # IO_REPARSE_TAG_CLOUD_1 (placeholder)
            os.path.abspath(resolved): (reparse, 0),                  # CPython resolved data reparse (tag 0)
        }
        real_lstat = os.lstat

        class WinStat:
            def __init__(self, info, attributes, reparse_tag):
                self._info = info
                self.st_file_attributes = attributes
                self.st_reparse_tag = reparse_tag

            def __getattr__(self, name):
                return getattr(self._info, name)

        def windows_lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            entry = meta.get(os.path.abspath(os.fspath(path)))
            if entry is not None:
                return WinStat(info, *entry)
            return info

        props = Properties(filepath=str(self.png), format="FBX")
        with mock.patch.object(os, "lstat", side_effect=windows_lstat):
            self.assertEqual(
                sibling_files.to_replace([folder, link, surrogate, junction, placeholder, resolved, normal]),
                [str(placeholder), str(resolved), str(normal)],
            )
            offer = sibling_files.show_offer(
                None, props, [normal, placeholder, resolved, link, surrogate, junction], "filepath", "format"
            )
            self.assertEqual([entry.path for entry in offer.entries], [str(normal), str(placeholder), str(resolved)])
            self.assertTrue(sibling_files.observe(placeholder).regular)
            self.assertTrue(sibling_files.observe(resolved).regular)
            self.assertFalse(sibling_files.observe(link).regular)
            self.assertFalse(sibling_files.observe(surrogate).regular)
            self.assertFalse(sibling_files.observe(junction).regular)
            with self.assertRaises(sibling_files.NotAFile) as caught:
                sibling_files.claim(self.picked, [folder, link, surrogate, junction, placeholder, resolved, normal])
            self.assertEqual(caught.exception.paths, [str(folder), str(link), str(surrogate), str(junction)])
            overlong = self.folder / ("a" * 260 + ".gpl")
            with mock.patch.object(sibling_files, "_WINDOWS", True), \
                    self.assertRaises(sibling_files.NotAFile) as caught:
                sibling_files.claim(self.picked, [folder, overlong, junction, surrogate])
            self.assertEqual(caught.exception.paths, [str(folder), str(overlong), str(junction), str(surrogate)])

            # Placeholders and CPython tag-0 resolved data reparse points follow the ordinary Replace flow.
            with self.assertRaises(sibling_files.ReplaceUnconfirmed) as caught:
                sibling_files.claim(self.picked, [placeholder, resolved])
            self.assertEqual(caught.exception.paths, [str(placeholder), str(resolved)])
            shown = {props.as_pointer(): sibling_files.show_offer(
                None, props, [placeholder, resolved], "filepath", "format"
            )}
            checkbox = sibling_files.replace_checkbox(shown)
            checkbox["set"](props, True)
            approval = sibling_files.confirmed(shown[props.as_pointer()], [str(placeholder), str(resolved)], props)
            claimed = sibling_files.claim(self.picked, [placeholder, resolved], approval)
            self.assertEqual([entry.path for entry in claimed], [str(placeholder), str(resolved)])

            before = sibling_files.observe(normal)
            self.assertTrue(before.regular)
            meta[os.path.abspath(normal)] = (reparse, 0xA000000C)
            with self.assertRaises(sibling_files.EntryChanged):
                before.verify()
            reservation = sibling_files.Reservation(str(normal), before.directory, before.file.identity)
            with self.assertRaises(sibling_files.EntryChanged):
                reservation.entry()
            other_res = sibling_files.Reservation(str(link), before.directory, before.file.identity)
            other_res.remove()   # Different identity at link: leaves the reparse point untouched without NotAFile.
            self.assertTrue(os.path.islink(link))

    def test_claim_refuses_a_non_regular_picked_path_before_touching_siblings(self):
        target = self.folder / "elsewhere.png"
        target.write_bytes(b"kept")
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        directory = getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0x10)
        real_lstat = os.lstat

        class WinStat:
            def __init__(self, info, attributes, reparse_tag):
                self._info = info
                self.st_file_attributes = attributes
                self.st_reparse_tag = reparse_tag

            def __getattr__(self, name):
                return getattr(self._info, name)

        cases = (
            ("posix_symlink", "symlink", None),
            ("windows_symlink", "symlink", (reparse, 0xA000000C)),
            ("windows_reg_name_surrogate", "file", (reparse, 0xA000000C)),
            ("windows_junction", "dir", (reparse | directory, 0xA0000003)),
        )
        for label, kind, win_meta in cases:
            with self.subTest(case=label):
                if os.path.lexists(self.png):
                    if self.png.is_dir() and not self.png.is_symlink():
                        self.png.rmdir()
                    else:
                        self.png.unlink()
                if kind == "symlink":
                    self.png.symlink_to(target)
                elif kind == "file":
                    self.png.write_bytes(b"surrogate")
                else:
                    self.png.mkdir()

                def patched_lstat(path, *args, _meta=win_meta, **kwargs):
                    info = real_lstat(path, *args, **kwargs)
                    if _meta is not None and os.path.abspath(os.fspath(path)) == os.path.abspath(self.png):
                        return WinStat(info, *_meta)
                    return info

                patcher = mock.patch.object(os, "lstat", side_effect=patched_lstat) if win_meta else nullcontext()
                with patcher:
                    picked = sibling_files.observe(self.png)
                    with self.assertRaises(sibling_files.NotAFile) as caught:
                        sibling_files.claim(picked, [self.palette])
                self.assertEqual(caught.exception.paths, [str(self.png)])
                self.assertEqual(target.read_bytes(), b"kept")
                if kind == "file":
                    self.assertEqual(self.png.read_bytes(), b"surrogate")
                self.assertFalse(self.palette.exists())

    def test_approval_does_not_move_to_a_new_name_folder_or_file(self):
        self.palette.write_bytes(b"original")
        props = Properties(filepath=str(self.png), format="FBX")
        shown = {props.as_pointer(): None}
        checkbox = sibling_files.replace_checkbox(shown)

        def draw(path):
            key = props.as_pointer()
            shown[key] = sibling_files.show_offer(shown[key], props, [path], "filepath", "format")

        draw(self.palette)
        checkbox["set"](props, True)
        self.assertTrue(checkbox["get"](props))
        draw(self.palette)
        self.assertTrue(checkbox["get"](props))
        approval = sibling_files.confirmed(shown[props.as_pointer()], [str(self.palette)], props)
        self.assertEqual(tuple(approval), (str(self.palette),))

        for parent, name in ((self.folder, "tiles-new"), (self.folder / "elsewhere", "tiles")):
            parent.mkdir(exist_ok=True)
            path = parent / (name + ".gpl")
            path.write_bytes(b"new destination")
            props.filepath = str(parent / (name + ".png"))
            sibling_files.invalidate(shown, props)
            draw(path)
            self.assertFalse(checkbox["get"](props))
            props.filepath = str(self.png)
            draw(self.palette)
            self.assertFalse(checkbox["get"](props))

        replacement = self.folder / "replacement.gpl"
        replacement.write_bytes(b"different file")
        replacement.replace(self.palette)
        checkbox["set"](props, True)   # The old row was still on screen when clicked.
        self.assertFalse(checkbox["get"](props))
        with self.assertRaises(sibling_files.EntryChanged):
            self.claim(approved=approval)
        draw(self.palette)
        self.assertFalse(checkbox["get"](props))
        checkbox["set"](props, True)
        self.assertTrue(checkbox["get"](props))

    def test_a_changed_parent_refuses_creation_even_when_the_leaf_is_still_absent(self):
        folder = self.folder / "render"
        folder.mkdir()
        picked = sibling_files.observe(folder / self.png.name)
        palette = folder / self.palette.name
        entry = sibling_files.claim(picked, [palette])[0]
        folder.rename(self.folder / "old-render")
        folder.mkdir()
        with self.assertRaises(sibling_files.EntryChanged):
            sibling_files.reserve(entry, picked)
        self.assertFalse(palette.exists())

    def test_a_windows_retry_does_not_replace_an_entry_that_changed_during_the_pause(self):
        self.palette.write_bytes(b"approved")
        other = self.folder / "other.gpl"
        other.write_bytes(b"intervening file")
        expected = sibling_files.observe(self.palette)

        def pause(_seconds):
            other.replace(self.palette)

        with mock.patch.object(shared_replace, "_WINDOWS", True), \
                mock.patch.object(shared_replace, "_windows_replace", side_effect=PermissionError) as move, \
                mock.patch.object(shared_replace, "time", SimpleNamespace(sleep=pause)), \
                self.assertRaises(sibling_files.EntryChanged):
            shared_replace.replace("unused.part", str(self.palette), verify=expected.verify, told=False)
        self.assertEqual(move.call_count, 1)
        self.assertEqual(self.palette.read_bytes(), b"intervening file")

    def test_both_browsers_use_the_same_consent_helpers(self):
        for name in ("replace_checkbox", "show_offer", "confirmed"):
            self.assertIs(getattr(clip_paths, name), getattr(sibling_files, name), name)

    def test_windows_filestamp_aligns_path_and_descriptor_stats(self):
        """Windows CPython 3.13 sets st_ctime_ns=CreationTime on path lstat vs NT ChangeTime on fstat and adds
        0o111 to non-directory path st_mode for .exe/.bat/.cmd/.com; FileStamp must align path and descriptor stamps
        while still catching every real mutation."""
        self.png.write_bytes(b"png payload")
        real_path = os.lstat(self.png)
        fd = os.open(self.png, os.O_RDONLY)
        try:
            real_fd = os.fstat(fd)
        finally:
            os.close(fd)
        created = real_path.st_mtime_ns - 60_000_000_000
        changed = real_path.st_mtime_ns + 5_000_000_000
        win_path = _StatProxy(real_path, st_ctime_ns=created, st_birthtime_ns=created, st_mode=stat.S_IFREG | 0o666)
        win_fd = _StatProxy(real_fd, st_ctime_ns=changed, st_birthtime_ns=created, st_mode=stat.S_IFREG | 0o666)
        with mock.patch.object(sibling_files, "_WINDOWS", True):
            path_stamp = sibling_files.FileStamp.from_stat(win_path)
            fd_stamp = sibling_files.FileStamp.from_stat(win_fd)
            self.assertEqual(path_stamp, fd_stamp)
            self.assertIsNone(path_stamp.changed)
            self.assertEqual(path_stamp.created, created)

            # Path-only 0o111 executable bits for .exe/.bat/.cmd/.com must also match descriptor st_mode.
            exe_path = _StatProxy(win_path, st_mode=stat.S_IFREG | 0o777)
            self.assertEqual(sibling_files.FileStamp.from_stat(exe_path), fd_stamp)

            # Missing st_birthtime_ns falls back cleanly to created=None on both sides.
            no_birth_path = _StatProxy(real_path, st_ctime_ns=created, st_birthtime_ns=None, st_mode=stat.S_IFREG | 0o666)
            no_birth_fd = _StatProxy(real_fd, st_ctime_ns=changed, st_birthtime_ns=None, st_mode=stat.S_IFREG | 0o666)
            self.assertEqual(sibling_files.FileStamp.from_stat(no_birth_path),
                             sibling_files.FileStamp.from_stat(no_birth_fd))

            mutations = (
                ("size", dict(st_size=real_fd.st_size + 1)),
                ("mtime", dict(st_mtime_ns=real_fd.st_mtime_ns + 1)),
                ("readonly_mode", dict(st_mode=stat.S_IFREG | 0o444)),
                ("links", dict(st_nlink=real_fd.st_nlink + 1)),
                ("dev", dict(st_dev=real_fd.st_dev + 1)),
                ("ino", dict(st_ino=real_fd.st_ino + 1)),
                ("birthtime", dict(st_birthtime_ns=created + 1)),
                ("name_surrogate", dict(st_file_attributes=0x400, st_reparse_tag=0xA000000C)),
            )
            for label, overrides in mutations:
                with self.subTest(mutation=label):
                    mutated = _StatProxy(win_fd, **overrides)
                    self.assertNotEqual(sibling_files.FileStamp.from_stat(mutated), path_stamp)

    def test_posix_filestamp_still_detects_ctime_and_mode_changes(self):
        self.png.write_bytes(b"posix bytes")
        real_path = os.lstat(self.png)
        with mock.patch.object(sibling_files, "_WINDOWS", False):
            base = sibling_files.FileStamp.from_stat(real_path)
            ctime_changed = _StatProxy(real_path, st_ctime_ns=real_path.st_ctime_ns + 1)
            mode_changed = _StatProxy(real_path, st_mode=stat.S_IFREG | 0o755)
            self.assertNotEqual(sibling_files.FileStamp.from_stat(ctime_changed), base)
            self.assertNotEqual(sibling_files.FileStamp.from_stat(mode_changed), base)

    def test_windows_pixel_art_reexport_proceeds_when_path_and_fd_ctime_differ(self):
        """Regression for 0175/0190: re-exporting Pixel Art with Palette File over an existing PNG on Windows must
        proceed when os.lstat reports CreationTime as st_ctime_ns and os.fstat reports NT ChangeTime."""
        self.png.write_bytes(b"previous png image")
        self.palette.write_bytes(b"GIMP Palette\nName: Old\nColumns: 8\n#\n")
        created = os.lstat(self.png).st_mtime_ns - 60_000_000_000
        changed = os.lstat(self.png).st_mtime_ns + 5_000_000_000
        real_lstat, real_fstat = os.lstat, os.fstat

        def windows_lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            return _StatProxy(info, st_ctime_ns=created, st_birthtime_ns=created) if stat.S_ISREG(info.st_mode) else info

        def windows_fstat(fd, *args, **kwargs):
            info = real_fstat(fd, *args, **kwargs)
            return _StatProxy(info, st_ctime_ns=changed, st_birthtime_ns=created) if stat.S_ISREG(info.st_mode) else info

        fake_image = SimpleNamespace(size=(2, 2))
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            stack.enter_context(mock.patch.object(sibling_files, "_WINDOWS", True))
            stack.enter_context(mock.patch.object(os, "lstat", side_effect=windows_lstat))
            stack.enter_context(mock.patch.object(os, "fstat", side_effect=windows_fstat))
            observed_png = sibling_files.observe(self.png)
            fd = os.open(self.png, os.O_RDONLY)
            try:
                self.assertEqual(sibling_files.FileStamp.from_stat(os.fstat(fd)), observed_png.file)
            finally:
                os.close(fd)
            approval = sibling_files.Confirmation((sibling_files.observe(self.palette),))
            result = px.export("Tiles", fake_image, str(self.png), 2, str(self.palette), replace=approval)
            self.assertEqual(result, (2, 2))
            self.assertTrue(self.png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("Name: Tiles", self.palette.read_text(encoding="utf-8"))
            self.assertEqual(list(self.folder.glob("*.part")), [])

            # A second re-export replaces the Angelo-created palette without re-confirmation under the same semantics.
            result_again = px.export("Tiles", fake_image, str(self.png), 1, str(self.palette))
            self.assertEqual(result_again, (2, 2))
            self.assertTrue(self.png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(list(self.folder.glob("*.part")), [])

            # A palette failure under Windows stat semantics rolls the PNG back to its exact prior bytes.
            prior_png = self.png.read_bytes()
            prior_palette = self.palette.read_bytes()
            real_replace = shared_replace.replace

            def refuse_palette(source, target, *args, **kwargs):
                if os.path.abspath(target) == os.path.abspath(self.palette):
                    raise shared_replace.Refused(13, "fixture: held", target)
                return real_replace(source, target, *args, **kwargs)

            with mock.patch.object(shared_replace, "replace", side_effect=refuse_palette), \
                    self.assertRaises(shared_replace.Refused) as raised:
                px.export("Tiles", fake_image, str(self.png), 2, str(self.palette))
            self.assertFalse(raised.exception.export_picture_saved)
            self.assertEqual(self.png.read_bytes(), prior_png)
            self.assertEqual(self.palette.read_bytes(), prior_palette)
            self.assertEqual(list(self.folder.glob("*.part")), [])

    def test_paired_rollback_restores_prior_files_and_guards_concurrent_edits(self):
        """Paired rollback: every PNG is staged and published exclusively (never visible before encoding finishes,
        never overwriting an arrived file); when palette publication fails after PNG publication, an overwritten PNG
        is restored from its staged backup and a brand-new PNG is removed, zero .part temporaries remain,
        shared_replace.on_refused names the held palette, and a concurrent second-actor edit at the PNG path is never
        clobbered."""
        old_png = b"previous png bytes"
        old_palette = b"GIMP Palette\nName: Curated\nColumns: 8\n#\n"
        fake_image = SimpleNamespace(size=(2, 2))

        def run_operator_refusal(px, fail_target, *, read_only=False):
            reports = []
            told = []
            props = Properties(filepath=str(self.png), write_palette=True, replace_palette=True)
            fake_obj = SimpleNamespace(name="Tiles", type="MESH", session_uid=1)
            # The export operator as Blender calls it: its own methods (_system_detail too), these fields and stubs.
            op = stand_in(px.ANGELO_OT_pixel_art_export,
                properties=props,
                filepath=str(self.png),
                scale=2,
                write_palette=True,
                replace_palette=True,
                source_object_uid=0,
                source_image_uid=0,
                _source=lambda _ctx: (fake_obj, fake_image),
                _theirs=lambda: sibling_files.to_replace([str(self.palette)]),
                report=lambda level, msg: reports.append((set(level), msg)),
            )
            offer = sibling_files.show_offer(None, props, [str(self.palette)], "filepath", "write_palette")
            offer.approved = True
            px._SHOWN[props.as_pointer()] = offer

            def windows_replace_fault(source, target):
                if os.path.abspath(target) == os.path.abspath(fail_target):
                    err = PermissionError(13, "fixture: held open by another app", target)
                    if read_only:
                        err.refusal_code = "READ_ONLY"
                    raise err
                os.replace(source, target)

            with mock.patch.object(shared_replace, "_WINDOWS", True), \
                    mock.patch.object(shared_replace, "_windows_replace", side_effect=windows_replace_fault), \
                    mock.patch.object(shared_replace, "time", SimpleNamespace(sleep=lambda _s: None)), \
                    mock.patch.object(shared_replace, "on_refused", told.append):
                result = px.ANGELO_OT_pixel_art_export.execute(op, SimpleNamespace(active_object=fake_obj))
            return result, reports, told

        # 1. Existing PNG + existing palette refused through operator: PNG is rolled back to old_png,
        #    old palette stays, zero .part remain, on_refused names the held .gpl, and operator does not claim Saved.
        self.png.write_bytes(old_png)
        self.palette.write_bytes(old_palette)
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            result, reports, told = run_operator_refusal(px, self.palette)
            self.assertEqual(result, {"CANCELLED"})
            self.assertEqual([os.path.abspath(p) for p in told], [os.path.abspath(self.palette)])
            self.assertTrue(any(lvl == {"ERROR"} and self.palette.name in msg and "Saved" not in msg
                                for lvl, msg in reports), reports)
            self.assertTrue(any(lvl == {"INFO"} and "System detail:" in msg for lvl, msg in reports), reports)
            self.assertEqual(self.png.read_bytes(), old_png)
            self.assertEqual(self.palette.read_bytes(), old_palette)
            self.assertEqual(list(self.folder.glob("*.part")), [])

            # Re-exporting once the palette is free updates both cleanly.
            approval_again = sibling_files.Confirmation((sibling_files.observe(self.palette),))
            self.assertEqual(px.export("Tiles", fake_image, str(self.png), 2, str(self.palette),
                                       replace=approval_again), (2, 2))
            self.assertTrue(self.png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("Name: Tiles", self.palette.read_text(encoding="utf-8"))
            self.assertEqual(list(self.folder.glob("*.part")), [])

        # 2. Brand-new PNG + existing palette: NEVER visible before _write_png finishes, AND cleanly removed on
        #    palette refusal so neither a stale PNG nor a .part file is left behind.
        self.png.unlink()
        self.palette.write_bytes(old_palette)
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            visible_during_encode = []
            orig_write_png = px._write_png

            def spy_write_png(out, texels, scale):
                visible_during_encode.append(self.png.exists())
                return orig_write_png(out, texels, scale)

            with mock.patch.object(px, "_write_png", side_effect=spy_write_png):
                result, reports, told = run_operator_refusal(px, self.palette)
            self.assertEqual(visible_during_encode, [False], "fresh PNG must not exist before encoding finishes")
            self.assertEqual(result, {"CANCELLED"})
            self.assertEqual([os.path.abspath(p) for p in told], [os.path.abspath(self.palette)])
            self.assertTrue(any(lvl == {"ERROR"} and self.palette.name in msg and "Saved" not in msg
                                for lvl, msg in reports), reports)
            self.assertFalse(self.png.exists(), "brand-new PNG must be rolled back on palette refusal")
            self.assertEqual(self.palette.read_bytes(), old_palette)
            self.assertEqual(list(self.folder.glob("*.part")), [])

        # 3. Brand-new PNG + brand-new palette: failure after PNG lands removes BOTH files cleanly.
        self.palette.unlink()
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            orig_publish = px._Output.publish

            def fail_new_palette(output, also_verify=None):
                if os.path.abspath(output.destination.path) == os.path.abspath(self.palette):
                    self.assertTrue(self.png.exists())
                    raise OSError(5, "fixture: palette publish failed", output.destination.path)
                return orig_publish(output, also_verify=also_verify)

            with mock.patch.object(px._Output, "publish", autospec=True, side_effect=fail_new_palette), \
                    self.assertRaises(OSError) as raised:
                px.export("Tiles", fake_image, str(self.png), 2, str(self.palette))
            self.assertFalse(raised.exception.export_picture_saved)
            self.assertEqual(os.path.abspath(raised.exception.export_failed_path), os.path.abspath(self.palette))
        self.assertFalse(self.png.exists())
        self.assertFalse(self.palette.exists())
        self.assertEqual(list(self.folder.glob("*.part")), [])

        # 4. Second-actor concurrency guard during rollback (overwrite and brand-new PNG):
        #    if another actor changes tiles.png after it lands, rollback MUST NOT clobber or delete it.
        for with_png in (True, False):
            with self.subTest(concurrent_edit_with_png=with_png):
                if with_png:
                    self.png.write_bytes(old_png)
                elif self.png.exists():
                    self.png.unlink()
                self.palette.write_bytes(old_palette)
                with ExitStack() as stack:
                    px = _load_pixel_art_export(stack)
                    real_replace = shared_replace.replace

                    def second_actor_then_refuse(source, target, *args, **kwargs):
                        if os.path.abspath(target) == os.path.abspath(self.palette):
                            interloper = self.folder / "interloper.png"
                            interloper.write_bytes(b"second actor png")
                            interloper.replace(self.png)
                            raise shared_replace.Refused(13, "fixture: palette held", target)
                        return real_replace(source, target, *args, **kwargs)

                    approval = sibling_files.Confirmation((sibling_files.observe(self.palette),))
                    with mock.patch.object(shared_replace, "replace", side_effect=second_actor_then_refuse), \
                            self.assertRaises(px.RecoveryFailed) as raised:
                        px.export("Tiles", fake_image, str(self.png), 2, str(self.palette), replace=approval)
                    self.assertTrue(raised.exception.export_picture_saved)
                    self.assertEqual(self.png.read_bytes(), b"second actor png")
                    self.assertEqual(self.palette.read_bytes(), old_palette)
                    leftovers = list(self.folder.glob("*.part"))
                    if with_png:
                        self.assertEqual(len(leftovers), 1)
                        self.assertEqual(leftovers[0].read_bytes(), old_png)
                        self.assertIn(str(leftovers[0]), raised.exception.paths)
                        leftovers[0].unlink()
                    else:
                        self.assertEqual(leftovers, [])
                    self.assertIn(str(self.png), raised.exception.paths)
                    self.assertIn(str(self.palette), raised.exception.paths)

        # 5. Cleanup warning when removing the backup .part fails after a successful paired export.
        self.png.write_bytes(old_png)
        self.palette.write_bytes(old_palette)
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            warnings = []
            real_remove = shared_replace.remove

            def refuse_backup_cleanup(target, *args, **kwargs):
                if str(target).endswith(".part"):
                    raise OSError(13, "fixture: backup held", target)
                return real_remove(target, *args, **kwargs)

            approval = sibling_files.Confirmation((sibling_files.observe(self.palette),))
            with mock.patch.object(shared_replace, "remove", side_effect=refuse_backup_cleanup):
                size = px.export("Tiles", fake_image, str(self.png), 2, str(self.palette), replace=approval,
                                 cleanup_warning=warnings.append)
            self.assertEqual(size, (2, 2))
            self.assertTrue(self.png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("Name: Tiles", self.palette.read_text(encoding="utf-8"))
            leftovers = list(self.folder.glob("*.part"))
            self.assertEqual(len(leftovers), 1)
            self.assertEqual(len(warnings), 1)
            self.assertIn(str(leftovers[0]), warnings[0])
            leftovers[0].unlink()

        # 6. Fresh PNG race: a file arriving at the exclusive filesystem primitive itself (os.link on POSIX,
        #    os.rename on Windows) must fail atomically without falling back to os.replace.
        self.png.unlink()
        self.palette.write_bytes(old_palette)
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            primitive_name = "rename" if os.name == "nt" else "link"
            real_primitive = getattr(os, primitive_name)
            real_replace = os.replace
            primitive_calls = []

            def arrive_at_primitive(src, dst, *args, **kwargs):
                if os.path.abspath(dst) == os.path.abspath(self.png) and not primitive_calls:
                    primitive_calls.append(os.path.abspath(dst))
                    self.assertFalse(self.png.exists())
                    self.png.write_bytes(b"arrived at syscall")
                return real_primitive(src, dst, *args, **kwargs)

            def forbid_replace_on_png(src, dst, *args, **kwargs):
                if os.path.abspath(dst) == os.path.abspath(self.png):
                    raise AssertionError("fresh PNG publish must not fall back to os.replace")
                return real_replace(src, dst, *args, **kwargs)

            approval = sibling_files.Confirmation((sibling_files.observe(self.palette),))
            with mock.patch.object(os, primitive_name, side_effect=arrive_at_primitive), \
                    mock.patch.object(os, "replace", side_effect=forbid_replace_on_png), \
                    self.assertRaises(sibling_files.EntryChanged) as raised:
                px.export("Tiles", fake_image, str(self.png), 2, str(self.palette), replace=approval)
            self.assertEqual(primitive_calls, [os.path.abspath(self.png)])
            self.assertEqual(os.path.abspath(raised.exception.export_failed_path), os.path.abspath(self.png))
            self.assertFalse(raised.exception.export_picture_saved)
        self.assertEqual(self.png.read_bytes(), b"arrived at syscall")
        self.assertEqual(self.palette.read_bytes(), old_palette)
        self.assertEqual(list(self.folder.glob("*.part")), [])

        # 4. Pre-PNG failure on palette READ_ONLY names the palette (not blindly the PNG).
        self.png.write_bytes(old_png)
        self.palette.write_bytes(old_palette)
        with ExitStack() as stack:
            px = _load_pixel_art_export(stack)
            reports = []
            props = Properties(filepath=str(self.png), write_palette=True, replace_palette=True)
            fake_obj = SimpleNamespace(name="Tiles", type="MESH", session_uid=1)
            # The export operator as Blender calls it: its own methods (_system_detail too), these fields and stubs.
            op = stand_in(px.ANGELO_OT_pixel_art_export,
                properties=props, filepath=str(self.png), scale=2, write_palette=True, replace_palette=True,
                source_object_uid=0, source_image_uid=0, _source=lambda _ctx: (fake_obj, fake_image),
                _theirs=lambda: sibling_files.to_replace([str(self.palette)]),
                report=lambda level, msg: reports.append((set(level), msg)),
            )
            offer = sibling_files.show_offer(None, props, [str(self.palette)], "filepath", "write_palette")
            offer.approved = True
            px._SHOWN[props.as_pointer()] = offer
            real_req = owned_paths.require_writable

            def refuse_palette_write(target):
                if os.path.abspath(target) == os.path.abspath(self.palette):
                    err = PermissionError("denied")
                    err.refusal_code = "READ_ONLY"
                    raise err
                return real_req(target)

            with mock.patch.object(owned_paths, "require_writable", side_effect=refuse_palette_write):
                result = px.ANGELO_OT_pixel_art_export.execute(op, SimpleNamespace(active_object=fake_obj))
            self.assertEqual(result, {"CANCELLED"})
            self.assertTrue(any(lvl == {"ERROR"} and self.palette.name in msg and "Saved" not in msg
                                for lvl, msg in reports), reports)
        self.assertEqual(self.png.read_bytes(), old_png)
        self.assertEqual(self.palette.read_bytes(), old_palette)
        self.assertEqual(list(self.folder.glob("*.part")), [])

        # 5. Hard-linked PNG or palette is still refused before any reservation.
        self.png.write_bytes(old_png)
        alias = self.folder / "alias.gpl"
        os.link(self.palette, alias)
        try:
            with ExitStack() as stack:
                px = _load_pixel_art_export(stack)
                approval = sibling_files.Confirmation((sibling_files.observe(self.palette),))
                stack.enter_context(
                    mock.patch.object(sibling_files, "reserve", side_effect=AssertionError("a path was reserved"))
                )
                with self.assertRaises(sibling_files.HardLinkedFile):
                    px.export("Tiles", fake_image, str(self.png), 2, str(self.palette), replace=approval)
        finally:
            alias.unlink()
        self.assertEqual(self.png.read_bytes(), old_png)
        self.assertEqual(self.palette.read_bytes(), old_palette)
        self.assertEqual(list(self.folder.glob("*.part")), [])

    def test_windows_clip_paths_and_shared_replace_verify_with_ctime_semantics(self):
        """clip_paths claim/verify and shared_replace verified retries stay consistent under Windows path lstat
        semantics: unchanged entries proceed across a transient retry, an entry replaced during the retry pause is
        refused, and a birth-time-only change (all other stat fields including st_ctime_ns identical) stops the retry."""
        model = self.folder / "hero.fbx"
        model.write_bytes(b"model")
        clip_a, clip_b = list(clip_paths.clip_files(str(model), ["Walk", "Run"]).values())
        Path(clip_a).write_bytes(b"existing clip")
        created = os.lstat(clip_a).st_mtime_ns - 60_000_000_000
        real_lstat = os.lstat
        birth = {"value": created}

        def windows_lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            if not stat.S_ISREG(info.st_mode):
                return info
            btime = birth["value"] if os.path.abspath(path) == os.path.abspath(clip_a) else created
            return _StatProxy(info, st_ctime_ns=created, st_birthtime_ns=btime)

        with mock.patch.object(sibling_files, "_WINDOWS", True), \
                mock.patch.object(os, "lstat", side_effect=windows_lstat):
            observed_a = sibling_files.observe(clip_a)
            approval = sibling_files.Confirmation((observed_a,))
            with mock.patch.object(owned_paths, "owned",
                                   side_effect=lambda p: os.path.abspath(p) != os.path.abspath(clip_a)):
                made = clip_paths.claim(str(model), [clip_a, clip_b], confirmed=approval)
            self.assertEqual(made, [clip_b])

            staged = self.folder / "clip_a.part"
            staged.write_bytes(b"new clip bytes")
            calls = {"n": 0}

            def retry_once(src, dst):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise PermissionError("transient reader")
                os.replace(src, dst)

            with mock.patch.object(shared_replace, "_WINDOWS", True), \
                    mock.patch.object(shared_replace, "_windows_replace", side_effect=retry_once), \
                    mock.patch.object(shared_replace, "time", SimpleNamespace(sleep=lambda _s: None)):
                shared_replace.replace(str(staged), clip_a, verify=observed_a.verify, told=False)
            self.assertEqual(calls["n"], 2)
            self.assertEqual(Path(clip_a).read_bytes(), b"new clip bytes")

            # Birth-time-only change during retry pause (dev, ino, size, mtime_ns, mode, nlink, st_ctime_ns identical):
            # distinguishes the Windows st_birthtime_ns comparison from 140cef91585.
            expected_birth = sibling_files.observe(clip_a)

            def bump_birthtime_only(_seconds):
                birth["value"] = created + 1

            with mock.patch.object(shared_replace, "_WINDOWS", True), \
                    mock.patch.object(shared_replace, "_windows_replace", side_effect=PermissionError) as move_birth, \
                    mock.patch.object(shared_replace, "time", SimpleNamespace(sleep=bump_birthtime_only)), \
                    self.assertRaises(sibling_files.EntryChanged):
                shared_replace.replace("unused.part", clip_a, verify=expected_birth.verify, told=False)
            self.assertEqual(move_birth.call_count, 1)
            self.assertEqual(Path(clip_a).read_bytes(), b"new clip bytes")
            birth["value"] = created

            expected = sibling_files.observe(clip_a)
            intervening = self.folder / "intervening.fbx"
            intervening.write_bytes(b"intervening clip")

            def change_during_pause(_seconds):
                intervening.replace(clip_a)

            with mock.patch.object(shared_replace, "_WINDOWS", True), \
                    mock.patch.object(shared_replace, "_windows_replace", side_effect=PermissionError) as move, \
                    mock.patch.object(shared_replace, "time", SimpleNamespace(sleep=change_during_pause)), \
                    self.assertRaises(sibling_files.EntryChanged):
                shared_replace.replace("unused.part", clip_a, verify=expected.verify, told=False)
            self.assertEqual(move.call_count, 1)
            self.assertEqual(Path(clip_a).read_bytes(), b"intervening clip")
            clip_paths.release(made)
            self.assertFalse(Path(clip_b).exists())


class PixelArtExportSource(unittest.TestCase):
    def test_nothing_vouches_for_the_session(self):
        for name in ("pixel_art_export.py", "pixel_art_export_io.py", "sibling_files.py"):
            calls = [n for n in ast.walk(ast.parse((ADDON / name).read_text(encoding="utf-8")))
                     if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "vouch"]
            self.assertEqual([ast.unparse(c) for c in calls], [], name)


if __name__ == "__main__":
    unittest.main()
