# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Angelo v3.0.0 security, headless vetting, commit hooks, Engine Link & OpenCode prompt tracking."""

import suite_isolation  # noqa: F401  First: never touch real user logins or policy files.

import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

import angelo_server  # noqa: E402
import prompt_audit  # noqa: E402
import prompt_sources  # noqa: E402
import server_async_api  # noqa: E402
from antigravity_fixtures import isolate_policy_sources  # noqa: E402
from angelo_agent import (  # noqa: E402
    acp_harness_provider,
    acp_harness_specs,
    action_schemas,
    engine_asset_ops,
    opencode_provider,
    policy_deny_read,
    program_spec,
    refusal_codes,
    server_codex_spec,
    server_pool,
    server_worker_session,
    v300_commit_hooks,
    v300_ext_commit_hooks,
    v300_path_guard,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

FAKE_GLB = b"glTF\x02\x00\x00\x00\x14\x00\x00\x00\x00\x00\x00\x00JSON"


def setUpModule():
    unittest.addModuleCleanup(isolate_policy_sources())


class _FakeSceneObj:
    """Hashable duck-typed Blender Object stub for commit hook unit tests."""

    def __init__(self, name, obj_type="MESH", modifiers=None):
        self.name = name
        self.type = obj_type
        self.modifiers = list(modifiers or ())


def _fake_bpy_for_blend(scenes, *, blend_dir=None):
    """Minimal duck-typed bpy stub for testing ``vet_opened_blend``."""
    base = Path(blend_dir) if blend_dir is not None else None

    def _abspath(raw):
        s = str(raw)
        if s.startswith("//") and base is not None:
            return str(base / s[2:])
        return s

    return SimpleNamespace(
        path=SimpleNamespace(abspath=_abspath),
        data=SimpleNamespace(libraries=(), images=(), sounds=(), cache_files=(), scenes=scenes),
    )


def _output_file_node(*, directory="", base_path="", file_name="", file_slots=(), file_output_items=(),
                      bl_idname="CompositorNodeOutputFile", node_type="OUTPUT_FILE"):
    return SimpleNamespace(
        bl_idname=bl_idname,
        type=node_type,
        directory=directory,
        base_path=base_path,
        file_name=file_name,
        file_slots=list(file_slots),
        file_output_items=list(file_output_items),
        node_tree=None,
    )


class P004CompositorVettingTests(unittest.TestCase):
    """P0-04: vet_opened_blend checks Blender 5.3 compositing_node_group, compositor_effects, legacy node_tree & nested groups."""

    def test_compositing_node_group_and_effects_reject_external_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            job_dir = root / "job"
            outside = root / "outside"
            job_dir.mkdir()
            outside.mkdir()

            # 1. Blender 5.3 scene.compositing_node_group with external directory
            fo = _output_file_node(directory=str(outside))
            scene = SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[fo]), node_tree=None)
            with self.assertRaisesRegex(ValueError, "Compositor File Output"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene]), job_dir, ())

            # 2. Blender 5.3 scene.compositor_effects (non-active effect stack)
            ef = SimpleNamespace(node_group=SimpleNamespace(nodes=[fo]))
            scene_ef = SimpleNamespace(compositing_node_group=None, compositor_effects=[ef], node_tree=None)
            with self.assertRaisesRegex(ValueError, "Compositor File Output"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_ef]), job_dir, ())

            # 3. Legacy scene.node_tree with external base_path
            fo_legacy = _output_file_node(base_path=str(outside), bl_idname="", node_type="OUTPUT_FILE")
            scene_legacy = SimpleNamespace(compositing_node_group=None, node_tree=SimpleNamespace(nodes=[fo_legacy]))
            with self.assertRaisesRegex(ValueError, "Compositor File Output"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_legacy]), job_dir, ())

    def test_nested_compositor_node_group_traversal_and_subpath_escapes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            job_dir = root / "job"
            outside = root / "outside"
            job_dir.mkdir()
            outside.mkdir()
            renders = job_dir / "renders"
            renders.mkdir()
            symlink_out = renders / "escape_link"
            symlink_out.symlink_to(outside)

            # Nested CompositorNodeGroup (2 levels deep) containing File Output with traversal in file_output_items
            inner_fo = _output_file_node(
                directory=str(renders),
                file_output_items=[SimpleNamespace(name="../../outside/pwn")],
            )
            inner_grp = SimpleNamespace(nodes=[inner_fo])
            mid_grp = SimpleNamespace(nodes=[SimpleNamespace(type="GROUP", bl_idname="CompositorNodeGroup", node_tree=inner_grp)])
            top_grp = SimpleNamespace(nodes=[SimpleNamespace(type="GROUP", bl_idname="CompositorNodeGroup", node_tree=mid_grp)])
            scene = SimpleNamespace(compositing_node_group=top_grp, node_tree=None)
            with self.assertRaisesRegex(ValueError, "file_output_item"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene]), job_dir, ())

            # file_slots[*].path traversal
            fo_slot = _output_file_node(
                directory=str(renders),
                file_slots=[SimpleNamespace(path="../outside/slot_pwn")],
            )
            scene_slot = SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[fo_slot]), node_tree=None)
            with self.assertRaisesRegex(ValueError, "file_slot"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_slot]), job_dir, ())

            # Absolute external path in file_output_items[*].name
            fo_abs = _output_file_node(
                directory=str(renders),
                file_output_items=[SimpleNamespace(name=str(outside / "abs.exr"))],
            )
            scene_abs = SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[fo_abs]), node_tree=None)
            with self.assertRaisesRegex(ValueError, "file_output_item"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_abs]), job_dir, ())

            # Symlink escape via directory
            fo_sym_dir = _output_file_node(directory=str(symlink_out))
            scene_sym_dir = SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[fo_sym_dir]), node_tree=None)
            with self.assertRaisesRegex(ValueError, "directory"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_sym_dir]), job_dir, ())

            # Symlink escape via file_output_items[*].name
            fo_sym_item = _output_file_node(
                directory=str(renders),
                file_output_items=[SimpleNamespace(name="escape_link/pwn")],
            )
            scene_sym_item = SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[fo_sym_item]), node_tree=None)
            with self.assertRaisesRegex(ValueError, "file_output_item"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_sym_item]), job_dir, ())

            # Blender-relative //../outside escaping job_dir
            fo_rel = _output_file_node(directory="//../outside")
            scene_rel = SimpleNamespace(compositing_node_group=SimpleNamespace(nodes=[fo_rel]), node_tree=None)
            with self.assertRaisesRegex(ValueError, "directory"):
                server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_rel], blend_dir=job_dir), job_dir, ())

            # Valid confined File Output with benign slots/items passes cleanly (even with group cycles!)
            fo_ok = _output_file_node(
                directory=str(renders),
                file_name="pass_",
                file_slots=[SimpleNamespace(path="beauty")],
                file_output_items=[SimpleNamespace(name="Image"), SimpleNamespace(name="sub/Depth")],
            )
            cyc_grp = SimpleNamespace(nodes=[fo_ok])
            cyc_grp.nodes.append(SimpleNamespace(type="GROUP", bl_idname="CompositorNodeGroup", node_tree=cyc_grp))
            scene_ok = SimpleNamespace(compositing_node_group=cyc_grp, node_tree=None)
            server_worker_session.vet_opened_blend(_fake_bpy_for_blend([scene_ok]), job_dir, ())


