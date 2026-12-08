# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Rig and Lights across scenes and flags (doc/angelo/light_tools.rst; the maintainer's audit of 6f6289c471a,
#290, and the reviews of its fixes).

P1: a rig role given another light type in one scene replaced its light by removing the object from the file, so a
second scene sharing it lost its Key Light. Now a light this scene holds through collections of its own alone is
replaced here (the old one leaves the file, or stays wherever another scene holds it through a collection of its
own), and one reachable through anything else (a collection another scene shows, a collection instance, a linked
file) is refused with nothing changed, its message naming what shares it: it is changed where it is owned.

P2: Solo then Unsolo kept one on/off flag per light, so a light hidden in renders but shown in the viewport came
back hidden in both. Both flags are kept per light, by the object itself (a rename keeps it): all four combinations;
Unsolo with a light now another scene's alone; a solo light the rig replaces; the default rig replaced under Solo.
Background, no render. Writes light-shared-scenes.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import traceback

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import light_owner, light_spec, light_system  # noqa: E402

REPORT = sl.Report("light-shared-scenes.json")
KEY = [("KEY", "RIGHT")]


def _rig(scene, subject, light_type):
    return light_system.rig(scene, KEY, [subject], (0.0, -8.0, 0.0), light_type=light_type)


def _keys(scene):
    return [o for o in scene.objects if o.type == "LIGHT" and o.get(light_system.ROLE) == "KEY/RIGHT"]


def _object(session_uid):
    """The object with ``session_uid`` if the file still has it (never a stale reference to a removed one)."""
    return next((o for o in bpy.data.objects if o.session_uid == session_uid), None)


def _refusal(scene, subject, light_type):
    """``(error, nothing_changed)`` of a rig call expected to refuse."""
    before = (sorted(o.name for o in bpy.data.objects), sorted(c.name for c in bpy.data.collections),
              [(o.name, o.data.type) for o in _keys(scene)])
    try:
        _rig(scene, subject, light_type)
        error = None
    except light_spec.LightError as refused:
        error = refused
    after = (sorted(o.name for o in bpy.data.objects), sorted(c.name for c in bpy.data.collections),
             [(o.name, o.data.type) for o in _keys(scene)])
    return error, before == after


def _snapshot():
    """Every object and collection as the file holds them: identity, name, transform, both visibility flags, light
    type, collection members, and each scene's Solo record."""
    objects = sorted((o.session_uid, o.name, tuple(round(v, 6) for row in o.matrix_world for v in row),
                      o.hide_render, o.hide_viewport, o.data.type if o.type == "LIGHT" else None)
                     for o in bpy.data.objects)
    members = sorted((c.name, tuple(sorted(o.session_uid for o in c.objects))) for c in bpy.data.collections)
    solo = sorted((s.name, str(light_system.solo_state(s))) for s in bpy.data.scenes)
    return objects, members, solo


def _refused_untouched(call):
    """``(error, untouched)``: ``call`` refused, and the file exactly as before."""
    before = _snapshot()
    try:
        call()
        error = None
    except light_spec.LightError as refused:
        error = refused
    return error, _snapshot() == before


def shared_collection_phase():
    """The key light in a collection both scenes show: refused, nothing changed, the message naming the other scene
    and the collection (its type is changed where it is owned)."""
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    other = bpy.data.scenes.new("Other")
    shared = bpy.data.collections.new("Lights")
    scene.collection.children.link(shared)
    other.collection.children.link(shared)
    _rig(scene, subject, "AREA")
    old = _keys(scene)[0]
    scene.collection.objects.unlink(old)
    shared.objects.link(old)
    error, unchanged = _refusal(scene, subject, "SPOT")
    REPORT.check("shared_collection_refused_nothing_changed",
                 error is not None and error.code == "SHARED" and error.template == light_owner.SHARED_SCENE
                 and error.fields.get("scene") == "Other" and error.fields.get("collection") == "Lights"
                 and unchanged and old in other.objects[:] and old.data.type == "AREA", str(error))


