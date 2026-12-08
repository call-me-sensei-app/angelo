# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Immutable teardown ownership, native cleanup residue and admission gate.

Retained Main identities live outside individual program jobs so releasing a
writer cannot hide surviving temporary data. Native cleanup refusals stay
protected until fresh native proof or a proved document/Main replacement
retires them."""

import uuid

from .program_dependencies import _bpy, _main_ids, _uid
from .program_jobs import ProgramError
from .refusal_codes import refusal_code, refusal_details

_pending_cleanup = {}


class CleanupRecord(dict):
    """Exact residual identities, with no authority to bypass native refusal."""

    def __init__(self, identities, *, native_proof_required=False, reason="", native_rows=(), unknown=(),
                 unresolved=False, completeness_uncertain=False, document=None, main_pointer=None):
        super().__init__(identities)
        self.native_proof_required = native_proof_required
        self.reason = str(reason)[:1000]
        self.native_rows = native_rows
        self.unknown = unknown
        self.unresolved = unresolved
        self.completeness_uncertain = completeness_uncertain
        self.document = document
        self.main_pointer = main_pointer


def _filtered_cleanup(identities, previous):
    return CleanupRecord(identities, native_proof_required=getattr(previous, "native_proof_required", False),
                         reason=getattr(previous, "reason", ""), unknown=getattr(previous, "unknown", ()),
                         native_rows=getattr(previous, "native_rows", ()),
                         unresolved=getattr(previous, "unresolved", False), document=getattr(previous, "document", None),
                         completeness_uncertain=getattr(previous, "completeness_uncertain", False),
                         main_pointer=getattr(previous, "main_pointer", None))


def cleanup_error_text(error):
    """Bound cleanup diagnostics without executing exception string/truth hooks."""
    try:
        arguments = BaseException.args.__get__(error)
        if type(arguments) is tuple and arguments and type(arguments[0]) is str:
            return arguments[0][:1000]
    except Exception:
        pass
    return "Native cleanup raised an exception"


def current_main_pointer():
    """Read native StructRNA's Main pointer; a missing identity proves nothing."""
    try:
        pointer = _bpy().data.as_pointer()
    except Exception:
        return None
    return pointer if type(pointer) is int and pointer > 0 else None


def _document_identity(document):
    return (document if type(document) is tuple and len(document) == 2
            and type(document[0]) is str and type(document[1]) is int else None)


def _native_identities(rows):
    return {uid: kind for _address, uid, kind in rows}


def retain_native_residue(remaining, unknown, reason, *, document, main_pointer, uncertain=False):
    """Receive validated native provenance without promoting it to deletion rights.

    These are last-native-observed rows, not a current post-tick membership proof.
    Python's removable-ID inventory can omit Key and other native Main members.
    Retirement therefore requires native proof or successful document/Main replacement.
    """
    if not remaining and not unknown and not uncertain:
        return {}
    rows, unknown = tuple(dict.fromkeys(remaining)), tuple(dict.fromkeys(unknown))
    document = _document_identity(document)
    for key, record in list(_pending_cleanup.items()):
        if (getattr(record, "unresolved", False) and record.document == document
                and record.main_pointer == main_pointer):
            uncertain = uncertain or record.completeness_uncertain
            if record.reason and record.reason != reason:
                reason = record.reason[:500] + "; " + reason[:500]
            # Keep exact native receipts for retiring residue. Python's cleanup uses only the UID and ID type.
            rows = tuple(dict.fromkeys((*record.native_rows, *rows)))
            unknown = tuple(dict.fromkeys((*record.unknown, *unknown)))
            _pending_cleanup.pop(key, None)
    retained = _native_identities(rows)
    for key, record in list(_pending_cleanup.items()):
        if record.unresolved:
            continue  # A receipt in another native Main remains its own evidence.
        rest = {uid: kind for uid, kind in record.items() if retained.get(uid) != kind}
        if len(rest) != len(record):
            if rest:
                _pending_cleanup[key] = _filtered_cleanup(rest, record)
            else:
                _pending_cleanup.pop(key, None)
    _pending_cleanup[str(uuid.uuid4())] = CleanupRecord(retained, native_proof_required=True, reason=reason,
        native_rows=rows, unknown=unknown, unresolved=True, completeness_uncertain=uncertain,
        document=document, main_pointer=main_pointer)
    detail = reason or "Native stage registration retained unresolved temporary data"
    if unknown or uncertain:
        detail += "; native membership remains unresolved and requires proof or successful document replacement"
    return {"cleanup_error": detail[:1000], "cleanup_warning": True, "cleanup_pending": True,
            "temporary_ids_remaining": len({entry for record in _pending_cleanup.values() for entry in record.items()})}


