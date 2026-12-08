# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's scene data in the running app: what the person does while a sky is on, and who else uses what a sky
made (doc/angelo/sky_atmosphere.rst, "What the sky keeps"; the saved file and scene copies are
test_blender_sky_scene_data).

Review of d8fad66c626: MUST-2, a World picked through Lights while the sky was on was overwritten by Take Off and lost
by a re-apply; MUST-3, two scenes (not copies) sharing a camera undid each other's clip end, a made haze moved into the
person's own collection could be removed from another scene's instance of it, and an open card applied to whatever
scene the window switched to; node groups rebuilt by name emptied another scene's (found by gap-sky-220).
Review of b84e839c987: a copy of the sky's World, another scene's sky World or a World picked mid-preview was lost; a
renamed or deleted card scene; a small hand edit to a large clip end; a Geometry
Nodes Object Info or a World Override in another scene; an artist's group named like the sky's. Background, no
render. Writes sky-scene-users.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import datetime
import traceback
import types

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import sky_nodes, sky_preview, sky_spec, sky_system  # noqa: E402
from sky_scene_kit import (DAY, NIGHT, copy, is_own, made, nothing_made, own_world, picked,  # noqa: E402
                           reopen, snapshot, sun)

REPORT = sl.Report("sky-scene-users.json")


def world_choice_phase():
    """A World picked while the sky is on is the person's last word: Take Off leaves it, a new Apply keeps it for Take
    Off (and the file keeps it), Cancel on the card leaves it."""
    from angelo_agent import light_system
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    picked("Picked")
    light_system.adjust(scene, "Picked", "USE")
    sky_system.clear(scene)
    REPORT.check("take_off_keeps_a_picked_world", scene.world.name == "Picked" and nothing_made(),
                 "%s %s" % (scene.world, made()))
    scene = sl.pole_scene()   # Held out: picked, then the sky applied again and the file saved.
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    picked("Chosen")
    light_system.adjust(scene, "Chosen", "USE")
    sky_system.apply(scene, DAY)
    scene = reopen("sky-picked.blend")
    REPORT.check("picked_world_saved_under_a_new_sky",
                 "Chosen" in bpy.data.worlds and sky_system.facts(scene)["applied"], str(list(bpy.data.worlds.keys())))
    sky_system.clear(scene)
    REPORT.check("take_off_after_reapply_restores_the_pick", scene.world is not None and scene.world.name == "Chosen"
                 and nothing_made(), "%s %s" % (scene.world, made()))
    scene = sl.pole_scene()   # Held out: picked, then the card opened, previewed and cancelled.
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    picked("Kept")
    light_system.adjust(scene, "Kept", "USE")
    preview = sky_preview.Preview(sky_system.state(scene).get("request"), datetime.date(2026, 6, 21))
    host = types.SimpleNamespace(window=lambda: types.SimpleNamespace(scene=scene), after=lambda delay, function: None)
    preview.start(host, lambda: dict(DAY))
    preview.show()
    preview.restore()
    REPORT.check("cancel_keeps_a_picked_world", scene.world.name == "Kept" and nothing_made()
                 and sky_preview.MARK not in scene, "%s %s" % (scene.world, made()))


