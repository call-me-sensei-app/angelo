# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated motion's plumbing, no Blender: the pinned model catalogue (motion_models), the capability check
(motion_capability), scene places in the model's frame (motion_constraints) and the worker protocol (motion_engine,
against a stand-in worker that speaks the same lines)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import dataclasses
import json
import math
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import host_waits
from host_test_policy import required_skip

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import motion_capability as Cap, motion_engine as E, motion_models as M
try:
    import numpy as np
    from angelo_agent import motion_constraints as Con, motion_poses as P
except ImportError:
    np = Con = P = None


class Catalogue(unittest.TestCase):
    def test_never_offered_models_are_absent(self):
        ids = " ".join(M.MODELS).lower() + " ".join(r.repo for r in M.MODELS.values()).lower()
        for banned in ("smplx", "smpl-x", "seed", "g1", "sample"):
            self.assertNotIn(banned, ids)

    def test_every_pinned_file_is_complete_and_safe(self):
        for model in M.MODELS.values():
            self.assertEqual(len(model.revision), 40, model.id)
            self.assertIn(model.licence, M.LICENCES)
            for f in model.files:
                with self.subTest(model=model.id, file=f.path):
                    root = Path(tempfile.gettempdir())
                    where = M.hf_cache_path(root, model, f)
                    self.assertTrue(str(where).startswith(str(root)))
                    self.assertTrue(M.MODELS[model.id].url(f).startswith(M.MIRROR + "/" + model.id + "/"))
                    if f.sha256 is not None:
                        self.assertRegex(f.sha256, "^[0-9a-f]{64}$")
                        self.assertGreater(f.size, 0)

    def test_every_pack_is_installable_and_an_unpinned_file_makes_one_not(self):
        for pack in M.PACKS:
            self.assertTrue(M.installable(pack), pack)
        for pack_id in M.PACKS:
            for model_id in M.PACKS[pack_id].models:
                model = M.MODELS[model_id]
                for unpinned in (M.File(model.files[0].path, None, None), M.File(model.files[0].path, 1, None),
                                 M.File(model.files[0].path, None, "0" * 64)):
                    with self.subTest(pack=pack_id, model=model_id, file=unpinned), mock.patch.dict(
                            M.MODELS, {model_id: dataclasses.replace(model, files=(unpinned,) + model.files[1:])}):
                        self.assertFalse(M.installable(pack_id))

    def test_a_bad_catalogue_path_is_refused(self):
        model = M.MODELS["kimodo-soma-rp-v1.2"]
        for bad in ("../x", "/etc/passwd", ""):
            with self.assertRaises(ValueError):
                M.hf_cache_path(Path(tempfile.gettempdir()), model, M.File(bad, 1, "0" * 64))

    def test_packs_list_their_licences_once_with_meta_attribution(self):
        kimodo = [l.id for l in M.pack_licences("kimodo")]
        self.assertEqual(kimodo, ["nvidia-open-model-license", "llama3", "mit"])
        self.assertEqual(M.LICENCES["llama3"].attribution, "Built with Meta Llama 3")
        self.assertEqual([l.id for l in M.pack_licences("motionbricks")], ["nvidia-open-model-agreement"])
        self.assertLess(M.pack_size("motionbricks"), 1e9)   # The FP32 graph, its manifest and licence.


def facts(platform="win32", machine="amd64", ram=64.0, disk=500.0, gpus=None, macos=()):
    gpus = (Cap.Gpu("NVIDIA GeForce RTX 4070", 12.0, (560, 94), (8, 9)),) if gpus is None else gpus
    return Cap.Facts(platform, machine, ram, disk, gpus, macos)


