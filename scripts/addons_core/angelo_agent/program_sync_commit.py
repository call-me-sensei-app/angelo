# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Commit-path helpers kept from Wave 4: the fence-shared object revision, the native stage isolation bridge and a
PREVIEW's live revisions.

Wave 4 also carried a synchronous commit token here that copied the READBACK fence's reads into the commit's fences.
It is gone (AUD-W4-12 r3): a direct commit's own operator dispatch updates the view layer (drivers, depsgraph
handlers) between the two, so no read could be carried across it, and the token had become unreachable once that
step ended the fence. Reads are shared only inside one fence; the commit's fences are plain ``exact_fence.fence()``
spans that settle the live window before they open (``program_context.settle``), so the precondition's settle inside
them finds nothing to evaluate and the fence stays whole.
"""

import sys

from . import exact_fence, native_fingerprint
from .program_dependencies import (MAX_FINGERPRINT_ITEMS, MAX_STAGE_IDS, MAX_TOTAL_VERTICES,
                                   _mutable_dependencies, _uid)


def _stage_roots(stage):
    from .stage_links import _blocks

    # Embedded IDs are visited by their owner. Only owning ID wrappers go to the native walk.
    return tuple(block for block in _blocks(stage) if not getattr(block, "is_embedded_data", False))


def native_mutable_closures(objects, *, need_refs=False):
    """Batch-resolve C++ mutable closures for ``objects``, memoizing inside any open exact fence."""
    memo = exact_fence.current()
    resolved, missing, seen = {}, [], set()
    for obj in objects:
        uid = _uid(obj)
        if uid in seen:
            continue
        seen.add(uid)
        if memo is not None:
            refs = memo.checks.get(("closure_object_refs", uid))
            blocks = memo.closures.get(uid)
            if blocks is not None and (not need_refs or refs is not None):
                resolved[uid] = (blocks, refs)
                continue
        missing.append((uid, obj))
    if not missing:
        return resolved
    rows = native_fingerprint.program_mutable_closures(
        [obj for _, obj in missing], MAX_FINGERPRINT_ITEMS, MAX_STAGE_IDS)
    if rows is None:
        return resolved
    for (uid, _obj), row in zip(missing, rows):
        if row is None:
            continue
        blocks, obj_refs = row
        resolved[uid] = (blocks, obj_refs)
        if memo is not None and exact_fence.current() is memo:
            memo.closures[uid] = list(blocks)
            memo.checks[("closure_uids", uid)] = tuple(_uid(block) for block in blocks)
            memo.checks[("closure_object_refs", uid)] = obj_refs
    return resolved


def stage_original_uids(stage):
    """Mutable original IDs which must never turn up as private stage owners."""
    memo = exact_fence.current()
    original_uids, missing = set(), []
    for obj in stage.originals.values():
        cached = memo.checks.get(("closure_uids", _uid(obj))) if memo is not None else None
        if cached is not None:
            original_uids.update(cached)
        else:
            missing.append(obj)
    if missing:
        resolved = native_mutable_closures(missing)
        for obj in missing:
            row = resolved.get(_uid(obj))
            if row is not None:
                original_uids.update(_uid(block) for block in row[0])
            else:
                original_uids.update(_uid(block) for block in _mutable_dependencies(obj))
    return original_uids


def native_check_stage(stage, owned_uids, original_uids, admitted_uids, exempt_uids=None):
    """Try C++ ``check_stage_isolation`` for ``stage``; return True if checked or None to fall back."""
    from .action_catalog import MAX_VERTICES, MAX_EDGES, MAX_FACES
    outcome = native_fingerprint.check_stage_isolation(
        stage.scene, owned_uids, MAX_FINGERPRINT_ITEMS,
        original_uids=original_uids, admitted_uids=admitted_uids,
        max_verts=MAX_VERTICES, max_edges=MAX_EDGES, max_faces=MAX_FACES,
        max_total_verts=MAX_TOTAL_VERTICES, max_ids=MAX_STAGE_IDS,
        roots=_stage_roots(stage), exempt_uids=exempt_uids)
    return True if outcome is not None else None


def _python_stored_links():
    """Bounded RNA and storage walk for hosts without the native serialized inventory."""
    from .program_jobs import ProgramError
    from .program_custom_values import raw_custom_items
    from .program_dependencies import _bpy, _walk_links

    id_type = _bpy().types.ID
    cache = {}
    budget = [MAX_FINGERPRINT_ITEMS]

    def charge(items, depth):
        budget[0] -= items
        if budget[0] < 0 or depth > 16:
            raise ProgramError("Stored dependency links exceed bounded native checks", code="LIMIT_EXCEEDED")

    def stored_links(value, depth):
        charge(1, depth)
        if isinstance(value, id_type):
            yield value
        elif hasattr(value, "values"):
            for child in value.values():
                yield from stored_links(child, depth + 1)
        elif isinstance(value, (list, tuple)) or type(value).__name__ == "IDPropertyArray":
            for child in value:
                yield from stored_links(child, depth + 1)

    def storage_links(holder):
        system_get = getattr(holder, "bl_system_properties_get", None)
        system_props = system_get() if system_get is not None else None
        for owner in (holder, system_props):
            if owner is None or not hasattr(owner, "keys"):
                continue
            try:
                _, items = raw_custom_items(owner)
            except TypeError:  # This RNA struct has no IDProperty storage.
                continue
            charge(1, 0)
            for _, value in items:
                yield from ((holder, None, target) for target in stored_links(value, 1))

    def links(block):
        uid = _uid(block)
        if uid not in cache:
            result = []
            if hasattr(block, "bl_rna"):
                outgoing = _walk_links(block, budget, storage_links)
            else:
                charge(1, 0)
                outgoing = storage_links(block)
            for edge in outgoing:
                charge(1, 0)
                result.append(edge)
            cache[uid] = result
        return cache[uid]

    return links


def _python_stage_inventory(stage, owned_uids, original_uids, admitted_uids):
    from .program_dependencies import _bpy
    from .program_jobs import ProgramError
    from .stage_routes import owned_embedded_uids

    links = _python_stored_links()
    object_type = _bpy().types.Object
    roots = [stage.scene, *_stage_roots(stage)]
    private = owned_uids | owned_embedded_uids(roots)
    objects = set()
    for obj in stage.scene.objects:
        objects.add(_uid(obj))
        if len(objects) > MAX_STAGE_IDS:
            raise ProgramError("An input has too many mutable dependencies to isolate", code="LIMIT_EXCEEDED")
        roots.append(obj)
    seen = set()
    while roots:
        block = roots.pop()
        uid = _uid(block)
        if uid in seen:
            continue
        seen.add(uid)
        if len(seen) > MAX_STAGE_IDS:
            raise ProgramError("An input has too many mutable dependencies to isolate", code="LIMIT_EXCEEDED")
        if uid in original_uids or uid not in private:
            raise ProgramError(native_fingerprint._STAGE_VALUE_ERRORS["stage_aliased_dependency"],
                               code="INTERNAL_ERROR")
        for _, _, target in links(block):
            uid = _uid(target)
            if uid in admitted_uids and uid not in private:
                continue
            if isinstance(target, object_type) and uid not in objects:
                raise ProgramError("A staged dependency points outside its isolated scene", code="INTERNAL_ERROR")
            roots.append(target)
    return links


def stage_dependency_links(stage, owned_uids, original_uids, admitted_uids):
    """Check serialized links with the native inventory before walking RNA in Python."""
    from .program_dependencies import linked_once
    from .program_jobs import ProgramError

    # _angelo_fingerprint is an attribute of the built-in _bpy module, not an importable submodule. It is read
    # directly (not through native_fingerprint.bridge), so this check runs even when the bridge falls back.
    native = getattr(sys.modules.get("_bpy"), "_angelo_fingerprint", None)
    check_stage_serialized_links = getattr(native, "check_stage_serialized_links", None)
    if check_stage_serialized_links is None:  # Host tests: no native module.
        return _python_stage_inventory(stage, owned_uids, original_uids, admitted_uids)
    try:
        check_stage_serialized_links(stage.scene, owned_uids, MAX_FINGERPRINT_ITEMS,
                                     original_uids, admitted_uids, -1, -1, -1, -1, MAX_STAGE_IDS,
                                     _stage_roots(stage))
    except TypeError as error:
        raise ProgramError(native_fingerprint._STAGE_VALUE_ERRORS["stage_isolation"], code="UNSUPPORTED") from error
    except OverflowError as error:
        message = native_fingerprint._STAGE_OVERFLOW_ERRORS.get(
            str(error), "An input embeds more data than its bounded dependency walk reads")
        raise ProgramError(message, code="LIMIT_EXCEEDED") from None
    except ValueError as error:
        message = native_fingerprint._STAGE_VALUE_ERRORS.get(str(error))
        if message is None:
            raise
        raise ProgramError(message, code="INTERNAL_ERROR") from None
    return linked_once()


def preview_live_revisions(binding):
    """Build the UNCHANGED_UNTIL_ACCEPT live_revisions payload for a PREVIEW result."""
    revisions = binding.get("revisions") if isinstance(binding, dict) else None
    if not isinstance(revisions, dict):
        return {}
    return {"live_revisions": {
        "status": "UNCHANGED_UNTIL_ACCEPT",
        "objects": [{"handle": handle, "object_revision": revision, "role": "DECLARED"}
                    for handle, revision in revisions.items()],
        "note": ("The live scene is unchanged: these declared revisions still bind other programs while "
                 "nothing else edits them. Objects this preview would create have no handle until Accept; "
                 "the accept result carries post-commit handles and revisions.")}}
