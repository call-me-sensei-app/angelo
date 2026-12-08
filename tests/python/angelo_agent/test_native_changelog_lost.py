# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""changelog.py lost: a merge that drops release-note lines is named, whichever parent lost them, in whatever shape.

Built on throwaway git repositories (never this checkout's history), so the cases are ones the check was not tuned on:
"ours" and "theirs" resolutions, an export lost on its own, a Highlight lost while its New copy stays, a line both
sides had that the merge deleted on purpose, a rewording named with and without its new line and in another section,
a clean merge, root and plain commits, an octopus merge, unrelated histories, a criss-cross whose best bases disagree,
a parent without the file, a renumbered release with and without its mapping, an older release's copy of a line, and
the errors (exit 2): a file moved away by the merge, a symlink, a blob that is not UTF-8, an export not shaped as
release notes, a shallow clone, bad command-line input. A linked worktree reads the same history. The mutant check
runs every case against broken variants of the check and requires each variant to fail at least one case. The
fixtures' and the guard's git calls run with ambient overrides removed (changelog_lost.git_env) and global and system
config isolated (setUpModule).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
import changelog_lost  # noqa: E402

_spec = importlib.util.spec_from_file_location("angelo_changelog_for_lost", ROOT / "scripts/angelo/changelog.py")
changelog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(changelog)

NOTES = "scripts/addons_core/angelo_agent/assets/release_notes.json"
ENV = changelog_lost.git_env(dict(
    os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_NAME="Test",
    GIT_COMMITTER_EMAIL="test@example.invalid", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))


_ISOLATION = mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def setUpModule():
    _ISOLATION.start()


def tearDownModule():
    _ISOLATION.stop()


def changelog_text(new, highlights=("Base line.",), version="9.1.0"):
    return (f"# Notes\n\n## {version} — Unreleased\nBased on Blender 5.3.0.\n\nSummary.\n\n### Highlights\n"
            + "".join(f"- {h}\n" for h in highlights) + "\n### New\n" + "".join(f"- {b}\n" for b in new))


def export_text(new, highlights=("Base line.",), version="9.1.0"):
    """What `changelog.py export` writes for those notes (the real writer, so the fixture is the app's shape)."""
    return json.dumps(changelog.document(changelog.parse(changelog_text(new, highlights, version))))


class Repo:
    """A throwaway repository: base, a lane that adds "Lane feature.", main that adds "Main feature."."""

    def __init__(self, folder, lane=True):
        self.path = Path(folder)
        self.path.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")
        self.write(["Base line.", "Shared line."])
        self.commit("base")
        if lane:
            self.git("checkout", "-q", "-b", "lane")
            self.write(["Base line.", "Shared line.", "Lane feature."])
            self.commit("lane notes")
            self.git("checkout", "-q", "main")
        self.write(["Main feature.", "Base line.", "Shared line."])
        self.commit("main notes")

    def git(self, *args, check=True, input_text=None):
        return subprocess.run(["git", "-C", str(self.path), *args], env=ENV, capture_output=True, text=True,
                              encoding="utf-8", input=input_text, check=check).stdout.strip()

    def write(self, new, notes=None, highlights=("Base line.",), version="9.1.0"):
        (self.path / "CHANGELOG.md").write_text(changelog_text(new, highlights, version), encoding="utf-8",
                                                newline="\n")
        target = self.path / NOTES
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(export_text(new if notes is None else notes, highlights, version), encoding="utf-8",
                          newline="\n")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def head(self):
        return self.git("rev-parse", "HEAD")

    def merge_ours(self, *branches):
        self.git("merge", "-q", "--no-ff", "--no-edit", "-s", "ours", *(branches or ("lane",)))
        return self.head()

    def merge_as(self, new, notes=None, highlights=("Base line.",), version="9.1.0"):
        """A two-parent merge whose CHANGELOG and export are exactly these lines."""
        self.merge_ours()
        self.write(new, notes, highlights, version)
        self.git("add", "-A")
        self.git("commit", "-q", "--amend", "--no-edit")
        return self.head()


def octopus(repo):
    """main + lane + a second lane ("Other feature."), resolved as main's tree: both lanes' lines lost."""
    repo.git("checkout", "-q", "-b", "other", "main~1")
    repo.write(["Base line.", "Shared line.", "Other feature."])
    repo.commit("other notes")
    repo.git("checkout", "-q", "main")
    return repo.merge_ours("lane", "other")


def unrelated(repo):
    """main merged with a history of its own that adds "Island feature."."""
    repo.git("checkout", "-q", "--orphan", "island")
    repo.git("rm", "-q", "-rf", ".")
    repo.write(["Island feature."])
    repo.commit("island")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-edit", "-s", "ours", "--allow-unrelated-histories", "island")
    return repo.head()


def no_file_side(repo):
    """A lane that deleted the export (a parent without the file); the merge keeps main's export."""
    repo.git("checkout", "-q", "lane")
    repo.git("rm", "-q", NOTES)
    repo.commit("lane drops the export")
    repo.git("checkout", "-q", "main")
    return repo.merge_ours()


LANE, MAIN = ("9.1.0", "New", "Lane feature."), ("9.1.0", "New", "Main feature.")
# Each case: (name, how to build the merge, reworded, the exact losses expected as {(path, parent, section, text)}).
CASES = (
    ("ours resolution", lambda r: r.merge_ours(), None,
     {("CHANGELOG.md", 2, *LANE), (NOTES, 2, *LANE)}),
    ("theirs resolution", lambda r: r.merge_as(["Base line.", "Shared line.", "Lane feature."]), None,
     {("CHANGELOG.md", 1, *MAIN), (NOTES, 1, *MAIN)}),
    ("export lost alone", lambda r: r.merge_as(["Main feature.", "Base line.", "Shared line.", "Lane feature."],
                                               notes=["Main feature.", "Base line.", "Shared line."]), None,
     {(NOTES, 2, *LANE)}),
    ("clean merge", lambda r: r.merge_as(["Main feature.", "Base line.", "Shared line.", "Lane feature."]), None,
     set()),
    ("shared line deleted on purpose", lambda r: r.merge_as(["Main feature.", "Base line.", "Lane feature."]), None,
     set()),
    ("rewording named, new line present",
     lambda r: r.merge_as(["Main feature.", "Base line.", "Shared line.", "Lane feature, reworded."]),
     {"Lane feature.": "Lane feature, reworded."}, set()),
    ("rewording named, new line missing", lambda r: r.merge_ours(), {"Lane feature.": "Lane feature, reworded."},
     {("CHANGELOG.md", 2, *LANE), (NOTES, 2, *LANE)}),
    ("octopus", octopus, None,
     {("CHANGELOG.md", 2, *LANE), (NOTES, 2, *LANE), ("CHANGELOG.md", 3, "9.1.0", "New", "Other feature."),
      (NOTES, 3, "9.1.0", "New", "Other feature.")}),
    ("unrelated histories", unrelated, None,
     {("CHANGELOG.md", 2, "9.1.0", "New", "Island feature."), (NOTES, 2, "9.1.0", "New", "Island feature.")}),
    ("parent without the file", no_file_side, None, {("CHANGELOG.md", 2, *LANE)}),
)


def highlight_lost(repo):
    """The lane promotes its line to Highlights too; the merge keeps it in New only."""
    repo.git("checkout", "-q", "lane")
    repo.write(["Base line.", "Shared line.", "Lane feature."], highlights=("Base line.", "Lane feature."))
    repo.commit("lane highlight")
    repo.git("checkout", "-q", "main")
    return repo.merge_as(["Main feature.", "Base line.", "Shared line.", "Lane feature."])


CASES += (("highlight lost, New kept", highlight_lost, None,
           {("CHANGELOG.md", 2, "9.1.0", "Highlights", "Lane feature."), (NOTES, 2, "9.1.0", "Highlights", "Lane feature.")}),)


def criss_cross(repo):
    """Two best bases that disagree: the lane tip has "Lane feature.", main's tip does not. Both cross merges carry it,
    and a line counts as pre-existing only if every best base has it, so it was added; the final merge drops it, and
    "Shared line.", which both bases have (a deletion on purpose)."""
    both = ["Main feature.", "Base line.", "Shared line.", "Lane feature."]
    repo.git("checkout", "-q", "-b", "a2", "lane")
    repo.git("merge", "-q", "--no-ff", "--no-edit", "-s", "ours", "main")
    repo.write(both)
    repo.git("add", "-A")
    repo.git("commit", "-q", "--amend", "--no-edit")
    repo.git("checkout", "-q", "-b", "b2", "main")
    repo.git("merge", "-q", "--no-ff", "--no-edit", "-s", "ours", "lane")
    repo.write(both)
    repo.git("add", "-A")
    repo.git("commit", "-q", "--amend", "--no-edit")
    repo.git("merge", "-q", "--no-ff", "--no-edit", "-s", "ours", "a2")
    repo.write(["Main feature.", "Base line."])
    repo.git("add", "-A")
    repo.git("commit", "-q", "--amend", "--no-edit")
    return repo.head()


def renumbered(repo):
    """The merge keeps every line but renames the release 9.1.0 to 9.2.0."""
    return repo.merge_as(["Main feature.", "Base line.", "Shared line.", "Lane feature."], version="9.2.0")


CASES += (
    ("criss-cross, bases disagree", criss_cross, None,
     {("CHANGELOG.md", n, *LANE) for n in (1, 2)} | {(NOTES, n, *LANE) for n in (1, 2)}),
    ("replacement only in another section",
     lambda r: r.merge_as(["Main feature.", "Base line.", "Shared line."],
                          highlights=("Base line.", "Lane feature, reworded.")),
     {"Lane feature.": "Lane feature, reworded."}, {("CHANGELOG.md", 2, *LANE), (NOTES, 2, *LANE)}),
)


def run_case(build, reworded, release_map=None):
    with tempfile.TemporaryDirectory() as folder:
        repo = Repo(folder)
        merge = build(repo)
        return set(changelog_lost.check_merge(repo.path, merge, reworded=reworded, release_map=release_map))


class LostUnitsTest(unittest.TestCase):
    def test_units_keep_their_section(self):
        md = changelog_lost.units("CHANGELOG.md", changelog_text(["One"], highlights=("One",)))
        self.assertEqual(md, {("9.1.0", "summary", "Summary."), ("9.1.0", "Highlights", "One"),
                              ("9.1.0", "heading", "New"), ("9.1.0", "New", "One")})
        self.assertEqual(md, changelog_lost.units(NOTES, export_text(["One"], highlights=("One",))))
        self.assertEqual(changelog_lost.units(NOTES, export_text(["x"], highlights=("y",))),
                         {("9.1.0", "summary", "Summary."), ("9.1.0", "Highlights", "y"), ("9.1.0", "heading", "New"),
                          ("9.1.0", "New", "x")})
        older = (changelog_text(["One"]) + "\n## 9.0.0 — 2026-01-01\nBased on Blender 5.3.0.\n\nOld.\n\n"
                 "### Highlights\n- One\n\n### New\n- One\n")
        self.assertIn(("9.0.0", "New", "One"), changelog_lost.units("CHANGELOG.md", older))
        self.assertEqual(changelog_lost.units("CHANGELOG.md", None), set())

    def test_an_export_that_is_not_release_notes_is_an_error_not_an_empty_file(self):
        good = json.loads(export_text(["x"]))
        no_title = json.loads(export_text(["x"]))
        del no_title["releases"][0]["title"]   # every tracked line kept, but the app's loader finds no notes
        twice = json.loads(export_text(["x"]))
        twice["releases"].append(dict(twice["releases"][0]))
        bad_heading = json.loads(export_text(["x"]))
        bad_heading["releases"][0]["sections"][0]["heading"] = "Misc"
        self.assertTrue(changelog_lost.units(NOTES, json.dumps(good)))
        for bad in ("{not json", "{}", '{"schema": 1, "product": "Angelo", "releases": null}',
                    '{"schema": 1, "product": "Angelo", "releases": []}', json.dumps(no_title), json.dumps(twice),
                    json.dumps(bad_heading)):
            with self.subTest(bad[:40]), self.assertRaises(changelog_lost.LostCheckError):
                changelog_lost.units(NOTES, bad)
        no_highlights = json.loads(export_text(["x"]))
        no_highlights["releases"][0]["highlights"] = []
        no_summary = json.loads(export_text(["x"]))
        no_summary["releases"][0]["summary"] = ""
        wrong_title = json.loads(export_text(["x"]))
        wrong_title["releases"][0]["title"] = "Angelo 9"
        for bad in (no_highlights, no_summary, wrong_title):
            with self.subTest(json.dumps(bad)[:60]), self.assertRaises(changelog_lost.LostCheckError):
                changelog_lost.units(NOTES, json.dumps(bad))
        with self.assertRaises(changelog_lost.LostCheckError):   # both sides' release kept after a conflict
            changelog_lost.units("CHANGELOG.md", changelog_text(["x"]) + changelog_text(["y"]).split("\n", 2)[2])
        with self.assertRaises(changelog_lost.LostCheckError):   # a heading the changelog's grammar refuses
            changelog_lost.units("CHANGELOG.md", changelog_text(["x"]).replace("## 9.1.0 — Unreleased", "## 9.1.0 draft"))

    def test_reworded_pairs_and_files_are_validated(self):
        self.assertEqual(changelog_lost.parse_reworded(["Old.=>New."]), {"Old.": "New."})
        with self.assertRaises(ValueError):
            changelog_lost.parse_reworded(["no arrow"])
        with tempfile.TemporaryDirectory() as folder:
            for bad in ("null", "[[\"a\", \"b\"]]", "{\"a\": null}", "{\"a\": 3}", "{\"\": \"b\"}", "not json",
                        "{\"a\": \"b\", \"a\": \"c\"}", "{\" a\": \"b\"}"):
                path = Path(folder) / "reworded.json"
                path.write_text(bad, encoding="utf-8")
                with self.subTest(bad), self.assertRaises(ValueError):
                    changelog_lost.parse_reworded(file=str(path))
            path.write_text(json.dumps({"- Old.": "New."}), encoding="utf-8")
            self.assertEqual(changelog_lost.parse_reworded(file=str(path)), {"- Old.": "New."})   # exact text kept
            with self.assertRaises(ValueError):   # the file and a pair name two different new wordings
                changelog_lost.parse_reworded(["- Old.=>Other."], file=str(path))
        self.assertEqual(changelog_lost.parse_release_map(["2.2.0=>2.3.0"]), {"2.2.0": "2.3.0"})
        for bad in ("2.2=>2.3", "2.2.0", "2.2.0=>x"):
            with self.subTest(bad), self.assertRaises(ValueError):
                changelog_lost.parse_release_map([bad])

    def test_git_overrides_are_removed(self):
        env = changelog_lost.git_env({"GIT_DIR": "/elsewhere", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "x",
                                      "GIT_CONFIG_VALUE_0": "y", "PATH": "/bin"})
        self.assertNotIn("GIT_DIR", env)
        self.assertFalse([k for k in env if k.startswith("GIT_CONFIG_")])
        self.assertEqual(env["GIT_PAGER"], "cat")
        self.assertEqual(env["GIT_NO_REPLACE_OBJECTS"], "1")


class LostMergeTest(unittest.TestCase):
    def test_every_case(self):
        for name, build, reworded, expected in CASES:
            with self.subTest(name):
                self.assertEqual(run_case(build, reworded), expected)

    def test_releases_keep_their_identity(self):
        old, new = ("9.0.0", "New", "One"), ("9.1.0", "New", "One")
        # An older release's copy is neither the baseline nor proof that the newer line was kept.
        self.assertEqual(changelog_lost.lost_units({old}, {old, new}, {old}), {new})
        self.assertFalse(changelog_lost._accepted(new, {"One": "Two"}, {("9.0.0", "New", "Two")}))
        self.assertTrue(changelog_lost._accepted(new, {"One": "Two"}, {("9.1.0", "New", "Two")}))

    def test_a_renumbered_release_needs_its_mapping(self):
        lost = run_case(renumbered, None)
        self.assertIn(("CHANGELOG.md", 2, *LANE), lost)
        self.assertEqual(run_case(renumbered, None, release_map={"9.1.0": "9.2.0"}), set())
        # Deleting a line every base had is still a deletion on purpose under the new number.
        deleted = lambda r: r.merge_as(["Main feature.", "Base line.", "Lane feature."], version="9.2.0")
        self.assertEqual(run_case(deleted, None, release_map={"9.1.0": "9.2.0"}), set())
        # A replacement left under the old number (the result keeps a 9.1.0 entry holding it) is not in 9.2.0.
        def left(repo):
            repo.merge_ours()
            text = (changelog_text(["Main feature.", "Base line.", "Shared line."], version="9.2.0")
                    + "\n## 9.1.0 — 2026-01-01\nBased on Blender 5.3.0.\n\nOld.\n\n### Highlights\n- Base line.\n"
                    + "\n### New\n- Lane feature, reworded.\n")
            (repo.path / "CHANGELOG.md").write_text(text, encoding="utf-8", newline="\n")
            (repo.path / NOTES).write_text(json.dumps(changelog.document(changelog.parse(text))), encoding="utf-8",
                                           newline="\n")
            repo.git("add", "-A")
            repo.git("commit", "-q", "--amend", "--no-edit")
            return repo.head()
        lost = run_case(left, {"Lane feature.": "Lane feature, reworded."}, release_map={"9.1.0": "9.2.0"})
        self.assertIn(("CHANGELOG.md", 2, "9.2.0", "New", "Lane feature."), lost)
        self.assertIn((NOTES, 2, "9.2.0", "New", "Lane feature."), lost)

    def test_dating_a_release_keeps_its_lines(self):
        def dated(repo):
            merge = repo.merge_as(["Main feature.", "Base line.", "Shared line.", "Lane feature."])
            for name in ("CHANGELOG.md",):
                path = repo.path / name
                path.write_text(path.read_text(encoding="utf-8").replace("— Unreleased", "— 2026-12-06"),
                                encoding="utf-8", newline="\n")
            repo.git("add", "-A")
            repo.git("commit", "-q", "--amend", "--no-edit")
            return repo.head()
        self.assertEqual(run_case(dated, None), set())

    def test_an_ambiguous_release_map_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            merge = repo.merge_ours()
            lines = []
            # Every commit here already has 9.1.0: mapping 9.0.0 onto it is harmless, mapping 9.1.0 onto itself is not.
            self.assertEqual(changelog_lost.main(repo.path, [merge], out=lines.append, release_map={"9.0.0": "9.1.0"}), 1)
            with mock.patch.object(changelog_lost, "units", lambda path, text, where=None, real=changelog_lost.units:
                                   real(path, text, where) | ({("9.2.0", "New", "Lane feature.")} if text else set())):
                self.assertEqual(changelog_lost.main(repo.path, [merge], out=lines.append,
                                                     release_map={"9.1.0": "9.2.0"}), 2)
            self.assertIn("ambiguous", lines[-1])

    def test_git_that_cannot_start_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            merge = repo.merge_ours()
            lines = []
            with mock.patch.object(changelog_lost.subprocess, "run", side_effect=FileNotFoundError("git")):
                self.assertEqual(changelog_lost.main(repo.path, [merge], out=lines.append), 2)
            self.assertTrue(lines[-1].startswith("ERROR git could not start"))

    def test_a_keep_both_resolution_with_two_release_blocks_is_an_error(self):
        # Both parents' "## 9.1.0" blocks survive a conflict; the export (regenerated from main's notes plus the lane's
        # line) holds every line, so only the release rules can tell.
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            repo.merge_ours()
            ours = changelog_text(["Main feature.", "Base line.", "Shared line."])
            theirs = changelog_text(["Base line.", "Shared line.", "Lane feature."]).split("\n", 2)[2]
            (repo.path / "CHANGELOG.md").write_text(ours + "\n" + theirs, encoding="utf-8", newline="\n")
            (repo.path / NOTES).write_text(export_text(["Main feature.", "Base line.", "Shared line.", "Lane feature."]),
                                           encoding="utf-8", newline="\n")
            repo.git("add", "-A")
            repo.git("commit", "-q", "--amend", "--no-edit")
            lines = []
            self.assertEqual(changelog_lost.main(repo.path, [repo.head()], out=lines.append), 2)
            self.assertTrue(lines[-1].startswith("ERROR ") and "CHANGELOG.md" in lines[-1], lines[-1])

    def test_the_report_is_utf8_on_any_console(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            repo.git("checkout", "-q", "lane")
            repo.write(["Base line.", "Shared line.", "Lane › feature."])
            repo.commit("lane line with a guillemet")
            repo.git("checkout", "-q", "main")
            merge = repo.merge_ours()
            env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
            done = subprocess.run([sys.executable, str(ROOT / "scripts/angelo/changelog.py"), "lost", "--repo",
                                   str(repo.path), merge], env=env, capture_output=True)
            self.assertEqual(done.returncode, 1, done.stderr.decode("utf-8", "replace"))
            self.assertIn("Lane › feature.", done.stdout.decode("utf-8"))

    def test_a_folder_inside_the_repository_reads_from_the_root(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            merge = repo.merge_ours()
            nested = repo.path / "scripts" / "addons_core"
            self.assertEqual(set(changelog_lost.check_merge(nested, merge)), set(changelog_lost.check_merge(repo.path, merge)))
            self.assertIn(("CHANGELOG.md", 2, *LANE), set(changelog_lost.check_merge(nested, merge)))

    def test_unreadable_inputs_are_errors(self):
        def symlink(repo):
            repo.merge_ours()
            blob = repo.git("hash-object", "-w", "--stdin", input_text="elsewhere.md")
            repo.git("update-index", "--cacheinfo", f"120000,{blob},CHANGELOG.md")
            repo.git("commit", "-q", "--amend", "--no-edit")
            return repo.head()

        def not_utf8(repo):
            repo.merge_ours()
            (repo.path / "CHANGELOG.md").write_bytes(b"# Notes\n\n## 9.1.0 \xff\xfe\n- Main feature.\n")
            repo.git("add", "-A")
            repo.git("commit", "-q", "--amend", "--no-edit")
            return repo.head()

        def broken_export(repo):
            repo.merge_ours()
            (repo.path / NOTES).write_text('{"releases": null}', encoding="utf-8")
            repo.git("add", "-A")
            repo.git("commit", "-q", "--amend", "--no-edit")
            return repo.head()

        for build in (symlink, not_utf8, broken_export):
            with self.subTest(build.__name__), tempfile.TemporaryDirectory() as folder:
                repo = Repo(folder)
                merge = build(repo)
                with self.assertRaises(changelog_lost.LostCheckError):
                    changelog_lost.check_merge(repo.path, merge)
                lines = []
                self.assertEqual(changelog_lost.main(repo.path, [merge], out=lines.append), 2)

    def test_a_shallow_clone_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(Path(folder) / "full")
            repo.merge_ours()
            shallow = Path(folder) / "shallow"
            subprocess.run(["git", "clone", "-q", "--depth", "1", (repo.path.resolve()).as_uri(), str(shallow)],
                           env=ENV, capture_output=True, check=True)
            lines = []
            self.assertEqual(changelog_lost.main(shallow, ["HEAD"], out=lines.append), 2)
            self.assertIn("shallow", lines[-1])

    def test_a_linked_worktree_reads_the_same_history(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(Path(folder) / "main")
            merge = repo.merge_ours()
            tree = Path(folder) / "linked"
            repo.git("worktree", "add", "-q", "--detach", str(tree), merge)
            self.assertEqual(set(changelog_lost.check_merge(tree, merge)), set(changelog_lost.check_merge(repo.path, merge)))
            self.assertIn(("CHANGELOG.md", 2, *LANE), set(changelog_lost.check_merge(tree, merge)))
            self.assertEqual(set(changelog_lost.check_merge(tree / "scripts", merge)),
                             set(changelog_lost.check_merge(tree, merge)))

    def test_root_and_plain_commits_have_nothing_to_check(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder, lane=False)
            self.assertEqual(changelog_lost.check_merge(repo.path, repo.head()), [])
            self.assertEqual(changelog_lost.check_merge(repo.path, repo.git("rev-list", "--max-parents=0", "HEAD")), [])

    def test_a_merge_that_moves_the_file_away_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            repo.merge_ours()
            repo.git("mv", NOTES, NOTES + ".moved")
            repo.git("commit", "-q", "--amend", "--no-edit")
            with self.assertRaises(changelog_lost.LostCheckError):
                changelog_lost.check_merge(repo.path, repo.head())
            lines = []
            self.assertEqual(changelog_lost.main(repo.path, [repo.head()], out=lines.append), 2)
            self.assertTrue(lines[-1].startswith("ERROR "))

    def test_the_command_takes_flags_between_merges_and_exits_by_result(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Repo(folder)
            lost = repo.merge_ours()
            repo.git("checkout", "-q", "-b", "clean", "main~1")
            repo.git("merge", "-q", "--no-ff", "--no-edit", "-s", "ours", "lane")
            repo.write(["Main feature.", "Base line.", "Shared line.", "Lane feature."])
            repo.git("add", "-A")
            repo.git("commit", "-q", "--amend", "--no-edit")
            clean = repo.head()
            lines = []
            self.assertEqual(changelog_lost.main(repo.path, [lost], out=lines.append), 1)
            self.assertTrue(any(line.startswith("LOST ") and "parent 2 CHANGELOG.md [9.1.0 / New]: Lane feature." in line
                                for line in lines))
            self.assertEqual(changelog.main(["lost", "--repo", str(repo.path), lost]), 1)
            self.assertEqual(changelog.main(["lost", clean, "--repo", str(repo.path)]), 0)
            self.assertEqual(changelog.main(["lost", "--repo", str(repo.path), clean, "--reworded",
                                             "Lane feature.=>Main feature.", lost]), 0)
            for bad in (["--reworded", "no arrow"], ["--release-map", "9.1=>9.2"]):
                with self.subTest(bad), self.assertRaises(SystemExit) as stop:
                    changelog.main(["lost", "--repo", str(repo.path), lost, *bad])
                self.assertEqual(stop.exception.code, 2)


class MutantTest(unittest.TestCase):
    """Each broken variant of the check must fail at least one case, or the cases could not tell it from the real one."""

    MUTANTS = {
        "finds nothing": ("lost_units", lambda base, side, result: set()),
        "ignores the merge base": ("lost_units", lambda base, side, result: side - result),
        "ignores the export": ("units", lambda path, text, where=None, real=changelog_lost.units:
                               set() if path.endswith(".json") else real(path, text, where)),
        "drops the section": ("units", lambda path, text, where=None, real=changelog_lost.units:
                              {(r, "", line) for r, _, line in real(path, text, where)}),
        "takes a named rewording without its new line": ("_accepted", lambda unit, reworded, result:
                                                         changelog_lost._named(unit[2], reworded) is not None),
        "takes any best base's lines as pre-existing": ("baseline_of", lambda base_sets:
                                                       set().union(*base_sets) if base_sets else set()),
        "no merge base for unrelated histories is an error": ("merge_bases", lambda repo, parents, real=changelog_lost.merge_bases:
                                                               real(repo, parents) or (_ for _ in ()).throw(
                                                                   changelog_lost.LostCheckError("no base"))),
    }

    def caught(self):
        found = []
        for case, build, reworded, expected in CASES:
            try:
                if run_case(build, reworded) != expected:
                    found.append(case)
            except changelog_lost.LostCheckError:
                found.append(case)
        return found

    def test_every_mutant_fails_a_case(self):
        for mutant, (name, fake) in self.MUTANTS.items():
            with self.subTest(mutant), mock.patch.object(changelog_lost, name, fake):
                self.assertTrue(self.caught(), f"no case catches the mutant {mutant!r}")

    def test_checking_only_two_parents_is_a_mutant_too(self):
        real = changelog_lost.check_merge

        def first_two(repo, merge, files=changelog_lost.FILES, reworded=None, release_map=None):
            return [f for f in real(repo, merge, files, reworded, release_map) if f[1] <= 2]

        with mock.patch.object(changelog_lost, "check_merge", first_two):
            self.assertIn("octopus", self.caught())


if __name__ == "__main__":
    unittest.main()
