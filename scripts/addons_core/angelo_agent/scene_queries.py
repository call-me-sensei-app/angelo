# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Own the bounded scene observation API, identities, invalidation and cache lifetimes.

Domain readers use explicit identity/metric dependencies and retain no Blender datablocks.
Every persistent cache reuse requires a fresh fingerprint."""

from collections import OrderedDict
from itertools import islice
import threading
import time
import uuid
import bpy

from . import exact_fence, native_scene_pass
from .scene_spec import validate_scene
from .refusal_codes import RefusalError, coded
from .scene_read_values import (SceneQueryError, ReadBudget, ReadOutput,
                                dump as _dump, hash_value as _hash, label as _name,
                                session_uid as _uid, pointer as _pointer)
from .scene_metadata import MetadataReader
from .scene_geometry import GeometryReader
from .scene_fingerprints import ObjectFingerprinter, context_hash, dependency_ids, collection_memberships, membership_reader
from .scene_relationships import RelationshipReader
from .scene_query_results import detail_sections, search_matches, delta_changes, payload_bound, instance_detail, hidden_rows
from .scene_coverage import (SCENE, OBJECTS, OBJECTS_SCOPE, captured_row, covered_objects, discover,
                             match_fingerprint, objects_snapshot)
from .scene_queries_cache import QueryCache, UidObjectIndex
from .scene_stores import CursorStore, ObservationStore


MAX_OBJECTS = 20000
MAX_ELEMENTS = 2000000
MAX_PACKED_BYTES = 288000000  # Bytes copied by single C calls per read pass.
MAX_METADATA_ITEMS = 32000
MAX_READ_SECONDS = 2.0
MAX_PAYLOAD_BYTES = 128000
MAX_DETAIL_ITEMS = 500
MAX_CACHE_BYTES = 16000000
MAX_OBSERVATIONS = 16
MAX_OBJECT_OBSERVATIONS = 128
MAX_OBJECT_OBSERVATION_BYTES = 8000000
MAX_SNAPSHOT_BYTES = 32000000
MAX_CURSORS = 32
MAX_LIST = 2048
# Links of the pass's scanned objects indexed at once; beyond this, each object
# reads its own membership (counted as membership_fallbacks).
MAX_MEMBERSHIP_LINKS = 4 * MAX_OBJECTS

_epoch = uuid.uuid4().hex
_identities = OrderedDict()
_query_cache = QueryCache(MAX_PAYLOAD_BYTES, MAX_CACHE_BYTES)
_cache = _query_cache.entries
_uid_index = UidObjectIndex()
_observations = ObservationStore()
_cursors = CursorStore(MAX_CURSORS)
_cache_bytes = 0
_serial = 0
_counters = {"exact_checks": 0, "fingerprint_bytes": 0, "cache_hits": 0,
             "cache_misses": 0, "invalidations": 0, "epoch_resets": 0,
             "evictions": 0, "depsgraph_updates": 0, "membership_fallbacks": 0}


def _read_budget(deadline=None):
    return ReadBudget(MAX_ELEMENTS, MAX_METADATA_ITEMS, MAX_READ_SECONDS, deadline, MAX_PACKED_BYTES)


def _read_output(limit):
    return ReadOutput(limit, MAX_DETAIL_ITEMS)


def _main_thread():
    if threading.current_thread() is not threading.main_thread():
        raise coded(SceneQueryError("Native scene observations require Blender's main thread"), "INTERNAL_ERROR")


def _identity(value):
    _observe_identity(type(value).__name__, _uid(value), _pointer(value))


def _observe_identity(type_name, uid, pointer):
    key = (type_name, uid)  # Keep copied identity only, never an RNA wrapper.
    previous = _identities.pop(key, None)
    if previous is not None and previous != pointer:
        invalidate()
    _identities[key] = pointer
    while len(_identities) > MAX_OBJECTS * 8:
        _identities.popitem(last=False)


def object_handle(obj):
    """Stable through renames; load/Undo/Redo replacement changes the epoch."""
    _main_thread()
    _identity(obj)
    return f"scn:{_epoch}:{_uid(obj)}"


def document_epoch():
    """Opaque epoch embedded in every handle; changes on load, Undo/Redo or ID replacement."""
    _main_thread()
    return _epoch


def _scope(window):
    _identity(window.scene)
    return (_epoch, _uid(window.scene), window.view_layer.angelo_lifetime)   # Never the view layer's address.


def resolve_object(window, handle):
    """Resolve only an observed ID in the bound scene, never a name or path."""
    try:
        checked = validate_scene("angelo_scene_object", {"object": handle})["object"]
    except ValueError:
        raise coded(SceneQueryError("Use an exact observed scene object handle"), "VALIDATION") from None
    _main_thread()
    scope = _scope(window)
    _, epoch, uid = checked.split(":")
    if epoch != _epoch:
        raise RefusalError("Scene object handle expired after document load/Undo ID replacement; search again", code="STALE_REVISION", details={"handles": [handle]})
    found = _uid_index.resolve((scope[0], scope[1]), window.scene.objects, int(uid))
    if found is None:
        raise RefusalError("Observed object was deleted or is not in the bound scene; search again", code="STALE_REVISION", details={"handles": [handle]})
    current = object_handle(found)
    if current != handle:
        raise RefusalError("Scene object handle expired after ID replacement; search again", code="STALE_REVISION", details={"handles": [handle]})
    return found


def _cache_delete(key):
    global _cache_bytes
    _query_cache.delete(key)
    _cache_bytes = _query_cache.bytes


def invalidate(window=None, depsgraph=None):
    """No arguments = document/Undo reset; depsgraph = dependency dirtiness (baselines survive ordinary edits)."""
    global _epoch, _cache_bytes, _serial
    from . import native_fingerprint as _nf
    _main_thread()
    _serial += 1
    _counters["invalidations"] += 1
    if window is None and depsgraph is None:
        _epoch = uuid.uuid4().hex
        _identities.clear()
        _query_cache.clear()
        _uid_index.clear()
        _cache_bytes = 0
        _observations.clear()
        native_scene_pass.clear_observations()
        _nf.invalidate_mesh_cache()
        _cursors.clear()
        _counters["epoch_resets"] += 1
        return
    if depsgraph is None:
        _query_cache.clear()
        _cache_bytes = 0
        _nf.invalidate_mesh_cache()
        return
    _counters["depsgraph_updates"] += 1
    if not _query_cache.entries and not _nf.mesh_cache_stats().get("entries"):
        return
    dirty = set()
    try:
        for update in depsgraph.updates:
            original = getattr(update.id, "original", update.id)
            if hasattr(original, "session_uid"):
                dirty.add(_uid(original))
    except (ReferenceError, RuntimeError, AttributeError):
        _query_cache.clear(); _cache_bytes = 0; _nf.invalidate_mesh_cache(); return
    if not dirty:
        _query_cache.clear(); _cache_bytes = 0; _nf.invalidate_mesh_cache(); return
    _query_cache.invalidate_uids(dirty)
    _nf.invalidate_mesh_cache(dirty)
    _cache_bytes = _query_cache.bytes


def _remember_cache(key, value):
    global _cache_bytes
    _query_cache.remember(key, value, _counters)
    _cache_bytes = _query_cache.bytes


def _cached(key):
    return _query_cache.get(key, _counters)


def _resource(value, kind=None):
    if value is None:
        return None
    _identity(value)
    kind = kind or type(value).__name__.upper()
    result = {"id": f"dat:{_epoch}:{kind}:{_uid(value)}", "kind": kind,
              "name": _name(value.name), "linked": bool(value.library),
              "editable": bool(getattr(value, "is_editable", not value.library))}
    if kind == "OBJECT":
        result["object"] = object_handle(value)
    asset = getattr(value, "asset_data", None)
    if asset:
        truncated = len(asset.tags) > 32 or len(asset.description) > 512 or len(asset.author) > 128
        result["asset"] = {"catalog_id": _name(asset.catalog_id, 36),
                           "description": _name(asset.description, 512),
                           "author": _name(asset.author),
                           "tag_count": len(asset.tags),
                           "tags": [_name(t.name) for t in islice(asset.tags, 32)],
                           "truncated": truncated, "description_truncated": len(asset.description) > 512,
                           "author_truncated": len(asset.author) > 128,
                           "revision_limitations": ["bounded_asset_metadata"] if truncated else []}
    return result


def _object_ref(obj):
    return {"object": object_handle(obj), "name": _name(obj.name), "type": obj.type}


def _selection(window, obj):
    try:
        return bool(obj.select_get(view_layer=window.view_layer))
    except (RuntimeError, TypeError):
        return False


def _visibility(window, obj):
    try:
        return bool(obj.visible_get(view_layer=window.view_layer))
    except (RuntimeError, TypeError):
        return False


_document_epoch = document_epoch


_metadata = MetadataReader(_resource, MAX_LIST)
_geometry = GeometryReader(_metadata, _counters, MAX_LIST)
_fingerprints = ObjectFingerprinter(_metadata, _geometry, object_handle, _object_ref,
                                   _resource, _document_epoch, _selection, _visibility,
                                   _counters, MAX_LIST)
_relations = RelationshipReader(_object_ref, _resource, object_handle, MAX_LIST)


def _curves(action):
    """Compatibility for the existing disposable native action fixture."""
    return _metadata.action_curves(action)


def object_revision(window, obj, *, detaching=()):
    """Exact original state, optionally scoped to a program's opening Flesh detachments."""
    _bound_target(window, obj)
    compute = lambda: _fingerprints.revision(window, obj, _read_budget(), detaching=detaching)
    if exact_fence.current() is not None and hasattr(window, "session_uid") and hasattr(obj, "session_uid"):
        return exact_fence.check("revision", (window.session_uid, obj.session_uid, *detaching), compute)
    return compute()


