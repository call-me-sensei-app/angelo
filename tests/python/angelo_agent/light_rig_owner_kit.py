# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fixtures of the Light Rig ownership suites (test_blender_light_rig_owner, test_blender_light_rig_shadow):
a fresh scene with an AREA key in collection Lights, the operator, snapshots of the file as the rig could change it.
Split by the 500-line rule."""

import json

import bpy

import sky_light_scenes as sl
from angelo_agent import light_system

ENGINE = "EEVEE"   # Nothing here renders: the engine every build has (a Lite build leaves Cycles and USD out).


def register_operators():
    """The add-on is not enabled in a factory-startup background run: Light Rig's module, as the add-on registers it."""
    from angelo_agent import light_ui
    if not hasattr(bpy.types, "ANGELO_OT_light_rig"):
        light_ui.register()


def _setup():
    """A fresh file: the context scene with a statue, a camera, and an AREA key (KEY/RIGHT) in collection Lights."""
    scene = sl.empty_scene(engine=ENGINE)
    sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    sl.camera(scene, (0.0, -8.0, 0.0), (0.0, 0.0, 0.0), lens=50.0)
    lights = bpy.data.collections.new("Lights")
    scene.collection.children.link(lights)
    _operator("AREA")
    key = _key(scene)
    scene.collection.objects.unlink(key)
    lights.objects.link(key)
    return scene, lights, key


def _operator(light_type, roles=("KEY",)):
    return bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles=set(roles), side="RIGHT", subjects=json.dumps(["Statue"]),
                                    light_type=light_type)


def _key(scene):
    return next((o for o in scene.objects if o.type == "LIGHT" and o.get(light_system.ROLE) == "KEY/RIGHT"), None)


def _snapshot():
    """The file as the rig could change it, in order."""
    objects = [(o.session_uid, o.name, tuple(round(v, 6) for row in o.matrix_world for v in row), o.hide_render,
                o.hide_viewport, o.use_fake_user) for o in bpy.data.objects]
    lights = [(d.session_uid, d.name, d.type, round(d.energy, 6)) for d in bpy.data.lights]
    members = [(c.name, [o.session_uid for o in c.objects], [k.name for k in c.children])
               for c in bpy.data.collections]
    roots = [(s.name, [o.session_uid for o in s.collection.objects], [k.name for k in s.collection.children],
              str(light_system.solo_state(s))) for s in bpy.data.scenes]
    return objects, lights, members, roots


def _refused(roles=("KEY",)):
    """Through the operator: refused (RuntimeError carrying the report), the file untouched, the template's own."""
    before = _snapshot()
    try:
        result = _operator("SPOT", roles)
        message = None
    except RuntimeError as error:
        result, message = {"CANCELLED"}, str(error)
    return result == {"CANCELLED"} and message is not None and _snapshot() == before, message


class _Unset(bpy.types.PropertyGroup):
    note: bpy.props.StringProperty()


def _plain_snapshot(scene):
    """The file as the rig could change it, read without any instance attribute a run-time property could shadow:
    names from bpy.data's keys, members and children as pointers, and the scene's stored property names."""
    pointer = bpy.types.bpy_struct.as_pointer
    names = {pointer(item): key for data in (bpy.data.objects, bpy.data.collections) for key, item in data.items()}
    members = sorted((names.get(pointer(c), "?"), sorted(names.get(pointer(o), "?") for o in c.objects))
                     for c in bpy.data.collections)
    stored = scene.bl_system_properties_get()
    return sorted(bpy.data.objects.keys()), members, sorted(stored.keys()) if stored is not None else None
