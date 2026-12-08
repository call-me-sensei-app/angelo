# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Git LFS files a native suite reads (``inputs=("lfs:<folder>",)``, native_suite_inputs.lfs_files).

2.3.0 R3's Windows release run failed ``test_blender_anim_layers_heldout``: Blender's own animation test files
(tests/files/animation, Git LFS) reached the build machine as their pointers, because the Windows sender packs only
the folders the build installs, and Blender read each pointer as "File format is not supported". The class: a suite
whose inputs are large files depends on how its tree was made, and nothing said so. Here: a suite declares the folder;
a pointer in it FAILS the input (never a skip, never the suite's own red), before any input that could skip the suite;
and every native suite that reads tests/files declares what it reads. The Windows sender now sends every Git LFS file
real (test_native_windows_source_hardening). Blender is never launched.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import native_suite_inputs as inputs  # noqa: E402
import native_suite_manifest as manifest  # noqa: E402

ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
import source_release  # noqa: E402  (EXCLUDED: folders the published sources leave out)
POINTER = (b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 1234\n")


def declared_folders():
    return {name[len(inputs.LFS_PREFIX):] for suite in manifest.SUITES for name in suite.inputs
            if name.startswith(inputs.LFS_PREFIX)}


class LfsFilesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="nsl-")))
        self.folder = self.root / "tests/files/held"
        (self.folder / "deeper").mkdir(parents=True)
        (self.folder / "a.blend").write_bytes(b"BLENDER-v405" + b"\0" * 64)
        (self.folder / "deeper/b.blend").write_bytes(b"BLENDER-v405" + b"\1" * 64)

    def test_real_files_resolve_to_the_folder(self):
        self.assertEqual(inputs.lfs_files("tests/files/held", self.root), str(self.folder))

    def test_one_pointer_fails_the_input_and_names_it_with_the_fix(self):
        (self.folder / "deeper/b.blend").write_bytes(POINTER)
        with self.assertRaises(inputs.Failed) as caught:
            inputs.lfs_files("tests/files/held", self.root)
        self.assertIn("1 of 2 files", str(caught.exception))
        self.assertIn("deeper/b.blend", str(caught.exception))
        self.assertIn("git lfs checkout tests/files/held", str(caught.exception))

    def test_a_missing_or_empty_folder_fails(self):
        (self.root / "tests/files/empty").mkdir()
        for folder in ("tests/files/absent", "tests/files/empty"):
            with self.subTest(folder=folder), self.assertRaisesRegex(inputs.Failed, "missing or empty"):
                inputs.lfs_files(folder, self.root)

    def test_a_folder_name_that_is_not_plain_fails(self):
        for folder in ("../outside", "/abs/path", "tests/files/a.b", "tests//files", ""):
            with self.subTest(folder=folder), self.assertRaisesRegex(inputs.Failed, "plain repository folder"):
                inputs.lfs_files(folder, self.root)

    def test_resolve_reports_a_pointer_as_a_failed_input_never_a_skip(self):
        suite = manifest.Suite("test_blender_fixture_lfs.py", manifest.BACKGROUND, "fixture",
                               inputs=(inputs.LFS_PREFIX + "tests/files/held",))
        (self.folder / "a.blend").write_bytes(POINTER)
        failed = {}
        original = inputs.CHECKOUT
        self.addCleanup(setattr, inputs, "CHECKOUT", original)
        inputs.CHECKOUT = self.root
        values, unavailable = inputs.resolve([suite], {}, str(self.root), failed=failed)
        self.assertEqual((values, unavailable), ({}, {}))
        self.assertIn("1 of 2 files", failed[suite.name])
        (self.folder / "a.blend").write_bytes(b"BLENDER-v405")
        values, unavailable = inputs.resolve([suite], {}, str(self.root), failed={})
        self.assertEqual((values, unavailable), ({suite.name: {}}, {}))   # the files themselves, no variable


    def test_a_tracked_file_missing_from_a_checkout_fails_and_is_named(self):
        """A partial checkout: the folder is non-empty and holds no pointer, but a file the commit tracks there is
        absent. The input fails naming it, before Blender would report the file it could not open."""
        import subprocess
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        fixture_repo = self.root   # a throwaway repository, never the tree under test
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "fixture")):
            subprocess.run(["git", "-C", str(fixture_repo), *args], check=True, capture_output=True, env=env)
        self.assertEqual(inputs.lfs_files("tests/files/held", self.root), str(self.folder))
        (self.folder / "deeper/b.blend").unlink()
        with self.assertRaisesRegex(inputs.Failed, "1 tracked file.*missing from this tree: tests/files/held/deeper/b.blend"):
            inputs.lfs_files("tests/files/held", self.root)
        # A staged deletion leaves the index but not the commit: still a missing input.
        subprocess.run(["git", "-C", str(fixture_repo), "rm", "-q", "--cached", "tests/files/held/deeper/b.blend"],
                       check=True, capture_output=True, env=env)
        with self.assertRaisesRegex(inputs.Failed, "missing from this tree: tests/files/held/deeper/b.blend"):
            inputs.lfs_files("tests/files/held", self.root)

    def test_a_checkout_without_git_on_the_path_is_the_inputs_failure(self):
        (self.root / ".git").mkdir()
        with unittest.mock.patch.object(inputs.subprocess, "run", side_effect=FileNotFoundError(2, "no git")):
            with self.assertRaisesRegex(inputs.Failed, "cannot run git"):
                inputs.lfs_files("tests/files/held", self.root)

    def test_a_pointer_fails_before_another_input_could_skip_the_suite(self):
        suite = manifest.Suite("test_blender_fixture_mixed.py", manifest.BACKGROUND, "fixture",
                               inputs=("godot", inputs.LFS_PREFIX + "tests/files/held"))
        (self.folder / "a.blend").write_bytes(POINTER)
        original = inputs.CHECKOUT
        self.addCleanup(setattr, inputs, "CHECKOUT", original)
        inputs.CHECKOUT = self.root

        def no_godot(env, cache_root):
            raise inputs.Unavailable("no Godot here")

        failed = {}
        values, unavailable = inputs.resolve([suite], {}, str(self.root), failed=failed,
                                             resolvers=dict(inputs.RESOLVERS, godot=(inputs.GODOT_ENV, no_godot)))
        self.assertEqual((values, unavailable), ({}, {}))
        self.assertIn("Git LFS pointers", failed[suite.name])

    def test_an_unreadable_file_is_the_inputs_failure_not_the_runs(self):
        target = self.folder / "a.blend"
        real_open = open

        def refusing(path, *args, **kwargs):
            if Path(path) == target:
                raise PermissionError(13, "injected", str(path))
            return real_open(path, *args, **kwargs)

        with unittest.mock.patch("builtins.open", refusing):
            with self.assertRaisesRegex(inputs.Failed, "cannot read a.blend"):
                inputs.lfs_files("tests/files/held", self.root)