def separate_collections_phase():
    """The key light linked into each scene through a collection of that scene's own: the other scene keeps it."""
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    other = bpy.data.scenes.new("Other")
    _rig(scene, subject, "AREA")
    old = _keys(scene)[0]
    theirs = bpy.data.collections.new("Their Lights")
    other.collection.children.link(theirs)
    theirs.objects.link(old)
    old_uid = old.session_uid
    _rig(scene, subject, "POINT")
    old = _object(old_uid)
    keys = _keys(scene)
    REPORT.check("separate_collections_keep_the_other_scenes_light",
                 old is not None and old in other.objects[:] and old not in scene.objects[:]
                 and len(keys) == 1 and keys[0].data.type == "POINT",
                 "%s %s" % ([o.name for o in other.objects], [(k.name, k.data.type) for k in keys]))


def own_light_phase():
    """A light only the edited scene had leaves the file when it is replaced."""
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    _rig(scene, subject, "AREA")
    old_uid = _keys(scene)[0].session_uid
    _rig(scene, subject, "SUN")
    REPORT.check("own_light_replaced_leaves_the_file", _object(old_uid) is None and len(_keys(scene)) == 1,
                 str([o.name for o in bpy.data.objects]))


def solo_flags_phase():
    """Solo then Unsolo gives each light both its flags back, all four combinations, a light renamed while another
    is solo included."""
    scene = sl.empty_scene()
    flags = {"Both On": (False, False), "Render Hidden": (True, False), "Viewport Hidden": (False, True),
             "Both Hidden": (True, True)}
    lights = {}
    for name, (render, viewport) in flags.items():
        lights[name] = light_system.new_light(scene, "POINT", name)
        lights[name].hide_render, lights[name].hide_viewport = render, viewport
    solo = light_system.new_light(scene, "POINT", "Solo")
    light_system.adjust(scene, "Solo", "SOLO")
    soloed = all(lights[n].hide_render and lights[n].hide_viewport for n in flags) and light_system._on(solo)
    lights["Render Hidden"].name = "Renamed While Solo"
    light_system.adjust(scene, "Solo", "SOLO")
    back = {name: (light.hide_render, light.hide_viewport) for name, light in lights.items()}
    REPORT.check("solo_then_unsolo_keeps_both_flags", soloed and back == flags and light_system.SOLO not in scene,
                 str(back))
    target = lights["Render Hidden"]   # The solo target itself hidden in renders only (review of aa38b13a50d).
    light_system.adjust(scene, target.name, "SOLO")
    shown = light_system._on(target)
    light_system.adjust(scene, target.name, "SOLO")
    REPORT.check("solo_light_itself_keeps_its_flags",
                 shown and (target.hide_render, target.hide_viewport) == (True, False),
                 str((shown, target.hide_render, target.hide_viewport)))


