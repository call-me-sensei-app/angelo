# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 Two-Way Coupled Airflow, Tailor Craft & Multi-Pass Adaptive IPC."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
ADDON_PARENT = REPO / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from v410_host_airflow import TestTrack1CoupledAirflowNativeAndRecipes  # noqa: F401
from v410_host_tailor import TestTrack2TailorCraftAndFoldAngleFix, TestTrack3MultiPassAdaptiveIpcRefinement  # noqa: F401
from v410_host_pipeline import TestAuditFixRegressionsAndSimPipelineIR  # noqa: F401
from v410_host_refinement import TestRefinementRegressions  # noqa: F401
from v410_host_rollback import TestRollbackRegressions  # noqa: F401
from v410_host_pointcache import TestPointCacheRegressions  # noqa: F401
from v410_host_fixture import _ensure_fake_card_view


class TestNoNumpyAndModuleBudget(unittest.TestCase):
    def test_no_numpy_ok_modules_import_without_bpy_or_numpy(self):
        # Verify pure-Python contract modules declare NO_NUMPY_OK and import cleanly.
        mods = (
            "angelo_agent.studios.airflow.spec",
            "angelo_agent.studios.airflow.recipe",
            "angelo_agent.studios.airflow.card_section",
            "angelo_agent.studios.tailor.spec",
            "angelo_agent.studios.tailor.card_section",
            "angelo_agent.studios.tailor.catalog_aliases",
            "angelo_agent.studios.ipc_refine.spec",
            "angelo_agent.studios.sim_pipeline.spec",
            "angelo_agent.studios.sim_pipeline.ir",
            "angelo_agent.studios.sim_pipeline.scene_sync",
            "angelo_agent.v27_physics_spec",
            "angelo_agent.deformable_solver_spec",
            "angelo_agent.garment_procedural_spec",
            "angelo_agent.garment_pattern_graph_spec",
        )
        for mname in mods:
            mod = importlib.import_module(mname)
            self.assertIsNotNone(mod)
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertNotIn("\nimport bpy", src)
            self.assertNotIn("\nimport numpy", src)

    def test_new_and_touched_modules_under_500_lines(self):
        paths = [
            ADDON_PARENT / "angelo_agent" / "deformable_solver_ops.py",
            ADDON_PARENT / "angelo_agent" / "deformable_solver_spec.py",
            ADDON_PARENT / "angelo_agent" / "v27_physics_spec.py",
            ADDON_PARENT / "angelo_agent" / "garment_procedural_spec.py",
            ADDON_PARENT / "angelo_agent" / "garment_procedural_ops.py",
            ADDON_PARENT / "angelo_agent" / "garment_pattern_graph_spec.py",
            ADDON_PARENT / "angelo_agent" / "garment_pattern_graph_ops.py",
            ADDON_PARENT / "angelo_agent" / "garment_pattern_placement.py",
            ADDON_PARENT / "angelo_agent" / "garment_pattern_graph_mesh.py",
            ADDON_PARENT / "angelo_agent" / "garment_tailor_seam_modal.py",
            ADDON_PARENT / "angelo_agent" / "garment_studio_card.py",
            ADDON_PARENT / "angelo_agent" / "garment_studio_ui.py",
            ADDON_PARENT / "angelo_agent" / "v27_physics_card.py",
            ADDON_PARENT / "angelo_agent" / "v27_physics_ui.py",
            ADDON_PARENT / "angelo_agent" / "v300_commit_hooks.py",
            ADDON_PARENT / "angelo_agent" / "v300_airflow_commit_hooks.py",
            ADDON_PARENT / "angelo_agent" / "program_commit.py",
            ADDON_PARENT / "angelo_agent" / "studios" / "hair_dynamics" / "ops.py",
            ADDON_PARENT / "angelo_agent" / "agent_discovery_guides.py",
            ADDON_PARENT / "angelo_agent" / "agent_discovery_guides_v410.py",
            ADDON_PARENT / "angelo_agent" / "agent_catalog_data_v410.py",
            ADDON_PARENT / "angelo_agent" / "feature_guide_v410_more.py",
        ]
        addon = ADDON_PARENT / "angelo_agent"
        for pattern in ("ipc_cloth_*.py", "ipc_hair_*.py", "ipc_pointcache.py", "ipc_garment.py", "ipc_geometry.py",
                        "ipc_physics_ops.py", "deformable_pc2.py", "deformable_solver_helpers.py", "deformable_solver_ui_ops.py"):
            paths.extend(addon.glob(pattern))
        for pattern in ("v410_host_*.py", "v410_live_*.py", "test_*_v410_tailor_airflow_ipc.py"):
            paths.extend(Path(__file__).parent.glob(pattern))
        for sub in ("airflow", "tailor", "ipc_refine", "sim_pipeline"):
            paths.extend((ADDON_PARENT / "angelo_agent" / "studios" / sub).glob("*.py"))
        for p in paths:
            n_lines = len(p.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, 500, f"{p.name} has {n_lines} lines (> 500 cap)")


