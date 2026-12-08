# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a break-it review of the build machine's source sends found, each turned into the class it belongs to.

* A Git LFS pointer passed as "exactly the commit" (git status runs it through the clean filter unchanged): sync
  never refused one, and a renamed or re-moded large file kept the old digest and arrived as its pointer. Every send
  refuses pointers now, the machine applies the large-file archive whenever a file differs, and the proof fails
  while any file the build needs real is a pointer.
* A file that became a folder (or the reverse), or a folder kept by an ignored __pycache__, failed every send for
  good; a case-only rename in a full send kept the old spelling, yet the tree was proven.
* Files extracted kept their commit's time, so an older commit sent again was older than the last build.
* Extraction could write outside the tree (links, ``.git`` members, a listed deletion through a linked folder).
* A proven send received again (the machine stopped before its boot recorded it) was refused.

These run the real launcher and machine tools (test_native_windows_source_send.py's fixture) on names and shapes
of their own, not the review's.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2] / "scripts/angelo"
for folder in (HERE, SCRIPTS):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import source_tree  # noqa: E402
from gcp_windows_fake_storage import objects  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from test_native_windows_source_send import ENV, LauncherFixture, git, git_lfs_works  # noqa: E402

SOURCE_HELPERS = ("source_tree.py", "source_extract.py", "source_send.py", "shipped_sources.py",
                  "windows_source_send.ps1", "windows_native_call.ps1")


def case_insensitive(folder):
    probe = Path(folder, "Case-Probe")
    probe.write_text("x")
    try:
        return Path(folder, "case-probe").exists()
    finally:
        probe.unlink()


@unittest.skipIf(os.name == "nt", environment_skip(
    "gcp_windows_validate.sh is a bash launcher run from the macOS workstation, not on Windows"))
@unittest.skipUnless(git_lfs_works(),
                     environment_skip("the launcher is bash with git and Git LFS, run from the workstation"))
class SendHardeningTests(LauncherFixture, unittest.TestCase):
    def launcher(self, command, *extra):
        env = dict(ENV, PATH="%s%s%s" % (self.fake / "bin", os.pathsep, os.environ["PATH"]), FAKE=str(self.fake),
                   ANGELO_GCP_PROJECT="example-project", ANGELO_GCP_ZONE="example-zone-a", ANGELO_GCP_NAME="example-vm",
                   ANGELO_GCP_BUCKET="example-bucket", GIT_LFS_SKIP_SMUDGE="1")
        return subprocess.run(["bash", str(self.repo / "scripts/angelo/gcp_windows_validate.sh"), command, *extra],
                              env=env, capture_output=True, text=True, timeout=120)

    def send_and_receive(self, *extra):
        done = self.redo(None, *extra)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = self.boot()
        self.assertEqual(got.returncode, 0, got.stdout)
        self.assert_tree_is(self.head())
        return got

    def verify(self):
        return self.tool(self.tools, "verify", "--tree", self.tree, "--state", self.state)

    def test_a_large_file_the_build_needs_never_passes_as_its_pointer(self):
        self.send_and_receive()
        # Renamed, then made executable: each arrives real although only its pointer changed in the commit.
        git(self.repo, "mv", "assets/large.bin", "assets/moved.bin")
        git(self.repo, "commit", "-q", "-m", "rename")
        self.send_and_receive()
        os.chmod(self.repo / "assets/moved.bin", 0o755)
        git(self.repo, "add", "assets/moved.bin")
        git(self.repo, "commit", "-q", "-m", "mode")
        self.send_and_receive()
        self.assertEqual(Path(self.tree, "assets/moved.bin").read_text(), "large v1\n")
        # The proof itself fails while one is a pointer (git status alone sees nothing).
        pointer = git(self.repo, "show", "HEAD:assets/moved.bin")
        Path(self.tree, "assets/moved.bin").write_bytes(pointer)
        # As right after a receive's read-tree (no file sizes in the index), git status hashes the file through the
        # LFS clean filter, which passes a pointer unchanged: it cannot tell.
        subprocess.run(["git", "-C", str(self.tree), "read-tree", "HEAD"], env=ENV, capture_output=True, check=True)
        self.assertEqual(self.source_clean(self.head()), [], "git status cannot tell")
        done = self.verify()
        self.assertEqual(done.returncode, 3)
        self.assertIn("1 file(s) the build needs real are Git LFS pointers: assets/moved.bin", done.stdout)
        # The launcher refuses to send a pointer from its own checkout (a clean one, checked out with smudging skipped),
        # by every path.
        Path(self.repo, "assets/moved.bin").unlink()
        subprocess.run(["git", "-C", str(self.repo), "checkout", "--", "assets/moved.bin"],
                       env=dict(ENV, GIT_LFS_SKIP_SMUDGE="1"), check=True, capture_output=True)
        self.assertEqual(Path(self.repo, "assets/moved.bin").read_bytes(), pointer)
        for command in ("redo", "sync"):
            with self.subTest(command):
                done = self.launcher(command)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("Git LFS pointers in place of files the build ships", done.stderr)

    def test_every_git_lfs_file_arrives_real_and_the_proof_counts_all_of_them(self):
        """A Git LFS file outside the folders the build installs (Blender's tests/files, which native suites read)
        arrives real; a delta that leaves it unchanged still restores it over a pointer on the machine; the machine's
        proof reads the Git LFS files from the verified commit, whatever list arrived, and refuses when it cannot read
        them; the launcher refuses a pointer there with the count (2.3.0 R3: tests/files/animation)."""
        held = "tests/files/animation/held.bin"
        self.commit({held: "held v1\n"})
        self.send_and_receive()
        self.assertEqual(Path(self.tree, held).read_text(), "held v1\n")
        pointer = git(self.repo, "show", "HEAD:" + held)
        Path(self.tree, held).write_bytes(pointer)   # the machine holds the pointer; the next commit leaves it alone
        self.commit({"edit.txt": "delta\n"})
        self.send_and_receive()
        self.assertEqual(self.send()["mode"], "delta")
        self.assertEqual(Path(self.tree, held).read_text(), "held v1\n")
        # The proof: a pointer there fails it with the recorded list empty (the inventory is the commit's).
        Path(self.tree, held).write_bytes(pointer)
        (self.state / "lfs-real.txt").write_text("")
        subprocess.run(["git", "-C", str(self.tree), "read-tree", "HEAD"], env=ENV, capture_output=True, check=True)
        done = self.verify()
        self.assertEqual(done.returncode, 3, done.stdout)
        self.assertIn("Git LFS pointers: %s" % held, done.stdout)
        self.assertIn("Git LFS file(s) checked", done.stdout)
        # An inventory that cannot be read refuses; it never shrinks to the list a send carried. The failure is
        # injected where the shared inventory runs git (review d331f437af0: a source_tree.git patch never reached it).
        import shipped_sources
        real_run = shipped_sources.subprocess.run

        def failing(args, *rest, **options):
            if "ls-tree" in args:
                return subprocess.CompletedProcess(args, 128, b"", b"fatal: injected")
            return real_run(args, *rest, **options)

        from unittest import mock
        with mock.patch.object(shipped_sources.subprocess, "run", failing):
            problems = source_tree.verify(self.tree, self.head(), [held])   # a refusal: never an empty list
            self.assertTrue(any(re.search('injected', problem) for problem in problems), problems)
        # A listing that drops a record and still exits 0: the machine's index disagrees, so the proof refuses.
        def dropping(args, *rest, **options):
            done = real_run(args, *rest, **options)
            if "ls-tree" in args:
                kept = [r for r in done.stdout.split(b"\0")[:-1] if not r.endswith(held.encode())]
                return subprocess.CompletedProcess(args, 0, b"".join(r + b"\0" for r in kept), done.stderr)
            return done

        with mock.patch.object(shipped_sources.subprocess, "run", dropping):
            problems = source_tree.verify(self.tree, self.head(), [])   # a refusal: never an empty list
            self.assertTrue(any(re.search('the index and the commit list different files', problem) for problem in problems), problems)
        # A listing that keeps path, mode and blob but reports a pointer's size as 1024 (past the cutoff): git's own
        # size check refuses it, so the pointer is never skipped (review 206c81e33a4).
        def misreporting(args, *rest, **options):
            done = real_run(args, *rest, **options)
            if "ls-tree" in args:
                records = []
                for record in done.stdout.split(b"\0")[:-1]:
                    meta, tab, raw = record.partition(b"\t")
                    if raw == held.encode():
                        meta = meta.rsplit(None, 1)[0] + b"    1024"
                    records.append(meta + tab + raw + b"\0")
                return subprocess.CompletedProcess(args, 0, b"".join(records), done.stderr)
            return done

        with mock.patch.object(shipped_sources.subprocess, "run", misreporting):
            problems = source_tree.verify(self.tree, self.head(), [])   # a refusal: never an empty list
            self.assertTrue(any(re.search('git ls-tree and cat-file disagree', problem) for problem in problems), problems)
        # The launcher refuses a pointer in the folder from its own checkout, and says how many.
        Path(self.repo, held).unlink()
        subprocess.run(["git", "-C", str(self.repo), "checkout", "--", held],
                       env=dict(ENV, GIT_LFS_SKIP_SMUDGE="1"), check=True, capture_output=True)
        self.assertEqual(Path(self.repo, held).read_bytes(), pointer)
        done = self.launcher("redo")
        self.assertNotEqual(done.returncode, 0)
        self.assertRegex(done.stderr, r"\(1 of \d+; the sent tree must hold 0\)")
        self.assertIn(held, done.stderr)

    def test_the_sent_inventory_is_the_commits_pointers_and_every_row_is_checked(self):
        """pack_lfs lists exactly the commit's Git LFS pointer blobs; a git lfs ls-files row it cannot read, or a list
        that leaves a Git LFS file out, refuses the send (review 70bf63007ee MUST)."""
        held = "tests/files/animation/held.bin"
        commit = self.commit({held: "held v1\n"})
        script = 'set -euo pipefail; cd "$1"; source scripts/angelo/gcp_windows_source.sh; pack_lfs "$2" "$3"'
        work = self.root / "inventory-ok"
        work.mkdir()
        done = subprocess.run(["bash", "-c", script, "fixture", str(self.repo), str(work), commit],
                              env=ENV, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        listed = (work / "angelo-lfs-real.txt").read_text().split()
        self.assertIn(held, listed)
        self.assertEqual(sorted(listed), sorted(p for p in git(self.repo, "lfs", "ls-files", "--name-only", commit)
                                                .decode().split("\n") if p))
        self.assertIn("pointers in the sent tree: 0", done.stdout)
        # A fake git lfs that drops a row, or prints one it cannot parse: refused before anything is packed.
        wrong = "sed 's/^[0-9a-f]\\{64\\}\\(.*held.bin\\)$/%s\\1/'" % ("0" * 64)
        for name, filter_ in (("dropped", "grep -v held.bin"), ("garbled", "sed 's/^\\([0-9a-f]*\\) /\\1/'"),
                              ("duplicated", "sed 'p'"), ("wrong-oid", wrong)):
            with self.subTest(name):
                fake = self.root / ("fake-git-" + name)
                (fake / "bin").mkdir(parents=True)
                real = shutil.which("git")
                (fake / "bin/git").write_text('#!/bin/bash\nif [[ $1 == lfs && $2 == ls-files ]]; then "%s" "$@" | %s; '
                                              'exit ${PIPESTATUS[0]}; fi\nexec "%s" "$@"\n' % (real, filter_, real))
                (fake / "bin/git").chmod(0o755)
                work = self.root / ("inventory-" + name)
                work.mkdir()
                env = dict(ENV, PATH="%s%s%s" % (fake / "bin", os.pathsep, ENV.get("PATH", os.environ["PATH"])))
                done = subprocess.run(["bash", "-c", script, "fixture", str(self.repo), str(work), commit],
                                      env=env, capture_output=True, text=True, timeout=60)
                self.assertNotEqual(done.returncode, 0, done.stdout)
                self.assertRegex(done.stderr, "disagree|unexpected git lfs ls-files row|twice|leaves out")
                self.assertFalse((work / "angelo-lfs.tar.gz").exists())

    def test_a_short_git_answer_never_shrinks_either_inventory(self):
        """git cat-file exits 0 but its last record stops right after the header: the sender's and the machine's
        inventories both refuse, never drop that path (review 9da5228e40a MUST)."""
        held = "tests/files/animation/held.bin"
        commit = self.commit({held: "held v1\n"})
        self.assertIn(held, source_tree.lfs_tracked(self.repo, commit))
        fake = self.root / "fake-git-short"
        (fake / "bin").mkdir(parents=True)
        real = shutil.which("git")
        cut = ('import subprocess, sys; done = subprocess.run([sys.argv[1], *sys.argv[2:]], stdin=sys.stdin.buffer, '
               'capture_output=True); out = done.stdout; head = out.rstrip(b"\\n").rsplit(b"\\n", 1)[0]; '
               'last = out.rfind(b" blob "); sys.stdout.buffer.write(out[:out.find(b"\\n", last) + 1]); '
               'sys.exit(done.returncode)')
        (fake / "bin/git").write_text('#!/bin/bash\nfor a in "$@"; do [[ $a == cat-file ]] && exec "%s" -c %s "%s" "$@"; '
                                      'done\nexec "%s" "$@"\n' % (sys.executable, shlex.quote(cut), real, real))
        (fake / "bin/git").chmod(0o755)
        path = "%s%s%s" % (fake / "bin", os.pathsep, os.environ["PATH"])
        from unittest import mock
        with mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaisesRegex(source_tree.SourceTreeError, "short|ended before"):
                source_tree.lfs_tracked(self.repo, commit)
        script = 'set -euo pipefail; cd "$1"; source scripts/angelo/gcp_windows_source.sh; pack_lfs "$2" "$3"'
        work = self.root / "short"
        work.mkdir()
        done = subprocess.run(["bash", "-c", script, "fixture", str(self.repo), str(work), commit],
                              env=dict(ENV, PATH=path), capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("Git LFS inventory of", done.stderr)
        self.assertFalse((work / "angelo-lfs.tar.gz").exists())

    def test_the_proof_requires_every_git_lfs_file_and_reads_a_windows_list(self):
        """An expected Git LFS file that is not on disk fails the proof (skip-worktree can hide it from git status); a
        list written with CRLF reads back as the same paths (review 9da5228e40a SHOULDs)."""
        held = "tests/files/animation/held.bin"
        self.commit({held: "held v1\n"})
        self.send_and_receive()
        listed = self.root / "crlf.txt"
        listed.write_bytes(b"assets/large.bin\r\n" + held.encode() + b"\r\n")
        self.assertEqual(source_tree.read_list(listed), ["assets/large.bin", held])
        # skip-worktree: git status no longer sees the file's absence; the proof still does.
        subprocess.run(["git", "-C", str(self.tree), "update-index", "--skip-worktree", held], env=ENV, check=True,
                       capture_output=True)
        Path(self.tree, held).unlink()
        self.assertEqual(subprocess.run(["git", "-C", str(self.tree), "status", "--porcelain", "--", held], env=ENV,
                                        capture_output=True, text=True).stdout, "")
        problems = source_tree.verify(self.tree, self.head(), [])
        self.assertTrue(any("not regular files in the tree: %s" % held in problem for problem in problems), problems)

    def test_lfs_archive_bytes_must_match_the_selected_commits_oid(self):
        path = "release/datafiles/large.bin"
        current = self.commit({path: "data v2\n"})
        script = 'set -euo pipefail; cd "$1"; source scripts/angelo/gcp_windows_source.sh; pack_lfs "$2" "$3"'
        for commit, code in ((current, 0), (self.first, 1)):
            with self.subTest(commit=commit):
                work = self.root / commit
                work.mkdir()
                done = subprocess.run(["bash", "-c", script, "fixture", str(self.repo), str(work), commit],
                                      env=ENV, capture_output=True, text=True, timeout=30)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                if code:
                    self.assertIn(f"LFS archive bytes do not match the selected commit: {path}", done.stderr)

    def test_redo_uploads_each_source_helper_from_the_selected_commit(self):
        # A clean checkout can hold different bytes from its Git blobs. Force Git to materialize each
        # helper with CRLF so the ordinary sender can proceed through its clean-tree checks.
        paths = {name: f"scripts/angelo/{name}" for name in SOURCE_HELPERS}
        attributes = (self.repo / ".gitattributes").read_text(encoding="utf-8")
        attributes += "".join(f"{path} text eol=crlf\n" for path in paths.values())
        selected = self.commit({".gitattributes": attributes})
        for path in paths.values():
            (self.repo / path).unlink()
        # Refresh the index stat data for the materialized files as a normal
        # checkout does. A CRLF checkout is larger than the canonical LF blob.
        git(self.repo, "checkout-index", "-u", "--", *paths.values())
        self.assertEqual(git(self.repo, "status", "--porcelain", "--untracked-files=no"), b"")
        blobs = {name: git(self.repo, "show", f"{selected}:{path}") for name, path in paths.items()}
        for name, path in paths.items():
            self.assertNotEqual((self.repo / path).read_bytes(), blobs[name], path)
            self.assertEqual(git(self.repo, "hash-object", f"--path={path}", "--", path),
                             git(self.repo, "rev-parse", f"{selected}:{path}"), path)

        receipt = self.fake / "ownership.json"
        slug = "cut220-source-helpers"
        # Capture the live ownership objects in the fake before it copies the first helper.
        self.redo_ok(ANGELO_GCP_EXPECTED_SOURCE=selected, ANGELO_GCP_OWNERSHIP_RECEIPT=str(receipt),
                     ANGELO_VM_LOCK_SLUG=slug,
                     race=("input/send-*/source_tree.py", 'cp "$FAKE/objects.json" "$FAKE/objects-at-upload.json"'))
        meta = json.loads((self.fake / "metadata.json").read_text())
        nonce, lock = meta["angelo-src-nonce"], meta["angelo-lock"]
        self.assertRegex(nonce, r"\A[0-9]+-[0-9]+-[0-9a-f]{32}\Z")
        self.assertEqual(meta["angelo-src-commit"], selected)
        self.assertEqual(meta["angelo-dispatch-failed"], "")
        self.assertEqual(json.loads(receipt.read_text()), {
            "project": "example-project", "zone": "example-zone-a", "vm": "example-vm",
            "commit": selected, "source_nonce": nonce, "lock": lock,
        })
        manifest = self.send()
        self.assertEqual((manifest["commit"], manifest["mode"], manifest["base"]), (selected, "full", ""))

        bundle = self.bucket / "input" / f"send-{nonce}"
        for name, blob in blobs.items():
            with self.subTest(helper=name):
                self.assertEqual((bundle / name).read_bytes(), blob)

        at_upload = json.loads((self.fake / "objects-at-upload.json").read_text())["objects"]
        guard = "gs://example-bucket/angelo-windows-operation"
        lease = "gs://example-bucket/angelo-windows-lease"
        marker = f"gs://example-bucket/LOCK-{slug}"
        self.assertEqual(set(at_upload), {guard, lease, marker})
        self.assertRegex(at_upload[guard]["body"],
                         rf"\Aexample-project\|example-zone-a\|example-vm\|{slug}\|[0-9a-f]{{32}}\n\Z")
        self.assertEqual(at_upload[lease]["generation"], meta["angelo-lock-generation"])
        self.assertEqual(at_upload[lease]["body"],
                         f"example-project|example-zone-a|example-vm|example-bucket|receipt|{selected}|{nonce}|{lock}\n")
        self.assertEqual(at_upload[marker]["body"], f"{lock} example-vm\n")
        self.assertEqual(objects(self.fake), {lease: at_upload[lease], marker: at_upload[marker]})

    def test_a_path_whose_type_changes_arrives_by_full_and_delta_sends(self):
        self.commit({"shape/was-file": "file\n", "shape/was-folder/inner.txt": "inner\n", "pkg/mod.py": "x = 1\n",
                     ".gitignore": "__pycache__/\n"})
        self.send_and_receive()
        Path(self.tree, "pkg/__pycache__").mkdir()   # an ignored leftover keeps the folder
        Path(self.tree, "pkg/__pycache__/mod.cpython-313.pyc").write_bytes(b"pyc")
        self.commit({"shape/was-file/now-inside.txt": "x\n", "shape/was-folder": "now a file\n", "pkg": "now a file\n"},
                    removed=["shape/was-file", "shape/was-folder/inner.txt", "pkg/mod.py"])
        self.assertEqual(self.send_and_receive().returncode, 0)
        self.assertEqual(self.send()["mode"], "delta")
        # And back again, as a full send.
        self.commit({"shape/was-file": "file again\n", "shape/was-folder/inner.txt": "inner again\n"},
                    removed=["shape/was-file/now-inside.txt", "shape/was-folder"])
        self.send_and_receive("--full")
        self.assertEqual(self.send()["mode"], "full")

    def test_a_folder_holding_a_repository_is_never_removed_to_make_way(self):
        self.commit({"vendor/readme.txt": "r\n"})
        self.send_and_receive()
        git(self.tree / "vendor", "init", "-q")
        self.commit({"vendor": "now a file\n"}, removed=["vendor/readme.txt"])
        self.redo(None, "--full")
        done = self.boot()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("holds a git repository", done.stdout)
        self.assertTrue((self.tree / "vendor/.git").is_dir())

    def test_a_case_only_rename_keeps_the_commits_spelling(self):
        self.commit({"scripts/startup/Notes_Mixed.TXT": "one\n", "Folder_Case/item.txt": "two\n"})
        self.send_and_receive()
        git(self.repo, "mv", "scripts/startup/Notes_Mixed.TXT", "scripts/startup/notes_mixed.txt")
        git(self.repo, "mv", "Folder_Case", "folder-case-step")   # one step at a time where case is ignored
        git(self.repo, "mv", "folder-case-step", "folder_case")
        git(self.repo, "commit", "-q", "-m", "case-only renames")
        self.send_and_receive("--full")
        self.assertIn("notes_mixed.txt", os.listdir(self.tree / "scripts/startup"))
        self.assertIn("folder_case", os.listdir(self.tree))
        # A tree spelled otherwise is not the commit.
        os.rename(self.tree / "folder_case", self.tree / "tmp-name")
        os.rename(self.tree / "tmp-name", self.tree / "FOLDER_CASE")
        done = self.verify()
        self.assertEqual(done.returncode, 3)
        if case_insensitive(self.tree):
            self.assertIn("tracked path(s) are spelled otherwise on disk: folder_case/item.txt (on disk: FOLDER_CASE)",
                          done.stdout)

    def test_a_changed_file_is_newer_than_the_last_build_and_an_unchanged_one_keeps_its_time(self):
        self.commit({"source.cpp": "int f() { return 1; }\n"})
        older = self.head()
        self.commit({"source.cpp": "int f() { return 2; }\n"})
        self.send_and_receive()
        kept = Path(self.tree, "keep.txt").stat().st_mtime_ns
        built = time.time()
        time.sleep(0.05)
        git(self.repo, "checkout", "-q", "--detach", older)
        self.send_and_receive("--full")
        self.assertGreater(Path(self.tree, "source.cpp").stat().st_mtime, built)
        self.assertEqual(Path(self.tree, "source.cpp").read_text(), "int f() { return 1; }\n")
        self.assertEqual(Path(self.tree, "keep.txt").stat().st_mtime_ns, kept, "an unchanged file is not rewritten")

    def test_a_proven_send_received_again_is_done(self):
        self.send_and_receive()
        self.commit({"edit.txt": "again\n"})
        self.assertEqual(self.redo().returncode, 0)
        self.assertEqual(self.boot().returncode, 0)
        (self.state / "src.nonce").unlink()   # stopped after the proof, before the boot recorded the send
        done = self.boot()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("is already exactly", done.stdout)

    def test_a_stage_that_writes_into_the_tree_is_named(self):
        self.send_and_receive()
        Path(self.tree, "written-by-a-stage.log.txt").write_text("x\n")
        done = self.tool(self.tools, "leftovers", "--tree", self.tree)
        self.assertEqual(done.returncode, 0, "a report: it removes nothing")
        self.assertIn("leftovers: 1 untracked file(s)", done.stdout)
        self.assertTrue(Path(self.tree, "written-by-a-stage.log.txt").exists())


class ExtractionStaysInsideTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.outside = self.root / "outside"
        self.outside.mkdir()
        (self.outside / "victim.txt").write_text("precious\n")

    def archive(self, name, members):
        path = self.root / name
        with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as tar:
            for member, kind, data in members:
                info = tarfile.TarInfo(member)
                if kind == "file":
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
                else:
                    info.type, info.linkname = {"sym": tarfile.SYMTYPE, "hard": tarfile.LNKTYPE}[kind], data
                    tar.addfile(info)
        return path

    def test_no_member_reaches_outside_the_tree_or_into_its_repository(self):
        cases = {"absolute": [("/" + str(self.outside / "abs.txt").lstrip("/"), "file", b"x")],
                 "parent": [("../outside/up.txt", "file", b"x")],
                 "link out, then through it": [("way", "sym", str(self.outside)), ("way/through.txt", "file", b"x")],
                 "relative link out": [("rel", "sym", "../outside")],
                 "hard link to a file outside": [("hard", "hard", str(self.outside / "victim.txt"))],
                 # A commit never holds one (git archive writes none for this tree); NTFS would need privileges.
                 "link inside the tree": [("plain.txt", "file", b"x"), ("alias", "sym", "plain.txt")],
                 "repository member": [(".git/hooks/post-checkout", "file", b"#!/bin/sh\n")],
                 "nested repository member": [("sub/.GIT/config", "file", b"[core]\n")],
                 "stream": [("ok/name:stream", "file", b"x")]}
        for label, members in cases.items():
            with self.subTest(label):
                tree = self.root / ("tree-" + label.replace(" ", "-"))
                (tree / ".git").mkdir(parents=True)
                with self.assertRaises(source_tree.SourceTreeError):
                    source_tree.extract(tree, [str(self.archive(tree.name + ".tar.gz", members))])
                self.assertEqual(sorted(os.listdir(tree)), [".git"], "nothing was written")
        self.assertEqual(sorted(os.listdir(self.outside)), ["victim.txt"])
        self.assertEqual((self.outside / "victim.txt").read_text(), "precious\n")

    def test_an_existing_link_in_the_tree_is_replaced_never_written_or_deleted_through(self):
        tree = self.root / "tree"
        tree.mkdir()
        try:
            os.symlink(self.outside, tree / "linked", target_is_directory=True)
        except OSError:   # Windows makes one only as an administrator or with Developer Mode (the build machine can).
            self.skipTest(environment_skip("creating a symbolic link needs a privilege this Windows account lacks"))
        os.link(self.outside / "victim.txt", tree / "same-inode.txt")
        listing = self.root / "deleted.txt"
        listing.write_text("linked/victim.txt\n")
        source_tree.extract(tree, [], str(listing))   # a stray linked folder on a deleted path: the link goes
        self.assertFalse(os.path.lexists(tree / "linked"))
        self.assertEqual((self.outside / "victim.txt").read_text(), "precious\n")
        os.symlink(self.outside, tree / "linked", target_is_directory=True)
        source_tree.extract(tree, [str(self.archive("over.tar.gz", [("linked/new.txt", "file", b"inside\n"),
                                                                     ("same-inode.txt", "file", b"replaced\n")]))])
        self.assertFalse((tree / "linked").is_symlink())
        self.assertEqual((tree / "linked/new.txt").read_text(), "inside\n")
        self.assertEqual((tree / "same-inode.txt").read_text(), "replaced\n")
        self.assertEqual(sorted(os.listdir(self.outside)), ["victim.txt"])
        self.assertEqual((self.outside / "victim.txt").read_text(), "precious\n")


class ContractTests(unittest.TestCase):
    def text(self, name):
        return (SCRIPTS / name).read_text(encoding="utf-8")

    def test_the_machine_reports_what_the_stages_leave_and_a_failed_marker_write(self):
        boot = self.text("windows_cloud_bootstrap.ps1")
        stages = boot + self.text("windows_bootstrap_stages.ps1")   # The sent tree's stages, dot-sourced.
        for stage in ('"validate"', '"desktop session"', '"bench"'):
            self.assertIn("Report-Leftovers $src %s" % stage, stages)
        order = [boot.index(marker) for marker in (
            'Invoke-CheckScript "windows_release_validate.ps1"',
            'if ($stages -contains "release" -and (-not $ordinary -or $code -ne 0)) { Upload-Results }',
            'if ($stages -contains "thumbs")', 'Set-Content (Join-Path $state "validate.exit") $code')]
        self.assertEqual(order, sorted(order), "wait-off sees a release failure before the thumbnail build")
        self.assertIn('Write-Host ("source: FAILED to set {0} {1}', self.text("windows_source_send.ps1"))

    def test_the_tools_travel_with_every_send_as_blobs_of_the_selected_commit(self):
        sending = self.text("gcp_windows_source.sh")
        tools = next(line for line in sending.splitlines() if line.startswith("SOURCE_TOOLS=("))
        self.assertCountEqual(tools.removeprefix("SOURCE_TOOLS=(").removesuffix(")").split(),
                              SOURCE_HELPERS)
        snapshot = sending.split("snapshot_windows_inputs() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('source) files=("${SOURCE_TOOLS[@]}")', snapshot)
        self.assertIn('ls-tree "$commit" -- "$path"', snapshot)
        self.assertIn(r'^100(644|755)\ blob\ ', snapshot)
        self.assertIn('cat-file blob "$commit:$path" > "$work/$file"', snapshot)
        send = sending.split("send_source() {", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(send.index('snapshot_windows_inputs "$work/helpers" "$head" source'),
                        send.index('python3 -I -B "$work/helpers/source_tree.py" sendable --tree "$ROOT" --rev "$head"'))
        self.assertIn('for file in "${SOURCE_TOOLS[@]}"; do tools+=("$work/helpers/$file"); done', send)
        self.assertIn('"${tools[@]}" "$prefix/"', send)


if __name__ == "__main__":
    unittest.main()
