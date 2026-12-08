# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Blender itself does for the Detail Kit's frame (doc/angelo/detail_kit.rst, "Native frame").

Blender keeps the frame at the moment it makes a change (``object_angelo_frame.cc``) and changes this add-on's record
the same way (``object_angelo_frame_record.cc``): Apply Transform and Affect Only Origins move every frame on the mesh
and its record by the inverse of what they moved into it, planned and admitted before anything changes; Copy
Modifiers, Copy to Selected and Outliner drops give a panels copy its new object's world axes (refusing a
destination they cannot place); Duplicate Modifier records the copy with its source's entry; a group assigned to a
modifier enrolls it (pending where no placement can be resolved) and a removed modifier's entry goes. The check
(``detail_frame``) then finds the record consistent. ``native_objects`` is ``_bpy._angelo_updates.objects``: the
updated objects that hold panels or a record, found without walking every update in Python; ``any_group`` and
``objects_with`` are its gate and sweep. On a binary without them, the frame check walks in Python.
"""

# Keys only development builds of this feature wrote (never released); removed when a holder is next recorded.
DEV_OBJECT_KEYS = ("angelo_applied_log", "angelo_copied_in", "angelo_frame_revision", "angelo_frame_writes")
DEV_MESH_KEYS = ("angelo_transform_log", "angelo_transform_log_id")
_native = [None]   # ``_bpy._angelo_updates`` once looked up: the module, or False on a binary without it.
python_walk = [False]   # The frame benchmark's A/B arm: find holders by the Python walk even with the native query.


def _module():
    native = _native[0]
    if native is None:
        try:
            from _bpy import _angelo_updates as native
        except ImportError:
            native = False
        if native and not callable(getattr(native, "objects", None)):
            native = False   # An older binary's module: none of it is relied on.
        _native[0] = native
    return native or None


def forget_dev_keys(obj):
    for key in DEV_OBJECT_KEYS:
        if key in obj:
            del obj[key]
    mesh = obj.data
    if mesh.library is None and mesh.override_library is None:
        for key in DEV_MESH_KEYS:
            if key in mesh:
                del mesh[key]


def retire(obj):
    """An object that no longer holds panels keeps no frame bookkeeping."""
    for key in DEV_OBJECT_KEYS:
        if key in obj:
            del obj[key]


def native_objects():
    """``_bpy._angelo_updates.objects``, or None on a binary without it (the Python walk of the updates)."""
    native = _module()
    return native.objects if native is not None and not python_walk[0] else None


def counts():
    """(node groups, objects) in the file: counted natively where Blender can, else by ``len``."""
    native = _module()
    if native is not None and hasattr(native, "counts"):
        return native.counts()
    import bpy
    return len(bpy.data.node_groups), len(bpy.data.objects)


def native_quiet():
    """Whether ``native_objects`` takes ``quiet`` (Blender settles the check's quiet case itself)."""
    native = _module()
    return native is not None and not python_walk[0] and getattr(native, "QUIET", 0) == 2   # quiet= keyword


def any_group(name):
    """Whether a node group carries ``name`` set to a true int or boolean (the check's gate)."""
    native = _module()
    if native is not None and hasattr(native, "any_group"):
        return native.any_group(name)
    import bpy
    return any(type(value) in (bool, int) and bool(value)
               for value in (group.get(name) for group in bpy.data.node_groups))


def objects_with(names):
    """The local objects carrying one of the object properties ``names`` (the enable and load sweep)."""
    native = _module()
    if native is not None and hasattr(native, "objects_with"):
        return native.objects_with(tuple(names))
    import bpy
    return [obj for obj in bpy.data.objects
            if obj.library is None and obj.override_library is None and any(name in obj for name in names)]


def unregister():
    pass