class P005PathGuardDenyReadTests(unittest.TestCase):
    """P0-05: require_read_path always enforces policy_deny_read in both desktop and headless modes, incl. symlinks."""

    def test_desktop_and_headless_enforce_policy_deny_read_including_symlinks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            secret_dir = root / "secret"
            public_dir = root / "public"
            secret_dir.mkdir()
            public_dir.mkdir()
            secret_file = secret_dir / "keys.obj"
            secret_file.write_text("v 0 0 0\n", encoding="utf-8")
            public_file = public_dir / "cube.obj"
            public_file.write_text("v 0 0 0\n", encoding="utf-8")
            sym_to_secret = public_dir / "sneaky_link.obj"
            sym_to_secret.symlink_to(secret_file)
            sym_inside_secret = secret_dir / "out_link.obj"
            sym_inside_secret.symlink_to(public_file)

            deny_policy = policy_deny_read.Policy(
                rules=(policy_deny_read.Rule("path", str(secret_dir), "org-policy", "Angelo", False),),
                problems=(),
                skipped=(),
            )
            with mock.patch.object(policy_deny_read, "current", return_value=deny_policy):
                # Desktop mode: allowed public file succeeds
                self.assertEqual(v300_path_guard.require_read_path(str(public_file)), public_file.resolve())

                # Desktop mode: direct denied file fails closed with READ_ONLY
                with self.assertRaises(RefusalError) as ctx1:
                    v300_path_guard.require_read_path(str(secret_file))
                self.assertEqual(ctx1.exception.code, "READ_ONLY")

                # Desktop mode: symlink in public_dir pointing to denied file fails closed
                with self.assertRaises(RefusalError) as ctx2:
                    v300_path_guard.require_read_path(str(sym_to_secret))
                self.assertEqual(ctx2.exception.code, "READ_ONLY")

                # Desktop mode: symlink inside denied dir pointing to public file fails closed
                with self.assertRaises(RefusalError) as ctx3:
                    v300_path_guard.require_read_path(str(sym_inside_secret))
                self.assertEqual(ctx3.exception.code, "READ_ONLY")

                # Headless mode: even when root is an allowed_input_root, policy_deny_read STILL blocks denied paths!
                with v300_path_guard.server_confinement(public_dir, allowed_input_roots=(root,)):
                    self.assertEqual(v300_path_guard.require_read_path(str(public_file)), public_file.resolve())
                    with self.assertRaises(RefusalError) as ctx4:
                        v300_path_guard.require_read_path(str(secret_file))
                    self.assertEqual(ctx4.exception.code, "READ_ONLY")
                    with self.assertRaises(RefusalError) as ctx5:
                        v300_path_guard.require_read_path(str(sym_to_secret))
                    self.assertEqual(ctx5.exception.code, "READ_ONLY")


