# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Round 2 regression tests for paid billing guards, server security, dictation, GPU honesty & P2 cleanups."""

import suite_isolation  # noqa: F401  First: never sees real provider accounts.

import base64
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile
import threading
import time
import types
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import urllib.request
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

import angelo_server  # noqa: E402
import server_async_api  # noqa: E402
from angelo_agent import (  # noqa: E402
    gpu_sim_native_bridge as gsb,
    new_chat_model,
    server_pool,
    server_worker,
    server_worker_ops,
    server_worker_session,
    studio_generation,
    voice,
)
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.provider_registry import SPECS  # noqa: E402
from angelo_agent.studio_generation import GenerationCancelled, StopSignal, generate  # noqa: E402

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+axtoAAAAASUVORK5CYII="
)
GLB_JSON = b'{"asset":{"version":"2.0"}} '
GLB_BYTES = (
    b"glTF" + (2).to_bytes(4, "little") + (20 + len(GLB_JSON)).to_bytes(4, "little")
    + len(GLB_JSON).to_bytes(4, "little") + b"JSON" + GLB_JSON
)


def _binding(mode):
    return GenerationBinding("fixture", mode, tuple(m["id"] for m in SPECS[mode]["models"]), True, "fake-key")


class _StandInBpy:
    """Minimal bpy stand-in for loading bpy-dependent modules in host unit tests."""

    def __init__(self, module_names):
        self.module_names = module_names
        self._saved = {}
        self._before_keys = set()
        self._saved_pkg_attrs = None

    def __enter__(self):
        self._before_keys = set(sys.modules.keys())
        pkg = sys.modules.get("angelo_agent")
        self._saved_pkg_attrs = dict(pkg.__dict__) if pkg is not None else None
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.__path__ = []
        fake_props = types.ModuleType("bpy.props")
        for pname in ("BoolProperty", "EnumProperty", "FloatProperty", "IntProperty", "StringProperty",
                      "FloatVectorProperty", "CollectionProperty", "PointerProperty"):
            setattr(fake_props, pname, lambda **kw: kw)
        fake_types = types.ModuleType("bpy.types")
        fake_types.Operator = type("Operator", (), {})
        fake_types.PropertyGroup = type("PropertyGroup", (), {})
        fake_types.Panel = type("Panel", (), {})
        fake_types.Menu = type("Menu", (), {})
        fake_utils = types.ModuleType("bpy.utils")
        fake_utils.__path__ = []
        fake_utils.register_class = lambda cls: None
        fake_utils.unregister_class = lambda cls: None
        fake_utils.resource_path = lambda scope="LOCAL": ""
        fake_utils_previews = types.ModuleType("bpy.utils.previews")
        fake_utils_previews.new = lambda: {}
        fake_utils_previews.remove = lambda _p: None
        fake_utils.previews = fake_utils_previews

        fake_app = types.ModuleType("bpy.app")
        fake_app.__path__ = []
        fake_app.background = True
        fake_app.version = (5, 3, 0)
        fake_app.binary_path = ""
        fake_app.timers = SimpleNamespace(
            register=lambda fn, **kw: None, unregister=lambda fn: None, is_registered=lambda fn: False,
        )
        fake_handlers = types.ModuleType("bpy.app.handlers")
        fake_handlers.persistent = lambda fn: fn
        fake_handlers.load_post = []
        fake_app.handlers = fake_handlers

        fake_bpy.app = fake_app
        fake_bpy.path = SimpleNamespace(abspath=lambda p: str(p))
        fake_bpy.props = fake_props
        fake_bpy.types = fake_types
        fake_bpy.utils = fake_utils
        fake_bpy.context = SimpleNamespace(
            scene=SimpleNamespace(session_uid=101, objects=[], name="Scene"),
            window_manager=SimpleNamespace(windows=[]),
        )
        fake_bpy.data = SimpleNamespace(objects={})
        fake_bpy.ops = SimpleNamespace(ed=SimpleNamespace(undo_push=lambda **kw: {"FINISHED"}))

        fake_bmesh = types.ModuleType("bmesh")
        fake_mathutils = types.ModuleType("mathutils")
        fake_mathutils.__path__ = []
        fake_mathutils.Vector = lambda v=(0, 0, 0): tuple(v)
        fake_mathutils.Matrix = lambda *a, **kw: None
        fake_mathutils.Quaternion = lambda *a, **kw: None
        fake_mathutils.Euler = lambda *a, **kw: None
        fake_bvhtree = types.ModuleType("mathutils.bvhtree")
        fake_bvhtree.BVHTree = type("BVHTree", (), {})
        fake_kdtree = types.ModuleType("mathutils.kdtree")
        fake_kdtree.KDTree = type("KDTree", (), {})
        fake_mathutils.bvhtree = fake_bvhtree
        fake_mathutils.kdtree = fake_kdtree
        fake_gpu = types.ModuleType("gpu")
        fake_gpu.state = SimpleNamespace()
        fake_gpu.shader = SimpleNamespace()
        fake_gpu.matrix = SimpleNamespace()
        fake_gpu_extras = types.ModuleType("gpu_extras")
        fake_gpu_extras_batch = types.ModuleType("gpu_extras.batch")
        fake_blf = types.ModuleType("blf")
        fake_bpy_extras = types.ModuleType("bpy_extras")
        fake_bpy_extras_v3d = types.ModuleType("bpy_extras.view3d_utils")

        stubs = {
            "bpy": fake_bpy,
            "bpy.app": fake_app,
            "bpy.app.handlers": fake_handlers,
            "bpy.props": fake_props,
            "bpy.types": fake_types,
            "bpy.utils": fake_utils,
            "bpy.utils.previews": fake_utils_previews,
            "bmesh": fake_bmesh,
            "mathutils": fake_mathutils,
            "mathutils.bvhtree": fake_bvhtree,
            "mathutils.kdtree": fake_kdtree,
            "gpu": fake_gpu,
            "gpu_extras": fake_gpu_extras,
            "gpu_extras.batch": fake_gpu_extras_batch,
            "blf": fake_blf,
            "bpy_extras": fake_bpy_extras,
            "bpy_extras.view3d_utils": fake_bpy_extras_v3d,
        }
        for k, v in stubs.items():
            self._saved[k] = sys.modules.get(k)
            sys.modules[k] = v
        loaded = {}
        import importlib
        for name in self.module_names:
            full = f"angelo_agent.{name}"
            self._saved[full] = sys.modules.get(full)
            sys.modules.pop(full, None)
        for name in self.module_names:
            full = f"angelo_agent.{name}"
            loaded[name] = importlib.import_module(full)
        return loaded

    def __exit__(self, *_exc):
        for k in list(sys.modules.keys()):
            if k not in self._before_keys:
                sys.modules.pop(k, None)
        for k, v in self._saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        pkg = sys.modules.get("angelo_agent")
        if pkg is not None and self._saved_pkg_attrs is not None:
            for attr in list(pkg.__dict__.keys()):
                if attr not in self._saved_pkg_attrs:
                    delattr(pkg, attr)
            for attr, val in self._saved_pkg_attrs.items():
                if pkg.__dict__.get(attr) is not val:
                    setattr(pkg, attr, val)