class ManifestTests(unittest.TestCase):
    def test_every_declared_input_is_known_and_its_variable_reaches_the_suite(self):
        for suite in manifest.SUITES:
            for name in suite.inputs:
                if name.startswith(inputs.LFS_PREFIX):
                    self.assertIsNotNone(inputs.LFS_FOLDER.fullmatch(name[len(inputs.LFS_PREFIX):]), suite.name)
                    continue
                self.assertIn(name, inputs.RESOLVERS, suite.name)
                self.assertIn(inputs.RESOLVERS[name][0], suite.options_env, suite.name)

    def test_every_suite_that_reads_tests_files_declares_the_folder(self):
        """Held out: any native suite, not only the one that exposed the gap. The scan sees literal tests/files/<folder>
        mentions in the suite's own script (a path built from parts or reached through a helper is not seen)."""
        reads = re.compile(r"tests/files/([A-Za-z0-9_-]+)")
        missing = []
        for suite in manifest.SUITES:
            script = HERE / suite.script
            if not script.is_file():
                continue
            for folder in sorted(set(reads.findall(script.read_text(encoding="utf-8")))):
                if inputs.LFS_PREFIX + "tests/files/" + folder not in suite.inputs:
                    missing.append("%s reads tests/files/%s" % (suite.name, folder))
        self.assertEqual(missing, [])
        self.assertIn("tests/files/animation", declared_folders())

    def test_every_declared_folder_is_in_the_checkout(self):
        """A folder the published sources leave out (source_release.EXCLUDED: tests/files) may be absent in an
        exported tree; native QA itself fails on it (lfs_files), this host check does not."""
        for folder in sorted(declared_folders()):
            if source_release.excluded(folder) and not (ROOT / folder).exists():
                continue
            self.assertTrue((ROOT / folder).is_dir(), folder)


if __name__ == "__main__":
    unittest.main()
