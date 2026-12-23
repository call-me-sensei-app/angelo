# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional ``angelo`` shim v2 helpers: bounded BMesh, managed ``raw`` escape, and live_revisions.

Enforces pre-edit human-edit conflict preservation, GN manifest downgrade to
``node_graph_patch``, private-copy transactional BMesh commit with rollback,
collection confinement, and exception-safe ``live_revisions`` refresh.
"""

import contextlib
import math

from . import script_document
from .action_schema_types import MAX_EDGES, MAX_FACES, MAX_VERTICES
from .program_job_state import WRITER
from .refusal_codes import RefusalError
from .scene_assemble_spec import ASSEMBLY_KEY_PROP, GENERATED_FINGERPRINT_PROP, compute_state_fingerprint

MAX_BMESH_COORD = 100_000.0
MAX_RAW_TOUCHES = 256
_ASM_GEN_FP_PROP = "_angelo_assembly_generated_fp"
_ASM_HASH_PROP = "_angelo_assembly_hash"
_ASM_FP_PROPS = (_ASM_GEN_FP_PROP, GENERATED_FINGERPRINT_PROP, _ASM_HASH_PROP)


def _load_bmesh(state):
    bpy_mod = state.bpy_module()
    injected = getattr(bpy_mod, "_bmesh", None) if bpy_mod is not None else None
    if injected is not None: return injected
    try:
        import bmesh
        return bmesh
    except ImportError as err:
        raise RefusalError("bmesh module is unavailable in this environment", code="INTERNAL_ERROR") from err


def _check_mutable_id(id_block, label):
    if getattr(id_block, "library", None) is not None: raise RefusalError("%s is library-linked and read-only" % label, code="READ_ONLY")
    if getattr(id_block, "override_library", None) is not None: raise RefusalError("%s is a library override and cannot be mutated via shim" % label, code="READ_ONLY")

def _validate_bmesh(bm):
    if bm is None or not all(hasattr(bm, a) for a in ("verts", "edges", "faces", "to_mesh")):
        raise RefusalError("Expected a valid BMesh instance", code="VALIDATION")
    if getattr(bm, "is_valid", True) is False: raise RefusalError("BMesh instance has already been freed", code="VALIDATION")
    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces)
    if nv > MAX_VERTICES or ne > MAX_EDGES or nf > MAX_FACES:
        raise RefusalError("BMesh exceeds bounded limits (%d/%d/%d; max %d/%d/%d)" % (nv, ne, nf, MAX_VERTICES, MAX_EDGES, MAX_FACES), code="LIMIT_EXCEEDED")
    for v in bm.verts:
        co = v.co
        for c in (co[0], co[1], co[2]):
            fc = float(c)
            if not math.isfinite(fc) or abs(fc) > MAX_BMESH_COORD:
                raise RefusalError("BMesh vertex coordinates must be finite and within +/-%g" % MAX_BMESH_COORD, code="VALIDATION")
    return nv, ne, nf

def _maybe_recalc_normals(bm, recalculate_normals, state):
    if not recalculate_normals: return
    if hasattr(bm, "normal_update"): bm.normal_update()
    if len(bm.faces) == 0: return
    try: bm_mod = _load_bmesh(state)
    except RefusalError: return
    recalc = getattr(getattr(bm_mod, "ops", None), "recalc_face_normals", None)
    if callable(recalc): recalc(bm, faces=list(bm.faces))

def _validate_vec3(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3: raise RefusalError("%s must be a 3-element numeric vector" % label, code="VALIDATION")
    out = []
    for i, item in enumerate(value):
        if type(item) not in (int, float) or not math.isfinite(item) or abs(item) > MAX_BMESH_COORD:
            raise RefusalError("%s[%d] must be a finite number within +/-%g" % (label, i, MAX_BMESH_COORD), code="VALIDATION")
        out.append(float(item))
    return tuple(out)

def _validate_name(name):
    if not isinstance(name, str): raise RefusalError("from_bmesh name must be a non-empty printable string (1-63 chars)", code="VALIDATION")
    plain = str.__str__(name).strip()
    if not 1 <= len(plain) <= 63 or any(ord(c) < 32 or ord(c) == 127 for c in plain):
        raise RefusalError("from_bmesh name must be a non-empty printable string (1-63 chars)", code="VALIDATION")
    return plain

def _has_idprop(obj, key):
    if hasattr(obj, "get"):
        try:
            if obj.get(key) is not None: return True
        except Exception: pass  # noqa: BLE001
    try: return key in obj
    except TypeError: return False


def compute_object_fingerprint(obj):
    """Exact byte-for-byte state fingerprint matching ``scene_assemble_ops._object_state_fingerprint``."""
    verts, faces = [], []
    if getattr(obj, "type", None) == "MESH" and getattr(obj, "data", None) is not None:
        mesh = obj.data
        verts = [(float(v.co[0]), float(v.co[1]), float(v.co[2])) for v in getattr(mesh, "vertices", ())]
        faces = [tuple(int(i) for i in poly.vertices) for poly in getattr(mesh, "polygons", ())]
    mats = [sl.material.name for sl in getattr(obj, "material_slots", ()) if getattr(sl, "material", None) is not None]
    mods = [f"{m.type}:{m.name}" for m in getattr(obj, "modifiers", ())]
    return compute_state_fingerprint(
        verts, faces, getattr(obj, "location", (0.0, 0.0, 0.0)),
        getattr(obj, "rotation_euler", (0.0, 0.0, 0.0)), getattr(obj, "scale", (1.0, 1.0, 1.0)), mats, mods,
    )


def _is_assembled(obj):
    return hasattr(obj, "__setitem__") and (
        _has_idprop(obj, ASSEMBLY_KEY_PROP) or _has_idprop(obj, _ASM_GEN_FP_PROP)
        or _has_idprop(obj, GENERATED_FINGERPRINT_PROP) or _has_idprop(obj, _ASM_HASH_PROP)
    )


def _is_assembly_clean(obj):
    """Compare live object fingerprint against stored assembly fingerprint BEFORE mutation."""
    if not _is_assembled(obj) or not hasattr(obj, "get"): return False, None
    cur = compute_object_fingerprint(obj)
    stored = [obj.get(k) for k in (_ASM_GEN_FP_PROP, GENERATED_FINGERPRINT_PROP) if _has_idprop(obj, k)]
    if not stored and _has_idprop(obj, _ASM_HASH_PROP): stored = [obj.get(_ASM_HASH_PROP)]
    return (bool(stored) and all(isinstance(v, str) and v == cur for v in stored)), cur


def _snapshot_assembly_state(obj):
    props = {}
    if hasattr(obj, "get"):
        for k in _ASM_FP_PROPS:
            if _has_idprop(obj, k): props[k] = obj.get(k)
    gn_raw = []
    for mod in (getattr(obj, "modifiers", None) or ()):
        if getattr(mod, "type", None) == "NODES":
            tree = getattr(mod, "node_group", None)
            if tree is not None and hasattr(tree, "get") and _has_idprop(tree, "_angelo_gn_manifest"):
                gn_raw.append((tree, tree.get("_angelo_gn_manifest")))
    return props, gn_raw


def _restore_assembly_state(obj, snap):
    props, gn_raw = snap
    if hasattr(obj, "__setitem__"):
        for k in _ASM_FP_PROPS:
            if k in props:
                try: obj[k] = props[k]
                except Exception: pass  # noqa: BLE001
            elif _has_idprop(obj, k):
                try: del obj[k]
                except Exception: pass  # noqa: BLE001
    for tree, raw_val in gn_raw:
        try: tree["_angelo_gn_manifest"] = raw_val
        except Exception: pass  # noqa: BLE001


def _refresh_gn_manifests(obj):
    """Re-stamp any live GN manifest on ``obj`` as ``node_graph_patch`` (never ``generate_kit``)."""
    refreshed = False
    for mod in (getattr(obj, "modifiers", None) or ()):
        if getattr(mod, "type", None) != "NODES": continue
        tree = getattr(mod, "node_group", None)
        if (tree is None or not hasattr(tree, "__setitem__")
                or getattr(tree, "library", None) is not None
                or getattr(tree, "override_library", None) is not None):
            continue
        from . import v330_live_gn_registry as gn_reg
        if gn_reg.read_manifest(tree) is None: continue
        gn_reg.stamp_verified_tree(tree, source_kind="node_graph_patch", generator=None)
        refreshed = True
    return refreshed


def refingerprint_if_assembled(obj, *, was_clean=None, pre_fp=None):
    """Refresh assembly fingerprint ONLY when clean pre-edit and changed; downgrade GN manifests."""
    if was_clean is False or not _is_assembled(obj): return None
    fp = compute_object_fingerprint(obj)
    gn_updated = _refresh_gn_manifests(obj)
    if was_clean is True and pre_fp is not None and fp == pre_fp:
        return fp if gn_updated else None
    has_key = _has_idprop(obj, ASSEMBLY_KEY_PROP)
    has_gen_fp = _has_idprop(obj, _ASM_GEN_FP_PROP) or _has_idprop(obj, GENERATED_FINGERPRINT_PROP)
    has_hash = _has_idprop(obj, _ASM_HASH_PROP)
    if has_key or has_gen_fp:
        obj[_ASM_GEN_FP_PROP] = fp
        obj[GENERATED_FINGERPRINT_PROP] = fp
    if has_hash:
        obj[_ASM_HASH_PROP] = fp
    return fp


def _col_id(col): return col.as_pointer() if hasattr(col, "as_pointer") else id(col)


def _iter_scene_collections(root):
    if root is None: return
    stack, seen = [root], set()
    while stack:
        col = stack.pop()
        cid = _col_id(col)
        if cid in seen: continue
        seen.add(cid)
        yield col
        for child in (getattr(col, "children", None) or ()):
            stack.append(child)


def _resolve_collection(state, scene, collection):
    root = getattr(scene, "collection", None)
    if root is None:
        raise RefusalError("Bound scene has no root collection", code="INTERNAL_ERROR")
    if collection is None:
        _check_mutable_id(root, "Scene root collection")
        return root
    scene_cols = list(_iter_scene_collections(root))
    if isinstance(collection, str):
        cname = str.__str__(collection)
        if cname.startswith("__angelo_"):
            raise RefusalError("Collection %r is reserved for internal Angelo staging" % cname, code="VALIDATION")
        found = next((c for c in scene_cols if getattr(c, "name", None) == cname), None)
        if found is None:
            raise RefusalError("Collection %r is not in the bound scene hierarchy" % cname, code="VALIDATION")
        _check_mutable_id(found, "Target collection")
        return found
    if hasattr(collection, "objects") and hasattr(collection.objects, "link"):
        cname = str(getattr(collection, "name", ""))
        if cname.startswith("__angelo_"):
            raise RefusalError("Collection %r is reserved for internal Angelo staging" % cname, code="VALIDATION")
        _check_mutable_id(collection, "Target collection")
        want_id = _col_id(collection)
        if not any(c is collection or c == collection or _col_id(c) == want_id for c in scene_cols):
            raise RefusalError("Collection %r does not belong to the bound scene hierarchy" % cname, code="VALIDATION")
        return collection
    raise RefusalError("collection must be None, a collection name, or a live Collection", code="VALIDATION")


def _update_view_layer(window):
    vl = getattr(window, "view_layer", None)
    if vl is not None and callable(getattr(vl, "update", None)): vl.update()


def _copy_materials(src_mesh, dst_mesh):
    src_mats, dst_mats = getattr(src_mesh, "materials", None), getattr(dst_mesh, "materials", None)
    if src_mats is not None and dst_mats is not None and hasattr(dst_mats, "append"):
        for mat in src_mats: dst_mats.append(mat)


def bmesh_commit(state, target, bm, *, recalculate_normals=False, resolve_target_fn=None):
    """Transactionally commit a BMesh via private mesh swap, preserving shared users & conflict state."""
    script_document.guard()
    if type(recalculate_normals) is not bool:
        raise RefusalError("recalculate_normals must be a boolean", code="VALIDATION")
    window, scene = state.live_context()
    state.budget.check_bmesh_commit("angelo.bmesh_commit")
    obj = resolve_target_fn(state, window, scene, target)
    if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        raise RefusalError("bmesh_commit target must be a MESH object", code="VALIDATION")
    _check_mutable_id(obj, "Target object")
    _check_mutable_id(obj.data, "Target mesh")
    if getattr(obj.data, "is_editmode", False):
        raise RefusalError("Cannot bmesh_commit while target mesh is in Edit mode", code="VALIDATION")
    nv, ne, nf = _validate_bmesh(bm)
    data = getattr(state.bpy_module(), "data", None)
    if data is None or not hasattr(data, "meshes") or not hasattr(data.meshes, "new"):
        raise RefusalError("bpy.data.meshes is unavailable for transactional bmesh_commit", code="INTERNAL_ERROR")
    lease_token = object()
    WRITER.acquire(lease_token)
    try:
        script_document.guard()
        was_clean, pre_fp = _is_assembly_clean(obj)
        asm_snap = _snapshot_assembly_state(obj)
        old_mesh = obj.data
        base_name = str(getattr(old_mesh, "name", None) or getattr(obj, "name", "Mesh"))[:55]
        # Swapping obj.data to a fresh private mesh copy leaves any sibling users of old_mesh untouched.
        new_mesh = data.meshes.new(base_name + " Copy")
        swapped = False
        try:
            _copy_materials(old_mesh, new_mesh)
            _maybe_recalc_normals(bm, recalculate_normals, state)
            bm.to_mesh(new_mesh)
            if hasattr(new_mesh, "update"): new_mesh.update()
            obj.data = new_mesh; swapped = True
            if was_clean: refingerprint_if_assembled(obj, was_clean=True, pre_fp=pre_fp)
            _update_view_layer(window)
            handle = state.object_handle(obj)
            rev = state.object_revision(window, obj)
            state.record_revision(handle, rev)
            state.budget.record_bmesh_commit("angelo.bmesh_commit")
        except BaseException:
            if swapped:
                try: obj.data = old_mesh
                except Exception: pass  # noqa: BLE001
            _restore_assembly_state(obj, asm_snap)
            if hasattr(data.meshes, "remove"):
                try: data.meshes.remove(new_mesh)
                except Exception: pass  # noqa: BLE001
            raise
        if old_mesh is not None and old_mesh is not new_mesh and getattr(old_mesh, "users", 0) == 0 and hasattr(data.meshes, "remove"):
            try: data.meshes.remove(old_mesh)
            except Exception: pass  # noqa: BLE001
        return {"ok": True, "handle": handle, "name": str(obj.name), "object_revision": rev,
                "vertices": nv, "edges": ne, "faces": nf}
    finally:
        WRITER.release(lease_token)


@contextlib.contextmanager
def edit_mesh_context(state, target, *, recalculate_normals=False, resolve_target_fn=None):
    """Context manager loading ``target`` into a fresh BMesh, committing only on clean exit."""
    script_document.guard()
    if type(recalculate_normals) is not bool:
        raise RefusalError("recalculate_normals must be a boolean", code="VALIDATION")
    window, scene = state.live_context()
    state.budget.check_bmesh_commit("angelo.edit_mesh")
    obj = resolve_target_fn(state, window, scene, target)
    if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        raise RefusalError("edit_mesh target must be a MESH object", code="VALIDATION")
    _check_mutable_id(obj, "Target object")
    _check_mutable_id(obj.data, "Target mesh")
    if getattr(obj.data, "is_editmode", False):
        raise RefusalError("Cannot edit_mesh while target mesh is in Edit mode", code="VALIDATION")
    bm = _load_bmesh(state).new()
    try:
        bm.from_mesh(obj.data)
        yield bm
    except BaseException:
        raise
    else:
        script_document.guard()
        bmesh_commit(state, obj, bm, recalculate_normals=recalculate_normals, resolve_target_fn=resolve_target_fn)
    finally:
        try:
            if getattr(bm, "is_valid", True): bm.free()
        except Exception: pass  # noqa: BLE001


def from_bmesh(state, name, bm, *, collection=None, location=(0, 0, 0), rotation=(0, 0, 0),
               scale=(1, 1, 1), recalculate_normals=False):
    """Create a new MESH object from a validated BMesh, link into confined collection, and record revision."""
    script_document.guard()
    if type(recalculate_normals) is not bool:
        raise RefusalError("recalculate_normals must be a boolean", code="VALIDATION")
    clean_name = _validate_name(name)
    loc, rot, scl = _validate_vec3(location, "location"), _validate_vec3(rotation, "rotation"), _validate_vec3(scale, "scale")
    window, scene = state.live_context()
    state.budget.check_bmesh_commit("angelo.from_bmesh")
    nv, ne, nf = _validate_bmesh(bm)
    target_col = _resolve_collection(state, scene, collection)
    data = getattr(state.bpy_module(), "data", None)
    if data is None or not hasattr(data, "meshes") or not hasattr(data, "objects"):
        raise RefusalError("bpy.data is unavailable for from_bmesh", code="INTERNAL_ERROR")
    lease_token = object()
    WRITER.acquire(lease_token)
    try:
        script_document.guard()
        _maybe_recalc_normals(bm, recalculate_normals, state)
        mesh, obj = data.meshes.new(clean_name + " Mesh"), None
        try:
            bm.to_mesh(mesh)
            if hasattr(mesh, "update"): mesh.update()
            obj = data.objects.new(clean_name, mesh)
            obj.location, obj.rotation_euler, obj.scale = loc, rot, scl
            target_col.objects.link(obj)
            _update_view_layer(window)
            handle = state.object_handle(obj)
            rev = state.object_revision(window, obj)
            state.record_revision(handle, rev)
            state.budget.record_bmesh_commit("angelo.from_bmesh")
        except BaseException:
            if obj is not None and hasattr(data.objects, "remove"):
                try: data.objects.remove(obj, do_unlink=True)
                except Exception: pass  # noqa: BLE001
            if hasattr(data.meshes, "remove"):
                try: data.meshes.remove(mesh)
                except Exception: pass  # noqa: BLE001
            raise
        return {"ok": True, "object": obj, "handle": handle, "name": str(obj.name),
                "object_revision": rev, "vertices": nv, "edges": ne, "faces": nf}
    finally:
        WRITER.release(lease_token)


class RawEscapeContext:
    """Confined context handle yielded by ``angelo.raw(reason=..., touches=[...])``."""

    __slots__ = ("_reason", "_entries", "_refreshed", "_refingerprinted", "_capture_fn")

    def __init__(self, reason, initial_touches, capture_fn=None):
        self._reason, self._entries = reason, list(initial_touches)
        self._refreshed, self._refingerprinted, self._capture_fn = {}, [], capture_fn

    @property
    def reason(self): return self._reason
    @property
    def touched(self): return tuple(self._entries)
    @property
    def refreshed(self): return dict(self._refreshed)
    @property
    def refingerprinted(self): return list(self._refingerprinted)

    def touch(self, target):
        script_document.guard()
        if len(self._entries) >= MAX_RAW_TOUCHES:
            raise RefusalError("angelo.raw tracks at most %d touched targets" % MAX_RAW_TOUCHES, code="LIMIT_EXCEEDED")
        self._entries.append(target)
        if self._capture_fn is not None: self._capture_fn(target)
        return target


@contextlib.contextmanager
def raw_escape_context(state, reason, touches=None, *, resolve_target_fn=None):
    """Managed raw bpy escape: captures pre-edit clean state, preserves human edits, refreshes revisions in finally."""
    script_document.guard()
    window, scene = state.live_context()
    if touches is None: initial = ()
    elif isinstance(touches, (list, tuple)):
        if len(touches) > MAX_RAW_TOUCHES:
            raise RefusalError("angelo.raw accepts at most %d initial touches" % MAX_RAW_TOUCHES, code="LIMIT_EXCEEDED")
        initial = tuple(touches)
    else:
        raise RefusalError("angelo.raw touches must be a list or tuple of objects/handles", code="VALIDATION")
    clean_reason = state.budget.record_raw_block(reason)
    pre_states = {}

    def _capture(entry):
        try:
            w, s = state.live_context()
            obj = resolve_target_fn(state, w, s, entry)
            h = state.object_handle(obj)
            if h not in pre_states: pre_states[h] = _is_assembly_clean(obj)
        except Exception: pass  # noqa: BLE001

    for entry in initial: _capture(entry)
    ctx = RawEscapeContext(clean_reason, initial, capture_fn=_capture)
    succeeded = False
    def _refresh_revs(allow_refp):
        script_document.guard()
        w, s = state.live_context(); _update_view_layer(w); seen = set()
        for entry in ctx._entries:
            try:
                obj = resolve_target_fn(state, w, s, entry); handle = state.object_handle(obj)
                if handle in seen: continue
                seen.add(handle)
                if allow_refp:
                    was_clean, pre_fp = pre_states.get(handle, (False, None))
                    if was_clean and refingerprint_if_assembled(obj, was_clean=True, pre_fp=pre_fp) is not None:
                        ctx._refingerprinted.append(handle)
                rev = state.object_revision(w, obj); state.record_revision(handle, rev); ctx._refreshed[handle] = rev
            except Exception:
                if allow_refp: raise
    try:
        yield ctx
        succeeded = True
    finally:
        if succeeded: _refresh_revs(True)
        else:
            try: _refresh_revs(False)
            except Exception: pass  # noqa: BLE001


def build_dry_run_receipt(program, binding, check_results, estimate_work_fn):
    """Build structured ``angelo.run(..., dry_run=True)`` receipt including ``would_touch_handles``."""
    handles = [e["handle"] for e in (program.get("write_set") or ()) if isinstance(e, dict) and isinstance(e.get("handle"), str)]
    if isinstance(binding, dict):
        handles.extend(h for h in (binding.get("writes") or ()) if isinstance(h, str))
    return {
        "ok": True, "dry_run": True, "committed": False,
        "operations_validated": len(program["operations"]),
        "estimated_work": estimate_work_fn(program["operations"]),
        "checks": check_results, "would_touch_handles": list(dict.fromkeys(handles)),
    }


def record_run_revisions(state, window, scene, program, commit_outcome, receipt):
    """Update ``state.live_revisions`` with every handle/revision from a committed ``angelo.run``."""
    recorded = set()
    live_objs = (commit_outcome.get("live_revisions") or {}).get("objects") if isinstance(commit_outcome, dict) else None
    rows = list(live_objs) if isinstance(live_objs, list) else []
    if isinstance(receipt, dict):
        rows.extend((receipt.get("created") or {}).values())
        rows.extend(receipt.get("modified") or ())
    for row in rows:
        if not isinstance(row, dict): continue
        h, rev = row.get("handle"), row.get("object_revision", row.get("revision"))
        if isinstance(h, str) and isinstance(rev, str):
            state.record_revision(h, rev); recorded.add(h)
    for entry in program.get("write_set") or ():
        h = entry.get("handle") if isinstance(entry, dict) else None
        if isinstance(h, str) and h not in recorded:
            try:
                obj = state.resolve_handle(window, h)
                if obj is not None: state.record_revision(h, state.object_revision(window, obj))
            except Exception: pass  # noqa: BLE001
