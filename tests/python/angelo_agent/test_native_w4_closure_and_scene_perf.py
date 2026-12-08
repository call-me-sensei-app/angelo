# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Wave 4 Tracks 1 & 2 (closure fingerprinting, sync commit reuse, CoW,
bulk scene pass, O(1) relationships, native SceneCheck, fast preview PNG, and view pipeline)."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core"
sys.path[:0] = [str(ADDON), str(Path(__file__).resolve().parent)]

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import (  # noqa: E402
    exact_fence,
    native_fingerprint,
    native_scene_pass,
    node_graph_check,
    program_admission,
    program_dependencies,
    program_objects,
    program_preview,
    program_sync_commit,
    program_verification,
    view_capture_pool,
    view_png,
    view_scene_check,
    view_scene_check_native,
)
from angelo_agent.program_jobs import ProgramError, ProgramJob, WriterLease  # noqa: E402
from angelo_agent.scene_read_values import BudgetExceeded, ReadBudget, SceneQueryError  # noqa: E402
from angelo_agent.scene_stores import ObservationStore  # noqa: E402
from addon_stand_in_import import import_against_stand_ins  # noqa: E402


class Track1NativeClosureBridgeTests(unittest.TestCase):
    def tearDown(self):
        exact_fence.end()

    def test_program_closure_digest_bridge_memoizes_and_maps_errors(self):
        calls = []

        def fake_digest(obj, max_items, max_bytes, max_ids):
            calls.append((obj.session_uid, max_items, max_bytes, max_ids))
            return ("a" * 32, (obj.session_uid, 99), 42, 1024)

        fake_native = SimpleNamespace(program_closure_digest=fake_digest)
        obj = SimpleNamespace(session_uid=7, as_pointer=lambda: 700)
        with patch.object(native_fingerprint, "bridge", return_value=fake_native):
            with exact_fence.fence():
                b1 = [1000, 10000]
                d1 = program_dependencies._fingerprint(obj, b1)
                b2 = [1000, 10000]
                d2 = program_dependencies._fingerprint(obj, b2)
                cached_uids = exact_fence.current().checks.get(("closure_uids", 7))
        self.assertEqual(d1, "xxh3c:" + "a" * 32)
        self.assertEqual(d1, d2)
        self.assertEqual(len(calls), 1, "exact_fence must memoize native closure digest")
        self.assertEqual(b1, [958, 8976])
        self.assertEqual(b2, [958, 8976])
        self.assertEqual(cached_uids, (7, 99))

        for exc, code in ((ValueError("non_finite"), "VALIDATION"),
                          (OverflowError("max_ids"), "LIMIT_EXCEEDED"),
                          (OverflowError("budget"), "LIMIT_EXCEEDED")):
            with self.subTest(exc=exc):
                bad = SimpleNamespace(program_closure_digest=lambda *_a: (_ for _ in ()).throw(exc))
                with patch.object(native_fingerprint, "bridge", return_value=bad):
                    with self.assertRaises(ProgramError) as caught:
                        native_fingerprint.program_closure_digest(obj, [1000, 1000])
                self.assertEqual(caught.exception.code, code)

        # TypeError gracefully falls back to None (Python walker).
        fallback = SimpleNamespace(program_closure_digest=lambda *_a: (_ for _ in ()).throw(TypeError("mock")))
        with patch.object(native_fingerprint, "bridge", return_value=fallback):
            self.assertIsNone(native_fingerprint.program_closure_digest(obj, [1000, 1000]))

    def test_check_custom_links_bridge_and_error_mapping(self):
        obj = SimpleNamespace(session_uid=8, as_pointer=lambda: 801)
        walked = []
        ok_native = SimpleNamespace(check_custom_links=lambda *_a: True)
        with patch.object(native_fingerprint, "bridge", return_value=ok_native), \
             patch.object(program_admission, "_walk_custom_links", side_effect=lambda *_: walked.append(1)):
            program_admission.assert_supported_custom_links(obj)
        self.assertEqual(walked, [], "native pass must skip Python custom-link walk")

        for exc, code in ((ValueError("id_custom_property"), "UNSUPPORTED"),
                          (OverflowError("max_ids"), "LIMIT_EXCEEDED"),
                          (OverflowError("budget"), "LIMIT_EXCEEDED")):
            bad = SimpleNamespace(check_custom_links=lambda *_a: (_ for _ in ()).throw(exc))
            with patch.object(native_fingerprint, "bridge", return_value=bad):
                with self.assertRaises(ProgramError) as caught:
                    program_admission.assert_supported_custom_links(obj)
            self.assertEqual(caught.exception.code, code)

    def test_check_stage_isolation_bridge_and_error_mapping(self):
        ok_native = SimpleNamespace(check_stage_isolation=lambda *_a: (24, 3))
        with patch.object(native_fingerprint, "bridge", return_value=ok_native):
            self.assertEqual(native_fingerprint.check_stage_isolation(object(), {1, 2}, 1000), (24, 3))

        for msg in ("stage_isolation", "stage_shared_data", "non_finite_geometry",
                    "non_finite_transform", "stage_aliased_dependency", "stage_external_object"):
            bad = SimpleNamespace(check_stage_isolation=lambda *_a, m=msg: (_ for _ in ()).throw(ValueError(m)))
            with patch.object(native_fingerprint, "bridge", return_value=bad):
                with self.assertRaises(ProgramError) as caught:
                    native_fingerprint.check_stage_isolation(object(), None, 1000)
            self.assertEqual(caught.exception.code, "INTERNAL_ERROR")

        for msg in ("topology_limit", "total_vertices", "max_ids"):
            bad = SimpleNamespace(check_stage_isolation=lambda *_a, m=msg: (_ for _ in ()).throw(OverflowError(msg)))
            with patch.object(native_fingerprint, "bridge", return_value=bad):
                with self.assertRaises(ProgramError) as caught:
                    native_fingerprint.check_stage_isolation(object(), None, 1000)
            self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")


def _host_bpy():
    """A stand-in ``bpy`` for importing a module that imports it at its top (the host has no Blender)."""
    fake = ModuleType("bpy")
    fake.types = SimpleNamespace(Object=object, Collection=object, ID=object)
    fake.props = SimpleNamespace()
    fake.data = SimpleNamespace(collections=[], scenes=[], objects=[])
    fake.app = SimpleNamespace(handlers=SimpleNamespace(load_post=[], depsgraph_update_post=[], undo_post=[],
                                                        redo_post=[], load_pre=[], persistent=lambda f: f),
                               timers=SimpleNamespace(register=lambda *a, **k: None))
    return fake


