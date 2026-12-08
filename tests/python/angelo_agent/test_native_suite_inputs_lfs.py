# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Git LFS test files a native suite reads (native_suite_inputs.lfs_folder): the folder is chosen once per run, by
directory identity, and a file the suite reads that is missing or still a Git LFS pointer fails the input, naming
the files and how to restore them, in the checkout's folder (with or without ``.git``) and in the folder
``ANGELO_QA_ANIMATION_FILES`` names. It is never a skip, which left runs green (review-tk-fcb MUST-1, review-tk-fcb2
MUSTs 1-2), and never reaches Blender, which read a pointer as "File format is not supported" (anim-layers' held-out
suite on 2.2.0's Windows candidate)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from host_test_policy import environment_skip, required_skip  # noqa: E402
import native_suite_inputs as inputs  # noqa: E402
import native_suite_manifest as manifest  # noqa: E402
import platform_env  # noqa: E402

NAMES = ("a.blend", "b.blend")
POINTER = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 1234\n"


class LfsFolderTests(unittest.TestCase):
    def folder(self, **files):
        root = Path(tempfile.mkdtemp())
        for name, data in files.items():
            (root / name.replace("_blend", ".blend")).write_bytes(data)
        return root

    def test_a_folder_of_real_files_is_the_input(self):
        root = self.folder(a_blend=b"BLENDER-v504" + b"\0" * 32, b_blend=b"\x28\xb5\x2f\xfd zstd")
        self.assertEqual(inputs.lfs_folder("VAR", root, NAMES)({}, None), str(root.resolve()))

    def test_a_pointer_fails_naming_it_and_the_fetch(self):
        # A pointer in the folder the suite reads fails the input in every mode, never a skip (review-tk-fcb2 MUST-2).
        root = self.folder(a_blend=b"BLENDER-v504", b_blend=POINTER)
        for has_git, repair in ((True, "git lfs pull --include="), (False, "restore them from a copy of the tree")):
            checkout = Path(tempfile.mkdtemp())   # A checkout with .git is told to fetch; a snapshot, to restore.
            if has_git:
                (checkout / ".git").mkdir()
            with self.subTest(has_git=has_git), mock.patch.object(inputs, "CHECKOUT", checkout):
                with self.assertRaises(inputs.Failed) as raised:
                    inputs.lfs_folder("VAR", root, NAMES)({}, None)
                message = str(raised.exception)
                self.assertIn("b.blend", message)
                self.assertIn(repair, message)
                self.assertIn("VAR", message)
                self.assertNotIn("a.blend", message)

    def test_the_variable_names_another_folder(self):
        pointers = self.folder(a_blend=POINTER, b_blend=POINTER)
        real = self.folder(a_blend=b"BLENDER-v504", b_blend=b"BLENDER-v504")
        self.assertEqual(inputs.lfs_folder("VAR", pointers, NAMES)({"VAR": str(real)}, None), str(real.resolve()))

    def test_a_pointer_the_suite_does_not_read_never_suppresses_it(self):
        root = self.folder(a_blend=b"BLENDER-v504", b_blend=b"BLENDER-v504", c_blend=POINTER)
        self.assertEqual(inputs.lfs_folder("VAR", root, NAMES)({}, None), str(root.resolve()))

    def test_a_pointer_in_the_checkout_folder_names_the_fetch_by_its_checkout_path(self):
        root = HERE.parents[2] / "tests/files/animation"
        resolver = inputs.lfs_folder("VAR", root, ("no-such-file.blend",))
        with self.assertRaises(inputs.Failed) as raised:
            resolver({}, None)
        self.assertIn("no-such-file.blend", str(raised.exception))

    def test_an_empty_or_missing_folder_fails(self):
        for root in (self.folder(), Path(tempfile.mkdtemp()) / "missing"):
            with self.assertRaises(inputs.Failed):
                inputs.lfs_folder("VAR", root, NAMES)({}, None)

    def test_the_held_out_animation_suite_declares_it_and_reads_the_variable(self):
        suite = next(s for s in manifest.SUITES if s.name == "test_blender_anim_layers_heldout")
        self.assertIn("animation_files", suite.inputs)
        self.assertIn(inputs.ANIMATION_FILES_ENV, suite.options_env)
        variable, _resolver = inputs.RESOLVERS["animation_files"]
        self.assertEqual(variable, inputs.ANIMATION_FILES_ENV)
        source = (HERE / (suite.name + ".py")).read_text(encoding="utf-8")
        self.assertIn(inputs.ANIMATION_FILES_ENV, source)
        self.assertEqual(inputs.ANIMATION_FILES, HERE.parents[2] / "tests/files/animation")
        files = next(node.value for node in ast.parse(source).body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], "id", None) == "FILES")
        self.assertEqual(ast.literal_eval(files), inputs.HELDOUT_ANIMATION_FILES)   # The files the input checks.

    def test_the_game_rig_legacy_source_suite_reads_the_legacy_action_file(self):
        suite = next(s for s in manifest.SUITES if s.name == "test_blender_game_rig_legacy_source")
        self.assertIn("legacy_action_file", suite.inputs)
        self.assertIn(inputs.ANIMATION_FILES_ENV, suite.options_env)
        variable, resolver = inputs.RESOLVERS["legacy_action_file"]
        self.assertEqual(variable, inputs.ANIMATION_FILES_ENV)
        source = (HERE / (suite.name + ".py")).read_text(encoding="utf-8")
        self.assertIn(inputs.ANIMATION_FILES_ENV, source)
        self.assertIn("legacy-action-without-idroot.blend", source)
        with self.assertRaises(inputs.Failed) as raised:   # A folder the variable names must hold it: never a skip
            resolver({variable: str(self.folder())}, None)   # (review-tk-fcb MUST-1).
        self.assertIn("legacy-action-without-idroot.blend", str(raised.exception))


