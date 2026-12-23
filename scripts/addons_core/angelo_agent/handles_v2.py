# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Handles v2 utilities: float rounding, if_revision expansion, compact read-backs,
and standardized self-healing error payloads (NO_NUMPY_OK).

Strict authority invariant (CONTRIBUTING.md): document-scoped handles and observed
revisions remain authoritative. Bare object names are never substituted for handles.
"""

import copy
import math
import re

DEFAULT_SIG_FIGS = 4
MIN_SIG_FIGS = 2
MAX_SIG_FIGS = 8
DEFAULT_ZERO_SNAP = 1e-12
DEFAULT_DETAIL_LIMIT = 24
DEFAULT_TOTAL_LIMIT = 128

LONG_HANDLE_RE = re.compile(r"^scn:[a-f0-9]{32}:[1-9][0-9]{0,19}$")
SHORT_HANDLE_RE = re.compile(r"^o[1-9][0-9]{0,8}$")
FULL_REVISION_RE = re.compile(r"^[a-f0-9]{64}$")
SHORT_REVISION_RE = re.compile(r"^[a-f0-9]{8,63}$")

_STALE_CODES = frozenset({"STALE_REVISION", "STALE_DEPENDENCY", "STALE_CONTEXT", "STALE_SETTING"})


def normalize_precision(precision=DEFAULT_SIG_FIGS, precision_mode=None):
    """Validate and resolve precision settings into an integer (2..8) or ``'FULL'``."""
    if precision_mode is not None:
        if type(precision_mode) is not str or precision_mode not in ("COMPACT", "FULL"):
            raise ValueError("precision_mode must be 'COMPACT' or 'FULL'")
    if type(precision) is str:
        if precision != "FULL":
            raise ValueError("precision must be an integer 2..8 or 'FULL'")
        if precision_mode == "COMPACT":
            raise ValueError("precision='FULL' conflicts with precision_mode='COMPACT'")
        return "FULL"
    if type(precision) is not int or not MIN_SIG_FIGS <= precision <= MAX_SIG_FIGS:
        raise ValueError("precision must be an integer from %d to %d or 'FULL'" % (MIN_SIG_FIGS, MAX_SIG_FIGS))
    if precision_mode == "FULL":
        return "FULL"
    return precision


def _as_float(item):
    """Coerce native floats and numpy-like float scalars to float without importing numpy."""
    kind = type(item)
    if kind is float:
        return item
    if kind is bool or kind is int:
        return None
    if isinstance(item, float) or (kind.__name__.startswith(("float", "longdouble")) and hasattr(item, "__float__")):
        try:
            return float(item)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def round_float(value, sig_figs=DEFAULT_SIG_FIGS, *, zero_snap=DEFAULT_ZERO_SNAP):
    """Round a single float to ``sig_figs`` significant digits, snapping -0.0 to 0.0 and non-finite to None."""
    fval = _as_float(value)
    if fval is None:
        return value
    if not math.isfinite(fval):
        return None
    if sig_figs is None or sig_figs == "FULL":
        return 0.0 if fval == 0.0 else fval
    if type(sig_figs) is not int or not 1 <= sig_figs <= 15:
        raise ValueError("sig_figs must be an integer 1..15, None, or 'FULL'")
    if fval == 0.0 or (zero_snap and abs(fval) < zero_snap):
        return 0.0
    rounded = float(f"{fval:.{sig_figs}g}")
    return 0.0 if rounded == 0.0 else rounded


def round_payload(value, sig_figs=DEFAULT_SIG_FIGS):
    """Recursively round floats in JSON-like payloads while leaving ints and strings untouched.

    Noisy float32 reprs such as ``0.30000001192092896`` become ``0.3``, ``-0.0``
    normalizes to ``0.0``, non-finite floats become ``None``, and float-like
    scalars coerce to native floats. Passing ``sig_figs='FULL'`` or ``None`` preserves precision.
    """
    full = sig_figs is None or (type(sig_figs) is str and sig_figs.upper() == "FULL")
    if not full:
        if type(sig_figs) is str and sig_figs.upper() == "COMPACT":
            sig_figs = DEFAULT_SIG_FIGS
        elif type(sig_figs) is not int or not 1 <= sig_figs <= 15:
            raise ValueError("sig_figs must be an integer 1..15, 'COMPACT', 'FULL', or None")

    def _walk(item):
        kind = type(item)
        if kind is dict:
            return {k: _walk(v) for k, v in item.items()}
        if kind is list:
            return [_walk(v) for v in item]
        if kind is tuple:
            return tuple(_walk(v) for v in item)
        fval = _as_float(item)
        if fval is not None:
            if not math.isfinite(fval):
                return None
            return (0.0 if fval == 0.0 else fval) if full else round_float(fval, sig_figs)
        return item

    return _walk(value)


def _resolve_handle(target, identifier_table):
    """Expand short handle via ``IdentifierTable`` or validate an exact long handle."""
    from .binding_refusals import not_a_handle
    from .identifiers import IdentifierError

    if type(target) is not str or not target:
        raise ValueError("if_revision requires an existing observed handle target")
    if target.startswith("$"):
        raise ValueError("if_revision cannot bind a program-created $alias (%s)" % target)
    if LONG_HANDLE_RE.fullmatch(target):
        return target
    if SHORT_HANDLE_RE.fullmatch(target):
        if identifier_table is None:
            raise IdentifierError(
                "Short handle %s is not available without an IdentifierTable: pass the full scn: handle" % target
            )
        return identifier_table.handle(target)
    raise IdentifierError(not_a_handle(target))


def _resolve_revision(long_handle, raw_rev, identifier_table):
    """Expand short revision prefix via ``IdentifierTable`` or validate a 64-hex revision."""
    from .identifiers import IdentifierError

    if type(raw_rev) is not str or not raw_rev:
        raise ValueError("if_revision must be a non-empty observed revision hex string")
    if FULL_REVISION_RE.fullmatch(raw_rev):
        return raw_rev
    if SHORT_REVISION_RE.fullmatch(raw_rev):
        if identifier_table is None:
            raise IdentifierError("Use the full 64-digit object_revision when no IdentifierTable is active")
        expanded = identifier_table.revision(long_handle, raw_rev)
        if not (isinstance(expanded, str) and FULL_REVISION_RE.fullmatch(expanded)):
            raise IdentifierError("Revision %s could not expand to a 64-digit object_revision" % raw_rev)
        return expanded
    raise ValueError("if_revision must be an 8..64 character lowercase hex observed revision")


def extract_if_revision_bindings(operations, identifier_table=None):
    """Extract optional per-op ``if_revision`` preconditions into canonical ``write_set`` entries.

    Returns ``(cleaned_operations, write_set_entries)`` without mutating the caller's
    input. Every ``if_revision`` target must resolve to an observed document handle
    (never a bare name or ``$alias``), and conflicting revisions for the same handle
    are rejected.
    """
    if not isinstance(operations, list):
        raise ValueError("operations must be a list of operation dicts")
    cleaned = []
    seen = {}
    ordered_handles = []
    for index, op in enumerate(operations):
        if not isinstance(op, dict):
            cleaned.append(op)
            continue
        if "if_revision" not in op:
            cleaned.append(dict(op))
            continue
        raw_rev = op["if_revision"]
        op_copy = {k: v for k, v in op.items() if k != "if_revision"}
        cleaned.append(op_copy)
        if raw_rev is None:
            continue
        target = op.get("target")
        try:
            long_handle = _resolve_handle(target, identifier_table)
            full_rev = _resolve_revision(long_handle, raw_rev, identifier_table)
        except ValueError as err:
            raise type(err)("operations[%d]: %s" % (index, err)) from None
        prev = seen.get(long_handle)
        if prev is not None and prev != full_rev:
            raise ValueError(
                "operations[%d]: conflicting if_revision preconditions for handle %s" % (index, long_handle)
            )
        if prev is None:
            seen[long_handle] = full_rev
            ordered_handles.append(long_handle)
    bindings = [{"handle": h, "revision": seen[h]} for h in ordered_handles]
    return cleaned, bindings


def apply_if_revision_bindings(arguments, identifier_table=None):
    """Merge per-op ``if_revision`` bindings into a program dict's canonical ``write_set``."""
    if not isinstance(arguments, dict) or not isinstance(arguments.get("operations"), list):
        return arguments
    cleaned_ops, extracted = extract_if_revision_bindings(arguments["operations"], identifier_table)
    if not extracted and all(not (isinstance(op, dict) and "if_revision" in op) for op in arguments["operations"]):
        return arguments
    out = dict(arguments)
    out["operations"] = cleaned_ops
    existing_write = list(arguments.get("write_set") or ())
    existing_read = list(arguments.get("read_set") or ())
    by_handle = {}
    for entry in existing_read + existing_write:
        if isinstance(entry, dict) and isinstance(entry.get("handle"), str) and isinstance(entry.get("revision"), str):
            resolved_h = _resolve_handle(entry["handle"], identifier_table)
            resolved_r = _resolve_revision(resolved_h, entry["revision"], identifier_table)
            by_handle[resolved_h] = resolved_r
    write_handles = {
        _resolve_handle(e["handle"], identifier_table)
        for e in existing_write
        if isinstance(e, dict) and isinstance(e.get("handle"), str)
    }
    for entry in extracted:
        handle, rev = entry["handle"], entry["revision"]
        if handle in by_handle and by_handle[handle] != rev:
            raise ValueError("if_revision conflicts with declared read_set/write_set revision for %s" % handle)
        if handle not in write_handles:
            existing_write.append(entry)
            write_handles.add(handle)
            by_handle[handle] = rev
    if existing_write:
        out["write_set"] = existing_write
    return out


