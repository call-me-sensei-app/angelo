# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-handle batch inspection helper for ``angelo_scene_object`` (``objects: list[HANDLE]``).

Kept separate from ``scene_queries.py`` (owned by Track 2) so Wave 4 merges with zero
conflicts. Integration hook in ``scene_queries.execute`` (3 lines):

    elif name == "angelo_scene_object":
        if "objects" in checked:
            from .scene_object_batch import execute_batch
            return execute_batch(window, checked, execute_single=execute)
        result = _detail(window, checked)

And in ``query_observations.query_rows`` (1 line):

    elif tool == "angelo_scene_object":
        rows = result["objects"] if isinstance(result.get("objects"), list) else [result]
"""

import time

from .refusal_codes import RefusalError, refusal_code
from .scene_query_results import payload_bound
from .scene_read_values import SceneQueryError
from .scene_spec import validate_scene

MAX_PAYLOAD_BYTES = 128000
_STRIP_PER_ITEM = ("budgets", "cache", "query_ms", "read_only", "document_epoch")


def execute_batch(window, args, *, execute_single=None, motion_fn=None, approval_mode=None,
                  max_payload_bytes=MAX_PAYLOAD_BYTES):
    """Execute ``angelo_scene_object`` for 1..16 handles in ``objects`` (or pass through single ``object``).

    Returns a bounded batch payload carrying both ``objects`` (ordered list compatible with
    observation/identifier recording) and ``results`` (dict keyed by handle). Fails closed if
    the document epoch changes mid-batch.
    """
    checked = validate_scene("angelo_scene_object", args)
    if execute_single is None:
        from . import scene_queries
        execute_single = scene_queries.execute
    if "object" in checked:
        result = execute_single(window, "angelo_scene_object", checked)
        if checked.get("frames") and callable(motion_fn):
            result["at_frames"] = motion_fn(window, checked["object"], checked["frames"], approval_mode)
        return result
    started = time.monotonic()
    handles = checked["objects"]
    frames = checked.get("frames")
    base = {"sections": list(checked["sections"]), "limit": checked["limit"]}
    ordered, by_handle, epoch = [], {}, None
    from contextlib import nullcontext
    import sys
    prefetch_ctx = nullcontext()
    scene_queries = sys.modules.get(__package__ + ".scene_queries")
    if scene_queries is not None and execute_single is scene_queries.execute and len(handles) > 1:
        from . import native_scene_pass
        uids = []
        for h in handles:
            try:
                uids.append(int(h.rsplit(":", 1)[1]))
            except (ValueError, IndexError, AttributeError):
                pass
        if len(uids) > 1:
            prefetch_ctx = native_scene_pass.batch_prefetch(
                window, uids, max_list=scene_queries.MAX_LIST,
                max_membership_links=scene_queries.MAX_MEMBERSHIP_LINKS,
                timeout_s=scene_queries.MAX_READ_SECONDS)
    with prefetch_ctx:
        for handle in handles:
            single_args = dict(base, object=handle)
            try:
                detail = execute_single(window, "angelo_scene_object", single_args)
            except (RefusalError, SceneQueryError) as error:
                entry = {"object": handle, "error": str(error), "error_code": refusal_code(error)}
                ordered.append(entry)
                by_handle[handle] = entry
                continue
            item_epoch = detail.get("document_epoch")
            if epoch is None:
                epoch = item_epoch
            elif item_epoch is not None and item_epoch != epoch:
                raise SceneQueryError("Document IDs were replaced during observation; search again")
            compact = {key: value for key, value in detail.items() if key not in _STRIP_PER_ITEM}
            if frames and callable(motion_fn):
                compact["at_frames"] = motion_fn(window, handle, frames, approval_mode)
            ordered.append(compact)
            by_handle[handle] = compact
    payload = {
        "batch": True,
        "count": len(handles),
        "objects": ordered,
        "results": by_handle,
        "read_only": True,
        "query_ms": round((time.monotonic() - started) * 1000, 3),
    }
    if epoch is not None:
        payload["document_epoch"] = epoch
    return payload_bound(payload, max_payload_bytes)
