# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-Python transactional native shim injected as ``angelo`` inside reviewed scripts.

Wrapped in ``script_document.Guarded(AngeloShim(window, scene, ...))`` inside
``script_prepare.namespace()``. Runs synchronously on Blender's main thread inside
active confinement without calling ``bpy.ops.ed.undo_push()`` (the outer
``angelo_execute_python`` holds the single Undo restore point). Never exposes
controller, executor, window, approval, or OS internals on any attribute.
"""

from importlib import import_module
import math, threading, weakref
from . import live_target, script_confinement, script_document
from .identifiers import LONG_HANDLE, SHORT_HANDLE
from .program_job_state import WRITER
from .refusal_codes import RefusalError, refusal_code, refusal_details
from .script_angelo_shim_policy import (
    MAX_SHIM_CHECKS_PER_CALL, MAX_SHIM_MEASURE_ITEMS_PER_CALL, MAX_SHIM_QUERY_ITEMS_PER_CALL,
    SHIM_REF_KEYS, ShimBudget, format_commit_result, normalize_shim_operations, round_vec, validate_read_batch,
)
_STATES, _AUTHORIZED = weakref.WeakKeyDictionary(), weakref.WeakSet()
_PUBLIC_METHODS = ("bmesh_commit", "edit_mesh", "from_bmesh", "live_revisions", "measure", "object", "query", "raw", "run", "telemetry")
_JSON_PRIMITIVES = (type(None), bool, int, float, str, list, tuple, dict)


def register_authorized_shim(shim):
    if script_confinement.confined(): raise RefusalError("Cannot register AngeloShim inside a confined script", code="UNSUPPORTED")
    if isinstance(shim, AngeloShim): _AUTHORIZED.add(shim)
    return shim

def _call_windowed(fn, window, arg):
    try: return fn(window, arg)
    except TypeError: return fn(arg)

class _ShimState:
    __slots__ = ("_window_ref", "_scene_ref", "budget", "_short_resolver", "_store",
                 "_backend_factory", "_query_bridge", "_measure_bridge", "_bpy_module", "live_revisions")

    def __init__(self, window, scene, *, budget, identifiers, store,
                 backend_factory, query_bridge, measure_bridge, bpy_module):
        bound_scene = scene if scene is not None else getattr(window, "scene", None)
        self._window_ref, self._scene_ref = live_target.window_ref(window), live_target.scene_ref(bound_scene)
        self.budget = budget if isinstance(budget, ShimBudget) else ShimBudget()
        self._short_resolver = (identifiers if callable(identifiers)
                                else getattr(identifiers, "known_handle", None) if identifiers is not None else None)
        self._store, self._backend_factory = store, backend_factory
        self._query_bridge, self._measure_bridge, self._bpy_module = query_bridge, measure_bridge, bpy_module
        self.live_revisions = {}

    def record_revision(self, handle, revision):
        if isinstance(handle, str) and isinstance(revision, str) and handle and revision:
            self.live_revisions[handle] = revision

    def live_context(self):
        if threading.current_thread() is not threading.main_thread():
            raise RefusalError("angelo shim calls must run on Blender's main thread", code="INTERNAL_ERROR")
        window, scene = self._window_ref(), self._scene_ref()
        if window is None or scene is None:
            raise RefusalError("Bound Blender window or scene is no longer live", code="STALE_CONTEXT")
        return window, scene

    def bpy_module(self):
        if self._bpy_module is not None: return self._bpy_module
        try:
            import bpy; return bpy
        except ImportError: return None

    def store(self):
        if self._store is not None: return self._store
        from . import scene_queries; return scene_queries

    def scene_attr(self, store_name, settings_name, scene):
        fn = getattr(self.store(), store_name, None)
        if fn is not None: return fn(scene)
        from . import scene_settings; return getattr(scene_settings, settings_name)(scene)

    def object_handle(self, obj): return self.store().object_handle(obj)
    def scene_handle(self, scene): return self.scene_attr("scene_handle", "scene_handle", scene)
    def scene_revision(self, scene): return self.scene_attr("scene_revision", "settings_revision", scene)
    def object_revision(self, window, obj): return _call_windowed(self.store().object_revision, window, obj)
    def resolve_handle(self, window, handle): return _call_windowed(self.store().resolve_object, window, handle)

    def expand_short(self, value):
        if not callable(self._short_resolver):
            raise RefusalError("Short handle %r is unavailable; pass a live object, $alias, or scn: handle" % value, code="VALIDATION")
        resolved = self._short_resolver(value)
        if not isinstance(resolved, str) or not LONG_HANDLE.fullmatch(resolved):
            raise RefusalError("Unknown short handle %r in this conversation" % value, code="VALIDATION")
        return resolved

def _require_state(shim):
    script_document.guard()
    if shim not in _AUTHORIZED: raise RefusalError("Unauthorized AngeloShim instance", code="UNSUPPORTED")
    state = _STATES.get(shim)
    if state is None: raise RefusalError("AngeloShim state is unavailable", code="INTERNAL_ERROR")
    return state

def _scene_has_object(scene, obj):
    try:
        uid = getattr(obj, "session_uid", None)
        return any(m is obj or m == obj or (uid is not None and getattr(m, "session_uid", None) == uid) for m in scene.objects)
    except ReferenceError: return False

def _resolve_value(state, scene, value, *, expand_short=False, depth=0):
    if depth > 12:
        raise RefusalError("Nested operation arguments exceed depth limit", code="VALIDATION")
    if isinstance(value, str):
        plain = str.__str__(value)
        return state.expand_short(plain) if expand_short and SHORT_HANDLE.fullmatch(plain) else plain
    if isinstance(value, (type(None), bool, int, float)):
        return value
    if isinstance(value, (list, tuple)):
        return [_resolve_value(state, scene, item, expand_short=expand_short, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        return {(str.__str__(k) if isinstance(k, str) else k): _resolve_value(state, scene, v, expand_short=((str.__str__(k) if isinstance(k, str) else str(k)) in SHIM_REF_KEYS), depth=depth + 1) for k, v in value.items()}
    bpy_types = getattr(state.bpy_module(), "types", None)
    scene_cls, obj_cls = getattr(bpy_types, "Scene", None), getattr(bpy_types, "Object", None)
    try:
        if (scene_cls is not None and isinstance(value, scene_cls)) or value is scene:
            if value != scene and getattr(value, "session_uid", None) != getattr(scene, "session_uid", None):
                raise RefusalError("Scene target must match the bound scene", code="VALIDATION")
            return state.scene_handle(scene)
        if (obj_cls is not None and isinstance(value, obj_cls)) or _scene_has_object(scene, value):
            if not _scene_has_object(scene, value):
                raise RefusalError("Live object target is not in the bound scene", code="STALE_REVISION")
            return state.object_handle(value)
    except ReferenceError as error:
        raise RefusalError("Target object was freed or removed from the scene", code="STALE_REVISION") from error
    raise RefusalError("Unsupported live target value of type %s" % type(value).__name__, code="VALIDATION")

def _resolve_raw_operations(state, scene, operations):
    if not isinstance(operations, (list, tuple)):
        raise RefusalError("operations must be a list of action dicts", code="VALIDATION")
    out = []
    for index, raw in enumerate(operations):
        if not isinstance(raw, dict):
            raise RefusalError("operations[%d] must be a dict" % index, code="VALIDATION")
        out.append({(str.__str__(k) if isinstance(k, str) else k): (
            _resolve_value(state, scene, v, expand_short=True) if k == "target"
            else _resolve_value(state, scene, v, expand_short=False) if k == "parameters" and isinstance(v, dict)
            else str.__str__(v) if k in ("kind", "if_revision") and isinstance(v, str) else v)
            for k, v in raw.items()})
    return out

def _collect_handles(value, out):
    if isinstance(value, str) and LONG_HANDLE.fullmatch(value): out.append(value)
    elif isinstance(value, dict):
        for item in value.values(): _collect_handles(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value: _collect_handles(item, out)

def _op_references(op, catalog_mod):
    kind = op["kind"]
    if catalog_mod is not None and (kind in catalog_mod.VALIDATED_OPERATIONS or kind in catalog_mod.WRAPPED_KINDS):
        return list(catalog_mod.affected_references(op)), list(catalog_mod.written_references(op))
    refs = []
    _collect_handles(op.get("target"), refs)
    _collect_handles(op.get("parameters"), refs)
    written = [op["target"]] if isinstance(op.get("target"), str) and LONG_HANDLE.fullmatch(op["target"]) else []
    return list(dict.fromkeys(refs)), written

def _build_program(state, window, scene, ops, expected_checks):
    checks = []
    if expected_checks is not None:
        if not isinstance(expected_checks, (list, tuple)):
            raise RefusalError("expected_checks must be a list of check dicts", code="VALIDATION")
        if len(expected_checks) > MAX_SHIM_CHECKS_PER_CALL:
            raise RefusalError("angelo.run accepts at most %d expected_checks" % MAX_SHIM_CHECKS_PER_CALL, code="LIMIT_EXCEEDED")
        checks = [_resolve_value(state, scene, item, expand_short=True) for item in expected_checks]
    try: from . import action_catalog as catalog_mod
    except ImportError: catalog_mod = None
    if_revisions, stripped_ops = {}, []
    for op in ops:
        clean = {k: v for k, v in op.items() if k != "if_revision"}
        if "if_revision" in op:
            tgt = clean.get("target")
            if not isinstance(tgt, str) or not LONG_HANDLE.fullmatch(tgt):
                raise RefusalError("if_revision requires a resolved document handle target (STALE_PRECONDITION_UNSUPPORTED)", code="VALIDATION", details={"reason": "STALE_PRECONDITION_UNSUPPORTED"})
            if_revisions.setdefault(tgt, []).append(str.__str__(op["if_revision"]))
        stripped_ops.append(clean)
    reads, writes = [], []
    for op in stripped_ops:
        affected, written = _op_references(op, catalog_mod)
        wset = set(written)
        for ref in affected:
            if isinstance(ref, str) and not ref.startswith("$"):
                (writes if ref in wset else reads).append(ref)
    for check in checks: _collect_handles(check, reads)
    try: scene_h = state.scene_handle(scene)
    except Exception: scene_h = None
    written_set, read_set, write_set, bound_objs = set(writes), [], [], []
    for handle in dict.fromkeys((*writes, *reads)):
        if scene_h is not None and handle == scene_h:
            rev = state.scene_revision(scene)
        else:
            obj = state.resolve_handle(window, handle)
            if obj is None or not _scene_has_object(scene, obj):
                raise RefusalError("Target handle %r is no longer in the bound scene" % handle, code="STALE_REVISION")
            rev = state.object_revision(window, obj)
            bound_objs.append(obj)
        for exp in if_revisions.get(handle, ()):
            if not (rev == exp or (len(exp) >= 8 and rev.startswith(exp))):
                raise RefusalError("Target %s revision changed before execution" % handle, code="STALE_REVISION")
        (write_set if handle in written_set else read_set).append({"handle": handle, "revision": rev})
    if state._backend_factory is None and bound_objs:
        _append_live_dependencies(state, window, scene, bound_objs, read_set, write_set)
    program = {"mode": "APPLY", "read_set": read_set, "write_set": write_set,
               "operations": stripped_ops, "expected_checks": checks}
    return _validate_native_program(program, catalog_mod) if state._backend_factory is None else program

def _append_live_dependencies(state, window, scene, bound_objs, read_set, write_set):
    from .program_admission import undeclared_dependencies
    from .program_spec import MAX_INPUT_OBJECTS
    declared, objects = {e["handle"] for e in (*read_set, *write_set)}, list(bound_objs)
    while len(declared) < MAX_INPUT_OBJECTS:
        added = False
        for dep in undeclared_dependencies(objects):
            if len(declared) >= MAX_INPUT_OBJECTS or not _scene_has_object(scene, dep): continue
            handle = state.object_handle(dep)
            if handle not in declared:
                read_set.append({"handle": handle, "revision": state.object_revision(window, dep)})
                declared.add(handle); objects.append(dep); added = True
        if not added: break

def _validate_native_program(program, catalog_mod):
    from . import program_checks, program_rules, program_spec, validation_spec
    if len(program["operations"]) <= program_spec.MAX_OPERATIONS:
        return program_spec.validate_program("angelo_scene_program", program)
    canonical = [catalog_mod.validate_operation(op) for op in program["operations"]]
    program_rules.check(canonical)
    checks = validation_spec.validate_checks(program["expected_checks"]) if program["expected_checks"] else []
    validated = dict(program, operations=canonical, expected_checks=checks)
    program_checks.admit_obligations(validated)
    return validated

def _estimate_work(operations):
    try:
        from . import action_catalog
        units = sum(int(action_catalog.estimated_work(op).get("work_units", 1))
                    if op["kind"] in action_catalog.VALIDATED_OPERATIONS else 1 for op in operations)
    except Exception: units = len(operations)
    return {"operations": len(operations), "work_units": units}

def _resolve_read_target(state, window, scene, target):
    if isinstance(target, str):
        if SHORT_HANDLE.fullmatch(target): target = state.expand_short(target)
        if LONG_HANDLE.fullmatch(target):
            obj = state.resolve_handle(window, target)
            if obj is None or not _scene_has_object(scene, obj): raise RefusalError("Handle %r is not in the bound scene" % target, code="STALE_REVISION")
            return obj
        if not target.startswith("__angelo_"):
            getter = getattr(scene.objects, "get", None)
            found = getter(target) if callable(getter) else None
            if found is not None and _scene_has_object(scene, found): return found
            for obj in scene.objects:
                if getattr(obj, "name", None) == target: return obj
        raise RefusalError("No live object named %r in the bound scene" % target, code="STALE_REVISION")
    if not isinstance(target, _JSON_PRIMITIVES) and _scene_has_object(scene, target): return target
    raise RefusalError("Invalid target reference %r" % (target,), code="VALIDATION")

def _obj_row(state, obj, precision):
    return {"name": obj.name, "type": getattr(obj, "type", "MESH"), "handle": state.object_handle(obj),
            "location": round_vec(getattr(obj, "location", (0.0, 0.0, 0.0)), precision)}

def _fallback_query(state, window, scene, queries, precision):
    results = []
    for item in queries:
        kind, limit = str(item.get("kind") or item.get("op") or "").lower(), min(int(item.get("limit", 64)), 200)
        if kind in {"summary", "scene_summary", "inspect_scene"}:
            results.append({"kind": kind, "scene": getattr(scene, "name", "Scene"), "frame": getattr(scene, "frame_current", 1),
                            "object_count": len(scene.objects), "objects": [_obj_row(state, o, precision) for o in list(scene.objects)[:limit]]})
        elif kind in {"search", "scene_search"}:
            needle, want_type = str(item.get("name_contains") or item.get("name") or "").lower(), item.get("type")
            matched = [_obj_row(state, o, precision) for o in scene.objects
                       if (not needle or needle in str(getattr(o, "name", "")).lower()) and (not want_type or getattr(o, "type", None) == want_type)][:limit]
            results.append({"kind": kind, "count": len(matched), "objects": matched})
        elif kind in {"object", "detail", "scene_object"}:
            obj = _resolve_read_target(state, window, scene, item.get("target", item.get("object")))
            results.append({**_obj_row(state, obj, precision), "kind": kind,
                            "rotation": round_vec(getattr(obj, "rotation_euler", (0.0, 0.0, 0.0)), precision),
                            "scale": round_vec(getattr(obj, "scale", (1.0, 1.0, 1.0)), precision),
                            "parent": obj.parent.name if getattr(obj, "parent", None) is not None else None,
                            "modifiers": [m.name for m in getattr(obj, "modifiers", ())]})
        elif kind in {"settings", "scene_settings"}:
            results.append({"kind": kind, "scene": getattr(scene, "name", "Scene"),
                            "handle": state.scene_handle(scene), "frame_current": getattr(scene, "frame_current", 1)})
        else:
            raise RefusalError("Unsupported query kind %r" % kind, code="VALIDATION")
    return results

def _object_bbox(window, obj, precision):
    from . import object_bounds
    bounds = object_bounds.world_bounds(obj, digits=precision, depsgraph=getattr(getattr(window, "view_layer", None), "depsgraph", None))
    if bounds is not None: return bounds[0], bounds[1]
    bbox = getattr(obj, "bound_box", None)
    if bbox:
        pts = [[float(c) for c in corner] for corner in bbox]
        return ([round(min(p[i] for p in pts), precision) + 0.0 for i in range(3)],
                [round(max(p[i] for p in pts), precision) + 0.0 for i in range(3)])
    loc = round_vec(getattr(obj, "location", (0.0, 0.0, 0.0)), precision)
    return list(loc), list(loc)

def _fallback_measure(state, window, scene, measurements, precision):
    results = []
    for item in measurements:
        kind = str(item.get("kind") or item.get("op") or "").lower()
        if kind in {"bounds", "bbox", "dimensions"}:
            obj = _resolve_read_target(state, window, scene, item.get("target", item.get("object")))
            lo, hi = _object_bbox(window, obj, precision)
            results.append({"kind": kind, "target": obj.name, "min": lo, "max": hi,
                            "center": [round((lo[i] + hi[i]) * 0.5, precision) + 0.0 for i in range(3)],
                            "dimensions": [round(hi[i] - lo[i], precision) + 0.0 for i in range(3)]})
        elif kind in {"distance", "gap", "gap_overlap"}:
            oa = _resolve_read_target(state, window, scene, item.get("a", item.get("target_a", item.get("target"))))
            ob = _resolve_read_target(state, window, scene, item.get("b", item.get("target_b", item.get("other"))))
            lo_a, hi_a = _object_bbox(window, oa, precision); lo_b, hi_b = _object_bbox(window, ob, precision)
            ca, cb = [(lo_a[i] + hi_a[i]) * 0.5 for i in range(3)], [(lo_b[i] + hi_b[i]) * 0.5 for i in range(3)]
            aabb_gap = round(math.sqrt(sum(max(lo_a[i] - hi_b[i], lo_b[i] - hi_a[i], 0.0) ** 2 for i in range(3))), precision) + 0.0
            results.append({"kind": kind, "a": oa.name, "b": ob.name, "aabb_gap": aabb_gap,
                            "center_distance": round(math.dist(ca, cb), precision) + 0.0, "overlaps": aabb_gap == 0.0})
        elif kind in {"ground_contact", "contact", "clearance"}:
            obj = _resolve_read_target(state, window, scene, item.get("target", item.get("object")))
            lo, _hi = _object_bbox(window, obj, precision)
            gap_z = round(lo[2] - float(item.get("ground_z", 0.0)), precision) + 0.0
            results.append({"kind": kind, "target": obj.name, "gap_z": gap_z, "grounded": abs(gap_z) <= float(item.get("tolerance", 0.02))})
        else:
            raise RefusalError("Unsupported measurement kind %r" % kind, code="VALIDATION")
    return results

def _run_read_bridge(state, items, *, field, max_items, precision, record_fn, bridge, mod_name, alt_fn, fallback):
    precision = validate_read_batch(items, field=field, max_items=max_items, precision=precision)
    window, scene = state.live_context(); record_fn(len(items))
    normalized = [_resolve_value(state, scene, entry, expand_short=False) for entry in items]
    if bridge is not None: return bridge(window, normalized, precision=precision)
    if state._store is None:
        try:
            mod = import_module(f".{mod_name}", __package__)
            runner = getattr(mod, "execute", getattr(mod, alt_fn, None))
            if callable(runner): return runner(window, {field: normalized, "precision": precision})
        except ImportError: pass
    return {"ok": True, "read_only": True, "precision": precision, "results": fallback(state, window, scene, normalized, precision)}


class AngeloShim:
    """Bounded transactional native bridge injected as ``angelo`` inside reviewed scripts."""

    __slots__ = ("__weakref__",)

    def __init__(self, window, scene=None, *, budget=None, identifiers=None, store=None,
                 backend_factory=None, query_bridge=None, measure_bridge=None, bpy_module=None):
        if script_confinement.confined():
            raise RefusalError("Direct AngeloShim instantiation is forbidden inside confined scripts", code="UNSUPPORTED")
        _STATES[self] = _ShimState(window, scene, budget=budget, identifiers=identifiers, store=store,
                                   backend_factory=backend_factory, query_bridge=query_bridge,
                                   measure_bridge=measure_bridge, bpy_module=bpy_module)
        _AUTHORIZED.add(self)

    def __dir__(self): return list(_PUBLIC_METHODS)
    def __repr__(self): return "<AngeloShim>"
    def __setattr__(self, name, value): raise AttributeError("AngeloShim attributes are read-only")
    def __delattr__(self, name): raise AttributeError("AngeloShim attributes are read-only")

    def run(self, operations, *, expected_checks=None, dry_run=False):
        """Validate, stage, check, and atomically commit (or discard on dry_run/error) native ops."""
        state = _require_state(self)
        if type(dry_run) is not bool: raise RefusalError("dry_run must be a boolean", code="VALIDATION")
        window, scene = state.live_context()
        state.budget.check_not_reentrant("angelo.run")
        normalized = normalize_shim_operations(_resolve_raw_operations(state, scene, operations), max_ops=state.budget.max_ops_per_call)
        program = _build_program(state, window, scene, normalized, expected_checks)
        with state.budget.transaction(program["operations"], dry_run=dry_run):
            lease_token, stage, backend = object(), None, None
            WRITER.acquire(lease_token)
            try:
                script_document.guard()
                if state._backend_factory is not None: backend = state._backend_factory(window, scene)
                else:
                    from . import native_programs
                    backend = native_programs.BlenderProgramBackend(window, store=state._store, controller=None)
                binding = backend.bind(program); stage = backend.create_stage(binding)
                if not getattr(backend, "prepared_stage_ready", False):
                    for handle in binding.get("handles", ()): backend.copy_object(stage, handle)
                    backend.finish_stage(stage)
                for op in program["operations"]: script_document.guard(); backend.apply(stage, op)
                obligations = binding.get("obligations") if isinstance(binding, dict) else None
                checks = (obligations.checks() if obligations is not None and hasattr(obligations, "checks")
                          else list(program.get("expected_checks") or ()))
                check_results, unobservable = [], set()
                for index, check in enumerate(checks):
                    script_document.guard(); outcome = backend.validate(stage, check); check_results.append(outcome)
                    if outcome.get("status") == "unobservable": unobservable.add(index)
                    elif not outcome.get("passed", False):
                        raise RefusalError("Expected check failed: " + str(outcome.get("message", outcome.get("kind", "check"))), code="CHECK_FAILED")
                backend.validate_stage(stage)
                from . import script_angelo_shim_v2 as _v2
                if dry_run:
                    backend.discard(stage); stage = None
                    return _v2.build_dry_run_receipt(program, binding, check_results, _estimate_work)
                script_document.guard()
                if hasattr(backend, "prepare_commit"): backend.prepare_commit(stage)
                backend.pending_checks, backend.pending_unobservable = checks, unobservable
                commit_outcome = backend.commit(stage); stage = None
                receipt = format_commit_result(commit_outcome, check_results, len(program["operations"]))
                _v2.record_run_revisions(state, window, scene, program, commit_outcome, receipt)
                return receipt
            except script_document.Replaced: raise
            except Exception as error:
                if isinstance(error, (RefusalError, ValueError)): raise
                raise RefusalError(str(error), code=refusal_code(error), details=refusal_details(error)) from error
            finally:
                if stage is not None and backend is not None:
                    try: backend.discard(stage)
                    except Exception: pass
                    finally: stage = None
                WRITER.release(lease_token)

    def bmesh_commit(self, target, bm, *, recalculate_normals=False):
        from . import script_angelo_shim_v2 as _v2
        return _v2.bmesh_commit(_require_state(self), target, bm, recalculate_normals=recalculate_normals, resolve_target_fn=_resolve_read_target)
    def edit_mesh(self, target, *, recalculate_normals=False):
        from . import script_angelo_shim_v2 as _v2
        return _v2.edit_mesh_context(_require_state(self), target, recalculate_normals=recalculate_normals, resolve_target_fn=_resolve_read_target)
    def from_bmesh(self, name, bm, *, collection=None, location=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1), recalculate_normals=False):
        from . import script_angelo_shim_v2 as _v2
        return _v2.from_bmesh(_require_state(self), name, bm, collection=collection, location=location, rotation=rotation, scale=scale, recalculate_normals=recalculate_normals)
    def raw(self, reason, touches=None):
        from . import script_angelo_shim_v2 as _v2
        return _v2.raw_escape_context(_require_state(self), reason, touches=touches, resolve_target_fn=_resolve_read_target)
    def live_revisions(self):
        state = _require_state(self); state.live_context(); return dict(state.live_revisions)
    def query(self, queries, *, precision=4):
        state = _require_state(self)
        return _run_read_bridge(state, queries, field="queries", max_items=MAX_SHIM_QUERY_ITEMS_PER_CALL, precision=precision,
                                record_fn=state.budget.record_query, bridge=state._query_bridge,
                                mod_name="query_tool_ops", alt_fn="run_queries", fallback=_fallback_query)
    def measure(self, measurements, *, precision=4):
        state = _require_state(self)
        return _run_read_bridge(state, measurements, field="measurements", max_items=MAX_SHIM_MEASURE_ITEMS_PER_CALL, precision=precision,
                                record_fn=state.budget.record_measure, bridge=state._measure_bridge,
                                mod_name="measure_tool_ops", alt_fn="run_measurements", fallback=_fallback_measure)
    def object(self, handle_or_name):
        state = _require_state(self); window, scene = state.live_context()
        plain = str.__str__(handle_or_name) if isinstance(handle_or_name, str) else ""
        if not plain.strip() or len(plain) > 160: raise RefusalError("object() requires a non-empty handle or name string", code="VALIDATION")
        return _resolve_read_target(state, window, scene, plain)
    def telemetry(self): return _require_state(self).budget.telemetry()