class TestDiscoverySchemasReadOnlyAndZeroCollapsedCardDelta(unittest.TestCase):
    def test_schemas_readonly_and_discovery_wiring(self):
        from angelo_agent import (
            action_catalog,
            agent_catalog_examples,
            agent_discovery_guides,
            system_readiness,
        )
        # Validate every new operation schema cleanly.
        samples = [
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "INSPECT_RECIPE", "airflow": {"preset": "HAIR_DRYER"}}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "DOMAIN_PREVIEW", "airflow": {"preset": "WIND_TUNNEL"}}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "INSPECT_FLOW"}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "CONFIGURE", "airflow": {"preset": "HAIR_DRYER"}}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "SIMULATE", "frames": 4}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "BAKE_FLOW_VIEW", "airflow": {"flow_view_mode": "STREAMLINES", "verify_recipe_digest": True}}},
            {"kind": "garment_pattern_graph", "target": "scn:Scene", "parameters": {"operation": "SUGGEST_SEAMS", "garment_object": "obj:Garment"}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "FINISHED_VIEW_BUILD", "fv_smoothness": 1, "fv_thickness_mm": 2.0}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "FINISHED_VIEW_INSPECT"}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "TOPSTITCH_ADD", "topstitch_shorten": 0.05}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "TRIM_TACK_ADD", "tack_kind": "BUTTON", "tack_mass_grams": 5.0}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "START_FROM_FRAME"}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "BACK_TO_FIRST_START"}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "CHECK_FIT_SLIDE", "colliders": ["obj:Body"]}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "HOLD_WAIST", "colliders": ["obj:Body"]}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "REFINE_SHELLS", "refine_max_increase": 2.0}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "RESTORE_COARSE_MESH"}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "SIMULATE_TIMELINE", "solver_mode": "IPC_EXACT", "refine_passes": 2, "airflow": {"preset": "GENTLE_BREEZE"}}},
            {"kind": "hair_dynamics_sim", "target": "scn:Scene", "parameters": {"operation": "BAKE_COSSERAT", "groom_object": "obj:Hair", "airflow": {"preset": "HAIR_DRYER"}}},
        ]
        for op in samples:
            val = action_catalog.validate_operation(op)
            self.assertEqual(val["kind"], op["kind"])

        # Read-only allow-list check (including all new Tailor & Simulation Pipeline IR read-only ops).
        ro_ops = [
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "INSPECT_RECIPE"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "DOMAIN_PREVIEW"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "INSPECT_FLOW"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "INSPECT_PIPELINE"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "VALIDATE_PIPELINE"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "PLAN_SIMULATION"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "INSPECT_RESULT"}},
            {"kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "COMPARE_RESULTS"}},
            {"kind": "garment_pattern_graph", "target": None, "parameters": {"operation": "SUGGEST_SEAMS", "garment_object": "obj:Garment"}},
            {"kind": "garment_pattern_graph", "target": None, "parameters": {"operation": "TAILOR_INSPECT", "garment_object": "obj:Garment"}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "FINISHED_VIEW_INSPECT"}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "TAILOR_INSPECT"}},
            {"kind": "deformable_physics_sim", "target": "obj:Garment", "parameters": {"operation": "CHECK_FIT_SLIDE"}},
        ]
        for ro in ro_ops:
            self.assertTrue(agent_catalog_examples.is_read_only_program({"operations": [ro]}), f"Expected read-only: {ro}")

        # New mutating operations schema validation.
        mut_samples = [
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "CLEAR_FLOW_VIEW"}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"solve_ipc": {"frames": 20}}}}},
            {"kind": "multiphysics_coupled_sim", "target": "scn:Scene", "parameters": {"operation": "RESTORE_RESULT", "result_id": "solve_1"}},
            {"kind": "garment_pattern_graph", "target": "scn:Scene", "parameters": {"operation": "APPLY_SEAM", "garment_object": "obj:Garment", "seam_pairs": [[0, 1]]}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "SEAM_ALLOWANCE_SET", "allowance_mode": "FRENCH", "allowance_width_mm": 12.0}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "TOPSTITCH_REMOVE", "topstitch_id": "topstitch_1"}},
            {"kind": "garment_procedural_shell", "target": "obj:Garment", "parameters": {"operation": "TRIM_TACK_REMOVE", "tack_id": "tack_1"}},
        ]
        for op in mut_samples:
            val = action_catalog.validate_operation(op)
            self.assertEqual(val["kind"], op["kind"])
            self.assertFalse(agent_catalog_examples.is_read_only_program({"operations": [op]}))

        # Query-Example Invariant: read-only queries MUST produce read-only, schema-valid examples!
        ro_queries = [
            ("multiphysics_coupled_sim", "inspect pipeline"),
            ("multiphysics_coupled_sim", "validate pipeline"),
            ("multiphysics_coupled_sim", "plan simulation"),
            ("multiphysics_coupled_sim", "inspect result"),
            ("multiphysics_coupled_sim", "compare results"),
            ("multiphysics_coupled_sim", "domain preview"),
            ("multiphysics_coupled_sim", "inspect recipe"),
            ("multiphysics_coupled_sim", "inspect flow"),
            ("garment_pattern_graph", "suggest seams"),
            ("garment_pattern_graph", "tailor inspect"),
            ("garment_procedural_shell", "inspect finished view"),
            ("garment_procedural_shell", "tailor inspect"),
            ("deformable_physics_sim", "check fit slide"),
            ("deformable_physics_sim", "inspect ipc"),
        ]
        for kind_q, q_str in ro_queries:
            ex = agent_catalog_examples.minimal_example_for_action(kind_q, query=q_str)
            action_catalog.validate_operation(ex)
            self.assertTrue(agent_catalog_examples.is_read_only_operation(ex), f"Query {q_str!r} on {kind_q} gave mutating example: {ex}")

        # MCP resource + guide aliases + SYSTEM_READINESS exposure.
        for topic in ("tailor-airflow-ipc", "tailor", "seam-picker", "sim-pipeline", "sim-nodes"):
            self.assertEqual(agent_discovery_guides._TOPIC_TO_URI.get(topic), "angelo://guides/tailor-airflow-ipc")
        res_md = agent_discovery_guides.read_resource("angelo://guides/tailor-airflow-ipc")
        self.assertIn("Two-Way Coupled Airflow", res_md["contents"][0]["text"])
        self.assertIn("AngeloSimNodeTree", res_md["contents"][0]["text"])
        sr = system_readiness.components_readiness()
        self.assertIn("coupled_airflow_native", sr["optional_backends"])
        cap = system_readiness.compact_capabilities_summary()
        self.assertIn("coupled_airflow_ready", cap)

    def test_zero_collapsed_card_height_regression_ltr_and_rtl(self):
        from unittest.mock import patch
        from angelo_agent import garment_studio_card as gsc, ui_text, v27_physics_card as vpc

        class _GSource:
            def snapshot(self):
                return gsc.Snapshot(body_name="Body", garment_name="Skirt", tri_count=200)
            def apply(self, *_a, **_kw):
                return (True, "done", "OK", "")

        class _VSource:
            def snapshot(self):
                return vpc.Snapshot(mesh_name="Cloth", selected_count=1, has_physics_mod=True)
            def apply(self, *_a, **_kw):
                return (True, "done", "OK", "")

        view = _ensure_fake_card_view()
        for rtl in (False, True):
            with patch.object(ui_text, "is_rtl", return_value=rtl):
                gc = gsc.GarmentStudioCard(_GSource())
                # Collapsed (patterns_open=False, trim_open=False): Tailor section must contribute 0.0 px.
                with patch("angelo_agent.studios.tailor.card_section.build_tailor_craft_controls") as m_tailor, \
                     patch("angelo_agent.studios.tailor.card_section.build_finished_view_controls") as m_fv:
                    gb_closed = gc._build(view, 1.0, 1280, None, gc.source.snapshot(), folded=False)
                    self.assertEqual(m_tailor.call_count, 0)
                    self.assertEqual(m_fv.call_count, 0)
                gb_closed_real = gc._build(view, 1.0, 1280, None, gc.source.snapshot(), folded=False)
                self.assertAlmostEqual(gb_closed_real.height(), gb_closed.height(), places=6)
                # Expanding Patterns reveals Tailor Craft & Multi-Pass IPC controls.
                gc.patterns_open = True
                gb_open = gc._build(view, 1.0, 1280, None, gc.source.snapshot(), folded=False)
                self.assertGreater(gb_open.height(), gb_closed_real.height())

                vc = vpc.V27PhysicsCard(_VSource())
                # Collapsed (ipc_open=False): Airflow section must contribute exactly 0.0 px.
                with patch("angelo_agent.studios.airflow.card_section.build_airflow_controls") as m_air:
                    vb_closed = vc._build(view, 1.0, 1280, None, vc.source.snapshot(), folded=False)
                    self.assertEqual(m_air.call_count, 0)
                vb_closed_real = vc._build(view, 1.0, 1280, None, vc.source.snapshot(), folded=False)
                self.assertAlmostEqual(vb_closed_real.height(), vb_closed.height(), places=6)
                vc.ipc_open = True
                vc.enable_airflow = True
                vb_open = vc._build(view, 1.0, 1280, None, vc.source.snapshot(), folded=False)
                self.assertGreater(vb_open.height(), vb_closed_real.height())