def object_revision_at_frame(window, obj, frame_current):
    """``obj``'s revision with only the current frame replaced (program_context rebinds), from one exact capture."""
    _bound_target(window, obj)
    return _fingerprints.revision_at_frame(window, obj, _read_budget(), frame_current)


def _bound_target(window, obj):
    _main_thread()
    objects = window.scene.objects
    getter = getattr(objects, "get", None)
    if getter is not None:
        if getter(obj.name) == obj:
            return
        target_uid = _uid(obj)
        if any(member == obj or _uid(member) == target_uid for member in objects):
            return
    elif obj in objects[:]:
        return
    raise coded(SceneQueryError("Native program target must belong to the bound scene"), "VALIDATION")


def _scene_snapshot(window, deadline=None):
    return _scene_pass(window, deadline)[0]


def _scene_pass(window, deadline=None):
    """One bounded read pass: the snapshot plus the membership reader it used."""
    initial = _scope(window)
    work = _read_budget(deadline)
    deps = (MAX_OBJECTS, MAX_LIST, MAX_MEMBERSHIP_LINKS, _counters, _fingerprints, _cached, _remember_cache, object_handle, context_hash, collection_memberships, membership_reader, dependency_ids, _identity)
    native_pass = native_scene_pass.capture_scene_pass(window, deps, _epoch, initial, work)
    if native_pass is not None:
        if _scope(window) != initial: raise SceneQueryError("Document IDs were replaced during observation; search again")
        return native_pass
    scanned = list(islice(window.scene.objects, MAX_OBJECTS))
    memberships = collection_memberships({obj.session_uid for obj in scanned}, work.deadline, MAX_MEMBERSHIP_LINKS)
    if memberships is None:
        _counters["membership_fallbacks"] += 1
    collections_of = membership_reader(memberships, work.deadline)
    entries = {}
    total = len(window.scene.objects)
    for obj in scanned:
        if time.monotonic() > work.deadline:
            break
        state = _fingerprints.capture(window, obj, work, collections_of)
        row = captured_row(state)
        if state["exact"]:
            key = (initial, "row", state["summary"]["object"], state["summary"]["object_revision"], dependency_ids(state))
            cached = _cached(key)
            if cached is None:
                _remember_cache(key, row)
            else:
                row = cached
        entries[state["summary"]["object"]] = row
    if _scope(window) != initial:
        raise SceneQueryError("Document IDs were replaced during observation; search again")
    return {"scope": list(initial), "coverage": SCENE, "objects": entries, "object_count": total,
            "membership_complete": total == len(entries),
            "exact": total == len(entries) and all(e["exact"] for e in entries.values()),
            "uncertain_count": sum(not e["exact"] for e in entries.values()),
            "fingerprint": native_scene_pass._entries_fingerprint(entries), "frame": window.scene.frame_current}, collections_of