class _AnimationTrees:
    """A checkout tree and an override folder for both animation suites, resolved as the runner does."""

    SUITES = {"test_blender_anim_layers_heldout": ("animation_files", inputs.HELDOUT_ANIMATION_FILES),
              "test_blender_game_rig_legacy_source": ("legacy_action_file", inputs.LEGACY_ACTION_FILES)}

    def tree(self, content):
        root = Path(tempfile.mkdtemp())
        folder = root / "tests/files/animation"
        folder.mkdir(parents=True)
        for _input, names in self.SUITES.values():
            for name in names:
                (folder / name).write_bytes(content)
        return root, folder

    def run_suites(self, env, checkout_tree=None):
        checkout, checkout_folder = checkout_tree or self.tree(POINTER)   # No .git: lfs_files reads the folder alone.
        resolvers = {name: (inputs.ANIMATION_FILES_ENV, inputs.lfs_folder(inputs.ANIMATION_FILES_ENV,
                                                                           checkout_folder, names))
                     for name, names in self.SUITES.values()}
        suites = [next(s for s in manifest.SUITES if s.name == name) for name in self.SUITES]
        failed = {}
        with mock.patch.object(inputs, "CHECKOUT", checkout):
            values, unavailable = inputs.resolve(suites, env, None, resolvers=resolvers, failed=failed)
        return values, unavailable, failed


class OverrideThroughTheRunnerTests(_AnimationTrees, unittest.TestCase):
    """review-tk-w10 SHOULD: with the checkout's tests/files/animation still Git LFS pointers, ANGELO_QA_ANIMATION_FILES
    naming a folder of the real files lets both animation suites run, through the runner's own resolution
    (``resolve`` with each suite as the manifest declares it). Before, the checkout's ``lfs:`` input failed first and
    the override was never read. A pointer in the folder the variable names still fails the input."""

    def test_the_override_runs_both_suites_while_the_checkout_holds_pointers(self):
        _root, real = self.tree(b"BLENDER-v504" + b"\0" * 32)
        values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: str(real)})
        self.assertEqual((unavailable, failed), ({}, {}))
        for name in self.SUITES:
            self.assertEqual(values[name], {inputs.ANIMATION_FILES_ENV: str(real.resolve())}, name)

    def test_without_the_override_the_checkouts_pointers_fail_both(self):
        values, _unavailable, failed = self.run_suites({})
        self.assertEqual(values, {})
        self.assertEqual(set(failed), set(self.SUITES))
        self.assertTrue(all("Git LFS pointers" in reason for reason in failed.values()), failed)

    def test_pointers_in_the_overrides_folder_fail_too(self):
        _root, pointers = self.tree(POINTER)
        values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: str(pointers)})
        self.assertEqual((values, unavailable), ({}, {}))
        self.assertEqual(set(failed), set(self.SUITES))
        self.assertTrue(all(inputs.ANIMATION_FILES_ENV in reason for reason in failed.values()), failed)


