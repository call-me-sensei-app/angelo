# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's scene data in the running app: what a saved file keeps, and what each scene owns
(doc/angelo/sky_atmosphere.rst, "What the sky keeps").

Review of cbb6b98cdbb: MUST-2, a single-user World with no Fake User was left out of a .blend saved with the sky on
(the scene kept its name only), so Take Off after reopening found nothing; MUST-3, a linked scene copy shares the
World and objects and copies the scene's properties, so Apply or Take Off on the copy rewrote or removed the source's
sky. Background, no render: a disk round trip after Apply and during an uncommitted preview, with the person's own
node tree checked when it comes back; a scene that had no World; Linked Copy and Full Copy, each applied and taken off
in both orders; a camera two scenes share; an undated sky restored on another day; the haze's output for
each engine (EEVEE's isotropic); a sky's objects told from a linked object of another library that shares their name
(review L3 of 50b063ff475: scene membership by name). Writes sky-scene-data.json under ANGELO_QA_DIR.
Split by the 500-line rule: what the person does and who else uses a sky is test_blender_sky_scene_users.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import datetime
import traceback

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import sky_preview, sky_system  # noqa: E402
from sky_scene_kit import DAY, NIGHT, copy, is_own, made, own_world, reopen, snapshot, sun  # noqa: E402

REPORT = sl.Report("sky-scene-data.json")


def save_after_apply_phase():
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    REPORT.check("applied_world_is_the_skys", scene.world.name != "Studio Grey" and sky_system.facts(scene)["applied"])
    REPORT.check("own_world_kept_alive", bpy.data.worlds["Studio Grey"].users >= 1,
                 str(bpy.data.worlds["Studio Grey"].users))
    scene = reopen("sky-applied.blend")
    REPORT.check("own_world_saved", "Studio Grey" in bpy.data.worlds, str(list(bpy.data.worlds.keys())))
    REPORT.check("sky_still_on_after_reopen", sky_system.facts(scene)["applied"])
    sky_system.clear(scene)
    REPORT.check("take_off_after_reopen_restores_own_world", is_own(scene.world), str(scene.world))
    REPORT.check("take_off_after_reopen_leaves_nothing", made() == {"worlds": [], "objects": []}
                 and not any(key in scene for key in sky_system.REFS) and sky_system.STATE not in scene, str(made()))


def save_during_preview_phase():
    scene = sl.pole_scene()
    own_world(scene)
    preview = sky_preview.Preview(None, datetime.date(2026, 6, 21))
    preview.scene, preview.request_of = scene.session_uid, lambda: dict(NIGHT)
    preview.show()   # The card's live sky, not applied: the scene carries the mark.
    REPORT.check("preview_marks_the_scene",
                 scene.get(sky_preview.MARK) is not None and sky_system.facts(scene)["applied"])
    sky_preview._LIVE.clear()   # The file is reopened: no open card.
    scene = reopen("sky-preview.blend")
    REPORT.check("own_world_saved_during_preview", "Studio Grey" in bpy.data.worlds)
    sky_preview.settle(list(bpy.data.scenes))   # What the load handler's timer runs.
    REPORT.check("preview_settles_to_own_world", is_own(scene.world) and sky_preview.MARK not in scene
                 and made() == {"worlds": [], "objects": []}, "%s %s" % (scene.world, made()))


def no_world_phase():
    """Held out: a scene with no World gets none back, and leaves nothing behind."""
    scene = sl.pole_scene()
    scene.world = None
    sky_system.apply(scene, DAY)
    scene = reopen("sky-no-world.blend")
    sky_system.clear(scene)
    REPORT.check("no_world_stays_none", scene.world is None and made()["worlds"] == [], str(made()))


def linked_copy_phase():
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    source = snapshot(scene)
    REPORT.check("night_has_haze_and_moon", source["haze"] and source["moon"], str(source))
    other = copy(scene, "LINK_COPY")
    REPORT.check("linked_copy_shares_the_sky", other.world == scene.world, str(snapshot(other)))
    sky_system.apply(other, DAY)
    REPORT.check("apply_on_copy_leaves_source", snapshot(scene) == source, "%s vs %s" % (snapshot(scene), source))
    REPORT.check("apply_on_copy_is_its_own", other.world != scene.world and sky_system.facts(other)["applied"]
                 and sun(other) != source["sun"] and source["haze"] not in other.objects
                 and source["moon"] not in other.objects, str(snapshot(other)))
    sky_system.clear(other)
    REPORT.check("take_off_on_copy_leaves_source", snapshot(scene) == source, str(snapshot(scene)))
    REPORT.check("take_off_on_copy_restores_own_world", is_own(other.world), str(other.world))
    third = copy(scene, "LINK_COPY")   # Held out: the source taken off first, then the copy applied and taken off.
    shared = snapshot(third)
    sky_system.clear(scene)
    REPORT.check("take_off_on_source_leaves_copy", snapshot(third) == shared and is_own(scene.world),
                 "%s vs %s" % (snapshot(third), shared))
    sky_system.apply(third, DAY)
    sky_system.apply(scene, DAY)   # Held out: the source applied again while the copy has its own.
    kept = snapshot(third)
    sky_system.apply(scene, NIGHT)
    REPORT.check("apply_on_source_leaves_copy", snapshot(third) == kept, "%s vs %s" % (snapshot(third), kept))
    for each in (third, scene):
        sky_system.clear(each)
    REPORT.check("all_taken_off_leaves_nothing", all(is_own(s.world) for s in (scene, other, third))
                 and made() == {"worlds": [], "objects": []}, str(made()))


def full_copy_phase():
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    source = snapshot(scene)
    other = copy(scene, "FULL_COPY")
    REPORT.check("full_copy_has_its_own_sky", other.world != scene.world and sky_system.facts(other)["applied"],
                 str(snapshot(other)))
    sky_system.apply(other, DAY)
    REPORT.check("apply_on_full_copy_leaves_source", snapshot(scene) == source, str(snapshot(scene)))
    sky_system.clear(other)
    REPORT.check("take_off_on_full_copy", is_own(other.world) and snapshot(scene) == source, str(snapshot(other)))
    sky_system.clear(scene)
    REPORT.check("full_copy_leaves_nothing", made() == {"worlds": [], "objects": []}, str(made()))


def shared_camera_phase():
    """Fog stretches the render camera's clip end; a linked copy shares the camera: the last Take Off puts it back."""
    scene = sl.pole_scene()
    scene.camera.data.clip_end = 100.0
    sky_system.apply(scene, NIGHT)
    stretched = scene.camera.data.clip_end
    other = copy(scene, "LINK_COPY")
    sky_system.clear(other)
    REPORT.check("copy_take_off_keeps_the_shared_clip", scene.camera.data.clip_end == stretched > 100.0,
                 str(scene.camera.data.clip_end))
    sky_system.clear(scene)
    REPORT.check("last_take_off_restores_the_clip", abs(scene.camera.data.clip_end - 100.0) < 1e-6,
                 str(scene.camera.data.clip_end))


def undated_phase():
    """A sky applied with no date restores, on another day, the sky of the day it was applied."""
    scene = sl.pole_scene()
    sky_system.apply(scene, {"place": {"city": "Tokyo"}, "moment": "NOON"}, today=datetime.date(2026, 3, 1))
    first = sun(scene)
    kept = sky_system.state(scene)["request"]
    REPORT.check("undated_request_keeps_its_day", kept.get("date") == "2026-03-01", str(kept))
    sky_preview.put_back(scene, kept, datetime.date(2026, 9, 1))
    REPORT.check("undated_restore_same_sun", sun(scene) == first, "%s vs %s" % (sun(scene), first))


def haze_outputs_phase():
    """The haze layer has two outputs (doc/angelo/sky_atmosphere.rst, "Engines"): the forward-scattering one
    Cycles uses, and EEVEE's own isotropic one (EEVEE's world lighting rings around the sun for any forward
    phase), both at the same density, for light haze and for fog."""
    from angelo_agent import sky_nodes
    for haze, anisotropy in (("LIGHT", sky_nodes.HAZE_ANISOTROPY), ("FOG", sky_nodes.FOG_ANISOTROPY)):
        scene = sl.pole_scene()
        sky_system.apply(scene, {"place": {"city": "Tokyo"}, "moment": "NOON", "haze": haze})
        tree = bpy.data.materials[sky_nodes.HAZE_MATERIAL].node_tree
        found = {}
        for node in tree.nodes:
            if node.type == "OUTPUT_MATERIAL" and node.inputs["Volume"].is_linked:
                scatter = node.inputs["Volume"].links[0].from_node
                found[node.target] = (round(scatter.inputs["Anisotropy"].default_value, 4),
                                      scatter.inputs["Density"].default_value)
        REPORT.check("haze_%s_outputs_per_engine" % haze.lower(), set(found) == {"ALL", "EEVEE"}
                     and found["ALL"][0] == round(anisotropy, 4) and found["EEVEE"][0] == 0.0
                     and found["ALL"][1] == found["EEVEE"][1] > 0.0, str(found))
    eevee = next(n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.target == "EEVEE")
    scatter = eevee.inputs["Volume"].links[0].from_node
    scatter.inputs["Density"].default_value *= 2.0   # Edited by hand in EEVEE's branch only.
    read = {}
    for engine in ("CYCLES", "BLENDER_EEVEE"):
        scene.render.engine = engine
        read[engine] = sky_system.facts(scene)["haze"]["visibility_km"]
    REPORT.check("haze_visibility_reads_the_rendered_branch", abs(read["BLENDER_EEVEE"] * 2.0 - read["CYCLES"]) < 1e-3,
                 str(read))
    second = tree.nodes.new("ShaderNodeOutputMaterial")   # Two EEVEE outputs: the active one is what renders.
    second.target = "EEVEE"
    thick = tree.nodes.new("ShaderNodeVolumeScatter")
    thick.inputs["Density"].default_value = scatter.inputs["Density"].default_value * 4.0
    tree.links.new(thick.outputs[0], second.inputs["Volume"])
    scene.render.engine = "BLENDER_EEVEE"
    tie = {}
    for active in (second, eevee):
        active.is_active_output = True
        tie[active.name] = sky_system.facts(scene)["haze"]["visibility_km"]
    REPORT.check("haze_reads_the_active_output_among_equals", abs(tie[second.name] * 4.0 - tie[eevee.name]) < 1e-3,
                 str(tie))
    tree.nodes.remove(second)
    tree.nodes.remove(thick)
    eevee.is_active_output = True
    for link in list(eevee.inputs["Volume"].links):   # EEVEE's own output, disconnected: EEVEE renders no haze.
        tree.links.remove(link)
    scene.render.engine = "BLENDER_EEVEE"
    REPORT.check("haze_unlinked_eevee_output_reads_none", sky_system.facts(scene)["haze"]["visibility_km"] is None,
                 str(sky_system.facts(scene)["haze"]))


def _same_names(*far):
    """A library file holding an object named as each a sky makes: a 2 m cube centred ``far`` metres out on x for the
    haze's name (rendered geometry the haze must reach), an empty for the moon's. Linked into the open file (before
    any sky, so the library's objects are made under exactly those names); returns {name: linked object}."""
    from angelo_agent import sky_nodes
    path = str(sl.OUT / "same-names.blend")
    out = far[0] if far else 0.0   # In the mesh itself: a library object's matrix is never evaluated here.
    mesh = bpy.data.meshes.new("Same Name Cube")
    mesh.from_pydata([(out + x, y, 1.0 + z) for z in (-1.0, 1.0) for y in (-1.0, 1.0) for x in (-1.0, 1.0)], [],
                     [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)])
    cube = bpy.data.objects.new(sky_nodes.HAZE_OBJECT, mesh)
    empty = bpy.data.objects.new(sky_system.MOON_LIGHT, None)
    bpy.data.libraries.write(path, {cube, empty})
    bpy.data.objects.remove(cube)
    bpy.data.objects.remove(empty)
    bpy.data.meshes.remove(mesh)
    names = [sky_nodes.HAZE_OBJECT, sky_system.MOON_LIGHT]
    with bpy.data.libraries.load(path, link=True) as (_source, target):
        target.objects = list(names)
    return {name: obj for name, obj in zip(names, target.objects)}