class Track1SyncCommitAndCowTests(unittest.TestCase):
    def tearDown(self):
        exact_fence.end()

    def test_a_direct_commit_reads_fresh_after_its_dispatch_and_validates_every_check(self):
        from test_native_program_jobs import Backend, HANDLE, program

        class FusedBackend(Backend):
            fuse_phases = True

            def __init__(self):
                super().__init__()
                self.rev_reads = 0

            def verify(self, binding):
                super().verify(binding)
                if exact_fence.current() is not None:
                    exact_fence.check("revision", (1, 1), self._read_rev)
                else:
                    self._read_rev()

            def _read_rev(self):
                self.rev_reads += 1
                return "rev1"

        backend = FusedBackend()
        check = {"kind": "transform", "target": HANDLE, "property": "location", "expected": [2, 3, 4], "tolerance": 0.001}
        prog = program(checks=[check])
        job = ProgramJob(backend, prog, writer=WriterLease())

        def commit_now():
            with exact_fence.fence():
                exact_fence.check("revision", (1, 1), backend._read_rev)
                job.commit(before_apply=lambda: exact_fence.check("revision", (1, 1), backend._read_rev))

        result = job.poll(commit_if_ready=commit_now)
        self.assertEqual(result["status"], "committed")
        # The commit's operator dispatch updates the view layer (callbacks), so poll ends the fence before it: the
        # readback's reads are never reused by the commit, even with the serial unchanged (AUD-W4-12, review r1).
        self.assertEqual(backend.rev_reads, 2, "the commit reads the revision again after the dispatch")
        self.assertEqual(backend.calls.count("check"), 2 * len(job.checks), "and validates every check fresh")
        jobs = (ADDON / "angelo_agent/program_jobs.py").read_text(encoding="utf-8")
        self.assertLess(jobs.index("exact_fence.end()   # The commit's operator dispatch"),
                        jobs.index("commit_if_ready()"))
        context = (ADDON / "angelo_agent/program_context.py").read_text(encoding="utf-8")
        self.assertLess(context.index("exact_fence.end()"), context.index("window.view_layer.update()"))

    def test_a_yielded_commit_validates_every_check_fresh(self):
        from test_native_program_jobs import Backend, HANDLE, program, finish
        backend = Backend()
        check = {"kind": "transform", "target": HANDLE, "property": "location", "expected": [2, 3, 4], "tolerance": 0.001}
        job = ProgramJob(backend, program(checks=[check]), writer=WriterLease())
        finish(job)
        self.assertEqual(job.commit()["status"], "committed")
        self.assertEqual(backend.calls.count("check"), 2 * len(job.checks))

    def test_no_read_is_carried_out_of_its_fence(self):
        """AUD-W4-12 r3 (review S1): the synchronous commit token that copied a fence's reads into later fences is
        gone; reads are shared only inside one fence, and every callback-capable step still ends it."""
        for name in ("SyncCommitToken", "seeded_fence", "reusable_final_sync", "can_skip_commit_checks",
                     "poll_sync_scope", "commit_sync_guard", "verify_readback"):
            self.assertFalse(hasattr(program_sync_commit, name), name)
        undo = (ADDON / "angelo_agent/program_undo.py").read_text(encoding="utf-8")
        self.assertLess(undo.index("exact_fence.end()"), undo.index("scope = bridge.begin_settings() if settings else bridge.begin_synchronized()"))

    def _settle_window(self, evaluated):
        updates = []
        layer = SimpleNamespace(update=lambda: updates.append("update"))
        window = SimpleNamespace(scene=SimpleNamespace(), view_layer=layer)
        live = SimpleNamespace(_angelo_live=SimpleNamespace(
            depsgraph_evaluated=lambda _scene, _layer, _notifications=True: evaluated))
        return window, updates, live

    def test_a_settle_with_nothing_to_evaluate_keeps_the_fence_and_runs_nothing(self):
        """Review M2: nothing tagged, an update would run no handler (Blender's own evaluated_ensure): the fence and
        its reads stay. Tagged: the fence ends before the update, so every read after it is fresh (review S2: a bound
        revision that changes during the update is read again, never served from the fence)."""
        from angelo_agent import program_context
        revision = ["r1"]
        for evaluated, expected_reads in ((True, 1), (False, 2)):
            window, updates, live = self._settle_window(evaluated)
            reads = []

            def read():
                reads.append(revision[0])
                return revision[0]
            with patch.dict(sys.modules, {"_bpy": live}), \
                    patch.object(program_context, "_jobs_run", return_value=False), exact_fence.fence():
                exact_fence.check("revision", (1, 1), read)
                ends = exact_fence.ends()
                revision[0] = "r2" if not evaluated else revision[0]   # What a handler in the update would change.
                program_context.settle(window)
                seen = exact_fence.check("revision", (1, 1), read)
            self.assertEqual(len(reads), expected_reads)
            self.assertEqual(updates, [] if evaluated else ["update"])
            self.assertEqual(exact_fence.ends() == ends, evaluated)
            self.assertEqual(seen, revision[0])
            revision[0] = "r1"
        # Unknown (no native query) counts as not evaluated: the update runs.
        window, updates, _live = self._settle_window(True)
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace()}), \
                patch.object(program_context, "_jobs_run", return_value=False):
            program_context.settle(window)
        self.assertEqual(updates, ["update"])

    def test_only_a_paired_fence_settle_ignores_notifications_its_handlers_left(self):
        """r6, scoped by review r6 M2: a scene whose handlers write leaves type-level notifications after every
        update. Inside a paired_fence, right after its settle, a settle asks only about the graph's own work and runs
        no update; a standalone settle (an approval's precondition) always honours them, also right after another."""
        from angelo_agent import program_context
        updates, asked = [], []
        window = SimpleNamespace(scene=SimpleNamespace(), view_layer=SimpleNamespace(update=lambda: updates.append(1)))
        live = SimpleNamespace(_angelo_live=SimpleNamespace(
            depsgraph_evaluated=lambda _s, _l, notifications=True: asked.append(notifications) or not notifications))
        with patch.dict(sys.modules, {"_bpy": live}), patch.object(program_context, "_jobs_run", return_value=False):
            self.assertTrue(program_context.settle(window))       # Two standalone settles: both strict, both update.
            self.assertTrue(program_context.settle(window))
            with program_context.paired_fence(window):            # Its own settle is strict and updates.
                self.assertFalse(program_context.settle(window))  # Paired: own work only, none.
                exact_fence.end()                                 # A callback-capable step since: strict again.
                self.assertTrue(program_context.settle(window))
            settled = exact_fence.ends()
            with program_context.paired_fence(window, settled=settled):   # Paired with the caller's own settle.
                self.assertFalse(program_context.settle(window))
            with program_context.paired_fence(window, settled=settled - 1):   # A step since that settle: strict.
                self.assertTrue(program_context.settle(window))
            self.assertTrue(program_context.settle(window))       # Outside every paired fence: strict.
        self.assertEqual(asked, [True, True, True, False, True, False, True, True])
        self.assertEqual(len(updates), 6)

    def test_a_stage_evaluated_again_during_the_live_settle_is_proved_again(self):
        """Review r6 M1: a live handler that changes the stage and evaluates it there leaves no pending work, only a
        new evaluation generation; final_checks proves the stage again, within SETTLE_PASSES, or refuses."""
        from angelo_agent import program_context, program_final_checks
        from angelo_agent.program_jobs import ProgramError
        generations = [7]
        live = SimpleNamespace(_angelo_live=SimpleNamespace(
            depsgraph_evaluated=lambda _s, _l, notifications=True: True,
            depsgraph_update_count=lambda _s, _l: generations[0]))
        stage = SimpleNamespace(scene=object(), view_layer=object(), binding={}, extras={})
        with patch.dict(sys.modules, {"_bpy": live}):
            self.assertTrue(program_context.stage_unchanged(stage, 7))
            generations[0] = 8
            self.assertFalse(program_context.stage_unchanged(stage, 7))
            self.assertTrue(program_context.stage_unchanged(stage, None))   # Unknown generation: pending work only.
        for evaluations_by_handler, expected in ((1, 2), (program_final_checks.SETTLE_PASSES, None)):
            proofs, settles = [], []

            class Backend(program_verification.ProgramVerificationMixin):
                window = SimpleNamespace()

                def _update_stage(self, _stage):
                    proofs.append(generations[0])

                def check_stage(self, _stage):
                    pass

                def verify(self, _binding):
                    pass

            def settle(_window):
                settles.append(1)
                if len(settles) <= evaluations_by_handler:
                    generations[0] += 1   # The live settle's handler evaluated the stage.
                    return True
                return False
            with patch.dict(sys.modules, {"_bpy": live}), patch.object(program_context, "settle", settle), \
                    patch("angelo_agent.program_preimages.verify_stage"), \
                    patch("angelo_agent.program_preimages.check_world"):   # The settings seal and World checks.
                if expected is None:
                    with self.assertRaises(ProgramError) as raised:
                        Backend().final_checks(stage)
                    self.assertEqual(raised.exception.code, "STALE_REVISION")
                else:
                    Backend().final_checks(stage)
                    self.assertEqual(len(proofs), expected)

    def test_a_commit_reuses_validated_checks_only_on_an_exact_stage_proof(self):
        """The reuse the sync token gave a direct commit (its checks, final check_stage), now on an exact proof: the
        same resident stage, nothing of its own pending, no evaluation since (stage_proof_holds). Anything else
        validates again."""
        from angelo_agent import program_context
        state = {"generation": 41, "pending": False}
        live = SimpleNamespace(_angelo_live=SimpleNamespace(
            depsgraph_evaluated=lambda _s, _l, notifications=True: not state["pending"],
            depsgraph_update_count=lambda _s, _l: state["generation"]))
        stage, other = (SimpleNamespace(scene=object(), view_layer=object()) for _ in range(2))
        with patch.dict(sys.modules, {"_bpy": live}):
            proof = program_context.stage_proof(stage)
            self.assertTrue(program_context.stage_proof_holds(stage, proof))
            self.assertFalse(program_context.stage_proof_holds(other, proof))     # Hydrated again: another object.
            self.assertFalse(program_context.stage_proof_holds(stage, None))
            state["pending"] = True                                              # Its own work tagged.
            self.assertFalse(program_context.stage_proof_holds(stage, proof))
            state.update(pending=False, generation=42)                           # Evaluated since.
            self.assertFalse(program_context.stage_proof_holds(stage, proof))
            state["generation"] = 0                                              # Never evaluated: no proof.
            self.assertIsNone(program_context.stage_proof(stage))
        with patch.dict(sys.modules, {"_bpy": SimpleNamespace()}):              # No native query: no proof.
            self.assertIsNone(program_context.stage_proof(stage))
        jobs = (ADDON / "angelo_agent/program_jobs.py").read_text(encoding="utf-8")
        commit = jobs[jobs.index("    def commit(self, *, before_apply=None):"):jobs.index("    def cancel(self):")]
        self.assertLess(commit.index("resumed_before_writes"), commit.index("stage_proof_holds("))
        self.assertIn("for index, check in enumerate(() if proved else self.checks):", commit)
        final = (ADDON / "angelo_agent/program_final_checks.py").read_text(encoding="utf-8")
        self.assertIn("if not program_context.stage_proof_holds(stage, getattr(self, \"stage_proof\", None)):\n"
                      "            self.check_stage(stage)", final)

    def test_commit_fences_settle_before_they_open(self):
        """Review M1/M2: the live window is settled before each commit fence, never inside it, and only a fence
        paired with that settle relaxes the settles inside it."""
        import ast
        controller = (ADDON / "angelo_agent/program_commit_controller.py").read_text(encoding="utf-8")
        self.assertNotIn("with exact_fence.fence():", controller)
        self.assertGreaterEqual(controller.count("with program_context.paired_fence(getattr(executor, \"window\", None)):"), 2)
        path = ADDON / "angelo_agent/program_final_checks.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        final = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "final_checks")
        source = ast.get_source_segment(path.read_text(encoding="utf-8"), final)
        self.assertLess(source.index("_update_stage(stage)"), source.index("program_context.stage_generation(stage)"))
        self.assertLess(source.index("program_context.stage_generation(stage)"), source.index("program_context.settle("))
        self.assertLess(source.index("program_context.settle("),
                        source.index("with program_context.paired_fence(window, settled=proof):"))

    def test_a_callback_step_after_the_final_proofs_writes_nothing(self):
        """Review M1 guard: a callback-capable step inside final_checks' span, or between it and the first write,
        moves exact_fence.ends(): commit refuses before writing instead of trusting stale proofs."""
        from angelo_agent.program_jobs import ProgramError
        steps = []

        class Backend(program_verification.ProgramVerificationMixin):
            window = None

            def _update_stage(self, stage):
                steps.append("update_stage")

            def check_stage(self, stage):
                steps.append("check_stage")

            def verify(self, binding):
                steps.append("verify")

        stage = SimpleNamespace(binding={}, extras={})
        for callback in (False, True):
            backend = Backend()
            with patch("angelo_agent.program_preimages.verify_stage"), \
                    patch("angelo_agent.program_preimages.check_world"):   # The settings seal and World checks.
                backend.final_checks(stage, before_apply=(lambda: exact_fence.end()) if callback else None)
            if callback:
                with self.assertRaises(ProgramError) as raised:
                    backend.require_proof_current()
                self.assertEqual(raised.exception.code, "INTERNAL_ERROR")
            else:
                backend.require_proof_current()
                exact_fence.end()   # Any step after the proofs, before the first write.
                with self.assertRaises(ProgramError):
                    backend.require_proof_current()
        self.assertEqual(steps[:3], ["update_stage", "check_stage", "verify"])
        commit = (ADDON / "angelo_agent/program_commit.py").read_text(encoding="utf-8")
        self.assertLess(commit.index("self.final_checks(stage, before_apply)"),
                        commit.index("self.require_proof_current()"))
        writes = commit.index('for handle in stage.binding["writes"]:')   # The journal's reads come first.
        self.assertLess(writes, commit.index("self.require_proof_current()"))
        self.assertLess(commit.index("self.require_proof_current()"),
                        commit.index('for handle in stage.binding["writes"]:', writes + 1))   # The write loop.

    def test_object_only_program_and_safe_cow_data_deduplication(self):
        self.assertTrue(program_objects._object_only_program({
            "program": {"mode": "APPLY", "operations": [
                {"kind": "transform", "target": "o1", "parameters": {"location": [1, 0, 0]}},
                {"kind": "visibility_set", "target": "o2", "parameters": {"hide_viewport": True}},
                {"kind": "property_set", "target": "o1", "parameters": {"properties": {"color": [1, 0, 0, 1]}}},
            ]}}))
        for bad_op in (
            {"kind": "material_assign", "target": "o1", "parameters": {}},
            {"kind": "object_apply_transform", "target": "o1", "parameters": {}},
            {"kind": "operator_run", "target": "o1", "parameters": {}},
            {"kind": "property_set", "target": "o1", "parameters": {"properties": {"data.use_auto_smooth": True}}},
        ):
            self.assertFalse(program_objects._object_only_program({"program": {"mode": "APPLY", "operations": [bad_op]}}))
        self.assertFalse(program_objects._object_only_program({
            "program": {"mode": "PREVIEW", "operations": [{"kind": "transform", "target": "o1", "parameters": {}}]}}))

        # Verify copy_object copies shared Mesh ONCE for 2 objects in an object-only APPLY program.
        mesh_copies = []

        class FakeMesh:
            def __init__(self, name, ptr):
                self.name, self._ptr, self.session_uid = name, ptr, ptr + 1
                self.materials, self.shape_keys, self.animation_data = [], None, None

            def as_pointer(self):
                return self._ptr

            def copy(self):
                c = FakeMesh(self.name + ".copy", self._ptr + 100 + len(mesh_copies))
                mesh_copies.append(c)
                return c

        class FakeObj:
            def __init__(self, name, data, ptr):
                self.name, self.data, self._ptr, self.session_uid = name, data, ptr, ptr + 1
                self.animation_data, self.material_slots, self.modifiers, self.particle_systems = None, [], [], []

            def as_pointer(self):
                return self._ptr

            def copy(self):
                return FakeObj(self.name + ".copy", self.data, self._ptr + 1000)

        shared = FakeMesh("CubeMesh", 500)
        o1, o2 = FakeObj("A", shared, 1), FakeObj("B", shared, 2)
        binding = {"program": {"mode": "APPLY", "operations": [{"kind": "transform", "target": "h1", "parameters": {}}]}}
        linked = []
        stage = SimpleNamespace(
            binding=binding,
            originals={"h1": o1, "h2": o2},
            objects={},
            logical_names={},
            owned_ids=[],
            extras={"_stage": "abcd1234"},
            scene={"_angelo_program_stage": "abcd1234"},
            collection=SimpleNamespace(objects=SimpleNamespace(link=linked.append)),
            borrowing=None,
        )
        mixin = program_objects.ProgramObjectsMixin()
        with patch("angelo_agent.stage_names.hide", side_effect=lambda _e, block, _n: block), \
             patch("angelo_agent.stage_borrowing.borrows", return_value=False):
            mixin.copy_object(stage, "h1")
            mixin.copy_object(stage, "h2")
        self.assertEqual(len(mesh_copies), 1, "shared Mesh must be copied only once in object-only APPLY")
        self.assertIs(stage.objects["h1"].data, stage.objects["h2"].data)
        self.assertIsNot(stage.objects["h1"].data, shared, "staged copy must NEVER alias live data")


