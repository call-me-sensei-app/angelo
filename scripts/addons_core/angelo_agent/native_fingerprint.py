# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional native C++ XXH3-128 fingerprinting and collection lookup (`_bpy._angelo_fingerprint`).

Every helper degrades cleanly to `None` / `FALLBACK` when running outside a rebuilt
Blender binary (including host tests without bpy) or on unsupported/mock objects so
the exact Python readers remain the universal fallback.
"""

import sys
import time

from .id_session import original_id, original_uid
from .refusal_codes import coded
from .rna_fields import native_field_refusal
from .scene_read_values import BudgetExceeded, SceneQueryError, session_uid

FALLBACK = object()
_MISS = object()


_BPY_MISSING = False


def bridge():
    """Return `_bpy._angelo_fingerprint` when present in the active Blender binary."""
    global _BPY_MISSING
    module = sys.modules.get("_bpy")
    if module is None:
        if _BPY_MISSING:
            return None
        try:
            import _bpy as module
        except ImportError:
            _BPY_MISSING = True
            return None
    return getattr(module, "_angelo_fingerprint", None)


def settings_storage(block, budget, identity=None, private_keys=(), *, include_frame=True, required=True):
    """Hash one owning ID's saved storage. Only an observation can use an older bridge."""
    from .program_jobs import ProgramError

    read = getattr(bridge(), "settings_storage", None)
    if read is None:
        if not required:
            return None
        raise ProgramError("This build lacks native settings verification", code="UNSUPPORTED")
    try:
        digest, used = read(block, identity or {}, tuple(private_keys), budget[0], include_frame)
    except OverflowError as error:
        raise ProgramError("Stored settings exceed the exact fingerprint budget", code="LIMIT_EXCEEDED") from error
    except (ValueError, TypeError, RuntimeError) as error:
        raise ProgramError("The stored settings of this owner cannot be verified", code="UNSUPPORTED") from error
    budget[0] -= used
    return digest


def _is_blend_data(bpy_module):
    data = getattr(bpy_module, "data", None)
    return data is not None and type(data).__name__ == "BlendData"


def _remaining_seconds(deadline):
    if deadline is None:
        return -1.0
    return max(0.0, deadline - time.monotonic())


def collection_memberships(bpy_module, wanted, max_links, deadline=None):
    """Single-pass C++ collection membership index, or `FALLBACK` when unavailable."""
    native = bridge()
    if native is None or not hasattr(native, "collection_memberships"):
        return FALLBACK
    if not _is_blend_data(bpy_module):
        return FALLBACK
    timeout_s = _remaining_seconds(deadline)
    if deadline is not None and timeout_s <= 0.0:
        return None
    try:
        return native.collection_memberships(wanted, max_links, timeout_s)
    except (TypeError, RuntimeError):
        return FALLBACK


def transform_digest(obj):
    """Return `"xxh3:<hex>"` for a genuine Blender Object, or `None` to fall back."""
    native = bridge()
    if native is None or not hasattr(native, "transform_digest"):
        return None
    try:
        digest = native.transform_digest(obj)
    except ValueError as error:
        if "non_finite" in str(error):
            raise coded(SceneQueryError("Non-finite float value cannot provide a trustworthy revision"),
                        "UNSUPPORTED") from None
        return None
    except (TypeError, RuntimeError):
        return None
    return ("xxh3:" + digest) if isinstance(digest, str) else None


def _call_mesh_digest(native, obj, max_bytes, max_elements, timeout_s):
    try:
        return native.mesh_digest(obj, max_bytes, max_elements, timeout_s)
    except (OverflowError, TimeoutError):
        raise BudgetExceeded("Original-state observation exceeded its bounded work budget") from None
    except ValueError as error:
        if "non_finite" in str(error):
            raise coded(SceneQueryError("Non-finite original geometry cannot provide a trustworthy revision"),
                        "UNSUPPORTED") from None
        return None
    except (TypeError, RuntimeError):
        return None