# ---- 1. R2-P1-01A Paid Meshy Refinement After Stop ----
class R2P101AMeshyStopBeforeRefineTests(unittest.TestCase):
    def test_meshy_stop_during_preview_poll_never_submits_refine_and_keeps_task_id(self):
        cancel = StopSignal()
        calls, events = [], []

        def transport(url, **kwargs):
            calls.append((url, kwargs))
            if kwargs.get("body"):
                body = json.loads(kwargs["body"])
                if body.get("mode") == "refine":
                    raise AssertionError("Paid refine request MUST NEVER be submitted after cancel!")
                return json.dumps({"result": "preview-task-123"}).encode()
            # Simulate user clicking Stop while the GET poll request is in flight and preview succeeds.
            cancel.set()
            return json.dumps({
                "status": "SUCCEEDED",
                "progress": 100,
                "model_urls": {"glb": "https://cdn.example/model.glb"},
            }).encode()

        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(GenerationCancelled):
                generate(
                    _binding("meshy_api"), "meshy-7", "Stone gargoyle",
                    {"texture": True}, [], Path(root), events.append, cancel, transport, poll_interval=0,
                )

        posts = [json.loads(k["body"]) for _, k in calls if k.get("body")]
        self.assertEqual([p.get("mode") for p in posts], ["preview"])
        self.assertTrue(any(e.get("task_id") == "preview-task-123" for e in events))
        self.assertTrue(any(e.get("preview_task_id") == "preview-task-123" for e in events))

    def test_tripo_stop_during_file_upload_never_submits_task(self):
        cancel = StopSignal()
        calls = []

        def transport(url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/files"):
                cancel.set()
                return b'{"code":0,"data":{"file_token":"tok_upload_1"}}'
            raise AssertionError("Paid Tripo task submission MUST NOT run after cancel during upload!")

        with tempfile.TemporaryDirectory() as root:
            ref = Path(root) / "ref.png"
            ref.write_bytes(PNG_1X1)
            with self.assertRaises(GenerationCancelled):
                generate(
                    _binding("tripo_api"), "P2-20260801", "Chair",
                    {}, [{"path": str(ref)}], Path(root), lambda _e: None, cancel, transport, poll_interval=0,
                )
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0].endswith("/files"))