class Capability(unittest.TestCase):
    SIZES = {"kimodo": 17.6, "motionbricks": 0.8}

    def test_a_capable_nvidia_machine_runs_kimodo_with_the_encoder_where_it_fits(self):
        v = Cap.assess("kimodo", facts(), self.SIZES)
        self.assertTrue(v.ok, v.missing)
        self.assertEqual(v.encoder_on, "cpu")
        big = facts(gpus=(Cap.Gpu("NVIDIA GeForce RTX 4090", 24.0, (560, 94), (8, 9)),), ram=16.0)
        v = Cap.assess("kimodo", big, self.SIZES)
        self.assertTrue(v.ok, v.missing)
        self.assertEqual(v.encoder_on, "gpu")

    def test_every_missing_fact_is_named_and_nothing_degrades(self):
        cases = {
            "nvidia_gpu": facts(gpus=()),
            "platform": facts(platform="darwin", machine="arm64", gpus=()),
            "gpu_too_old": facts(gpus=(Cap.Gpu("Quadro P4000", 8.0, (560, 0), (6, 1)),)),
            "vram": facts(gpus=(Cap.Gpu("GeForce GTX 1650", 4.0, (560, 0), (7, 5)),)),
            "driver": facts(gpus=(Cap.Gpu("Tesla T4", 15.0, (470, 82), (7, 5)),)),
            "ram": facts(ram=16.0),
            "disk": facts(disk=10.0),
        }
        for code, f in cases.items():
            with self.subTest(code=code):
                v = Cap.assess("kimodo", f, self.SIZES)
                self.assertFalse(v.ok)
                self.assertIn(code, v.codes())
                self.assertEqual(v.encoder_on, "")

    def test_motionbricks_runs_on_the_cpu_wherever_its_runtime_does(self):
        for f in (facts(), facts(gpus=()), facts(platform="linux", machine="x86_64", gpus=()),
                  facts(platform="darwin", machine="arm64", gpus=(), macos=(14, 0))):
            with self.subTest(platform=f.platform, machine=f.machine):
                v = Cap.assess("motionbricks", f, self.SIZES)
                self.assertTrue(v.ok, v.missing)
                self.assertEqual(v.pack, "motionbricks")
        # Arm Linux has ONNX Runtime wheels but no private Python here (motion_runtime.PYTHON), so it is never offered
        # a download it couldn't run (break-it NIT4).
        arm_linux = Cap.assess("motionbricks", facts(platform="linux", machine="aarch64", gpus=()), self.SIZES)
        self.assertEqual((arm_linux.ok, arm_linux.codes(), arm_linux.pack), (False, ["platform"], ""))
        intel_mac = Cap.assess("motionbricks", facts(platform="darwin", machine="x86_64", gpus=(), macos=(15, 0)),
                               self.SIZES)
        self.assertEqual((intel_mac.ok, intel_mac.codes()), (False, ["platform"]))
        old_mac = Cap.assess("motionbricks", facts(platform="darwin", machine="arm64", gpus=(), macos=(13, 6)),
                             self.SIZES)
        self.assertEqual((old_mac.ok, old_mac.codes(), old_mac.missing[0][1]["need"]), (False, ["macos"], "14.0"))
        small = Cap.assess("motionbricks", facts(ram=4.0), self.SIZES)
        self.assertEqual(small.codes(), ["ram"])

    def test_nvidia_smi_lines_are_read_and_junk_ignored(self):
        text = "Tesla T4, 15360, 580.65.06, 7.5\nNVIDIA GeForce RTX 3060, 12288, 566.36, 8.6\n\ngarbage line\n"
        gpus = Cap.parse_nvidia_smi(text)
        self.assertEqual([g.name for g in gpus], ["Tesla T4", "NVIDIA GeForce RTX 3060"])
        self.assertEqual(gpus[0].compute, (7, 5))
        self.assertEqual(gpus[0].driver, (580, 65))
        self.assertAlmostEqual(gpus[1].vram_gb, 12.0)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Places(unittest.TestCase):
    def test_a_place_round_trips_for_any_facing_size_and_start(self):
        rng = np.random.default_rng(7)
        for yaw in (0.0, math.pi / 2, -2.5, math.pi):
            for scale in (0.5, 1.0, 1.9):
                with self.subTest(yaw=yaw, scale=scale):
                    place = Con.Placement((3.0, -1.5), yaw, scale)
                    points = rng.normal(0, 4, (20, 2))
                    back = place.to_world(place.to_model(points))
                    self.assertTrue(np.allclose(back, points, atol=1e-9))

    def test_straight_ahead_is_plus_z_and_left_is_plus_x_in_the_models_frame(self):
        place = Con.Placement((0.0, 0.0), 0.0, 1.0)                 # Facing -Y, Blender's front.
        ahead, left = place.to_model([[0.0, -2.0], [1.0, 0.0]])
        self.assertTrue(np.allclose(ahead, [0.0, 2.0]))
        self.assertTrue(np.allclose(left, [1.0, 0.0]))
        turned = Con.Placement((0.0, 0.0), math.pi / 2, 1.0)        # Facing +X.
        self.assertTrue(np.allclose(turned.to_model([[2.0, 0.0]])[0], [0.0, 2.0]))

    def test_a_small_character_asks_the_model_for_proportionally_more_travel(self):
        child = Con.Placement((0.0, 0.0), 0.0, 0.5)
        self.assertTrue(np.allclose(child.to_model([[0.0, -3.0]])[0], [0.0, 6.0]))

    def test_paths_spread_frames_evenly_by_distance_and_waypoints_keep_their_frames(self):
        place = Con.Placement((0.0, 0.0), 0.0, 1.0)
        c = Con.path(place, [[0, 0], [0, -1], [0, -4]], 31)
        z = np.array(c["smooth_root_2d"])[:, 1]
        self.assertEqual(c["frame_indices"], list(range(31)))
        self.assertTrue(np.allclose(np.diff(z), 4.0 / 30, atol=2e-5))   # Points are rounded to 10 microns.
        w = Con.waypoints(place, [[0, -2], [1, -2]], [45, 89])
        self.assertEqual(w["frame_indices"], [45, 89])
        with self.assertRaises(ValueError):
            Con.waypoints(place, [[0, -2], [1, -2]], [89, 45])
        with self.assertRaises(ValueError):
            Con.path(place, [[float("nan"), 0]], 10)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Poses(unittest.TestCase):
    def _rot(self, axis, angle):
        axis = np.asarray(axis, float) / np.linalg.norm(axis)
        k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        return np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * k @ k

    def test_local_rotations_come_back_as_axis_angles_for_any_chain(self):
        parents = [-1, 0, 1, 1]
        rng = np.random.default_rng(5)
        local = [self._rot(rng.normal(size=3), a) for a in (0.3, 1.2, 2.9, 0.0)]
        world = []
        for j, parent in enumerate(parents):
            world.append(local[j] if parent < 0 else world[parent] @ local[j])
        vectors = P.local_axis_angles(np.array(world), parents)
        for j, expected in enumerate(local):
            angle = np.linalg.norm(vectors[j])
            rebuilt = self._rot(vectors[j], angle) if angle > 1e-9 else np.eye(3)
            self.assertTrue(np.allclose(rebuilt, expected, atol=1e-6), j)

    def test_a_half_turn_keeps_its_axis(self):
        vector = P.local_axis_angles(np.array([self._rot([0, 1, 0], math.pi)]), [-1])[0]
        self.assertAlmostEqual(float(np.linalg.norm(vector)), math.pi, places=6)
        self.assertAlmostEqual(abs(float(vector[1])), math.pi, places=6)

    def test_scene_frames_become_model_frames_from_the_motions_start(self):
        self.assertEqual(P.model_frames([10, 34, 58], 10, 24), [0, 30, 60])
        self.assertEqual(P.model_frames([1, 61], 1, 60), [0, 30])