class P006P008P205CommitHooksTests(unittest.TestCase):
    """P0-06 exact rollback (no glob), P0-08 section targets refusal, and P2-05 live post-commit receipts."""

    def test_engine_bridge_and_deep_exr_never_glob_output_dir_and_rollback_exact_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            eng_dir = root / "eng_out"
            deep_dir = root / "deep_out"
            eng_dir.mkdir()
            deep_dir.mkdir()

            # Unrelated bystander files that MUST NEVER be read into RAM or deleted on rollback
            bystander_eng = eng_dir / "sacred_bystander.blend"
            bystander_eng.write_bytes(b"DO_NOT_TOUCH_ENGINE")
            bystander_deep = deep_dir / "sacred_bystander.mov"
            bystander_deep.write_bytes(b"DO_NOT_TOUCH_DEEP")

            # Pre-existing target files that SHOULD be restored on rollback
            pre_manifest = eng_dir / "EnginePillar_asset.json"
            pre_manifest.write_text('{"old": true}', encoding="utf-8")
            pre_chan = deep_dir / "camera_track.chan"
            pre_chan.write_text("OLD_CHAN_DATA\n", encoding="utf-8")

            # Build mock object with GN modifier
            sock_h = SimpleNamespace(item_type="SOCKET", in_out="INPUT", socket_type="NodeSocketFloat",
                                     name="HeightScale", identifier="Socket_2", default_value=2.0, min_value=0.1, max_value=10.0)
            ng = SimpleNamespace(name="PillarGN", interface=SimpleNamespace(items_tree=[sock_h]))
            mod = SimpleNamespace(name="GeometryNodes", type="NODES", node_group=ng, properties=SimpleNamespace(inputs={"Socket_2": {"value": 3.5}}))
            pillar = SimpleNamespace(name="EnginePillar", type="MESH", modifiers={"GeometryNodes": mod})
            live_scene = SimpleNamespace(name="Scene", frame_start=1, frame_end=1, objects={"EnginePillar": pillar})

            stage = SimpleNamespace(
                originals={"obj:1": pillar},
                context=SimpleNamespace(aliases={}),
                extras={
                    "v300_engine_bridges": [{
                        "target": "obj:1",
                        "modifier_name": "GeometryNodes",
                        "output_dir": str(eng_dir),
                        "target_engine": "ALL",
                        "stream_glb": False,
                    }],
                    "v300_deep_exr": [{
                        "params": {
                            "operation": "EXPORT_DEEP_AND_COMP",
                            "output_dir": str(deep_dir),
                            "frame_start": 1,
                            "frame_end": 1,
                            "width": 16,
                            "height": 16,
                            "depth_slices": 2,
                        },
                        "null_handles": [],
                    }],
                },
            )

            def _fake_deep_exr(_scene, params, _nulls):
                od = Path(params["output_dir"])
                chan = od / "camera_track.chan"
                man = od / "compositor_exchange.json"
                npz = od / "deep_f0001.npz"
                exr = od / "deep_scanline_f0001.exr"
                extra = od / "extra_reported_by_subagent_a.exr"
                chan.write_text("NEW_CHAN\n", encoding="utf-8")
                man.write_text('{"ok": true}', encoding="utf-8")
                npz.write_bytes(b"NPZ")
                exr.write_bytes(b"EXR")
                extra.write_bytes(b"EXTRA_EXR")
                return {
                    "manifest_path": str(man),
                    "camera_chan": str(chan),
                    "deep_exr_files": [str(exr)],
                    "written_files": [str(chan), str(man), str(npz), str(exr), str(extra)],
                    "frames_exported": 1,
                }

            fake_perf_mod = ModuleType("angelo_agent.perf_deep_exr_ops")
            fake_perf_mod.execute_deep_exr_exchange = _fake_deep_exr

            journal = []
            commit_receipts = {}
            orig_glob = Path.glob
            orig_read_bytes = Path.read_bytes

            def _guard_glob(self, pattern):
                if self.resolve() in {eng_dir, deep_dir}:
                    raise AssertionError(f"v300_commit_hooks must NEVER call Path.glob({pattern!r}) on {self}")
                return orig_glob(self, pattern)

            def _guard_read_bytes(self):
                if self.resolve() in {bystander_eng, bystander_deep}:
                    raise AssertionError(f"v300_commit_hooks must NEVER read unrelated bystander file {self}")
                return orig_read_bytes(self)

            with (
                mock.patch.dict(sys.modules, {"angelo_agent.perf_deep_exr_ops": fake_perf_mod}),
                mock.patch.object(Path, "glob", _guard_glob),
                mock.patch.object(Path, "read_bytes", _guard_read_bytes),
            ):
                returned = v300_commit_hooks.apply(
                    stage, live_scene, undo_journal=journal, commit_receipts=commit_receipts,
                )

            # Verify P2-05 receipts captured and attached
            self.assertIs(returned, commit_receipts)
            self.assertIn("v300_engine_bridges", returned)
            self.assertIn("v300_deep_exr", returned)
            self.assertEqual(stage.extras["v300_live_receipts"], returned)
            self.assertEqual(returned["v300_deep_exr"][0]["frames_exported"], 1)
            self.assertIn("written_files", returned["v300_engine_bridges"][0])
            json.dumps(returned)  # Must be cleanly JSON-serializable

            # Files were written
            self.assertIn('"EnginePillar"', pre_manifest.read_text(encoding="utf-8"))
            self.assertTrue((eng_dir / "AngeloAsset_EnginePillar.cs").is_file())
            self.assertTrue((eng_dir / "angelo_live_param_sync_enginepillar.py").is_file())
            self.assertEqual(pre_chan.read_text(encoding="utf-8"), "NEW_CHAN\n")
            self.assertTrue((deep_dir / "extra_reported_by_subagent_a.exr").is_file())

            # Rollback journal restores pre-existing target files, unlinks newly created ones, leaves bystanders untouched
            for fn in reversed(journal):
                fn()

            self.assertEqual(pre_manifest.read_text(encoding="utf-8"), '{"old": true}')
            self.assertFalse((eng_dir / "AngeloAsset_EnginePillar.cs").exists())
            self.assertFalse((eng_dir / "angelo_asset_enginepillar.gd").exists())
            self.assertFalse((eng_dir / "AngeloAsset_EnginePillar.ue.json").exists())
            self.assertFalse((eng_dir / "angelo_live_param_sync_enginepillar.py").exists())
            self.assertEqual(bystander_eng.read_bytes(), b"DO_NOT_TOUCH_ENGINE")

            self.assertEqual(pre_chan.read_text(encoding="utf-8"), "OLD_CHAN_DATA\n")
            self.assertFalse((deep_dir / "compositor_exchange.json").exists())
            self.assertFalse((deep_dir / "deep_f0001.npz").exists())
            self.assertFalse((deep_dir / "deep_scanline_f0001.exr").exists())
            self.assertFalse((deep_dir / "extra_reported_by_subagent_a.exr").exists())
            self.assertEqual(bystander_deep.read_bytes(), b"DO_NOT_TOUCH_DEEP")

    def test_p008_arch_sections_refuses_missing_explicit_targets_instead_of_slicing_whole_scene(self):
        wall_a = _FakeSceneObj("Wall_A", "MESH")
        wall_b = _FakeSceneObj("Wall_B", "MESH")
        live_scene = SimpleNamespace(objects={"Wall_A": wall_a, "Wall_B": wall_b})
        calls = []

        fake_arch_mod = ModuleType("angelo_agent.arch_drawing_site_ops")

        def _materialize(scene, tgts, cut_h):
            calls.append(([o.name for o in tgts], cut_h))
            return {"operation": "SECTION_CUT_POCHE", "sliced_objects": [o.name for o in tgts]}

        fake_arch_mod.materialize_section_cut_poche = _materialize

        # 1. Explicit non-empty targets where NONE resolve -> RefusalError (never fallback to all meshes!)
        stage_missing = SimpleNamespace(
            originals={}, context=SimpleNamespace(aliases={}),
            extras={"v300_arch_sections": [{"targets": ["DeletedWall"], "params": {"cut_height_m": 1.2}}]},
        )
        with mock.patch.dict(sys.modules, {"angelo_agent.arch_drawing_site_ops": fake_arch_mod}):
            with self.assertRaises(RefusalError) as ctx:
                v300_ext_commit_hooks.apply_ext(stage_missing, live_scene, lambda *_a, **_kw: None)
        self.assertIn(ctx.exception.code, refusal_codes.CODES)
        self.assertEqual(ctx.exception.code, "STALE_DEPENDENCY")
        self.assertEqual(calls, [])

        # 2. Explicit empty targets -> targets all meshes and returns receipt
        stage_all = SimpleNamespace(
            originals={}, context=SimpleNamespace(aliases={}),
            extras={"v300_arch_sections": [{"targets": [], "params": {"cut_height_m": 1.5}}]},
        )
        with mock.patch.dict(sys.modules, {"angelo_agent.arch_drawing_site_ops": fake_arch_mod}):
            receipts = v300_ext_commit_hooks.apply_ext(stage_all, live_scene, lambda *_a, **_kw: None)
        self.assertEqual(calls[-1], (["Wall_A", "Wall_B"], 1.5))
        self.assertEqual(receipts["v300_arch_sections"][0]["sliced_objects"], ["Wall_A", "Wall_B"])

        # 3. Explicit resolved single target -> slices ONLY that target
        stage_one = SimpleNamespace(
            originals={}, context=SimpleNamespace(aliases={}),
            extras={"v300_arch_sections": [{"targets": ["Wall_A"], "params": {"cut_height_m": 2.0}}]},
        )
        with mock.patch.dict(sys.modules, {"angelo_agent.arch_drawing_site_ops": fake_arch_mod}):
            receipts_one = v300_ext_commit_hooks.apply_ext(stage_one, live_scene, lambda *_a, **_kw: None)
        self.assertEqual(calls[-1], (["Wall_A"], 2.0))
        self.assertEqual(receipts_one["v300_arch_sections"][0]["sliced_objects"], ["Wall_A"])

    def test_p205_receipts_collected_for_heavy_perf_checkpoints_time_editor_and_batch_flows(self):
        arm = SimpleNamespace(name="HeroRig", type="ARMATURE")
        mesh = SimpleNamespace(name="HeroMesh", type="MESH")
        live_scene = SimpleNamespace(name="Scene", objects={"HeroRig": arm, "HeroMesh": mesh})

        fake_perf = ModuleType("angelo_agent.perf_deep_exr_ops")
        fake_perf.execute_heavy_scene_perf = lambda *_a, **_kw: {"proxied_objects": 5, "threshold": 5000}
        fake_ckpt = ModuleType("angelo_agent.scene_checkpoint_ops")
        fake_ckpt.execute_scene_checkpoint = lambda *_a, **_kw: {"checkpoint": "v1", "operation": "SAVE"}
        fake_time = ModuleType("angelo_agent.flesh_time_ops")
        fake_time.execute_time_editor_live = lambda *_a, **_kw: {"stitched_frames": 48}
        fake_batch = ModuleType("angelo_agent.batch_pipeline_ops")
        fake_batch.run_batch_pipeline_live = lambda *_a, **_kw: {"passed_assets": 3}

        stage = SimpleNamespace(
            originals={"arm": arm, "mesh": mesh},
            context=SimpleNamespace(aliases={}),
            extras={
                "v300_heavy_perf": [{"operation": "PROXY_OPTIMIZE", "poly_threshold": 5000, "active_object": "mesh"}],
                "v300_checkpoints": [{"operation": "SAVE", "name": "v1"}],
                "v300_time_editor": [{"armature": "arm", "operation": "STITCH_ROOT_MOTION"}],
                "v300_batch_flows": [{"input_files": ["/tmp/a.obj"], "output_dir": "/tmp/out"}],
            },
        )
        with mock.patch.dict(sys.modules, {
            "angelo_agent.perf_deep_exr_ops": fake_perf,
            "angelo_agent.scene_checkpoint_ops": fake_ckpt,
            "angelo_agent.flesh_time_ops": fake_time,
            "angelo_agent.batch_pipeline_ops": fake_batch,
        }):
            receipts = v300_commit_hooks.apply(stage, live_scene)

        self.assertEqual(receipts["v300_heavy_perf"][0]["proxied_objects"], 5)
        self.assertEqual(receipts["v300_checkpoints"][0]["checkpoint"], "v1")
        self.assertEqual(receipts["v300_time_editor"][0]["stitched_frames"], 48)
        self.assertEqual(receipts["v300_batch_flows"][0]["passed_assets"], 3)
        self.assertEqual(stage.extras["v300_live_receipts"], receipts)


