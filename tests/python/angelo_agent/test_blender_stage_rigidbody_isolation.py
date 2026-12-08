# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Program staging and Bake Maps check copies never join live Rigid Body World collections or outdate caches.

Build prerequisite: requires a full-feature build compiled with Bullet physics (``WITH_BULLET`` /
``bpy.app.build_options.bullet``). Builds without Bullet have no Rigid Body World to test (mirrors the
``#ifdef WITH_BULLET`` gate in ``angelo_stage_links_test.cc``).

Exercises inside real headless Blender (``--background --factory-startup --disable-autoexec``):
1. Production admission & library-override refusal (default production store, ``store=None``):
   - Native reader (``bpy_angelo_read.cc``) routes rigid bodies/constraints to ``scene_fingerprints.py``,
     which withholds exact revisions (``physics_or_particle_dependency``); assert the production store
     refuses binding either object before staging while leaving the live RBW cache and collections untouched.
   - Link a collection containing an unanimated Empty, create a local hierarchy library override, confirm the
     production store emits an exact revision for the override, and assert ``object_duplicate`` in BOTH
     ``PREVIEW`` and ``APPLY`` refuses at binding (``UNSUPPORTED``) before staging or approval.
2. Backend isolation coverage via ``RigidBodyTestStore`` (unbaked simulated cache & held-out baked cache):
   - Active/passive rigid bodies and rigid-body constraints bound in ``read_set`` and ``write_set`` leave
     live point-cache flags, RBW object/constraint collections, and baked frame transforms byte-identical
     across commit, clean cancel (verifying the cancel return dict has zero cleanup warnings), and
     ``CHECK_FAILED`` refusal.
3. Class coverage, mid-stage kernel coverage, Main ownership guard, and Bake Maps check isolation:
   - Direct ``_angelo_stage.copy_isolated`` and ``copy_plain`` checks, plus ``bpy.data.temp_data()`` refusal.
   - Mid-stage execution of ``object_duplicate``, ``batch``, and ``mesh_separate`` on rigid-body objects,
     asserting each kernel routes through ``stage_copy.copy_isolated`` (reverting any one fails) and keeps
     copies strictly inside ``stage.collection``.
   - ``bake_check_host.Pictures._setup()`` on a UV-mapped rigid-body prop leaves a baked RBW cache and
     collections byte-identical during setup and after ``close()``.

No provider, account, or network. Writes ``results.json`` under ``ANGELO_QA_DIR``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import tempfile
import traceback
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-stage-rigidbody-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
try:
    from angelo_agent import native_programs as native, scene_queries as queries
except ImportError:
    sys.path.insert(0, str(ROOT / "scripts/addons_core"))
    from angelo_agent import native_programs as native, scene_queries as queries
from angelo_agent.program_jobs import ProgramError  # noqa: E402
from angelo_agent.refusal_codes import refusal_code  # noqa: E402
from angelo_agent.scene_read_values import SceneQueryError  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, no_stages  # noqa: E402

report = {
    "checks": {}, "observed": {}, "paid_requests": 0,
    "binary_path": bpy.app.binary_path, "version": bpy.app.version_string,
}


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report["observed"][name] = detail


class RigidBodyTestStore:
    """Backend-coverage revision store for rigid-body staging tests.

    In production, ``bpy_angelo_read.cc`` sends rigid-body and rigid-body-constraint objects to
    ``scene_fingerprints.py``, which withholds an exact revision (``physics_or_particle_dependency``), so
    production admission refuses them before staging (asserted in ``case_production_admission_and_overrides``).
    This injected store supplies deterministic revisions for RB objects so the full backend
    ``bind -> create_stage -> apply -> commit/cancel/refusal`` pipeline is exercised end to end.
    """

    def resolve_object(self, win, handle):
        return queries.resolve_object(win, handle)

    def object_revision(self, win, obj):
        if getattr(obj, "rigid_body", None) is not None or getattr(obj, "rigid_body_constraint", None) is not None:
            payload = "%d:%s:%r:%r:%r" % (
                int(obj.session_uid), obj.name, tuple(round(v, 5) for v in obj.location),
                obj.hide_viewport, obj.hide_render,
            )
            return hashlib.blake2b(payload.encode("utf-8"), digest_size=32).hexdigest()
        return queries.object_revision(win, obj)


STORE = RigidBodyTestStore()


def settle(job):
    for _ in range(400):
        res = job.poll()
        if res.get("final") or res.get("ready_to_commit"):
            return res
    raise AssertionError("cooperative native program did not settle")


def collection_members(coll):
    if coll is None:
        return None
    return [(int(o.session_uid), o.name) for o in coll.objects]


def rbw_snapshot(scene, extra_collections=()):
    rbw = scene.rigidbody_world
    pc = rbw.point_cache
    flags = {
        prop.identifier: getattr(pc, prop.identifier)
        for prop in pc.bl_rna.properties
        if prop.identifier.startswith("is_") or prop.identifier in ("frame_start", "frame_end", "info")
    }
    snap = {
        "cache": flags,
        "rbw_collection": collection_members(rbw.collection),
        "rbw_constraints": collection_members(rbw.constraints),
        "effector_collection": collection_members(rbw.effector_weights.collection) if rbw.effector_weights else None,
    }
    if extra_collections:
        snap["extra"] = {name: collection_members(coll) for name, coll in extra_collections}
    return snap


def _clean_cancel(outcome):
    return (
        outcome.get("ready_before_cancel") is True
        and outcome.get("status") == "cancelled"
        and outcome.get("cancelled") is True
        and outcome.get("scene_changed") is False
        and outcome.get("partial_changes_possible") is False
        and not outcome.get("cleanup_warning")
        and not outcome.get("cleanup_error")
        and not outcome.get("cleanup_pending")
    )


def _check_failed_refusal(outcome):
    return (
        not outcome.get("ready_to_commit")
        and outcome.get("status") == "failed"
        and outcome.get("error_code") == "CHECK_FAILED"
        and not outcome.get("cleanup_warning")
        and not outcome.get("cleanup_error")
    )


def build_rb_scene(*, bake=False, with_extras=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    if not hasattr(bpy.types, "ANGELO_OT_program_qa_commit"):
        bpy.utils.register_class(commit_operator(report))
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    scene.frame_start = 1
    scene.frame_end = 15
    scene.frame_set(1)

    bpy.ops.mesh.primitive_plane_add(size=10.0, location=(0.0, 0.0, 0.0))
    floor = bpy.context.active_object
    floor.name = "Floor"

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 5.0))
    faller = bpy.context.active_object
    faller.name = "RBFaller"

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.5, 0.0, 3.0))
    anchored = bpy.context.active_object
    anchored.name = "RBAnchored"

    bpy.ops.object.empty_add(location=(2.5, 0.0, 1.5))
    constraint = bpy.context.active_object
    constraint.name = "RBCon"

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-4.0, 0.0, 0.5))
    other = bpy.context.active_object
    other.name = "Other"

    bpy.ops.rigidbody.world_add()
    rbw = scene.rigidbody_world
    rbw.point_cache.frame_start = 1
    rbw.point_cache.frame_end = 15

    window.view_layer.objects.active = floor
    bpy.ops.rigidbody.object_add(type="PASSIVE")
    window.view_layer.objects.active = faller
    bpy.ops.rigidbody.object_add(type="ACTIVE")
    window.view_layer.objects.active = anchored
    bpy.ops.rigidbody.object_add(type="ACTIVE")
    window.view_layer.objects.active = constraint
    bpy.ops.rigidbody.constraint_add(type="FIXED")
    constraint.rigid_body_constraint.object1 = anchored
    constraint.rigid_body_constraint.object2 = floor

    extras = {}
    if with_extras:
        # Two disconnected cube islands on one rigid-body mesh for mesh_separate kernel coverage.
        bpy.ops.mesh.primitive_cube_add(size=0.6, location=(5.0, 0.0, 4.0))
        two_part = bpy.context.active_object
        two_part.name = "TwoPartRB"
        bm = bmesh.new()
        bm.from_mesh(two_part.data)
        bmesh.ops.create_cube(bm, size=0.6, matrix=Matrix.Translation((1.5, 0.0, 0.0)))
        bm.to_mesh(two_part.data)
        two_part.data.update()
        bm.free()
        window.view_layer.objects.active = two_part
        bpy.ops.rigidbody.object_add(type="ACTIVE")

        eff_coll = bpy.data.collections.new("Effectors")
        scene.collection.children.link(eff_coll)
        bpy.ops.object.effector_add(type="WIND", location=(0.0, -3.0, 2.0))
        wind = bpy.context.active_object
        wind.name = "WindField"
        eff_coll.objects.link(wind)
        rbw.effector_weights.collection = eff_coll

        lit_coll = bpy.data.collections.new("LitGroup")
        lit_coll.objects.link(faller)
        shadow_coll = bpy.data.collections.new("ShadowGroup")
        shadow_coll.objects.link(floor)
        bpy.ops.object.light_add(type="POINT", location=(0.0, 0.0, 8.0))
        light = bpy.context.active_object
        light.name = "KeyLight"
        light.light_linking.receiver_collection = lit_coll
        light.light_linking.blocker_collection = shadow_coll
        extras = {
            "two_part": two_part, "wind": wind, "light": light,
            "extra_collections": (("Effectors", eff_coll), ("LitGroup", lit_coll), ("ShadowGroup", shadow_coll)),
        }

    if bake:
        with bpy.context.temp_override(scene=scene, point_cache=rbw.point_cache):
            bpy.ops.ptcache.bake(bake=True)
        scene.frame_set(10)
    else:
        for frame in range(1, 6):
            scene.frame_set(frame)
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="RB baseline")
    queries.invalidate()
    return window, scene, {"floor": floor, "faller": faller, "anchored": anchored, "con": constraint, "other": other, **extras}