def retire_native_receipt(document, main_pointer, removed):
    """Consume exact kernel/scope-valid removal proof supplied by the bound adapter."""
    document = _document_identity(document)
    if document is None or type(main_pointer) is not int or main_pointer <= 0:
        return
    removed = set(removed)
    for key, record in list(_pending_cleanup.items()):
        if (not getattr(record, "unresolved", False) or record.document != document
                or record.main_pointer != main_pointer):
            continue
        remaining = tuple(row for row in record.native_rows if row not in removed)
        unknown = tuple(row for row in record.unknown if row not in removed)
        if remaining or unknown or record.completeness_uncertain:
            retained = _filtered_cleanup(_native_identities(remaining), record)
            retained.native_rows, retained.unknown = remaining, unknown
            _pending_cleanup[key] = retained
        else:
            _pending_cleanup.pop(key, None)


def retire_native_residue_after_load(document):
    """Successful load_post only: retire uncertainty for a proved replaced Main."""
    document, main_pointer = _document_identity(document), current_main_pointer()
    if document is None or main_pointer is None:
        return
    for key, record in list(_pending_cleanup.items()):
        if (getattr(record, "unresolved", False) and record.document is not None
                and record.main_pointer is not None and record.document[0] != document[0]
                and record.main_pointer != main_pointer):
            _pending_cleanup.pop(key, None)


def retire_native_residue_after_settings_restore(document, main_pointer):
    """Checked settings-Undo Before restore only: Main was decoded from pre-commit Before, retiring this scope's residue."""
    document = _document_identity(document)
    if document is None or type(main_pointer) is not int or main_pointer <= 0:
        return
    for key, record in list(_pending_cleanup.items()):
        if (getattr(record, "unresolved", False) and record.document == document
                and record.main_pointer == main_pointer):
            _pending_cleanup.pop(key, None)


# Returned by a guard that itself proved its captured identities are gone, so an
# enclosing guard over the same live set need not scan Main again.
VERIFIED_REMOVAL = object()


def retain_cleanup(identities, *, reason=""):
    """Keep exact ownership after a job drops its potentially freed RNA wrappers."""
    from .program_commit_scope import active
    protected = active() is not None or getattr(identities, "native_proof_required", False)
    reason = reason or getattr(identities, "reason", "") or (
        "Native cleanup requires a fresh ownership/closure/reference proof before any later removal" if protected else "")
    new = dict(identities)
    promoted = {}
    for key, retained in list(_pending_cleanup.items()):
        ordinary = dict(retained)
        for uid, kind in retained.items():
            if new.get(uid) == kind:
                new.pop(uid)
                if protected and not getattr(retained, "native_proof_required", False):
                    promoted[uid] = kind
                    ordinary.pop(uid)
        if len(ordinary) != len(retained):
            if ordinary:
                _pending_cleanup[key] = _filtered_cleanup(ordinary, retained)
            else:
                _pending_cleanup.pop(key, None)
    new.update(promoted)
    if new:
        _pending_cleanup[str(uuid.uuid4())] = CleanupRecord(new, native_proof_required=protected, reason=reason)


def protected_cleanup(identities):
    """A later public remover cannot acquire a prior refused native closure."""
    return any(getattr(retained, "native_proof_required", False)
               and (any(identities.get(uid) == kind for uid, kind in retained.items())
                    or any(identities.get(uid) == kind for _address, uid, kind in retained.unknown))
               for retained in _pending_cleanup.values())


def cleanup_identities(ids, previous=None):
    """Capture immutable ownership BEFORE removal; prior captures survive retries."""
    identities = dict(previous or {})
    for block in ids:
        if block is None:
            continue
        try:
            uid = _uid(block)
            if uid:
                # RNA subclasses can change without replacing the ID (e.g.
                # PointLight -> SpotLight). ID.id_type is the stable DNA family.
                identities[uid] = block.id_type
        except ReferenceError:
            continue  # Already freed by an earlier attempt, never inspect again.
    return identities


def _owned_cleanup_ids(identities):
    current = _main_ids() if identities else {}
    return {uid: current[uid] for uid, kind in identities.items()
            if uid in current and current[uid].id_type == kind}


