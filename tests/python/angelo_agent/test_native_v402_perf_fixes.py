# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests covering v4.0.2 cross-platform performance & fast-path fixes."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import os
from pathlib import Path
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core"
sys.path[:0] = [str(ADDON), str(Path(__file__).resolve().parent)]

from addon_stand_in_import import import_against_stand_ins  # noqa: E402
from angelo_agent import (  # noqa: E402
    exact_fence,
    fallback_telemetry,
    native_fingerprint,
    program_admission,
    program_sync_commit,
    script_source,
    server_worker,
    unreal_render_io,
)
from angelo_agent.program_jobs import MAX_FUSED_POLL_SECONDS, ProgramJob, WriterLease  # noqa: E402


class GlbFastPathSafetyTests(unittest.TestCase):
    def test_web_export_extension_fast_path_safe_for_plain_exports_only(self):
        fake_bpy = ModuleType("bpy")
        fake_bpy.types = type("_Types", (), {"__getattr__": lambda _self, _n: object})()
        fake_bpy.props = type("_Props", (), {"__getattr__": lambda _self, _n: (lambda *a, **k: None)})()
        fake_bpy.data = SimpleNamespace()
        fake_bpy.app = SimpleNamespace(translations=SimpleNamespace(pgettext_n=lambda s, *_a: s))
        (web_export,) = import_against_stand_ins(fake_bpy, ("web_export",))
        ext = web_export.WebExportExtension()
        self.assertTrue(ext.angelo_fast_path_safe({}))
        self.assertTrue(ext.angelo_fast_path_safe({"gltf_export_id": ""}))
        self.assertTrue(ext.angelo_fast_path_safe({"gltf_export_id": "user_export"}))
        for angelo_id in (web_export.EXPORT_ID, web_export.LINK_EXPORT_ID, "angelo_link"):
            with self.subTest(gltf_export_id=angelo_id):
                self.assertFalse(ext.angelo_fast_path_safe({"gltf_export_id": angelo_id}))


class UnrealScratchSweepTests(unittest.TestCase):
    def test_sweep_skips_non_prefix_entries_without_stat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = root / f"{unreal_render_io.SCRATCH_PREFIX}old"
            fresh = root / f"{unreal_render_io.SCRATCH_PREFIX}new"
            unrelated_dir = root / "unrelated_dir"
            unrelated_file = root / "unrelated.txt"
            stale.mkdir()
            fresh.mkdir()
            unrelated_dir.mkdir()
            unrelated_file.write_text("hi", encoding="utf-8")
            old_ts = time.time() - 7200.0
            os.utime(stale, (old_ts, old_ts))

            statted = []
            real_scandir = os.scandir

            class _TrackedEntry:
                def __init__(self, inner):
                    self._inner = inner
                    self.name = inner.name
                    self.path = inner.path

                def is_dir(self, *, follow_symlinks=True):
                    statted.append(("is_dir", self.name))
                    return self._inner.is_dir(follow_symlinks=follow_symlinks)

                def stat(self, *, follow_symlinks=True):
                    statted.append(("stat", self.name))
                    return self._inner.stat(follow_symlinks=follow_symlinks)

            class _TrackedScandir:
                def __init__(self, path):
                    self._cm = real_scandir(path)

                def __enter__(self):
                    return (_TrackedEntry(e) for e in self._cm.__enter__())

                def __exit__(self, *exc):
                    return self._cm.__exit__(*exc)

            with patch.object(unreal_render_io.os, "scandir", side_effect=_TrackedScandir):
                removed = unreal_render_io.sweep_orphaned_scratch_dirs(max_age_s=3600.0, base_dir=root)

            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(unrelated_dir.exists())
            self.assertTrue(unrelated_file.exists())
            self.assertTrue(all(name.startswith(unreal_render_io.SCRATCH_PREFIX) for _, name in statted), statted)