def binding_for(window, obj):
    return {"handle": queries.object_handle(obj), "revision": STORE.object_revision(window, obj)}


def run_program(window, *, reads=(), writes=(), operations=(), expected_checks=(), action="commit"):
    args = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [binding_for(window, obj) for obj in reads],
        "write_set": [binding_for(window, obj) for obj in writes],
        "operations": list(operations),
        "expected_checks": list(expected_checks),
    })
    job = native.begin(window, "angelo_scene_program", args, store=STORE)
    staged = settle(job)
    during = rbw_snapshot(window.scene)
    if action == "commit":
        if staged.get("ready_to_commit"):
            bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
            outcome = dict(job.result or {})
        else:
            outcome = dict(staged)
    elif action == "cancel":
        cancelled = job.cancel()
        outcome = {"ready_before_cancel": bool(staged.get("ready_to_commit")), **dict(cancelled or {})}
    else:
        outcome = dict(staged)
    after = rbw_snapshot(window.scene)
    return outcome, during, after


def _run_with_stage_spy(window, args):
    """Run native.precondition() and begin/settle while counting BlenderProgramBackend.create_stage calls."""
    precond_err = None
    try:
        native.precondition(window, "angelo_scene_program", args)
    except Exception as exc:
        precond_err = exc
    calls = []
    real_create = native.BlenderProgramBackend.create_stage

    def spy_create(self, binding):
        calls.append(len(binding.get("handles", ())))
        return real_create(self, binding)

    native.BlenderProgramBackend.create_stage = spy_create
    try:
        job = native.begin(window, "angelo_scene_program", args)  # Default production store!
        outcome = settle(job)
    finally:
        native.BlenderProgramBackend.create_stage = real_create
    return precond_err, outcome, len(calls)