def two_scene_camera_phase():
    """Two scenes (neither a copy) show one camera, each sky needing it to reach its own distance: whichever goes
    first, the other's reach stays, and the camera's own value comes back last; a scene deleted with its sky on gives
    its reach back at the next save."""
    for wide_first in (True, False):
        order = "wide_first" if wide_first else "wide_second"
        first = sl.pole_scene()
        camera = first.camera
        camera.data.clip_end = 100.0
        second = bpy.data.scenes.new("Other")
        second.collection.objects.link(camera)
        second.camera = camera
        sl.plane(first if wide_first else second, "Wide", 3000.0, sl.material("Wide"))
        sky_system.apply(first, NIGHT)
        sky_system.apply(second, NIGHT)
        need = {s.name: sky_system.state(s)["clip_need"] for s in (first, second)}
        REPORT.check("needs_differ_" + order, abs(need[first.name] - need[second.name]) > 1.0, str(need))
        REPORT.check("reaches_the_farthest_" + order, abs(camera.data.clip_end - max(need.values()))
                     < 1e-4 * max(need.values()), "%s %s" % (camera.data.clip_end, need))
        sky_system.clear(first)
        REPORT.check("first_off_keeps_the_seconds_reach_" + order, abs(camera.data.clip_end - need[second.name])
                     < 1e-4 * need[second.name], "%s %s" % (camera.data.clip_end, need))
        sky_system.clear(second)
        REPORT.check("last_off_restores_the_clip_" + order, abs(camera.data.clip_end - 100.0) < 1e-6
                     and sky_system.CLIP_BASE not in camera.data, str(camera.data.clip_end))
    first = sl.pole_scene()   # Held out: the scene needing more deleted with its sky on.
    camera = first.camera
    camera.data.clip_end = 100.0
    second = bpy.data.scenes.new("Other")
    second.collection.objects.link(camera)
    second.camera = camera
    sl.plane(second, "Wide", 3000.0, sl.material("Wide"))
    sky_system.apply(first, NIGHT)
    sky_system.apply(second, NIGHT)
    kept_need = sky_system.state(first)["clip_need"]
    bpy.data.scenes.remove(second)
    sky_preview.saving()   # What the save_pre handler runs.
    scene = reopen("sky-camera-deleted.blend")
    camera = scene.camera
    REPORT.check("deleted_scene_gives_its_reach_back", abs(camera.data.clip_end - kept_need) < 1e-4 * kept_need,
                 "%s %s" % (camera.data.clip_end, kept_need))
    sky_system.clear(scene)
    REPORT.check("deleted_scene_last_off_restores", abs(camera.data.clip_end - 100.0) < 1e-6, str(camera.data.clip_end))


def own_collection_phase():
    """A made haze the person moved into a collection of their own is theirs: no Apply or Take Off removes it, nor
    takes it out of another scene's instance of that collection."""
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    haze = sky_system.ref(scene, sky_system.HAZE_REF)
    name = haze.name
    mine = bpy.data.collections.new("Mine")
    scene.collection.children.link(mine)
    mine.objects.link(haze)
    scene.collection.objects.unlink(haze)
    other = copy(scene, "LINK_COPY")
    shows = bpy.data.scenes.new("Shows")
    instance = bpy.data.objects.new("Mine Instance", None)
    instance.instance_type, instance.instance_collection = "COLLECTION", mine
    shows.collection.objects.link(instance)
    sky_system.apply(other, DAY)
    REPORT.check("apply_on_copy_keeps_a_moved_haze", bpy.data.objects.get(name) is not None and name in mine.objects,
                 str(list(mine.objects.keys())))
    for each in (other, scene):
        sky_system.clear(each)
    REPORT.check("take_off_keeps_a_moved_haze", bpy.data.objects.get(name) is not None and name in mine.objects
                 and name in scene.objects and name in instance.instance_collection.all_objects, str(made()))
    REPORT.check("moved_haze_take_off_restores_world", is_own(scene.world), str(scene.world))


