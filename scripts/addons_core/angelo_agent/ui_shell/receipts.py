# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standardized, versioned coding-agent execution receipts & self-healing recovery hints (NO_NUMPY_OK)."""

RECEIPT_VERSION = 1
VALID_STATES = frozenset({"unchanged", "rolled_back", "committed", "partial"})


def make_success_receipt(
    action,
    *,
    changed=(),
    checks=(),
    warnings=(),
    artifacts=(),
    scene_changed=True,
    undo_steps=1,
    job=None,
    revision=None,
    elapsed_ms=None,
    details=None,
):
    """Build a compact, additive v1 success receipt for coding agents and MCP callers."""
    rec = {
        "version": RECEIPT_VERSION,
        "ok": True,
        "status": "committed" if scene_changed else "unchanged",
        "action": str(action),
        "changed": list(changed),
        "checks": list(checks),
        "warnings": list(warnings),
        "artifacts": list(artifacts),
        "scene_changed": bool(scene_changed),
        "undo_steps": int(undo_steps),
        "job": job,
    }
    if revision is not None:
        rec["revision"] = revision
    if elapsed_ms is not None:
        rec["elapsed_ms"] = round(float(elapsed_ms), 2)
    if isinstance(details, dict) and details:
        rec["details"] = dict(details)
    return rec


def make_error_receipt(
    action,
    code,
    message,
    *,
    state="unchanged",
    field="",
    operation_index=None,
    retryable=False,
    suggested_call=None,
    nearest_matches=(),
):
    """Build a self-healing v1 error receipt distinguishing unchanged refusals from partial state."""
    safe_state = state if state in VALID_STATES else "unchanged"
    rec = {
        "version": RECEIPT_VERSION,
        "ok": False,
        "status": "refused" if safe_state in {"unchanged", "rolled_back"} else "error",
        "action": str(action),
        "code": str(code),
        "message": str(message),
        "state": safe_state,
        "scene_changed": safe_state == "partial",
        "retryable": bool(retryable),
    }
    if field:
        rec["field"] = str(field)
    if operation_index is not None:
        rec["operation_index"] = int(operation_index)
    if suggested_call is not None:
        rec["recovery"] = dict(suggested_call)
    if nearest_matches:
        rec["nearest_matches"] = list(nearest_matches)[:3]
    return rec