def case_production_admission_and_overrides():
    # 1. Production store withholds exact revisions for rigid bodies & constraints and refuses binding before staging.
    window, scene, objs = build_rb_scene(bake=True)
    before = rbw_snapshot(scene)
    for label, key in (("rigid_body", "faller"), ("rigid_body_constraint", "con")):
        target = objs[key]
        reason = ""
        try:
            queries.object_revision(window, target)
        except SceneQueryError as exc:
            reason = str(exc)
        check("prod_revision_withheld_%s" % label, "physics_or_particle_dependency" in reason, {"reason": reason})

        handle = queries.object_handle(target)
        args = validate_call("angelo_scene_program", {
            "mode": "APPLY",
            "read_set": [{"handle": handle, "revision": "0" * 64}] if key == "con" else [],
            "write_set": [{"handle": handle, "revision": "0" * 64}] if key == "faller" else [],
            "operations": [{"kind": "object_rename", "target": handle, "parameters": {"name": "Blocked"}}
                           if key == "faller" else
                           {"kind": "object_duplicate", "target": None,
                            "parameters": {"source": handle, "alias": "blocked_dup", "linked": False}}],
        })
        precond_err, outcome, stage_calls = _run_with_stage_spy(window, args)
        after = rbw_snapshot(scene)
        check("prod_admission_refuses_%s_before_staging" % label,
              precond_err is not None
              and refusal_code(precond_err) == "UNSUPPORTED"
              and "physics_or_particle_dependency" in str(precond_err)
              and stage_calls == 0
              and not outcome.get("ready_to_commit")
              and outcome.get("status") == "failed"
              and outcome.get("error_code") == "UNSUPPORTED"
              and "physics_or_particle_dependency" in (outcome.get("error") or "")
              and after == before,
              {"precond_err": repr(precond_err), "stage_calls": stage_calls,
               "outcome": outcome, "before": before, "after": after})

    # 2. Library-override hierarchy with unanimated Empty: production store emits a revision, and BOTH PREVIEW
    #    and APPLY refuse object_duplicate at precondition/binding (UNSUPPORTED) without calling create_stage.
    lib_path = str(OUT / "override_fixture.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    col = bpy.data.collections.new("LinkedCol")
    bpy.context.scene.collection.children.link(col)
    emp = bpy.data.objects.new("LinkedEmpty", None)
    col.objects.link(emp)
    bpy.ops.wm.save_as_mainfile(filepath=lib_path)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    if not hasattr(bpy.types, "ANGELO_OT_program_qa_commit"):
        bpy.utils.register_class(commit_operator(report))
    with bpy.data.libraries.load(lib_path, link=True) as (_data_from, data_to):
        data_to.collections = ["LinkedCol"]
    linked_col = data_to.collections[0]
    window = bpy.context.window_manager.windows[0]
    window.scene.collection.children.link(linked_col)
    over_col = linked_col.override_hierarchy_create(window.scene, window.view_layer, do_fully_editable=True)
    over_emp = next(o for o in over_col.objects if o.name.startswith("LinkedEmpty"))
    queries.invalidate()
    prod_rev = queries.object_revision(window, over_emp)
    handle = queries.object_handle(over_emp)
    check("prod_library_override_setup_has_revision",
          over_emp.library is None and over_emp.override_library is not None
          and isinstance(prod_rev, str) and len(prod_rev) > 0,
          {"name": over_emp.name, "rev_len": len(prod_rev) if isinstance(prod_rev, str) else 0})

    for mode in ("PREVIEW", "APPLY"):
        count_before = len(bpy.data.objects)
        args = validate_call("angelo_scene_program", {
            "mode": mode,
            "read_set": [{"handle": handle, "revision": prod_rev}],
            "write_set": [],
            "operations": [{"kind": "object_duplicate", "target": None,
                            "parameters": {"source": handle, "alias": "dup_ov", "linked": False}}],
        })
        precond_err, outcome, stage_calls = _run_with_stage_spy(window, args)
        check("prod_library_override_%s_refused_before_staging" % mode.lower(),
              isinstance(precond_err, ProgramError)
              and precond_err.code == "UNSUPPORTED"
              and stage_calls == 0
              and outcome.get("status") == "failed"
              and outcome.get("error_code") == "UNSUPPORTED"
              and not outcome.get("ready_to_commit")
              and not outcome.get("preview_id")
              and outcome.get("scene_changed") is False
              and len(bpy.data.objects) == count_before,
              {"precond_err": repr(precond_err), "stage_calls": stage_calls,
               "outcome": outcome, "count_before": count_before, "count_after": len(bpy.data.objects)})

    # 3. Make Local of the Empty inside the overridden collection (matches Outliner Data-block -> Make Local,
    #    outliner_tools.cc:1038): object override clears in place while remaining in overridden collection.
    over_emp.make_local()
    bpy.ops.ed.undo_push(message="Make Local Empty baseline")
    queries.invalidate()
    local_rev = queries.object_revision(window, over_emp)
    local_handle = queries.object_handle(over_emp)
    check("prod_make_local_empty_stays_in_overridden_collection",
          over_emp.library is None and over_emp.override_library is None
          and over_col.override_library is not None and over_emp in list(over_col.objects)
          and isinstance(local_rev, str) and len(local_rev) > 0,
          {"emp_override": over_emp.override_library is not None,
           "col_override": over_col.override_library is not None,
           "in_col": over_emp in list(over_col.objects)})

    for mode in ("PREVIEW", "APPLY"):
        count_before = len(bpy.data.objects)
        args = validate_call("angelo_scene_program", {
            "mode": mode,
            "read_set": [{"handle": local_handle, "revision": local_rev}],
            "write_set": [],
            "operations": [{"kind": "object_duplicate", "target": None,
                            "parameters": {"source": local_handle, "alias": "dup_ml", "linked": False}}],
        })
        precond_err, outcome, stage_calls = _run_with_stage_spy(window, args)
        check("prod_make_local_overridden_col_%s_refused_before_staging" % mode.lower(),
              isinstance(precond_err, ProgramError)
              and precond_err.code == "UNSUPPORTED"
              and stage_calls == 0
              and outcome.get("status") == "failed"
              and outcome.get("error_code") == "UNSUPPORTED"
              and not outcome.get("ready_to_commit")
              and not outcome.get("preview_id")
              and outcome.get("scene_changed") is False
              and len(bpy.data.objects) == count_before,
              {"precond_err": repr(precond_err), "stage_calls": stage_calls,
               "outcome": outcome, "count_before": count_before, "count_after": len(bpy.data.objects)})

        # Defense in depth: even bypassing bind's check_planned_collections, check_stage/validate_planned_collections
        # refuses BEFORE publishing a preview and BEFORE Apply reaches ready_to_commit or starts live writes.
        real_bind_check = native.check_planned_collections
        native.check_planned_collections = lambda *_a, **_k: None
        try:
            job = native.begin(window, "angelo_scene_program", args)
            staged_outcome = settle(job)
        finally:
            native.check_planned_collections = real_bind_check
        check("prod_make_local_overridden_col_%s_refused_before_publish_or_writes" % mode.lower(),
              staged_outcome.get("status") == "failed"
              and staged_outcome.get("error_code") == "UNSUPPORTED"
              and not staged_outcome.get("ready_to_commit")
              and not staged_outcome.get("preview_id")
              and not staged_outcome.get("mutation_started")
              and staged_outcome.get("scene_changed") is False
              and len(bpy.data.objects) == count_before,
              {"outcome": staged_outcome, "count_before": count_before, "count_after": len(bpy.data.objects)})

    # Positive control: duplicating the Make Local Empty and moving the duplicate into an editable collection
    # succeeds through both PREVIEW -> Accept and APPLY without touching the overridden collection.
    for mode, dup_name in (("PREVIEW", "LocalMovedPrev"), ("APPLY", "LocalMovedApply")):
        queries.invalidate()
        handle_now = queries.object_handle(over_emp)
        rev_now = queries.object_revision(window, over_emp)
        args = validate_call("angelo_scene_program", {
            "mode": mode,
            "read_set": [{"handle": handle_now, "revision": rev_now}],
            "write_set": [],
            "operations": [
                {"kind": "object_duplicate", "target": None,
                 "parameters": {"source": handle_now, "alias": "dup_ok", "name": dup_name, "linked": False}},
                {"kind": "collection_link", "target": "$dup_ok",
                 "parameters": {"collection": "Scene Collection", "mode": "MOVE"}},
            ],
        })
        job = native.begin(window, "angelo_scene_program", args)
        res = settle(job)
        if mode == "PREVIEW":
            preview_id = res.get("preview_id")
            if preview_id:
                acc_args = validate_call("angelo_accept_preview", {"preview_id": preview_id})
                acc_job = native.begin(window, "angelo_accept_preview", acc_args)
                acc_staged = settle(acc_job)
                if acc_staged.get("ready_to_commit"):
                    bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=acc_job.id)
                    final_res = dict(acc_job.result or {})
                else:
                    final_res = dict(acc_staged)
            else:
                final_res = dict(res)
        else:
            if res.get("ready_to_commit"):
                bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
                final_res = dict(job.result or {})
            else:
                final_res = dict(res)
        created = bpy.data.objects.get(dup_name)
        check("prod_make_local_moved_to_editable_%s_commits" % mode.lower(),
              final_res.get("status") == "committed"
              and created is not None
              and tuple(created.users_collection) == (window.scene.collection,)
              and created not in list(over_col.objects),
              {"res": res, "final_res": final_res,
               "colls": [c.name for c in created.users_collection] if created else None})

    # 4. Two existing objects + one newly created collection destination in the same program:
    #    both PREVIEW -> Accept and APPLY resolve the planned collection through the same lookup commit uses.
    for mode, col_name in (("PREVIEW", "PropsPrev"), ("APPLY", "PropsApply")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        if not hasattr(bpy.types, "ANGELO_OT_program_qa_commit"):
            bpy.utils.register_class(commit_operator(report))
        win = bpy.context.window_manager.windows[0]
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
        obj_a = bpy.context.active_object
        obj_a.name = "ExistingA"
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.0, 0.0, 0.0))
        obj_b = bpy.context.active_object
        obj_b.name = "ExistingB"
        win.view_layer.update()
        bpy.ops.ed.undo_push(message="Planned collection reuse baseline")
        queries.invalidate()
        ha, hb = queries.object_handle(obj_a), queries.object_handle(obj_b)
        args = validate_call("angelo_scene_program", {
            "mode": mode,
            "read_set": [],
            "write_set": [
                {"handle": ha, "revision": queries.object_revision(win, obj_a)},
                {"handle": hb, "revision": queries.object_revision(win, obj_b)},
            ],
            "operations": [
                {"kind": "collection_link", "target": ha,
                 "parameters": {"collection": col_name, "mode": "MOVE", "create": True}},
                {"kind": "collection_link", "target": hb,
                 "parameters": {"collection": col_name, "mode": "LINK", "create": False}},
            ],
        })
        job = native.begin(win, "angelo_scene_program", args)
        res = settle(job)
        if mode == "PREVIEW":
            preview_id = res.get("preview_id")
            if preview_id:
                acc_args = validate_call("angelo_accept_preview", {"preview_id": preview_id})
                acc_job = native.begin(win, "angelo_accept_preview", acc_args)
                acc_staged = settle(acc_job)
                if acc_staged.get("ready_to_commit"):
                    bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=acc_job.id)
                    final_res = dict(acc_job.result or {})
                else:
                    final_res = dict(acc_staged)
            else:
                final_res = dict(res)
        else:
            if res.get("ready_to_commit"):
                bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
                final_res = dict(job.result or {})
            else:
                final_res = dict(res)
        created_col = bpy.data.collections.get(col_name)
        a_cols = sorted(c.name for c in obj_a.users_collection)
        b_cols = sorted(c.name for c in obj_b.users_collection)
        check("prod_two_existing_objects_reuse_created_collection_%s" % mode.lower(),
              final_res.get("status") == "committed"
              and created_col is not None
              and a_cols == [col_name]
              and b_cols == sorted(["Scene Collection", col_name]),
              {"res": res, "final_res": final_res, "a_cols": a_cols, "b_cols": b_cols})

    # 5. Linked scene + planned collection creation: master collection is validated as the parent of every
    #    planned creation before staging, before Preview publishes, and again before live writes.
    linked_scene_path = str(OUT / "linked_scene_fixture.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.name = "LinkedScene"
    bpy.ops.wm.save_as_mainfile(filepath=linked_scene_path)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    if not hasattr(bpy.types, "ANGELO_OT_program_qa_commit"):
        bpy.utils.register_class(commit_operator(report))
    with bpy.data.libraries.load(linked_scene_path, link=True) as (_df, data_to):
        data_to.scenes = ["LinkedScene"]
    linked_scene = data_to.scenes[0]
    win = bpy.context.window_manager.windows[0]
    win.scene = linked_scene
    queries.invalidate()
    check("prod_linked_scene_setup", linked_scene.library is not None and not linked_scene.is_editable)

    for mode in ("PREVIEW", "APPLY"):
        col_name = "LinkedNewCol_" + mode
        args = validate_call("angelo_scene_program", {
            "mode": mode,
            "read_set": [],
            "write_set": [],
            "operations": [
                {"kind": "create_primitive", "target": None,
                 "parameters": {"primitive": "CUBE", "name": "LinkedBox_" + mode, "alias": "box",
                                "size": 1.0, "location": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}},
                {"kind": "collection_link", "target": "$box",
                 "parameters": {"collection": col_name, "mode": "MOVE", "create": True}},
            ],
        })
        precond_err, outcome, stage_calls = _run_with_stage_spy(win, args)
        check("prod_linked_scene_planned_creation_%s_refused_before_staging" % mode.lower(),
              isinstance(precond_err, ProgramError)
              and precond_err.code == "UNSUPPORTED"
              and stage_calls == 0
              and outcome.get("status") == "failed"
              and outcome.get("error_code") == "UNSUPPORTED"
              and not outcome.get("preview_id")
              and not outcome.get("ready_to_commit")
              and bpy.data.collections.get(col_name) is None,
              {"precond_err": repr(precond_err), "stage_calls": stage_calls, "outcome": outcome})

        # Defense in depth: even bypassing bind's check_planned_collections, staging and check_stage refuse
        # before Preview publishes and before Apply reaches live writes.
        real_bind_check = native.check_planned_collections
        native.check_planned_collections = lambda *_a, **_k: None
        try:
            job = native.begin(win, "angelo_scene_program", args)
            staged_outcome = settle(job)
        finally:
            native.check_planned_collections = real_bind_check
        check("prod_linked_scene_planned_creation_%s_refused_before_publish_or_writes" % mode.lower(),
              staged_outcome.get("status") == "failed"
              and staged_outcome.get("error_code") == "UNSUPPORTED"
              and not staged_outcome.get("preview_id")
              and not staged_outcome.get("ready_to_commit")
              and not staged_outcome.get("mutation_started")
              and bpy.data.collections.get(col_name) is None,
              {"outcome": staged_outcome})


def case_unbaked_simulated():
    # 1a: read_set RB objects (active, passive, constraint) + write_set Other -> commit
    window, scene, objs = build_rb_scene(bake=False)
    before = rbw_snapshot(scene)
    check("unbaked_initial_cache_valid", not before["cache"]["is_outdated"] and not before["cache"]["is_baked"], before)
    outcome, during, after = run_program(
        window,
        reads=(objs["faller"], objs["anchored"], objs["floor"], objs["con"]),
        writes=(objs["other"],),
        operations=[{"kind": "transform", "target": queries.object_handle(objs["other"]),
                     "parameters": {"location": [-2.0, 1.0, 0.5]}}],
        action="commit",
    )
    check("unbaked_commit_readset_succeeds", outcome.get("status") == "committed", outcome)
    check("unbaked_commit_readset_during_unchanged", during == before, {"before": before, "during": during})
    check("unbaked_commit_readset_after_unchanged", after == before, {"before": before, "after": after})

    # 1b: write_set RB object bound alongside Other (only Other modified) -> commit leaves cache & RBW byte-identical
    window, scene, objs = build_rb_scene(bake=False)
    before = rbw_snapshot(scene)
    outcome, during, after = run_program(
        window,
        reads=(objs["anchored"], objs["floor"], objs["con"]),
        writes=(objs["faller"], objs["other"]),
        operations=[{"kind": "transform", "target": queries.object_handle(objs["other"]),
                     "parameters": {"location": [-1.5, -1.0, 0.5]}}],
        action="commit",
    )
    check("unbaked_commit_writeset_untouched_succeeds", outcome.get("status") == "committed", outcome)
    check("unbaked_commit_writeset_untouched_during_unchanged", during == before, {"before": before, "during": during})
    check("unbaked_commit_writeset_untouched_after_unchanged", after == before, {"before": before, "after": after})

    # 1b2: write_set RB object legitimately edited (object_rename) -> staging leaves cache & RBW untouched;
    # commit renames live RB object without leaking any staged copy into RBW collections.
    window, scene, objs = build_rb_scene(bake=False)
    before = rbw_snapshot(scene)
    outcome, during, after = run_program(
        window,
        reads=(objs["floor"],),
        writes=(objs["faller"],),
        operations=[{"kind": "object_rename", "target": queries.object_handle(objs["faller"]),
                     "parameters": {"name": "RBFallerRenamed"}}],
        action="commit",
    )
    check("unbaked_commit_rename_succeeds", outcome.get("status") == "committed", outcome)
    check("unbaked_commit_rename_during_unchanged", during == before, {"before": before, "during": during})
    check("unbaked_commit_rename_rbw_uids_unchanged",
          [u for u, _ in after["rbw_collection"]] == [u for u, _ in before["rbw_collection"]]
          and after["rbw_constraints"] == before["rbw_constraints"]
          and any(n == "RBFallerRenamed" for _, n in after["rbw_collection"]),
          {"before": before, "after": after})

    # 1c: write_set RB transform -> cancel (verify actual cancel result has zero cleanup warnings)
    window, scene, objs = build_rb_scene(bake=False)
    before = rbw_snapshot(scene)
    loc_before = tuple(objs["faller"].location)
    outcome, during, after = run_program(
        window,
        reads=(objs["floor"], objs["anchored"], objs["con"]),
        writes=(objs["faller"],),
        operations=[{"kind": "transform", "target": queries.object_handle(objs["faller"]),
                     "parameters": {"location": [9.0, 9.0, 9.0]}}],
        action="cancel",
    )
    check("unbaked_cancel_clean_without_warnings", _clean_cancel(outcome), outcome)
    check("unbaked_cancel_during_unchanged", during == before, {"before": before, "during": during})
    check("unbaked_cancel_after_unchanged", after == before and tuple(objs["faller"].location) == loc_before,
          {"before": before, "after": after})

    # 1d: refusal via failing expected_checks (must report CHECK_FAILED)
    window, scene, objs = build_rb_scene(bake=False)
    before = rbw_snapshot(scene)
    outcome, during, after = run_program(
        window,
        reads=(objs["floor"], objs["con"], objs["anchored"]),
        writes=(objs["faller"],),
        operations=[{"kind": "transform", "target": queries.object_handle(objs["faller"]),
                     "parameters": {"location": [8.0, 0.0, 5.0]}}],
        expected_checks=[{"kind": "object_name", "target": queries.object_handle(objs["faller"]),
                          "expected": "DefinitelyWrongName"}],
        action="refuse",
    )
    check("unbaked_refusal_check_failed", _check_failed_refusal(outcome), outcome)
    check("unbaked_refusal_during_unchanged", during == before, {"before": before, "during": during})
    check("unbaked_refusal_after_unchanged", after == before, {"before": before, "after": after})


def _baked_z_samples(window, scene, obj):
    saved = scene.frame_current
    samples = {}
    for frame in (1, 5, 12):
        scene.frame_set(frame)
        window.view_layer.update()
        samples[frame] = round(float(obj.matrix_world.translation.z), 5)
    scene.frame_set(saved)
    window.view_layer.update()
    return samples


def case_held_out_baked():
    for mode in ("commit", "cancel", "refuse"):
        window, scene, objs = build_rb_scene(bake=True)
        before = rbw_snapshot(scene)
        z_before = _baked_z_samples(window, scene, objs["faller"])
        check("baked_%s_setup_is_baked_and_fell" % mode,
              before["cache"]["is_baked"] is True and before["cache"]["is_outdated"] is False
              and z_before[12] < z_before[1] - 0.5,
              {"before": before, "z_before": z_before})
        if mode == "commit":
            outcome, during, after = run_program(
                window,
                reads=(objs["anchored"], objs["floor"], objs["con"]),
                writes=(objs["faller"], objs["other"]),
                operations=[{"kind": "transform", "target": queries.object_handle(objs["other"]),
                             "parameters": {"location": [-1.0, 2.0, 0.5]}}],
                action="commit",
            )
            ok_outcome = outcome.get("status") == "committed"
        elif mode == "cancel":
            outcome, during, after = run_program(
                window,
                reads=(objs["floor"], objs["anchored"], objs["con"]),
                writes=(objs["faller"],),
                operations=[{"kind": "transform", "target": queries.object_handle(objs["faller"]),
                             "parameters": {"location": [7.0, 7.0, 7.0]}}],
                action="cancel",
            )
            ok_outcome = _clean_cancel(outcome)
        else:
            outcome, during, after = run_program(
                window,
                reads=(objs["floor"], objs["anchored"], objs["con"]),
                writes=(objs["faller"],),
                operations=[{"kind": "transform", "target": queries.object_handle(objs["faller"]),
                             "parameters": {"location": [7.0, 7.0, 7.0]}}],
                expected_checks=[{"kind": "object_name", "target": queries.object_handle(objs["faller"]),
                                  "expected": "NeverMatches"}],
                action="refuse",
            )
            ok_outcome = _check_failed_refusal(outcome)
        z_after = _baked_z_samples(window, scene, objs["faller"])
        check("baked_%s_outcome" % mode, ok_outcome, outcome)
        check("baked_%s_during_unchanged" % mode, during == before, {"before": before, "during": during})
        check("baked_%s_after_unchanged" % mode,
              after == before and after["cache"]["is_baked"] is True and after["cache"]["is_outdated"] is False,
              {"before": before, "after": after})
        check("baked_%s_transforms_intact" % mode,
              all(abs(z_after[f] - z_before[f]) < 1e-4 for f in z_before),
              {"before": z_before, "after": z_after})


def case_class_live_collections_and_mid_stage():
    from _bpy import _angelo_stage
    from angelo_agent import stage_copy
    window, scene, objs = build_rb_scene(bake=True, with_extras=True)
    extra_colls = objs["extra_collections"]
    before = rbw_snapshot(scene, extra_colls)

    # Direct native API proof: copy_isolated and copy_plain never join live RBW collections or outdate cache.
    for fn_name in ("copy_isolated", "copy_plain"):
        fn = getattr(_angelo_stage, fn_name, None)
        check("native_%s_available" % fn_name, callable(fn))
        if callable(fn):
            made = []
            for key in ("faller", "floor", "con", "wind"):
                dup = fn(objs[key])
                made.append((key, dup))
            clean_members = all(dup is not None and dup.users == 0 and len(dup.users_collection) == 0 for _, dup in made)
            rb_preserved = (made[0][1].rigid_body is not None and made[1][1].rigid_body is not None
                            and made[2][1].rigid_body_constraint is not None)
            snap_mid = rbw_snapshot(scene, extra_colls)
            for _, dup in made:
                bpy.data.objects.remove(dup, do_unlink=True)
            snap_post = rbw_snapshot(scene, extra_colls)
            check("native_%s_isolated_and_cache_unchanged" % fn_name,
                  clean_members and rb_preserved and snap_mid == before and snap_post == before,
                  {"clean_members": clean_members, "rb_preserved": rb_preserved,
                   "before": before, "mid": snap_mid, "post": snap_post})

    # Direct native batch API proof: copy_isolated_batch validates distinct sources once and stays isolated.
    batch_fn = getattr(_angelo_stage, "copy_isolated_batch", None)
    check("native_copy_isolated_batch_available", callable(batch_fn))
    if callable(batch_fn):
        srcs = [objs["faller"], objs["floor"], objs["con"], objs["wind"]]
        made_batch = batch_fn(srcs, 3)
        clean_batch = (isinstance(made_batch, list) and len(made_batch) == 12
                       and all(dup is not None and dup.users == 0 and len(dup.users_collection) == 0 for dup in made_batch))
        rb_order_ok = (clean_batch
                       and all(made_batch[i * 4].rigid_body is not None for i in range(3))
                       and all(made_batch[i * 4 + 2].rigid_body_constraint is not None for i in range(3)))
        snap_mid = rbw_snapshot(scene, extra_colls)
        bpy.data.batch_remove(ids=made_batch)
        snap_post = rbw_snapshot(scene, extra_colls)
        check("native_copy_isolated_batch_isolated_and_cache_unchanged",
              clean_batch and rb_order_ok and snap_mid == before and snap_post == before,
              {"clean_batch": clean_batch, "rb_order_ok": rb_order_ok,
               "before": before, "mid": snap_mid, "post": snap_post})

    # Native G_MAIN ownership guard: IDs created inside bpy.data.temp_data() must be rejected before allocation.
    copy_iso_fn = getattr(_angelo_stage, "copy_isolated", None)
    if callable(copy_iso_fn):
        objects_before = len(bpy.data.objects)
        temp_refused = False
        batch_temp_refused = False
        with bpy.data.temp_data() as temp_data:
            t_mesh = temp_data.meshes.new("TempMesh")
            t_obj = temp_data.objects.new("TempObj", t_mesh)
            try:
                copy_iso_fn(t_obj)
            except ValueError:
                temp_refused = True
            if callable(batch_fn):
                try:
                    batch_fn([objs["faller"], t_obj], 3)
                except ValueError:
                    batch_temp_refused = True
        check("native_copy_isolated_refuses_temp_data",
              temp_refused and batch_temp_refused and len(bpy.data.objects) == objects_before,
              {"temp_refused": temp_refused, "batch_temp_refused": batch_temp_refused,
               "objects_before": objects_before, "objects_after": len(bpy.data.objects)})

    # Live stage inspection: exercise object_duplicate, batch, and mesh_separate kernels while spying on
    # stage_copy.copy_isolated / copy_isolated_batch so reverting any single kernel back to .copy() fails its check.
    backend = native.BlenderProgramBackend(window, store=STORE)
    args = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [binding_for(window, objs["floor"]), binding_for(window, objs["con"]),
                     binding_for(window, objs["anchored"]), binding_for(window, objs["wind"])],
        "write_set": [binding_for(window, objs["faller"]), binding_for(window, objs["two_part"])],
        "operations": [
            {
                "kind": "object_duplicate", "target": None,
                "parameters": {"source": queries.object_handle(objs["faller"]), "alias": "dup_rb", "linked": False},
            },
            {
                "kind": "batch", "target": None,
                "parameters": {
                    "sources": [queries.object_handle(objs["faller"])],
                    "at": [[0.0, 0.0, 5.0], [3.0, 0.0, 5.0], [6.0, 0.0, 5.0]],
                    "linked": False,
                },
            },
            {
                "kind": "mesh_separate",
                "target": queries.object_handle(objs["two_part"]),
                "parameters": {"mode": "LOOSE"},
            },
        ],
    })
    binding = backend.bind(args)
    stage = backend.create_stage(binding)
    real_copy = stage_copy.copy_isolated
    real_batch = stage_copy.copy_isolated_batch
    try:
        stage_only = all(tuple(obj.users_collection) == (stage.collection,) for obj in stage.objects.values())
        snap_created = rbw_snapshot(scene, extra_colls)
        check("live_stage_copies_only_in_stage_collection", stage_only and snap_created == before,
              {"collections": {k: [c.name for c in v.users_collection] for k, v in stage.objects.items()},
               "before": before, "created": snap_created})

        for label, op, expect_batch in (("duplicate", binding["program"]["operations"][0], False),
                                        ("batch", binding["program"]["operations"][1], True),
                                        ("separate", binding["program"]["operations"][2], True)):
            calls, batch_calls = [], []

            def spy_copy(block, track=None, *, reject_override=True):
                calls.append(block.name)
                return real_copy(block, track, reject_override=reject_override)

            def spy_batch(sources, count=1, track=None, *, reject_override=True):
                batch_calls.append(([b.name for b in sources], count))
                return real_batch(sources, count, track, reject_override=reject_override)

            stage_copy.copy_isolated = spy_copy
            stage_copy.copy_isolated_batch = spy_batch
            try:
                backend.apply(stage, op)
            finally:
                stage_copy.copy_isolated = real_copy
                stage_copy.copy_isolated_batch = real_batch
            all_stage_only = all(tuple(o.users_collection) == (stage.collection,) for o in stage.collection.objects)
            snap_applied = rbw_snapshot(scene, extra_colls)
            routed_ok = (len(batch_calls) == 1 and len(calls) == 0) if expect_batch else len(calls) >= 1
            check("live_stage_%s_kernel_isolated" % label,
                  routed_ok and all_stage_only and snap_applied == before,
                  {"copy_isolated_calls": calls, "copy_isolated_batch_calls": batch_calls,
                   "all_stage_only": all_stage_only, "before": before, "applied": snap_applied})
    finally:
        stage_copy.copy_isolated = real_copy
        stage_copy.copy_isolated_batch = real_batch
        backend.discard(stage)
    snap_discarded = rbw_snapshot(scene, extra_colls)
    check("live_stage_discard_unchanged", snap_discarded == before, {"before": before, "discarded": snap_discarded})


