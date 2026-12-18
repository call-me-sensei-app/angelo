# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native C++ bulk scene pass bridge and compact in-memory observation store.

Provides:
- `capture_scene_pass` / `capture_objects_pass` / `capture_single_object`: consume
  `_bpy._angelo_read.scene_pass_capture` in one C++ DNA pass with graceful fallback
  to Python `ObjectFingerprinter.capture` for non-fast objects or mock environments.
- `admit_observation` / `load_observation` / `clear_observations` / `observation_bytes`:
  avoid redundant full-scene `json.dumps` + `zlib.compress` on every in-memory search
  while preserving `ObservationStore` `bytes` invariants, count/byte limits, and eviction.
"""

from contextlib import contextmanager
import hashlib
import json
import sys
import time
import zlib

from . import exact_fence, field_encodings
from .id_session import original_id, original_uid
from .refusal_codes import coded
from .rna_fields import read_optional
from .scene_read_values import SceneQueryError, dump as _dump, hash_value, label

_FAST_FIELD_NAMES = (
    "name", "selection", "visibility", "collections", "mode", "data", "asset",
    "transform", "settings", "geometry", "modifiers", "materials", "rig",
    "animation", "node_trees", "operator_state", "dependencies",
)
_HEADER_FIELD_NAMES = _FAST_FIELD_NAMES[:7]
_REVISION_FIELD_ORDER = (
    "name", "selection", "visibility", "collections", "mode", "data", "asset",
    "transform", "settings", "geometry", "modifiers", "materials", "rig",
    "animation", "node_trees", "operator_state", "dependencies", "context",
)

_STUB_PREFIX = b"ANGS1:"
_snapshots = {}  # token -> (snapshot_dict, estimated_bytes)
_batch_prefetch = None  # (scene_uid, layer_name, {uid: payload}) during multi-handle batch detail


def bridge():
    """Return `_bpy._angelo_read.scene_pass_capture` when available, else None."""
    module = sys.modules.get("_bpy")
    if module is None:
        try:
            import _bpy as module
        except ImportError:
            return None
    reader = getattr(module, "_angelo_read", None)
    return getattr(reader, "scene_pass_capture", None)


def fast_object_revision(handle, fields):
    """Canonical 64-hex-char exact revision for C++-captured field digests (no JSON sort)."""
    parts = ["v1", handle]
    for key in _REVISION_FIELD_ORDER:
        value = fields.get(key)
        if value is not None:
            parts.append(key)
            parts.append(value)
    return hashlib.blake2b("|".join(parts).encode("utf-8"), digest_size=32).hexdigest()


def _data_res(data_info, ob_type, epoch):
    if data_info is None:
        return None
    d_uid, d_name, d_linked, d_editable = data_info
    d_kind = "MESH" if ob_type == "MESH" else ob_type
    return {"id": f"dat:{epoch}:{d_kind}:{d_uid}", "kind": d_kind,
            "name": label(d_name), "linked": bool(d_linked), "editable": bool(d_editable)}


def _build_fast_state(uid, payload, epoch, ctx_still, object_handle_from_uid):
    (name, ob_type, selected, visible, active, data_info, col_names, col_count,
     still_bool, field_vals, inv_uids, mesh_counts) = payload
    handle = object_handle_from_uid(uid)
    fields = {k: d for k, d in zip(_FAST_FIELD_NAMES, field_vals) if d is not None}
    fields["context"] = ctx_still
    rev = fast_object_revision(handle, fields)
    summary = {
        "object": handle, "name": label(name), "type": ob_type, "data": _data_res(data_info, ob_type, epoch),
        "selected": bool(selected), "visible": bool(visible), "mode": "OBJECT",
        "collections": [label(c) for c in col_names], "collection_count": int(col_count),
        "active": bool(active), "asset": None, "revision_exact": True,
        "object_revision": rev, "program_revision_supported": True, "revision_limitations": [],
    }
    captured = {"invalidation_ids": list(inv_uids), "dependency_ids": [], "dependencies": []}
    if mesh_counts is not None:
        verts, edges, faces, corners, shape_keys = mesh_counts
        captured["mesh"] = {"source": "ORIGINAL_MESH", "vertices": verts, "edges": edges, "faces": faces,
                            "corners": corners, "geometry_revision": fields["geometry"],
                            "shape_key_count": shape_keys, "revision_limitations": []}
    return {"summary": summary, "fields": fields, "captured": captured,
            "exact": True, "still": bool(still_bool), "native_fast": True,
            "encoding": field_encodings.NATIVE_FAST, "encodings": dict(field_encodings.FAST_ENCODINGS)}


def _build_budget_partial_state(uid, payload, epoch, ctx_unproven, object_handle_from_uid):
    """Build an exact budget-exhausted partial row directly from C++ header payload (zero Python RNA)."""
    name, ob_type, selected, visible, active, data_info, col_names, col_count, hdr_vals = payload
    fields = dict(zip(_HEADER_FIELD_NAMES, hdr_vals))
    fields["context"] = ctx_unproven
    summary = {
        "object": object_handle_from_uid(uid), "name": label(name), "type": ob_type,
        "data": _data_res(data_info, ob_type, epoch), "selected": bool(selected), "visible": bool(visible),
        "mode": "OBJECT", "collections": [label(c) for c in col_names], "collection_count": int(col_count),
        "active": bool(active), "asset": None, "revision_exact": False, "object_revision": None,
        "program_revision_supported": False, "revision_limitations": [],
        "uncertain_reason": "original_state_work_budget",
    }
    return {"summary": summary, "fields": fields, "captured": {}, "exact": False, "still": False,
            "encoding": field_encodings.NATIVE_FAST, "encodings": {"context": "context:unproven"}}


@contextmanager
def batch_prefetch(window, uids, *, max_list=4096, max_membership_links=80000, timeout_s=3.0):
    """Share one native `scene_pass_capture` across a multi-handle `angelo_scene_object` batch."""
    global _batch_prefetch
    prev, scene, layer = _batch_prefetch, getattr(window, "scene", None), getattr(window, "view_layer", None)
    if scene is not None and layer is not None and uids:
        budgets = {"max_objects": len(uids), "max_elements": 2000000, "max_items": 200000,
                   "max_packed_bytes": 256000000, "max_list": max_list, "max_membership_links": max_membership_links}
        outcome = _call_native(window, tuple(uids), budgets, type("_W", (), {"deadline": time.monotonic() + timeout_s})())
        if outcome is not None and not outcome[6]:
            _batch_prefetch = (original_uid(scene), getattr(layer, "name", ""),
                               {uid: payload for uid, fast_ok, payload in outcome[0] if fast_ok})
    try:
        yield
    finally:
        _batch_prefetch = prev


def _call_native(window, object_uids, budgets, work):
    fn = bridge()
    if fn is None:
        return None
    scene = getattr(window, "scene", None)
    layer = getattr(window, "view_layer", None)
    if scene is None or layer is None:
        return None
    deadline = getattr(work, "deadline", None)
    budgets["timeout_s"] = 3.0 if deadline is None else max(0.0, deadline - time.monotonic())
    try:
        outcome = fn(scene, layer, object_uids, budgets)
    except (TypeError, RuntimeError, AttributeError):
        return None
    if outcome is not None:
        return outcome

    memo = exact_fence.current()
    if (memo is None or memo.native_scope is None or getattr(layer, "id_data", None) != scene
            or not any(candidate == layer for candidate in scene.view_layers)):
        return None
    if deadline is not None and time.monotonic() >= deadline:
        return None
    # The guarded Python reader already uses RNA getters that rebuild the view-layer cache.
    # Run that narrow sync before choosing a digest, since the two readers hash different fields.
    # It can replace bases, so discard earlier reads while keeping the Python callback guard.
    memo.clear_memo()
    layer.objects.active  # noqa: B018  Syncs the layer's collections and bases without evaluating its depsgraph.
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            return None
        budgets["timeout_s"] = remaining
    outcome = fn(scene, layer, object_uids, budgets)
    if outcome is None:
        raise coded(SceneQueryError("Blender could not synchronize the view layer for an exact scene read"),
                    "UNSUPPORTED")
    return outcome


@exact_fence.reads_only
def capture_single_object(window, obj, work, epoch, object_handle_fn, context_hash_fn,
                          counters, max_list, max_membership_links):
    """Capture a single object via C++ `scene_pass_capture` so its revision matches bulk passes 100%."""
    obj = original_id(obj)
    uid = original_uid(obj)
    scene = getattr(window, "scene", None)
    layer = getattr(window, "view_layer", None)
    if _batch_prefetch is not None and scene is not None and layer is not None:
        if _batch_prefetch[0] == original_uid(scene) and _batch_prefetch[1] == getattr(layer, "name", ""):
            prefetched = _batch_prefetch[2].pop(uid, None)
            if prefetched is not None:
                work.take(items=1)
                counters["exact_checks"] += 1
                ctx_still = context_hash_fn(window, True, scene.frame_current,
                                            read_optional(scene, "frame_subframe", 0.0))
                return _build_fast_state(uid, prefetched, epoch, ctx_still, lambda _u: object_handle_fn(obj))
    budgets = {"max_objects": 1, "max_elements": getattr(work, "elements", 2000000),
               "max_items": getattr(work, "items", 200000), "max_packed_bytes": getattr(work, "packed", 256000000),
               "max_list": max_list, "max_membership_links": max_membership_links}
    outcome = _call_native(window, (uid,), budgets, work)
    if outcome is None:
        return None
    rows, _total, _scene_digest, used_elems, used_items, used_bytes, timed_out, _mem_over = outcome
    if timed_out or len(rows) != 1 or not rows[0][1]:
        return None
    if used_elems or used_items or used_bytes:
        work.take(elements=used_elems, items=used_items, packed=used_bytes)
    counters["exact_checks"] += 1
    counters["fingerprint_bytes"] += used_bytes
    ctx_still = context_hash_fn(window, True, window.scene.frame_current,
                                read_optional(window.scene, "frame_subframe", 0.0))
    return _build_fast_state(uid, rows[0][2], epoch, ctx_still, lambda _u: object_handle_fn(obj))


def scanned_uids(rows):
    return {uid for uid, _fast_ok, _payload in rows}


class _LazyMembership:
    """The pass's one collection index, over exactly the rows it scanned (bounded by max_objects, as the Python pass
    before Wave 4), read once, on first use, by a fallback row's capture or the caller's filter
    (scene_queries._search). An index of the fallback rows alone, handed back, gave every other object no
    collections, so a collection filter matched nothing whenever one row fell back (2.3.0 R1, scene_queries).
    ``ensure_index`` builds it and says whether it exists; without it each object's collections come from
    Object.users_collection, so a filter checks ``deadline`` before each such read (matching_objects)."""

    def __init__(self, build, reader_fn, counters, deadline):
        self._build, self._reader_fn, self._counters, self.deadline = build, reader_fn, counters, deadline
        self._reader = None

    def ensure_index(self):
        if self._reader is None:
            memberships = self._build()
            if memberships is None:
                self._counters["membership_fallbacks"] += 1
            self._reader = self._reader_fn(memberships)
        return self._reader.ensure_index() if hasattr(self._reader, "ensure_index") else True

    def __call__(self, obj):
        self.ensure_index()
        return self._reader(obj)


@exact_fence.reads_only
def capture_scene_pass(window, deps, epoch, initial_scope, work):
    """Bulk C++ whole-scene pass; returns `(snapshot, collections_of)` or `None` to fall back."""
    (max_objects, max_list, max_membership_links, counters, fingerprinter, cached_fn, remember_fn,
     object_handle_fn, context_hash_fn, membership_fn, membership_reader_fn, dependency_ids_fn,
     observe_identity_fn) = deps
    budgets = {"max_objects": max_objects, "max_elements": getattr(work, "elements", 2000000),
               "max_items": getattr(work, "items", 200000), "max_packed_bytes": getattr(work, "packed", 256000000),
               "max_list": max_list, "max_membership_links": max_membership_links}
    outcome = _call_native(window, None, budgets, work)
    if outcome is None:
        return None
    rows, total, scene_digest, used_elems, used_items, used_bytes, timed_out, mem_over = outcome
    if used_elems or used_items or used_bytes:
        work.take(elements=used_elems, items=used_items, packed=used_bytes)
    counters["fingerprint_bytes"] += used_bytes
    if mem_over:
        counters["membership_fallbacks"] += 1

    from . import recovery_evidence
    frame_cur = window.scene.frame_current
    frame_sub = read_optional(window.scene, "frame_subframe", 0.0)
    ctx_still = context_hash_fn(window, True, frame_cur, frame_sub)
    ctx_unproven = None
    rec_active = recovery_evidence.active()
    entries = {}
    fallback_uids = [uid for uid, fast_ok, _payload in rows if not fast_ok]
    obj_by_uid = None
    # One collection index for the pass, over exactly the rows it scanned (bounded by max_objects, as the Python pass
    # before Wave 4): read once, on first use, by a fallback row's capture or by the caller's filter
    # (scene_queries._search). An index of the fallback rows alone, handed back, gave every other object no
    # collections, so a collection filter matched nothing whenever one row fell back (2.3.0 R1, scene_queries).
    collections_of = _LazyMembership(lambda: membership_fn(scanned_uids(rows), work.deadline, max_membership_links),
                                     membership_reader_fn, counters, work.deadline)

    def _resolve_fallback_obj(target_uid):
        nonlocal obj_by_uid
        if obj_by_uid is None:
            obj_by_uid = {}
            wanted = set(fallback_uids)
            for obj in window.scene.objects:
                u = original_uid(obj)
                if u in wanted:
                    obj_by_uid[u] = obj
                    if len(obj_by_uid) == len(wanted):
                        break
        return obj_by_uid.get(target_uid)

    handle_prefix = f"scn:{epoch}:"
    all_fast = not fallback_uids
    for uid, fast_ok, payload in rows:
        if fast_ok:
            counters["exact_checks"] += 1
            state = _build_fast_state(uid, payload, epoch, ctx_still,
                                      lambda u, p=handle_prefix: p + str(u))
            row = field_encodings.tagged({"summary": state["summary"], "fields": state["fields"], "exact": True}, state)
            entries[state["summary"]["object"]] = row
        elif payload is not None and getattr(work, "items", 0) < 1 and not rec_active:
            if time.monotonic() > work.deadline:
                continue
            if ctx_unproven is None:
                ctx_unproven = context_hash_fn(window, False, frame_cur, frame_sub)
            counters["exact_checks"] += 1
            state = _build_budget_partial_state(uid, payload, epoch, ctx_unproven,
                                                lambda u, p=handle_prefix: p + str(u))
            row = field_encodings.tagged({"summary": state["summary"], "fields": state["fields"], "exact": False}, state)
            entries[state["summary"]["object"]] = row
        else:
            obj = _resolve_fallback_obj(uid)
            if obj is None or time.monotonic() > work.deadline:
                continue
            state = fingerprinter.capture(window, obj, work, collections_of, native=mem_over)
            row = field_encodings.tagged({"summary": state["summary"], "fields": state["fields"],
                                          "exact": state["exact"]}, state)
            if row["exact"]:
                key = (initial_scope, "row", state["summary"]["object"],
                       state["summary"]["object_revision"], dependency_ids_fn(state))
                cached = cached_fn(key)
                if cached is None:
                    remember_fn(key, row)
                else:
                    row = cached
            entries[state["summary"]["object"]] = row

    # Object handles are resolved by session UID; verify the scene identity before returning.
    observe_identity_fn(window.scene)
    exact = (total == len(entries)) and all(e["exact"] for e in entries.values())
    uncertain_count = sum(not e["exact"] for e in entries.values())
    if all_fast and not timed_out:
        fingerprint = scene_digest + ":" + ctx_still
    else:
        fingerprint = _entries_fingerprint(entries)
    snapshot = {
        "scope": list(initial_scope), "coverage": "SCENE", "objects": entries,
        "object_count": total, "membership_complete": total == len(entries),
        "exact": exact, "uncertain_count": uncertain_count,
        "fingerprint": fingerprint, "frame": window.scene.frame_current,
    }
    return snapshot, collections_of


@exact_fence.reads_only
def capture_objects_observation(window, objects, work, collections_of, *, epoch, scope,
                                max_list, max_membership_links, counters, fingerprinter,
                                object_handle_fn, context_hash_fn, membership_fn,
                                membership_reader_fn, captured_row_fn, objects_snapshot_fn):
    """Capture a bounded list of objects as one OBJECTS observation, batching C++ reads when available."""
    objects = tuple(original_id(obj) for obj in objects)
    rows = {}
    native_by_uid = {}
    overflowed = False
    if objects:
        budgets = {"max_objects": len(objects), "max_elements": getattr(work, "elements", 2000000),
                   "max_items": getattr(work, "items", 200000), "max_packed_bytes": getattr(work, "packed", 256000000),
                   "max_list": max_list, "max_membership_links": max_membership_links}
        outcome = _call_native(window, tuple(original_uid(o) for o in objects), budgets, work)
        if outcome is not None:
            raw_rows, _total, _sd, used_elems, used_items, used_bytes, timed_out, overflowed = outcome
            if not timed_out:
                if used_elems or used_items or used_bytes:
                    work.take(elements=used_elems, items=used_items, packed=used_bytes)
                counters["fingerprint_bytes"] += used_bytes
                for uid, fast_ok, payload in raw_rows:
                    if fast_ok:
                        native_by_uid[uid] = payload
    ctx_still = (context_hash_fn(window, True, window.scene.frame_current,
                                 read_optional(window.scene, "frame_subframe", 0.0))
                 if native_by_uid else None)
    need_fallback = [obj for obj in objects if original_uid(obj) not in native_by_uid]
    if need_fallback and collections_of is None:
        memberships = membership_fn({original_uid(o) for o in need_fallback}, work.deadline, max_membership_links)
        collections_of = membership_reader_fn(memberships)
    for obj in objects:
        uid = original_uid(obj)
        payload = native_by_uid.get(uid)
        if payload is not None:
            counters["exact_checks"] += 1
            state = _build_fast_state(uid, payload, epoch, ctx_still,
                                      lambda _u, o=obj: object_handle_fn(o))
        else:   # Declined: natively on its own only when the batch overflowed the link cap (capture_scene_pass).
            state = fingerprinter.capture(window, obj, work, collections_of, native=bool(overflowed))
        rows[state["summary"]["object"]] = captured_row_fn(state)
    return objects_snapshot_fn(scope, rows, len(window.scene.objects), window.scene.frame_current)


def _entries_fingerprint(entries):
    """Fast deterministic scene fingerprint avoiding full-scene JSON key sorting."""
    h = hashlib.blake2b(digest_size=32)
    for handle in sorted(entries):
        row = entries[handle]
        summary = row["summary"]
        rev = summary.get("object_revision") or ""
        h.update(handle.encode("utf-8"))
        h.update(b"|")
        h.update(rev.encode("utf-8"))
        h.update(b"|1|" if row["exact"] else b"|0|")
        h.update(str(summary.get("name", "")).encode("utf-8"))
        if not row["exact"]:
            h.update(hash_value(row["fields"]).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def _frozen(value):
    """(copy, size): a deep copy of a JSON value (dicts, lists, scalars), nothing shared with the caller, and its size
    in bytes as ``scene_read_values.dump`` encodes it (compact, UTF-8, sorted keys: the order does not change it)."""
    kind = type(value)
    if kind is dict:
        out, size = {}, 1 + max(len(value) - 1, 0)
        for key, item in value.items():
            out[key], item_size = _frozen(item)
            size += _string_size(key) + 1 + item_size
        return out, size + 1
    if kind is list or kind is tuple:
        out, size = [], 1 + max(len(value) - 1, 0)
        for item in value:
            copied, item_size = _frozen(item)
            out.append(copied)
            size += item_size
        return out, size + 1
    if kind is str:
        return value, _string_size(value)
    if value is None or kind is bool:
        return value, 4 if value in (None, True) else 5
    return value, len(_dump(value))


def _string_size(text):
    if text.isprintable() and '"' not in text and "\\" not in text:
        return len(text.encode("utf-8")) + 2
    return len(_dump(text).encode("utf-8"))


def admit_observation(observations, token, snapshot, *, max_snapshot_bytes,
                      count_limit, byte_limit):
    """Admit a frozen copy of ``snapshot`` without full-scene JSON+zlib, charged its exact encoded size for both caps:
    the per-snapshot cap reads the raw size, as the Python pass before Wave 4 did, and the pool is charged it too
    (that pass charged the pool its zlib size, smaller; the in-memory copy is not compressed). The copy is deep: the
    caller's later edits to any nested value (a row's data resource, its collection names) never reach the baseline."""
    frozen, size = _frozen(snapshot)
    if size > max_snapshot_bytes:
        raise SceneQueryError(
            "Scene snapshot exceeds the bounded admission byte budget; reduce scene complexity")
    if size > byte_limit:
        raise SceneQueryError(
            "Scene observation is too large to admit safely; reduce scene complexity")
    coverage = snapshot["coverage"]
    stub = _STUB_PREFIX + token.encode("ascii")
    evicted = observations.admit(token, coverage, stub, count_limit, byte_limit)
    _snapshots[token] = (frozen, size)
    pool = observations.pools.get(coverage)
    if pool is not None:
        while len(pool) > 1 and sum(_snapshots.get(t, (None, len(v)))[1]
                                    for t, v in pool.items()) > byte_limit:
            dropped = next(iter(pool))
            del pool[dropped]
            _snapshots.pop(dropped, None)
            evicted += 1
        # Prune any tokens evicted by ObservationStore's count_limit.
        live = {t for p in observations.pools.values() for t in p}
        if len(_snapshots) > len(live):
            for stale in list(_snapshots):
                if stale not in live:
                    _snapshots.pop(stale, None)
    return evicted


def load_observation(observations, token, expected_scope):
    """Load an admitted baseline (from compact in-memory store or legacy zlib bytes)."""
    payload = observations.get(token)
    if payload is None:
        raise SceneQueryError(
            "Observation token is unadmitted, expired or evicted; make a fresh scene query")
    if payload.startswith(_STUB_PREFIX) and token in _snapshots:
        stored = _snapshots[token][0]
        if stored["scope"] != list(expected_scope):
            raise SceneQueryError(
                "Observation token belongs to another document, scene or view layer")
        return _frozen(stored)[0]   # The caller's own copy: its edits never reach the baseline.
    value = json.loads(zlib.decompress(payload))
    if value["scope"] != list(expected_scope):
        raise SceneQueryError("Observation token belongs to another document, scene or view layer")
    return value


def clear_observations():
    _snapshots.clear()


def observation_bytes(observations):
    total = 0
    for pool in observations.pools.values():
        for token, payload in pool.items():
            entry = _snapshots.get(token)
            total += entry[1] if entry is not None else len(payload)
    return total
