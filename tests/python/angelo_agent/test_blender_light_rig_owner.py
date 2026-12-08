# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Rig's ownership checks through the operator (doc/angelo/light_tools.rst, "Light Rig"; light_owner; the
review of 7dc1bc60441, on the maintainer's audit of 6f6289c471a, #290).

``bpy.ops.angelo.light_rig`` refuses with the file untouched (object and light identities, transforms, both visibility
flags, Fake Users, light types and powers, every collection's members and children in order, scenes' root collections
and Solo records) when a collection on the light's way is pointed at from a custom property nested ten groups deep or
from another collection's custom property, from anything the Scene itself holds (its root collection's property, a
Freestyle line set, a keying set path) or from an add-on's property on its parent, or holds the light under an
importer; a role shown only through the background set refuses too, and a background-set chain names the scene whose
own background set it is. A refusal on a later role changes no earlier one. A light another scene's keying set
references is replaced here and kept in the file with a Fake User, so the keying set keeps its target, also across two
saves when a collection no scene uses held it too. A dependency-graph handler removing unused lights never breaks a
replacement. A stale Solo record never changes another scene's light, and a refused Adjust never settles it.
Background, no render, any build (EEVEE; the USD importer case where the build has USD). Writes light-rig-owner.json
under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import traceback

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import light_owner, light_spec, light_system  # noqa: E402
from light_rig_owner_kit import (ENGINE, _Unset, _key, _operator, _refused, _setup, _snapshot,  # noqa: E402
                                 register_operators)

REPORT = sl.Report("light-rig-owner.json")


def nested_and_sibling_pointer_phase():
    scene, lights, key = _setup()
    group = {"collection": lights}
    for _depth in range(10):
        group = {"inner": group}
    scene.view_layers[0]["deep"] = group
    untouched, message = _refused()
    REPORT.check("pointer_ten_groups_deep_refuses", untouched and "Lights" in message, str(message))
    del scene.view_layers[0]["deep"]
    sibling = bpy.data.collections.new("Index")
    scene.collection.children.link(sibling)
    sibling["points_at"] = lights
    untouched, message = _refused()
    REPORT.check("sibling_collection_pointer_refuses", untouched and "Index" in message, str(message))


def importer_phase():
    """The key in a collection an importer manages. Blender lets an importer onto an empty collection only and refuses
    to link or add into one afterwards, so the key gets there as an import brings it: a USD file of a light, imported
    through the collection's own USD importer, then tagged with its role."""
    if not bpy.app.build_options.usd:
        REPORT.fact("importer_phase", "this build has no USD: the importer case is not run here")
        return
    path = str(sl.OUT / "light-rig-owner-key.usd")
    scene = sl.empty_scene(engine=ENGINE)
    light_system.new_light(scene, "AREA", "Key Light")
    bpy.ops.wm.usd_export(filepath=path)
    scene = sl.empty_scene(engine=ENGINE)
    sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    sl.camera(scene, (0.0, -8.0, 0.0), (0.0, 0.0, 0.0), lens=50.0)
    imported = bpy.data.collections.new("Imported")
    scene.collection.children.link(imported)
    try:
        with bpy.context.temp_override(collection=imported):
            bpy.ops.collection.importer_add(name="IO_FH_usd", filepath=path)
            bpy.ops.collection.importer_import()
    except (RuntimeError, TypeError) as error:
        REPORT.fact("importer_setup", str(error))
    key = next((o for o in imported.all_objects if o.type == "LIGHT"), None)
    if imported.importer is None or key is None:
        REPORT.check("importer_collection_refuses", False, "importer=%s light=%s" % (imported.importer, key))
        return
    key[light_system.ROLE] = "KEY/RIGHT"   # This build's USD import leaves custom properties out: tagged as it was.
    untouched, message = _refused()   # Imported data is the import's (from its file) and its collection the importer's.
    REPORT.check("importer_collection_refuses", untouched and ("Imported" in message or ".usd" in message),
                 str(message))


def background_set_phase():
    owner, _lights, key = _setup()
    scene = bpy.data.scenes.new("Shot")
    scene.background_set = owner
    sl.sphere(scene, "Statue Shot", 1.0, sl.material("Grey"))
    before = _snapshot()
    try:
        light_system.rig(scene, [("KEY", "RIGHT")], [bpy.data.objects["Statue Shot"]], (0.0, -8.0, 0.0),
                         light_type="SPOT")
        error = None
    except light_spec.LightError as refused:
        error = refused
    REPORT.check("role_from_the_background_set_refuses", error is not None
                 and error.template == light_owner.FROM_BACKGROUND and _snapshot() == before, str(error))