def case_bake_check_rigidbody_isolation():
    from angelo_agent import bake_check_host, stage_copy
    window, scene, objs = build_rb_scene(bake=True)
    before = rbw_snapshot(scene)
    z_before = _baked_z_samples(window, scene, objs["faller"])
    baked_mat = bpy.data.materials.new("BakedRBMat")
    baked_mat.use_nodes = True
    seen = []
    real_copy = stage_copy.copy_isolated

    def spy_copy(block, track=None, *, reject_override=True):
        seen.append((block.name, reject_override))
        return real_copy(block, track, reject_override=reject_override)

    pics = bake_check_host.Pictures(objs["faller"], baked_mat, size=32, samples=2, blocking=True)
    stage_copy.copy_isolated = spy_copy
    try:
        pics._setup()
        during = rbw_snapshot(scene)
    finally:
        stage_copy.copy_isolated = real_copy
        pics.close()
    after = rbw_snapshot(scene)
    z_after = _baked_z_samples(window, scene, objs["faller"])
    check("bake_check_uses_copy_isolated",
          len(seen) == 2 and all(name == "RBFaller" and ro is False for name, ro in seen),
          {"seen": seen})
    check("bake_check_during_rbw_and_cache_unchanged", during == before, {"before": before, "during": during})
    check("bake_check_after_rbw_and_cache_unchanged",
          after == before and after["cache"]["is_baked"] is True and after["cache"]["is_outdated"] is False,
          {"before": before, "after": after})
    check("bake_check_baked_transforms_intact",
          all(abs(z_after[f] - z_before[f]) < 1e-4 for f in z_before),
          {"before": z_before, "after": z_after})