def open_card_phase():
    """The card stays on the scene it opened on: the window switched to another scene, Apply puts the previewed sky
    on the first scene and leaves the other untouched."""
    from angelo_agent import sky_card
    scene = sl.pole_scene()
    own_world(scene)
    elsewhere = bpy.data.scenes.new("Elsewhere")
    shown = {"scene": scene}
    host = types.SimpleNamespace(window=lambda: types.SimpleNamespace(scene=shown["scene"]),
                                 after=lambda delay, function: None, redraw=lambda: None, close=lambda how: None)
    card = sky_card.SkyCard(today=datetime.date(2026, 6, 21))
    card.opened(host)
    card.live.show()
    REPORT.check("card_previews_its_scene", scene.get(sky_preview.MARK) is not None)
    shown["scene"] = elsewhere
    try:
        card._apply(host, False)
    except RuntimeError as error:   # The Undo push needs a window; the sky is on before it.
        REPORT.data["details"]["undo_push"] = str(error)
    sky_preview._LIVE.clear()
    REPORT.check("apply_lands_on_the_cards_scene", sky_system.facts(scene)["applied"]
                 and sky_preview.MARK not in scene and sky_system.STATE not in elsewhere
                 and elsewhere.world is None, "%s %s" % (sky_system.facts(scene), elsewhere.world))
    # Review of b84e839c987: held by the scene's session id. Renamed, Cancel still finds it; gone, Apply touches
    # no other scene.
    sky_system.clear(scene)
    card = sky_card.SkyCard(today=datetime.date(2026, 6, 21))
    shown["scene"] = scene
    card.opened(host)
    card.live.show()
    scene.name = "Renamed"
    card.live.restore()
    REPORT.check("renamed_scene_cancel_puts_back", is_own(scene.world) and sky_preview.MARK not in scene
                 and nothing_made(), "%s %s" % (scene.world, made()))
    # Task Q r2 (review of e5ef72543ee): windy sky preview -> rename scene -> Cancel puts back without false refusal.
    windy = dict(DAY, clouds="FEW", wind=10.0)
    card = sky_card.SkyCard(today=datetime.date(2026, 6, 21))
    card.opened(host)
    card.live.request_of = lambda: dict(windy)
    card.live.show()
    marked_before = scene.get(sky_preview.MARK) is not None and scene.world == sky_system.ref(scene, sky_system.WORLD_REF)
    tree_anim = scene.world.node_tree.animation_data if (scene.world and scene.world.node_tree) else None
    has_wind_driver = bool(tree_anim and any(
        t.id == scene and t.data_path == "render.fps"
        for d in tree_anim.drivers for v in d.driver.variables for t in v.targets))
    scene.name = "Renamed Windy"
    refused_before = card.live.refusal()
    card.live.restore()
    REPORT.check("renamed_scene_windy_cancel_puts_back", marked_before and has_wind_driver and refused_before is None
                 and is_own(scene.world) and sky_preview.MARK not in scene and nothing_made(),
                 "%s %s %s %s %s" % (marked_before, has_wind_driver, refused_before, scene.world, made()))
    card = sky_card.SkyCard(today=datetime.date(2026, 6, 21))
    card.opened(host)
    card.live.show()
    shown["scene"] = elsewhere
    bpy.data.scenes.remove(scene)
    closed = []
    host.close = lambda how: closed.append(how)
    card._apply(host, False)
    sky_preview._LIVE.clear()
    REPORT.check("gone_scene_apply_touches_no_other", closed and sky_system.STATE not in elsewhere
                 and elsewhere.world is None, "%s %s" % (closed, elsewhere.world))


def node_groups_phase():
    """A cloudy night has a cloud and a night group: another scene's sky (a linked copy, a full copy, a scene of its
    own) built, rebuilt or taken off never empties them, and no made group outlives every sky (gap-sky-220: groups
    were rebuilt by name, so the second scene's apply left the first's group nodes pointing at nothing)."""
    cloudy = dict(NIGHT, clouds="SCATTERED")
    for kind in ("LINK_COPY", "FULL_COPY", None):
        scene = sl.pole_scene()
        groups_before = set(bpy.data.node_groups.keys())   # After the reset (review of aa1179b1679).
        sky_system.apply(scene, cloudy)
        kept = snapshot(scene)
        label = kind or "own_scene"
        REPORT.check("cloudy_night_has_both_groups_" + label, len(kept["groups"]) >= 2
                     and all(count > 0 for _n, _g, count in kept["groups"]), str(kept["groups"]))
        other = copy(scene, kind) if kind else bpy.data.scenes.new("Other")
        if kind is None:
            other.camera = scene.camera
        sky_system.apply(other, dict(cloudy, date="2026-03-04"))
        sky_system.apply(other, dict(cloudy, date="2026-03-05"))   # Rebuilt: its own groups again.
        REPORT.check("another_scenes_sky_keeps_these_groups_" + label, snapshot(scene)["groups"] == kept["groups"],
                     "%s vs %s" % (snapshot(scene)["groups"], kept["groups"]))
        sky_system.clear(other)
        REPORT.check("another_scenes_take_off_keeps_these_groups_" + label,
                     snapshot(scene)["groups"] == kept["groups"], str(snapshot(scene)["groups"]))
        sky_system.clear(scene)
        made_groups = sorted(set(bpy.data.node_groups.keys()) - groups_before)   # Review of c2787902cfa: by set.
        REPORT.check("no_made_group_outlives_the_skies_" + label, made_groups == [], str(made_groups))


