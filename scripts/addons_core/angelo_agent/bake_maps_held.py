# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Identity for a bake's material edits and temporary datablocks, live and in a saved restore tag."""

import uuid

from . import card_identity

PROCESS = uuid.uuid4().hex
REFERENCES = "_angelo_bake_resources"
# Native ID copy and make-local discard these tokens (lib_id.cc and scene.cc).
OWNERSHIP = "_angelo_bake_ownership"
OWNER_PREFIX = "_angelo_bake_owner_"   # Previous builds, for removing a proven live ID's old mark.
RESOURCE_TYPES = {"images": "Image", "materials": "Material", "meshes": "Mesh",
                  "node_groups": "NodeTree", "objects": "Object"}


def property_group(block, name):
    try:
        value = block.get(name) if block is not None else None
    except (AttributeError, ReferenceError):
        return None
    return value if type(value).__name__ == "IDPropertyGroup" else None


def mark(block, token):
    if OWNERSHIP not in block:
        block[OWNERSHIP] = {}
    marks = property_group(block, OWNERSHIP)
    if marks is None:
        return False
    marks[token] = 1
    return True


def unmark(block, token):
    marks = property_group(block, OWNERSHIP)
    if marks is not None and token in marks:
        del marks[token]
        if not marks.keys():
            del block[OWNERSHIP]


def owns(block, token):
    marks = property_group(block, OWNERSHIP)
    return marks is not None and marks.get(token) == 1


def hold(block, scene=None):
    """Record an ID; when saving is possible keep its exact reference on the scene that owns the job."""
    record = {"name": block.name, "uid": block.session_uid, "process": PROCESS}
    if scene is None:
        return record
    try:
        if REFERENCES not in scene:
            scene[REFERENCES] = {}
        refs = property_group(scene, REFERENCES)
        if refs is not None:
            key = uuid.uuid4().hex
            try:
                if mark(block, key) and mark(scene, key):
                    refs[key] = block
                    record.update(ref=key, scene_uid=scene.session_uid)
            finally:
                if "ref" not in record:
                    unmark(block, key)
                    unmark(scene, key)
    except (AttributeError, KeyError, ReferenceError, RuntimeError, TypeError, ValueError):
        pass   # A scene that cannot hold a reference still permits live cleanup by UID.
    return record


def resolve(collection, record, scene=None, *, recover=False):
    """Find the live UID or prove a saved reference with ownership on both the scene and resource."""
    if not isinstance(record, dict) or type(record.get("uid")) is not int:
        return None   # Older name-only records cannot prove which resource to touch.
    same_process = record.get("process") == PROCESS
    scene_uid = record.get("scene_uid")
    same_scene = scene is not None and scene.session_uid == scene_uid
    if same_process and (not recover or scene_uid is None or same_scene):
        found = card_identity.find(collection, record["uid"], record.get("name"))
        if found is not None:
            return found if found.library is None else None
    if not recover or scene is None or (same_process and same_scene):
        return None
    refs = property_group(scene, REFERENCES)
    key = record.get("ref")
    if refs is None or not isinstance(key, str) or type(scene_uid) is not int or not owns(scene, key):
        return None
    candidate = refs.get(key)

    import bpy
    if (isinstance(candidate, getattr(bpy.types, RESOURCE_TYPES[collection])) and candidate.library is None
            and owns(candidate, key)):
        return candidate
    return None


def release_reference(block, key, scene, property_name):
    """Release a held reference or report that it now points to a different ID."""
    refs = property_group(scene, property_name)
    if refs is not None and key in refs:
        current = refs[key]
        if current is not None and current != block:
            return False
        del refs[key]
    unmark(scene, key)
    if refs is not None and not refs.keys():
        del scene[property_name]
    return True


def release(block, record, scene):
    """Return whether the record's proof could be released after restore or removal."""
    key = record.get("ref") if isinstance(record, dict) else None
    if not isinstance(key, str):
        return True   # No scene reference was recorded.
    if type(record.get("scene_uid")) is not int or not release_reference(block, key, scene, REFERENCES):
        return False
    unmark(block, key)
    if block is not None and block.get(OWNER_PREFIX + key) == record.get("scene_uid"):
        del block[OWNER_PREFIX + key]
    return True


def take(collection, record, scene=None):
    """Release a live resource the job has finished with."""
    return release(resolve(collection, record, scene), record, scene)


def remove_unused(collection, record, scene, *, recover):
    """Remove a proven unneeded ID. Return False while its ownership or independent users remain unresolved."""
    import bpy
    block = resolve(collection, record, scene, recover=recover)
    if block is None:
        if recover:
            return False
    else:
        refs = property_group(scene, REFERENCES)
        held = refs is not None and refs.get(record.get("ref", "")) == block
        if block.users > int(held):
            return False
        getattr(bpy.data, collection).remove(block)
    return release(None, record, scene)


def cage_record(cage, scene):
    """Record both datablocks a generated cage owns; the object may later be assigned another mesh."""
    object_record = hold(cage, scene)
    try:
        return {"object": object_record, "mesh": hold(cage.data, scene)}
    except BaseException:
        release(cage, object_record, scene)
        raise


def remove_cage(record, scene, *, recover):
    if not isinstance(record, dict) or not {"object", "mesh"} <= record.keys():
        return record
    import bpy
    pending = dict(record)
    identity = record["object"]
    if identity is not None:
        cage = resolve("objects", identity, scene, recover=recover)
        if cage is not None or not recover:
            if cage is not None:
                bpy.data.objects.remove(cage)
            if release(None, identity, scene):
                pending["object"] = None
    identity = record["mesh"]
    if identity is not None:
        if remove_unused("meshes", identity, scene, recover=recover):
            pending["mesh"] = None
    return pending if pending["object"] is not None or pending["mesh"] is not None else None
