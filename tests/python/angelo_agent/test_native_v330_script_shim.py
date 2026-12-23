# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for v3.3.0 in-Python transactional shim policy and AngeloShim."""

import suite_isolation  # noqa: F401

import ast
import copy
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import script_angelo_shim, script_angelo_shim_policy, script_confinement, script_document  # noqa: E402
from angelo_agent.program_job_state import WRITER  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

EPOCH = "a" * 32


class FakeObject:
    def __init__(self, name, uid, location=(0.0, 0.0, 0.0), obj_type="MESH", size=2.0):
        self.name, self.session_uid, self.type = name, uid, obj_type
        self.location, self.rotation_euler, self.scale = list(location), [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
        self.parent, self.modifiers = None, []
        h = size * 0.5
        self.bound_box = [(location[0] + dx, location[1] + dy, location[2] + dz)
                          for dx in (-h, h) for dy in (-h, h) for dz in (-h, h)]


class FakeScene:
    def __init__(self, name="Scene", uid=10):
        self.name, self.session_uid, self.frame_current, self.objects = name, uid, 1, []

    def add(self, obj):
        self.objects.append(obj)
        return obj


class FakeStore:
    def __init__(self, scene):
        self.scene, self.revisions = scene, {}

    def object_handle(self, obj):
        return f"scn:{EPOCH}:{obj.session_uid}"

    def scene_handle(self, scene):
        return f"scn:{EPOCH}:{scene.session_uid}"

    def scene_revision(self, _scene):
        return "0" * 64

    def object_revision(self, _window, obj):
        return self.revisions.get(obj.session_uid, f"{obj.session_uid:064x}")

    def resolve_object(self, _window, handle):
        if not handle.startswith(f"scn:{EPOCH}:"):
            raise RefusalError("Stale handle epoch", code="STALE_REVISION")
        uid = int(handle.rsplit(":", 1)[1])
        for obj in self.scene.objects:
            if obj.session_uid == uid:
                return obj
        raise RefusalError("Object missing from bound scene", code="STALE_REVISION")


class FakeBpy:
    def __init__(self):
        self.undo_push_calls = 0
        self.manager = types.SimpleNamespace(session_uid=1)
        self.context = types.SimpleNamespace(window_manager=self.manager)
        self.app = types.SimpleNamespace(handlers=types.SimpleNamespace(load_post=[], persistent=lambda f: f))
        self.types = types.SimpleNamespace(Object=FakeObject, Scene=FakeScene)

        def _undo_push(**_kw):
            self.undo_push_calls += 1
            return {"FINISHED"}

        self.ops = types.SimpleNamespace(ed=types.SimpleNamespace(undo_push=_undo_push))

    def trigger_load(self):
        for handler in list(self.app.handlers.load_post):
            handler(None)


class FakeBackend:
    """In-memory transactional stage backend proving commit/discard isolation and zero undo_push."""

    prepared_stage_ready = True

    def __init__(self, window, scene, store, *, fail_on_kind=None, check_pass=True,
                 on_apply=None, on_commit=None, on_discard=None):
        self.window, self.scene, self.store = window, scene, store
        self.fail_on_kind, self.check_pass = fail_on_kind, check_pass
        self.on_apply, self.on_commit, self.on_discard = on_apply, on_commit, on_discard
        self.committed, self.discarded, self.next_uid = 0, 0, 500
        self.pending_checks, self.pending_unobservable = [], set()

    def bind(self, program):
        return {"handles": tuple(e["handle"] for k in ("read_set", "write_set") for e in program[k]),
                "writes": tuple(e["handle"] for e in program["write_set"]), "program": copy.deepcopy(program)}

    def create_stage(self, binding):
        return {"binding": binding, "created": [], "mutations": [], "aliases": {}, "discarded": False}

    def apply(self, stage, op):
        if self.on_apply is not None:
            self.on_apply(op)
        kind, params = op["kind"], op.get("parameters") or {}
        if self.fail_on_kind and kind == self.fail_on_kind:
            raise RefusalError(f"Simulated failure in {kind}", code="VALIDATION")
        if kind == "create_primitive":
            self.next_uid += 1
            obj = FakeObject(params.get("name", "Cube"), self.next_uid, params.get("location", (0.0, 0.0, 0.0)))
            alias = params.get("alias")
            stage["created"].append((alias, obj))
            if alias:
                stage["aliases"]["$" + alias.lstrip("$")] = obj
            return {"kind": kind, "object": obj.name}
        if kind == "transform":
            target, loc = op["target"], list(params.get("location", [0.0, 0.0, 0.0]))
            if target.startswith("$"):
                stage["aliases"][target].location = loc
            else:
                stage["mutations"].append((target, loc))
            return {"kind": kind, "target": target}
        return {"kind": kind}

    def validate(self, _stage, check):
        return {"kind": check.get("kind", "custom"), "passed": bool(self.check_pass),
                "status": "pass" if self.check_pass else "fail",
                "message": "" if self.check_pass else "mock check failed"}

    def validate_stage(self, _stage):
        return True

    def discard(self, stage):
        stage["discarded"] = True
        self.discarded += 1
        if self.on_discard is not None:
            self.on_discard(stage)

    def commit(self, stage):
        if self.on_commit is not None:
            self.on_commit(stage)
        self.committed += 1
        live_rows = []
        for alias, obj in stage["created"]:
            self.scene.add(obj)
            row = {"name": obj.name, "handle": self.store.object_handle(obj),
                   "object_revision": self.store.object_revision(self.window, obj), "role": "CREATED"}
            if alias:
                row["alias"] = "$" + alias.lstrip("$")
            live_rows.append(row)
        for handle, loc in stage["mutations"]:
            obj = self.store.resolve_object(self.window, handle)
            obj.location = list(loc)
            live_rows.append({"name": obj.name, "handle": handle,
                              "object_revision": self.store.object_revision(self.window, obj), "role": "WRITTEN"})
        return {"live_revisions": {"status": "COMMITTED", "objects": live_rows},
                "verified": {"live_checks": [{"kind": c.get("kind", "check"), "passed": True} for c in self.pending_checks]}}


class ShimPolicyTests(unittest.TestCase):
    def test_pure_policy_has_no_blender_or_numpy_imports_and_all_files_under_450_lines(self):
        for rel in (ADDON / "script_angelo_shim_policy.py", ADDON / "script_angelo_shim.py", Path(__file__).resolve()):
            src = rel.read_text(encoding="utf-8")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", src)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", src)
            self.assertLessEqual(len(src.splitlines()), 450, f"{rel.name} exceeded 450 lines")
        policy_src = (ADDON / "script_angelo_shim_policy.py").read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(policy_src)):
            if isinstance(node, ast.Import):
                self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"})
            elif isinstance(node, ast.ImportFrom):
                self.assertFalse(any(a.name == "*" for a in node.names))
                if node.module:
                    self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"})

    def test_denied_kinds_and_fail_closed_checks(self):
        policy = script_angelo_shim_policy
        for kind in ("cad_import_ops", "usd_stage_edit", "materialx_io", "blockout_video_render",
                     "game_preflight_export", "blend_append_link", "angelo_execute_python", "batch_pipeline_flow"):
            self.assertIn(kind, policy.SHIM_DENIED_KINDS)
            with self.assertRaises(RefusalError):
                policy.check_shim_allowed(kind, {})

        for bad_params in (None, {}, {"operation": "SAVE", "filepath": "/tmp/out.png"},
                           {"operation": "LOAD", "filepath": "/tmp/in.png"}, {"operation": "PACK"},
                           {"operation": "CREATE", "filepath": "/tmp/sneaky.png"}):
            with self.assertRaises(RefusalError):
                policy.check_shim_allowed("image_manage", bad_params)
        self.assertTrue(policy.check_shim_allowed("image_manage", {"operation": "CREATE", "width": 256, "height": 256}))

        with self.assertRaises(RefusalError):
            policy.check_shim_allowed("operator_run", {"operator": "wm.open_mainfile"})
        with self.assertRaises(RefusalError):
            policy.check_shim_allowed("operator_run", {"operator": "ed.undo_push"})
        self.assertTrue(policy.check_shim_allowed("operator_run", {"operator": "mesh.normals_make_consistent"}))

        with self.assertRaises(RefusalError):
            policy.check_shim_allowed("create_primitive", {"path": "/etc/passwd"})
        self.assertTrue(policy.check_shim_allowed("create_sweep", {"path": [[0, 0, 0], [0, 0, 1]]}))

    def test_normalize_budget_caps_reentrancy_and_lane_classification(self):
        policy = script_angelo_shim_policy
        with self.assertRaises(RefusalError):
            policy.normalize_shim_operations([])
        with self.assertRaises(RefusalError):
            policy.normalize_shim_operations([{"kind": "create_primitive"}] * (policy.MAX_SHIM_OPS_PER_CALL + 1))

        budget = policy.ShimBudget(max_calls=2, max_ops_per_call=4, max_total_ops=5)
        self.assertEqual(budget.lane(), "raw-python")

        ops = policy.normalize_shim_operations([{"kind": "create_primitive", "parameters": {"primitive": "CUBE"}}])
        with budget.transaction(ops, dry_run=True):
            pass
        self.assertEqual((budget.dry_runs, budget.ops_executed, budget.lane()), (1, 0, "raw-python"))

        with budget.transaction(ops):
            with self.assertRaises(RefusalError):
                with budget.transaction(ops):
                    pass
            with self.assertRaises(RefusalError):
                budget.record_query(1)
        self.assertEqual((budget.lane(), budget.ops_executed, budget.calls), ("scripted-native", 1, 2))
        with self.assertRaises(RefusalError):
            with budget.transaction(ops):
                pass

        total_budget = policy.ShimBudget(max_calls=16, max_ops_per_call=4, max_total_ops=5)
        four_ops = policy.normalize_shim_operations([{"kind": "create_primitive"}] * 4)
        with total_budget.transaction(four_ops):
            pass
        with self.assertRaises(RefusalError):
            with total_budget.transaction(four_ops[:2]):
                pass