def _objects_observation(window, objects, work, collections_of=None):
    """Capture exactly these objects as one OBJECTS observation."""
    return native_scene_pass.capture_objects_observation(
        window, objects, work, collections_of, epoch=_epoch, scope=_scope(window),
        max_list=MAX_LIST, max_membership_links=MAX_MEMBERSHIP_LINKS, counters=_counters,
        fingerprinter=_fingerprints, object_handle_fn=object_handle, context_hash_fn=context_hash,
        membership_fn=collection_memberships, membership_reader_fn=membership_reader,
        captured_row_fn=captured_row, objects_snapshot_fn=objects_snapshot)


def _admit(snapshot):
    token = f"obs:{_epoch}:{uuid.uuid4().hex}"
    count_lim, byte_lim = ((MAX_OBJECT_OBSERVATIONS, MAX_OBJECT_OBSERVATION_BYTES) if snapshot["coverage"] == OBJECTS
                           else (MAX_OBSERVATIONS, MAX_CACHE_BYTES))
    _counters["evictions"] += native_scene_pass.admit_observation(
        _observations, token, snapshot, max_snapshot_bytes=MAX_SNAPSHOT_BYTES, count_limit=count_lim, byte_limit=byte_lim)
    return token


def _observation(window, token):
    return native_scene_pass.load_observation(_observations, token, _scope(window))