KEYED = {"place": {"city": "Cape Town"}, "date": "2026-12-01", "keys": [   # Clear at frame 1, hazy at 101.
    {"frame": 1, "time": "07:00", "clouds": "CLEAR"}, {"frame": 101, "time": "17:00", "look": "OVERCAST"}]}


def same_name_phase():
    """A sky's haze and moon are those objects, never another of the same name: a linked object of another library
    may share it (Blender keeps names unique per library). Membership, Take Off and the haze's reach all go by the
    object itself."""
    from angelo_agent import sky_nodes
    # 1. Unlinked from the scene, with and without a same-named linked object in it: no haze, no moon; a keyed haze's
    # rows, a number at its hazy key before, say None at every key after.
    for case, request, linked in (("alone", NIGHT, False), ("beside_same_names", NIGHT, True),
                                  ("keyed_beside_same_names", KEYED, True)):
        scene = sl.pole_scene()
        others = _same_names() if linked else {}
        sky_system.apply(scene, request, today=datetime.date(2026, 12, 1))
        facts = sky_system.facts(scene)
        haze, moon = sky_system.ref(scene, sky_system.HAZE_REF), sky_system.ref(scene, sky_system.MOON_REF)
        made_objects = [obj for obj in (haze, moon) if obj is not None]
        keyed = request is KEYED
        rows = {k.get("frame"): k.get("haze_visibility_km", "no field") for k in facts.get("keys") or ()}
        ok = facts["haze"] is not None and (keyed or facts["moon_light"] is not None) and (
            not keyed or (rows.get(1, "missing") is None and isinstance(rows.get(101), float)))
        collide = all(obj.name in others and others[obj.name].name == obj.name and others[obj.name] != obj
                      for obj in made_objects) if linked else True   # The names really are shared.
        for obj in made_objects:
            scene.collection.objects.unlink(obj)
        for other in others.values():
            scene.collection.objects.link(other)
        facts = sky_system.facts(scene)
        after = {k.get("frame"): k.get("haze_visibility_km", "no field") for k in facts.get("keys") or ()}
        REPORT.check("unlinked_sky_objects_read_none_%s" % case,
                     ok and collide and facts["haze"] is None and facts["moon_light"] is None
                     and (not keyed or after == {1: None, 101: None}),
                     str((rows, facts["haze"], facts["moon_light"], after, [o.name for o in made_objects])))
    # 2. Same-named linked objects in the scene before Apply, first in its root: the haze reaches the linked cube (the
    # person's geometry, whatever its name), facts name the sky's own objects, and Take Off removes them.
    far = 300.0
    scene = sl.pole_scene()
    others = _same_names(far)
    for other in others.values():
        scene.collection.objects.link(other)
    sky_system.apply(scene, NIGHT)
    haze, moon = sky_system.ref(scene, sky_system.HAZE_REF), sky_system.ref(scene, sky_system.MOON_REF)
    first = {name: scene.collection.objects.get(name) for name in others}
    radius = max(abs(v.co.x) for v in haze.data.vertices) if haze is not None else None
    want = min(max((far + 1.0) * sky_system.HAZE_REACH, sky_system.MIN_HAZE_RADIUS), sky_system.MAX_HAZE_RADIUS)
    REPORT.check("haze_reaches_a_same_named_object_of_the_persons", radius is not None and abs(radius - want) < 1e-3,
                 "radius %s, want %s" % (radius, want))
    facts = sky_system.facts(scene)
    REPORT.check("facts_name_the_skys_own_beside_same_names",
                 all(first[name] == others[name] for name in others) and haze is not None and moon is not None
                 and haze.name == others[sky_nodes.HAZE_OBJECT].name and moon.name == others[sky_system.MOON_LIGHT].name
                 and haze.library is None and moon.library is None and facts["haze"] is not None
                 and isinstance(facts["haze"]["visibility_km"], float) and facts["moon_light"] is not None,
                 str((facts["haze"], facts["moon_light"])))
    sky_system.clear(scene)
    left = [o.name for o in scene.objects if o.library is None and sky_system.OWNER in o]
    REPORT.check("take_off_removes_the_skys_own_beside_same_names", not left and made() == {"worlds": [], "objects": []}
                 and all(sky_system.in_scene(scene, other) for other in others.values()), str((left, made())))


def main():
    try:
        for phase in (save_after_apply_phase, save_during_preview_phase, no_world_phase, linked_copy_phase,
                      full_copy_phase, shared_camera_phase, undated_phase, haze_outputs_phase, same_name_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_SCENE_DATA", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