class IncompleteOverrideTests(_AnimationTrees, unittest.TestCase):
    """review-tk-fcb MUST-1 and SHOULD-1: a folder the variable names stands in for the checkout's only whole. A missing
    file or a Git LFS pointer there fails the input (a skip had left a run green); the checkout's folder named another
    way keeps the checkout's full check; a relative variable is resolved once, and the suite is given that absolute
    folder, whatever folder the runner was started in."""

    def partial(self):
        _root, folder = self.tree(b"BLENDER-v504" + b"\0" * 32)
        (folder / inputs.HELDOUT_ANIMATION_FILES[0]).unlink()   # luxo.blend missing,
        (folder / inputs.HELDOUT_ANIMATION_FILES[1]).write_bytes(POINTER)   # dolphin.blend a pointer.
        return folder

    def test_a_partial_override_fails_the_suites_that_read_it(self):
        values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: str(self.partial())})
        self.assertEqual(unavailable, {})   # Never a skip.
        self.assertNotIn("test_blender_anim_layers_heldout", values)
        reason = failed["test_blender_anim_layers_heldout"]
        self.assertIn(inputs.HELDOUT_ANIMATION_FILES[0], reason)
        self.assertIn(inputs.HELDOUT_ANIMATION_FILES[1], reason)
        # The legacy suite's one file is there and real: it runs.
        self.assertIn("test_blender_game_rig_legacy_source", values)

    def keeps_the_checkout_check(self, checkout, folder, spelling):
        values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: str(spelling)},
                                                      checkout_tree=(checkout, folder))
        self.assertEqual((values, unavailable), ({}, {}))
        self.assertEqual(set(failed), set(self.SUITES))
        self.assertTrue(all("lfs:tests/files/animation" in reason for reason in failed.values()), failed)

    def test_the_checkout_folder_spelled_another_way_keeps_the_checkout_check(self):
        checkout, folder = self.tree(POINTER)
        for spelling in (str(checkout / "tests" / "files" / ".." / "files" / "animation"), str(folder) + os.sep):
            with self.subTest(spelling=spelling):
                self.keeps_the_checkout_check(checkout, folder, spelling)

    def test_the_checkout_folder_through_a_link_keeps_the_checkout_check(self):
        checkout, folder = self.tree(POINTER)
        link = checkout / "animation-link"
        try:
            link.symlink_to(folder, target_is_directory=True)
        except (OSError, NotImplementedError) as error:   # Windows without the symlink privilege or Developer Mode.
            self.skipTest(environment_skip("this account cannot create a directory link: %s" % error))
        self.keeps_the_checkout_check(checkout, folder, link)

    def test_a_relative_override_is_resolved_where_the_runner_started_and_given_absolute(self):
        _root, real = self.tree(b"BLENDER-v504" + b"\0" * 32)
        elsewhere = real.parent.parent   # Outside the checkout tree the runner reads.
        relative = os.path.relpath(real, elsewhere)
        previous = os.getcwd()
        os.chdir(elsewhere)
        try:
            values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: relative})
        finally:
            os.chdir(previous)
        self.assertEqual((unavailable, failed), ({}, {}))
        for name in self.SUITES:
            self.assertEqual(values[name], {inputs.ANIMATION_FILES_ENV: str(real.resolve())}, name)
            self.assertTrue(Path(values[name][inputs.ANIMATION_FILES_ENV]).is_absolute())

    def test_the_child_environment_carries_the_validated_absolute_folder(self):
        import run_native_suites as runner
        _root, real = self.tree(b"BLENDER-v504" + b"\0" * 32)
        elsewhere = real.parent.parent
        previous = os.getcwd()
        os.chdir(elsewhere)
        try:
            caller = {"PATH": "/usr/bin:/bin", inputs.ANIMATION_FILES_ENV: os.path.relpath(real, elsewhere)}
            values, _unavailable, _failed = self.run_suites(caller)
        finally:
            os.chdir(previous)
        run_dir = Path(tempfile.mkdtemp()).resolve()
        for name in self.SUITES:
            suite = next(s for s in manifest.SUITES if s.name == name)
            env = runner.plan_suite(suite, run_dir, run_dir / "Angelo", dict(caller, **values[name]))["env"]
            self.assertEqual(env[inputs.ANIMATION_FILES_ENV], str(real.resolve()), name)