def keying_set_phase():
    scene, _lights, key = _setup()
    other = bpy.data.scenes.new("Animation")
    keying = other.keying_sets.new(idname="Light Keys", name="Light Keys")
    keying.paths.add(key, "location")
    uid = key.session_uid
    result = _operator("SPOT")
    kept = next((o for o in bpy.data.objects if o.session_uid == uid), None)
    REPORT.check("keying_set_target_kept_in_the_file", result == {"FINISHED"} and kept is not None
                 and kept.use_fake_user and keying.paths[0].id == kept and _key(scene).data.type == "SPOT",
                 "%s %s" % (result, kept))


def solo_side_effects_phase():
    scene, lights, key = _setup()
    lamp = light_system.new_light(scene, "POINT", "Lamp")
    other = bpy.data.scenes.new("Other")
    theirs = bpy.data.collections.new("Their Lights")
    other.collection.children.link(theirs)
    light_system.adjust(scene, "Lamp", "SOLO")   # The key is now hidden in both, its flags kept.
    theirs.objects.link(key)
    scene.collection.objects.unlink(lamp)   # The solo light leaves: the record is stale.
    flags = (key.hide_render, key.hide_viewport)
    try:
        light_system.adjust(scene, "Missing", "OFF")
    except light_spec.LightError:
        pass
    record_kept = light_system.SOLO in scene
    _operator("SPOT")
    REPORT.check("stale_solo_never_changes_another_scenes_light", record_kept
                 and (key.hide_render, key.hide_viewport) == flags and key in other.objects[:],
                 "record_kept=%s %s -> %s" % (record_kept, flags, (key.hide_render, key.hide_viewport)))


def scene_held_pointer_phase():
    """Whatever the Scene itself holds pointing at the light's collection, besides its tree's own links (each is
    attributed to the Scene in Blender's user map): its root collection's property, a Freestyle line set, a property an
    add-on registers on Collection (held in a parent on the tree), a keying set path to the collection."""
    scene, lights, _old = _setup()
    scene.collection["lighting_set"] = lights
    untouched, message = _refused()
    REPORT.check("root_collection_property_refuses", untouched and "Lights" in message
                 and scene.collection.name in message, str(message))
    scene, lights, _old = _setup()
    line_set = scene.view_layers[0].freestyle_settings.linesets.new("Outlines")
    line_set.select_by_collection, line_set.collection = True, lights
    untouched, message = _refused()
    REPORT.check("freestyle_line_set_refuses", untouched and "Outlines" in message, str(message))
    bpy.types.Collection.angelo_test_points_at = bpy.props.PointerProperty(type=bpy.types.Collection)
    try:
        scene, lights, _old = _setup()
        rig = bpy.data.collections.new("Rig")
        scene.collection.children.link(rig)
        scene.collection.children.unlink(lights)
        rig.children.link(lights)
        rig.angelo_test_points_at = lights
        untouched, message = _refused()
        REPORT.check("add_on_pointer_on_the_parent_refuses", untouched and "Rig" in message, str(message))
    finally:
        del bpy.types.Collection.angelo_test_points_at
    scene, lights, _old = _setup()   # Held out: a keying set path to the collection (saved, never counted).
    keying = scene.keying_sets.new(idname="Rig Keys", name="Rig Keys")
    keying.paths.add(lights, "hide_render")
    untouched, message = _refused()
    REPORT.check("keying_set_path_to_the_collection_refuses", untouched and "Rig Keys" in message, str(message))


class _HeldItem(bpy.types.PropertyGroup):
    target: bpy.props.PointerProperty(type=bpy.types.Collection)


class _HeldList(bpy.types.PropertyGroup):
    items: bpy.props.CollectionProperty(type=_HeldItem)