def _query_key(name, args):
    return _hash([name, {k: v for k, v in args.items() if k != "cursor"}])


def _cursor(window, name, args, fingerprint):
    return _cursors.resume(args.get("cursor"), list(_scope(window)), _query_key(name, args), fingerprint)


def _page(window, name, args, total, selected, offset, fingerprint, token, metadata):
    return _cursors.page(args["limit"], list(_scope(window)), _query_key(name, args), total, selected, offset,
                         fingerprint, token, metadata)


def _pinned_page(window, name, args, items, fingerprint, admit, metadata):
    """Later pages reuse page 1's admitted token; only a first page admits one."""
    offset, token = _cursor(window, name, args, fingerprint)
    if token:
        _observation(window, token)
    else:
        token = admit()
    return _page(window, name, args, len(items), items[offset:offset+args["limit"]], offset, fingerprint, token, metadata)


def _search(window, args):
    if args["coverage"] == "PAGE":
        return _discovery_search(window, args)
    snapshot, collections_of = _scene_pass(window)
    matches, pinned, exact = search_matches(window, args, snapshot, object_handle, MAX_OBJECTS, collections_of)
    result = _pinned_page(window, "angelo_scene_search", args, matches, pinned, lambda: _admit(snapshot),
                          {"scene": _name(window.scene.name), "object_count": snapshot["object_count"],
                           "matching_count_exact": exact, "snapshot_exact": snapshot["exact"],
                           "uncertain_count": snapshot["uncertain_count"], "truncated": not exact,
                           "scan_limit": MAX_OBJECTS, "scanned_count": len(snapshot["objects"]),
                           "sort": "SESSION_UID_ASCENDING", "observation_coverage": SCENE})
    result["objects"] = hidden_rows(window, result.pop("_items"), object_handle)  # How a hidden one is.
    return result