class TestCacheTransactions(unittest.TestCase):
    """Failure injection for R15, independent of Blender's disk and GPU backends."""

    def setUp(self):
        from angelo_agent.studios.sim_pipeline import ptcache_mem_backup as memory
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(memory, "mem_backup_root", return_value=self.root))
        self.enterContext(patch.object(memory, "_saved", return_value=True))
        self.enterContext(patch("angelo_agent.deformable_solver_helpers.safe_pc2_filepath",
                                return_value=self.root / "default.pc2"))

    def test_unbaked_toggle_unlinks_import_before_partial_readback(self):
        from angelo_agent.studios.sim_pipeline import ptcache_mem_backup as memory
        frames = {f"Fabric_{i:06d}_00.bphys": bytes([i]) for i in range(1, 6)}

        class UnbakedCache:
            use_disk_cache = use_external = is_baked = False
            name, index, filepath = "Fabric", 0, ""
            frame_start, frame_end, info = 1, 5, "5 frames in memory"

            def __setattr__(self, key, value):
                if key == "use_disk_cache":
                    for name, data in frames.items():
                        if value:
                            (Path(self.filepath) / name).write_bytes(data)
                        elif not self.is_baked:
                            (Path(self.filepath) / name).unlink()
                            self.info = "4 frames in memory"
                object.__setattr__(self, key, value)

        pc = UnbakedCache()
        with self.assertRaisesRegex(RuntimeError, "4/5") as raised:
            memory.snapshot_mem_cache(pc)
        recovery = Path(str(raised.exception).split("preserved at ")[-1])
        self.assertEqual({p.name: p.read_bytes() for p in recovery.iterdir()}, frames)
        self.assertFalse(pc.use_external or pc.use_disk_cache or pc.is_baked)
        memory._discard(recovery)

    def _object(self):
        class Object(dict):
            name, type = "Fabric", "MESH"
        pc = SimpleNamespace(name="Fabric", index=0, filepath=str(self.root), use_external=True,
                             use_disk_cache=True, is_baked=True, frame_start=1, frame_end=5)
        mod = SimpleNamespace(name="Drape", type="CLOTH", point_cache=pc, persistent_uid=42)
        obj = Object()
        obj.modifiers = [mod]
        return obj, mod, pc

    def test_restore_validates_inventory_and_document_before_switch(self):
        from angelo_agent import ipc_pointcache as ipc
        memory = ipc.memory
        obj, mod, pc = self._object()
        frames = {f"Left_{i:06d}_00.bphys": bytes([i]) for i in range(1, 6)}
        path = Path(memory.save_mem_backup_dir(frames))
        self.addCleanup(memory._discard, path)
        rec = dict(memory.cache_state(pc), role="CLOTH", modifier=mod.name, modifier_uid=42,
                   cache_slot_index=0, attached_name=pc.name, attached_filepath=pc.filepath,
                   name="Left", filepath="", use_external=False, use_disk_cache=False,
                   mem_backup_dir=str(path), mem_manifest=sorted(frames), mem_expected_frames=5,
                   mem_name="Left", mem_index=0, had_mem_frames=True)
        obj[ipc._PREV_CACHE_PROP] = json.dumps(rec)

        class Slots(list):
            @property
            def active_index(self):
                return 1

            @active_index.setter
            def active_index(self, value):
                raise AssertionError("active_index changed during preflight")

        other = SimpleNamespace(use_external=False, is_baked=False)
        other.point_caches = Slots([pc, other])
        mod.point_cache = other
        lost = path / sorted(frames)[1]
        for payload in (None, b"corrupt", b""):
            if payload is None:
                lost.unlink()
            else:
                lost.write_bytes(payload)
            with self.assertRaises(FileNotFoundError):
                ipc.restore_previous_ipc_cache(obj)
        lost.write_bytes(frames[lost.name])
        with patch.object(memory, "_saved", return_value=False), self.assertRaises(RuntimeError):
            ipc.restore_previous_ipc_cache(obj)
        self.assertEqual(memory.validate_mem_backup_dir(path)[1], 5)
        self.assertTrue(pc.use_external)

    def test_slot_history_mismatch_and_legacy_refuse_before_mutation(self):
        from angelo_agent import ipc_pointcache as ipc
        obj, mod, pc = self._object()
        initial = ipc.memory.cache_state(pc)
        legacy = dict(initial, modifier=mod.name, role="CLOTH", name="Right", use_external=False)
        obj[ipc._PREV_CACHE_PROP] = json.dumps(legacy)
        for op in (ipc.restore_previous_ipc_cache, ipc.free_ipc_modifier_cache):
            with self.assertRaises(ValueError):
                op(obj)
        obj[ipc._PREV_CACHE_PROP] = json.dumps(dict(legacy, attached_filepath=pc.filepath, cache_slot_index=0,
                                                    attached_name="Right", attached_index=0))
        with self.assertRaises(ValueError):
            ipc.free_ipc_modifier_cache(obj)
        with self.assertRaises(ValueError):
            ipc._attachment_record(obj, mod, "future", "unused", 1, 5)
        self.assertEqual(initial, ipc.memory.cache_state(pc))

    def test_snapshot_enumeration_is_mandatory_and_rollback_writes_are_atomic(self):
        from angelo_agent.studios.sim_pipeline import executor_rollback as rollback
        obj, _, _ = self._object()
        frame = self.root / "Fabric_000001_00.bphys"
        default = self.root / "default.pc2"
        frame.write_bytes(b"before")
        default.write_bytes(b"old PC2")
        for target, method in ((os, "listdir"), (Path, "stat")):
            with patch.object(target, method, side_effect=PermissionError("unreadable")), \
                    self.assertRaises(PermissionError):
                rollback._snapshot_cache_modifiers(obj)
            self.assertEqual(frame.read_bytes(), b"before")
        snap = rollback._snapshot_cache_modifiers(obj)
        rec = snap["phys_mods"]["Drape"]
        rollback._restore_frames(dict(rec, enumerated_dirs={}, existing_bphys=set(), bphys={}), None)
        self.assertEqual(frame.read_bytes(), b"before")
        frame.write_bytes(b"current")
        default.write_bytes(b"current PC2")

        def fail_copy(src, dst):
            dst.write(src.read(1))
            raise OSError(28, "ENOSPC")

        with patch("shutil.copyfileobj", side_effect=fail_copy), self.assertRaises(RuntimeError) as raised:
            rollback._restore_cache_modifiers(obj, snap)
        for dest, source, current, old in (
            (frame, rec["bphys"][str(frame)][1], b"current", b"before"),
            (default, snap["pre_default_pc2"][2], b"current PC2", b"old PC2"),
        ):
            self.assertEqual(dest.read_bytes(), current)
            self.assertEqual(source.read_bytes(), old)
            self.assertIn(str(source), str(raised.exception))
        self.assertFalse(list(self.root.glob(".rb-*")))
        rollback._restore_cache_modifiers(obj, snap)
        self.assertEqual(frame.read_bytes(), b"before")
        self.assertEqual(default.read_bytes(), b"old PC2")

    def test_pc2_name_is_never_ownership(self):
        from angelo_agent import deformable_pc2
        from angelo_agent.studios.sim_pipeline import executor, executor_rollback as rollback
        for kind in ("CLOTH", "BEVEL", "MESH_CACHE"):
            obj, mod, _ = self._object()
            mod.name, mod.type = "Angelo_SimCache", kind
            mod.cache_format, mod.filepath = "PC2", str(self.root / "foreign.pc2")
            files = rollback._snapshot_cache_modifiers(obj)
            with self.assertRaises(ValueError):
                deformable_pc2.bake_pc2(obj, self.root / "out.pc2", [], 1, self.fail)
            executor._strip_intermediate_sim_mods(obj, {"cache_mods": files})
            rollback._restore_cache_modifiers(obj, files)
            self.assertEqual(obj.modifiers, [mod])
            self.assertFalse((self.root / "out.pc2").exists())

    def test_foreign_pc2_replacement_cannot_impersonate_original(self):
        from angelo_agent import deformable_pc2 as pc2
        from angelo_agent.studios.sim_pipeline import executor_rollback as rollback
        obj, mod, _ = self._object()
        mod.name, mod.type, mod.cache_format = "Angelo_SimCache", "MESH_CACHE", "PC2"
        mod.filepath = str(self.root / "original.pc2")
        obj[pc2._OWNER] = pc2._owner(mod)
        snap = rollback._snapshot_cache_modifiers(obj)
        replacement = SimpleNamespace(**vars(mod))
        replacement.persistent_uid += 1
        replacement.filepath = str(self.root / "artist.pc2")
        obj.modifiers[:] = [replacement]
        with self.assertRaisesRegex(RuntimeError, "replaced"):
            rollback._restore_cache_modifiers(obj, snap)
        self.assertEqual(obj.modifiers, [replacement])
        self.assertEqual(replacement.filepath, str(self.root / "artist.pc2"))

    def test_failed_publication_rollback_preserves_small_backup_and_continues_grooms(self):
        from angelo_agent.studios.airflow import cache
        from angelo_agent.studios.sim_pipeline import executor
        dest, stage = self.root / "flow.agaf", self.root / "incoming"
        dest.write_bytes(cache.MAGIC + b"before")
        stage.write_bytes(cache.MAGIC + b"after")
        existed, token = cache.atomic_publish_staged_file(stage, dest)
        self.assertEqual(token.parent, dest.parent)
        with patch.object(os, "replace", side_effect=OSError(28, "disk full")), \
                patch.object(executor, "restore_hair_snapshot", side_effect=[ValueError("groom"), None]) as restore, \
                self.assertRaises(RuntimeError) as raised:
            executor._rollback_transaction(
                ValueError("quality gate"), scene={}, prev_scene_air={}, deferred_air=[], abort_deferred_fn=list.clear,
                published_air_rb=[(dest, existed, token)], hair_mutated=True, hair_snaps=["first", "second"],
            )
        self.assertEqual([c.args for c in restore.call_args_list], [("second",), ("first",)])
        for text in ("quality gate", "published_air", "groom", str(token)):
            self.assertIn(text, str(raised.exception))
        self.assertEqual(token.read_bytes(), cache.MAGIC + b"before")
        self.assertEqual(dest.read_bytes(), cache.MAGIC + b"after")
        cache.restore_previous_file(dest, token)
        self.assertEqual(dest.read_bytes(), cache.MAGIC + b"before")
        stage.write_bytes(cache.MAGIC + b"committed")
        _, token = cache.atomic_publish_staged_file(stage, dest)
        cache.cleanup_rollback_token(token)
        self.assertFalse(token.exists())

    def test_staged_airflow_cannot_consume_a_live_destination(self):
        from angelo_agent.studios.airflow import cache
        from angelo_agent.studios.sim_pipeline import executor
        dest = self.root / "existing.agaf"
        dest.write_bytes(cache.MAGIC + b"original")
        receipts = [({"tmp_path": dest, "path": dest}, None)]
        with self.assertRaises(RuntimeError):
            executor._publish_deferred_air(receipts, [])
        with self.assertRaises(RuntimeError):
            executor._abort_deferred_air_commits(receipts)
        self.assertEqual(dest.read_bytes(), cache.MAGIC + b"original")

    def test_unverified_external_directory_is_never_cleaned(self):
        from angelo_agent.studios.sim_pipeline import executor_rollback as rollback
        obj, mod, pc = self._object()
        snap = rollback._snapshot_cache_modifiers(obj)
        other = self.root / "artist"
        other.mkdir()
        frame = other / "Fabric_000001_00.bphys"
        frame.write_bytes(b"unrelated")
        pc.filepath = str(other)
        rollback._restore_cache_modifiers(obj, snap)
        self.assertEqual(frame.read_bytes(), b"unrelated")
        self.assertEqual(pc.filepath, str(self.root))
        self.assertEqual(obj.modifiers, [mod])

    def test_snapshot_failure_restores_scene_and_skips_projection(self):
        from angelo_agent.studios.sim_pipeline import executor, executor_rollback as rollback, ops
        scene = {rollback.AIRFLOW_RECIPE_PROP: "old recipe", rollback.PIPELINE_PROP: "old pipeline"}
        before = scene.copy()
        ir = {"nodes": [{"type": "COUPLED_IPC_SOLVE", "id": "s"}]}
        obj = SimpleNamespace(name="garment")

        def fail(_):
            scene.update(dict.fromkeys(rollback.SCENE_AIR_CACHE_KEYS, "changed"))
            raise OSError("snapshot failed")

        for garments, hairs in (([obj], []), ([], [obj])):
            with patch.object(executor, "read_scene_pipeline_ir", return_value=ir), \
                    patch.object(executor, "validate_pipeline_ir", return_value={"valid": True}), \
                    patch.object(executor, "collect_connected_inputs", return_value=(garments, [], hairs, {"id": "a"})), \
                    patch.object(executor, "snapshot_garment_state", side_effect=fail), \
                    patch.object(executor, "snapshot_hair_state", side_effect=fail), \
                    patch.object(ops, "sync_ir_airflow_to_scene") as sync, self.assertRaises(OSError):
                executor.execute_pipeline_graph(scene)
            sync.assert_not_called()
            self.assertEqual(scene, before)


if __name__ == "__main__":
    unittest.main()
