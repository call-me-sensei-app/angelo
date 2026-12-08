# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native XXH3-128 fingerprinting, scene-scoped depsgraph tagging, and zero-copy single-poll commit."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import native_fingerprint, program_sync_commit, recovery_evidence
from angelo_agent.program_jobs import PreviewStore, ProgramError, ProgramJob, WriterLease
from angelo_agent.program_stage_bundle import ProgramStageBundleMixin
from angelo_agent.program_verification import ProgramVerificationMixin
from angelo_agent.scene_read_values import BudgetExceeded, SceneQueryError
from test_native_program_fusion import CHECK, FusedBackend
from test_native_program_jobs import HANDLE, program


class _FakeWork:
    def __init__(self):
        self.items = 0
        self.packed = 0

    def take(self, *, items=0, elements=0, packed=0):
        self.items += items
        self.packed += packed


class NativeFingerprintBridgeTests(unittest.TestCase):
    def test_stage_validation_forwards_owned_and_created_session_uids(self):
        scene = SimpleNamespace(session_uid=7)
        staged = SimpleNamespace(session_uid=11)
        created = SimpleNamespace(session_uid=13)
        stage = SimpleNamespace(scene=scene, owned_ids=[scene, staged], originals={}, objects={},
                                binding={"writes": ()}, context=SimpleNamespace(created_ids=[created]))
        native = SimpleNamespace(check_stage_isolation=Mock(return_value=(0, 0)))
        admitted = {37}
        with patch.object(native_fingerprint, "bridge", return_value=native), \
             patch("angelo_agent.stage_routes.admitted_uids", return_value=admitted), \
             patch("angelo_agent.program_fields.layer_parent_swaps"), \
             patch.object(program_sync_commit, "stage_dependency_links") as fallback:
            ProgramVerificationMixin().check_stage(stage)
        args = native.check_stage_isolation.call_args.args
        self.assertIs(args[0], scene)
        self.assertEqual(args[1], {7, 11, 13})
        self.assertIs(args[4], admitted)
        self.assertEqual(args[-1], (scene, staged, created))
        fallback.assert_not_called()

        native.check_stage_isolation.return_value = None
        with patch.object(native_fingerprint, "bridge", return_value=native), \
             patch("angelo_agent.stage_routes.admitted_uids", return_value=admitted), \
             patch("angelo_agent.program_fields.layer_parent_swaps"), \
             patch("angelo_agent.program_verification._check_stage_python") as fallback:
            ProgramVerificationMixin().check_stage(stage)
        self.assertIs(fallback.call_args.args[-1], admitted)

    def test_python_inventory_audits_owners_and_stops_at_admitted_edges(self):
        class ID(dict):
            def __init__(self, uid, **store):
                super().__init__(store)
                self.session_uid = uid

        class Object(ID):
            pass

        outside = Object(8)
        receivers = ID(7, unreachable=outside)
        detached = ID(3)
        scene = ID(1, link=receivers)
        scene.objects = []
        stage = SimpleNamespace(scene=scene, owned_ids=[scene, detached])
        bpy = SimpleNamespace(types=SimpleNamespace(Object=Object, ID=ID))
        with patch("angelo_agent.program_dependencies._bpy", return_value=bpy), \
             patch("angelo_agent.stage_routes.owned_embedded_uids", return_value=set()):
            program_sync_commit._python_stage_inventory(stage, {1, 3}, set(), {7})
            detached["link"] = ID(9)
            with self.assertRaisesRegex(ProgramError, "aliases original data"):
                program_sync_commit._python_stage_inventory(stage, {1, 3}, set(), {7})

    def test_python_stage_storage_refuses_item_and_depth_overflow(self):
        class StoredID(dict):
            session_uid = 1

        fake_bpy = SimpleNamespace(types=SimpleNamespace(ID=StoredID))
        nested = 0
        for _ in range(20):
            nested = {"child": nested}
        for budget, value in ((8, list(range(10))), (100, nested)):
            with self.subTest(budget=budget), \
                 patch("angelo_agent.program_dependencies._bpy", return_value=fake_bpy), \
                 patch.object(program_sync_commit, "MAX_FINGERPRINT_ITEMS", budget):
                links = program_sync_commit._python_stored_links()
                with self.assertRaises(ProgramError) as caught:
                    links(StoredID(saved=value))
                self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")

    def test_absent_bridge_falls_back_cleanly(self):
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace()}):
            self.assertIsNone(native_fingerprint.bridge())
            self.assertIs(native_fingerprint.collection_memberships(SimpleNamespace(), {1}, 100),
                          native_fingerprint.FALLBACK)
            self.assertIsNone(native_fingerprint.transform_digest(object()))
            self.assertIsNone(native_fingerprint.mesh_capture(object(), _FakeWork(), {"fingerprint_bytes": 0}))
            self.assertIsNone(native_fingerprint.materials_digest(
                SimpleNamespace(material_slots=[]), _FakeWork(), lambda *_a: None, 64))

    def test_collection_memberships_delegates_only_for_real_blend_data(self):
        BlendData = type("BlendData", (), {})
        real_bpy = SimpleNamespace(data=BlendData())
        mock_bpy = SimpleNamespace(data=SimpleNamespace(collections=[], scenes=[]))
        native_mod = SimpleNamespace(collection_memberships=Mock(return_value={42: ["col"]}))
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_fingerprint=native_mod)}):
            self.assertIs(native_fingerprint.collection_memberships(mock_bpy, {42}, 100),
                          native_fingerprint.FALLBACK)
            self.assertEqual(native_fingerprint.collection_memberships(real_bpy, {42}, 100), {42: ["col"]})
            native_mod.collection_memberships.assert_called_once_with({42}, 100, -1.0)
            # None from C++ means max_links exceeded (NOT fallback).
            native_mod.collection_memberships.return_value = None
            self.assertIsNone(native_fingerprint.collection_memberships(real_bpy, {42}, 1))

    def test_transform_digest_and_non_finite_error(self):
        native_mod = SimpleNamespace(transform_digest=Mock(return_value="a" * 32))
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_fingerprint=native_mod)}):
            self.assertEqual(native_fingerprint.transform_digest(object()), "xxh3:" + "a" * 32)
            native_mod.transform_digest.side_effect = ValueError("non_finite")
            with self.assertRaises(SceneQueryError):
                native_fingerprint.transform_digest(object())
            native_mod.transform_digest.side_effect = TypeError("not an Object")
            self.assertIsNone(native_fingerprint.transform_digest(object()))

    def test_mesh_capture_charges_packed_bytes_and_handles_fallback(self):
        work = _FakeWork()
        counters = {"fingerprint_bytes": 0}
        native_mod = SimpleNamespace(mesh_digest=Mock(return_value=("b" * 32, 4096, 100, 200, 100, 400, 2)))
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_fingerprint=native_mod)}):
            result = native_fingerprint.mesh_capture(object(), work, counters)
            self.assertEqual(result["geometry_revision"], "xxh3:" + "b" * 32)
            self.assertEqual((result["vertices"], result["faces"], result["shape_key_count"]), (100, 100, 2))
            self.assertEqual(result["revision_limitations"], [])
            self.assertEqual((work.packed, counters["fingerprint_bytes"]), (4096, 4096))
            # None means unsupported attribute type (e.g. STRING): fall back to Python.
            native_mod.mesh_digest.return_value = None
            self.assertIsNone(native_fingerprint.mesh_capture(object(), work, counters))
            # Non-finite float raises SceneQueryError.
            native_mod.mesh_digest.side_effect = ValueError("non_finite")
            with self.assertRaises(SceneQueryError):
                native_fingerprint.mesh_capture(object(), work, counters)

    def test_materials_digest_tracks_invalidation_uids_and_budget(self):
        mat1 = SimpleNamespace(session_uid=101, name="Steel")
        obj = SimpleNamespace(material_slots=[SimpleNamespace(link="DATA", material=mat1),
                                              SimpleNamespace(link="OBJECT", material=None)])
        work = _FakeWork()
        registered = []
        native_mod = SimpleNamespace(material_nodes_digest=Mock(return_value=("c" * 32, 12, 202)))
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_fingerprint=native_mod)}):
            rows, uids = native_fingerprint.materials_digest(
                obj, work, lambda value, kind: registered.append((value, kind)) or {"id": f"dat:{kind}:{value.session_uid}"}, 64)
            self.assertEqual(uids, [101, 202])
            self.assertEqual(work.items, 14)
            self.assertEqual(len(registered), 1)
            self.assertEqual(rows[0][3], "xxh3:" + "c" * 32)
            self.assertIsNone(rows[1][2])
            # None falls back to Python MetadataReader.
            native_mod.material_nodes_digest.return_value = None
            self.assertIsNone(native_fingerprint.materials_digest(obj, work, lambda *_: None, 64))
            # OverflowError / TimeoutError propagate as BudgetExceeded.
            native_mod.material_nodes_digest.side_effect = OverflowError("budget")
            with self.assertRaises(BudgetExceeded):
                native_fingerprint.materials_digest(obj, work, lambda *_: None, 64)
            native_mod.material_nodes_digest.side_effect = TimeoutError("deadline")
            with self.assertRaises(BudgetExceeded):
                native_fingerprint.materials_digest(obj, work, lambda *_: None, 64)

    def test_materials_digest_memoizes_shared_material_and_replays_budget_and_uids(self):
        from angelo_agent.scene_read_values import ReadBudget
        mat = SimpleNamespace(session_uid=555, name="Shared", as_pointer=lambda: 0xBEEF)
        obj = SimpleNamespace(material_slots=[SimpleNamespace(link="DATA", material=mat)])
        work = ReadBudget(elements=1000, items=100, seconds=10.0, packed=100000)
        registered = []
        native_mod = SimpleNamespace(material_nodes_digest=Mock(return_value=("d" * 32, 10, 777)))
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_fingerprint=native_mod)}):
            rows1, uids1 = native_fingerprint.materials_digest(
                obj, work, lambda v, k: registered.append((v, k)) or {"id": "m1"}, 64)
            rows2, uids2 = native_fingerprint.materials_digest(
                obj, work, lambda v, k: registered.append((v, k)) or {"id": "m1"}, 64)
        self.assertEqual(native_mod.material_nodes_digest.call_count, 1, "shared material hashed once per pass")
        self.assertEqual((rows1, uids1), (rows2, uids2))
        self.assertEqual(uids2, [555, 777])
        self.assertEqual(len(registered), 2, "resource callback replayed on cache hit")
        self.assertEqual(work.items, 100 - 2 * 11, "budget replayed identically on cache hit")

    def test_recovery_evidence_active_flag(self):
        self.assertFalse(recovery_evidence.active())
        with recovery_evidence.collect():
            self.assertTrue(recovery_evidence.active())
        self.assertFalse(recovery_evidence.active())


