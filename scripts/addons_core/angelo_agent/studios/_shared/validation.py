# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared v1 receipt & per-operation strict parameter validation helpers (NO_NUMPY_OK)."""

from __future__ import annotations

from ...ui_shell.receipts import make_error_receipt, make_success_receipt


def validate_allowed_keys(params, allowed_keys, kind="unknown", operation=None):
    """Return a structured VALIDATION error receipt if ``params`` contains keys outside ``allowed_keys``, else ``None``."""
    op_label = str(operation or (params.get("operation") if isinstance(params, dict) else "") or "").strip()
    prefix = f"{kind} {op_label}".strip()
    if not isinstance(params, dict):
        return make_error_receipt(kind, "VALIDATION", f"{prefix} parameters must be a dict")
    allowed = set(allowed_keys) | {"operation"}
    unknown = sorted(k for k in params.keys() if k not in allowed)
    if unknown:
        return make_error_receipt(
            kind,
            "VALIDATION",
            f"{prefix} received unknown parameter(s): {', '.join(unknown)}",
            field=unknown[0],
        )
    return None


def make_queued_receipt(kind, operation, *, estimated=None, warnings=(), external_effects=(), next_ops=()):
    """Return a clean staged/PREVIEW receipt where ``measured`` is explicitly ``None``."""
    return {
        "version": 1,
        "ok": True,
        "kind": str(kind),
        "operation": str(operation),
        "status": "QUEUED",
        "staged_for_commit": True,
        "preview_only": True,
        "scene_changed": False,
        "estimated": dict(estimated or {}),
        "measured": None,
        "warnings": list(warnings),
        "external_effects": list(external_effects),
        "next": list(next_ops),
    }


def make_measured_receipt(
    kind,
    operation,
    *,
    measured=None,
    changed=(),
    artifacts=(),
    checks=(),
    warnings=(),
    external_effects=(),
    next_ops=(),
    scene_changed=True,
    undo_steps=1,
    elapsed_ms=0.0,
):
    """Return a live-executed v1 receipt with ``measured`` populated and ``details`` mirrored for backwards compat."""
    rec = make_success_receipt(
        kind,
        changed=changed,
        artifacts=artifacts,
        checks=checks,
        scene_changed=scene_changed,
        undo_steps=undo_steps,
        elapsed_ms=elapsed_ms,
        details=dict(measured or {}),
    )
    rec["operation"] = str(operation)
    rec["measured"] = dict(measured or {})
    rec["warnings"] = list(warnings)
    rec["external_effects"] = list(external_effects)
    rec["next"] = list(next_ops)
    return rec


__all__ = (
    "make_error_receipt",
    "make_measured_receipt",
    "make_queued_receipt",
    "make_success_receipt",
    "validate_allowed_keys",
)