def case_cross_scene_planned_collection_collision():
    """MUST 2: Scene B taking a planned local collection name refuses before live writes in Scene A."""
    from angelo_agent import program_commit, program_memberships

    def setup_two_scenes(col_name):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        if not hasattr(bpy.types, "ANGELO_OT_program_qa_commit"):
            bpy.utils.register_class(commit_operator(report))
        win = bpy.context.window_manager.windows[0]
        scene_a = win.scene
        scene_a.name = "SceneA"
        scene_b = bpy.data.scenes.new("SceneB")
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
        cube = bpy.context.active_object
        cube.name = "CubeA"
        win.view_layer.update()
        bpy.ops.ed.undo_push(message="Cross-scene Props baseline")
        queries.invalidate()
        handle = queries.object_handle(cube)
        rev = queries.object_revision(win, cube)
        args = validate_call("angelo_scene_program", {
            "mode": "PREVIEW",
            "read_set": [],
            "write_set": [{"handle": handle, "revision": rev}],
            "operations": [
                {"kind": "transform", "target": handle, "parameters": {"location": [3.0, 0.0, 0.0]}},
                {"kind": "collection_link", "target": handle,
                 "parameters": {"collection": col_name, "mode": "MOVE", "create": True}},
            ],
        })
        job = native.begin(win, "angelo_scene_program", args)
        prev_res = settle(job)
        return win, scene_a, scene_b, cube, prev_res

    # 1. Preview waits in Scene A -> Scene B creates local "Props" -> Accept in Scene A refuses BEFORE
    #    ready_to_commit and BEFORE any live transform write or suffixed collection allocation.
    win, _scene_a, scene_b, cube, prev_res = setup_two_scenes("Props")
    check("cross_scene_preview_published", prev_res.get("status") == "preview" and bool(prev_res.get("preview_id")),
          prev_res)
    col_b = bpy.data.collections.new("Props")
    scene_b.collection.children.link(col_b)

    transform_writes, ensure_calls = [], []
    real_set_transforms = program_commit._set_transforms
    real_ensure = program_memberships.ProgramMembershipMixin._ensure_collection

    def spy_set_transforms(obj, values):
        transform_writes.append((obj.name, list(values["location"])))
        return real_set_transforms(obj, values)

    def spy_ensure(self, name, journal):
        ensure_calls.append(name)
        return real_ensure(self, name, journal)

    program_commit._set_transforms = spy_set_transforms
    program_memberships.ProgramMembershipMixin._ensure_collection = spy_ensure
    try:
        acc_args = validate_call("angelo_accept_preview", {"preview_id": prev_res["preview_id"]})
        acc_job = native.begin(win, "angelo_accept_preview", acc_args)
        acc_staged = settle(acc_job)
        if acc_staged.get("ready_to_commit"):
            bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=acc_job.id)
            acc_final = dict(acc_job.result or {})
        else:
            acc_final = dict(acc_staged)
    finally:
        program_commit._set_transforms = real_set_transforms
        program_memberships.ProgramMembershipMixin._ensure_collection = real_ensure

    check("cross_scene_props_refused_before_live_writes",
          acc_final.get("status") == "failed"
          and acc_final.get("error_code") == "STALE_DEPENDENCY"
          and "NAME_TAKEN" in (acc_final.get("error") or "")
          and "Native commit failed;" not in (acc_final.get("error") or "")
          and not acc_staged.get("ready_to_commit")
          and not acc_final.get("mutation_started")
          and transform_writes == []
          and ensure_calls == []
          and tuple(round(v, 5) for v in cube.location) == (0.0, 0.0, 0.0)
          and [c.name for c in bpy.data.collections if c.name.startswith("Props")] == ["Props"]
          and col_b in list(scene_b.collection.children),
          {"acc_staged": acc_staged, "acc_final": acc_final,
           "transform_writes": transform_writes, "ensure_calls": ensure_calls,
           "cube_loc": tuple(cube.location),
           "props_cols": [c.name for c in bpy.data.collections if c.name.startswith("Props")]})

    # 2. Late race: Scene B creates local "PropsLate" AFTER accept reaches ready_to_commit, right before
    #    commit_operator runs -> final_checks refuses BEFORE live transform writes or rollback.
    win, _scene_a, scene_b, cube, prev_res = setup_two_scenes("PropsLate")
    acc_args = validate_call("angelo_accept_preview", {"preview_id": prev_res["preview_id"]})
    acc_job = native.begin(win, "angelo_accept_preview", acc_args)
    acc_staged = settle(acc_job)
    check("cross_scene_late_race_ready_before_collision", bool(acc_staged.get("ready_to_commit")), acc_staged)
    col_b_late = bpy.data.collections.new("PropsLate")
    scene_b.collection.children.link(col_b_late)

    transform_writes, ensure_calls = [], []
    program_commit._set_transforms = spy_set_transforms
    program_memberships.ProgramMembershipMixin._ensure_collection = spy_ensure
    try:
        bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=acc_job.id)
        late_final = dict(acc_job.result or {})
    finally:
        program_commit._set_transforms = real_set_transforms
        program_memberships.ProgramMembershipMixin._ensure_collection = real_ensure

    check("cross_scene_late_race_refused_in_final_checks_before_live_writes",
          late_final.get("status") == "failed"
          and late_final.get("error_code") == "STALE_DEPENDENCY"
          and "NAME_TAKEN" in (late_final.get("error") or "")
          and "Native commit failed;" not in (late_final.get("error") or "")
          and not late_final.get("mutation_started")
          and transform_writes == []
          and ensure_calls == []
          and tuple(round(v, 5) for v in cube.location) == (0.0, 0.0, 0.0)
          and [c.name for c in bpy.data.collections if c.name.startswith("PropsLate")] == ["PropsLate"],
          {"late_final": late_final, "transform_writes": transform_writes, "ensure_calls": ensure_calls,
           "cube_loc": tuple(cube.location),
           "props_cols": [c.name for c in bpy.data.collections if c.name.startswith("PropsLate")]})

    # 3. Positive control: a LINKED library collection named "PropsLib" in Scene B does not occupy the
    #    local ("PropsLib", None) slot, so Scene A's planned creation commits cleanly.
    lib_path = str(OUT / "linked_props_fixture.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lib_col = bpy.data.collections.new("PropsLib")
    bpy.context.scene.collection.children.link(lib_col)
    bpy.ops.wm.save_as_mainfile(filepath=lib_path)

    win, scene_a, scene_b, cube, prev_res = setup_two_scenes("PropsLib")
    with bpy.data.libraries.load(lib_path, link=True) as (_df, data_to):
        data_to.collections = ["PropsLib"]
    scene_b.collection.children.link(data_to.collections[0])
    acc_args = validate_call("angelo_accept_preview", {"preview_id": prev_res["preview_id"]})
    acc_job = native.begin(win, "angelo_accept_preview", acc_args)
    acc_staged = settle(acc_job)
    if acc_staged.get("ready_to_commit"):
        bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=acc_job.id)
        pos_final = dict(acc_job.result or {})
    else:
        pos_final = dict(acc_staged)
    local_props = bpy.data.collections.get(("PropsLib", None))
    check("cross_scene_linked_same_name_allows_local_creation",
          pos_final.get("status") == "committed"
          and local_props is not None
          and local_props in list(scene_a.collection.children)
          and cube in list(local_props.objects)
          and tuple(round(v, 5) for v in cube.location) == (3.0, 0.0, 0.0),
          {"pos_final": pos_final, "local_props": local_props is not None, "cube_loc": tuple(cube.location)})


