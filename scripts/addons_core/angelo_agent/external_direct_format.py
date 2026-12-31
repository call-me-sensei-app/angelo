# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Formatting, observation compaction, inline image extraction, schema lookup, and recovery helpers
for direct typed tool calls (``external_direct``).

No ``bpy`` at import; all helpers are pure-Python.
"""

import base64
import copy
import json

from . import approval_wait, context_ledger, identifiers, query_observations, reference_images, scene_binding
from . import tool_specs
from .external_settings import WAITS_FOR_PERSON

MAX_TOTAL_IMAGE_BYTES = 5 * 1024 * 1024   # Under the CLI's 8 MiB response bound once base64 encoded.
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
VISUAL_TOOLS = frozenset({"angelo_view", "angelo_sculpt_view", "angelo_sculpt_review", "angelo_context_folder"}) | tool_specs.RIG_IMAGE_TOOLS

_ERROR_CODES = {
    "VALIDATION": "invalid",
    "STALE_CONTEXT": "stale",
    "STALE_REVISION": "stale",
    "STALE_SETTING": "stale",
    "STALE_DEPENDENCY": "stale",
    "FRAME_CHANGED": "stale",
    "DOCUMENT_REPLACED": "stale",
    "CANCELLED": "not_applied",
    "DECLINED": "not_applied",
    "EXPIRED": "not_applied",
    "WRITER_BUSY": "not_applied",
    "RECOVERY_REQUIRED": "refused",
    "LIMIT_EXCEEDED": "refused",
    "UNSUPPORTED": "refused",
    "PERMISSION": "refused",
    "POLICY": "refused",
    "READ_ONLY": "refused",
    "CONFINEMENT": "refused",
    "OWNERSHIP": "refused",
    "RNA_LINKED": "invalid",
    "RNA_DRIVEN": "invalid",
    "RNA_VALUE": "invalid",
    "RNA_RANGE": "invalid",
    "RNA_TYPO": "invalid",
}


def _strip_paths(value):
    """Copy ``value`` without raw local file-path keys on view entries."""
    if isinstance(value, dict):
        return {k: _strip_paths(v) for k, v in value.items() if k not in ("path", "file_path", "image_path")}
    if isinstance(value, list):
        return [_strip_paths(item) for item in value]
    return value


def _estimate_bytes(value):
    """Cheap approximate memory size of a completed receipt envelope for cache eviction."""
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return 4096


def extract_images(controller, tool, raw_result):
    """Read inline base64 images produced by visual tools or ``post.preview`` via ``controller.references``."""
    if not isinstance(raw_result, dict):
        return []
    post_prev = (raw_result.get("post") or {}).get("preview") if isinstance(raw_result.get("post"), dict) else None
    has_post_views = (
        isinstance(post_prev, dict)
        and bool(post_prev.get("attached"))
        and isinstance(post_prev.get("views"), list)
        and bool(post_prev["views"])
    )
    if tool not in VISUAL_TOOLS and not has_post_views:
        return []
    references = getattr(controller, "references", None)
    if references is None:
        return []
    candidates = []
    if tool in VISUAL_TOOLS:
        views = raw_result.get("views")
        if isinstance(views, list):
            for item in views:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    candidates.append((item["id"], item.get("label") or item.get("view") or item.get("name") or ""))
        image = raw_result.get("image")
        if isinstance(image, dict) and isinstance(image.get("id"), str):
            candidates.append((image["id"], image.get("label") or image.get("name") or tool))
        for key in ("id", "image_id"):
            if isinstance(raw_result.get(key), str):
                candidates.append((raw_result[key], raw_result.get("label") or tool))
    if has_post_views:
        for item in post_prev["views"]:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                candidates.append((item["id"], item.get("label") or item.get("view") or item.get("name") or "post_preview"))
    images, total, seen = [], 0, set()
    for identity, label in candidates:
        if identity in seen:
            continue
        seen.add(identity)
        try:
            data, path = reference_images.read_image(references, identity)
        except (OSError, ValueError):
            continue
        if total + len(data) > MAX_TOTAL_IMAGE_BYTES:
            continue
        total += len(data)
        mime = IMAGE_TYPES.get(path.suffix.lower(), "image/png")
        entry = {"id": identity, "mimeType": mime, "data": base64.b64encode(data).decode("ascii")}
        if label:
            entry["label"] = str(label)
        images.append(entry)
    return images


def prepare_observation(table, tool, raw_result):
    """Compact ``raw_result`` into ``table``'s short handles and return ``(compacted, promote)``.

    ``promote`` records observed/committed revisions and scene bindings in ``table`` once the
    response has actually been delivered to the caller (so a dropped socket response never makes
    later calls infer an unseen human edit's revision).
    """
    if not isinstance(table, identifiers.IdentifierTable) or not isinstance(raw_result, dict):
        copied = copy.deepcopy(raw_result) if isinstance(raw_result, (dict, list)) else raw_result
        return copied, None
    compacted = table.compact(raw_result)
    rows = query_observations.query_rows(tool, raw_result)
    snapshot = copy.deepcopy(raw_result)
    has_error = bool(raw_result.get("error") or raw_result.get("success") is False)
    promoted = [False]

    def promote():
        if promoted[0]:
            return
        promoted[0] = True
        if rows:
            table.observe(query_observations._rows(rows))
        scene_obs = query_observations._scene_settings_obs(tool, snapshot)
        if scene_obs is not None:
            scene_binding.observe(table, {"scene_settings": scene_obs})
        context_ledger.observe_committed(table, snapshot)
        live = snapshot.get("live_revisions") if not has_error else None
        if isinstance(live, dict) and live.get("status") == "COMMITTED":
            for row in live.get("objects") or ():
                if isinstance(row, dict) and row.get("type") == "SCENE" and isinstance(row.get("handle"), str):
                    table.scene_handle = row["handle"]
        if not has_error:
            if tool == "angelo_inspect_scene":
                table.observe(snapshot, latest=True)
                scene_binding.observe(table, snapshot)
            elif tool == "angelo_scene_settings" and isinstance(snapshot.get("handle"), str):
                scene_binding.observe(table, {"scene_settings": snapshot})

    return compacted, promote


def observe_direct(table, tool, raw_result):
    """Compact ``raw_result`` into ``table``'s short handles and immediately record observed/committed revisions."""
    compacted, promote = prepare_observation(table, tool, raw_result)
    if promote is not None:
        promote()
    return compacted


def _round_compact_floats(value, digits=4, _depth=0):
    """Round IEEE-754 float noise (e.g. ``2.9000000953674316`` -> ``2.9``) inside compact program receipts."""
    if _depth > 16:
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return value
        return round(value, digits)
    if isinstance(value, list):
        return [_round_compact_floats(item, digits, _depth + 1) for item in value]
    if isinstance(value, dict):
        return {k: _round_compact_floats(v, digits, _depth + 1) for k, v in value.items()}
    return value


_PRIORITY_RECEIPT_KEYS = (
    "jitter_reduction_pct",
    "blink_peaks_preserved",
    "blink_peaks_total",
    "max_blink_peak_drift_frames",
    "eye_bones_smoothed",
    "raw_action",
    "can_revert",
    "reverted",
    "already_smoothed",
    "active_mode",
    "channels_smoothed",
)
_COMPACT_SUBDICT_KEYS = ("face_metrics", "telemetry")


def _is_empty_receipt_val(v):
    if v is None or v is False:
        return True
    if isinstance(v, (str, list, dict)) and not v:
        return True
    if not isinstance(v, bool) and v == -1:
        return True
    return False


def _compact_live_receipt_row(row):
    """Shrink verbose committed ``live_receipts.v400_live_ops`` rows while preserving warnings/errors/artifacts."""
    if not isinstance(row, dict) or row.get("ok") is not True or row.get("warnings") or row.get("checks") or row.get("artifacts"):
        return row
    out = {k: row[k] for k in ("kind", "ok", "elapsed_ms") if k in row}
    details = row.get("details")
    measured = row.get("measured")
    src = details if isinstance(details, dict) else {}
    if isinstance(measured, dict) and (not src or set(src.keys()) <= {"op", "status"}):
        src = {**src, **measured}
    if src:
        mini = {}
        for k, v in src.items():
            if _is_empty_receipt_val(v):
                continue
            if isinstance(v, (str, int, float, bool)):
                mini[k] = round(v, 4) if isinstance(v, float) else (v[:120] if isinstance(v, str) else v)
            elif isinstance(v, list) and v:
                names = [it.get("object") or it.get("name") for it in v[:16] if isinstance(it, dict) and (it.get("object") or it.get("name"))]
                mini[k] = names if names else (v[:8] if all(isinstance(it, (str, int, float)) for it in v[:8]) else f"{len(v)} items")
            if len(mini) >= 8:
                break
        # Preserve high-signal telemetry scalars (including exact 0 / 0.0 / False counts) even past the 8-key cap.
        for pk in _PRIORITY_RECEIPT_KEYS:
            if pk in src and pk not in mini:
                pv = src[pk]
                if isinstance(pv, bool):
                    mini[pk] = pv
                elif isinstance(pv, float):
                    mini[pk] = round(pv, 4)
                elif isinstance(pv, int):
                    mini[pk] = pv
                elif isinstance(pv, str) and pv:
                    mini[pk] = pv[:120]
        # Preserve compact nested scalar telemetry dicts such as face_metrics.
        for sk in _COMPACT_SUBDICT_KEYS:
            sub = src.get(sk)
            if isinstance(sub, dict) and sub:
                csub = {}
                for mk, mv in sub.items():
                    if isinstance(mv, bool):
                        csub[mk] = mv
                    elif isinstance(mv, float):
                        csub[mk] = round(mv, 4)
                    elif isinstance(mv, int):
                        csub[mk] = mv
                    elif isinstance(mv, str) and mv:
                        csub[mk] = mv[:80]
                    if len(csub) >= 10:
                        break
                if csub:
                    mini[sk] = csub
        if mini:
            out["details"] = mini
    return out


def _compact_passed_program_receipt(shown):
    """Compact committed ``angelo_scene_program`` receipts using ``program_model_result.compact`` + noise trimming."""
    if not isinstance(shown, dict):
        return
    if shown.get("success") is True and shown.get("status") in ("committed", "preview", "rolled_back"):
        from . import program_model_result
        compacted = program_model_result.compact("angelo_scene_program", shown)
        if compacted is not shown and isinstance(compacted, dict):
            shown.clear()
            shown.update(compacted)
    if shown.get("status") == "committed":
        delta = shown.get("delta")
        if isinstance(delta, dict) and "details" in delta and isinstance(shown.get("live_revisions"), dict):
            shown["delta"] = {k: v for k, v in delta.items() if k != "details"}
        ops = shown.get("operation_results")
        if isinstance(ops, list):
            drop_queued = frozenset({"version", "staged_for_commit", "preview_only", "scene_changed", "estimated", "measured", "external_effects", "next"})
            shown["operation_results"] = [
                _round_compact_floats({k: v for k, v in row.items()
                                       if not (row.get("status") == "QUEUED" and k in drop_queued and not v)})
                if isinstance(row, dict) else row
                for row in ops
            ]
        lr = shown.get("live_receipts")
        if isinstance(lr, dict) and isinstance(lr.get("v400_live_ops"), list):
            shown["live_receipts"] = dict(lr, v400_live_ops=[_compact_live_receipt_row(r) for r in lr["v400_live_ops"]])
    checks = shown.get("checks")
    if isinstance(checks, list) and checks:
        all_pass, total_passed = True, 0
        for grp in checks:
            if not isinstance(grp, dict) or grp.get("passed") is not True or (grp.get("status") not in (None, "pass")):
                all_pass = False
                break
            inner = grp.get("checks")
            if isinstance(inner, list):
                if any(not isinstance(it, dict) or it.get("passed") is not True for it in inner):
                    all_pass = False
                    break
                total_passed += len(inner)
            else:
                total_passed += 1
        if all_pass:
            shown["checks"] = []
            shown["checks_summary"] = {"passed": total_passed, "failed": 0}
    qa = shown.get("auto_qa")
    if isinstance(qa, dict) and qa.get("ok") is True and qa.get("issue_count", 0) == 0 and isinstance(qa.get("checks"), list):
        shown["auto_qa"] = {k: v for k, v in qa.items() if k != "checks"}
        shown["auto_qa"]["checked_count"] = len(qa["checks"])


def format_result(tool, raw_result, *, table=None, controller=None, moved=False, defer_observe=False):
    """Convert one ``Controller.request_tool`` raw result into ``(code, message, result)``
    (or ``(code, message, result, promote)`` when ``defer_observe=True``)."""
    if not isinstance(raw_result, dict):
        out = ("tool_failed", "Tool returned an unexpected result", {"value": raw_result})
        return (*out, None) if defer_observe else out
    images = extract_images(controller, tool, raw_result) if controller is not None else []
    cleaned = _strip_paths(raw_result) if tool in VISUAL_TOOLS else raw_result
    if (tool not in VISUAL_TOOLS and isinstance(cleaned, dict)
            and isinstance((cleaned.get("post") or {}).get("preview"), dict)
            and isinstance(cleaned["post"]["preview"].get("views"), list)):
        cleaned = dict(cleaned, post=dict(
            cleaned["post"],
            preview=dict(cleaned["post"]["preview"], views=_strip_paths(cleaned["post"]["preview"]["views"])),
        ))
    if defer_observe:
        shown, promote = prepare_observation(table, tool, cleaned)
    else:
        shown, promote = observe_direct(table, tool, cleaned), None
    if isinstance(shown, dict):
        if images:
            shown["images"] = images
        if moved:
            shown["moved"] = True
    error_code = str(raw_result.get("error_code") or "")
    has_error = bool(error_code or raw_result.get("error") or raw_result.get("success") is False)
    if not has_error:
        if tool == "angelo_scene_program":
            _compact_passed_program_receipt(shown)
        out = ("ok", f"{tool} completed", shown)
        return (*out, promote) if defer_observe else out
    message = str(raw_result.get("error") or error_code or f"{tool} failed")
    code = _ERROR_CODES.get(error_code)
    if code is None:
        code = "not_applied" if raw_result.get("scene_changed") is False else "tool_failed"
    out = (code, message, shown)
    return (*out, promote) if defer_observe else out


MAX_ERROR_SCHEMA_BYTES = 2048


def _compact_program_error_schema(arguments=None, error_message=None):
    """Focused schema for ``angelo_scene_program`` errors derived from ``TOOL_MAP`` (compacts only operations/checks)."""
    from . import action_schemas, plan_schema

    raw_top = copy.deepcopy(tool_specs.TOOL_MAP["angelo_scene_program"]["inputSchema"])
    props = raw_top.get("properties") if isinstance(raw_top.get("properties"), dict) else {}
    if isinstance(props.get("operations"), dict):
        props["operations"] = {
            **{k: v for k, v in props["operations"].items() if k != "items"},
            "items": {"$ref": "#/$defs/operation"},
        }
    if isinstance(props.get("expected_checks"), dict):
        props["expected_checks"] = {
            **{k: v for k, v in props["expected_checks"].items() if k not in ("items", "description")},
            "items": {"type": "object"},
        }
    try:
        base = plan_schema._exact(raw_top)
    except Exception:  # noqa: BLE001
        base = raw_top
    if not isinstance(base, dict):
        base = raw_top
    defs = dict(base.get("$defs") or {})
    op_keys = sorted({k for s in action_schemas.OPERATION_SCHEMAS.values() for k in (s.get("properties") or {})})
    op_prop_types = {
        "kind": {"type": "string"},
        "target": {"oneOf": [{"type": "string"}, {"type": "null"}]},
        "parameters": {"type": "object"},
    }
    defs["operation"] = {
        "type": "object",
        "required": ["kind", "parameters"],
        "properties": {k: op_prop_types.get(k, {}) for k in op_keys},
        "additionalProperties": False,
    }
    base["$defs"] = defs
    base["note"] = "Call angelo_action_catalog_search(query='<kind>') for full action parameter schemas and examples."

    kinds = []
    if isinstance(arguments, dict):
        ops = arguments.get("operations")
        if isinstance(ops, list):
            for op in ops:
                if isinstance(op, dict) and isinstance(op.get("kind"), str) and op["kind"] in action_schemas.OPERATION_SCHEMAS:
                    if op["kind"] not in kinds:
                        kinds.append(op["kind"])
    if isinstance(error_message, str) and len(kinds) < 3:
        for tok in error_message.replace("(", " ").replace(")", " ").replace(":", " ").replace("'", " ").split():
            if tok in action_schemas.OPERATION_SCHEMAS and tok not in kinds:
                kinds.append(tok)
                if len(kinds) >= 3:
                    break

    base_bytes = len(json.dumps(base, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    budget = max(0, MAX_ERROR_SCHEMA_BYTES - base_bytes)
    for kind in kinds[:3]:
        raw_op = action_schemas.OPERATION_SCHEMAS[kind]
        try:
            op_schema = plan_schema._exact(raw_op)
        except Exception:  # noqa: BLE001
            op_schema = raw_op
        encoded = len(json.dumps({kind: op_schema}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if encoded <= budget:
            defs[kind] = op_schema
            budget -= encoded
        else:
            params = (raw_op.get("properties") or {}).get("parameters") or {}
            pprops = params.get("properties") if isinstance(params.get("properties"), dict) else {}
            from . import action_signature_card
            sig_line = action_signature_card.signature_for_kind(kind)
            compact_op = {
                "kind": kind,
                **({"signature": sig_line} if sig_line else {}),
                "required_parameters": list(params.get("required") or ()),
                "parameters": {
                    k: ({"enum": v["enum"]} if "enum" in v else {"type": v.get("type", "object")})
                    for k, v in list(pprops.items())[:24] if isinstance(v, dict)
                },
            }
            c_bytes = len(json.dumps({kind: compact_op}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if c_bytes <= budget:
                defs[kind] = compact_op
                budget -= c_bytes
    return base


def exact_schema_for(tool, *, arguments=None, error_message=None):
    """Concise exact input schema returned on validation failure so an external agent can fix its call."""
    spec = tool_specs.TOOL_MAP.get(tool)
    if spec is None:
        return None
    if tool == "angelo_scene_program":
        return _compact_program_error_schema(arguments=arguments, error_message=error_message)
    from . import plan_schema
    schema = None
    try:
        found = plan_schema.lookup("TOOLS", [tool])
        tools = found.get("tools") if isinstance(found, dict) else None
        if tools and isinstance(tools[0], dict) and isinstance(tools[0].get("input_schema"), dict):
            schema = tools[0]["input_schema"]
    except Exception:  # noqa: BLE001 - fall back to compact model schema if lookup fails.
        schema = None
    if schema is None:
        try:
            schema = plan_schema._exact(spec["inputSchema"])
        except Exception:  # noqa: BLE001
            schema = spec.get("inputSchema")
    if isinstance(schema, dict):
        raw_bytes = len(json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if raw_bytes > MAX_ERROR_SCHEMA_BYTES:
            props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            compact_props = {}
            for k, v in list(props.items())[:20]:
                if isinstance(v, dict):
                    entry = {}
                    if "type" in v:
                        entry["type"] = v["type"]
                    if "enum" in v and len(v["enum"]) <= 12:
                        entry["enum"] = v["enum"]
                    compact_props[k] = entry or {"type": "any"}
            truncated = {
                "type": "object",
                "required": list(schema.get("required") or ()),
                "properties": compact_props,
                "note": f"Compact error schema ({raw_bytes} B -> <={MAX_ERROR_SCHEMA_BYTES} B). Call angelo_action_catalog_search(query='{tool}', scope='TOOL').",
            }
            if "additionalProperties" in schema:
                truncated["additionalProperties"] = schema["additionalProperties"]
            return truncated
    return schema


def _approval_state(controller, internal_id, tool):
    if controller is None:
        return "running", None
    call = approval_wait.awaiting(controller)
    if call is not None and (call.id == internal_id or (internal_id and call.id.endswith("/" + internal_id))):
        return "waiting_for_approval", WAITS_FOR_PERSON.format(what="their approval or decline of " + tool)
    return "running", None


def prepare_controller_recovery(controller):
    """Shared direct-request admission boundary for recovery_barrier: clears request-only closed holds
    and arms crash-resume holds before preflight ``check()``, without wiping active target-named holds."""
    if hasattr(controller, "prepare_direct_recovery"):
        controller.prepare_direct_recovery()
        return
    barrier = getattr(controller, "recovery_barrier", None)
    if barrier is None:
        return
    pending = barrier.pending
    if pending is not None and pending.get("closed"):
        barrier.clear()
    elif getattr(barrier, "_continue", None) is not None and pending is None:
        barrier.clear()


def _is_committing(controller, pending_key, internal_id):
    """Whether the direct call in ``controller.pending`` is mid-atomic commit and must not have its fence cleared early."""
    if controller is None:
        return False
    pending = getattr(controller, "pending", None) or {}
    call = pending.get(pending_key) or pending.get(internal_id)
    if call is None:
        return False
    return bool(getattr(call, "committing", False) or (getattr(call, "executing", False) and getattr(call, "mutation_started", False)))