def _discovery_search(window, args):
    """Live filters over every object; fingerprints and the token cover the page only."""
    work = _read_budget()
    scanned = list(islice(window.scene.objects, MAX_OBJECTS))
    collections_of = membership_reader(collection_memberships({o.session_uid for o in scanned}, work.deadline, MAX_MEMBERSHIP_LINKS))
    matches, scanned_count, complete = discover(window, args, MAX_OBJECTS, work.deadline, _selection, _visibility, collections_of)
    fingerprint = match_fingerprint(object_handle(obj) for obj in matches)
    offset, _ = _cursor(window, "angelo_scene_search", args, fingerprint)
    snapshot = _objects_observation(window, matches[offset:offset+args["limit"]], work, collections_of)
    rows = sorted((row["summary"] for row in snapshot["objects"].values()), key=lambda o: int(o["object"].rsplit(":", 1)[1]))
    result = _page(window, "angelo_scene_search", args, len(matches), rows, offset, fingerprint, _admit(snapshot),
                   {"scene": _name(window.scene.name), "object_count": snapshot["object_count"],
                    "matching_count_exact": complete, "snapshot_exact": snapshot["exact"],
                    "uncertain_count": snapshot["uncertain_count"], "truncated": not complete,
                    "scan_limit": MAX_OBJECTS, "scanned_count": scanned_count,
                    "sort": "SESSION_UID_ASCENDING", "observation_coverage": OBJECTS})
    result["objects"] = hidden_rows(window, result.pop("_items"), object_handle)  # How a hidden one is.
    return result


def _detail(window, args):
    obj = resolve_object(window, args["object"])
    deadline = time.monotonic() + MAX_READ_SECONDS
    state = _fingerprints.capture(window, obj, _read_budget(deadline), include_transform="TRANSFORM" in args["sections"])
    output = _read_output(args["limit"])
    dependencies = dependency_ids(state)
    # A target/outgoing revision cannot prove incoming users or their labels.
    # Read once before lookup; the exact edge hash permits rich-detail reuse
    # without making depsgraph delivery (or an incomplete scan) its proof.
    relationships, complete, relationship_revision = None, True, None
    if "RELATIONSHIPS" in args["sections"]:
        relationships, complete = _relations.read(window, obj, "BOTH", None, _read_budget(deadline), MAX_OBJECTS)
        relationship_revision = _hash([relationships, complete])
    attr_inventory = None
    if "MESH" in args["sections"] and obj.type == "MESH" and obj.mode != "EDIT":
        attr_inventory = tuple((a.name, a.domain, a.data_type, len(a.data)) for a in islice(obj.data.attributes, MAX_LIST))
    key = (_scope(window), "detail", args["object"], state["summary"]["object_revision"], tuple(args["sections"]), args["limit"], relationship_revision, attr_inventory, dependencies)
    cacheable = state["exact"] and complete
    result = _cached(key) if cacheable else None
    if result is None:
        result = dict(state["summary"], truncations=[],
                      sections=detail_sections(obj, args["sections"], state, (relationships, complete), output,
                                               lambda: _read_budget(deadline), _metadata, _geometry))
        result["truncations"] = output.omitted
        result["truncated"] = bool(output.omitted) or not state["exact"]
        result["revision_scope"] = "ORIGINAL_OR_LIVE_EDIT_STATE_AND_ALLOWLISTED_DEPENDENCIES"
        if cacheable and not any(t.get("reason") == "work_budget" for t in output.omitted):
            _remember_cache(key, result)
    # The token covers exactly the capture that produced this revision.
    snapshot = objects_snapshot(_scope(window), {state["summary"]["object"]: captured_row(state)},
                                len(window.scene.objects), window.scene.frame_current)
    result.update(observation_token=_admit(snapshot), observation_coverage=OBJECTS, snapshot_exact=snapshot["exact"])
    return dict(result, **instance_detail(window, obj))  # What its instances show, live (object_bounds).


