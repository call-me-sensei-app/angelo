# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Release writers verify before a file takes its published name, and a failed check leaves nothing publishable.

The 2026-11-28 audit of #261 found the source archive written to its final name before its private-folder check, so
a read error left a publishable archive behind (fixed in source_release.promoted, test_native_source_release). The
same class elsewhere in the release kit: the macOS disk image was converted straight to its final name and only then
verified and its contents checked (a failure left an unverified image there, and the next run refused it as already
existing), and the Linux signer placed a signed manifest in the release tree before the updater's own check of that
tree (a failed check left a signed manifest in a tree that is packed). Covers both failure paths and the success path
of the image. No Mac, no key: hdiutil and the manifest check are stand-ins.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
import dmg_macos  # noqa: E402
import sign_linux_release  # noqa: E402

IDENTITY = {"product": {"name": "Angelo"}, "version": {"label": "2.2.0"},
            "bundle": {"macos_dmg_volume_name": "Angelo-test-volume-none", "macos_executable": "Angelo"}}


class Hdiutil:
    """hdiutil as far as the image's last steps go: ``convert -o`` writes the file; ``verify`` passes or fails."""

    def __init__(self, verify_fails=False):
        self.verify_fails, self.log = verify_fails, []

    def __call__(self, argv, check=True, timeout=None, env=None):
        self.log.append(list(argv))
        if argv[:2] == ["hdiutil", "convert"]:
            Path(argv[argv.index("-o") + 1]).write_bytes(b"image")
        if argv[:2] == ["hdiutil", "verify"] and self.verify_fails:
            raise dmg_macos.ReleaseError("hdiutil verify: checksum mismatch")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


class DiskImageTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.app = self.folder / "Angelo.app"
        self.app.mkdir()
        for name, value in (("attach", lambda image, runner, *options: ("/dev/disk9", Path("/Volumes", IDENTITY[
                                "bundle"]["macos_dmg_volume_name"]))),
                            ("detach", lambda device, runner: None), ("image_megabytes", lambda folder: 10)):
            patcher = mock.patch.object(dmg_macos, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def build(self, runner, contents=None):
        out, work = self.folder / "out", self.folder / ("work-%d" % len(list(self.folder.iterdir())))
        out.mkdir(exist_ok=True)
        with mock.patch.object(dmg_macos, "check_contents", contents or (lambda *args, **kwargs: ["ok"])):
            return out, dmg_macos.build(self.app, out, work, IDENTITY, False, runner)

    def test_a_verified_image_takes_its_name_and_nothing_else_is_left(self):
        runner = Hdiutil()
        out, (image, _layout) = self.build(runner)
        self.assertEqual(sorted(path.name for path in out.iterdir()), [image.name])
        converted = next(argv for argv in runner.log if argv[:2] == ["hdiutil", "convert"])
        self.assertNotEqual(converted[converted.index("-o") + 1], str(image), "converted under a temporary name")

    def test_an_image_that_fails_verify_or_its_contents_leaves_nothing(self):
        def bad_contents(*args, **kwargs):
            raise dmg_macos.ReleaseError("the mounted image lacks the app")
        for runner, contents in ((Hdiutil(verify_fails=True), None), (Hdiutil(), bad_contents)):
            with self.subTest(contents=contents):
                with self.assertRaises(dmg_macos.ReleaseError):
                    out, _ = self.build(runner, contents)
                out = self.folder / "out"
                self.assertEqual(sorted(path.name for path in out.iterdir()), [])
        out = self.folder / "out"
        (out / (dmg_macos.PARTIAL + "Angelo-2.2.0-macos-arm64.dmg")).write_bytes(b"killed run")
        self.build(Hdiutil())   # a later run is not refused by a leftover, and sweeps a killed run's copy
        self.assertEqual(sorted(path.name for path in out.iterdir()), ["Angelo-2.2.0-macos-arm64.dmg"])


class SignerOrderTests(unittest.TestCase):
    def test_an_image_is_promoted_only_when_its_last_check_passes(self):
        folder = Path(tempfile.mkdtemp())
        partial = folder / (dmg_macos.PARTIAL + "Angelo-2.2.0-macos-arm64.dmg")
        partial.write_bytes(b"image")
        with self.assertRaises(RuntimeError):
            with dmg_macos.promoted(partial):
                raise RuntimeError("notarization rejected")
        self.assertEqual(list(folder.iterdir()), [], "a rejected image leaves nothing")
        partial.write_bytes(b"image")
        with dmg_macos.promoted(partial) as done:
            pass
        self.assertEqual(done.final, folder / "Angelo-2.2.0-macos-arm64.dmg")
        self.assertEqual([path.name for path in folder.iterdir()], [done.final.name])
        with self.assertRaises(dmg_macos.ReleaseError):   # never strips a prefix a name does not have
            dmg_macos.promote(done.final)


class LivenessTests(unittest.TestCase):
    def test_a_live_process_is_alive_and_an_ended_one_is_not_on_every_platform(self):
        import os
        import subprocess
        import release_files
        ended = subprocess.Popen([sys.executable, "-c", "pass"])
        ended.wait()
        self.assertTrue(release_files.alive(os.getpid()))
        self.assertFalse(release_files.alive(ended.pid))

    def test_windows_never_probes_with_a_signal(self):
        import os
        import release_files
        with mock.patch.object(os, "name", "nt"), mock.patch.object(release_files, "_alive_windows",
                                                                     return_value=True) as probe, \
                mock.patch.object(os, "kill", side_effect=AssertionError("os.kill sends CTRL_C_EVENT on Windows")):
            self.assertTrue(release_files.alive(1234))
        probe.assert_called_once_with(1234)


class LinuxManifestTests(unittest.TestCase):
    def test_a_tree_that_fails_the_check_keeps_no_signed_manifest(self):
        tree = Path(tempfile.mkdtemp())
        (tree / "angelo").write_bytes(b"binary")
        signer = SimpleNamespace(public_key=lambda: "public")
        with mock.patch.object(sign_linux_release, "unsigned_manifest", lambda tree, version, keys: (b"manifest", 1)), \
                mock.patch.object(sign_linux_release, "sign_manifest", lambda *args: b"signature"), \
                mock.patch.object(sign_linux_release.release_manifest, "check_tree",
                                  side_effect=ValueError("hash mismatch")):
            with self.assertRaises(ValueError):
                sign_linux_release.write_manifest(tree, "2.2.0", "key-1", signer)
        self.assertEqual(sorted(path.name for path in tree.iterdir()), ["angelo"])

    def test_a_failed_signature_write_leaves_no_manifest(self):
        tree = Path(tempfile.mkdtemp())
        real = sign_linux_release.place

        def half(tree, manifest, signature):
            (Path(tree) / sign_linux_release.release_manifest.MANIFEST_NAME).write_bytes(manifest)
            raise OSError("disk full")
        signer = SimpleNamespace(public_key=lambda: "public")
        with mock.patch.object(sign_linux_release, "unsigned_manifest", lambda tree, version, keys: (b"manifest", 1)), \
                mock.patch.object(sign_linux_release, "sign_manifest", lambda *args: b"signature"), \
                mock.patch.object(sign_linux_release, "place", half):
            with self.assertRaises(OSError):
                sign_linux_release.write_manifest(tree, "2.2.0", "key-1", signer)
        self.assertIs(sign_linux_release.place, real)
        self.assertEqual(list(tree.iterdir()), [])

    def test_a_tree_that_passes_keeps_its_manifest(self):
        tree = Path(tempfile.mkdtemp())
        signer = SimpleNamespace(public_key=lambda: "public")
        with mock.patch.object(sign_linux_release, "unsigned_manifest", lambda tree, version, keys: (b"manifest", 1)), \
                mock.patch.object(sign_linux_release, "sign_manifest", lambda *args: b"signature"), \
                mock.patch.object(sign_linux_release.release_manifest, "check_tree", return_value="key-1"):
            sign_linux_release.write_manifest(tree, "2.2.0", "key-1", signer)
        manifest = sign_linux_release.release_manifest
        self.assertEqual(sorted(path.name for path in tree.iterdir()), sorted([manifest.MANIFEST_NAME,
                                                                              manifest.SIGNATURE_NAME]))


if __name__ == "__main__":
    unittest.main()