class ZeroCopySinglePollCommitTests(unittest.TestCase):
    def setUp(self):
        self.backend = FusedBackend(residency=0.025)
        self.writer = WriterLease()
        self.previews = PreviewStore()

    def _job(self, mode="APPLY", checks=None, operations=1):
        spec = program(mode, checks)
        spec["operations"] *= operations
        return ProgramJob(self.backend, spec, owner="chat-a", writer=self.writer, previews=self.previews)

    def test_single_poll_direct_commit_skips_suspend_and_rehydrate(self):
        job = self._job(checks=[CHECK])
        committed = []
        result = job.poll(commit_if_ready=lambda: committed.append(job.commit()))
        self.assertEqual(len(committed), 1)
        self.assertEqual(result["status"], "committed")
        self.assertTrue(result["final"])
        self.assertTrue(job.closed)
        self.assertFalse(self.backend.resident)
        # Zero suspensions and zero hydrations for a single-poll direct commit!
        self.assertEqual((self.backend.hydrations, self.backend.suspensions), (0, 0))
        self.assertEqual(self.backend.source[HANDLE]["location"], [2, 3, 4])
        self.assertIsNone(self.writer.owner)

    def test_direct_commit_callback_not_closing_still_suspends_before_yield(self):
        job = self._job(checks=[CHECK])
        seen = []
        result = job.poll(commit_if_ready=lambda: seen.append("refused_without_closing"))
        self.assertEqual(seen, ["refused_without_closing"])
        self.assertTrue(result["ready_to_commit"])
        self.assertFalse(job.closed)
        # Safety invariant: no staged ID may ever survive a yield.
        self.assertFalse(self.backend.resident)
        self.assertEqual(self.backend.suspensions, 1)
        self.assertEqual(job.commit()["status"], "committed")

    def test_can_commit_resident_rejects_sculpt_edit_bounds_and_declined_preflight(self):
        class _Bundle(ProgramStageBundleMixin):
            pass
        bundle = _Bundle()
        bundle.scene = SimpleNamespace(name="Scene")
        stage_scene = SimpleNamespace(name="__angelo_stage_1")
        fake_stage = SimpleNamespace(scene=stage_scene, owned_ids=[stage_scene], context=None)
        fake_bpy_sculpt = SimpleNamespace(data=SimpleNamespace(objects=[SimpleNamespace(mode="SCULPT")]))
        fake_bpy_edit = SimpleNamespace(data=SimpleNamespace(objects=[SimpleNamespace(mode="EDIT")]))
        fake_bpy_object = SimpleNamespace(data=SimpleNamespace(objects=[SimpleNamespace(mode="OBJECT")]))
        one_owned = {1: stage_scene}
        too_many = {i: SimpleNamespace(name=f"id_{i}") for i in range(2049)}
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_sculpt), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (1, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=one_owned), \
                patch("angelo_agent.program_undo.native_bridge", return_value=None):
            self.assertFalse(bundle.can_commit_resident(fake_stage, fresh=True))
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_edit), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (1, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=one_owned), \
                patch("angelo_agent.program_undo.native_bridge", return_value=None):
            self.assertFalse(bundle.can_commit_resident(fake_stage, fresh=True))
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_object), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=too_many), \
                patch("angelo_agent.program_undo.native_bridge", return_value=None):
            self.assertFalse(bundle.can_commit_resident(fake_stage, fresh=True))
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_object), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (1, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=one_owned), \
                patch("angelo_agent.program_undo.native_bridge", return_value=None):
            self.assertFalse(bundle.can_commit_resident(fake_stage, fresh=False))
            self.assertTrue(bundle.can_commit_resident(fake_stage, fresh=True))
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_object), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (1, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=one_owned), \
                patch("angelo_agent.program_undo.native_bridge", return_value=object()), \
                patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_stage=SimpleNamespace())}):
            self.assertFalse(bundle.can_commit_resident(fake_stage, fresh=True))
        # Preflight returning None declines resident commit BEFORE commit_started is journaled.
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_object), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (1, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=one_owned), \
                patch("angelo_agent.program_undo.native_bridge", return_value=object()), \
                patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_stage=SimpleNamespace(register_resident=lambda *a: None))}):
            self.assertFalse(bundle.can_commit_resident(fake_stage, fresh=True))
        preflight = Mock(return_value=True)
        with patch("angelo_agent.program_storage._bpy", return_value=fake_bpy_object), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (1, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value=one_owned), \
                patch("angelo_agent.program_undo.native_bridge", return_value=object()), \
                patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_stage=SimpleNamespace(register_resident=preflight))}):
            self.assertTrue(bundle.can_commit_resident(fake_stage, fresh=True))
        preflight.assert_called_once_with(stage_scene, [stage_scene], bundle.scene, None)

    def test_direct_commit_preserves_native_exec_ms_on_cancel_or_error(self):
        job = self._job(checks=[CHECK])
        result = job.poll(commit_if_ready=lambda: job.cancel())
        self.assertTrue(job.closed)
        self.assertIn("native_exec_ms", result)
        self.assertGreaterEqual(result["native_exec_ms"], 0.0)

    def test_resume_stage_resident_registers_with_active_commit_scope(self):
        class _Bundle(ProgramStageBundleMixin):
            pass
        bundle = _Bundle()
        anchor = SimpleNamespace(name="Scene")
        stage_scene = SimpleNamespace(name="__angelo_stage_1")
        stage = SimpleNamespace(scene=stage_scene, owned_ids=[stage_scene], context=None)
        bundle.scene = anchor
        register = Mock(return_value=True)
        native_scope = object()
        scope = SimpleNamespace(native_scope=native_scope)
        with patch("angelo_agent.program_commit_scope.for_backend", return_value=scope), \
                patch("angelo_agent.program_cleanup.cleanup_identities", return_value={1: (10, "SCENE")}), \
                patch("angelo_agent.program_cleanup._owned_cleanup_ids", return_value={1: stage_scene}), \
                patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_stage=SimpleNamespace(register_resident=register))}):
            self.assertIs(bundle.resume_stage(stage), stage)
        register.assert_called_once_with(stage_scene, [stage_scene], anchor, native_scope)