def isolated_git_environment(home):
    """This process's environment with none of the workstation's Git configuration: no GIT_* variable, no global or
    system config file, a private HOME (as test_native_snapshot_git's real-repository case)."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                       HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), USERPROFILE=str(home))
    return environment


class EveryModeFailsTests(_AnimationTrees, unittest.TestCase):
    """review-tk-fcb2 MUSTs 1-2: a missing required input fails in every mode, decided once from directory identity."""

    def test_a_snapshot_without_git_missing_a_suite_file_fails_with_the_override_unset_or_aliased(self):
        checkout, folder = self.tree(b"BLENDER-v504" + b"\0" * 32)   # No .git: no tracked inventory.
        (folder / inputs.HELDOUT_ANIMATION_FILES[0]).unlink()
        for env in ({}, {inputs.ANIMATION_FILES_ENV: str(checkout / "tests" / "files" / ".." / "files" / "animation")}):
            with self.subTest(env=env):
                values, unavailable, failed = self.run_suites(env, checkout_tree=(checkout, folder))
                self.assertEqual(unavailable, {})   # Never a skip.
                reason = failed.get("test_blender_anim_layers_heldout", "")
                self.assertIn(inputs.HELDOUT_ANIMATION_FILES[0], reason)
                self.assertIn("restore them from a copy of the tree", reason)   # No .git: git lfs pull cannot.
                self.assertNotIn("git lfs pull", reason)
                self.assertIn("test_blender_game_rig_legacy_source", values)   # Its own file is there.

    def test_a_case_only_alias_keeps_the_checkout_inventory(self):
        checkout, folder = self.tree(b"BLENDER-v504" + b"\0" * 32)
        alias = checkout / "tests" / "files" / "Animation"
        if not alias.is_dir():
            self.skipTest(environment_skip("this volume is case-sensitive: no case-only alias of a folder exists"))
        git = shutil.which("git")
        if git is None:
            self.skipTest(required_skip("git is needed to give the checkout a tracked inventory"))
        (folder / "timeline.blend").write_bytes(b"BLENDER-v504")   # Tracked, read by neither suite.
        # The workstation's Git configuration never reaches the fixture or the runner's inventory lookup (a system or
        # GIT_CONFIG_GLOBAL file that signs commits failed the fixture before the alias was exercised; review-tk-fcb3).
        environment = isolated_git_environment(Path(tempfile.mkdtemp()))

        def run(*args):
            done = subprocess.run([git, "-C", str(checkout), "-c", "user.name=QA", "-c", "user.email=qa@invalid",
                                   "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                                  capture_output=True, text=True, env=environment)
            if done.returncode:
                self.fail("fixture setup: git %s failed (%d): %s" % (" ".join(args), done.returncode,
                                                                     done.stderr.strip() or done.stdout.strip()))

        run("init", "-q")
        run("add", "-A")
        run("commit", "-q", "-m", "fixture")
        (folder / "timeline.blend").unlink()   # Every suite file present; a tracked file outside their lists gone.
        with platform_env.cleared(environment):   # lfs_files' git ls-tree, isolated the same way.
            values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: str(alias) + os.sep},
                                                          checkout_tree=(checkout, folder))
        self.assertEqual((values, unavailable), ({}, {}))
        self.assertEqual(set(failed), set(self.SUITES))
        self.assertTrue(all("timeline.blend" in reason for reason in failed.values()), failed)

    def test_any_iterable_of_suites_is_resolved(self):
        checkout, folder = self.tree(b"BLENDER-v504" + b"\0" * 32)
        resolvers = {name: (inputs.ANIMATION_FILES_ENV, inputs.lfs_folder(inputs.ANIMATION_FILES_ENV, folder, names))
                     for name, names in self.SUITES.values()}
        suites = [next(s for s in manifest.SUITES if s.name == name) for name in self.SUITES]
        with mock.patch.object(inputs, "CHECKOUT", checkout):
            values, unavailable = inputs.resolve(iter(suites), {}, None, resolvers=resolvers, failed={})
        self.assertEqual((set(values), unavailable), (set(self.SUITES), {}))   # An iterator is read twice.

    def test_an_unresolvable_home_folder_fails_naming_the_variable(self):
        values, unavailable, failed = self.run_suites({inputs.ANIMATION_FILES_ENV: "~no-such-user-qa/animation"})
        self.assertEqual((values, unavailable), ({}, {}))
        self.assertEqual(set(failed), set(self.SUITES))
        self.assertTrue(all(inputs.ANIMATION_FILES_ENV in reason for reason in failed.values()), failed)


if __name__ == "__main__":
    unittest.main()
