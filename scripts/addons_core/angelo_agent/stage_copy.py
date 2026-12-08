# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Isolated private stage copies that never join live scene-system collections.

Blender's ``ID.copy()`` runs ``BKE_rigidbody_object_copy`` without
``LIB_ID_COPY_RIGID_BODY_NO_COLLECTION_HANDLING``, linking copies of rigid-body
and rigid-body-constraint objects into live Rigid Body World collections and
marking every affected live point cache outdated. Private stage copies use
``_bpy._angelo_stage.copy_isolated`` so live scene-system collections and
simulation cache flags stay byte-identical, failing closed on older binaries
that lack isolated native copy support.

Known limit (untracked callers): production callers always pass a ``track``
callback so stage cleanup owns every allocated ID. When a caller passes
``track=None``, error cleanup via ``_free_untracked_ids`` is best-effort
(removal errors are suppressed), and on the older-binary fallback path in
``copy_isolated_batch`` (neither native helper present), a mid-batch refusal
such as a plain object followed by a rigid-body object can leave the already-
allocated prefix in Main because no tracker retains its identities.
"""

from .program_jobs import ProgramError


def _native_copy_isolated():
    try:
        from _bpy import _angelo_stage
    except ImportError:
        return None
    fn = getattr(_angelo_stage, "copy_isolated", None)
    return fn if callable(fn) else None


def _native_copy_isolated_batch():
    try:
        from _bpy import _angelo_stage
    except ImportError:
        return None
    fn = getattr(_angelo_stage, "copy_isolated_batch", None)
    return fn if callable(fn) else None


def _has_rigid_body_physics(block):
    """True when ``block`` carries rigid-body or constraint settings that Blender's ``ID.copy()`` registers live.

    ``BKE_rigidbody_object_copy`` (``rigidbody.cc``) only links copies into live Rigid Body World
    collections when ``rigidbody_object`` or ``rigidbody_constraint`` is present, so nonphysics
    members (such as a camera placed in a collection assigned to a Rigid Body World) cannot trigger
    that hook and need no scene scan.
    """
    return (getattr(block, "rigid_body", None) is not None
            or getattr(block, "rigid_body_constraint", None) is not None)


def _free_untracked_ids(blocks):
    """Best-effort removal of newly allocated Main IDs that never entered the stage's cleanup ledger.

    Known limit: ``bpy.data.batch_remove`` errors are suppressed rather than re-raised or retried,
    and only IDs still held by the caller/helper are passed for removal.
    """
    blocks = [block for block in blocks if block is not None]
    if not blocks:
        return
    try:
        import bpy
        batch_remove = getattr(getattr(bpy, "data", None), "batch_remove", None)
        if callable(batch_remove):
            batch_remove(ids=blocks)
    except Exception:
        pass


def _finalize_copies(copies, track):
    """Journal every copy with ``track`` (freeing any that cannot be journaled) before checking isolation."""
    tracked, untracked, first_error = [], [], None
    for made in copies:
        if track is None:
            tracked.append(made)
            continue
        try:
            tracked.append(track(made))
        except Exception as error:
            if first_error is None:
                first_error = error
            untracked.append(made)
    if first_error is not None:
        _free_untracked_ids(untracked)
        raise first_error
    for raw, made in zip(copies, tracked):
        checked = raw if made is None else made
        if getattr(checked, "users", 0) and getattr(checked, "users_collection", ()):
            if track is None:
                _free_untracked_ids(copies)
            raise ProgramError("A staged copy joined a live collection during staging", code='INTERNAL_ERROR')
    return tracked


def copy_isolated(block, track=None, *, reject_override=True):
    """Return a private copy that never joins live scene-system collections or resets live caches."""
    if reject_override and (getattr(block, "library", None) is not None
                            or getattr(block, "override_library", None) is not None):
        raise ProgramError("Program inputs cannot be linked or library overrides", code='UNSUPPORTED')
    copy_fn = _native_copy_isolated()
    if copy_fn is not None:
        made = copy_fn(block)
        if made is None:
            raise ProgramError("This datablock cannot be copied into a private stage", code='UNSUPPORTED')
    elif _has_rigid_body_physics(block):
        raise ProgramError("Staging a rigid-body object requires native isolated object copy support",
                           code='UNSUPPORTED')
    else:
        made = block.copy()
    return _finalize_copies((made,), track)[0]


def copy_isolated_batch(sources, count=1, track=None, *, reject_override=True):
    """Return ``len(sources) * count`` isolated private copies (instance-major), validating distinct sources once.

    Known limit when ``track=None``: without a caller-supplied tracker, the older-binary fallback
    path (neither native helper available) allocates one source at a time and can leave an already-
    allocated prefix in Main if a later source is refused (for example a plain object followed by a
    rigid-body object), and ``_free_untracked_ids`` drops removal errors on fault paths.
    """
    sources = tuple(sources)
    if count < 0:
        raise ProgramError("Invalid stage copy count", code='INTERNAL_ERROR')
    if not sources or count == 0:
        return []
    if reject_override:
        for block in sources:
            if (getattr(block, "library", None) is not None
                    or getattr(block, "override_library", None) is not None):
                raise ProgramError("Program inputs cannot be linked or library overrides", code='UNSUPPORTED')
    batch_fn = _native_copy_isolated_batch()
    if batch_fn is not None:
        copies = batch_fn(sources, count)
        if copies is None:
            raise ProgramError("This datablock cannot be copied into a private stage", code='UNSUPPORTED')
        return _finalize_copies(copies, track)
    return [copy_isolated(block, track, reject_override=reject_override)
            for _ in range(count) for block in sources]
