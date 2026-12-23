# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact rich-query revisions delivered to one native chat request (Codex and Claude).

Packing only records short forms. Inferred bindings become available after the
response write succeeds and its original owner is still current. These are the
host query's hashes, never live revisions or values supplied by a model call.

A Claude plan reads its lookups' results in the next round's prompt
(``providers.ClaudeProvider``), which records the same rows with
``observe_lookups`` just before that prompt is sent, under the later commits and
the fresh observation that prompt carries: the turn observation lists
at most eight objects (``turn_context``), and a plan that then edited an object a
lookup had just shown was refused as having "no revision in your latest
observation".
"""

from . import context_ledger, scene_binding
from .binding_refusals import INEXACT, SEARCH_BUDGET, listing_only
from .identifiers import FULL_REVISION, LONG_HANDLE, IdentifierTable
from .request_fences import DeliveryOwner


def prepare_observation(context, tool, result, table, owner):
    """Snapshot bounded host rows after packing; return a delivery finalizer.

    The caller captures ``table`` before packing and calls the finalizer only
    inside its successful, current-owner response finalization. No transport
    I/O takes place here. Keeping only immutable handle/hash pairs prevents a
    later change to the result dict from becoming different delivered evidence.
    """
    host = getattr(context, "host", None)
    request_owner = getattr(context, "delivery_owner", None)

    def current():
        return (host is not None and isinstance(table, IdentifierTable)
                and getattr(host, "_identifiers", None) is table
                and getattr(context, "short_identifiers", False) and not context.cancelled
                and isinstance(owner, DeliveryOwner) and isinstance(request_owner, DeliveryOwner)
                and owner.parent is request_owner and context.delivery_owner is request_owner
                and owner.fence is not None and owner.fence == context.request_fence
                and owner.current(host) and request_owner.current(host))

    if not current():
        return None
    observed = query_rows(tool, result)
    scene_obs = _scene_settings_obs(tool, result)
    if observed is None and scene_obs is None:
        return None

    def delivered():
        if current():
            if observed:
                table.observe(_rows(observed))
            if scene_obs is not None:
                scene_binding.observe(table, {"scene_settings": scene_obs})

    return delivered


def _clean_omitted(omitted):
    if not isinstance(omitted, dict) or not omitted.get("reason"):
        return None
    return {k: str(omitted[k])[:200] for k in ("reason", "detail", "counts") if omitted.get(k) is not None}


def _scene_settings_obs(tool, result):
    """Immutable snapshot of scene_settings observed by ``angelo_query``, or None."""
    if tool != "angelo_query" or not isinstance(result, dict) or result.get("error") or result.get("success") is False:
        return None
    cand = result.get("observed_scene_settings")
    if not isinstance(cand, dict):
        for entry in result.get("results") or ():
            if not isinstance(entry, dict) or not entry.get("ok") or not isinstance(entry.get("data"), dict):
                continue
            kind, data = entry.get("kind"), entry["data"]
            if kind == "SETTINGS" and isinstance(data.get("handle"), str):
                cand = data
            elif kind == "SUMMARY" and isinstance(data.get("scene_settings"), dict):
                cand = data["scene_settings"]
    if not isinstance(cand, dict):
        return None
    handle = cand.get("handle")
    if not isinstance(handle, str) or not LONG_HANDLE.fullmatch(handle):
        return None
    rev = cand.get("revision") if "revision" in cand else cand.get("object_revision")
    if isinstance(rev, str) and FULL_REVISION.fullmatch(rev):
        return {"handle": handle, "revision": rev}
    omitted = _clean_omitted(cand.get("revision_omitted"))
    return {"handle": handle, "revision_omitted": omitted} if omitted else None


def _omitted(tool, row):
    """Why a lookup row shows no exact revision (``binding_refusals``), so a refusal states the lookup's reason.

    A search shares one read budget across its rows, so a row it ran out before says nothing about the object
    (``SEARCH_BUDGET``: angelo_scene_object reads it with a budget of its own); a detail lookup over its own
    budget, or any row with limitations, cannot bind the object as it is.
    """
    limitations = row.get("revision_limitations")
    limitations = [str(code)[:64] for code in limitations if isinstance(code, str)][:8] if isinstance(
        limitations, list) else []
    if tool == "angelo_query":
        cleaned = _clean_omitted(row.get("revision_omitted"))
        if cleaned is not None and (not limitations or not listing_only(cleaned)):
            return cleaned
    reason = row.get("uncertain_reason")
    if not limitations and reason == "original_state_work_budget":
        return ({"reason": SEARCH_BUDGET} if tool == "angelo_scene_search"
                else {"reason": "BUDGET", "detail": "original_state_work_budget"})
    if limitations or (isinstance(reason, str) and reason):
        return {"reason": "UNSUPPORTED", "detail": ", ".join(limitations) or reason[:64]}
    return {"reason": INEXACT, "detail": tool}  # No reason stated: never claimed unreadable; still not bound.


def query_rows(tool, result):
    """``(handle, exact revision or None, revision_omitted or None)`` of each object a successful search or detail
    shows, else None."""
    if not isinstance(result, dict) or result.get("error") or result.get("success") is False:
        return None
    if tool == "angelo_scene_search":
        rows = result.get("objects")
        if not isinstance(rows, list):
            return None
    elif tool == "angelo_scene_object":
        rows = result["objects"] if isinstance(result.get("objects"), list) else [result]
    elif tool == "angelo_query":
        rows = result.get("observed_objects")
        if not isinstance(rows, list):
            return None
    else:
        return None  # Never infer from arbitrary script output or nested metadata.
    observed = []
    for row in rows:
        handle = (row.get("object") or row.get("handle")) if isinstance(row, dict) else None
        if not isinstance(handle, str) or not LONG_HANDLE.fullmatch(handle):
            continue
        revision = row.get("object_revision") if "object_revision" in row else row.get("revision")
        exact = (row.get("revision_exact") is True and row.get("program_revision_supported", True) is True
                 and (row.get("revision_limitations") or []) == [] and not row.get("uncertain_reason")
                 and isinstance(revision, str) and FULL_REVISION.fullmatch(revision))
        # A present inexact row revokes older inferred authority unless only the search's budget left it
        # inexact (binding_refusals.listing_only); missing page rows are untouched. Detail-section/page
        # truncation does not by itself make an individual object's separately proven revision inexact.
        observed.append((handle, revision, None) if exact else (handle, None, _omitted(tool, row)))
    return tuple(observed)


def _rows(observed):
    return {"objects": [{"handle": handle, "object_revision": revision, "revision_omitted": omitted}
                        for handle, revision, omitted in observed]}


def compacted(context, value, operations, results, observation=None):
    """A Claude plan's results in the context's short identifiers, its lookups recorded for the next round.

    Call while the request still owns the turn, just before the prompt that
    carries ``value`` is sent. ``operations`` are the plan's ``{tool, arguments}``
    and ``results`` theirs, in order; ``observation`` is the continuation's
    fresh observation (long forms), already compacted (``observe_lookups``).
    """
    compact = getattr(context, "compact_identifiers", None)
    if not callable(compact):
        return value
    value = compact(value)  # Numbers the results' handles first.
    observe_lookups(context, operations, results, observation)
    return value


def observe_lookups(context, operations, results, observation=None):
    """Record what a Claude plan's searches and details showed, for its next round's inferred bindings.

    Call after the context compacted the results (which numbers their handles).
    A context without short identifiers (voice) has nothing to bind. Each
    object's latest view wins: the plan's results in order (a lookup's rows, a
    commit's post-commit revisions), then ``observation``, the fresh one the
    prompt carries. Rows recorded after it would rebind an object an edit later in
    the plan had changed to its pre-edit revision, and let an inexact
    (budget-truncated) row revoke the observation's exact one.
    """
    table = getattr(getattr(context, "host", None), "_identifiers", None)
    if not getattr(context, "short_identifiers", False) or not isinstance(table, IdentifierTable):
        return
    for operation, result in zip(operations, results):
        tool = operation.get("tool") if isinstance(operation, dict) else None
        rows = query_rows(tool, result)
        if rows:
            table.observe(_rows(rows))
        scene_obs = _scene_settings_obs(tool, result)
        if scene_obs is not None:
            scene_binding.observe(table, {"scene_settings": scene_obs})
        context_ledger.observe_committed(table, result)  # Already recorded once; again, as the later view.
    if isinstance(observation, dict) and not observation.get("error"):
        table.observe(observation)
        scene_binding.observe(table, observation)