def picked_sky_worlds_phase():
    """Review of b84e839c987, MUST-2: a copy of the sky's own World (Blender's World selector copies its properties)
    and another scene's sky World, each picked while the sky is on, are the person's: a new Apply keeps them, Take
    Off leaves them; a World picked while the card's preview is on is left by Cancel."""
    from angelo_agent import light_system
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    duplicate = scene.world.copy()   # What the World selector's New does with the sky's World shown.
    duplicate.name = "Edited Sky"
    scene.world = duplicate
    sky_system.apply(scene, DAY)
    REPORT.check("copied_sky_world_kept_by_reapply", "Edited Sky" in bpy.data.worlds, str(list(bpy.data.worlds.keys())))
    scene.world = bpy.data.worlds["Edited Sky"]
    sky_system.clear(scene)
    REPORT.check("copied_sky_world_kept_by_take_off", scene.world is not None and scene.world.name == "Edited Sky",
                 str(scene.world))
    other = bpy.data.scenes.new("Other Sky")
    sky_system.apply(other, DAY)
    other_world = other.world
    sky_system.apply(scene, NIGHT)
    light_system.adjust(scene, other_world.name, "USE")
    sky_system.clear(scene)
    REPORT.check("other_scenes_sky_world_kept", scene.world == other_world and other.world == other_world
                 and sky_system.facts(other)["applied"], "%s %s" % (scene.world, other.world))
    scene = sl.pole_scene()   # Held out: picked mid-preview over an applied sky, then Cancel.
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    preview = sky_preview.Preview(sky_system.state(scene).get("request"), datetime.date(2026, 6, 21))
    host = types.SimpleNamespace(window=lambda: types.SimpleNamespace(scene=scene), after=lambda delay, function: None)
    preview.start(host, lambda: dict(DAY))
    preview.show()
    picked("Mid Preview")
    light_system.adjust(scene, "Mid Preview", "USE")
    preview.restore()
    sky_preview._LIVE.clear()
    REPORT.check("cancel_keeps_a_world_picked_mid_preview", scene.world.name == "Mid Preview"
                 and sky_system.STATE not in scene and nothing_made(), "%s %s" % (scene.world, made()))


def other_users_phase():
    """Review of b84e839c987, MUST-3: another scene's Geometry Nodes Object Info using the haze, and another scene's
    World Override using the sky World, are uses: Take Off and a new Apply leave both; an artist's group named like
    the sky's, used by nothing, is theirs and stays."""
    scene = sl.pole_scene()
    sky_system.apply(scene, NIGHT)
    haze = sky_system.ref(scene, sky_system.HAZE_REF)
    name = haze.name
    other = bpy.data.scenes.new("Consumer")
    holder = bpy.data.objects.new("Holder", bpy.data.meshes.new("Holder"))
    other.collection.objects.link(holder)
    tree = bpy.data.node_groups.new("Reads Haze", "GeometryNodeTree")
    info = tree.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = haze
    holder.modifiers.new("GN", "NODES").node_group = tree
    world = scene.world
    sun_before = sun(scene)
    other.view_layers[0].world_override = world
    backup = bpy.data.node_groups.new(sky_nodes.CLOUD_GROUP + ".Backup", "ShaderNodeTree")
    backup.use_fake_user = False
    sky_system.apply(scene, DAY)
    REPORT.check("world_override_keeps_its_world", other.view_layers[0].world_override == world
                 and scene.world != world and sun(types.SimpleNamespace(world=world)) == sun_before,
                 "%s %s" % (scene.world, world))
    sky_system.clear(scene)
    REPORT.check("object_info_keeps_the_haze", bpy.data.objects.get(name) is not None
                 and info.inputs["Object"].default_value == bpy.data.objects.get(name), str(made()))
    REPORT.check("artists_named_group_stays", backup.name in bpy.data.node_groups,
                 str(list(bpy.data.node_groups.keys())))