def _remove_owned(identities, remove):
    """Guard every teardown, including an overridden remover that partially fails.

    Only current Main IDs with the captured session number and type may enter
    the ordinary batch fallback. A captured native commit, or residue from its
    refused cleanup, never acquires that fallback. Residual ownership lives
    outside the job, so releasing its writer cannot hide the remaining IDs.
    """
    from .program_commit_scope import active
    scoped = active() is not None
    blocked = not scoped and protected_cleanup(identities)
    error, fallback, verified = None, None, False
    try:
        # Only an inner guard over this same live set returns VERIFIED_REMOVAL;
        # an overridden remover returns anything else and is checked here.
        if blocked:
            raise ProgramError("Retained native stage data needs a fresh native cleanup proof; public retry was not run",
                               code="CLEANUP_FAILED")
        verified = remove() is VERIFIED_REMOVAL
    except Exception as failure:
        error = failure
    remaining = {} if verified else _owned_cleanup_ids(identities)
    if remaining and not scoped and not protected_cleanup(identities):
        try:
            _bpy().data.batch_remove(ids=list(remaining.values()))
        except Exception as failure:
            fallback = failure
        remaining = _owned_cleanup_ids(identities)
    for key, retained in list(_pending_cleanup.items()):
        if getattr(retained, "unresolved", False):
            continue  # A partial Python inventory cannot resolve failed native registration.
        retained = {uid: kind for uid, kind in retained.items()
                    if identities.get(uid) != kind or uid in remaining}
        if retained:
            _pending_cleanup[key] = _filtered_cleanup(retained, _pending_cleanup[key])
        else:
            _pending_cleanup.pop(key, None)
    retain_cleanup({uid: identities[uid] for uid in remaining}, reason="Native stage teardown retained owned IDs")
    # A native receipt covers closure IDs omitted by the public removable-ID inventory.
    reported_remaining, pending = len(remaining), bool(remaining)
    if scoped and type(error) is ProgramError:
        native_count = getattr(error, "temporary_ids_remaining", None)
        if type(native_count) is int:
            reported_remaining = max(reported_remaining, native_count)
        pending = pending or getattr(error, "cleanup_pending", None) is True
    if error is not None or fallback is not None or remaining:
        details = "; ".join(cleanup_error_text(item) for item in (error, fallback) if item is not None)
        state = ("temporary data cleanup is pending" if pending else
                 "owned temporary data was removed" if scoped else "owned temporary data was removed by fallback")
        failure = ProgramError("Native stage teardown failed; " + state + (": " + details if details else ""), code='CLEANUP_FAILED')
        failure.cleanup_error = str(failure)
        failure.cleanup_pending = pending
        failure.temporary_ids_remaining = reported_remaining
        failure.partial_changes_possible = pending
        raise failure from error
    return VERIFIED_REMOVAL


def cleanup_pending():
    """Retry only exact owned Main identities; never follow freed RNA wrappers."""
    from .program_commit_scope import active
    if active() is not None:
        return bool(_pending_cleanup)  # A captured commit cannot borrow another cleanup's authority.
    bpy = _bpy()
    for key, identities in list(_pending_cleanup.items()):
        if getattr(identities, "unresolved", False):
            continue
        owned = list(_owned_cleanup_ids(identities).values())
        if owned and not protected_cleanup(identities):
            from .exact_fence import end
            end()  # Deleting IDs changes Main.
            try:
                bpy.data.batch_remove(ids=owned)
            except Exception:
                pass  # Ownership below remains visible, not dropped on a retry failure.
        identities = _pending_cleanup.get(key)
        if identities is None:
            continue  # A reentrant native refusal promoted this record; never recreate its public authority.
        remaining = {uid: identities[uid] for uid in _owned_cleanup_ids(identities)}
        if remaining:
            _pending_cleanup[key] = _filtered_cleanup(remaining, identities)
        else:
            _pending_cleanup.pop(key, None)
    return bool(_pending_cleanup)


def has_pending_cleanup():
    return bool(_pending_cleanup)


def require_cleanup_complete():
    """Main-thread admission gate; retry cleanup, but never build over residue.

    Every caller asks before any live write of its call (bind, a stage's creation, a suspended stage's resume, an
    inspection or preview of a stage), so the refusal says that nothing of this call reached the scene and that the
    residue is an earlier stage's (another call's, or this call's own before a restage): beside its
    ``scene_changed: false`` it reads as what it is, never as this edit's own failed cleanup (C7b review L-4).
    """
    if has_pending_cleanup() and cleanup_pending():
        protected = any(getattr(record, "native_proof_required", False) for record in _pending_cleanup.values())
        recovery = ("A native cleanup refusal retained exact IDs; automatic public removal is disabled. "
                    "A fresh native ownership/reference proof or durable checkpoint recovery is required."
                    if protected else "Retry cleanup or restore the durable checkpoint.")
        if any(getattr(record, "unresolved", False) for record in _pending_cleanup.values()):
            recovery += (" Native membership is unresolved; retained counts are last-native-observed identities, "
                         "not current membership proof. Python inventory scans cannot clear it. "
                         "Recovery must successfully replace the document and native Main; missing Main identity retains uncertainty.")
        failure = ProgramError("Nothing of this call was applied to the scene: temporary data an earlier staged program "
                               "left could not be cleaned, so new staging and checkpoints are blocked. " + recovery,
                               code='CLEANUP_FAILED')
        failure.cleanup_pending = True
        failure.temporary_ids_remaining = sum(len(record) for record in _pending_cleanup.values())
        raise failure


def _hydration_cleanup_error(error, cleanup):
    """CLEANUP_FAILED for a failed hydration whose own cleanup also failed.

    The hydration failure keeps its classification (``cause_code``). Nothing on
    this path reads the live fingerprint, so an unclassified cause is marked
    ``unclassified_cause`` and the job never states ``scene_changed: false``.
    """
    cause = refusal_code(error)
    failure = ProgramError("Native stage hydration failed: " + str(error)[:1000] + "; " + str(cleanup),
                           code='CLEANUP_FAILED', details=dict(refusal_details(error), cause_code=cause))
    for name in ("cleanup_error", "cleanup_pending", "temporary_ids_remaining", "partial_changes_possible"):
        setattr(failure, name, getattr(cleanup, name))
    failure.unclassified_cause = cause in {"UNKNOWN", "INTERNAL_ERROR"}
    return failure