def instance_and_private_phase():
    """Review of c3d5a01ab3e. The key light in a collection a collection instance shows (the instancing scene is the
    context scene, so its evaluated instances are read): refused, nothing changed, the instance still showing it. A
    light in a private nested collection (Scene Collection > Set > Lights, this scene's alone; its view layer reads
    it too): replaced here, the old light leaving the file, the collections kept."""
    viewer = sl.empty_scene()   # The context scene: instances the rig collection.
    scene = bpy.data.scenes.new("Edited")
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    rig_collection = bpy.data.collections.new("Rig")
    scene.collection.children.link(rig_collection)
    _rig(scene, subject, "AREA")
    old = _keys(scene)[0]
    scene.collection.objects.unlink(old)
    rig_collection.objects.link(old)
    holder = bpy.data.objects.new("Rig Instance", None)
    holder.instance_type, holder.instance_collection = "COLLECTION", rig_collection
    viewer.collection.objects.link(holder)
    error, unchanged = _refusal(scene, subject, "SPOT")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    shown = any(i.is_instance and i.object.original == old for i in depsgraph.object_instances)
    REPORT.check("collection_instance_refused_still_shown",
                 error is not None and error.template == light_owner.SHARED_INSTANCE
                 and error.fields.get("instance") == "Rig Instance" and unchanged and shown, str(error))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    outer, inner = bpy.data.collections.new("Set"), bpy.data.collections.new("Lights")
    scene.collection.children.link(outer)
    outer.children.link(inner)
    _rig(scene, subject, "AREA")
    old = _keys(scene)[0]
    scene.collection.objects.unlink(old)
    inner.objects.link(old)
    scene.view_layers[0].update()
    old_uid = old.session_uid
    _rig(scene, subject, "SPOT")
    keys = _keys(scene)
    REPORT.check("private_nested_collection_replaced_here",
                 _object(old_uid) is None and len(keys) == 1 and keys[0].data.type == "SPOT"
                 and keys[0].name == "Key Light" and inner in outer.children[:]
                 and sorted(c.name for c in bpy.data.collections) == ["Lights", "Set"],
                 str([(k.name, k.data.type) for k in keys]))


def solo_and_replace_phase():
    """Review of aa38b13a50d. Unsolo gives flags back only to lights the scene still has; a solo light the rig
    replaces passes Solo to its replacement, and the old light (held by nothing else) leaves the file."""
    scene = sl.empty_scene()
    other = bpy.data.scenes.new("Other")
    private, moved = (light_system.new_light(scene, "POINT", name) for name in ("Private", "Moved"))
    light_system.adjust(scene, "Private", "SOLO")
    scene.collection.objects.unlink(moved)   # Now another scene's alone.
    other.collection.objects.link(moved)
    moved.hide_render, moved.hide_viewport = True, False
    light_system.adjust(scene, "Private", "SOLO")
    REPORT.check("unsolo_leaves_another_scenes_light", (moved.hide_render, moved.hide_viewport) == (True, False),
                 str((moved.hide_render, moved.hide_viewport)))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    bystander = light_system.new_light(scene, "POINT", "Bystander")
    _rig(scene, subject, "AREA")
    old_uid = _keys(scene)[0].session_uid
    light_system.adjust(scene, _keys(scene)[0].name, "SOLO")
    _rig(scene, subject, "SPOT")
    new = _keys(scene)[0]
    rows = {row["name"]: row["solo"] for row in light_system.lights(scene) if row["type"] != "WORLD"}
    passed = rows.get(new.name) is True and _object(old_uid) is None
    light_system.adjust(scene, new.name, "SOLO")
    REPORT.check("replaced_solo_light_passes_solo_on", passed and light_system._on(bystander)
                 and light_system.SOLO not in scene, "%s old_gone=%s" % (rows, _object(old_uid) is None))