class P011EngineLinkAndRecookTests(unittest.TestCase):
    """P0-11 / Roadmap #22: validated recook payload, multi-param Unity/Godot/Unreal live reload & HTTP route."""

    def test_build_geonodes_recook_payload_passes_real_validate_program(self):
        cases = [
            {
                "target_object": "Hero Pillar (01)",
                "modifier_name": "GeometryNodes",
                "params": {"Socket_2": 4.25, "Input.Seg Count": 8, "Socket_4": True},
            },
            {
                "target_object": "EnginePillar",
                "params": {"HeightScale": 2.0},
                "output_dir": "/tmp/bridge_out",
                "target_engine": "GODOT",
                "scene_handle": "scn:" + "a" * 32 + ":3",
                "scene_revision": "beef1234",
            },
            {
                "target_object": "InspectOnly",
                "params": {},
            },
        ]
        for raw in cases:
            built = server_async_api.build_geonodes_recook_payload(raw)
            validated = program_spec.validate_program("angelo_scene_program", built["program"])
            self.assertEqual(validated["mode"], "APPLY")
            self.assertGreaterEqual(len(validated["operations"]), 1)
            for op in validated["operations"]:
                self.assertEqual(op["kind"], "engine_asset_link")
                self.assertTrue(op["target"])

        # Multi-param produces one UPDATE_PARAM per param in order
        multi = server_async_api.build_geonodes_recook_payload(cases[0])
        self.assertEqual(len(multi["program"]["operations"]), 3)
        self.assertEqual(multi["export_format"], "GLB")

        # Invalid payloads fail cleanly before worker submission
        for bad in (
            {"target_object": "", "params": {"a": 1}},
            {"target_object": "Box", "params": {"a": float("nan")}},
            {"target_object": "Box", "params": {"a": "unsupported_str"}},
            {"target_object": "Box", "params": {"a": 1}, "target_engine": "INVALID"},
            {"target_object": "Box", "params": {f"p{i}": i for i in range(33)}},
        ):
            with self.assertRaises(ValueError):
                server_async_api.build_geonodes_recook_payload(bad)

    def test_unity_godot_unreal_bridges_sync_all_params_preserve_wire_ids_auth_and_live_reload(self):
        socks = [
            SimpleNamespace(item_type="SOCKET", in_out="INPUT", socket_type="NodeSocketFloat",
                            name="HeightScale", identifier="Socket_2", default_value=1.0, min_value=0.1, max_value=10.0),
            SimpleNamespace(item_type="SOCKET", in_out="INPUT", socket_type="NodeSocketInt",
                            name="Segments", identifier="Input.Seg Count", default_value=6, min_value=3, max_value=64),
            SimpleNamespace(item_type="SOCKET", in_out="INPUT", socket_type="NodeSocketBool",
                            name="Hollow", identifier="Socket_4", default_value=True, min_value=None, max_value=None),
        ]
        ng = SimpleNamespace(name="PillarGN", interface=SimpleNamespace(items_tree=socks))
        mod = SimpleNamespace(
            name='GN "Main"',
            type="NODES",
            node_group=ng,
            properties=SimpleNamespace(inputs={
                "Socket_2": {"value": 4.25},
                "Input.Seg Count": {"value": 8},
                "Socket_4": {"value": True},
            }),
        )
        obj = SimpleNamespace(name="My Pillar (01)", type="MESH", modifiers={'GN "Main"': mod})

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td).resolve()
            planned = engine_asset_ops.planned_engine_bridge_files(obj.name, str(out_dir), "ALL", stream_glb=False)
            res = engine_asset_ops.write_engine_bridge_files(
                obj, mod, str(out_dir), "ALL", stream_glb=False,
                endpoint_url="http://127.0.0.1:8420/v1/geonodes-recook",
            )
            self.assertEqual([str(p) for p in planned], res["written_files"])

            # 1. Unity C#: all 3 params, exact unmangled wire object/modifier/socket IDs, Bearer auth, AssetDatabase live reload
            cs_txt = Path(res["files"]["unity_cs"]).read_text(encoding="utf-8")
            self.assertIn('ANGELO_OBJECT_NAME = "My Pillar (01)"', cs_txt)
            self.assertIn('ANGELO_MODIFIER_NAME = "GN \\"Main\\""', cs_txt)
            self.assertIn('"Socket_2"', cs_txt)
            self.assertIn('"Input.Seg Count"', cs_txt)
            self.assertIn('"Socket_4"', cs_txt)
            self.assertIn("ANGELO_LINK_TOKEN", cs_txt)
            self.assertIn("Authorization", cs_txt)
            self.assertIn("Bearer ", cs_txt)
            self.assertIn("Assets/AngeloLive/", cs_txt)
            self.assertIn("AssetDatabase.ImportAsset", cs_txt)
            self.assertIn("mf.sharedMesh = reloaded", cs_txt)

            # 2. Godot 4 GDScript: @tool, all 3 @export params, exact wire IDs, Bearer auth, GLTFDocument live reload
            gd_txt = Path(res["files"]["godot_gd"]).read_text(encoding="utf-8")
            self.assertIn("@tool", gd_txt)
            self.assertIn('ANGELO_OBJECT_NAME := "My Pillar (01)"', gd_txt)
            self.assertIn('"Socket_2": HeightScale', gd_txt)
            self.assertIn('"Input.Seg Count": Segments', gd_txt)
            self.assertIn('"Socket_4": Hollow', gd_txt)
            self.assertIn("ANGELO_LINK_TOKEN", gd_txt)
            self.assertIn("Authorization: Bearer ", gd_txt)
            self.assertIn("GLTFDocument.new()", gd_txt)
            self.assertIn("append_from_buffer", gd_txt)
            self.assertIn("generate_scene", gd_txt)

            # 3. Unreal manifest + real executable Python live controller
            ue_man = json.loads(Path(res["files"]["unreal_json"]).read_text(encoding="utf-8"))
            self.assertEqual(ue_man["object"], "My Pillar (01)")
            self.assertEqual(ue_man["modifier"], 'GN "Main"')
            self.assertEqual(ue_man["live_sync_script"], Path(res["files"]["unreal_py"]).name)

            ue_py_src = Path(res["files"]["unreal_py"]).read_text(encoding="utf-8")
            ns = {}
            exec(compile(ue_py_src, res["files"]["unreal_py"], "exec"), ns)
            url, payload, headers = ns["build_recook_request"](
                {"Segments": 12}, auth_token="secret-link-token",
            )
            self.assertEqual(url, "http://127.0.0.1:8420/v1/geonodes-recook")
            self.assertEqual(payload["target_object"], "My Pillar (01)")
            self.assertEqual(payload["modifier_name"], 'GN "Main"')
            self.assertEqual(payload["params"], {"Socket_2": 4.25, "Input.Seg Count": 12, "Socket_4": True})
            self.assertEqual(headers["Authorization"], "Bearer secret-link-token")

            # Verify Unreal fetch + AssetImportTask live reimport end-to-end with mocked HTTP & unreal module
            imported_tasks = []

            class _FakeTask:
                def __init__(self):
                    self.imported_object_paths = ["/Game/AngeloLive/My_Pillar__01"]

            fake_unreal = ModuleType("unreal")
            fake_unreal.AssetImportTask = _FakeTask
            fake_unreal.AssetToolsHelpers = SimpleNamespace(
                get_asset_tools=lambda: SimpleNamespace(import_asset_tasks=lambda tasks: imported_tasks.extend(tasks))
            )

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

                def read(self):
                    return FAKE_GLB

            staged_glb = out_dir / "reimported.glb"
            with (
                mock.patch.dict(sys.modules, {"unreal": fake_unreal}),
                mock.patch.object(urllib.request, "urlopen", return_value=_FakeResp()),
            ):
                sync_out = ns["push_angelo_params"](
                    {"HeightScale": 5.0}, out_glb_path=str(staged_glb), auth_token="tok",
                )
            self.assertEqual(staged_glb.read_bytes(), FAKE_GLB)
            self.assertEqual(len(imported_tasks), 1)
            self.assertEqual(imported_tasks[0].destination_path, "/Game/AngeloLive")
            self.assertTrue(imported_tasks[0].replace_existing)
            self.assertEqual(sync_out["imported_assets"], ["/Game/AngeloLive/My_Pillar__01"])

    def test_angelo_server_geonodes_recook_multi_param_json_and_raw_glb(self):
        class FakeRecookWorker:
            def __init__(self, worker_id, *_a, **_kw):
                self.worker_id = worker_id
                self.alive = True
                self.calls = []

            def start(self):
                return {"pid": 30000 + self.worker_id, "ops": ["scene_program"]}

            def needs_recycle(self):
                return not self.alive

            def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
                self.calls.append((op, dict(payload or {})))
                glb_p = Path(job_dir) / "scene_output.glb"
                glb_p.write_bytes(FAKE_GLB)
                return {
                    "ok": True,
                    "op": op,
                    "result": {
                        "job_dir": job_dir,
                        "exported_path": str(glb_p),
                        "scene_objects": [{"name": "EnginePillar", "type": "MESH", "vertices": 24}],
                    },
                }

            def close(self):
                self.alive = False

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=1, workspace_root=td_p / "jobs",
                worker_factory=FakeRecookWorker,
            )
            pool.start()
            httpd = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool, auth_token="recook-secret-token")
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            try:
                body = json.dumps({
                    "target_object": "EnginePillar",
                    "modifier_name": "GeometryNodes",
                    "params": {"Socket_2": 4.25, "Socket_3": 8, "Socket_4": True},
                }).encode("utf-8")

                # 1. Missing auth token -> 401
                req_unauth = urllib.request.Request(
                    f"{base}/v1/geonodes-recook", data=body, method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_unauth, timeout=5)
                self.assertEqual(ctx.exception.code, 401)

                # 2. JSON response includes glb_b64, glb_path, glb_bytes, params_updated
                req_json = urllib.request.Request(
                    f"{base}/v1/geonodes-recook", data=body, method="POST",
                    headers={"Content-Type": "application/json", "Authorization": "Bearer recook-secret-token"},
                )
                with urllib.request.urlopen(req_json, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read())
                self.assertTrue(data["ok"])
                self.assertEqual(data["params_updated"], ["Socket_2", "Socket_3", "Socket_4"])
                self.assertEqual(base64.b64decode(data["glb_b64"]), FAKE_GLB)
                self.assertTrue(Path(data["glb_path"]).is_file())

                # 3. Raw GLB binary response (response_format="glb")
                raw_body = json.dumps({
                    "target_object": "EnginePillar",
                    "params": {"Socket_2": 6.0, "Socket_3": 12},
                    "response_format": "glb",
                    "cleanup_job_dir": True,
                }).encode("utf-8")
                req_glb = urllib.request.Request(
                    f"{base}/v1/geonodes-recook", data=raw_body, method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "model/gltf-binary, application/json",
                        "Authorization": "Bearer recook-secret-token",
                    },
                )
                with urllib.request.urlopen(req_glb, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get("Content-Type"), "model/gltf-binary")
                    self.assertEqual(resp.read(), FAKE_GLB)
            finally:
                httpd.shutdown()
                httpd.server_close()
                pool.close()