class NativeMutableClosureTests(unittest.TestCase):
    def tearDown(self):
        exact_fence.end()

    def test_stage_original_uids_and_undeclared_dependencies_use_native_batch_and_fallback(self):
        class FakeObj:
            def __init__(self, uid, name):
                self.session_uid = uid
                self.name = name

        o1, o2, mat1, dep = FakeObj(10, "A"), FakeObj(20, "B"), FakeObj(100, "Mat"), FakeObj(99, "Parent")
        calls = []

        def fake_native_closures(objs, max_items, max_ids):
            calls.append(tuple(o.session_uid for o in objs))
            out = []
            for o in objs:
                if o.session_uid == 10:
                    out.append(((o1, mat1), (dep,)))
                else:
                    out.append(None)  # Force Python fallback for o2 only.
            return out

        fake_bridge = SimpleNamespace(program_mutable_closures=fake_native_closures)
        stage = SimpleNamespace(originals={"h1": o1, "h2": o2})
        py_fallback_calls = []

        def fake_py_deps(obj):
            py_fallback_calls.append(obj.session_uid)
            return [obj]

        with patch.object(native_fingerprint, "bridge", return_value=fake_bridge), \
             patch.object(program_sync_commit, "_mutable_dependencies", side_effect=fake_py_deps), \
             patch.object(program_admission, "_mutable_dependencies", side_effect=fake_py_deps), \
             patch.object(program_admission, "_embedded_links", return_value=()), \
             exact_fence.fence():
            uids = program_sync_commit.stage_original_uids(stage)
            self.assertEqual(uids, {10, 100, 20})
            self.assertEqual(calls, [(10, 20)])
            self.assertEqual(py_fallback_calls, [20])

            # Inside the same fence, o1 hits memo.checks("closure_object_refs", 10) without re-calling native!
            deps = program_admission.undeclared_dependencies([o1])
            self.assertEqual(deps, [dep])
            self.assertEqual(len(calls), 1)

    def test_native_check_stage_forwards_exempt_uids(self):
        seen = []

        def fake_check(*args):
            seen.append(args)
            return (0, 1)

        fake_bridge = SimpleNamespace(check_stage_isolation=fake_check)
        stage = SimpleNamespace(scene=object())
        with patch.object(native_fingerprint, "bridge", return_value=fake_bridge), \
             patch.object(program_sync_commit, "_stage_roots", return_value=()):
            self.assertTrue(program_sync_commit.native_check_stage(stage, {1}, {2}, set(), exempt_uids={7, 8}))
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(seen[0]), 12)
        self.assertEqual(seen[0][11], {7, 8})


class HeadlessYieldBudgetAndWorkerTests(unittest.TestCase):
    def test_program_job_poll_honors_explicit_yield_budget(self):
        from test_native_program_jobs import Backend, HANDLE, program

        class TimedBackend(Backend):
            fuse_phases = True

            def __init__(self):
                super().__init__()
                self.now = 0.0

            def operation_quantum_clock(self):
                self.now += MAX_FUSED_POLL_SECONDS * 2.0  # Exceeds default 16 ms after 1 step.
                return self.now

        # Default interactive budget yields after PREPARE (>16 ms).
        b_ui = TimedBackend()
        j_ui = ProgramJob(b_ui, program(), writer=WriterLease())
        j_ui.poll()
        self.assertFalse(j_ui.ready_to_commit)
        self.assertFalse(j_ui.closed)

        # Headless yield_budget=30.0 completes the full fused job in a single poll.
        b_hl = TimedBackend()
        j_hl = ProgramJob(b_hl, program(), writer=WriterLease())
        j_hl.poll(yield_budget=30.0)
        self.assertTrue(j_hl.ready_to_commit)

    def test_server_worker_single_reset_per_stateless_job_and_no_import_on_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            resets = []

            def fake_reset(_bpy, *, stateless=True, environ=None):
                resets.append(stateless)
                return {"ok": True}

            fake_bpy = SimpleNamespace(
                context=SimpleNamespace(window_manager=SimpleNamespace(windows=[SimpleNamespace()])),
                app=SimpleNamespace(version=(5, 3, 1), ffmpeg=SimpleNamespace(supported=False)),
            )
            host = server_worker.ServerWorkerHost(
                fake_bpy, None, tmp, (tmp,), stateful=False, scene_clean=True,
            )
            with patch.object(server_worker, "_reset_scene", side_effect=fake_reset), \
                 patch.object(server_worker, "_op_blockout_render", return_value={"success": True}):
                frame = {"request": {"op": "blockout_render", "job_id": "j1", "payload": {}}}
                r1 = host._handle(frame)
                r2 = host._handle({"request": {"op": "blockout_render", "job_id": "j2", "payload": {}}})
            self.assertTrue(r1["ok"])
            self.assertTrue(r2["ok"])
            # 1 post-job reset per stateless job (NOT 2x pre+post)!
            self.assertEqual(len(resets), 2)
            self.assertTrue(host._scene_clean)

        # _clear_module_caches must never import modules not already in sys.modules.
        import importlib
        with patch.object(importlib, "import_module", side_effect=AssertionError("must not import")):
            server_worker._clear_module_caches()


class ScriptSourceAndTelemetryTests(unittest.TestCase):
    def test_parsed_ast_cache_and_single_pass_signal_extraction(self):
        code = "import bpy\nbpy.ops.mesh.primitive_cube_add()\nbpy.data.materials.new('M')\n"
        t1 = script_source.parsed(code)
        t2 = script_source.parsed(code)
        self.assertIsNotNone(t1)
        self.assertIs(t1, t2)
        sig = fallback_telemetry._extract_signals(t1)
        self.assertIn("mesh.primitive_cube_add", sig["bpy_ops"])
        self.assertIn("materials.new", sig["bpy_data_new"])


if __name__ == "__main__":
    unittest.main()