class Track2SceneAndViewPerfTests(unittest.TestCase):
    def test_node_graph_trees_revision_caches_digest_once_across_many_objects(self):
        tree = SimpleNamespace(nodes=[], interface=None, session_uid=42, as_pointer=lambda: 4242)
        mat = SimpleNamespace(node_tree=tree)
        objs = [SimpleNamespace(material_slots=[SimpleNamespace(material=mat)], modifiers=[]) for _ in range(50)]
        work = ReadBudget(100000, 100000, 100000, 10.0)
        state_calls = []

        def fake_tree_state(t, budget, limits, depth, seen):
            state_calls.append(t)
            limits.append("node_frame_text")
            return [["n"], []]

        with patch.object(node_graph_check, "_tree_state", side_effect=fake_tree_state):
            revs = []
            for o in objs:
                unsup = []
                revs.append((node_graph_check.trees_revision(o, work, unsup), tuple(unsup)))
        self.assertEqual(len(state_calls), 1, "shared node tree must be read & hashed once per pass")
        self.assertEqual(len({r[0] for r in revs}), 1)
        self.assertTrue(all(r[1] == ("node_frame_text",) for r in revs))

    def test_scene_relationships_user_map_first_skips_unrelated_objects_and_handles_data_materials_and_camera_dof(self):
        class FakeID:
            def __init__(self, uid, name):
                self.session_uid, self.name = uid, name
                self.library, self.is_editable, self.asset_data = None, True, None

        class FakeMat(FakeID):
            def __init__(self, uid, name, users=2):
                super().__init__(uid, name)
                self.users = users

        class FakeMesh(FakeID):
            def __init__(self, uid, name, users=1):
                super().__init__(uid, name)
                self.users = users

        class FakeCam(FakeID):
            def __init__(self, uid, name, focus=None):
                super().__init__(uid, name)
                self.dof = SimpleNamespace(focus_object=focus)
                self.users = 1

        class FakeObj(FakeID):
            def __init__(self, uid, name, ob_type="MESH", data=None, parent=None, mats=()):
                super().__init__(uid, name)
                self.type, self.data, self.parent = ob_type, data, parent
                self.instance_collection = None
                self.material_slots = [SimpleNamespace(material=m) for m in mats]
                self.modifiers, self.constraints, self.pose, self.animation_data = [], [], None, None

        shared_mat = FakeMat(800, "SharedMat", users=3)
        solo_mat = FakeMat(801, "SoloMat", users=1)
        shared_mesh = FakeMesh(700, "SharedMesh", users=2)
        other_mesh = FakeMesh(701, "OtherMesh", users=1)

        target = FakeObj(1, "Target", data=shared_mesh, mats=(shared_mat, solo_mat))
        child = FakeObj(2, "Child", parent=target)
        twin = FakeObj(3, "DataTwin", data=shared_mesh)
        mat_ob_user = FakeObj(4, "MatObjUser", mats=(shared_mat,))
        mat_data_user = FakeObj(5, "MatDataUser", data=other_mesh, mats=(shared_mat,))
        cam_data = FakeCam(600, "CamData", focus=target)
        cam_obj = FakeObj(6, "CamObj", ob_type="CAMERA", data=cam_data)
        noise = [FakeObj(100 + i, f"Noise{i}") for i in range(400)]
        all_objs = [target, child, twin, mat_ob_user, mat_data_user, cam_obj, *noise]

        reverse = {
            target: {child, cam_data},
            cam_data: {cam_obj},
            shared_mesh: {target, twin},
            shared_mat: {mat_ob_user, other_mesh},
            other_mesh: {mat_data_user},
        }

        def fake_user_map(*, subset=None, value_types=None):
            return {item: set(reverse.get(item, ())) for item in subset}

        fake_bpy = ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Object=FakeObj, Camera=FakeCam)
        fake_bpy.props = SimpleNamespace()
        fake_bpy.data = SimpleNamespace(objects=all_objs, user_map=fake_user_map)
        (scene_relationships,) = import_against_stand_ins(fake_bpy, ("scene_relationships",))
        reader = scene_relationships.RelationshipReader(
            lambda o: {"object": f"scn:e:{o.session_uid}", "name": o.name, "type": o.type},
            lambda d, k=None: {"id": f"dat:e:{k or 'DATA'}:{d.session_uid}", "name": d.name},
            lambda o: f"scn:e:{o.session_uid}",
            4096,
        )
        edge_calls = []
        orig_edges = reader.edges

        def counted_edges(o, w):
            edge_calls.append(o.name)
            return orig_edges(o, w)

        window = SimpleNamespace(scene=SimpleNamespace(objects=all_objs))
        with patch.object(scene_relationships, "bpy", fake_bpy), \
             patch.object(reader, "edges", side_effect=counted_edges):
            native_edges, complete = reader.read(window, target, "USES", None, ReadBudget(200000, 200000, 5.0, packed=100000), 10000)

        self.assertTrue(complete)
        self.assertLessEqual(len(edge_calls), 3, f"expected O(1) candidate edge scans, got {len(edge_calls)}")
        kinds_by_from = {(e["from"]["name"], e["kind"]) for e in native_edges}
        self.assertIn(("Child", "PARENT"), kinds_by_from)
        self.assertIn(("CamObj", "DATA"), kinds_by_from)
        self.assertIn(("DataTwin", "SHARED_DATA"), kinds_by_from)
        self.assertIn(("MatObjUser", "SHARED_MATERIAL"), kinds_by_from)
        self.assertIn(("MatDataUser", "SHARED_MATERIAL"), kinds_by_from)

        # Verify exact parity with scan fallback (when user_map is absent).
        fake_bpy_no_um = SimpleNamespace(types=fake_bpy.types, data=SimpleNamespace(objects=all_objs))
        with patch.object(scene_relationships, "bpy", fake_bpy_no_um):
            scan_edges, scan_complete = reader.read(window, target, "USES", None, ReadBudget(200000, 200000, 5.0, packed=100000), 10000)
        self.assertTrue(scan_complete)
        self.assertEqual(native_edges, scan_edges)

    def test_scene_relationships_user_map_finds_materials_shared_through_shared_data(self):
        """A material whose only user is a mesh several objects share is shared by those objects (Blender shows a
        data-linked material in every user's slots, unless an object's own slot overrides it, with a material or
        with none): the user_map path must find exactly what the scan finds, without resolving a one-user material
        through user_map (the mesh's other objects are already known), and still skip one on unshared data."""
        KEEP = object()

        class FakeID:
            def __init__(self, uid, name, users=1):
                self.session_uid, self.name, self.users = uid, name, users
                self.library, self.is_editable, self.asset_data = None, True, None

        class FakeObj(FakeID):
            def __init__(self, uid, name, data=None, overrides=None):
                super().__init__(uid, name)
                self.type, self.data, self.parent, self.instance_collection = "MESH", data, None, None
                self.modifiers, self.constraints, self.pose, self.animation_data = [], [], None, None
                self.overrides = overrides or {}

            @property
            def material_slots(self):   # Effective slots: an OBJECT-linked slot (or a null one) masks the data's.
                return [SimpleNamespace(material=m if self.overrides.get(i, KEEP) is KEEP else self.overrides[i])
                        for i, m in enumerate(getattr(self.data, "materials", ()))]

        def mesh(uid, name, users, *materials):
            block = FakeID(uid, name, users)
            block.materials = materials
            return block

        on_shared, on_solo = FakeID(900, "OnSharedData", users=1), FakeID(901, "OnSoloData", users=1)
        own = FakeID(902, "OwnSlot", users=1)
        shared_mesh, solo_mesh = mesh(700, "SharedMesh", 5, on_shared), mesh(701, "SoloMesh", 1, on_solo)
        target, twin, triplet = (FakeObj(1, "Target", shared_mesh), FakeObj(2, "Twin", shared_mesh),
                                 FakeObj(3, "Triplet", shared_mesh))
        nulled, owner = FakeObj(5, "NullSlot", shared_mesh, {0: None}), FakeObj(6, "OwnSlotUser", shared_mesh, {0: own})
        solo = FakeObj(4, "Solo", solo_mesh)
        noise = [FakeObj(100 + i, f"Noise{i}", mesh(2000 + i, f"NoiseMesh{i}", 1)) for i in range(50)]
        all_objs = [target, twin, triplet, nulled, owner, solo, *noise]
        reverse = {shared_mesh: {target, twin, triplet, nulled, owner}, on_shared: {shared_mesh},
                   solo_mesh: {solo}, on_solo: {solo_mesh}, own: {owner}}
        asked = []

        def fake_user_map(*, subset=None, value_types=None):
            asked.extend(subset)
            return {item: set(reverse.get(item, ())) for item in subset}

        fake_bpy = ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Object=FakeObj, Camera=type("FakeCam", (), {}))
        fake_bpy.props = SimpleNamespace()
        fake_bpy.data = SimpleNamespace(objects=all_objs, user_map=fake_user_map)
        window = SimpleNamespace(scene=SimpleNamespace(objects=all_objs))
        budget = lambda: ReadBudget(200000, 200000, 5.0, packed=100000)  # noqa: E731
        (scene_relationships,) = import_against_stand_ins(fake_bpy, ("scene_relationships",))
        reader = scene_relationships.RelationshipReader(
            lambda o: {"object": f"scn:e:{o.session_uid}", "name": o.name, "type": o.type},
            lambda d, k=None: {"id": f"dat:e:{k or 'DATA'}:{d.session_uid}", "name": d.name},
            lambda o: f"scn:e:{o.session_uid}", 4096)
        no_user_map = SimpleNamespace(types=fake_bpy.types, data=SimpleNamespace(objects=all_objs))
        for subject, expected in ((target, {"Twin", "Triplet"}), (owner, set()), (solo, set())):
            del asked[:]
            with patch.object(scene_relationships, "bpy", fake_bpy):
                native_edges, complete = reader.read(window, subject, "USES", None, budget(), 10000)
            self.assertTrue(complete)
            self.assertEqual({e["from"]["name"] for e in native_edges if e["kind"] == "SHARED_MATERIAL"},
                             expected, subject.name)
            for one_user in (on_shared, on_solo, own):   # Never resolved through user_map (the shortcut).
                self.assertNotIn(one_user, asked, (subject.name, one_user.name))
            with patch.object(scene_relationships, "bpy", no_user_map):
                scan_edges, _ = reader.read(window, subject, "USES", None, budget(), 10000)
            self.assertEqual(native_edges, scan_edges, subject.name)

    def test_native_scene_pass_single_and_bulk_produce_identical_revision_and_compact_observations(self):
        fields_tuple = tuple(f"xxh3:{i:032x}" for i in range(17))
        payload = ("Cube", "MESH", True, True, True, (55, "CubeMesh", False, True),
                   ["Collection"], 1, True, fields_tuple, (1, 55), (8, 12, 6, 24, 0))
        fake_fn = lambda _sc, _vl, uids, _b: ([(10, True, payload)], 1, "xxh3:" + "f" * 32, 30, 2, 256, False, False)
        obj = SimpleNamespace(session_uid=10, name="Cube", type="MESH")
        window = SimpleNamespace(
            scene=SimpleNamespace(objects=[obj], frame_current=1, frame_subframe=0.0),
            view_layer=SimpleNamespace(angelo_lifetime=777, as_pointer=lambda: 77),
        )
        counters = {"exact_checks": 0, "fingerprint_bytes": 0, "membership_fallbacks": 0}
        fake_bpy = ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Object=object, Collection=object)
        fake_bpy.props = SimpleNamespace()
        fake_bpy.data = SimpleNamespace(collections=[], scenes=[])
        (scene_fingerprints,) = import_against_stand_ins(fake_bpy, ("scene_fingerprints",))
        context_hash = scene_fingerprints.context_hash
        with patch.dict(sys.modules, {"bpy": fake_bpy}):

            with patch.object(native_scene_pass, "bridge", return_value=fake_fn):
                single = native_scene_pass.capture_single_object(
                    window, obj, ReadBudget(100000, 100000, 5.0, packed=100000), "ep1",
                    lambda o: f"scn:ep1:{o.session_uid}", context_hash, counters, 2048, 80000)
                deps = (10000, 2048, 80000, counters, None, lambda _k: None, lambda _k, _v: None,
                        lambda o: f"scn:ep1:{o.session_uid}", context_hash, lambda *_: {}, lambda *_: (lambda _: ()),
                        lambda _: frozenset(), lambda _: None)
                snap, _ = native_scene_pass.capture_scene_pass(
                    window, deps, "ep1", ("ep1", 1, 777), ReadBudget(100000, 100000, 5.0, packed=100000))
        bulk_row = snap["objects"]["scn:ep1:10"]
        self.assertEqual(len(single["summary"]["object_revision"]), 64)
        self.assertEqual(single["summary"]["object_revision"], bulk_row["summary"]["object_revision"])
        self.assertEqual(single["fields"], bulk_row["fields"])

        # Compact observation store preserves exact bytes invariant, immutability, and eviction.
        store = ObservationStore()
        native_scene_pass.clear_observations()
        native_scene_pass.admit_observation(store, "t1", snap, max_snapshot_bytes=10_000_000, count_limit=2, byte_limit=10_000_000)
        self.assertTrue(all(type(v) is bytes for v in store.values()))
        loaded = native_scene_pass.load_observation(store, "t1", ("ep1", 1, 777))
        loaded["objects"]["scn:ep1:10"]["summary"]["name"] = "MUTATED"
        reloaded = native_scene_pass.load_observation(store, "t1", ("ep1", 1, 777))
        self.assertEqual(reloaded["objects"]["scn:ep1:10"]["summary"]["name"], "Cube")
        self.assertGreater(native_scene_pass.observation_bytes(store), 100)
        # Count eviction drops oldest token cleanly.
        native_scene_pass.admit_observation(store, "t2", snap, max_snapshot_bytes=10_000_000, count_limit=2, byte_limit=10_000_000)
        native_scene_pass.admit_observation(store, "t3", snap, max_snapshot_bytes=10_000_000, count_limit=2, byte_limit=10_000_000)
        with self.assertRaisesRegex(SceneQueryError, "evicted"):
            native_scene_pass.load_observation(store, "t1", ("ep1", 1, 777))
        native_scene_pass.clear_observations()

    def test_native_scene_pass_hands_back_the_whole_scenes_membership_reader_when_a_row_falls_back(self):
        """A row the native pass cannot fingerprint is captured with a reader of the fallback rows' collections only;
        the reader handed back filters every scene object (scene_queries._search), so it must know them all."""
        fields_tuple = tuple(f"xxh3:{i:032x}" for i in range(17))
        payload = ("Fast", "MESH", False, True, False, (55, "FastMesh", False, True),
                   ["Nested"], 1, True, fields_tuple, (1, 55), (8, 12, 6, 24, 0))
        fast, slow = (SimpleNamespace(session_uid=10, name="Fast", type="MESH"),
                      SimpleNamespace(session_uid=11, name="Slow", type="MESH"))
        rows = [(10, True, payload), (11, False, None)]
        fake_fn = lambda _sc, _vl, _uids, _b: (rows, 2, "xxh3:" + "f" * 32, 30, 2, 256, False, False)  # noqa: E731
        window = SimpleNamespace(scene=SimpleNamespace(objects=[fast, slow], frame_current=1, frame_subframe=0.0),
                                 view_layer=SimpleNamespace(as_pointer=lambda: 777, angelo_lifetime=777))
        links = {10: ("Nested", "Root"), 11: ("Nested",)}
        asked = []

        def memberships(wanted, _deadline, _limit):
            asked.append(frozenset(wanted))
            return {uid: links[uid] for uid in wanted}

        reader_of = lambda found: (lambda obj: tuple(found.get(obj.session_uid, ())))  # noqa: E731
        captured = []

        class Fingerprinter:
            def capture(self, _window, obj, _work, collections_of, native=True):
                captured.append((obj.name, collections_of(obj), native))
                return {"summary": {"object": f"scn:ep1:{obj.session_uid}", "object_revision": "r"},
                        "fields": {}, "exact": False}

        counters = {"exact_checks": 0, "fingerprint_bytes": 0, "membership_fallbacks": 0}
        fake_bpy = ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Object=object, Collection=object)
        fake_bpy.props = SimpleNamespace()
        fake_bpy.data = SimpleNamespace(collections=[], scenes=[])
        (scene_fingerprints,) = import_against_stand_ins(fake_bpy, ("scene_fingerprints",))
        context_hash = scene_fingerprints.context_hash
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            deps = (10000, 2048, 80000, counters, Fingerprinter(), lambda _k: None, lambda _k, _v: None,
                    lambda o: f"scn:ep1:{o.session_uid}", context_hash, memberships, reader_of,
                    lambda _: frozenset(), lambda _: None)
            with patch.object(native_scene_pass, "bridge", return_value=fake_fn):
                snap, collections_of = native_scene_pass.capture_scene_pass(
                    window, deps, "ep1", ("ep1", 1, 777), ReadBudget(100000, 100000, 5.0, packed=100000))
        # The declined row: captured in Python, never offered to the native pass again, with its collections.
        self.assertEqual(captured, [("Slow", ("Nested",), False)])
        self.assertEqual(asked, [frozenset({10, 11})])   # One index, over exactly the scanned rows.
        self.assertEqual(set(snap["objects"]), {"scn:ep1:10", "scn:ep1:11"})
        self.assertEqual(collections_of(fast), ("Nested", "Root"))   # The fast row too, from the same index.
        self.assertEqual(collections_of(slow), ("Nested",))
        self.assertEqual(len(asked), 1)

    def test_admitted_observation_is_deep_frozen_and_charged_its_encoded_size(self):
        """An admitted baseline shares nothing with the caller's snapshot or with a loaded copy, and is charged the
        bytes it encodes to (nested strings, escapes and non-ASCII included), which is what both caps compare."""
        from angelo_agent.scene_read_values import dump
        row = {"summary": {"name": "Caf\u00e9 \"q\" \\ \n", "data": {"id": "dat:e:1", "name": "M"},
                           "collections": ["A", "\u2028B"] * 40, "object_revision": "r"},
               "fields": {"name": "h"}, "exact": True}
        snapshot = {"scope": ["e", 1, 2], "coverage": "SCENE", "objects": {"scn:e:1": row}, "object_count": 1}
        size = len(dump(snapshot).encode("utf-8"))
        store = ObservationStore()
        native_scene_pass.clear_observations()
        native_scene_pass.admit_observation(store, "t1", snapshot, max_snapshot_bytes=size, count_limit=4,
                                            byte_limit=size)
        self.assertEqual(native_scene_pass.observation_bytes(store), size)
        row["summary"]["data"]["name"] = "EDITED"
        row["summary"]["collections"].append("EDITED")
        loaded = native_scene_pass.load_observation(store, "t1", ["e", 1, 2])
        self.assertEqual(loaded["objects"]["scn:e:1"]["summary"]["data"]["name"], "M")
        loaded["objects"]["scn:e:1"]["summary"]["collections"].clear()
        again = native_scene_pass.load_observation(store, "t1", ["e", 1, 2])
        self.assertEqual(len(again["objects"]["scn:e:1"]["summary"]["collections"]), 80)
        with self.assertRaisesRegex(SceneQueryError, "byte budget"):
            native_scene_pass.admit_observation(store, "t2", snapshot, max_snapshot_bytes=size - 1, count_limit=4,
                                                byte_limit=10 * size)
        native_scene_pass.clear_observations()

    def test_a_declined_row_is_offered_natively_again_only_when_the_batch_overflowed(self):
        """A row the native pass declines for itself would decline again alone: it is captured in Python straight away
        (AUD-W4-13b: one native walk per row was quadratic). A batch past the collection-link cap declines every row
        (bpy_angelo_read.cc); those rows are read natively on their own, as before, for the revision a standalone read
        gives (reviews r2-r5)."""
        for overflowed in (False, True):
            payload_rows = [(uid, False, None) for uid in (10, 11)]
            fake_fn = lambda _sc, _vl, _uids, _b, o=overflowed: (  # noqa: E731
                payload_rows, 2, "xxh3:" + "f" * 32, 0, 0, 0, False, o)
            objects = [SimpleNamespace(session_uid=10, name="A", type="MESH"),
                       SimpleNamespace(session_uid=11, name="B", type="MESH")]
            window = SimpleNamespace(scene=SimpleNamespace(objects=objects, frame_current=1, frame_subframe=0.0),
                                     view_layer=SimpleNamespace(as_pointer=lambda: 777, angelo_lifetime=777))
            natives = []

            class Fingerprinter:
                def capture(self, _window, obj, _work, collections_of, native=True):
                    natives.append(native)
                    return {"summary": {"object": f"scn:ep1:{obj.session_uid}", "object_revision": "r"},
                            "fields": {}, "exact": True}

            counters = {"exact_checks": 0, "fingerprint_bytes": 0, "membership_fallbacks": 0}
            fake_bpy = ModuleType("bpy")
            fake_bpy.types = SimpleNamespace(Object=object, Collection=object)
            fake_bpy.props = SimpleNamespace()
            fake_bpy.data = SimpleNamespace(collections=[], scenes=[])
            (scene_fingerprints,) = import_against_stand_ins(fake_bpy, ("scene_fingerprints",))
            context_hash, membership_reader = scene_fingerprints.context_hash, scene_fingerprints.membership_reader
            with patch.dict(sys.modules, {"bpy": fake_bpy}):
                deps = (10000, 2048, 80000, counters, Fingerprinter(), lambda _k: None, lambda _k, _v: None,
                        lambda o: f"scn:ep1:{o.session_uid}", context_hash, lambda *_: {}, membership_reader,
                        lambda _: frozenset(), lambda _: None)
                with patch.object(native_scene_pass, "bridge", return_value=fake_fn):
                    snap, _ = native_scene_pass.capture_scene_pass(
                        window, deps, "ep1", ("ep1", 1, 777), ReadBudget(100000, 100000, 5.0, packed=100000))
            self.assertEqual(natives, [overflowed, overflowed])
            self.assertTrue(all(row["exact"] for row in snap["objects"].values()))

    def test_an_unindexed_collection_filter_checks_the_deadline_before_every_read(self):
        scene_query_results, scene_fingerprints = import_against_stand_ins(
            _host_bpy(), ("scene_query_results", "scene_fingerprints"))
        membership_reader = scene_fingerprints.membership_reader
        objects = [SimpleNamespace(name="Obj%d" % i, session_uid=i, type="MESH", modifiers=[], material_slots=[],
                                   users_collection=(SimpleNamespace(name="C"),)) for i in range(5)]
        snapshot = {"objects": {"h%d" % i: {"summary": {"object": "scn:e:%d" % i, "selected": False, "visible": True}}
                                for i in (0, 1, 3, 4)}}   # Row 2 not captured: skipped, the rest still filtered.
        handles = {id(o): "h%d" % i for i, o in enumerate(objects)}
        window = SimpleNamespace(scene=SimpleNamespace(objects=objects))
        args = {"query": "", "types": [], "collection": "C"}
        run = lambda reader: scene_query_results.matching_objects(  # noqa: E731
            window, args, snapshot, lambda o: handles[id(o)], 100, reader)
        reads = []
        expired = membership_reader(None, deadline=0.0)   # No index, past its deadline: not one walk, first included.
        original = type(expired).__call__
        with patch.object(type(expired), "__call__", lambda self, obj: reads.append(obj.name) or original(self, obj)):
            matches, complete = run(expired)
        self.assertEqual((matches, complete, reads), ([], False, []))
        matches, complete = run(membership_reader(None, deadline=time.monotonic() + 60))
        self.assertEqual((len(matches), complete), (4, True))
        matches, complete = run(membership_reader({}, deadline=0.0))   # Indexed: lookups, never stopped.
        self.assertEqual((len(matches), complete), (0, True))

    def test_a_search_cursor_continues_only_the_same_ordered_matches(self):
        """Pagination binds to the ordered matches, not only the snapshot: a filter that reaches a different point on
        the next page (its deadline) on an unchanged scene is refused, never skipping or repeating a match."""
        scene_queries, scene_query_results, scene_read_values = import_against_stand_ins(
            _host_bpy(), ("scene_queries", "scene_query_results", "scene_read_values"))
        snapshot = {"fingerprint": "fp", "object_count": 4, "membership_complete": True, "exact": True,
                    "uncertain_count": 0, "objects": {}}
        lists = iter([[30, 40], [10, 20, 30, 40]])
        window = SimpleNamespace(scene=SimpleNamespace(name="Scene"))
        args = {"coverage": "SCENE", "limit": 1, "query": ""}
        with patch.object(scene_queries, "_scene_pass", return_value=(snapshot, None)), \
                patch.object(scene_query_results, "matching_objects", side_effect=lambda *a: (
                    [{"object": "scn:e:%d" % uid} for uid in next(lists)], True)), \
                patch.object(scene_queries, "_admit", return_value="obs:t"), \
                patch.object(scene_queries, "_observation"), \
                patch.object(scene_queries, "_scope", return_value=("e", 1, 2)), \
                patch.object(scene_queries, "hidden_rows", side_effect=lambda _w, rows, _h: rows):
            first = scene_queries._search(window, args)
            self.assertTrue(first["next_cursor"])
            with self.assertRaisesRegex(scene_read_values.SceneQueryError, "changed during pagination"):
                scene_queries._search(window, dict(args, cursor=first["next_cursor"]))

    def test_the_observation_pool_evicts_at_its_byte_cap(self):
        from angelo_agent.scene_read_values import dump
        rows = {"scn:e:%d" % i: {"summary": {"name": "N%d" % i}, "fields": {}, "exact": True} for i in range(3)}
        snapshot = {"scope": ["e", 1, 2], "coverage": "SCENE", "objects": rows, "object_count": 3}
        size = len(dump(snapshot).encode("utf-8"))
        store = ObservationStore()
        native_scene_pass.clear_observations()
        evicted = sum(native_scene_pass.admit_observation(store, "t%d" % i, snapshot, max_snapshot_bytes=size,
                                                          count_limit=10, byte_limit=2 * size) for i in range(3))
        self.assertEqual(evicted, 1)
        self.assertLessEqual(native_scene_pass.observation_bytes(store), 2 * size)
        with self.assertRaisesRegex(SceneQueryError, "evicted"):
            native_scene_pass.load_observation(store, "t0", ["e", 1, 2])
        native_scene_pass.clear_observations()

    def test_native_scene_check_snapshot_diffs_objects_blocks_add_remove_and_own_settings(self):
        ob_code = view_scene_check_native.ID_OB
        wo_code = view_scene_check_native._make_id2("W", "O")
        im_code = view_scene_check_native._make_id2("I", "M")
        sc_code = view_scene_check_native.ID_SCE

        before_snap = {(sc_code, 1): ("Scene", 1, 1), (ob_code, 2): ("Cube", 10, 20), (wo_code, 3): ("World", 30, 40)}
        after_snap = {(sc_code, 1): ("Scene", 9, 9), (ob_code, 2): ("Cube", 10, 21),
                      (wo_code, 3): ("World", 30, 41), (im_code, 4): ("Planted", 50, 60)}
        before_settings = {"render.resolution_x": 1920, "render.fps": 24}
        after_settings = {"render.resolution_x": 64, "render.fps": 30}

        shallow = view_scene_check_native.compare_native(
            before_snap, after_snap, before_settings, after_settings,
            own=["render.resolution_x"], bound_scene_uid=1, deep=False, max_listed=8,
            differ_fn=view_scene_check._differ)
        self.assertEqual(shallow, ["added image Planted", "scene setting render.fps", "object Cube"])

        deep = view_scene_check_native.compare_native(
            before_snap, after_snap, before_settings, after_settings,
            own=["render.resolution_x"], bound_scene_uid=1, deep=True, max_listed=8,
            differ_fn=view_scene_check._differ)
        self.assertEqual(deep, ["added image Planted", "scene setting render.fps", "object Cube", "data-block World"])

    def test_program_preview_writes_png_directly_without_bpy_data_images(self):
        import builtins
        try:
            import numpy  # noqa: F401  Import once before patch.dict(sys.modules) so numpy is never reloaded.
        except ImportError:
            self.skipTest(required_skip("NumPy is not installed"))
        import stat
        import uuid
        import zlib
        from angelo_agent import references as references_mod

        with tempfile.TemporaryDirectory() as tmp:
            refs = references_mod.ReferenceStore(Path(tmp), "57d05753-0f4d-4b23-aa55-4d9d7d0c89d5")

            class FakeBuf(bytearray):
                dimensions = None

            class FakeOff:
                def __init__(self, w, h):
                    self.w, self.h = w, h
                    self.freed = False
                    # draw_view3d runs with draw_background=True, forcing alpha=0xFF;
                    # distinct bottom vs top RGB verifies bottom-up flip and RGB encoding.
                    bottom = b"\x80\x40\x20\xff" * w
                    middle = b"\x11\x22\x33\xff" * (w * (h - 2))
                    top = b"\x10\x20\x30\xff" * w
                    self.texture_color = SimpleNamespace(read=lambda: FakeBuf(bottom + middle + top))

                def draw_view3d(self, *_a, **_kw):
                    pass

                def bind(self):
                    import contextlib
                    return contextlib.nullcontext()

                def free(self):
                    self.freed = True

            class FakeVec(tuple):
                def __new__(cls, v):
                    return super().__new__(cls, (float(x) for x in v))

                def __add__(self, o):
                    return FakeVec(a + b for a, b in zip(self, o))

                def __mul__(self, s):
                    return FakeVec(a * s for a in self)

                def normalized(self):
                    return self

                def to_track_quat(self, *_a):
                    return SimpleNamespace(to_matrix=lambda: SimpleNamespace(to_4x4=lambda: FakeMat()))

            class FakeMat:
                def __init__(self, *_a):
                    pass

                def __matmul__(self, o):
                    return tuple(o) if isinstance(o, FakeVec) else o

                def inverted(self):
                    return self

                def to_3x3(self):
                    return [[1, 0, 0], [0, 1, 0], [0, 0, 1]]

                @staticmethod
                def Translation(v):
                    return FakeMat()

            fake_bpy = ModuleType("bpy")
            fake_bpy.data = SimpleNamespace(images=SimpleNamespace(
                new=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("must not create bpy.data.images"))))
            fake_gpu = ModuleType("gpu")
            fake_gpu.types = SimpleNamespace(GPUOffScreen=FakeOff)
            fake_mu = ModuleType("mathutils")
            fake_mu.Matrix, fake_mu.Vector = FakeMat, FakeVec

            obj = SimpleNamespace(type="MESH", hide_get=lambda view_layer=None: False, show_in_front=False,
                                  matrix_world=FakeMat(), bound_box=[(-1, -1, -1), (1, 1, 1)])
            layer = SimpleNamespace(update=lambda: None)
            stage_scene = SimpleNamespace(view_layers=[layer], objects=[obj])
            shading = SimpleNamespace(type="SOLID", light="STUDIO", color_type="MATERIAL", show_shadows=True,
                                      show_cavity=True, background_type="VIEWPORT", background_color=(0, 0, 0),
                                      show_xray=False, show_backface_culling=False, show_object_outline=False,
                                      show_specular_highlight=False, use_dof=False)
            space = SimpleNamespace(shading=shading, overlay=SimpleNamespace(show_overlays=True),
                                    region_quadviews=(), region_3d=SimpleNamespace(use_clip_planes=False))
            area = SimpleNamespace(type="VIEW_3D", regions=[SimpleNamespace(type="WINDOW")],
                                   spaces=SimpleNamespace(active=space))
            window = SimpleNamespace(scene=SimpleNamespace(), screen=SimpleNamespace(areas=[area]))

            open_calls = []
            builtin_path_opens = []
            path_opens = []
            real_os_open = os.open
            real_builtin_open = builtins.open
            real_path_open = Path.open

            def spy_os_open(path, flags, mode=0o777, *args, **kwargs):
                open_calls.append((Path(path), flags, mode))
                return real_os_open(path, flags, mode, *args, **kwargs)

            def spy_builtin_open(file, *args, **kwargs):
                if not isinstance(file, int):
                    builtin_path_opens.append(os.fspath(file))
                return real_builtin_open(file, *args, **kwargs)

            def spy_path_open(self_path, *args, **kwargs):
                path_opens.append(self_path)
                return real_path_open(self_path, *args, **kwargs)

            old_umask = os.umask(0) if os.name != "nt" else None
            try:
                with patch.dict(sys.modules, {"bpy": fake_bpy, "gpu": fake_gpu, "mathutils": fake_mu}), \
                     patch.object(references_mod.os, "open", side_effect=spy_os_open), \
                     patch.object(builtins, "open", side_effect=spy_builtin_open), \
                     patch.object(Path, "open", spy_path_open):
                    res = program_preview.capture(window, stage_scene, refs, resolution=384)
            finally:
                if old_umask is not None:
                    os.umask(old_umask)

            view = res["views"][0]
            out_path = refs.checked_path(view)
            self.assertEqual(out_path.parent, refs.directory)
            data = out_path.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(view["bytes"], len(data))

            # Verify PNG IHDR is 8-bit opaque RGB (color type 2) matching draw_background=True,
            # with exact bottom-up row flip.
            ihdr_len = struct.unpack(">I", data[8:12])[0]
            self.assertEqual(data[12:16], b"IHDR")
            width, height, bit_depth, color_type, *_ = struct.unpack(">IIBBBBB", data[16:16 + ihdr_len])
            self.assertEqual((width, height, bit_depth, color_type), (384, 384, 8, 2))
            idat_offset = 16 + ihdr_len + 4
            idat_len = struct.unpack(">I", data[idat_offset:idat_offset + 4])[0]
            self.assertEqual(data[idat_offset + 4:idat_offset + 8], b"IDAT")
            raw_rows = zlib.decompress(data[idat_offset + 8:idat_offset + 8 + idat_len])
            row_stride = 1 + 384 * 3
            self.assertEqual(raw_rows[1:4], b"\x10\x20\x30", "top row must match flipped top source RGB")
            self.assertEqual(raw_rows[(384 - 1) * row_stride + 1:(384 - 1) * row_stride + 4],
                             b"\x80\x40\x20", "bottom row must match flipped bottom source RGB")

            # Verify real ReferenceStore.new_observation created and wrote via ONE exclusive 0o600 fd
            # with zero path-based open() or Path.open() reopens.
            self.assertEqual(len(open_calls), 1)
            self.assertEqual(builtin_path_opens, [], "preview capture must never reopen path via open()")
            self.assertEqual(path_opens, [], "preview capture must never reopen path via Path.open()")
            opened_path, opened_flags, opened_mode = open_calls[0]
            self.assertEqual(opened_path, out_path)
            self.assertEqual(opened_mode, 0o600)
            self.assertTrue(opened_flags & os.O_CREAT)
            self.assertTrue(opened_flags & os.O_EXCL)
            self.assertTrue(opened_flags & os.O_WRONLY)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(os.stat(out_path).st_mode), 0o600)

                # Symlink planted at the reserved UUID path must be refused by O_CREAT|O_EXCL without touching target.
                fixed_id = uuid.UUID("12345678-1234-4123-8123-123456789abc")
                target = Path(tmp) / "outside.png"
                target.write_bytes(b"keep-me")
                link_path = refs.directory / f"{fixed_id}.png"
                link_path.symlink_to(target)
                with patch.dict(sys.modules, {"bpy": fake_bpy, "gpu": fake_gpu, "mathutils": fake_mu}), \
                     patch.object(references_mod.uuid, "uuid4", return_value=fixed_id), \
                     self.assertRaises(FileExistsError):
                    program_preview.capture(window, stage_scene, refs, resolution=384)
                self.assertEqual(target.read_bytes(), b"keep-me")
                link_path.unlink()

            # Mid-write failure in ReferenceStore.new_observation removes its partial file.
            before_files = set(refs.directory.iterdir())
            real_fdopen = os.fdopen

            def fail_write_fdopen(fd, *args, **kwargs):
                handle = real_fdopen(fd, *args, **kwargs)
                class FailingHandle:
                    def __enter__(self):
                        return self
                    def __exit__(self, *exc):
                        handle.close()
                        return False
                    def write(self, _data):
                        raise OSError("simulated disk full")
                return FailingHandle()

            try:
                import numpy  # noqa: F401  Keep C extension out of patch.dict(sys.modules) teardown eviction.
            except ImportError:
                pass
            with patch.dict(sys.modules, {"bpy": fake_bpy, "gpu": fake_gpu, "mathutils": fake_mu}), \
                 patch.object(os, "fdopen", side_effect=fail_write_fdopen), \
                 self.assertRaises(OSError):
                program_preview.capture(window, stage_scene, refs, resolution=384)
            self.assertEqual(set(refs.directory.iterdir()), before_files)

    def test_view_png_rgb_encoding_and_numpy_fallback_parity(self):
        # Verify view_png RGB header/row-order on every host (with or without NumPy),
        # and NumPy/fallback byte parity when NumPy is installed.
        import builtins
        import zlib

        try:
            import numpy  # noqa: F401
            has_numpy = True
        except ImportError:
            has_numpy = False
        real_import = builtins.__import__

        def no_numpy(name, *args, **kwargs):
            if name == "numpy":
                raise ImportError("simulated missing numpy")
            return real_import(name, *args, **kwargs)

        rgba = b"\x80\x40\x20\xff" * 4 + b"\x11\x22\x33\xff" * 4 + b"\x10\x20\x30\xff" * 4
        for bottom_up in (True, False):
            encoded = view_png.encode_png(rgba, 4, 3, bottom_up=bottom_up)
            if has_numpy:
                with patch.object(builtins, "__import__", side_effect=no_numpy):
                    without_np = view_png.encode_png(rgba, 4, 3, bottom_up=bottom_up)
                self.assertEqual(encoded, without_np)
            r_ihdr = struct.unpack(">I", encoded[8:12])[0]
            self.assertEqual(struct.unpack(">IIBBBBB", encoded[16:16 + r_ihdr])[:4], (4, 3, 8, 2))
            r_idat_off = 16 + r_ihdr + 4
            r_idat_len = struct.unpack(">I", encoded[r_idat_off:r_idat_off + 4])[0]
            r_rows = zlib.decompress(encoded[r_idat_off + 8:r_idat_off + 8 + r_idat_len])
            expected_first = b"\x10\x20\x30" if bottom_up else b"\x80\x40\x20"
            self.assertEqual(r_rows[1:4], expected_first)

    def test_view_capture_pool_offscreen_lru_bypass_eviction_and_worker_thread_pack(self):
        view_capture_pool.cleanup()
        view_capture_pool._closed = view_capture_pool._loading = False
        key = lambda w, h: (7, 1, 70, w, h)  # noqa: E731  One GPU context, window and scene.
        native = SimpleNamespace(gpu_context=lambda: 7, draw_context_enter=lambda allow_init=True: True,
                                 draw_context_exit=lambda: None, set_exit_drain=lambda _drain: None)
        live = patch.dict(sys.modules, {"_bpy": SimpleNamespace(_angelo_live=native)})
        live.start()
        self.addCleanup(live.stop)

        class TrackedOff:
            made = 0

            def __init__(self, w, h):
                TrackedOff.made += 1
                self.id, self.size, self.freed = TrackedOff.made, (w, h), False

            def free(self):
                self.freed = True

        fake_gpu = SimpleNamespace(types=SimpleNamespace(GPUOffScreen=TrackedOff))
        scope = view_capture_pool.draw_context()   # As a capture runs: pooled draws only in a draw scope.
        self.assertTrue(scope.__enter__())
        self.addCleanup(scope.__exit__, None, None, None)
        # Reuse same size across calls.
        o1 = view_capture_pool.acquire_offscreen(fake_gpu, 512, 512, fresh=False, key=key(512, 512))
        view_capture_pool.release_offscreen(o1, 512, 512, fresh=False, key=key(512, 512))
        o1_again = view_capture_pool.acquire_offscreen(fake_gpu, 512, 512, fresh=False, key=key(512, 512))
        self.assertIs(o1, o1_again)
        view_capture_pool.release_offscreen(o1_again, 512, 512, fresh=False, key=key(512, 512))

        # Max 2 sizes in pool: 3rd size evicts oldest.
        o2 = view_capture_pool.acquire_offscreen(fake_gpu, 256, 256, fresh=False, key=key(256, 256))
        view_capture_pool.release_offscreen(o2, 256, 256, fresh=False, key=key(256, 256))
        o3 = view_capture_pool.acquire_offscreen(fake_gpu, 768, 768, fresh=False, key=key(768, 768))
        view_capture_pool.release_offscreen(o3, 768, 768, fresh=False, key=key(768, 768))
        self.assertTrue(o1.freed, "oldest pooled offscreen must be evicted & freed beyond max 2")
        self.assertFalse(o2.freed)
        self.assertFalse(o3.freed)

        # fresh=True bypasses pool and frees immediately.
        ofresh = view_capture_pool.acquire_offscreen(fake_gpu, 768, 768, fresh=True)
        self.assertIsNot(ofresh, o3)
        view_capture_pool.release_offscreen(ofresh, 768, 768, fresh=True)
        self.assertTrue(ofresh.freed)

        # Persistent PNG pool runs encode_png (including pack_rgb_scanlines) off main thread.
        p1, p2 = view_capture_pool.png_pool(), view_capture_pool.png_pool()
        self.assertIs(p1, p2)
        main_tid = threading.get_ident()
        worker_tid = p1.submit(lambda: threading.get_ident()).result()
        self.assertNotEqual(worker_tid, main_tid)
        png = p1.submit(view_png.encode_png, b"\x10\x20\x30\xff" * 16, 4, 4, bottom_up=True).result()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

        view_capture_pool.cleanup()
        self.assertTrue(o2.freed and o3.freed)

    def test_native_framing_points_contract_and_cpp_source_invariants(self):
        # Verify native_framing_points bridge unpacks float64 buffer cleanly.
        pts = struct.pack("<6d", 0.0, 0.0, 0.0, 2.0, 4.0, 6.0)
        fake_bpy = SimpleNamespace(_angelo_live=SimpleNamespace(
            framing_points=lambda _dg, _vl, _u, _m: (pts, 2, False, {11})))
        layer = SimpleNamespace(depsgraph=object())
        with patch.dict(sys.modules, {"_bpy": fake_bpy}):
            res = view_capture_pool.native_framing_points(layer, {11}, 50000)
        self.assertEqual(res, (pts, 2, False, {11}))

        # Verify C++ source contracts & zero banned legacy branding across all Wave 4 files.
        fp_src = (ROOT / "source/blender/python/intern/bpy_angelo_fingerprint.cc").read_text(encoding="utf-8")
        self.assertNotIn("PyC_RNA_AsPointer", fp_src)
        for name in ('"program_closure_digest"', '"check_custom_links"', '"check_stage_isolation"'):
            self.assertIn(name, fp_src)
        read_src = (ROOT / "source/blender/python/intern/bpy_angelo_read.cc").read_text(encoding="utf-8")
        for name in ('"scene_pass_capture"', '"scene_check_snapshot"'):
            self.assertIn(name, read_src)
        live_src = (ROOT / "source/blender/python/intern/bpy_angelo_live.cc").read_text(encoding="utf-8")
        self.assertIn('"framing_points"', live_src)


if __name__ == "__main__":
    unittest.main()
