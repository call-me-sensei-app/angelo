# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The stage's teardown recheck (AUD-PB-01): of a stage that ran a wrapped operation, nothing the open document uses
is removed with it, and what was kept is reported.

A handler can give one of the stage's data-blocks to the document after the run's last claim (each poll ends by
suspending the stage, so the window is the rest of that poll). ``spared`` asks Blender who uses the stage's live IDs
(``wrapped_op_guards.document_side``, the claim's own question) and keeps every one the document uses, with what it
uses in turn, and with what Blender would delete along with it: removing a mesh, curve or lattice also deletes its
shape-key block (which ``bpy.data.shape_keys`` cannot remove, so no inventory lists it), so a shape-key block the
document uses (a driver's target) keeps its owner, and that owner keeps what it uses. What was kept is recorded in
the stage's ``extras`` (``document_kept``, carried through suspension), and the job's result names it with partial
changes possible (``report_kept``).

When the recheck cannot run (its inventory or Blender's answer fails), every stage ID is kept, the teardown finishes,
and ``unproven_error`` reports it as a cleanup failure with partial changes possible: the IDs stay in the document,
never removed on a guess. A later teardown of the same stage, whose recheck runs, removes what the document does not
use. Main thread only.
"""

KEPT_NAMES = 8   # Named in a result; the count is always the full one.


def _shape_key(block):
    """The shape-key block Blender deletes along with ``block`` (a mesh, curve or lattice), or None."""
    try:
        return getattr(block, "shape_keys", None)
    except ReferenceError:
        return None


def eligible(stage):
    """Whether ``stage`` ran a wrapped operation (only then is its teardown rechecked)."""
    context = getattr(stage, "context", None)
    return context is not None and bool(context.extras.get("wrapped_ran"))


def kept_any(stage):
    """Whether the stage's teardown kept anything as the document's, or could not prove it."""
    extras = getattr(stage, "extras", None) or {}
    return bool(extras.get("document_kept") or extras.get("cleanup_unproven"))


def spared(stage, live):
    """Of ``live`` (the stage's validated Main IDs by session number), the session numbers to keep: every ID the document uses, the
    fixpoint of what those use, and the owner of any kept shape-key block (deleting the owner deletes it). Empty for
    a stage that never ran a wrapped operation. Raises when the recheck cannot run (the caller keeps everything)."""
    if not live or not eligible(stage):
        return set()
    from .wrapped_op_guards import document_side
    candidates = list(live.values())
    keys = {key for key in map(_shape_key, candidates) if key is not None}
    candidates += [key for key in keys if key not in live.values()]
    inside = set(candidates)
    kept = document_side(candidates, inside)
    while True:   # A kept shape-key block keeps its owner; the owner then keeps what it uses.
        owners = {key.user for key in kept if key in keys and key.user is not None} - kept
        owners = {owner for owner in owners if owner in inside}
        if not owners:
            break
        kept = document_side(candidates, inside, kept | owners)
    if kept:
        names = set(stage.extras.get("document_kept", ())) | {"%s %s" % (block.id_type, block.name) for block in kept}
        stage.extras["document_kept"] = sorted(names)
    return {int(block.session_uid) for block in kept}


def unproven(stage, error, identities):
    """Record why the recheck could not run; every ID in ``identities`` (session numbers) is kept."""
    reason = "%s: %s" % (type(error).__name__, error)
    extras = getattr(stage, "extras", None)
    if isinstance(extras, dict):
        extras["cleanup_unproven"] = reason
        extras["cleanup_unproven_count"] = len(identities)
    print("Angelo: a stage's data-blocks could not be rechecked, so all are kept: " + reason)


def unproven_error(stage):
    """The cleanup failure an unproven recheck ends the teardown with (``CLEANUP_FAILED``, partial changes possible,
    nothing pending: the kept IDs are the document's until a recheck proves otherwise)."""
    from .program_job_state import ProgramError
    extras = getattr(stage, "extras", None) or {}
    count = extras.get("cleanup_unproven_count", 0)
    failure = ProgramError("Angelo could not check whether the open file uses %s of the staged program's data-blocks, "
                           "so they were left in the file: %s" % (count or "any", extras.get("cleanup_unproven", "")),
                           code="CLEANUP_FAILED")
    failure.cleanup_error = str(failure)
    failure.cleanup_pending = False
    failure.partial_changes_possible = True
    failure.temporary_ids_remaining = count
    return failure


def stage_facts(stage):
    """Kept-ID or unproven-recheck facts already recorded on ``stage`` (pure Python, safe off the main thread)."""
    extras = getattr(stage, "extras", None)
    if not isinstance(extras, dict):
        return {}
    facts = {}
    kept = extras.get("document_kept")
    if kept:
        kept = list(kept)
        facts["document_kept"] = kept[:KEPT_NAMES]
        facts["document_kept_count"] = len(kept)
        facts["partial_changes_possible"] = True
    reason = extras.get("cleanup_unproven")
    if reason:
        facts.update(partial_changes_possible=True, cleanup_warning=True, cleanup_error=str(reason)[:1000])
        count = extras.get("cleanup_unproven_count")
        if type(count) is int and count > 0:
            facts["temporary_ids_remaining"] = count
    return facts


def cancel_cleanup_error(result, error, *, prepared=False):
    """Apply a teardown exception from ``ProgramJob.cancel()``, preserving structured residue counts."""
    from .program_job_state import _native_error_attributes, native_preparation_error_result
    attributes = _native_error_attributes(error) if prepared else {}
    message = (native_preparation_error_result(error)["error"] if prepared else str(error))[:1000]
    remaining = (dict.get(attributes, "temporary_ids_remaining", 0) if prepared
                 else getattr(error, "temporary_ids_remaining", 0))
    partial = (dict.get(attributes, "partial_changes_possible", False) if prepared
               else getattr(error, "partial_changes_possible", False))
    pending = (dict.get(attributes, "cleanup_pending", None) if prepared
               else getattr(error, "cleanup_pending", None))
    result.update(cleanup_error=message, cleanup_warning=True,
                  message="Stopped before commit; no live changes were applied. Temporary data teardown reported a cleanup warning.")
    if type(remaining) is int and remaining > 0:
        result["temporary_ids_remaining"] = remaining
    if partial is True:
        result["partial_changes_possible"] = True
        if pending is not True and result.get("scene_changed") is False:
            result.pop("scene_changed", None)
    return result


def kept_facts(result):
    """Of a cancelled or failed job's ``result``, what its teardown kept or left uncertain."""
    if not isinstance(result, dict):
        return {}
    facts = {}
    if result.get("document_kept"):
        kept = list(result["document_kept"])
        facts["document_kept"] = kept[:KEPT_NAMES]
        facts["document_kept_count"] = (result["document_kept_count"]
                                        if type(result.get("document_kept_count")) is int else len(kept))
        facts["partial_changes_possible"] = True
    if result.get("partial_changes_possible"):
        facts["partial_changes_possible"] = True
    for key in ("cleanup_pending", "cleanup_warning", "temporary_ids_remaining"):
        if result.get(key):
            facts[key] = result[key]
    return facts


def cleanup_facts(result):
    """Controller-facing teardown evidence from a cancelled or failed job's ``result``."""
    if not isinstance(result, dict):
        return {}
    facts = kept_facts(result)
    if result.get("cleanup_error"):
        facts["staging_cleanup_failed"] = True
        facts["cleanup_error"] = result["cleanup_error"]
    return facts


def prepared_cleanup(result):
    """Teardown evidence for ``ProgramCommitController.prepare_native_finish``."""
    if not isinstance(result, dict):
        return {}
    cleanup = {name: result[name] for name in ("cleanup_error", "cleanup_warning", "cleanup_pending",
                                               "temporary_ids_remaining") if name in result}
    cleanup.update(kept_facts(result))
    return cleanup


def merge_kept(first, second):
    """Merge ``document_kept`` and ``document_kept_count`` from two result/cleanup mappings."""
    names = list(first.get("document_kept") or ()) + list(second.get("document_kept") or ())
    if not names:
        return {}
    unique = sorted(dict.fromkeys(names))
    count = max(len(unique), first.get("document_kept_count") if type(first.get("document_kept_count")) is int else 0,
                second.get("document_kept_count") if type(second.get("document_kept_count")) is int else 0)
    return {"document_kept": unique[:KEPT_NAMES], "document_kept_count": count}


def merge_cleanup(first, second):
    """Combine two teardown-fact mappings without losing kept names, counts, errors or uncertainty."""
    if not first:
        return dict(second) if second else {}
    if not second:
        return dict(first)
    merged = dict(first)
    merged.update(second)
    merged.update(merge_kept(first, second))
    a, b = first.get("cleanup_error"), second.get("cleanup_error")
    if type(a) is str and type(b) is str and a and b and a != b:
        merged["cleanup_error"] = a[:500] + "; " + b[:1000]
    a, b = first.get("temporary_ids_remaining"), second.get("temporary_ids_remaining")
    if type(a) is int and type(b) is int:
        merged["temporary_ids_remaining"] = max(a, b)
    for flag in ("partial_changes_possible", "cleanup_warning", "cleanup_pending", "staging_cleanup_failed"):
        if first.get(flag) or second.get(flag):
            merged[flag] = True
    return merged


_CLEAN_CANCEL_NOTE = "Uncommitted staged edits were discarded; committed user history was not undone."
_DEFERRED_CLEANUP_NOTE = "Commit ownership was revoked; staged cleanup runs on the next safe UI tick."


def apply_cleanup(result, cleanup, request_checkpoint=None):
    """Merge teardown ``cleanup`` onto a tool ``result`` without leaving stale clean-state claims."""
    if not cleanup or not isinstance(result, dict):
        return result
    updated = merge_cleanup(result, cleanup)
    uncertain = bool(updated.get("document_kept") or updated.get("partial_changes_possible")
                     or updated.get("staging_cleanup_pending") or updated.get("cleanup_error")
                     or updated.get("cleanup_warning") or updated.get("staging_cleanup_failed"))
    if uncertain:
        updated["partial_changes_possible"] = True
        if updated.get("scene_changed") is False:
            updated.pop("scene_changed", None)
        updated.setdefault("request_checkpoint", request_checkpoint)
    if cleanup.get("staging_cleanup_pending"):
        updated["note"] = _DEFERRED_CLEANUP_NOTE
    elif uncertain and updated.get("note") == _CLEAN_CANCEL_NOTE:
        updated["note"] = "Staged cleanup could not prove a clean discard; inspect retained data before continuing."
    return updated


def report_kept(result, stage):
    """Name in a failed or cancelled job's ``result`` what the stage's teardown kept as the document's: those IDs are
    in the file now, so partial changes are possible and whether the scene changed is not known."""
    if (result.get("refusal_details") or {}).get("document_created"):
        result.pop("scene_changed", None)
        result["partial_changes_possible"] = True
    if not kept_any(stage):
        return result
    extras = getattr(stage, "extras", None) or {}
    kept = extras.get("document_kept")
    result.pop("scene_changed", None)
    result["partial_changes_possible"] = True
    if kept:
        result["document_kept"] = kept[:KEPT_NAMES]
        result["document_kept_count"] = len(kept)
    count = extras.get("cleanup_unproven_count")
    if type(count) is int and count > 0 and type(result.get("temporary_ids_remaining")) is not int:
        result["temporary_ids_remaining"] = count
    return result