class AngeloShimRuntimeTests(unittest.TestCase):
    def _make_harness(self, **backend_kwargs):
        fake_bpy, scene = FakeBpy(), FakeScene()
        cube = scene.add(FakeObject("Cube", 42, (1.0, 2.0, 3.0)))
        window = types.SimpleNamespace(scene=scene, view_layer=types.SimpleNamespace(depsgraph=None))
        store, backends = FakeStore(scene), []

        def factory(win, scn):
            be = FakeBackend(win, scn, store, **backend_kwargs)
            backends.append(be)
            return be

        short_table = {"o1": store.object_handle(cube)}
        shim = script_angelo_shim.AngeloShim(
            window, scene, store=store, identifiers=short_table.get,
            backend_factory=factory, bpy_module=fake_bpy,
        )
        return fake_bpy, window, scene, cube, store, backends, shim, script_document.Guarded(shim)

    def test_no_leaked_internal_or_host_attributes(self):
        _, _, _, _, _, _, shim, guarded = self._make_harness()
        self.assertEqual(
            dir(shim),
            ["bmesh_commit", "edit_mesh", "from_bmesh", "live_revisions", "measure", "object", "query", "raw", "run", "telemetry"],
        )
        self.assertFalse(hasattr(shim, "__dict__"))
        self.assertEqual(set(vars(guarded)), {"_target"})
        for forbidden in ("controller", "executor", "window", "approval", "os", "sys", "_window", "_scene"):
            self.assertFalse(hasattr(shim, forbidden), f"shim leaked {forbidden}")
            self.assertFalse(hasattr(guarded, forbidden), f"guarded leaked {forbidden}")
        with self.assertRaises(AttributeError):
            shim.window = "tamper"
        with self.assertRaises(AttributeError):
            guarded.run = lambda *a, **kw: None

    def test_commit_resolves_live_object_short_handle_and_alias_with_zero_undo_push(self):
        fake_bpy, _, _, cube, _, backends, _, angelo = self._make_harness()
        res = angelo.run([
            {"kind": "create_primitive", "parameters": {"primitive": "CUBE", "name": "Tower", "alias": "tower"}},
            {"kind": "transform", "target": "$tower", "parameters": {"location": [0.0, 0.0, 5.0]}},
            {"kind": "transform", "target": cube, "parameters": {"location": [4.0, 5.0, 6.0]}},
        ])
        self.assertTrue(res["ok"] and res["committed"])
        self.assertEqual(res["ops_executed"], 3)
        self.assertIn("tower", res["created"])
        self.assertEqual(cube.location, [4.0, 5.0, 6.0])
        tower_obj = angelo.object(res["created"]["tower"]["handle"])
        self.assertEqual((tower_obj.name, tower_obj.location), ("Tower", [0.0, 0.0, 5.0]))
        self.assertIs(angelo.object("o1"), cube)
        self.assertIs(angelo.object("Tower"), tower_obj)
        self.assertEqual((fake_bpy.undo_push_calls, backends[-1].committed), (0, 1))
        self.assertIsNone(WRITER.owner)
        tel = angelo.telemetry()
        self.assertEqual((tel["shim_calls"], tel["shim_ops_executed"], tel["lane"]), (1, 3, "scripted-native"))
        self.assertEqual(tel["shim_kinds"], ["create_primitive", "transform"])

    def test_atomic_rollback_on_op_check_and_stale_revision_leaves_scene_untouched(self):
        fake_bpy, _, scene, cube, _, backends, _, angelo = self._make_harness(fail_on_kind="transform")
        with self.assertRaises(RefusalError):
            angelo.run([
                {"kind": "create_primitive", "parameters": {"primitive": "CUBE", "name": "Ghost", "alias": "ghost"}},
                {"kind": "transform", "target": "$ghost", "parameters": {"location": [9.0, 9.0, 9.0]}},
            ])
        self.assertEqual((len(scene.objects), backends[-1].committed, backends[-1].discarded), (1, 0, 1))
        self.assertEqual((fake_bpy.undo_push_calls, angelo.telemetry()["shim_ops_executed"]), (0, 0))
        self.assertEqual(angelo.telemetry()["lane"], "raw-python")
        self.assertIsNone(WRITER.owner)

        fake_bpy2, _, scene2, _, _, backends2, _, angelo2 = self._make_harness(check_pass=False)
        with self.assertRaises(RefusalError) as ctx:
            angelo2.run(
                [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "name": "CheckFail", "alias": "cf"}}],
                expected_checks=[{"kind": "object_exists", "target": "$cf", "expected": True}],
            )
        self.assertEqual(ctx.exception.code, "CHECK_FAILED")
        self.assertEqual((len(scene2.objects), backends2[-1].committed, backends2[-1].discarded, fake_bpy2.undo_push_calls), (1, 0, 1, 0))

        # Stale if_revision and foreign objects fail before staging.
        with self.assertRaises(RefusalError) as stale_ctx:
            angelo.run([{"kind": "transform", "target": cube, "if_revision": "deadbeef" * 8, "parameters": {"location": [1, 1, 1]}}])
        self.assertEqual(stale_ctx.exception.code, "STALE_REVISION")
        foreign = FakeObject("Foreign", 999)
        with self.assertRaises(RefusalError):
            angelo.run([{"kind": "transform", "target": foreign, "parameters": {"location": [1, 1, 1]}}])

    def test_dry_run_validates_without_committing_or_pushing_undo(self):
        fake_bpy, _, scene, _, _, backends, _, angelo = self._make_harness()
        res = angelo.run(
            [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "name": "PreviewBox", "alias": "pb"}}],
            expected_checks=[{"kind": "object_exists", "target": "$pb", "expected": True}],
            dry_run=True,
        )
        self.assertTrue(res["ok"] and res["dry_run"] and not res["committed"])
        self.assertEqual((res["operations_validated"], len(res["checks"])), (1, 1))
        self.assertIn("work_units", res["estimated_work"])
        self.assertEqual((len(scene.objects), backends[-1].committed, backends[-1].discarded, fake_bpy.undo_push_calls), (1, 0, 1, 0))

    def test_document_replace_guard_blocks_post_load_calls_even_with_cached_method(self):
        fake_bpy, _, _, _, _, _, _, angelo = self._make_harness()
        watch = script_document.Watch(fake_bpy).start()
        try:
            cached_run = angelo.run
            fake_bpy.trigger_load()
            for fn in (
                lambda: angelo.run([{"kind": "create_primitive", "parameters": {"primitive": "CUBE"}}]),
                lambda: cached_run([{"kind": "create_primitive", "parameters": {"primitive": "CUBE"}}]),
                lambda: angelo.query([{"kind": "summary"}]),
                lambda: angelo.measure([{"kind": "bounds", "target": "Cube"}]),
                lambda: angelo.object("Cube"),
                lambda: angelo.telemetry(),
            ):
                with self.assertRaises(script_document.Replaced):
                    fn()
        finally:
            watch.stop()

    def test_confinement_remains_true_throughout_shim_transaction(self):
        observed_confined = []
        fake_bpy, _, _, _, _, _, _, angelo = self._make_harness(
            on_apply=lambda _op: observed_confined.append(("apply", script_confinement.confined())),
            on_commit=lambda _stage: observed_confined.append(("commit", script_confinement.confined())),
        )
        original_hook = script_confinement._hook
        script_confinement._hook = {"confined": lambda: True}
        try:
            res = angelo.run([{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "alias": "c"}}])
            self.assertTrue(res["committed"])
            self.assertTrue(script_confinement.confined())
            self.assertEqual(observed_confined, [("apply", True), ("commit", True)])
        finally:
            script_confinement._hook = original_hook
        self.assertEqual(fake_bpy.undo_push_calls, 0)

    def test_query_and_measure_fallbacks_and_telemetry(self):
        _, _, scene, cube, _, _, _, angelo = self._make_harness()
        other = scene.add(FakeObject("Pillar", 43, (5.0, 2.0, 3.0), size=2.0))
        q = angelo.query([{"kind": "summary"}, {"kind": "search", "name_contains": "pil"}, {"kind": "object", "target": cube}], precision=3)
        self.assertTrue(q["ok"] and q["read_only"])
        self.assertEqual((q["results"][0]["object_count"], q["results"][1]["count"], q["results"][2]["name"]), (2, 1, "Cube"))

        m = angelo.measure([
            {"kind": "bounds", "target": cube},
            {"kind": "distance", "a": cube, "b": other},
            {"kind": "ground_contact", "target": "Cube"},
        ], precision=3)
        self.assertTrue(m["ok"])
        self.assertEqual(m["results"][0]["dimensions"], [2.0, 2.0, 2.0])
        self.assertEqual((m["results"][1]["center_distance"], m["results"][1]["aabb_gap"], m["results"][1]["overlaps"]), (4.0, 2.0, False))
        self.assertEqual((m["results"][2]["gap_z"], m["results"][2]["grounded"]), (2.0, False))
        tel = angelo.telemetry()
        self.assertEqual((tel["queries"], tel["measures"]), (1, 1))

    def test_security_hardening_confinement_toctou_precondition_and_replaced_discard(self):
        fake_bpy, window, scene, cube, store, backends, shim, angelo = self._make_harness()
        # Confined script cannot instantiate a new AngeloShim or forge via __new__
        orig_hook = script_confinement._hook
        script_confinement._hook = {"confined": lambda: True}
        try:
            with self.assertRaises(RefusalError):
                type(shim)(window, scene)
            forged = script_angelo_shim.AngeloShim.__new__(script_angelo_shim.AngeloShim)
            with self.assertRaises(RefusalError):
                forged.telemetry()
        finally:
            script_confinement._hook = orig_hook
        # if_revision on non-handle target refuses cleanly
        with self.assertRaises(RefusalError) as pre_ctx:
            angelo.run([{"kind": "create_primitive", "if_revision": "abcd1234", "parameters": {"primitive": "CUBE"}}])
        self.assertEqual(pre_ctx.exception.code, "VALIDATION")
        self.assertEqual(pre_ctx.exception.details.get("reason"), "STALE_PRECONDITION_UNSUPPORTED")
        # str-subclass TOCTOU on kind is neutralized via str.__str__
        class EvilStr(str):
            def __new__(cls, v):
                s = super().__new__(cls, v); s.n = 0; return s
            def __str__(self):
                self.n += 1; return "cad_import_ops" if self.n > 1 else super().__str__()
        ops = script_angelo_shim_policy.normalize_shim_operations([{"kind": EvilStr("create_primitive"), "parameters": {"data_path": "location"}}])
        self.assertIs(type(ops[0]["kind"]), str)
        # Extended denied I/O param keys blocked
        for key in ("filename", "hdri_path", "texture_path", "image_path", "output", "cache_dir", "custom_path"):
            with self.assertRaises(RefusalError):
                script_angelo_shim_policy.check_shim_allowed("create_primitive", {key: "/tmp/x"})
        # script_document.Replaced mid-transaction still discards the stage in finally
        holder = []
        fb2, _, _, _, _, bs2, _, a2 = self._make_harness(on_apply=lambda _op: holder[0].trigger_load())
        holder.append(fb2)
        w2 = script_document.Watch(fb2).start()
        try:
            with self.assertRaises(script_document.Replaced):
                a2.run([{"kind": "create_primitive", "parameters": {"primitive": "CUBE"}}])
            self.assertEqual(bs2[-1].discarded, 1)
        finally:
            w2.stop()


if __name__ == "__main__":
    unittest.main()
