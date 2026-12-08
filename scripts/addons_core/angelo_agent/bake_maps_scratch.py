# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The identity of a texture set's scratch images (``bake_maps_steps``), so cleanup removes exactly them.

Contract: doc/angelo/long_jobs.rst, "Node maps".
"""

import uuid

import bpy

from . import bake_maps_held

# Live cleanup uses the session UID and the scratch tag. On disk the scene's reference and copy-stripped
# ownership on the scene and image prove the same ID across renames. Older records can still recover live.
SCRATCH_MARK = "_angelo_bake_scratch"
SCRATCH_REFS = "_angelo_bake_scratch_images"
_PROCESS = uuid.uuid4().hex


def _recorded_in_this_file(uid, process):
    """Whether a record (its session UID and process nonce) was made in the file now open: in this process, and some
    scene, object or material of the file is older than the record. Session UIDs only grow in a process; Undo keeps
    them, while loading a file gives every datablock a new one, newer than any record made before (whichever handler
    order, add-on state or Undo step: review r21)."""
    if process != _PROCESS:
        return False
    return any(each.session_uid <= uid
               for kind in (bpy.data.scenes, bpy.data.objects, bpy.data.materials) for each in kind)


def scratch_record(image):
    """Mark ``image`` as this bake's scratch image; the notes' record of it: [name, token, session UID, nonce]."""
    token = uuid.uuid4().hex
    image[SCRATCH_MARK] = token
    bake_maps_held.mark(image, token)
    return [image.name, token, image.session_uid, _PROCESS]


def _valid(record):
    """Whether a notes record is ``scratch_record``'s shape; a name alone or anything else proves nothing."""
    return (isinstance(record, (list, tuple)) and len(record) == 4 and isinstance(record[1], str)
            and len(record[1]) == 32 and isinstance(record[2], int) and isinstance(record[3], str))


def _is(value, kind):
    """``value`` is a ``kind`` (an RNA struct name, as ``bl_rna`` gives it; an ID property group's class name)."""
    rna = getattr(value, "bl_rna", None)
    return getattr(rna, "identifier", None) == kind if rna is not None else type(value).__name__ == kind


def _owned(image, token):
    return (image is not None and _is(image, "Image") and getattr(image, "library", True) is None
            and image.get(SCRATCH_MARK) == token)


def _refs(scene):
    """``scene``'s scratch image references (an ID property group), or None (none, or anything else saved there,
    a datablock included)."""
    try:
        refs = scene.get(SCRATCH_REFS) if scene is not None else None
    except (AttributeError, ReferenceError):   # A scene removed meanwhile.
        return None
    return refs if refs is not None and _is(refs, "IDPropertyGroup") else None


def hold_scratch(scene, notes):
    """Keep on ``scene`` a reference to each scratch image ``notes`` records (by token; saved with the file), so a
    reopened file's cleanup finds the datablock itself (``_find``). Never raises: the notes are recorded
    either way, and the live cleanup needs no reference."""
    try:
        if scene is None:
            return
        if SCRATCH_REFS not in scene.keys():   # Absent only: a null saved there is a value too (review r16).
            scene[SCRATCH_REFS] = {}
        refs = _refs(scene)
        if refs is None:   # Something else is saved under the key: left as it is (it may hold the only user of a
            return         # datablock); this set's images are then removed live only (review r15).
        for record in notes.get("images") or []:
            if _valid(record) and record[1] not in refs:
                live = _find(record)   # Its identity alone: the step's nodes already use it (review r14).
                if live and bake_maps_held.mark(scene, record[1]):
                    refs[record[1]] = live[0]
                    notes.setdefault("held", []).append(record[1])   # Installed here: cleanup's proof (r18).
    except (AttributeError, KeyError, ReferenceError, RuntimeError, TypeError):
        pass


def references_released(notes, scene):
    refs = _refs(scene)
    return refs is None or all(token not in refs for token in notes.get("held", ()))


def remove_scratch(notes, scene=None, *, recover, defer_ids=False):
    """Remove the scratch images ``notes`` records, then drop the references this set installed. Each token's image
    is proven once, before anything is removed (``_find``; a token recorded twice for different records proves
    nothing), and each proven image is removed at most once, while nothing but references uses it. An entry goes only
    when ``hold_scratch`` installed it (``notes["held"]``) and it still names that proven image or nothing (the image
    removed); a reference to anything else, a copy that took over a token included, a null this set never
    installed, and any other key stay: each may be some datablock's only user (2.2.0 bake reviews r16 to r18)."""
    proven, conflicts, recorded = {}, set(), {}
    for record in notes.get("images") or []:   # A token recorded for two identities proves neither (review r19).
        if _valid(record) and recorded.setdefault(record[1], tuple(record)) != tuple(record):
            conflicts.add(record[1])
    for record in notes.get("images") or []:
        if not _valid(record) or record[1] in conflicts:
            continue
        if recover and scene is not None and not bake_maps_held.owns(scene, record[1]):
            continue  # A scene that did not hold this scratch image cannot recover it, even in this file.
        found = _find(record, scene if recover else None)
        image = found[0] if found else None
        token = record[1]
        if token in proven and proven[token] != image:
            conflicts.add(token)
        proven[token] = image
    if defer_ids:
        # Drop only the references we own. The live UID and image token still identify the
        # scratch image for the timer, and a partial scene write cannot follow these links.
        held = {token for token in notes.get("held", ()) if isinstance(token, str)}
        for token in held & (proven.keys() - conflicts):
            bake_maps_held.release_reference(proven[token], token, scene, SCRATCH_REFS)
        return notes.get("images") or []
    removed = set()
    for token, image in proven.items():
        if token in conflicts:
            continue
        if image is None:
            if not recover:
                removed.add(token)
        else:
            try:
                if _unused(image):
                    bpy.data.images.remove(image)
                    removed.add(token)
            except (AttributeError, ReferenceError, RuntimeError, TypeError):
                continue  # Keep this record, and still release the images that were removed.
    held = {token for token in notes.get("held", ()) if isinstance(token, str)}
    blocked = set()
    for each in [scene] if scene is not None else list(bpy.data.scenes):
        for token in held & removed:
            if not bake_maps_held.release_reference(None, token, each, SCRATCH_REFS):
                blocked.add(token)
        refs = _refs(each)
        if refs is not None and not refs.keys():
            del each[SCRATCH_REFS]
    finished = removed - blocked
    return [record for record in notes.get("images") or [] if not _valid(record) or record[1] not in finished]


def _unused(image):
    """Whether nothing but scratch references uses ``image`` (each holds one user)."""
    held = 0
    for scene in bpy.data.scenes:
        refs = _refs(scene)
        held += sum(1 for value in (refs.values() if refs is not None else ()) if value == image)
    return image.users <= held


def _find(record, scene=None):
    """At most one image, by live session UID or by the referenced ID's durable ownership."""
    if not _valid(record):
        return []
    _name, token, uid, process = record
    if _recorded_in_this_file(uid, process):   # The same session and file: the datablock itself, or nothing.
        return [image for image in bpy.data.images if image.session_uid == uid and _owned(image, token)]
    refs = _refs(scene)
    image = refs.get(token) if refs is not None else None   # None once that datablock was removed.
    if (_owned(image, token) and bake_maps_held.owns(image, token) and bake_maps_held.owns(scene, token)):
        return [image]
    return []
