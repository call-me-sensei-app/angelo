# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene helpers shared by the face suites that run in background Blender (``test_blender_face_keys``,
``test_blender_face_safety``): a synthetic head (``face_rig_heads``), alone or with its eyeballs as objects of their own,
selection, the operators' refusals, a take file, an owner's F-curves."""

import json
import tempfile
from pathlib import Path

import bpy
import numpy as np

import face_rig_heads as heads
from angelo_agent import face_rig_controls as fc

CHECKS = "angelo_face_checks"


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from angelo_agent import face_rig_ui
    for cls in face_rig_ui.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def head(name="Face"):
    pts, tris, _truth, _parts = heads.head()
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(p) for p in pts], [], [tuple(int(i) for i in t) for t in tris])
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def select(active, others=()):
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def refused(operator, **properties):
    try:
        result = operator("EXEC_DEFAULT", **properties)
    except RuntimeError as error:
        return str(error)
    return None if "FINISHED" in result else "cancelled"


def make(face):
    select(face)
    bpy.ops.angelo.face_markers("EXEC_DEFAULT")
    select(face)
    return bpy.ops.angelo.face_expressions("EXEC_DEFAULT")


def record(face):
    return json.loads(face.data.shape_keys[CHECKS])


def take_file(shapes, value=0.5):
    rows = ["time," + ",".join(shapes)] + ["%f," % (i / 30.0) + ",".join("%.3f" % value for _ in shapes)
                                          for i in range(61)]
    path = Path(tempfile.mkdtemp()) / "take.csv"
    path.write_text("\n".join(rows) + "\n")
    return str(path)


def curves(owner):
    from bpy_extras import anim_utils
    animation = owner.animation_data
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot)
    return {c.data_path: c for c in bag.fcurves} if bag is not None else {}


def head_with_eyes(name="Head"):
    """A head mesh and its two eyeballs as objects of their own, inside its bounds."""
    pts, tris, _truth, parts = heads.head()
    eye = np.concatenate([parts["EYE_L"], parts["EYE_R"]])
    keep = np.setdiff1d(np.arange(len(pts)), eye)
    remap = -np.ones(len(pts), int)
    remap[keep] = np.arange(len(keep))
    objects = []
    for label, index, faces in ((name, keep, tris[np.all(np.isin(tris, keep), axis=1)]),
                                (name + " Eye L", parts["EYE_L"], None), (name + " Eye R", parts["EYE_R"], None)):
        local = -np.ones(len(pts), int)
        local[index] = np.arange(len(index))
        faces = tris[np.all(np.isin(tris, index), axis=1)] if faces is None else faces
        me = bpy.data.meshes.new(label)
        me.from_pydata([tuple(p) for p in pts[index]], [], [tuple(int(i) for i in local[t]) for t in faces])
        obj = bpy.data.objects.new(label, me)
        bpy.context.scene.collection.objects.link(obj)
        objects.append(obj)
    return objects


def boards():
    return [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(fc.BOARD)]