def _relationships(window, args):
    obj = resolve_object(window, args["object"])
    snapshot = _objects_observation(window, [obj], _read_budget())
    relationships, complete = _relations.read(window, obj, args["direction"], set(args["kinds"]), _read_budget(), MAX_OBJECTS)
    # Pages are edges: a changed edge or label rejects the cursor, unrelated edits do not.
    result = _pinned_page(window, "angelo_scene_relationships", args, relationships, _hash([relationships, complete]),
                          lambda: _admit(snapshot),
                          {"object": args["object"], "relationships_complete": complete, "truncated": not complete,
                           "scan_limit": MAX_OBJECTS, "snapshot_exact": snapshot["exact"], "observation_coverage": OBJECTS,
                           "relationship_scope": "ALLOWLISTED_DEPENDENCIES_AND_BOUND_SCENE_NATIVE_OBJECT_USERS"})
    result["relationships"] = result.pop("_items")
    return result


def _delta(window, args):
    before = _observation(window, args["observation_token"])
    coverage = before.get("coverage", SCENE)
    if coverage == SCENE:
        after = _scene_snapshot(window)
    else:
        after = _objects_observation(window, covered_objects(window, before["objects"], object_handle), _read_budget())
    changes, unchanged, uncertain = delta_changes(before, after)
    result = _pinned_page(window, "angelo_scene_delta", args, changes, after["fingerprint"], lambda: _admit(after),
                          {"baseline_token": args["observation_token"], "object_count_before": before["object_count"],
                           "object_count_after": after["object_count"], "unchanged_count": unchanged, "uncertain_count":
                           uncertain, "delta_exact": before["exact"] and after["exact"] and not uncertain,
                           "truncated": not (before["membership_complete"] and after["membership_complete"]),
                           "observation_coverage": coverage, "covered_count": len(before["objects"]),
                           "scope": (OBJECTS_SCOPE + " " if coverage == OBJECTS else "") + "BOUND_SCENE_ORIGINAL_GEOMETRY_AND_ALLOWLISTED_CONFIGURATION; no custom-property/evaluated/simulation/external-effect claims"})
    result["changes"] = result.pop("_items")
    return result


def execute(window, name, args):
    """Closed main-thread dispatch. Safe validation errors have no mutation."""
    checked = validate_scene(name, args)
    _main_thread()
    started = time.monotonic()
    before = dict(_counters)
    initial = _scope(window)
    if name == "angelo_scene_search":
        result = _search(window, checked)
    elif name == "angelo_scene_object":
        if "objects" in checked:
            from .scene_object_batch import execute_batch
            return execute_batch(window, checked, execute_single=execute)
        result = _detail(window, checked)
    elif name == "angelo_scene_relationships":
        result = _relationships(window, checked)
    elif name == "angelo_scene_delta":
        result = _delta(window, checked)
    else:
        raise SceneQueryError("Unknown read-only scene query")
    if _scope(window) != initial:
        raise SceneQueryError("Document IDs were replaced during observation; search again")
    result.update(document_epoch=_epoch, read_only=True,
                  cache={key: value-before[key] for key, value in _counters.items()})
    result["cache"].update(entries=len(_cache), bytes=_cache_bytes, observations=len(_observations),
                           observation_bytes=native_scene_pass.observation_bytes(_observations),
                           totals=dict(_counters), validation="EXACT_ORIGINAL_STATE_CHECK_BEFORE_REUSE")
    result["budgets"] = {"object_scan": MAX_OBJECTS, "elements_per_read_pass": MAX_ELEMENTS,
                         "metadata_items_per_read_pass": MAX_METADATA_ITEMS, "seconds_per_read_pass": MAX_READ_SECONDS,
                         "payload_bytes": MAX_PAYLOAD_BYTES, "detail_items": MAX_DETAIL_ITEMS}
    result["query_ms"] = round((time.monotonic()-started)*1000, 3)
    return payload_bound(result, MAX_PAYLOAD_BYTES)