def camera_edges_phase():
    """Review of b84e839c987, MUST-3: a large clip end that already reaches is never tagged, so a small hand edit to it
    stays."""
    scene = sl.pole_scene()
    scene.camera.data.clip_end = 200000.0
    sky_system.apply(scene, NIGHT)
    REPORT.check("reaching_camera_not_tagged", sky_system.CLIP_BASE not in scene.camera.data)
    scene.camera.data.clip_end = 199990.0
    sky_preview.saving()
    sky_system.clear(scene)
    REPORT.check("small_hand_edit_stays", abs(scene.camera.data.clip_end - 199990.0) < 1e-3,
                 str(scene.camera.data.clip_end))


def windy_rename_phase():
    """Task Q r2 (review of e5ef72543ee): renaming a scene accepts Apply for a windy sky (in-session and across
    save/reload), while retargeting its cloud driver or editing its driver expression still refuses Apply and Cancel."""
    windy = dict(DAY, clouds="FEW", wind=10.0)
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, windy)
    world = scene.world
    scene.name = "Shot_010"
    error = ""
    try:
        sky_system.apply(scene, dict(windy, wind=12.0))
    except sky_spec.SkyError as failure:
        error = str(failure)
    REPORT.check("windy_renamed_scene_apply_accepted", not error and scene.world == world, error)
    scene.name = "Shot_020"
    scene = reopen("sky-windy-renamed.blend")
    world = scene.world
    error = ""
    try:
        sky_system.apply(scene, dict(windy, wind=14.0))
    except sky_spec.SkyError as failure:
        error = str(failure)
    REPORT.check("windy_renamed_scene_reopen_apply_accepted", not error and scene.world == world, error)
    other_scene = bpy.data.scenes.new("Other Scene")
    scene.world.node_tree.animation_data.drivers[0].driver.variables[0].targets[0].id = other_scene
    apply_refused = False
    try:
        sky_system.apply(scene, DAY)
    except sky_spec.SkyError:
        apply_refused = True
    cancel_reason = sky_system.refusal(scene, removing=True)
    put_back_reason = sky_preview.put_back(scene, None, datetime.date(2026, 6, 21))
    REPORT.check("windy_retargeted_to_other_scene_refuses",
                 apply_refused and bool(cancel_reason) and bool(put_back_reason) and scene.world == world,
                 "%s %s %s" % (apply_refused, cancel_reason, put_back_reason))
    scene = sl.pole_scene()
    sky_system.apply(scene, windy)
    obj = bpy.data.objects.new("DriverObj", None)
    target = scene.world.node_tree.animation_data.drivers[0].driver.variables[0].targets[0]
    target.id_type, target.id = "OBJECT", obj
    obj_refused = False
    try:
        sky_system.apply(scene, DAY)
    except sky_spec.SkyError:
        obj_refused = True
    REPORT.check("windy_retargeted_to_object_refuses", obj_refused)
    scene = sl.pole_scene()
    sky_system.apply(scene, windy)
    scene.world.node_tree.animation_data.drivers[0].driver.expression = "-frame * 0.5"
    expr_refused = False
    try:
        sky_system.apply(scene, DAY)
    except sky_spec.SkyError:
        expr_refused = True
    REPORT.check("windy_driver_expression_edit_refuses", expr_refused)


def main():
    try:
        for phase in (world_choice_phase, picked_sky_worlds_phase, two_scene_camera_phase, camera_edges_phase,
                      own_collection_phase, other_users_phase, open_card_phase, windy_rename_phase,
                      node_groups_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_SCENE_USERS", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