def compact_script_after_observations(after_payload, detail_limit=DEFAULT_DETAIL_LIMIT, total_limit=DEFAULT_TOTAL_LIMIT):
    """Keep model-facing ``after.objects`` compact while exposing up to ``total_limit`` observations.

    Returns ``(compact_after, observe_payload)``:
    * ``compact_after`` keeps full detail rows for ``objects[:detail_limit]`` (top 24),
      and emits a compact ``compact_revisions`` ``{handle: revision}`` map for rows
      ``detail_limit..total_limit`` (25..128) so ``IdentifierTable.compact`` numbers
      every handle without bloating the response.
    * ``observe_payload`` is a ``{"objects": [...]}`` dict containing all up-to-128
      ``{handle, object_revision}`` pairs (plus ``scene_settings`` when present), ready
      for direct ``IdentifierTable.observe(observe_payload)``.
    """
    if type(detail_limit) is not int or detail_limit < 0:
        raise ValueError("detail_limit must be a non-negative integer")
    if type(total_limit) is not int or total_limit < detail_limit:
        raise ValueError("total_limit must be an integer >= detail_limit")
    if not isinstance(after_payload, dict):
        return {}, {"objects": []}

    raw_objects = after_payload.get("objects")
    rows = [row for row in raw_objects if isinstance(row, dict)] if isinstance(raw_objects, list) else []
    kept = rows[:total_limit]
    overflow = max(0, len(rows) - total_limit)

    detail_rows = [copy.deepcopy(row) for row in kept[:detail_limit]]
    extra_map = {}
    observe_rows = []
    for index, row in enumerate(kept):
        handle = row.get("handle") or row.get("object")
        rev = row.get("object_revision") if isinstance(row.get("object_revision"), str) else row.get("revision")
        if not isinstance(handle, str) or not handle:
            continue
        obs_entry = {"handle": handle}
        if isinstance(rev, str) and FULL_REVISION_RE.fullmatch(rev):
            obs_entry["object_revision"] = rev
            if index >= detail_limit:
                extra_map[handle] = rev
        elif isinstance(row.get("revision_omitted"), dict):
            obs_entry["revision_omitted"] = dict(row["revision_omitted"])
        observe_rows.append(obs_entry)

    compact_after = {k: copy.deepcopy(v) for k, v in after_payload.items() if k not in ("objects", "omitted")}
    compact_after["objects"] = detail_rows
    if extra_map:
        compact_after["compact_revisions"] = extra_map
    prior_omitted = after_payload.get("omitted")
    total_omitted = (prior_omitted if type(prior_omitted) is int and prior_omitted > 0 else 0) + overflow
    if total_omitted > 0:
        compact_after["omitted"] = total_omitted

    observe_payload = {"objects": observe_rows}
    if isinstance(after_payload.get("scene_settings"), dict):
        observe_payload["scene_settings"] = copy.deepcopy(after_payload["scene_settings"])
    return compact_after, observe_payload


def build_self_healing_error(
    error_code,
    message,
    *,
    op_index=None,
    kind=None,
    path=None,
    got=None,
    expected=None,
    retry_with=None,
    signature=None,
    nearest=(),
    current_revision=None,
    scene_changed=False,
    rolled_back=False,
    recoverable=None,
    next_action=None,
    shim_ok=False,
    raw_ok=False,
    errors=None,
):
    """Build a standardized, machine-actionable Structured Error Envelope v2 payload."""
    from . import v330_error_envelope
    return v330_error_envelope.build_self_healing_error(
        error_code,
        message,
        op_index=op_index,
        kind=kind,
        path=path,
        got=got,
        expected=expected,
        retry_with=retry_with,
        signature=signature,
        nearest=nearest,
        current_revision=current_revision,
        scene_changed=scene_changed,
        rolled_back=rolled_back,
        recoverable=recoverable,
        next_action=next_action,
        shim_ok=shim_ok,
        raw_ok=raw_ok,
        errors=errors,
    )