def rig_under_solo_and_names_phase():
    """Review of c3d5a01ab3e. The default rig (key, fill and rim) replaced while the key is solo: the new key stays
    solo and on, the new fill and rim wait off, and Unsolo turns them on. A replaced light takes its old light's own
    name ("Key Light.001") once that has left the file. A role light from a linked file is refused, nothing changed."""
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    default = [("KEY", None), ("FILL", None), ("RIM", None)]
    light_system.rig(scene, default, [subject], (0.0, -8.0, 0.0), light_type="AREA")
    light_system.adjust(scene, _keys(scene)[0].name, "SOLO")
    light_system.rig(scene, default, [subject], (0.0, -8.0, 0.0), light_type="SPOT")
    rows = {row["name"]: (row["on"], row["solo"]) for row in light_system.lights(scene) if row["type"] != "WORLD"}
    key = _keys(scene)[0]
    flags = {o.name: (o.hide_render, o.hide_viewport) for o in scene.objects if o.type == "LIGHT"}
    isolated = (rows.get(key.name) == (True, True) and flags[key.name] == (False, False)
                and all(f == (True, True) for name, f in flags.items() if name != key.name))
    light_system.adjust(scene, key.name, "SOLO")
    all_on = all(light_system._on(o) for o in scene.objects if o.type == "LIGHT")
    REPORT.check("default_rig_replaced_under_solo_stays_isolated", isolated and all_on, str(rows))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    two_keys = [("KEY", "RIGHT"), ("KEY", "LEFT")]
    light_system.rig(scene, two_keys, [subject], (0.0, -8.0, 0.0), light_type="AREA")
    second = next(o for o in scene.objects if o.get(light_system.ROLE) == "KEY/LEFT")
    name = second.name
    light_system.rig(scene, [("KEY", "LEFT")], [subject], (0.0, -8.0, 0.0), light_type="POINT")
    renamed = next(o for o in scene.objects if o.get(light_system.ROLE) == "KEY/LEFT")
    REPORT.check("replacement_takes_the_old_lights_name", name.endswith(".001") and renamed.name == name,
                 "%s -> %s" % (name, renamed.name))
    library_path = str(sl.OUT / "light-shared-library.blend")
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    _rig(scene, subject, "AREA")
    linked = bpy.data.collections.new("Linked Rig")
    old = _keys(scene)[0]
    scene.collection.objects.unlink(old)
    linked.objects.link(old)
    scene.collection.children.link(linked)
    bpy.ops.wm.save_as_mainfile(filepath=library_path)
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    with bpy.data.libraries.load(library_path, link=True) as (source, target):
        target.collections = ["Linked Rig"]
    scene.collection.children.link(target.collections[0])
    before = sorted(o.name for o in bpy.data.objects)
    try:
        _rig(scene, subject, "SPOT")
        refused = None
    except light_spec.LightError as error:
        refused = str(error)
    REPORT.check("linked_rig_light_refused_nothing_changed", refused is not None and "linked file" in refused
                 and "light-shared-library.blend" in refused and sorted(o.name for o in bpy.data.objects) == before,
                 "%s %s" % (refused, before))