def mesh_capture(obj, work, counters):
    """Fast native XXH3-128 mesh revision dict, or `None` to use the Python reader."""
    native = bridge()
    if native is None or not hasattr(native, "mesh_digest"):
        return None
    has_budget = hasattr(work, "deadline")
    timeout_s = _remaining_seconds(work.deadline) if has_budget else -1.0
    max_bytes = getattr(work, "packed", -1) if has_budget else -1
    max_elements = getattr(work, "elements", -1) if has_budget else -1
    outcome = _call_mesh_digest(native, obj, max_bytes, max_elements, timeout_s)
    if outcome is None:
        return None
    digest, byte_count, verts, edges, faces, corners, shape_keys = outcome
    work.take(elements=faces + corners, packed=byte_count)
    counters["fingerprint_bytes"] += byte_count
    return {"source": "ORIGINAL_MESH", "vertices": verts, "edges": edges, "faces": faces,
            "corners": corners, "geometry_revision": "xxh3:" + digest,
            "shape_key_count": shape_keys, "revision_limitations": []}


def mesh_revision_for_details(obj, work):
    """Canonical native `"xxh3:<hex>"` revision for Object-Mode `details=True` reads (budget already charged)."""
    native = bridge()
    if native is None or not hasattr(native, "mesh_digest"):
        return None
    timeout_s = _remaining_seconds(getattr(work, "deadline", None))
    outcome = _call_mesh_digest(native, obj, -1, -1, timeout_s)
    if outcome is None:
        return None
    return "xxh3:" + outcome[0]


def materials_digest(obj, work, resource, max_list):
    """Return `(slot_rows, invalidation_uids)` for native shader materials, memoized per pass, or `None`."""
    native = bridge()
    if native is None or not hasattr(native, "material_nodes_digest"):
        return None
    slots = obj.material_slots
    if len(slots) > max_list:
        raise BudgetExceeded()
    has_budget = hasattr(work, "deadline")
    memo = getattr(work, "shared", None)
    pending = []
    total_items = 0
    for index, slot in enumerate(slots):
        total_items += 1
        material = slot.material
        if material is None:
            pending.append((index, slot.link, None, None, 0))
            continue
        material = original_id(material)
        cache_key = ("native_mat_v1", original_uid(material)) if memo is not None else None
        cached = memo.get(cache_key, _MISS) if cache_key is not None else _MISS
        if cached is _MISS:
            timeout_s = _remaining_seconds(work.deadline) if has_budget else -1.0
            rem_items = getattr(work, "items", -1) if has_budget else -1
            if rem_items >= 0:
                rem_items = max(0, rem_items - total_items)
            try:
                outcome = native.material_nodes_digest(material, max_list, rem_items, timeout_s)
            except (OverflowError, TimeoutError):
                raise BudgetExceeded("Node graph exceeds observation budget") from None
            except ValueError as error:
                if "non_finite" in str(error):
                    raise coded(SceneQueryError("Non-finite float value cannot provide a trustworthy revision"),
                                "UNSUPPORTED") from None
                return None
            except (TypeError, RuntimeError):
                return None
            cached = outcome
            if cache_key is not None:
                memo[cache_key] = cached
        if cached is None:
            return None
        digest, items, tree_uid = cached
        total_items += items
        if has_budget and getattr(work, "items", -1) >= 0 and total_items > work.items:
            raise BudgetExceeded("Node graph exceeds observation budget")
        pending.append((index, slot.link, material, "xxh3:" + digest, tree_uid))
    work.take(items=total_items)
    rows = []
    invalidation_uids = []
    for index, link, material, digest_str, tree_uid in pending:
        if material is None:
            rows.append([index, link, None, None])
            continue
        invalidation_uids.append(session_uid(material))
        if tree_uid:
            invalidation_uids.append(tree_uid)
        rows.append([index, link, resource(material, "MATERIAL"), digest_str])
    return rows, invalidation_uids