def scene_held_anywhere_phase():
    """Review 19: the scene's own data reaches a collection through slots no list names. A rigid body world's
    effector collection, a scene driver's target, an add-on property on a timeline marker refuse, and (held out) a
    pointer two add-on property groups deep on the scene. Another scene's collection that only points at the light's
    collection is named itself, never as a scene showing it."""
    scene, lights, _old = _setup()
    with bpy.context.temp_override(scene=scene):
        bpy.ops.rigidbody.world_add()
    scene.rigidbody_world.effector_weights.collection = lights
    untouched, message = _refused()
    REPORT.check("rigid_body_effector_collection_refuses", untouched and "Lights" in message, str(message))
    scene, lights, _old = _setup()
    variable = scene.driver_add("audio_volume").driver.variables.new()
    variable.type = "SINGLE_PROP"
    variable.targets[0].id_type, variable.targets[0].id = "COLLECTION", lights
    variable.targets[0].data_path = "hide_render"
    untouched, message = _refused()
    REPORT.check("scene_driver_target_refuses", untouched and "Lights" in message, str(message))
    bpy.types.TimelineMarker.angelo_test_points_at = bpy.props.PointerProperty(type=bpy.types.Collection)
    try:
        scene, lights, _old = _setup()
        marker = scene.timeline_markers.new("Cue", frame=10)
        marker.angelo_test_points_at = lights
        untouched, message = _refused()
        REPORT.check("marker_add_on_property_refuses", untouched and "Cue" in message, str(message))
    finally:
        del bpy.types.TimelineMarker.angelo_test_points_at
    for kind in (_HeldItem, _HeldList):
        bpy.utils.register_class(kind)
    bpy.types.Scene.angelo_test_held = bpy.props.PointerProperty(type=_HeldList)
    try:
        scene, lights, _old = _setup()
        scene.angelo_test_held.items.add()
        scene.angelo_test_held.items.add().target = lights
        untouched, message = _refused()
        REPORT.check("nested_add_on_group_refuses", untouched and "Lights" in message, str(message))
    finally:
        del bpy.types.Scene.angelo_test_held
        for kind in (_HeldList, _HeldItem):
            bpy.utils.unregister_class(kind)
    scene, lights, _old = _setup()
    other = bpy.data.scenes.new("Other")
    index = bpy.data.collections.new("Index")
    other.collection.children.link(index)
    index["points_at"] = lights
    untouched, message = _refused()
    REPORT.check("other_scenes_pointer_names_its_holder", untouched and "Index" in message
                 and "scene Other" not in message, str(message))


def _effect_input(scene, lights):
    """A compositor effect with a node group, its input settings holding ``lights`` (custom data on the effect's
    ``properties.inputs``, kept with the effect and attributed to the scene). Returns a reason when this build's API
    differs (the check then fails, saying so), else None."""
    effect = scene.compositor_effects.new("Grade")
    effect.node_group = bpy.data.node_groups.new("Grade", "CompositorNodeTree")
    try:
        effect.properties.inputs["lighting_set"] = lights
    except (AttributeError, TypeError, KeyError) as error:
        return "effect settings: %s" % error
    return None


def walk_read_only_phase():
    """Review 20: a compositor effect's input (its settings share the effect's address under another type) refuses;
    an add-on group on the scene that was never set stays unset through a refusal (reading it through RNA would
    create its storage, which a save keeps)."""
    scene, lights, _old = _setup()
    reason = _effect_input(scene, lights)
    untouched, message = _refused() if reason is None else (False, reason)
    REPORT.check("compositor_effect_input_refuses", untouched and "Grade" in message, str(message))
    scene, lights, _old = _setup()   # Review 21: the same, its node group then cleared (the settings stay, unseen).
    reason = _effect_input(scene, lights)
    if reason is None:
        scene.compositor_effects["Grade"].node_group = None
    untouched, message = _refused() if reason is None else (False, reason)
    REPORT.check("detached_compositor_effect_input_refuses", untouched and "Lights" in message, str(message))
    bpy.utils.register_class(_Unset)
    bpy.types.Scene.angelo_test_unset = bpy.props.PointerProperty(type=_Unset)
    try:
        scene, lights, _old = _setup()
        bpy.data.scenes.new("Other").collection.children.link(lights)
        stored = scene.bl_system_properties_get()
        before = sorted(stored.keys()) if stored is not None else None
        untouched, message = _refused()
        stored = scene.bl_system_properties_get()
        after = sorted(stored.keys()) if stored is not None else None
        REPORT.check("refusal_never_creates_an_unset_group", untouched and before == after
                     and "angelo_test_unset" not in (after or []), "%s -> %s (%s)" % (before, after, message))
    finally:
        del bpy.types.Scene.angelo_test_unset
        bpy.utils.unregister_class(_Unset)
    bpy.utils.register_class(_Unset)   # Review 21: the same, under the name of a method the walk calls (the scene
    scene, lights, _old = _setup()   # set up first: the guard refuses any rig while the name is taken).
    bpy.data.scenes.new("Other").collection.children.link(lights)
    bpy.types.Scene.keys = bpy.props.PointerProperty(type=_Unset)
    try:
        before = sorted((scene.bl_system_properties_get() or {}).keys())
        untouched, message = _refused()
        after = sorted((scene.bl_system_properties_get() or {}).keys())
        REPORT.check("refusal_never_creates_a_group_named_like_a_method", untouched and before == after
                     and "keys" not in after, "%s -> %s (%s)" % (before, after, message))
    finally:
        del bpy.types.Scene.keys
        bpy.utils.unregister_class(_Unset)