# ---- 2. R2-P1-01B Foliage Cancel Billing, WRITER_BUSY Recovery & SHA-256 Approval Binding ----
class R2P101BFoliageBillingAndApprovalTests(unittest.TestCase):
    def test_cancel_sets_remote_true_before_set_and_clears_writer_busy_on_failures(self):
        with _StandInBpy([
            "foliage_approval", "foliage_gen_ops", "foliage_gen_spec", "foliage_gen_build",
            "foliage_library", "foliage_system", "scatter_spec", "edit_tool_hold", "live_windows", "ui_text",
        ]) as mods:
            fgo = mods["foliage_gen_ops"]
            fa = mods["foliage_approval"]

            # 2a. cancel_generation sets sig.remote = True strictly BEFORE sig.set()
            order = []

            class RecordingSignal:
                def __init__(self):
                    self._remote = False

                @property
                def remote(self):
                    return self._remote

                @remote.setter
                def remote(self, val):
                    self._remote = val
                    order.append(("remote", bool(val)))

                def set(self):
                    order.append(("set", self._remote))

            sig = RecordingSignal()
            with fgo._JOB_LOCK:
                fgo._ACTIVE_JOB_ID[0] = 77
                fgo._JOB.update(running=True, job_id=77, step="ATLAS", error="")
                fgo._CANCEL_SIGNALS[77] = sig
                fgo._CANCEL_SIGNAL[0] = sig
            self.assertTrue(fgo.cancel_generation())
            self.assertEqual(order, [("remote", True), ("set", True)])
            self.assertFalse(fgo.job_snapshot()["running"])

            # 2b. Exceptions after reserving _JOB["running"]=True ALWAYS reset WRITER_BUSY
            ctx = SimpleNamespace(scene=SimpleNamespace(session_uid=900, objects=[]))
            fake_rgba = np.zeros((16, 16, 4), dtype=np.float32)

            # Failure during discover_providers()
            with mock.patch.object(fgo.gen_build, "load_image_rgba", return_value=fake_rgba), \
                 mock.patch.object(fgo.gen_spec, "analyze_photo_locally", return_value={"shape": "FLOWER"}), \
                 mock.patch.object(fgo, "discover_providers", side_effect=RuntimeError("provider boom")):
                with self.assertRaisesRegex(RuntimeError, "provider boom"):
                    fgo.start_generation(ctx, "/tmp/flower.png", use_ai=True)
            self.assertFalse(fgo.job_snapshot()["running"])

            # Failure during cache_dir()
            img_m = {"connection": "c1", "mode": "gemini_images_api", "id": "gemini-3.1-flash-image"}
            with mock.patch.object(fgo.gen_build, "load_image_rgba", return_value=fake_rgba), \
                 mock.patch.object(fgo.gen_spec, "analyze_photo_locally", return_value={"shape": "FLOWER"}), \
                 mock.patch.object(fgo, "discover_providers", return_value=(img_m, None)), \
                 mock.patch.object(fgo.foliage_library, "cache_dir", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    fgo.start_generation(ctx, "/tmp/flower.png", use_ai=True)
            self.assertFalse(fgo.job_snapshot()["running"])

            # Failure during synchronous _finalize_on_main()
            with mock.patch.object(fgo.gen_build, "load_image_rgba", return_value=fake_rgba), \
                 mock.patch.object(fgo.gen_spec, "analyze_photo_locally", return_value={"shape": "FLOWER"}), \
                 mock.patch.object(fgo, "_finalize_on_main", side_effect=RuntimeError("finalize fail")):
                with self.assertRaisesRegex(RuntimeError, "finalize fail"):
                    fgo.start_generation(ctx, "/tmp/flower.png", use_ai=False)
            self.assertFalse(fgo.job_snapshot()["running"])

            # Failure during Thread.start()
            with tempfile.TemporaryDirectory() as td, \
                 mock.patch.object(fgo.gen_build, "load_image_rgba", return_value=fake_rgba), \
                 mock.patch.object(fgo.gen_spec, "analyze_photo_locally", return_value={"shape": "FLOWER"}), \
                 mock.patch.object(fgo, "discover_providers", return_value=(img_m, None)), \
                 mock.patch.object(fgo.foliage_library, "cache_dir", return_value=Path(td)), \
                 mock.patch.object(fgo, "_ensure_poll_timer", lambda: None), \
                 mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
                with self.assertRaisesRegex(RuntimeError, "no threads"):
                    fgo.start_generation(ctx, "/tmp/flower.png", use_ai=True, sync=False)
            self.assertFalse(fgo.job_snapshot()["running"])

            # 2c. Real provider emitter records task_id and progress on _JOB
            with tempfile.TemporaryDirectory() as td:
                out_dir = Path(td)
                out_img = out_dir / "image-1.png"
                out_img.write_bytes(PNG_1X1)
                with fgo._JOB_LOCK:
                    fgo._ACTIVE_JOB_ID[0] = 88
                    fgo._JOB.update(running=True, job_id=88, task_id="", task_ids={}, progress=0)

                def fake_work(_dir, emit, _cancel):
                    emit({"task_id": "fal-job-999", "progress": 60})
                    return {"files": ["image-1.png"]}

                import angelo_agent
                fake_conn = SimpleNamespace(generation_binding=lambda _cid: SimpleNamespace(
                    service="gemini_images_api", redact=lambda s: s,
                ))
                fake_routes = SimpleNamespace(start_work=lambda *_a: fake_work)
                fake_gen = SimpleNamespace(require_route=lambda *_a: None, request_bytes=lambda *_a: b"")
                with mock.patch.dict(sys.modules, {
                    "angelo_agent.connection_access": fake_conn,
                    "angelo_agent.studio_service_routes": fake_routes,
                    "angelo_agent.studio_generation": fake_gen,
                }), mock.patch.multiple(
                    angelo_agent, create=True,
                    connection_access=fake_conn, studio_service_routes=fake_routes, studio_generation=fake_gen,
                ):
                    res_path = fgo._run_provider_job(
                        "IMAGE", img_m, "rose", {}, str(out_img), out_dir, StopSignal(), job_id=88,
                    )
                self.assertEqual(res_path, out_img)
                snap = fgo.job_snapshot()
                self.assertEqual(snap["task_id"], "fal-job-999")
                self.assertEqual(snap["task_ids"].get("IMAGE"), "fal-job-999")
                self.assertEqual(snap["progress"], 60)
                fgo._set_job(running=False)

            # 2d. Immutable approval binding: SHA-256 photo bytes, cost_usd, frozen providers & budget
            with tempfile.TemporaryDirectory() as td:
                photo = Path(td) / "plant.png"
                photo.write_bytes(b"ORIGINAL_PHOTO_BYTES_V1")
                other = Path(td) / "other.png"
                other.write_bytes(b"OTHER_BYTES")
                mesh_m = {"connection": "c2", "mode": "meshy_api", "id": "meshy-t3-preview"}

                # Swapping file bytes at the SAME filename invalidates token!
                tok_swap = fa.issue_paid_approval(str(photo), img_m, mesh_m, True, "MEDIUM", 0.501, "$0.50")
                photo.write_bytes(b"TAMPERED_PHOTO_BYTES_V2")
                self.assertFalse(fa.consume_paid_approval(tok_swap, str(photo), img_m, mesh_m, True, "MEDIUM", cost_usd=0.501))

                # Changing estimated cost invalidates token!
                tok_cost = fa.issue_paid_approval(str(photo), img_m, mesh_m, True, "MEDIUM", 0.501, "$0.50")
                self.assertFalse(fa.consume_paid_approval(tok_cost, str(photo), img_m, mesh_m, True, "MEDIUM", cost_usd=0.750))

                # Replacing photo with symlink invalidates token!
                tok_sym = fa.issue_paid_approval(str(photo), img_m, mesh_m, False, "MEDIUM", 0.101, "$0.10")
                photo.unlink()
                photo.symlink_to(other)
                self.assertFalse(fa.consume_paid_approval(tok_sym, str(photo), img_m, mesh_m, False, "MEDIUM", cost_usd=0.101))

                # Mutating provider dict in place after issue invalidates token!
                photo.unlink()
                photo.write_bytes(b"CLEAN_PHOTO_V3")
                img_mut = dict(img_m)
                tok_prov = fa.issue_paid_approval(str(photo), img_mut, None, False, "MEDIUM", 0.101, "$0.10")
                img_mut["id"] = "expensive-model"
                self.assertFalse(fa.consume_paid_approval(tok_prov, str(photo), img_mut, None, False, "MEDIUM", cost_usd=0.101))

                # Exact match consumes once and rejects replay!
                tok_ok = fa.issue_paid_approval(str(photo), img_m, mesh_m, True, "HIGH", 0.5012, "$0.50")
                self.assertTrue(fa.consume_paid_approval(tok_ok, str(photo), img_m, mesh_m, True, "HIGH", cost_usd=0.5012))
                self.assertFalse(fa.consume_paid_approval(tok_ok, str(photo), img_m, mesh_m, True, "HIGH", cost_usd=0.5012))


# ---- 3. R2-P1-09 Compositor Template Escape, Worker Readiness & Async Cancel ----
class R2P109ServerSecurityReadinessAndCancelTests(unittest.TestCase):
    def test_compositor_file_output_rejects_template_braces_in_all_fields(self):
        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td).resolve() / "job"
            renders = job_dir / "renders"
            renders.mkdir(parents=True)
            fake_bpy = SimpleNamespace(
                path=SimpleNamespace(abspath=lambda p: str(p)),
                data=SimpleNamespace(libraries=(), images=(), sounds=(), cache_files=(), scenes=[]),
            )

            def _node(**kw):
                defaults = dict(
                    bl_idname="CompositorNodeOutputFile", type="OUTPUT_FILE",
                    directory=str(renders), base_path="", file_name="",
                    file_slots=[], file_output_items=[], node_tree=None,
                )
                defaults.update(kw)
                return SimpleNamespace(**defaults)

            cases = [
                ("directory", _node(directory="{blend_dir}/../escape")),
                ("base_path", _node(directory="", base_path="{blend_dir}/../escape")),
                ("file_name", _node(file_name="{scene}_render")),
                ("file_slot", _node(file_slots=[SimpleNamespace(path="{blend_dir}/../pwn")])),
                ("file_output_item", _node(file_output_items=[SimpleNamespace(name="{scene}/pass")])),
                ("unmatched_brace", _node(file_name="pass_}")),
            ]
            for label, node in cases:
                with self.subTest(case=label):
                    fake_bpy.data.scenes = [SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[node]), node_tree=None)]
                    with self.assertRaisesRegex(ValueError, "path template expression"):
                        server_worker_session.vet_opened_blend(fake_bpy, job_dir, ())

    def test_scene_program_failed_commit_skips_export_and_raw_export_not_upload_ready(self):
        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td).resolve()
            fake_bpy = SimpleNamespace(context=SimpleNamespace(scene=SimpleNamespace(objects=[])))
            fake_job = SimpleNamespace(id="j1", ready_to_commit=True, closed=False, poll=lambda: None, result=None)
            fake_np = SimpleNamespace(
                begin=lambda *_a: fake_job,
                commit_job=lambda *_a: {"success": False, "error": "constraint check failed"},
            )
            fake_pc = SimpleNamespace(settle=lambda _w: None)
            with mock.patch.dict(sys.modules, {
                "angelo_agent.native_programs": fake_np,
                "angelo_agent.program_context": fake_pc,
            }), mock.patch.object(server_worker_ops, "export_scene_file", side_effect=AssertionError("must not export!")) as exp_m:
                res = server_worker_ops.op_scene_program(
                    fake_bpy, None,
                    {"program": {"mode": "APPLY", "operations": []}, "export_format": "GLB"},
                    job_dir, (),
                )
            self.assertFalse(res["success"])
            self.assertEqual(res["exported_path"], "")
            self.assertFalse(exp_m.called)

            # Raw session export has verified="skipped", verdict="unverified" -> upload_ready MUST be False!
            def fake_export(_bpy, _fmt, staged_path, **_kw):
                Path(staged_path).write_bytes(GLB_BYTES)
                return str(staged_path)

            out = server_worker_session.op_session_export(
                fake_bpy, {"export_format": "GLB"}, job_dir, export_scene_fn=fake_export,
            )
            self.assertTrue(out["written"])
            self.assertEqual(out["verified"], "skipped")
            self.assertEqual(out["verdict"], "unverified")
            self.assertIs(out["upload_ready"], False)

    def test_worker_marks_unhealthy_and_exits_for_recycle_when_cleanup_raises(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            sent_frames = []

            class FakeEndpoint:
                def __init__(self):
                    self._frames = [{"seq": 1, "request": {"op": "session_state", "job_id": "j1", "payload": {}}}]

                def receive(self):
                    if self._frames:
                        return self._frames.pop(0)
                    time.sleep(0.05)
                    raise RuntimeError("pipe end")

                def send(self, frame):
                    sent_frames.append(frame)

            fake_bpy = SimpleNamespace(
                app=SimpleNamespace(version=(5, 3, 0), ffmpeg=SimpleNamespace(supported=False), build_options=None),
                context=SimpleNamespace(
                    scene=SimpleNamespace(name="S", frame_current=1, frame_start=1, frame_end=10, camera=None, objects=[]),
                    view_layer=SimpleNamespace(objects=SimpleNamespace(active=None)),
                    preferences=None,
                ),
                data=SimpleNamespace(materials=[], is_dirty=False),
            )
            host = server_worker.ServerWorkerHost(fake_bpy, FakeEndpoint(), ws, (), stateful=False)
            reset_calls = {"n": 0}

            def flaky_reset(*_a, **_kw):
                reset_calls["n"] += 1
                if reset_calls["n"] == 2:
                    raise RuntimeError("scene reset corrupted")
                return {}

            with mock.patch.object(server_worker, "_reset_scene", side_effect=flaky_reset):
                host.run()

            self.assertTrue(host.unhealthy)
            self.assertIn("scene reset corrupted", host.unhealthy_reason)
            self.assertEqual(len(sent_frames), 2)  # ready + job response, then clean exit for recycle!
            resp = sent_frames[1]["response"]
            self.assertTrue(resp.get("worker_unhealthy"))
            self.assertIn("scene reset corrupted", resp.get("cleanup_error", ""))

            # Ping on unhealthy worker reports ok=False and healthy=False
            ping = host._handle({"request": {"op": "ping"}})
            self.assertFalse(ping["ok"])
            self.assertFalse(ping["result"]["healthy"])

    def test_async_job_queued_vs_running_step_progress_and_http_cancel(self):
        job1_started = threading.Event()
        release_job1 = threading.Event()
        submitted_payloads = []

        class BlockingWorker:
            def __init__(self, worker_id, *_a, **_kw):
                self.worker_id = worker_id
                self.alive = True

            def start(self):
                return {"pid": 40000 + self.worker_id, "ops": ["scene_program"]}

            def needs_recycle(self):
                return not self.alive

            def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
                submitted_payloads.append((op, dict(payload or {})))
                if payload and payload.get("tag") == "job1":
                    job1_started.set()
                    release_job1.wait(timeout=5.0)
                return {"ok": True, "op": op, "result": {"tag": (payload or {}).get("tag")}}

            def close(self):
                self.alive = False

        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=1, workspace_root=Path(td) / "jobs", worker_factory=BlockingWorker,
            )
            pool.start()
            httpd = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            try:
                # Submit Job 1 (blocks the single worker)
                r1 = urllib.request.Request(
                    f"{base}/v1/jobs",
                    data=json.dumps({"op": "scene_program", "payload": {"tag": "job1"}}).encode(),
                    method="POST", headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(r1, timeout=3) as resp1:
                    self.assertEqual(resp1.status, 202)
                    jid1 = json.loads(resp1.read())["job_id"]
                self.assertTrue(job1_started.wait(timeout=3.0))

                # Submit Job 2 while worker is busy -> MUST stay honestly "queued" (progress 0.0)!
                r2 = urllib.request.Request(
                    f"{base}/v1/jobs",
                    data=json.dumps({"op": "scene_program", "payload": {"tag": "job2"}}).encode(),
                    method="POST", headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(r2, timeout=3) as resp2:
                    self.assertEqual(resp2.status, 202)
                    jid2 = json.loads(resp2.read())["job_id"]

                time.sleep(0.1)
                with urllib.request.urlopen(f"{base}/v1/jobs/{jid1}", timeout=3) as s1:
                    snap1 = json.loads(s1.read())
                with urllib.request.urlopen(f"{base}/v1/jobs/{jid2}", timeout=3) as s2:
                    snap2 = json.loads(s2.read())

                self.assertEqual(snap1["status"], "running")
                self.assertGreater(snap1["progress"], 0.0)
                self.assertEqual(snap1["step"], "executing")
                self.assertEqual(snap2["status"], "queued")
                self.assertEqual(snap2["progress"], 0.0)
                self.assertEqual(snap2["step"], "queued")

                # Report explicit step progress on running Job 1
                prog_snap = httpd.jobs.report_progress(jid1, "building_mesh", step_index=2, step_total=4)
                self.assertEqual(prog_snap["step"], "building_mesh")
                self.assertAlmostEqual(prog_snap["progress"], 0.5, places=4)

                # Cancel queued Job 2 via HTTP POST /v1/jobs/<id>/cancel -> immediate cancelled, never executes!
                c2 = urllib.request.Request(f"{base}/v1/jobs/{jid2}/cancel", data=b"{}", method="POST",
                                            headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(c2, timeout=3) as cresp2:
                    self.assertEqual(cresp2.status, 200)
                    csnap2 = json.loads(cresp2.read())
                self.assertEqual(csnap2["status"], "cancelled")
                self.assertEqual(csnap2["error_code"], "CANCELLED")
                self.assertEqual(csnap2["progress"], 0.0)

                # Cancel running Job 1 -> transitions to cancelling, then cancelled once worker returns
                c1 = urllib.request.Request(f"{base}/v1/jobs/{jid1}/cancel", method="POST")
                with urllib.request.urlopen(c1, timeout=3) as cresp1:
                    self.assertEqual(cresp1.status, 200)
                    csnap1 = json.loads(cresp1.read())
                self.assertEqual(csnap1["status"], "cancelling")
                release_job1.set()
                for _ in range(40):
                    with urllib.request.urlopen(f"{base}/v1/jobs/{jid1}", timeout=3) as f1:
                        final1 = json.loads(f1.read())
                    if final1["status"] == "cancelled":
                        break
                    time.sleep(0.05)
                self.assertEqual(final1["status"], "cancelled")
                self.assertEqual(final1["error_code"], "CANCELLED")
                # Job 2 never touched the worker!
                self.assertEqual([p.get("tag") for _, p in submitted_payloads], ["job1"])

                # Unknown job cancel -> 404
                c404 = urllib.request.Request(f"{base}/v1/jobs/doesnotexist/cancel", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as ctx404:
                    urllib.request.urlopen(c404, timeout=3)
                self.assertEqual(ctx404.exception.code, 404)

                # OpenAPI documents /v1/jobs/{job_id}/cancel with path parameters
                schema = server_async_api.build_openapi_schema(angelo_server.ROUTES)
                self.assertIn("/v1/jobs/{job_id}/cancel", schema["paths"])
                self.assertIn("parameters", schema["paths"]["/v1/jobs/{job_id}/cancel"])
            finally:
                release_job1.set()
                httpd.shutdown()
                httpd.server_close()
                pool.close()


# ---- 4. R2-P1-11A macOS Dictation Truthful Readiness & Live Transcription ----
class R2P111ADictationTests(unittest.TestCase):
    def test_evaluate_dictation_probe_truth_table(self):
        ready = voice.evaluate_dictation_probe(
            {"available": True, "on_device": True, "authorization": "authorized", "locale": "en_US"}
        )
        self.assertEqual(ready["status"], "ready")
        self.assertTrue(ready["ready"])

        for bad_auth in (
            {"available": True, "on_device": True, "authorization": "not_determined", "locale": "en_US"},
            {"available": True, "on_device": True, "authorization": "denied", "locale": "en_US"},
            {"available": True, "on_device": True, "authorization": "restricted", "locale": "en_US"},
            {"available": True, "on_device": True, "authorized": False, "locale": "en_US"},
            {"available": True, "on_device": True, "locale": "en_US"},  # missing auth fails closed
        ):
            verdict = voice.evaluate_dictation_probe(bad_auth)
            self.assertEqual(verdict["status"], "permission_required", bad_auth)
            self.assertFalse(verdict["ready"])

        for unavail in (
            {"available": False, "on_device": True, "authorization": "authorized", "locale": "en_US"},
            {"available": True, "on_device": False, "authorization": "authorized", "locale": "en_US"},
            None,
        ):
            verdict = voice.evaluate_dictation_probe(unavail)
            self.assertEqual(verdict["status"], "unavailable", unavail)
            self.assertFalse(verdict["ready"])

    def test_run_dictation_capture_and_voice_ui_operator_honest_execution(self):
        with tempfile.TemporaryDirectory() as td:
            helper = Path(td) / "angelo_dictate"
            helper.write_text("#!/bin/sh\n", encoding="utf-8")
            helper.chmod(helper.stat().st_mode | stat.S_IXUSR)

            # Live capture parses Swift JSON stream ("event": "partial"/"final")
            stream_out = (
                '{"event":"ready","locale":"en_US","on_device":true}\n'
                '{"event":"partial","text":"Make a low"}\n'
                '{"event":"final","text":"Make a low-poly lantern"}\n'
            )
            fake_proc = SimpleNamespace(communicate=lambda timeout=None: (stream_out, ""), returncode=0)
            captured_argv = []
            with mock.patch.object(voice.owned_paths, "require_runnable", lambda _p: None), \
                 mock.patch.object(voice.child_process, "popen",
                                   side_effect=lambda argv, **_kw: (captured_argv.extend(argv) or fake_proc)):
                transcript = voice.run_dictation_capture(str(helper), locale="en-US", max_seconds=15)
            self.assertEqual(transcript, "Make a low-poly lantern")
            self.assertNotIn("--check", captured_argv)
            self.assertIn("--max-seconds", captured_argv)
            self.assertIn("15", captured_argv)

            # voice_ui operator checks full probe before capture, refuses permission_required, runs capture when ready
            with _StandInBpy(["voice_ui", "display_text", "document_scene", "ui_text", "grant_guard"]) as mods:
                sys.modules["bpy"].app.background = False
                vui = mods["voice_ui"]

                def _make_op():
                    op = vui.ANGELO_OT_voice_dictate()
                    op.locale = "en-US"
                    op.max_seconds = 10
                    op._reports = []
                    op.report = lambda lvl, msg: op._reports.append((set(lvl), msg))
                    return op

                backend_info = {"mode": "macos_on_device_helper", "helper_path": str(helper), "status": "ok"}

                # 1. Permission denied -> CANCELLED, never calls run_dictation_capture!
                op_denied = _make_op()
                with mock.patch.object(vui._grant_guard, "admission", return_value=(None, "scope")), \
                     mock.patch.object(vui.voice, "dictation_backend", return_value=backend_info), \
                     mock.patch.object(vui.voice, "probe_dictation_helper", return_value={
                         "available": True, "on_device": True, "authorization": "denied", "locale": "en_US",
                     }), \
                     mock.patch.object(vui.voice, "run_dictation_capture", side_effect=AssertionError("must not capture")):
                    self.assertEqual(op_denied.execute(None), {"CANCELLED"})
                self.assertEqual(op_denied._reports[0][0], {"ERROR"})
                self.assertIn("denied", op_denied._reports[0][1])

                # 2. Ready -> runs live capture & reports transcribed text
                op_ok = _make_op()
                with mock.patch.object(vui._grant_guard, "admission", return_value=(None, "scope")), \
                     mock.patch.object(vui.voice, "dictation_backend", return_value=backend_info), \
                     mock.patch.object(vui.voice, "probe_dictation_helper", return_value={
                         "available": True, "on_device": True, "authorization": "authorized", "locale": "en_US",
                     }), \
                     mock.patch.object(vui.voice, "run_dictation_capture", return_value="Add warm rim light"), \
                     mock.patch.object(vui, "_insert_dictated_text", return_value=True):
                    self.assertEqual(op_ok.execute(None), {"FINISHED"})
                self.assertEqual(op_ok._reports[0][0], {"INFO"})
                self.assertIn("Add warm rim light", op_ok._reports[0][1])


# ---- 5. R2-P1-11B Hardened GPU Sim Library Discovery & Native Fallback Diagnostics ----
class R2P111BGpuSimAndNativeFallbackTests(unittest.TestCase):
    def test_gpu_sim_discovery_blocks_env_override_in_release_and_no_parent_walk(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            fname = gsb._library_filename()
            # Plant a rogue library 3 levels above a fake nested script directory (would have been found by 7-level walk!)
            rogue_lib = root / "lib" / fname
            rogue_lib.parent.mkdir(parents=True)
            rogue_lib.write_bytes(b"rogue")
            env_lib = root / "override" / fname
            env_lib.parent.mkdir(parents=True)
            env_lib.write_bytes(b"override")
            fake_mod_file = root / "a" / "b" / "c" / "gpu_sim_native_bridge.py"
            fake_mod_file.parent.mkdir(parents=True)
            fake_mod_file.write_text("", encoding="utf-8")
            fake_exe = root / "app" / "bin" / "python"
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_text("", encoding="utf-8")

            # Release install: ANGELO_GPU_SIM_LIB ignored, parent-dir walk disabled -> returns None!
            with mock.patch.object(gsb, "__file__", str(fake_mod_file)), \
                 mock.patch.object(sys, "executable", str(fake_exe)), \
                 mock.patch.object(gsb, "_is_release_install", return_value=True), \
                 mock.patch.dict(os.environ, {"ANGELO_GPU_SIM_LIB": str(env_lib)}):
                self.assertIsNone(gsb.find_gpu_sim_library())

            # Non-release dev install: ANGELO_GPU_SIM_LIB respected
            with mock.patch.object(gsb, "__file__", str(fake_mod_file)), \
                 mock.patch.object(sys, "executable", str(fake_exe)), \
                 mock.patch.object(gsb, "_is_release_install", return_value=False), \
                 mock.patch.dict(os.environ, {"ANGELO_GPU_SIM_LIB": str(env_lib)}):
                self.assertEqual(gsb.find_gpu_sim_library(), env_lib)

            # Release install finds bundled library in bpy.app.binary_path / blender.shared
            shared_lib = fake_exe.parent / "blender.shared" / fname
            shared_lib.parent.mkdir(parents=True)
            shared_lib.write_bytes(b"shipped")
            fake_bpy = SimpleNamespace(
                utils=SimpleNamespace(resource_path=lambda _s="LOCAL": ""),
                app=SimpleNamespace(binary_path=str(fake_exe)),
            )
            with mock.patch.object(gsb, "__file__", str(fake_mod_file)), \
                 mock.patch.object(sys, "executable", str(fake_exe)), \
                 mock.patch.object(gsb, "_is_release_install", return_value=True), \
                 mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                 mock.patch.dict(os.environ, {"ANGELO_GPU_SIM_LIB": str(env_lib)}):
                self.assertEqual(gsb.find_gpu_sim_library(), shared_lib)

    def test_gpu_sim_records_explicit_fallback_reason(self):
        fake_lib = SimpleNamespace(
            angelo_gpu_sim_erosion_run=lambda *_a: 3,  # Returns CPU (3) even when METAL requested!
        )
        with mock.patch.object(gsb, "_load_library", return_value=fake_lib), \
             mock.patch.object(gsb, "_HAS_GPU", True):
            out = gsb.run_erosion_native(np.zeros((4, 4), dtype=np.float32), 1.0, 1, 1, 0.1, 0.1, 35.0, backend="METAL")
        self.assertIsNotNone(out)
        self.assertEqual(out[-1], "CPU")
        self.assertIn("METAL", gsb.last_fallback_reason())
        self.assertIn("CPU", gsb.last_fallback_reason())

        # When library is missing -> records non-empty native_library_unavailable reason
        with mock.patch.object(gsb, "_load_library", return_value=None), \
             mock.patch.object(gsb, "_LIB_LOAD_ERROR", "library_not_found"):
            self.assertIsNone(gsb.run_erosion_native(np.zeros((4, 4), dtype=np.float32), 1.0, 1, 1, 0.1, 0.1, 35.0))
        self.assertIn("library_not_found", gsb.last_fallback_reason())

    def test_deformable_cpp_fallback_reason_and_cuda_checked_memcpy(self):
        cpu_src = (ROOT / "intern/angelo_deformable/deformable_cpu.cpp").read_text(encoding="utf-8")
        self.assertIn("angelo_def_last_fallback_reason", cpu_src)
        self.assertIn("metal_step_failed_rc_", cpu_src)
        self.assertIn("cuda_step_failed_rc_", cpu_src)
        self.assertIn("explicit_gpu_backend_fallback_to_cpu", cpu_src)

        cuda_src = (ROOT / "intern/angelo_deformable/deformable_cuda.cu").read_text(encoding="utf-8")
        self.assertIn("sticky_err", cuda_src)
        for lineno, line in enumerate(cuda_src.splitlines(), start=1):
            stripped = line.strip()
            for fn in ("cudaMemcpy(", "cudaMemcpyAsync(", "cudaMemset(", "cudaMemsetAsync("):
                if fn in stripped and not stripped.startswith("//") and not stripped.startswith("*"):
                    self.assertTrue(
                        "cu_check(" in stripped or "!= cudaSuccess" in stripped or "== cudaSuccess" in stripped,
                        f"Unchecked {fn} at deformable_cuda.cu:{lineno}: {stripped}",
                    )


# ---- 6. P2 Cleanups: Audio Head Trim, Game Dev Token, Third-Party MCP 3-State, Chat Model Atomic ----
class R2P2CleanupsTests(unittest.TestCase):
    def test_mograph_audio_strip_does_not_double_count_frame_offset_start(self):
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "pulse.wav"
            sr = 8000
            # Silent for [0s, 1s), loud 440Hz sine for [1s, 2s), silent for [2s, 3s)
            t = np.arange(sr * 3, dtype=np.float32) / float(sr)
            sig = np.where((t >= 1.0) & (t < 2.0), 0.8 * np.sin(2.0 * np.pi * 440.0 * t), 0.0)
            pcm = np.clip(sig * 32767.0, -32768, 32767).astype("<i2")
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())

            with _StandInBpy(["mograph_fields_audio", "v300_path_guard"]) as mods:
                mfa = mods["mograph_fields_audio"]
                # Untrimmed media starts at frame 10; 24 frames (1.0s) trimmed off head -> frame_final_start = 34.
                # At timeline frame 36 (2 frames past cut = 1.0833s into WAV), signal MUST be loud (NOT 2.0833s silent!).
                strip = SimpleNamespace(
                    type="SOUND", mute=False, name="BeatStrip",
                    frame_start=10.0, frame_offset_start=24.0,
                    frame_final_start=34, frame_final_end=82, volume=1.0,
                    sound=SimpleNamespace(filepath=str(wav_path)),
                )
                scene = SimpleNamespace(
                    render=SimpleNamespace(fps=24, fps_base=1.0),
                    frame_start=1,
                    sequence_editor=SimpleNamespace(strips_all=[strip]),
                )
                pts = np.zeros((2, 3), dtype=np.float32)
                weights, meta = mfa._eval_audio_field(
                    pts, {"audio_amp": 1.0}, 36, scene, np.zeros(3), 0.0, 1.0,
                    read_path_fn=lambda p: Path(p).resolve(),
                )
            self.assertAlmostEqual(meta["time_s"], (36.0 - 10.0) / 24.0, places=3)
            self.assertGreater(meta["rms"], 0.4, f"Expected loud 1.08s window, got meta={meta}")
            self.assertGreater(float(weights[0]), 0.5)

    def test_game_dev_ui_never_writes_auth_token_to_os_environ(self):
        with _StandInBpy([
            "game_dev_ui", "game_dev_card", "engine_asset_ops", "game_cage_bake_ops",
            "game_lod_hulls_ops", "game_uv_engine_ops", "studio_command_palette",
            "v260_card_ctx", "card_host", "card_keep_clear", "card_scene", "chat_destinations",
            "refusal_codes", "ui_text",
        ]) as mods:
            gdu = mods["game_dev_ui"]
            gdu.clear_session_auth_token()
            fake_mesh = SimpleNamespace(name="HeroPillar", modifiers=[])
            src = gdu._GameDevSource()
            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch.object(gdu.card_ctx, "make_live_context", return_value=SimpleNamespace()), \
                 mock.patch.object(gdu.card_ctx, "scope_active_mesh", return_value=fake_mesh), \
                 mock.patch.object(gdu.pal, "resolve_project_output_dir", return_value="/tmp/out"), \
                 mock.patch.object(gdu.eng_ops, "apply_engine_asset_link", return_value={}):
                os.environ.pop("ANGELO_LINK_TOKEN", None)
                ok, tone, _msg, body = src.apply("export_link", {"auth_token": "tok-private-999", "link_engine": "UNITY"})
                self.assertTrue(ok)
                self.assertEqual(tone, "success")
                self.assertTrue(body)
                self.assertNotIn("ANGELO_LINK_TOKEN", os.environ)
                self.assertEqual(gdu.session_auth_token(), "tok-private-999")
            gdu.clear_session_auth_token()
            self.assertEqual(gdu.session_auth_token(), "")

    def test_third_party_mcp_three_state_status_when_disable_succeeds_but_angelo_switch_fails(self):
        with _StandInBpy([
            "third_party_mcp_ops", "third_party_mcp_preflight", "third_party_mcp",
            "third_party_mcp_notice", "external_clients", "edit_tool_hold", "grant_guard", "ui_text",
        ]) as mods:
            ops = mods["third_party_mcp_ops"]
            ops.addon_errors.clear()

            fake_ext_ui = SimpleNamespace(results={}, NOT_SAVED="not_saved", _redraw=lambda: None)
            fake_ui = SimpleNamespace(preferences=lambda: SimpleNamespace(allow_local_cli=False))
            fake_tp = mods["third_party_mcp"]

            # Case 1: switch_enable where disable succeeds, _finish_switch raises
            with mock.patch.dict(sys.modules, {"angelo_agent.external_ui": fake_ext_ui, "angelo_agent.ui": fake_ui}), \
                 mock.patch.object(ops, "_disable_for_job", return_value=True), \
                 mock.patch.object(ops, "_finish_switch", side_effect=RuntimeError("prefs locked")), \
                 mock.patch.object(fake_tp, "is_loaded", return_value=False), \
                 mock.patch.object(fake_tp, "enabled_modules", return_value=set()), \
                 mock.patch.object(fake_tp, "save_preferences_if_auto", lambda: None):
                ok = ops._run_guarded_job("switch_enable", "blender_mcp", "Blender MCP", "")
            self.assertFalse(ok)
            self.assertIn("blender_mcp", ops.addon_errors)
            self.assertEqual(ops.addon_errors["blender_mcp"][0], ops.SWITCH_ENABLE_FAILED)
            msg = ops.addon_error("blender_mcp")
            self.assertIn("Disabled Blender MCP", msg)
            self.assertIn("failed", msg.lower())
            self.assertIn("Preferences > Add-ons", msg)

            # Case 2: switch_connect where disable succeeds, _finish_switch raises
            ops.addon_errors.clear()
            with mock.patch.dict(sys.modules, {"angelo_agent.external_ui": fake_ext_ui, "angelo_agent.ui": fake_ui}), \
                 mock.patch.object(ops, "_disable_for_job", return_value=True), \
                 mock.patch.object(ops, "_finish_switch", side_effect=RuntimeError("connect write failed")), \
                 mock.patch.object(fake_tp, "is_loaded", return_value=False), \
                 mock.patch.object(fake_tp, "enabled_modules", return_value=set()), \
                 mock.patch.object(fake_tp, "save_preferences_if_auto", lambda: None):
                ok2 = ops._run_guarded_job("switch_connect", "blender_mcp", "Blender MCP", "claude_code")
            self.assertFalse(ok2)
            self.assertEqual(ops.addon_errors["blender_mcp"][0], ops.SWITCH_CONNECT_FAILED)
            msg2 = ops.addon_error("blender_mcp")
            self.assertIn("Disabled Blender MCP", msg2)
            self.assertIn("Claude Code", msg2)
            self.assertIn("Preferences > Add-ons", msg2)

    def test_new_chat_model_inherit_external_is_atomic_on_catalog_exception(self):
        record = {"id": "conn-1", "mode": "codex_subscription"}
        shown = SimpleNamespace(state={"options": {"model": "gpt-5"}}, selection_connection_id="conn-1")
        fake_ui = SimpleNamespace(
            get_controller=lambda: shown,
            connection_record=lambda _c: record,
            connection_ready=lambda _r: True,
            is_coding=lambda _r: True,
            catalogs=mock.Mock(side_effect=RuntimeError("catalog disk error")),
        )
        state = {"options": {"approval": "ASK"}}
        with mock.patch.dict(sys.modules, {"angelo_agent.ui": fake_ui}):
            result = new_chat_model.inherit_external("/tmp", state)
        self.assertEqual(result, "")
        self.assertEqual(state, {"options": {"approval": "ASK"}})
        self.assertNotIn("provider", state)
        self.assertNotIn("connection_id", state)


if __name__ == "__main__":
    unittest.main()