STAND_IN = textwrap.dedent("""
    import json, sys, time
    for line in sys.stdin:
        r = json.loads(line)
        if r["op"] == "quit":
            print(json.dumps({"ok": True, "op": "quit"}), flush=True); break
        if r["op"] == "crash":
            sys.exit(3)
        for i in range(3):
            print(json.dumps({"op": "progress", "id": r["id"], "done": i + 1, "total": 3}), flush=True)
        print(json.dumps({"ok": True, "op": r["op"], "id": r["id"], "echo": r.get("x")}), flush=True)
""")


class Worker(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        script = Path(self.folder.name, "stand_in.py")
        script.write_text(STAND_IN, encoding="utf-8")
        self.original = E.worker_script
        E.worker_script = lambda engine: script
        self.engine = E.Engine("kimodo", sys.executable, {"ANGELO_TEST": "1"})

    def tearDown(self):
        self.engine.stop()
        E.worker_script = self.original
        self.folder.cleanup()

    def test_requests_get_their_own_answers_and_progress(self):
        a = self.engine.request("generate", x=1)
        b = self.engine.request("generate", x=2)
        self.assertEqual(self.engine.wait(a, 20)["echo"], 1)
        self.assertEqual(self.engine.wait(b, 20)["echo"], 2)
        self.assertEqual(a.progress, (3, 3))

    def test_a_crashed_worker_fails_its_requests_and_the_next_request_starts_a_new_one(self):
        crashed = self.engine.request("crash")
        answer = self.engine.wait(crashed, 20)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"], "worker_exited")
        again = self.engine.request("generate", x=5)
        self.assertEqual(self.engine.wait(again, 20)["echo"], 5)

    def test_stop_ends_the_process(self):
        self.engine.wait(self.engine.request("load"), 20)
        process = self.engine.process
        self.engine.stop()
        self.assertIsNotNone(process.poll())
        self.assertFalse(self.engine.alive())


class _Lines:
    """A worker's stdout the test releases line by line; ``end()`` is its EOF."""

    def __init__(self):
        import queue
        self.lines = queue.Queue()

    def __iter__(self):
        return self

    def __next__(self):
        line = self.lines.get(timeout=20)
        if line is None:
            raise StopIteration
        return line

    def end(self):
        self.lines.put(None)


class _Process:
    """A stand-in worker process: its stdin recorded, its stdout released by the test, its exit code 0 once ended."""

    def __init__(self):
        import io
        self.stdin, self.stdout, self.stderr, self.code = io.StringIO(), _Lines(), iter(()), None

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        self.code = 0 if self.code is None else self.code
        return self.code

    def kill(self):
        self.code = -9


class WorkerGenerations(unittest.TestCase):
    """A retired worker's end settles only its own requests (2.2.0 audit #294 P2): the replacement's request, started
    before the old reader sees its EOF, is answered by the replacement alone."""

    def test_a_retired_workers_eof_never_answers_a_replacements_request(self):
        import time
        made = []

        def popen(argv, **kwargs):
            made.append(_Process())
            return made[-1]
        engine = E.Engine("kimodo", sys.executable, {}, popen=popen)
        old = engine.request("generate", x=1)
        made[0].code = 0                       # The old worker retires (exits) ...
        new = engine.request("generate", x=2)  # ... and a replacement takes the next request first.
        self.assertEqual(len(made), 2)
        made[0].stdout.end()                   # Only now does the old reader see its EOF.
        host_waits.until(lambda: old.poll() is not None, what="the retired worker's EOF answer")
        self.assertEqual((old.answer or {}).get("error"), "worker_exited")
        time.sleep(0.1)  # window: the replacement's request must stay unanswered while the old reader winds down
        self.assertIsNone(new.poll(), "the old worker's end must not answer the replacement's request")
        made[1].stdout.lines.put(json.dumps({"id": new.id, "ok": True, "echo": 2}) + "\n")
        self.assertEqual(engine.wait(new, host_waits.CAP_S)["echo"], 2)
        made[1].stdout.end()


class ChildEnvironment(unittest.TestCase):
    """pip and the worker get the system's own variables under any case Windows hands them over in (2026-11-27: on a
    Windows T4 the runtime's pip failed with "[SSL] unknown error" because SYSTEMROOT, in capitals, was dropped)."""
    WINDOWS = {"Path": "C:\\Windows", "SYSTEMROOT": "C:\\Windows", "windir": "C:\\Windows", "TEMP": "C:\\t",
               "https_proxy": "http://proxy:8080", "NO_PROXY": "localhost", "PYTHONPATH": "C:\\blender\\python",
               "PYTHONHOME": "C:\\blender", "SSL_CERT_FILE": "C:\\blender\\certifi.pem",
               "ANGELO_CONNECTIONS_DIR": "C:\\secret", "OPENSSL_CONF": "C:\\x.cnf"}

    def test_system_variables_and_the_proxy_are_kept_in_any_case(self):
        kept = E.child_environment(self.WINDOWS, "win32")   # Windows: any case in, upper-case out (as Windows reads them).
        self.assertEqual(set(kept), {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "HTTPS_PROXY", "NO_PROXY"})
        self.assertEqual(kept["SYSTEMROOT"], "C:\\Windows")
        posix = E.child_environment({"PATH": "/usr/bin", "HOME": "/home/p", "TMPDIR": "/tmp/p", "TMP": "/big/t",
                                     "https_proxy": "h", "PYTHONPATH": "/blender", "SSL_CERT_FILE": "/c.pem"}, "linux")
        self.assertEqual(set(posix), {"PATH", "HOME", "TMPDIR", "TMP", "https_proxy"})   # Exact names elsewhere.

    def test_a_child_uses_each_temp_folder_it_is_given(self):
        """A fresh child with only one of the temp variables set (the one this system names) puts its temporary files
        there, as Python decides it (2.2.0 v6 review r3 S4); each name is kept by ``child_environment``."""
        import os
        import subprocess
        names = ("TEMP", "TMP") if sys.platform == "win32" else ("TMPDIR", "TEMP", "TMP")
        for name in names:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                given = {k: v for k, v in os.environ.items() if k.upper() not in ("TMPDIR", "TEMP", "TMP")}
                given[name] = folder
                env = E.child_environment(given)
                self.assertEqual(env.get(name.upper() if sys.platform == "win32" else name), folder)
                found = subprocess.run([sys.executable, "-I", "-c", "import tempfile; print(tempfile.gettempdir())"],
                                       env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(os.path.realpath(found.stdout.strip()), os.path.realpath(folder), found.stderr)

    def test_the_worker_and_pip_both_start_from_it(self):
        import inspect
        from angelo_agent import motion_runtime as R
        self.assertIn("motion_engine.child_environment()", inspect.getsource(R.install))
        seen = {}

        def popen(argv, **kwargs):
            seen.update(kwargs["env"])
            raise OSError("stand-in")
        engine = E.Engine("kimodo", sys.executable, {"ANGELO_TEST": "1"}, popen=popen)
        windows = mock.patch.object(E.essential_environment, "sys", mock.Mock(platform="win32"))   # As on Windows.
        with mock.patch.dict(E.os.environ, self.WINDOWS, clear=True), windows, self.assertRaises(OSError):
            engine._start()
        self.assertEqual(seen["SYSTEMROOT"], "C:\\Windows")
        self.assertEqual(seen["ANGELO_TEST"], "1")
        for name in ("PYTHONPATH", "PYTHONHOME", "SSL_CERT_FILE", "ANGELO_CONNECTIONS_DIR", "OPENSSL_CONF"):
            self.assertNotIn(name, seen)


class ChosenGpu(unittest.TestCase):
    """Kimodo runs on the GPU the check chose, counted as nvidia-smi counts (PCI bus order), not on whatever CUDA
    calls device 0; a person's own CUDA_VISIBLE_DEVICES stands (break-it NIT1)."""

    def test_index_is_read_and_chosen(self):
        gpus = Cap.parse_nvidia_smi("Quadro P400, 2048, 560.94, 6.1, 0\nNVIDIA GeForce RTX 4090, 24564, 560.94, 8.9, 1\n")
        self.assertEqual([g.index for g in gpus], [0, 1])
        facts = Cap.Facts("win32", "amd64", 64.0, 500.0, gpus)
        verdict = Cap.assess("kimodo", facts, {"kimodo": 17.0}, environ={})
        self.assertEqual((verdict.ok, verdict.gpu, verdict.gpu_index), (True, "NVIDIA GeForce RTX 4090", 1))
        self.assertEqual(Cap.assess("motionbricks", facts, {"motionbricks": 0.8}, environ={}).gpu_index, -1)

    def test_the_verdict_is_about_the_gpu_the_person_gave_the_worker(self):
        # 2.2.0 break-it v3 NIT 2: with their own CUDA_VISIBLE_DEVICES the worker runs on its first device.
        gpus = Cap.parse_nvidia_smi("Quadro P400, 2048, 560.94, 6.1, 0, GPU-aaaa1111\n"
                                    "NVIDIA GeForce RTX 4090, 24564, 560.94, 8.9, 1, GPU-bbbb2222\n")
        self.assertEqual([g.uuid for g in gpus], ["GPU-aaaa1111", "GPU-bbbb2222"])
        facts = Cap.Facts("linux", "x86_64", 64.0, 500.0, gpus)

        def gpu(env):
            return Cap.assess("kimodo", facts, {"kimodo": 17.0}, environ=env).gpu
        self.assertEqual(gpu({"CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": "0"}), "Quadro P400")
        self.assertEqual(gpu({"CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": "1,0"}),
                         "NVIDIA GeForce RTX 4090")
        self.assertEqual(gpu({"CUDA_VISIBLE_DEVICES": "GPU-aaaa"}), "Quadro P400")
        self.assertEqual(gpu({"CUDA_VISIBLE_DEVICES": "1"}), "Quadro P400")   # CUDA's own order: the weakest stands.
        self.assertEqual(gpu({"CUDA_VISIBLE_DEVICES": ""}), "")
        self.assertEqual(gpu({"CUDA_VISIBLE_DEVICES": "-1"}), "")
        self.assertEqual(gpu({}), "NVIDIA GeForce RTX 4090")

    def test_worker_is_pinned_unless_the_person_chose(self):
        from angelo_agent import motion_runtime as R
        with mock.patch.object(R.motion_install, "models_dir", lambda base: Path(base) / "models"):
            pinned = R.environment("/m", "kimodo", "gpu", 1, environ={"PATH": "/bin"})
            theirs = R.environment("/m", "kimodo", "gpu", 1, environ={"cuda_visible_devices": "0"})
            none = R.environment("/m", "kimodo", "cpu", -1, environ={})
        self.assertEqual((pinned["CUDA_DEVICE_ORDER"], pinned["CUDA_VISIBLE_DEVICES"]), ("PCI_BUS_ID", "1"))
        self.assertNotIn("CUDA_VISIBLE_DEVICES", theirs)   # Theirs passes through child_environment unchanged.
        self.assertNotIn("CUDA_VISIBLE_DEVICES", none)


class PublishRedirects(unittest.TestCase):
    """publish_models keeps the Hugging Face token on its own host only: a gated file's redirect to the signed CDN
    address goes without it (2.2.0 break-it NIT9)."""

    def test_token_dropped_when_the_host_changes(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/angelo"))
        import publish_models
        handler = publish_models._SameHostAuth()
        request = publish_models._request("https://huggingface.co/org/model/resolve/abc/model.safetensors", "token")
        cdn = handler.redirect_request(request, None, 302, "Found", {}, "https://cdn-lfs.hf.co/x?Signature=1")
        same = handler.redirect_request(request, None, 302, "Found", {}, "https://huggingface.co/org/m2/resolve/a/b")
        self.assertFalse(cdn.has_header("Authorization"))
        self.assertEqual(same.get_header("Authorization"), "Bearer token")


if __name__ == "__main__":
    unittest.main()