class NativeCppWiringContractTests(unittest.TestCase):
    def test_scene_scoped_depsgraph_tagging_present_and_used(self):
        header = (ROOT / "source/blender/depsgraph/DEG_depsgraph_build.hh").read_text(encoding="utf-8")
        impl = (ROOT / "source/blender/depsgraph/intern/depsgraph_build.cc").read_text(encoding="utf-8")
        stage = (ROOT / "source/blender/python/intern/bpy_angelo_stage.cc").read_text(encoding="utf-8")
        layers = (ROOT / "source/blender/python/intern/bpy_angelo_stage_layers.cc").read_text(encoding="utf-8")
        self.assertIn("void DEG_relations_tag_update_for_scene(Main *bmain, const Scene *scene);", header)
        self.assertIn("iter = iter->set", impl)
        self.assertIn("DEG_relations_tag_update_for_scene(", stage)
        self.assertIn("DEG_relations_tag_update(bmain);", layers)

    def test_stage_supported_id_and_register_resident_wired(self):
        stage = (ROOT / "source/blender/python/intern/bpy_angelo_stage.cc").read_text(encoding="utf-8")
        for token in ("ID_CU_LEGACY", "ID_CV", "ID_GP", "ID_LP", "editnurb", "editfont",
                      "lightprobe_cache", '"register_resident"', "BKE_key_from_id",
                      "ID_FLAG_FAKEUSER", "BKE_undosys_restore_protects_main()",
                      "BPY_angelo_undo_register_stage_ids"):
            self.assertIn(token, stage)

    def test_fingerprint_module_wired_in_cmake_and_bpy(self):
        cmake = (ROOT / "source/blender/python/intern/CMakeLists.txt").read_text(encoding="utf-8")
        bpy_cc = (ROOT / "source/blender/python/intern/bpy.cc").read_text(encoding="utf-8")
        fp_cc = (ROOT / "source/blender/python/intern/bpy_angelo_fingerprint.cc").read_text(encoding="utf-8")
        self.assertIn("bpy_angelo_fingerprint.cc", cmake)
        self.assertIn("bpy_angelo_fingerprint.hh", cmake)
        self.assertIn("BPY_angelo_fingerprint_module()", bpy_cc)
        for method in ('"collection_memberships"', '"transform_digest"', '"mesh_digest"', '"material_nodes_digest"'):
            self.assertIn(method, fp_cc)
        for safety in ("BPy_StructRNA_Check", "pyrna_struct_validity_check", "DEG_is_evaluated_id",
                       "RNA_property_py_data_get", "!iter.storage_type.has_value()", "uv_pins",
                       "GArray<>", "alignas(16)"):
            self.assertIn(safety, fp_cc)
        self.assertNotIn("PyC_RNA_AsPointer", fp_cc)
        self.assertIn("XXH3_128bits_update", fp_cc)


if __name__ == "__main__":
    unittest.main()