def run_all():
    has_bullet = bool(bpy.app.build_options.bullet)
    check("bullet_enabled", has_bullet,
          None if has_bullet else {"prerequisite": "Requires a full-feature build with WITH_BULLET"})
    if not has_bullet:
        return
    for fn in (case_production_admission_and_overrides, case_cross_scene_planned_collection_collision,
               case_unbaked_simulated, case_held_out_baked,
               case_class_live_collections_and_mid_stage, case_bake_check_rigidbody_isolation):
        try:
            fn()
        except Exception:
            report["observed"][fn.__name__ + "_error"] = traceback.format_exc()
            check(fn.__name__ + "_ran", False)
        finally:
            native.cleanup_all()
    check("no_stage_residue", no_stages() and not native.runtime_is_staging())


try:
    run_all()
except Exception:
    report["error"] = traceback.format_exc()
    report["checks"]["top_level_ok"] = False
finally:
    native.cleanup_all()

report["success"] = bool(report["checks"]) and all(report["checks"].values())
(OUT / "results.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
print("ANGELO_STAGE_RIGIDBODY_ISOLATION", json.dumps({"success": report["success"],
      "passed": sum(1 for v in report["checks"].values() if v), "total": len(report["checks"])}), flush=True)
assert report["success"], json.dumps(report, indent=2, default=str)