def round_seventeen_phase():
    """Review of ac89ea4db73. Refused with the file untouched: a light hidden behind a same-named linked object in a
    collection a collection instance shows; a scene whose background set is this one; a light another scene's object
    is parented to; a light object linked from a file; a default rig whose later role refuses after an earlier one
    could have been replaced. Not refused: a Solo record whose light has left the scene leaves new rig lights on; a
    role asked twice is one light."""
    library_path = str(sl.OUT / "light-shared-namesake.blend")
    sl.empty_scene()
    namesake = bpy.data.objects.new("Key Light", None)
    bpy.context.scene.collection.objects.link(namesake)
    bpy.ops.wm.save_as_mainfile(filepath=library_path)
    viewer = sl.empty_scene()
    scene = bpy.data.scenes.new("Edited")
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    outer, inner = bpy.data.collections.new("Set"), bpy.data.collections.new("Lights")
    scene.collection.children.link(outer)
    outer.children.link(inner)
    _rig(scene, subject, "AREA")
    light = _keys(scene)[0]
    scene.collection.objects.unlink(light)
    inner.objects.link(light)
    with bpy.data.libraries.load(library_path, link=True) as (source, target):
        target.objects = ["Key Light"]
    outer.objects.link(target.objects[0])
    holder = bpy.data.objects.new("Set Instance", None)
    holder.instance_type, holder.instance_collection = "COLLECTION", outer
    viewer.collection.objects.link(holder)
    error, untouched = _refused_untouched(lambda: _rig(scene, subject, "SPOT"))
    REPORT.check("namesake_does_not_hide_a_shared_collection", error is not None and untouched
                 and error.template == light_owner.SHARED_INSTANCE, str(error))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    _rig(scene, subject, "AREA")
    other = bpy.data.scenes.new("Over")
    other.background_set = scene
    error, untouched = _refused_untouched(lambda: _rig(scene, subject, "SPOT"))
    REPORT.check("background_set_scene_refuses", error is not None and untouched
                 and error.fields.get("scene") == "Over", str(error))
    other.background_set = None
    child = bpy.data.objects.new("Lamp Shade", None)
    bpy.data.scenes.new("Props").collection.objects.link(child)
    child.parent = _keys(scene)[0]
    error, untouched = _refused_untouched(lambda: _rig(scene, subject, "SPOT"))
    REPORT.check("a_light_another_object_uses_refuses", error is not None and untouched
                 and error.template == light_owner.USED_BY and error.fields.get("user") == "Lamp Shade", str(error))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    _rig(scene, subject, "AREA")
    bpy.ops.wm.save_as_mainfile(filepath=str(sl.OUT / "light-shared-object-library.blend"))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    with bpy.data.libraries.load(str(sl.OUT / "light-shared-object-library.blend"), link=True) as (source, target):
        target.objects = ["Key Light"]
    scene.collection.objects.link(target.objects[0])
    error, untouched = _refused_untouched(lambda: _rig(scene, subject, "SPOT"))
    REPORT.check("linked_light_object_refuses", error is not None and untouched
                 and error.template == light_owner.LINKED, str(error))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    default = [("KEY", None), ("FILL", None), ("RIM", None)]
    light_system.rig(scene, default, [subject], (0.0, -8.0, 0.0), light_type="AREA")
    light_system.adjust(scene, _keys(scene)[0].name, "SOLO")
    rim = next(o for o in scene.objects if str(o.get(light_system.ROLE, "")).startswith("RIM/"))
    shared = bpy.data.collections.new("Rim Shared")
    scene.collection.children.link(shared)
    bpy.data.scenes.new("Elsewhere").collection.children.link(shared)
    scene.collection.objects.unlink(rim)
    shared.objects.link(rim)
    error, untouched = _refused_untouched(
        lambda: light_system.rig(scene, default, [subject], (0.0, -8.0, 0.0), light_type="SPOT"))
    REPORT.check("late_refusal_leaves_the_whole_rig", error is not None and untouched
                 and error.template == light_owner.SHARED_SCENE, str(error))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    other = bpy.data.scenes.new("Away")
    _rig(scene, subject, "AREA")
    key = _keys(scene)[0]
    light_system.adjust(scene, key.name, "SOLO")
    scene.collection.objects.unlink(key)
    other.collection.objects.link(key)
    light_system.rig(scene, [("FILL", None)], [subject], (0.0, -8.0, 0.0), light_type="AREA")
    fill = next(o for o in scene.objects if str(o.get(light_system.ROLE, "")).startswith("FILL/"))
    REPORT.check("departed_solo_light_leaves_new_lights_on", (fill.hide_render, fill.hide_viewport) == (False, False)
                 and light_system.SOLO not in scene, str((fill.hide_render, fill.hide_viewport)))
    scene = sl.empty_scene()
    subject = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    light_system.rig(scene, [("KEY", None), ("KEY", "RIGHT")], [subject], (0.0, -8.0, 0.0), light_type="AREA")
    light_system.rig(scene, [("KEY", None), ("KEY", "RIGHT")], [subject], (0.0, -8.0, 0.0), light_type="SPOT")
    REPORT.check("a_role_asked_twice_is_one_light", len(_keys(scene)) == 1 and _keys(scene)[0].data.type == "SPOT",
                 str([(k.name, k.data.type) for k in _keys(scene)]))


def main():
    try:
        for phase in (shared_collection_phase, separate_collections_phase, own_light_phase, solo_flags_phase,
                      instance_and_private_phase, solo_and_replace_phase, rig_under_solo_and_names_phase,
                      round_seventeen_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_LIGHT_SHARED_SCENES", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
