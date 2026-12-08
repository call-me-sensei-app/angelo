# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Rig against add-on properties that take a name Blender's own answers to, and a rig that fails part-way
(doc/angelo/light_tools.rst, "Light Rig"; reviews 22-23b of the 2.2.0 ownership audit). Split from
test_blender_light_rig_owner by the 500-line rule.

Collection.users, Scene.name, TimelineMarker.keys (met by the ownership walk), Collection.children_recursive (a
Python accessor) and BlendDataLights.new (a data list's method) each make the rig refuse, naming it, with the file
unchanged and no add-on storage created. A rig whose second new light cannot be made puts the whole file back (the
view layer's eye and active object included); one that keeps the key and fails on the fill puts the key back as set
(channels, aim target, settings); a linked scene refuses with nothing left behind.
Background, no render. Writes light-rig-shadow.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import traceback

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import light_system  # noqa: E402
from light_rig_owner_kit import _Unset, _operator, _plain_snapshot, _setup, _snapshot, register_operators  # noqa: E402

REPORT = sl.Report("light-rig-shadow.json")


def shadowed_name_phase():
    """Review 22: an add-on property taking a name Blender's own answers to, on a type the rig reads
    (Collection.users, Scene.name) or on one the ownership walk meets (held out: TimelineMarker.keys, a method name),
    refuses with nothing changed and no add-on storage created, naming the property."""
    bpy.utils.register_class(_Unset)
    try:
        for kind, name, make in ((bpy.types.Collection, "users", lambda: bpy.props.IntProperty(default=0)),
                                 (bpy.types.Scene, "name", lambda: bpy.props.PointerProperty(type=_Unset)),
                                 (bpy.types.TimelineMarker, "keys", lambda: bpy.props.PointerProperty(type=_Unset)),
                                 (bpy.types.Collection, "children_recursive",   # Review 23b: a Python accessor.
                                  lambda: bpy.props.CollectionProperty(type=_Unset))):
            scene, lights, _old = _setup()
            scene.timeline_markers.new("Cue", frame=1)
            original = kind.__dict__.get(name)   # Blender's own accessor, if any: put back after the test.
            setattr(kind, name, make())
            try:
                before = _plain_snapshot(scene)
                try:
                    result, message = _operator("SPOT"), None
                except RuntimeError as error:
                    result, message = {"CANCELLED"}, str(error)
                after = _plain_snapshot(scene)
            finally:
                delattr(kind, name)
                if original is not None:
                    setattr(kind, name, original)
            label = "%s.%s" % (kind.__name__, name)
            REPORT.check("shadowed_%s_%s_refuses" % (kind.__name__.lower(), name), result == {"CANCELLED"}
                         and message is not None and label in message and before == after,
                         "%s %s %s -> %s" % (result, message, before, after))
    finally:
        bpy.utils.unregister_class(_Unset)


def data_list_shadow_phase():
    """Review 23b: an add-on property named like a method of a data list the rig calls (bpy.data.lights.new) refuses
    before anything changes, naming it."""
    scene, _lights, _old = _setup()
    before = _plain_snapshot(scene)
    bpy.props.BoolProperty(bpy.types.BlendDataLights, attr="new")
    try:
        try:
            result, message = _operator("SPOT"), None
        except RuntimeError as error:
            result, message = {"CANCELLED"}, str(error)
        after = _plain_snapshot(scene)
    finally:
        bpy.props.RemoveProperty(bpy.types.BlendDataLights, attr="new")
    REPORT.check("shadowed_blenddatalights_new_refuses", result == {"CANCELLED"} and message is not None
                 and "BlendDataLights.new" in message and before == after, "%s %s" % (result, message))


def failed_rig_restores_phase():
    """A rig that fails part-way (the second new light cannot be made) puts the whole file back: the replaced key in
    its collection, the first new light gone, every setting as it was (held out: no review named this input)."""
    scene, _lights, key = _setup()
    _operator("AREA", ("KEY", "FILL"))
    layer = scene.view_layers[0]
    key.hide_set(True, view_layer=layer)   # Review 25: the key's eye off in this layer, and it the active object.
    layer.objects.active = key
    before = _snapshot()
    made = light_system.new_light
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("test: no second light")
        return made(*args, **kwargs)

    light_system.new_light = second_fails
    try:
        light_system.rig(scene, [("KEY", "RIGHT"), ("FILL", "LEFT")], [bpy.data.objects["Statue"]],
                         (0.0, -8.0, 0.0), light_type="SPOT")
        raised = False
    except RuntimeError:
        raised = True
    finally:
        light_system.new_light = made
    REPORT.check("failed_rig_puts_everything_back", raised and len(calls) == 2 and _snapshot() == before,
                 "raised=%s calls=%d" % (raised, len(calls)))
    REPORT.check("failed_rig_keeps_the_view_layer_state", key.hide_get(view_layer=layer)
                 and layer.objects.active == key, "eye hidden=%s active=%s" % (key.hide_get(view_layer=layer),
                                                                               layer.objects.active))


def _key_state(key):
    return (tuple(round(v, 6) for v in key.location), tuple(round(v, 6) for v in key.rotation_euler),
            key.get(light_system.TARGET) and list(key.get(light_system.TARGET)), round(key.data.energy, 6),
            round(key.data.size, 6))


def failed_rig_keeps_a_kept_light_phase():
    """Review 24: a rig that keeps the key (same type), moves it and fails making the fill puts the key back as it
    was set: its own transform channels (a Copy Location constraint at half influence is never baked in), its aim
    target and its settings."""
    scene, _lights, key = _setup()
    anchor = bpy.data.objects.new("Anchor", None)
    scene.collection.objects.link(anchor)
    anchor.location = (10.0, 0.0, 0.0)
    pull = key.constraints.new("COPY_LOCATION")
    pull.target, pull.influence = anchor, 0.5
    bpy.data.objects["Statue"].location = (1.0, 2.0, 0.0)   # The rig would move the key.
    bpy.context.view_layer.update()   # The constraint evaluated and the statue moved, as in a live scene.
    before = _key_state(key)
    made = light_system.new_light

    def fails(*args, **kwargs):
        raise RuntimeError("test: no fill")

    light_system.new_light = fails
    try:
        light_system.rig(scene, [("KEY", "RIGHT"), ("FILL", "LEFT")], [bpy.data.objects["Statue"]],
                         (0.0, -8.0, 0.0), light_type="AREA")
        raised = False
    except RuntimeError:
        raised = True
    finally:
        light_system.new_light = made
    REPORT.check("failed_rig_keeps_the_kept_light_as_set", raised and _key_state(key) == before,
                 "%s -> %s" % (before, _key_state(key)))


def linked_scene_phase():
    """Review 24: Light Rig in a scene linked from another file refuses before anything is made (no object or light
    left behind)."""
    scene, _lights, _key = _setup()
    path = str(sl.OUT / "light-rig-linked-scene.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    with bpy.data.libraries.load(path, link=True) as (source, target):
        target.scenes = [source.scenes[0]]
    linked = target.scenes[0]
    counts = (len(bpy.data.objects), len(bpy.data.lights))
    try:
        light_system.rig(linked, [("FILL", "LEFT")], [linked.objects["Statue"]], (0.0, -8.0, 0.0), light_type="AREA")
        error = None
    except Exception as refused:   # noqa: BLE001  The refusal (LightError) or any other failure: both counted.
        error = refused
    REPORT.check("linked_scene_refuses_leaving_nothing", error is not None and "linked file" in str(error)
                 and (len(bpy.data.objects), len(bpy.data.lights)) == counts, "%s %s" % (error, counts))


def main():
    try:
        register_operators()
        for phase in (shadowed_name_phase, data_list_shadow_phase, failed_rig_restores_phase,
                      failed_rig_keeps_a_kept_light_phase, linked_scene_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
        REPORT.check("suite_completed", False, REPORT.data["error"][-300:])
    success = REPORT.finish()
    print("ANGELO_LIGHT_RIG_SHADOW", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