def later_role_refusal_phase():
    """Two roles; the second (the fill) is in a collection another scene shows: refused before the key changes."""
    scene, lights, _old = _setup()
    _operator("AREA", ("KEY", "FILL"))
    fill = next(o for o in scene.objects if o.type == "LIGHT" and o.get(light_system.ROLE) == "FILL/LEFT")
    shared = bpy.data.collections.new("Shared Fill")
    scene.collection.children.link(shared)
    for holder in [c for c in [scene.collection] + list(scene.collection.children_recursive) if fill in c.objects[:]]:
        holder.objects.unlink(fill)
    shared.objects.link(fill)
    bpy.data.scenes.new("Other").collection.children.link(shared)
    untouched, message = _refused(("KEY", "FILL"))
    REPORT.check("later_role_refusal_changes_nothing", untouched and "Other" in message, str(message))


def mixed_user_save_phase():
    """The key also in a collection no scene uses (a counted user a save drops) and named by another scene's keying
    set: after the replacement the key keeps a Fake User, and two saves and reopens keep the keying set's target."""
    scene, _lights, key = _setup()
    bpy.data.collections.new("Spare").objects.link(key)
    other = bpy.data.scenes.new("Animation")
    keying = other.keying_sets.new(idname="Light Keys", name="Light Keys")
    keying.paths.add(key, "location")
    result = _operator("SPOT")
    path = str(sl.OUT / "light-rig-owner-saves.blend")
    for _round in range(2):
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
    target = bpy.data.scenes["Animation"].keying_sets[0].paths[0].id
    REPORT.check("keying_set_target_survives_two_saves", result == {"FINISHED"} and target is not None
                 and target.type == "LIGHT" and target.use_fake_user, "%s %s" % (result, target))


def background_chain_phase():
    """Animatic uses Layout as its background set and Layout uses this scene: replacing here names Layout, the scene
    whose own background set shows it (Animatic comes first in the file's order of scenes)."""
    rig_scene, _lights, _old = _setup()
    layout = bpy.data.scenes.new("Layout")
    layout.background_set = rig_scene
    bpy.data.scenes.new("Animatic").background_set = layout
    untouched, message = _refused()
    REPORT.check("background_chain_names_the_direct_user", untouched and "Layout" in message
                 and "Animatic" not in message, str(message))


def _drop_orphan_lights(_scene, _depsgraph):
    for obj in [o for o in bpy.data.objects if o.type == "LIGHT" and o.users == 0 and not o.use_fake_user]:
        bpy.data.objects.remove(obj)


def depsgraph_handler_phase():
    """A dependency-graph handler that removes unused lights: the replacement completes (no evaluation runs between
    taking the old key out and releasing it)."""
    scene, _lights, _old = _setup()
    bpy.app.handlers.depsgraph_update_post.append(_drop_orphan_lights)
    try:
        result = _operator("SPOT")
    except RuntimeError as error:
        result = str(error)
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(_drop_orphan_lights)
    key = _key(scene)
    REPORT.check("depsgraph_handler_replacement_completes", result == {"FINISHED"} and key is not None
                 and key.data.type == "SPOT", str(result))


def main():
    try:
        register_operators()
        for phase in (nested_and_sibling_pointer_phase, scene_held_pointer_phase, scene_held_anywhere_phase,
                      walk_read_only_phase,
                      importer_phase,
                      background_set_phase, background_chain_phase, keying_set_phase, mixed_user_save_phase,
                      later_role_refusal_phase, depsgraph_handler_phase, solo_side_effects_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_LIGHT_RIG_OWNER", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