class P105CodexSpecAndOpenCodePromptTests(unittest.TestCase):
    """P1-05 Codex dynamic tool schema canonical names + 5-pass wording, and OpenCode prompt_sources tracking."""

    def test_codex_spec_canonical_action_kinds_and_5pass_blockout(self):
        tools = {t["name"]: t for t in server_codex_spec.headless_dynamic_tools(include_view=True)}
        prog = tools["angelo_scene_program"]
        ops_schema = prog["inputSchema"]["properties"]["operations"]
        items_schema = ops_schema["items"]

        # Must be a structured operation schema (not bare {"type": "object"})
        self.assertIn("properties", items_schema)
        self.assertEqual(set(items_schema["required"]), {"kind", "parameters"})
        self.assertIn("kind", items_schema["properties"])
        self.assertIn("target", items_schema["properties"])
        self.assertIn("parameters", items_schema["properties"])

        # No fabricated action kinds anywhere in spec
        combined_text = json.dumps(prog) + "\n" + server_codex_spec.HEADLESS_SYSTEM_INSTRUCTIONS
        self.assertNotIn("set_transform", combined_text)
        self.assertNotIn("set_material", combined_text)

        # Canonical action kinds mentioned exist in action_schemas.ACTION_SCHEMAS
        for canonical in ("create_primitive", "create_object", "transform", "material_assign", "action_catalog_search"):
            self.assertIn(canonical, action_schemas.ACTION_SCHEMAS)
            self.assertIn(canonical, ops_schema["description"])

        # Multi-pass blockout wording (supports 5-pass preset plus COLOR and CEL passes)
        blk = tools["angelo_blockout_video"]
        self.assertIn("multi-pass", blk["description"])
        self.assertNotIn("4-pass", blk["description"])
        self.assertIn("VIDEO_GEN_5PASS", blk["inputSchema"]["properties"]["preset"]["enum"])
        self.assertIn("5-pass", server_codex_spec.HEADLESS_SYSTEM_INSTRUCTIONS)
        self.assertNotIn("4-pass", server_codex_spec.HEADLESS_SYSTEM_INSTRUCTIONS)
        self.assertEqual(
            blk["inputSchema"]["properties"]["passes"]["items"]["enum"],
            ["COLOR", "CLAY", "COLOR_ID", "CEL", "DEPTH", "CAMERA_NORMAL", "EDGE"],
        )

    def test_prompt_sources_tracks_opencode_cleanly(self):
        assembled = prompt_sources.assemble()
        opencode_entries = [(route, variant, text, tools) for route, variant, text, tools in assembled if route == "opencode"]
        self.assertEqual(len(opencode_entries), 1)
        _route, variant, text, tools = opencode_entries[0]
        self.assertEqual(variant, "acp")
        self.assertTrue(text.startswith(opencode_provider.OpenCodeProvider.model_text))
        self.assertIn("Blender 5.3", text)
        self.assertGreater(len(tools), 10)
        self.assertTrue(all(t["name"].startswith("angelo_") for t in tools))
        self.assertTrue(all(t.get("_meta", {}).get("antigravity/alwaysLoad") is True for t in tools))
        # Must also track all four local ACP coding harnesses cleanly.
        for mode in acp_harness_specs.HARNESS_MODES:
            entries = [(r, v, t, tls) for r, v, t, tls in assembled if r == mode]
            self.assertEqual(len(entries), 1, mode)
            _r, variant, text, tools = entries[0]
            self.assertEqual(variant, "acp", mode)
            self.assertTrue(text.startswith(acp_harness_provider.PROVIDER_CLASSES[mode].model_text), mode)
            self.assertIn("Blender 5.3", text, mode)
            self.assertGreater(len(tools), 10, mode)
            self.assertTrue(all(t["name"].startswith("angelo_") for t in tools), mode)
            self.assertTrue(all(t.get("_meta", {}).get("antigravity/alwaysLoad") is True for t in tools), mode)
        # Must not break prompt_audit.audit_sources
        self.assertEqual(prompt_audit.audit_sources(prompt_audit.load_registry()), [])


if __name__ == "__main__":
    unittest.main()
