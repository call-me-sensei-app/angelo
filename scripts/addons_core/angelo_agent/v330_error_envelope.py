# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Structured Error Envelope v2, multi-op batch validation, and direct-tool error helpers (NO_NUMPY_OK).

Pure Python: never imports ``bpy``, ``bmesh``, ``mathutils``, or ``numpy``.
"""

import difflib

from .refusal_codes import CODES, RefusalError, refusal_code, refusal_details

NEXT_ACTIONS = ("FIX_AND_RESEND", "USE_KIND", "REQUERY", "SHIM_OK", "RAW_OK", "USER_ACTION")
SCHEMA_RECOVERABLE_NEXT = frozenset({"FIX_AND_RESEND", "USE_KIND", "REQUERY"})
SCHEMA_ERROR_CAP = 12
MAX_BATCH_ERRORS = 16

_STALE_CODES = frozenset({"STALE_REVISION", "STALE_DEPENDENCY", "STALE_CONTEXT", "STALE_SETTING", "FRAME_CHANGED"})
_USER_ACTION_CODES = frozenset({
    "DECLINED", "READ_ONLY", "OWNERSHIP", "CANCELLED", "EXPIRED",
    "WRITER_BUSY", "RECOVERY_REQUIRED", "CLEANUP_FAILED", "INTERNAL_ERROR", "UNKNOWN", "EXPORT_FAILED",
})
_SCHEMA_CODES = frozenset({
    "VALIDATION", "VALIDATION_ERROR", "MISSING_REQUIRED_FIELD",
    "UNKNOWN_PARAMETER", "INVALID_ENUM", "OUT_OF_RANGE", "CHECK_FAILED",
})
_RAW_ONLY_REASONS = frozenset({
    "NODE_TYPE_DENIED", "CONSTRAINT_TYPE_DENIED", "AMPLIFIER_INPUT_LINKED",
    "DISTRIBUTE_AREA_UNBOUNDED", "GEOMETRY_NODE_UNBOUNDED", "OBJECT_IN_USE",
    "PYTHON_OPERATOR", "SHAPE_KEY_FREE", "FIELD_SETTINGS_MISSING",
    "CONSTRAINT_TARGETS", "POSE_DATA", "RAW_PYTHON_REQUIRED",
})
_ENVELOPE_MIRROR_KEYS = ("scene_changed", "rolled_back", "recoverable", "next", "errors")


def _lookup_signature(kind):
    if not isinstance(kind, str) or not kind: return None
    try:
        from . import action_signature_card
        return action_signature_card.signature_for_kind(kind)
    except Exception: return None  # noqa: BLE001


def _suggest_nearest_kinds(kind):
    if not isinstance(kind, str) or not kind.strip(): return []
    try:
        from . import action_kind_suggest, action_schemas
        return list(action_kind_suggest.nearest(kind, action_schemas.VALIDATED_OPERATIONS))
    except Exception: return []  # noqa: BLE001


def _is_raw_only(kind, details=None):
    if isinstance(details, dict):
        if details.get("raw_ok") is True or details.get("next") == "RAW_OK": return True
        for key in ("reason", "subcode", "operator_error", "error_code"):
            val = details.get(key)
            if isinstance(val, str) and val.upper() in _RAW_ONLY_REASONS: return True
    if isinstance(kind, str) and kind:
        try:
            from . import script_angelo_shim_policy as shim_policy
            if kind in shim_policy.SHIM_DENIED_KINDS or not shim_policy.is_shim_allowed(kind)[0]:
                return True
        except Exception: pass  # noqa: BLE001
    return False


def classify_next_action(
    error_code, *, kind=None, nearest=(), message="", details=None, scene_changed=False,
    shim_ok=False, raw_ok=False, next_action=None,
):
    """Return ``(next_enum, recoverable_bool)`` deterministically from closed structured error facts."""
    del message  # Free-form error text may contain untrusted scene names; never steer recovery from it.
    if next_action is not None:
        if next_action not in NEXT_ACTIONS:
            raise ValueError("Unknown next recovery action: %r" % (next_action,))
        return next_action, (next_action != "USER_ACTION") and not bool(scene_changed)
    if scene_changed: return "USER_ACTION", False
    code = str(error_code or "VALIDATION").upper()
    if code in _USER_ACTION_CODES: return "USER_ACTION", False
    if code in _STALE_CODES: return "REQUERY", True
    if code in ("UNKNOWN_ACTION_KIND", "UNKNOWN_TOOL"):
        return ("USE_KIND", True) if nearest else ("FIX_AND_RESEND", True)
    if raw_ok or (isinstance(details, dict) and details.get("raw_ok") is True): return "RAW_OK", True
    if shim_ok or (isinstance(details, dict) and details.get("shim_ok") is True): return "SHIM_OK", True
    if code == "UNSUPPORTED": return ("RAW_OK", True) if _is_raw_only(kind, details) else ("SHIM_OK", True)
    if code in _SCHEMA_CODES: return "FIX_AND_RESEND", True
    return "USER_ACTION", False

def build_self_healing_error(
    error_code, message, *, op_index=None, kind=None, path=None, got=None, expected=None,
    retry_with=None, signature=None, nearest=(), current_revision=None,
    scene_changed=False, rolled_back=False, recoverable=None, next_action=None,
    shim_ok=False, raw_ok=False, errors=None, details=None,
):
    """Build a backward-compatible Structured Error Envelope v2 payload."""
    code, text, changed = str(error_code or "VALIDATION"), str(message or error_code or "VALIDATION")[:2000], bool(scene_changed)
    payload = {"ok": False, "error_code": code, "error": text, "message": text,
               "scene_changed": changed, "rolled_back": bool(rolled_back)}
    if op_index is not None: payload["operation_index"] = payload["op_index"] = int(op_index)
    if kind: payload["kind"] = str(kind)
    if path: payload["path"] = str(path)
    if got is not None: payload["got"] = got
    if expected is not None: payload["expected"] = expected

    resolved_sig = signature if signature is not None else _lookup_signature(kind)
    if resolved_sig: payload["signature"] = payload["expected_signature"] = str(resolved_sig)

    nearest_list = [item for item in (nearest or ()) if item is not None]
    if not nearest_list and isinstance(got, str) and isinstance(expected, (list, tuple, set, frozenset)):
        str_choices = [str(item) for item in expected if isinstance(item, str)]
        if str_choices:
            nearest_list = difflib.get_close_matches(got, str_choices, n=4, cutoff=0.4)
    if not nearest_list and code.upper() == "UNKNOWN_ACTION_KIND" and isinstance(kind or got, str):
        nearest_list = _suggest_nearest_kinds(kind or got)
    if nearest_list:
        deduped = list(dict.fromkeys(nearest_list))[:8]
        payload["nearest"], payload["did_you_mean"] = deduped, list(deduped)

    next_val, auto_rec = classify_next_action(
        code, kind=kind, nearest=payload.get("nearest") or (), details=details,
        scene_changed=changed, shim_ok=shim_ok, raw_ok=raw_ok, next_action=next_action,
    )
    payload["next"] = next_val
    payload["recoverable"] = (False if changed else bool(recoverable)) if recoverable is not None else auto_rec

    if current_revision is not None:
        payload["current_revision"] = current_revision
        if code in _STALE_CODES and got is not None:
            payload["stale_revision_diff"] = {"submitted": got, "current": current_revision}

    if retry_with is not None:
        payload["retry_with"] = retry_with
    elif next_val == "REQUERY":
        retry = {"tool": "angelo_query", "kind": "OBJECT" if path else "SUMMARY"}
        if path: retry["target"] = str(path)
        if current_revision is not None: retry["current_revision"] = current_revision
        payload["retry_with"] = retry
    elif (next_val == "USE_KIND" or code == "UNKNOWN_ACTION_KIND") and (kind or got):
        payload["retry_with"] = {"tool": "angelo_action_catalog_search",
                                 "arguments": {"query": str(kind or got), "limit": 4}}
    elif next_val == "SHIM_OK":
        payload["retry_with"] = {"tool": "angelo_execute_python", "use": "angelo.run"}
    elif next_val == "RAW_OK":
        payload["retry_with"] = {"tool": "angelo_execute_python"}
    elif resolved_sig and code in ("VALIDATION", "VALIDATION_ERROR", "MISSING_REQUIRED_FIELD",
                                   "UNKNOWN_PARAMETER", "INVALID_ENUM", "OUT_OF_RANGE"):
        payload["retry_with"] = {"fix": "match_signature", "signature": str(resolved_sig)}

    if errors:
        payload["errors"] = list(errors)
    return payload


def _entry_from_op_error(index, operation, exc):
    """Build ``(closed_code, envelope_entry)`` for a single failed program operation."""
    kind = operation.get("kind") if isinstance(operation, dict) and isinstance(operation.get("kind"), str) else None
    params = operation.get("parameters") if isinstance(operation, dict) and isinstance(operation.get("parameters"), dict) else None
    raw_closed = refusal_code(exc)
    closed = "VALIDATION" if raw_closed == "UNKNOWN" else raw_closed
    detail_code, path, got, expected, nearest = closed, getattr(exc, "path", None), None, None, []
    try:
        from . import agent_catalog_ux
        hint = agent_catalog_ux.format_self_healing_error(kind or "", str(exc), params)
        h_code = hint.get("error_code")
        if closed == "VALIDATION" and isinstance(h_code, str) and h_code != "VALIDATION_ERROR":
            detail_code = h_code
        path = path or hint.get("field")
        got = hint["received"] if "received" in hint else (kind if h_code == "UNKNOWN_ACTION_KIND" and kind else None)
        expected = hint.get("allowed") or hint.get("allowed_fields") or hint.get("range")
        nearest = list(hint["suggestions"]) if isinstance(hint.get("suggestions"), list) else (
            [hint["did_you_mean"]] if hint.get("did_you_mean") else [])
    except Exception:  # noqa: BLE001
        pass
    entry = build_self_healing_error(
        detail_code, str(exc), op_index=index, kind=kind, path=path, got=got,
        expected=expected, nearest=nearest, scene_changed=False, rolled_back=False, details=refusal_details(exc),
    )
    return closed, entry


def validate_operations_batch(operations, check_fn, *, on_failed_op=None, max_errors=MAX_BATCH_ERRORS):
    """Validate all operations in one pass, raising Envelope v2 ``RefusalError`` with every invalid op."""
    canonical, failures, total_errors = [], [], 0
    for index, operation in enumerate(operations):
        try:
            canonical.append(check_fn(index, operation))
        except ValueError as err:
            total_errors += 1
            if on_failed_op is not None:
                on_failed_op(index, operation)
            if len(failures) < max_errors:
                closed_code, entry = _entry_from_op_error(index, operation, err)
                failures.append((index, operation, err, closed_code, entry))
    if not failures:
        return canonical

    entries = [entry for *_r, entry in failures]
    first_idx, _first_op, first_err, first_closed, first_entry = failures[0]
    top_closed = first_closed if first_closed in CODES and first_closed != "UNKNOWN" else next(
        (c for *_r, c, _e in failures if c in CODES and c != "UNKNOWN"), "VALIDATION")
    if len(failures) == 1:
        top_msg = str(first_err)
    else:
        top_msg = "; ".join(str(err) for _, _, err, _, _ in failures)
        if total_errors > len(failures):
            top_msg += " (+%d more operation errors)" % (total_errors - len(failures))
        top_msg = top_msg[:2000]

    envelope = build_self_healing_error(
        first_entry["error_code"], top_msg, op_index=first_idx, kind=first_entry.get("kind"),
        path=first_entry.get("path"), got=first_entry.get("got"), expected=first_entry.get("expected"),
        signature=first_entry.get("signature"), nearest=first_entry.get("nearest") or (),
        retry_with=first_entry.get("retry_with"), scene_changed=False, rolled_back=False,
        next_action=first_entry.get("next"), recoverable=first_entry.get("recoverable"), errors=entries,
    )
    if total_errors > len(entries):
        envelope["truncated_errors"] = total_errors - len(entries)

    if len(failures) == 1 and type(first_err) is not ValueError:
        if isinstance(getattr(first_err, "details", None), dict):
            for k, v in envelope.items():
                first_err.details.setdefault(k, v)
        else:
            try: first_err.details = dict(envelope)
            except Exception: pass  # noqa: BLE001
        raise first_err
    raise RefusalError(top_msg, code=top_closed, details=envelope)


def is_non_counting_schema_error(envelope):
    """True for pure ``scene_changed: False`` recoverable schema/validation/stale errors."""
    return (isinstance(envelope, dict) and envelope.get("scene_changed") is False
            and envelope.get("recoverable") is True and envelope.get("next") in SCHEMA_RECOVERABLE_NEXT
            and envelope.get("error_code") != "CHECK_FAILED")


def extract_program_errors(arguments, *, resolve=None):
    """Best-effort extract Envelope v2 details (including multi-op ``errors``) for a rejected program."""
    if not isinstance(arguments, dict): return {}
    try:
        from . import program_spec
        resolved = resolve("angelo_scene_program", arguments) if callable(resolve) else arguments
        program_spec.validate_program("angelo_scene_program", resolved, derive_checks=True)
    except ValueError as err: return refusal_details(err)
    except Exception: return {}  # noqa: BLE001
    return {}


def build_direct_rejection(operation, lines, *, context=None, core_actions=()):
    """Build a pre-stage Envelope v2 rejection dict for ``claude_direct.DirectRequest._rejected``."""
    from . import agent_catalog_ux
    from .plan_schema import deferred_schemas

    tool, arguments, text = operation["tool"], operation["arguments"], " ".join(lines)
    value = {"error": text, "error_code": "VALIDATION", "scene_changed": False,
             "rolled_back": False, "recoverable": True, "next": "FIX_AND_RESEND"}
    try:
        schemas = deferred_schemas(tool, arguments, core_actions)
    except Exception:  # noqa: BLE001
        schemas = {}
    if schemas:
        value["exact_schemas"] = schemas
    agent_catalog_ux.attach_recovery_hint(value, tool, arguments, text)

    details = extract_program_errors(arguments, resolve=getattr(context, "resolve_call", None)) if tool == "angelo_scene_program" else {}
    if details:
        for key in ("next", "recoverable", "rolled_back", "errors", "op_index", "operation_index",
                    "kind", "signature", "expected_signature", "nearest", "did_you_mean", "retry_with",
                    "truncated_errors"):
            if key in details and details[key] is not None:
                value[key] = details[key]
    elif isinstance(value.get("recovery_hint"), dict):
        hint = value["recovery_hint"]
        near = list(hint.get("suggestions") or ([hint["did_you_mean"]] if hint.get("did_you_mean") else ()))
        value["next"], value["recoverable"] = classify_next_action(
            hint.get("error_code", "VALIDATION"), kind=hint.get("kind"), nearest=near, details=hint, scene_changed=False)
        if near:
            value["nearest"], value["did_you_mean"] = near, list(near)

    compact = getattr(context, "compact_identifiers", None)
    return compact(value) if callable(compact) else value


def direct_failure_envelope(result, operation, *, unchanged=None, dispatched=True, is_decided=False):
    """Compute Envelope v2 state/recovery metadata for a dispatched direct-tool failure."""
    from . import request_recovery
    from .tool_specs import READ_ONLY_TOOLS

    res = result if isinstance(result, dict) else {}
    details, code = refusal_details(res), refusal_code(res)
    tool = operation.get("tool", "") if isinstance(operation, dict) else ""
    err_text = str(res.get("error", ""))

    changed = True if request_recovery.may_have_changed(res) else not (
        unchanged is not None or request_recovery.unchanged(res) or res.get("scene_changed") is False
        or not dispatched or tool in READ_ONLY_TOOLS or (is_decided and "The user declined" in err_text))

    if type(res.get("rolled_back")) is bool:
        rolled = res["rolled_back"]
    elif type(details.get("rolled_back")) is bool:
        rolled = details["rolled_back"]
    else:
        rolled = bool(not changed and dispatched
                      and tool in ("angelo_scene_program", "angelo_apply_recipe", "angelo_accept_preview")
                      and (res.get("partial_changes_possible") is False or "rolled back" in err_text.lower()
                           or details.get("engine_error") or code == "CHECK_FAILED"))

    if is_decided or changed:
        next_val, rec = "USER_ACTION", False
    elif details.get("next") in NEXT_ACTIONS:
        next_val, rec = details["next"], bool(details.get("recoverable", details["next"] != "USER_ACTION"))
    else:
        next_val, rec = classify_next_action(code, kind=details.get("kind"), nearest=details.get("nearest") or (),
                                             details=details, scene_changed=changed)

    env = {"scene_changed": changed, "rolled_back": rolled, "recoverable": rec, "next": next_val}
    if code != "UNKNOWN":
        env["error_code"] = code
    for key in ("errors", "signature", "expected_signature", "nearest", "did_you_mean", "retry_with"):
        if key in details and details[key] is not None:
            env[key] = details[key]
    return env


def apply_direct_envelope(run, envelope, extra=None):
    """Attach Envelope v2 fields to ``run.results[-1]`` (copied) and mirror into ``extra`` when non-empty."""
    if not isinstance(envelope, dict): return
    if run.results and isinstance(run.results[-1], dict):
        updated = dict(run.results[-1])
        for key, val in envelope.items():
            updated.setdefault(key, val) if key == "error_code" else updated.__setitem__(key, val)
        run.results[-1] = updated
    if extra:
        for key in _ENVELOPE_MIRROR_KEYS:
            if key in envelope: extra.setdefault(key, envelope[key])


def pack_direct_value(shown, extra, records):
    """Wrap ``shown`` with ``extra``/``records``, mirroring Envelope v2 keys to top level on errors."""
    if not extra and not records: return shown
    value = {"result": shown, **extra}
    if isinstance(shown, dict) and (shown.get("error") or shown.get("ok") is False):
        for key in _ENVELOPE_MIRROR_KEYS:
            if key in shown: value.setdefault(key, shown[key])
    if records:
        value["visual_evidence"] = [{"image": i + 1, "id": r["id"], "name": r.get("name", ""), "view": r.get("view")}
                                    for i, r in enumerate(records)]
    return value
