# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Installing a motion pack (motion_install), with a stand-in for the verified download: nothing downloads before
every licence is accepted, files land in Hugging Face's cache layout with refs/main, a cancel keeps nothing half
recorded, the record says which licences were accepted, and removing a pack keeps files another pack still uses.
No Blender, no network."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import motion_install as I, motion_models as M, update_download  # noqa: E402


class FakeFetch:
    """Writes a file of the pinned size where the real fetch would, records the URLs."""

    def __init__(self, cancel_after=None):
        self.urls, self.cancel_after = [], cancel_after

    def __call__(self, expected, target, progress=None, cancel=None):
        if self.cancel_after is not None and len(self.urls) >= self.cancel_after:
            raise update_download.DownloadError("cancelled")
        self.urls.append(expected.url)
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as out:
            out.truncate(expected.size)
        if progress:
            progress(expected.size, expected.size)
        return target


ACCEPT_MB = {"nvidia-open-model-agreement": "2026-11-27T01:00:00Z"}


class Install(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.base = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_nothing_downloads_before_every_licence_is_accepted(self):
        fetch = FakeFetch()
        with self.assertRaises(I.InstallError) as caught:
            I.Installer(self.base, "motionbricks", {}, fetch=fetch).start()
        self.assertEqual(caught.exception.code, "licence_not_accepted")
        self.assertEqual(fetch.urls, [])

    def test_a_pack_lands_in_the_cache_layout_from_the_mirror_and_is_recorded(self):
        fetch = FakeFetch()
        job = I.Installer(self.base, "motionbricks", ACCEPT_MB, fetch=fetch, clock=lambda: 1764205200)
        job.run()
        self.assertEqual(job.state["phase"], "done", job.state)
        self.assertEqual(job.state["done"], M.pack_size("motionbricks"))
        self.assertTrue(all(u.startswith(M.MIRROR + "/motionbricks-soma-rp-v1/54fc563aeaaf/") for u in fetch.urls))
        self.assertFalse(any("fp16" in u for u in fetch.urls))            # The FP32 graph only.
        self.assertTrue(I.installed(self.base, "motionbricks"))
        record = json.loads((self.base / I.MANIFEST).read_text())["packs"]["motionbricks"]
        self.assertEqual(record["accepted"], ACCEPT_MB)
        self.assertTrue((self.base / "models" / "NOTICE-nvidia-open-model-agreement.txt").exists())

    def test_a_cancelled_install_is_not_recorded_as_installed(self):
        job = I.Installer(self.base, "motionbricks", ACCEPT_MB, fetch=FakeFetch(cancel_after=1))
        job.run()
        self.assertEqual(job.state["phase"], "cancelled")
        self.assertFalse(I.installed(self.base, "motionbricks"))

    def test_a_missing_or_short_file_means_not_installed(self):
        job = I.Installer(self.base, "motionbricks", ACCEPT_MB, fetch=FakeFetch())
        job.run()
        model, file = M.pack_files("motionbricks")[0]
        path = M.hf_cache_path(self.base / "models", model, file)
        with open(path, "r+b") as handle:
            handle.truncate(file.size - 1)
        self.assertFalse(I.installed(self.base, "motionbricks"))

    def test_removing_a_pack_keeps_the_files_another_pack_uses(self):
        model_id = "motionbricks-soma-rp-v1"
        small = M.Pack("motionbricks-small", (model_id,), {model_id: ("soma/soma_n1.json", "LICENSE.md")})
        with mock.patch.dict(M.PACKS, {small.id: small}):
            for pack in ("motionbricks", small.id):
                I.Installer(self.base, pack, ACCEPT_MB, fetch=FakeFetch()).run()
            I.remove(self.base, "motionbricks")
            self.assertFalse(I.installed(self.base, "motionbricks"))
            self.assertTrue(I.installed(self.base, small.id))           # The shared manifest and licence stay.
        model = M.MODELS["motionbricks-soma-rp-v1"]
        fp32 = next(f for f in model.files if f.path.endswith("fp32.onnx"))
        self.assertFalse(M.hf_cache_path(self.base / "models", model, fp32).exists())

    def test_a_pack_is_offered_exactly_when_every_file_is_pinned(self):
        accepted = {l.id: "2026-11-27T01:00:00Z" for l in M.pack_licences("kimodo")}
        job = I.Installer(self.base, "kimodo", accepted, fetch=FakeFetch())
        job.check()   # Mirrored and pinned: nothing refuses it.
        llama = M.MODELS["meta-llama-3-8b-instruct"]
        unpinned = M.File(llama.files[0].path, None, None)
        import dataclasses
        with mock.patch.dict(M.MODELS, {llama.id: dataclasses.replace(llama, files=(unpinned,) + llama.files[1:])}):
            with self.assertRaises(I.InstallError) as caught:
                job.check()
        self.assertEqual(caught.exception.code, "not_mirrored")



class RuntimeSetup(unittest.TestCase):
    """2.2.0 break-it v3 NIT 3 and 4: the runtime installer's progress, children, roots and lock."""

    def test_pip_version_and_raw_progress_lines(self):
        from angelo_agent import motion_runtime as R
        self.assertEqual(R._pip_version("py", {}, lambda *a, **k: (0, ["pip 25.1.1 from /x (python 3.12)"])), (25, 1))
        self.assertEqual(R._pip_version("py", {}, lambda *a, **k: (1, ["No module named pip"])), (0, 0))
        match = R._PROGRESS.match("Progress 1048576 of 2524000000")
        self.assertEqual((int(match.group(1)), int(match.group(2))), (1048576, 2524000000))
        self.assertIsNone(R._PROGRESS.match("Collecting torch==2.9.1"))

    def test_a_child_still_running_at_exit_is_ended(self):
        from angelo_agent import motion_runtime as R
        child = mock.Mock()
        child.poll.return_value = None
        R._children.add(child)
        try:
            R._end_children()
        finally:
            R._children.discard(child)
        child.kill.assert_called_once()

    def test_the_organizations_extra_roots_reach_pip(self):
        from angelo_agent import motion_runtime as R
        with tempfile.TemporaryDirectory() as folder:
            extra = Path(folder) / "org.pem"
            extra.write_text("-----BEGIN CERTIFICATE-----\nORG\n-----END CERTIFICATE-----\n", encoding="utf-8")
            policy = mock.Mock(extra_ca_certificates=str(extra), problems=(), file_problems=())
            # The module object _pip_cert reads (``from . import managed_policy``: the package's attribute), which an
            # earlier test may have left different from sys.modules' entry: patched by module path, the full suite's
            # order missed it (VM CI: KeyError 'PIP_CERT' only in suite order).
            # certifi's roots stand in too: whether the test's interpreter carries certifi (or an earlier test left
            # it unimportable) is not what this checks.
            roots = Path(folder) / "roots.pem"
            roots.write_text("-----BEGIN CERTIFICATE-----\nROOTS\n-----END CERTIFICATE-----\n", encoding="utf-8")
            from angelo_agent import managed_policy
            with mock.patch.object(managed_policy, "current", return_value=policy), \
                    mock.patch.dict(sys.modules, {"certifi": mock.Mock(where=lambda: str(roots))}):
                env = {}
                R._pip_cert(folder, env)
                bundle = Path(env["PIP_CERT"]).read_text(encoding="utf-8")
                self.assertIn("ORG", bundle)
                self.assertIn("ROOTS", bundle)   # The organization's roots join the public ones, never replace them.
                mine = {"PIP_CERT": "/theirs.pem"}
                R._pip_cert(folder, mine)
                self.assertEqual(mine, {"PIP_CERT": "/theirs.pem"})   # The person's own bundle stands.

    def test_extra_roots_that_cannot_be_read_stop_the_setup_with_ca_bundle(self):
        """Set by the organization's policy but unreadable: setup stops with ``ca_bundle`` (the card says what to
        check), never installs without them (2.2.0 v6 review r3)."""
        from angelo_agent import managed_policy, motion_runtime as R, motion_text
        with tempfile.TemporaryDirectory() as folder:
            policy = mock.Mock(extra_ca_certificates=str(Path(folder) / "missing.pem"), problems=(), file_problems=())
            with mock.patch.object(managed_policy, "current", return_value=policy), \
                    self.assertRaises(R.RuntimeError_) as raised:
                R._pip_cert(folder, {})
            self.assertEqual(raised.exception.code, "ca_bundle")
            self.assertIn("ca_bundle", motion_text.DOWNLOAD_FAILED_WHY)
            # As the real policy reads a path that isn't a readable file: dropped by its parser, named as a problem.
            parsed = managed_policy.combine([("machine", {"ExtraCACertificates": str(Path(folder) / "gone.pem")})])
            self.assertEqual(parsed.extra_ca_certificates, "")
            with mock.patch.object(managed_policy, "current", return_value=parsed), \
                    self.assertRaises(R.RuntimeError_) as raised:
                R._pip_cert(folder, {})
            self.assertEqual(raised.exception.code, "ca_bundle")
            with mock.patch.object(managed_policy, "current", return_value=parsed):
                mine = {"PIP_CERT": "/theirs.pem"}
                R._pip_cert(folder, mine)   # The person's own bundle still stands.
            with mock.patch.object(managed_policy, "current", return_value=managed_policy.combine([])):
                env = {}
                R._pip_cert(folder, env)   # No extra roots: nothing to add, nothing refused.
                self.assertEqual(env, {})

    def test_a_setup_that_cannot_start_releases_its_lock(self):
        from angelo_agent import motion_setup as S
        with tempfile.TemporaryDirectory() as folder:
            setup = S.Setup.__new__(S.Setup)
            setup.lock = Path(folder) / "kimodo.setup.lock"
            setup.installer = mock.Mock()
            setup.installer.start.side_effect = I.InstallError("no_space")
            with self.assertRaises(I.InstallError):
                setup.start()
            self.assertFalse(setup.lock.exists())
            self.assertFalse(S.held_elsewhere(folder, "kimodo"))


if __name__ == "__main__":
    unittest.main()