def program_closure_digest(obj, budget, max_ids=2048):
    """Native C++ XXH3-128 mutable-closure digest, returning `(digest, closure_uids)` or `None`."""
    native = bridge()
    if native is None or not hasattr(native, "program_closure_digest"):
        return None
    from .program_jobs import ProgramError
    from .refusal_codes import refusal_code, refusal_details
    max_items = int(budget[0])
    max_bytes = int(budget[1]) if len(budget) > 1 else max_items
    try:
        outcome = native.program_closure_digest(obj, max_items, max_bytes, int(max_ids))
    except OverflowError as error:
        if "max_ids" in str(error):
            raise ProgramError("An input has too many mutable dependencies to isolate",
                               code="LIMIT_EXCEEDED") from None
        raise ProgramError("Exact program preconditions exceed the bounded fingerprint budget",
                           code="LIMIT_EXCEEDED") from None
    except ValueError as error:
        refusal = native_field_refusal(error)
        if refusal is not None:
            raise refusal from error
        text = str(error)
        if "non_finite" in text:
            detail = text.split("non_finite:", 1)[1].strip() if "non_finite:" in text else ""
            message = (f"Non-finite source values cannot be staged ({detail})"
                       if detail else "Non-finite source values cannot be staged")
            raise ProgramError(message, code="VALIDATION") from None
        return None
    except ReferenceError as error:
        raise ProgramError("A complete exact source precondition could not be read",
                           code=refusal_code(error), details=refusal_details(error)) from error
    except (TypeError, RuntimeError):
        return None
    if outcome is None:
        return None
    digest_hex, closure_uids, visited_items, packed_bytes = outcome
    budget[0] -= int(visited_items)
    if len(budget) > 1:
        budget[1] -= int(packed_bytes)
    else:
        budget[0] -= int(packed_bytes)
    if any(slot < 0 for slot in budget):
        raise ProgramError("Exact program preconditions exceed the bounded fingerprint budget",
                           code="LIMIT_EXCEEDED")
    return "xxh3c:" + digest_hex, tuple(closure_uids)


def program_mutable_closures(objs, max_items=2000000, max_ids=2048):
    """Batch C++ mutable closures and referenced Objects per input, or `None` to fall back."""
    native = bridge()
    if native is None or not hasattr(native, "program_mutable_closures"):
        return None
    from .program_jobs import ProgramError
    try:
        return native.program_mutable_closures(tuple(objs), int(max_items), int(max_ids))
    except OverflowError as error:
        if "max_ids" in str(error):
            raise ProgramError("An input has too many mutable dependencies to isolate",
                               code="LIMIT_EXCEEDED") from None
        raise ProgramError("An input embeds more data than its bounded dependency walk reads",
                           code="LIMIT_EXCEEDED") from None
    except ValueError as error:
        refusal = native_field_refusal(error)
        if refusal is not None:
            raise refusal from error
        return None
    except (TypeError, RuntimeError):
        return None


def check_custom_links(block, max_items=2000000, max_ids=2048):
    """Single-pass C++ custom-property ID-link admission check, returning `True` or `None` to fall back."""
    native = bridge()
    if native is None or not hasattr(native, "check_custom_links"):
        return None
    from .program_jobs import ProgramError
    try:
        outcome = native.check_custom_links(block, int(max_items), int(max_ids))
    except ValueError as error:
        refusal = native_field_refusal(error)
        if refusal is not None:
            raise refusal from error
        if "id_custom_property" in str(error):
            raise ProgramError(
                "ID-valued custom properties are not supported by isolated native programs; "
                "remove the link or use a supported declared RNA dependency",
                code="UNSUPPORTED") from None
        return None
    except OverflowError as error:
        if "max_ids" in str(error):
            raise ProgramError("Custom link inspection exceeds the bounded dependency ID limit",
                               code="LIMIT_EXCEEDED") from None
        raise ProgramError("Custom property links exceed bounded native admission limits",
                           code="LIMIT_EXCEEDED") from None
    except (TypeError, RuntimeError):
        return None
    return True if outcome is True else None


