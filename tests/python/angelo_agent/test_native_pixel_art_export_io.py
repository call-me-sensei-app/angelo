# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Targeted regression tests for pixel_art_export_io and pixel_art_export (OP1-17, OP1-34, A-06, RC1-15)."""

import suite_isolation  # noqa: F401  First: no real provider logins.

import errno
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from host_test_policy import environment_skip  # noqa: E402
from angelo_agent import pixel_art_export_io, pixel_art_math as pam, shared_replace, sibling_files  # noqa: E402


def _load_pixel_art_export():
    def rec709_color(rgb):
        return SimpleNamespace(
            from_scene_linear_to_srgb=lambda: pam.linear_to_srgb(rgb),
            from_srgb_to_scene_linear=lambda: pam.srgb_to_linear(rgb),
        )

    fake_bpy = SimpleNamespace(
        app=SimpleNamespace(handlers=SimpleNamespace(
            persistent=lambda fn: fn,
            undo_pre=[], redo_pre=[], undo_post=[], redo_post=[], load_post=[], depsgraph_update_post=[],
        )),
        types=SimpleNamespace(Operator=type("Operator", (), {})),
        props=SimpleNamespace(StringProperty=lambda **_k: None, IntProperty=lambda **_k: None,
                              BoolProperty=lambda **_k: None),
    )
    fake_pixel_art = SimpleNamespace(
        target_image=lambda _o: None,
        canvas_size=lambda _i: (0, 0),
        read_texels=lambda img: pam.np.asarray(img.pixels, dtype=float).reshape(img.size[1], img.size[0], 4),
    )
    fake_colour = SimpleNamespace(
        read_pixels=lambda img, w, h: pam.np.asarray(img.pixels, dtype=pam.np.float32).reshape(h, w, 4),
        round_bytes=lambda arr: pam.np.clip(pam.np.rint(arr * 255.0), 0, 255).astype(pam.np.uint8),
    )
    bindings = {
        "bpy": fake_bpy,
        "bpy_extras": SimpleNamespace(),
        "bpy_extras.io_utils": SimpleNamespace(ExportHelper=type("ExportHelper", (), {})),
        "mathutils": SimpleNamespace(Color=rec709_color),
        "angelo_agent.pixel_art": fake_pixel_art,
        "angelo_agent.pixel_art_colour": fake_colour,
    }
    spec = importlib.util.spec_from_file_location(
        "angelo_agent._pixel_art_export_host_test",
        ROOT / "scripts/addons_core/angelo_agent/pixel_art_export.py",
    )
    mod = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, bindings):
        spec.loader.exec_module(mod)
    return mod


pixel_art_export = _load_pixel_art_export()


class _FakeImage:
    def __init__(self, width=2, height=2):
        self.size = (width, height)
        self.pixels = [1.0, 0.0, 0.0, 1.0] * (width * height)


class PixelArtExportIoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def test_op1_17_copy_previous_uses_nofollow_without_reparse_point_or_bare_o_nofollow(self):
        png = self.folder / "crate.png"
        png.write_bytes(b"original-png-bytes")
        picked = sibling_files.observe(png)
        picture = pixel_art_export_io._Output(picked, stage_new=True)
        backup = pixel_art_export_io._Output(pixel_art_export_io._temporary(picked))

        calls = []
        real_open_shared = shared_replace.open_shared

        def spy_open_shared(path, flags, mode=0o666, **kwargs):
            calls.append((Path(path), flags, dict(kwargs)))
            return real_open_shared(path, flags, mode, **kwargs)

        with patch.object(shared_replace, "open_shared", side_effect=spy_open_shared):
            pixel_art_export_io._copy_previous(picture, backup)

        self.assertEqual(len(calls), 1)
        called_path, called_flags, called_kwargs = calls[0]
        self.assertEqual(called_path, png)
        self.assertTrue(called_kwargs.get("nofollow"), "must pass nofollow=True to open_shared")
        self.assertFalse(called_kwargs.get("reparse_point", False),
                         "OP1-17: must NOT pass reparse_point=True (breaks OneDrive hydration & WOF)")
        o_nofollow = getattr(os, "O_NOFOLLOW", 0)
        if o_nofollow:
            self.assertEqual(called_flags & o_nofollow, 0,
                             "OP1-17: must not pass bare O_NOFOLLOW in flags (handled via nofollow=True)")
        self.assertEqual(Path(backup.part.path).read_bytes(), b"original-png-bytes")

    def test_op1_34_copy_previous_tolerates_fchmod_and_utime_oserror(self):
        png = self.folder / "crate.png"
        png.write_bytes(b"backup-payload-1234")
        picked = sibling_files.observe(png)
        picture = pixel_art_export_io._Output(picked, stage_new=True)
        backup = pixel_art_export_io._Output(pixel_art_export_io._temporary(picked))

        fchmod_calls = []
        utime_calls = []

        def fail_fchmod(fd, mode):
            fchmod_calls.append((fd, mode))
            raise PermissionError(errno.EPERM, "FAT32/exFAT/SMB fchmod denied")

        def fail_utime(*args, **kwargs):
            utime_calls.append((args, kwargs))
            raise OSError(errno.EACCES, "SMB utime denied")

        with patch.object(os, "fchmod", side_effect=fail_fchmod, create=True), \
                patch.object(os, "utime", side_effect=fail_utime) as patched_utime, \
                patch.object(os, "supports_fd", set(os.supports_fd) | {patched_utime}):
            pixel_art_export_io._copy_previous(picture, backup)

        self.assertEqual(Path(backup.part.path).read_bytes(), b"backup-payload-1234")
        if hasattr(os, "fchmod"):
            self.assertEqual(len(fchmod_calls), 1)
        self.assertEqual(len(utime_calls), 1)

    def test_a06_palette_output_uses_stage_new_so_aborted_export_never_creates_final_gpl(self):
        png = self.folder / "sprite.png"
        gpl = self.folder / "sprite.gpl"
        img = _FakeImage()

        seen_outputs = []
        real_output = pixel_art_export._Output

        class _SpyOutput(real_output):
            def __init__(self, destination, stage_new=False):
                seen_outputs.append((Path(destination.path), stage_new))
                super().__init__(destination, stage_new=stage_new)

        publish_calls = []

        def fail_png_publish(source, target, *args, **kwargs):
            publish_calls.append(Path(target))
            raise OSError(errno.EIO, "disk error")

        with patch.object(pixel_art_export, "_Output", _SpyOutput), \
                patch.object(pixel_art_export.grant_guard, "script_running", return_value=False), \
                patch.object(pixel_art_export.owned_paths, "require_writable"):
            # Fail PNG publish before palette publishes: final .gpl must never have been created.
            with patch.object(shared_replace, "publish_new", side_effect=fail_png_publish):
                with self.assertRaises(OSError) as caught:
                    pixel_art_export.export("Crate", img, str(png), 1, palette=str(gpl))

        self.assertEqual(caught.exception.errno, errno.EIO)
        self.assertEqual(publish_calls, [png], "must reach PNG publish_new")
        self.assertIn((png, True), seen_outputs)
        self.assertIn((gpl, True), seen_outputs, "A-06: .gpl palette output MUST use stage_new=True")
        self.assertFalse(png.exists())
        self.assertFalse(gpl.exists())
        self.assertEqual(list(self.folder.iterdir()), [], "no leftover staging files after rollback")

    @unittest.skipIf(sys.platform == "win32", environment_skip("POSIX hard-link partial failure reconciliation"))
    def test_rc1_15_restore_reconciles_staged_link_when_unlink_fails_after_link(self):
        png = self.folder / "new_sprite.png"
        picked = sibling_files.observe(png)
        picture = pixel_art_export_io._Output(picked, stage_new=True)
        with picture.prepare(picked) as out:
            out.write(b"new-png-content")
        part_path = Path(picture.part.path)

        # Simulate POSIX os.link succeeding and os.unlink(part) raising EIO before publish() finishes.
        real_unlink = os.unlink

        def fail_part_unlink(path, *args, **kwargs):
            if Path(path) == part_path:
                raise OSError(errno.EIO, "unlink failed after link")
            return real_unlink(path, *args, **kwargs)

        with patch.object(os, "unlink", side_effect=fail_part_unlink):
            with self.assertRaises(OSError):
                picture.publish()

        self.assertFalse(picture.published)
        self.assertTrue(png.exists(), "hard link landed at destination before unlink failed")
        self.assertTrue(part_path.exists(), "staging part still exists")

        # _restore MUST reconcile and remove BOTH destination and staging part by verified identity.
        failures, rolled_back = pixel_art_export_io._restore(
            picture, None, None, None, was_owned=False)
        self.assertEqual(failures, {})
        self.assertTrue(rolled_back)
        self.assertFalse(png.exists())
        self.assertFalse(part_path.exists())

    @unittest.skipIf(sys.platform == "win32", environment_skip("POSIX copy fallback identity adoption"))
    def test_publish_new_copy_fallback_adopts_identity_for_rollback(self):
        png = self.folder / "fat_sprite.png"
        gpl = self.folder / "fat_sprite.gpl"
        img = _FakeImage()

        publish_calls = []
        real_publish_new = shared_replace.publish_new

        def fail_second_publish(source, target, *args, **kwargs):
            publish_calls.append(Path(target))
            if len(publish_calls) == 2:
                raise OSError(errno.ENOSPC, "palette failed after PNG copied")
            return real_publish_new(source, target, *args, **kwargs)

        with patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no hard links")), \
                patch.object(shared_replace, "publish_new", side_effect=fail_second_publish), \
                patch.object(pixel_art_export.grant_guard, "script_running", return_value=False), \
                patch.object(pixel_art_export.owned_paths, "require_writable"):
            with self.assertRaises(OSError) as caught:
                pixel_art_export.export("Crate", img, str(png), 1, palette=str(gpl))

        self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertEqual(publish_calls, [png, gpl])
        self.assertFalse(getattr(caught.exception, "export_picture_saved", True))
        self.assertFalse(png.exists(), "PNG created by copy fallback must be cleanly rolled back")
        self.assertFalse(gpl.exists())
        self.assertEqual(list(self.folder.iterdir()), [], "no leftover staging files after rollback")


if __name__ == "__main__":
    unittest.main()