_STAGE_VALUE_ERRORS = {
    "stage_isolation": "Stage isolation or Object Mode validation failed",
    "stage_shared_data": "A staged object shares mutable data with the artist scene",
    "non_finite_geometry": "The staged result contains non-finite geometry",
    "non_finite_transform": "The staged result contains non-finite transforms",
    "stage_aliased_dependency": "A staged mutable material, action or node group still aliases original data",
    "stage_external_object": "A staged dependency points outside its isolated scene",
}

_STAGE_OVERFLOW_ERRORS = {
    "topology_limit": "The staged result exceeds native topology limits",
    "total_vertices": "The staged program exceeds the combined geometry budget",
    "max_ids": "An input has too many mutable dependencies to isolate",
}


def check_stage_isolation(stage_scene, owned_uids, max_items=2000000, *,
                          original_uids=None, admitted_uids=None,
                          max_verts=-1, max_edges=-1, max_faces=-1,
                          max_total_verts=-1, max_ids=2048, roots=(), exempt_uids=None):
    """Tight C++ stage isolation & finite-mesh check, or `None` to fall back to Python."""
    native = bridge()
    if native is None or not hasattr(native, "check_stage_isolation"):
        return None
    from .program_jobs import ProgramError
    args = (stage_scene, owned_uids, int(max_items), original_uids, admitted_uids,
            int(max_verts), int(max_edges), int(max_faces), int(max_total_verts), int(max_ids), roots)
    if exempt_uids:
        args = (*args, exempt_uids)
    try:
        return native.check_stage_isolation(*args)
    except OverflowError as error:
        message = _STAGE_OVERFLOW_ERRORS.get(
            str(error), "An input embeds more data than its bounded dependency walk reads")
        raise ProgramError(message, code="LIMIT_EXCEEDED") from None
    except ValueError as error:
        refusal = native_field_refusal(error)
        if refusal is not None:
            raise refusal from error
        message = _STAGE_VALUE_ERRORS.get(str(error))
        if message is not None:
            raise ProgramError(message, code="INTERNAL_ERROR") from None
        return None
    except (TypeError, RuntimeError):
        return None


def mesh_attribute_read(mesh, name, domain, data_type, values):
    """Copy a stored Mesh attribute into ``values`` without detaching sharing or expanding SingleData."""
    read = getattr(bridge(), "mesh_attribute_read", None)
    if read is None:
        return False
    try:
        return bool(read(mesh, name, domain, data_type, values))
    except (TypeError, RuntimeError):
        return False


def mesh_uv_pin_read(mesh, uv_name, values):
    """Copy a Mesh UV layer's pin attribute into ``values`` read-only."""
    read = getattr(bridge(), "mesh_uv_pin_read", None)
    if read is None:
        return False
    try:
        return bool(read(mesh, uv_name, values))
    except (TypeError, RuntimeError):
        return False


def mesh_polygon_sizes_read(mesh, values):
    """Copy Mesh polygon loop_total counts into ``values`` without detaching face_offsets sharing."""
    read = getattr(bridge(), "mesh_polygon_sizes_read", None)
    if read is None:
        return False
    try:
        return bool(read(mesh, values))
    except (TypeError, RuntimeError):
        return False


def invalidate_mesh_cache(uid=None):
    """Invalidate the C++ O(1) mesh digest cache globally (``None``) or for specific UID(s)/ID(s)."""
    invalidate_fn = getattr(bridge(), "invalidate_mesh_cache", None)
    if invalidate_fn is None:
        return False
    try:
        if uid is None:
            invalidate_fn()
        else:
            invalidate_fn(uid)
        return True
    except (TypeError, RuntimeError):
        return False


def mesh_cache_stats():
    """Return C++ O(1) mesh digest cache stats, or disabled zeroed stats when unavailable."""
    stats_fn = getattr(bridge(), "mesh_cache_stats", None)
    if stats_fn is None:
        return {"hits": 0, "misses": 0, "entries": 0, "enabled": False}
    try:
        stats = stats_fn()
    except (TypeError, RuntimeError):
        return {"hits": 0, "misses": 0, "entries": 0, "enabled": False}
    if not isinstance(stats, dict):
        return {"hits": 0, "misses": 0, "entries": 0, "enabled": False}
    return stats
