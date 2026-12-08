# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's scene data at the edges the review of b97e5624656 found (doc/angelo/sky_atmosphere.rst, "What the sky
keeps"; the saved file and scene copies are test_blender_sky_scene_data, the person's picks and other users
test_blender_sky_scene_users).

MUST-6: a linked copy's apply after the source's Take Off left the shared sky World behind. MUST-2: a World picked
while the card was open was replaced by Cancel after the preview refreshed, and by the reload of a file saved with the
pick shown. MUST-3: a World Override or an ID property of the scene's own (Blender's user map reports them as the same
scene); a camera shortened by hand below
the haze; a small hand edit; a card opened for one scene while the window shows another; the wind's driver aimed at
whichever scene the window showed. MUST-5: an artist's group added to a sky World. SHOULD-7: a deleted scene's card
left registered. Background, no render. Writes sky-scene-edges.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import datetime
import json
import traceback
import types

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import light_system, sky_card, sky_nodes, sky_preview, sky_system  # noqa: E402
from sky_scene_kit import DAY, NIGHT, copy, made, nothing_made, own_world, picked, reopen, sun  # noqa: E402

REPORT = sl.Report("sky-scene-edges.json")
CARD_DAY = datetime.date(2026, 6, 21)


def host_for(shown):
    """A card host whose window shows ``shown["scene"]``."""
    return types.SimpleNamespace(window=lambda: types.SimpleNamespace(scene=shown["scene"]),
                                 after=lambda delay, function: None, redraw=lambda: None, close=lambda how: None)


def linked_copy_cleanup_phase():
    """MUST-6: the source taken off, its linked copy applies its own sky: the shared sky World it showed goes."""
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    other = copy(scene, "LINK_COPY")
    sky_system.clear(scene)
    sky_system.apply(other, DAY)
    REPORT.check("copy_apply_leaves_one_sky_world", len(made()["worlds"]) == 1, str(made()))
    sky_system.clear(other)
    REPORT.check("copy_take_off_leaves_nothing", nothing_made(), str(made()))


def picks_phase():
    """MUST-2: a World picked while the card is open is kept by Cancel after the preview refreshed, and by the
    reload of a file saved with the pick shown."""
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    preview = sky_preview.Preview(sky_system.state(scene).get("request"), CARD_DAY, scene)
    wanted = {"request": dict(DAY)}
    preview.start(host_for({"scene": scene}), lambda: wanted["request"])
    preview.show()
    picked("Refreshed Pick")
    light_system.adjust(scene, "Refreshed Pick", "USE")
    wanted["request"] = dict(DAY, clouds="SCATTERED")   # A choice changed: the preview shows again.
    preview.show()
    preview.restore()
    REPORT.check("cancel_after_refresh_keeps_the_pick", scene.world.name == "Refreshed Pick"
                 and sky_system.STATE not in scene and nothing_made(), "%s %s" % (scene.world, made()))
    sky_preview._LIVE.clear()
    sky_system.apply(scene, NIGHT)   # Held out: the pick shown when the file is saved during a preview.
    preview = sky_preview.Preview(sky_system.state(scene).get("request"), CARD_DAY, scene)
    preview.start(host_for({"scene": scene}), lambda: dict(DAY))
    preview.show()
    picked("Saved Pick")
    light_system.adjust(scene, "Saved Pick", "USE")
    sky_preview._LIVE.clear()
    scene = reopen("sky-edges-pick.blend")
    sky_preview.settle(list(bpy.data.scenes))
    REPORT.check("reload_keeps_the_pick_shown_when_saved", scene.world is not None
                 and scene.world.name == "Saved Pick" and sky_preview.MARK not in scene, str(scene.world))


def own_scene_uses_phase():
    """MUST-3: the scene's own view layer World Override on its sky World, and an ID property of its own on the moon,
    are uses beside the sky: a new Apply makes a new World and leaves the override's; the moon stays referenced."""
    scene = sl.pole_scene()
    sky_system.apply(scene, NIGHT)
    world, moon = scene.world, sky_system.ref(scene, sky_system.MOON_REF)
    sun_before = sun(scene)
    scene.view_layers[0].world_override = world
    scene["my_moon"] = moon
    sky_system.apply(scene, DAY)
    REPORT.check("own_override_keeps_its_world", scene.view_layers[0].world_override == world
                 and scene.world != world and sun(types.SimpleNamespace(world=world)) == sun_before,
                 "%s %s" % (scene.world, world))
    REPORT.check("own_property_keeps_the_moon", scene.get("my_moon") is not None
                 and scene["my_moon"].name in bpy.data.objects, str(scene.get("my_moon")))


def camera_phase():
    """MUST-3: a camera shortened by hand below the haze; a small hand edit to a stretched camera."""
    scene = sl.pole_scene()   # Reaching, so untagged; then shortened by hand below the haze.
    sky_system.apply(scene, NIGHT)
    need = sky_system.state(scene)["clip_need"]
    scene.camera.data.clip_end = 300.0
    sky_preview.saving()
    REPORT.check("shortened_camera_reaches_again", abs(scene.camera.data.clip_end - need) < 1e-3 * need,
                 "%s %s" % (scene.camera.data.clip_end, need))
    stretched = scene.camera.data.clip_end
    scene.camera.data.clip_end = stretched + 0.01   # A small edit by hand: the camera's own from now on.
    edited = scene.camera.data.clip_end
    sky_system.clear(scene)
    REPORT.check("small_edit_becomes_its_own", scene.camera.data.clip_end == edited and edited != stretched,
                 "%s %s" % (scene.camera.data.clip_end, edited))


def card_phase():
    """MUST-3: a card opened for one scene while the window shows another previews and cancels on its own scene; the
    wind's driver reads its own scene's frame rate. SHOULD-7: a deleted scene's card is no longer registered."""
    shown_scene = sl.pole_scene()
    own_world(shown_scene)
    other = bpy.data.scenes.new("Invoked")
    sky_system.apply(other, DAY)
    request = sky_system.state(other).get("request")
    card = sky_card.SkyCard(request, today=CARD_DAY, scene=other)
    host = host_for({"scene": shown_scene})
    card.opened(host)
    card.live.request_of = lambda: dict(NIGHT, wind=5.0, clouds="SCATTERED")   # A drifting deck: a driver.
    card.live.show()
    node = other.world.node_tree.nodes.get(sky_nodes.CLOUD_NODE) if other.world else None
    drivers = [] if node is None else [d for d in (other.world.node_tree.animation_data.drivers
                                                   if other.world.node_tree.animation_data else ())]
    REPORT.check("card_previews_the_invoking_scene", sky_preview.MARK in other and sky_preview.MARK not in shown_scene
                 and sky_system.STATE not in shown_scene, str(other.world))
    REPORT.check("wind_reads_its_own_scene", drivers and all(v.targets[0].id == other for d in drivers
                                                             for v in d.driver.variables),
                 str([[v.targets[0].id for v in d.driver.variables] for d in drivers]))
    card.live.restore()
    REPORT.check("cancel_puts_the_invoking_scenes_sky_back", sky_system.facts(other)["applied"]
                 and sky_preview.MARK not in other and sky_system.STATE not in shown_scene, str(other.world))
    card = sky_card.SkyCard(None, today=CARD_DAY, scene=other)
    card.opened(host)
    card.live.request_of = lambda: dict(NIGHT)
    card.live.show()
    uid = other.session_uid
    bpy.data.scenes.remove(other)
    card.live.restore()
    REPORT.check("deleted_scene_card_unregistered", uid not in sky_preview._LIVE, str(list(sky_preview._LIVE)))


def artist_group_phase():
    """MUST-5: a group of the artist's (named like the sky's, unmarked) added to a sky World stays through a new
    Apply."""
    scene = sl.pole_scene()
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED"))
    backup = bpy.data.node_groups.new(sky_nodes.CLOUD_GROUP + ".Backup", "ShaderNodeTree")
    node = scene.world.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = backup
    sky_system.apply(scene, DAY)
    REPORT.check("artists_group_in_a_sky_world_stays", backup.name in bpy.data.node_groups,
                 str(list(bpy.data.node_groups.keys())))


def internal_keys_phase():
    """Coordinator ruling on the review of 963b06e355a: nothing that shipped wrote names; a file from an internal build
    carrying its keys (datablocks by name, the camera's value on the scene, the old preview mark) loads and works
    cleanly. Its state is ignored: Take Off does nothing, no object or World named in it is claimed, and Sky and Sun
    applies and comes off as on a scene with none."""
    scene = sl.pole_scene()
    own_world(scene)
    ground = scene.objects["Ground"]
    scene[sky_system.STATE] = json.dumps({"previous_world": "Studio Grey", "world": "Studio Grey", "haze": "Ground",
                                          "moon": "Ground", "previous_clip_end": {scene.camera.data.name: 1.0},
                                          "request": DAY})
    scene["angelo_sky_preview"] = json.dumps({"applied": DAY, "today": "2026-06-21"})
    sky_preview.settle([scene])
    sky_system.settle_clips()
    sky_system.clear(scene)
    REPORT.check("internal_state_claims_nothing", scene.world.name == "Studio Grey" and ground.name in scene.objects
                 and scene.camera.data.clip_end > 1.0, "%s %s" % (scene.world, scene.camera.data.clip_end))
    sky_system.apply(scene, NIGHT)
    sky_system.clear(scene)
    REPORT.check("internal_state_then_a_sky_comes_off_cleanly", scene.world.name == "Studio Grey"
                 and ground.name in bpy.data.objects and nothing_made() and sky_system.STATE not in scene,
                 "%s %s" % (scene.world, made()))


def round_four_ownership_phase():
    """Review of b0c9c65e20d. MUST-5: an artist's group in a clear-noon sky World (none of its own) stays. MUST-6: the
    source scene deleted, its linked copy's own sky leaves the shared sky World behind no more."""
    scene = sl.pole_scene()
    sky_system.apply(scene, DAY)
    backup = bpy.data.node_groups.new(sky_nodes.CLOUD_GROUP + ".Backup", "ShaderNodeTree")
    scene.world.node_tree.nodes.new("ShaderNodeGroup").node_tree = backup
    sky_system.apply(scene, dict(DAY, date="2026-12-22"))
    sky_system.clear(scene)
    REPORT.check("artists_group_in_a_clear_sky_world_stays", backup.name in bpy.data.node_groups,
                 str(list(bpy.data.node_groups.keys())))
    source = sl.pole_scene()
    sky_system.apply(source, dict(NIGHT, clouds="SCATTERED"))
    other = copy(source, "LINK_COPY")
    bpy.data.scenes.remove(source)
    sky_system.apply(other, DAY)
    REPORT.check("deleted_source_copy_leaves_one_sky_world", len(made()["worlds"]) == 1, str(made()))


def round_five_phase():
    """Review of 963b06e355a. MUST-5: the person's copy of a sky's group (Blender copies its mark) stays through a new
    Apply. SHOULD-11: a scene whose sky state is no object stops no camera settling."""
    scene = sl.pole_scene()
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED"))
    made_group = next(n.node_tree for n in scene.world.node_tree.nodes if n.type == "GROUP")
    their_copy = made_group.copy()
    scene.world.node_tree.nodes.new("ShaderNodeGroup").node_tree = their_copy
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED", date="2026-03-04"))
    REPORT.check("persons_copy_of_a_sky_group_stays", their_copy.name in bpy.data.node_groups,
                 str(list(bpy.data.node_groups.keys())))
    odd = bpy.data.scenes.new("Odd")
    odd[sky_system.STATE] = "null"
    try:
        sky_system.settle_clips()
        settled = True
    except Exception as error:   # noqa: BLE001  The check reports it.
        settled = str(error)
    REPORT.check("odd_state_stops_no_settling", settled is True, str(settled))



def round_six_phase():
    """Review of bae34bd9e6a. Internal files: a state that held its datablocks by pointer and the camera's value on the
    scene is this build's (that one value left out), so Apply and Take Off give the person's World back; a preview mark
    on a scene whose state is an internal build's is dropped, never putting a sky over the World it shows. MUST-5: the
    person's copy given the original's name (the original renamed) stays. SHOULD-12: sky_clip imports first."""
    scene = sl.pole_scene()
    own_world(scene)
    sky_system.apply(scene, NIGHT)
    kept = sky_system.state(scene)
    kept["previous_clip_end"] = 100.0
    scene[sky_system.STATE] = json.dumps(kept)
    sky_system.apply(scene, DAY)
    sky_system.clear(scene)
    REPORT.check("pointer_internal_state_gives_the_world_back", scene.world.name == "Studio Grey" and nothing_made(),
                 "%s %s" % (scene.world, made()))
    scene = sl.pole_scene()
    own_world(scene)
    picked("Saved Pick")
    from angelo_agent import light_system
    light_system.adjust(scene, "Saved Pick", "USE")
    scene[sky_system.STATE] = json.dumps({"world": "Studio Grey", "haze": "Ground", "request": NIGHT})
    scene[sky_preview.MARK] = json.dumps({"applied": DAY, "today": "2026-06-21"})
    sky_preview.settle([scene])
    REPORT.check("internal_mark_dropped_over_a_pick", scene.world.name == "Saved Pick" and sky_preview.MARK not in scene
                 and not sky_system.facts(scene)["applied"], str(scene.world))
    scene = sl.pole_scene()
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED"))
    original = next(n.node_tree for n in scene.world.node_tree.nodes if n.type == "GROUP")
    name = original.name
    their_copy = original.copy()
    original.name = "Renamed Original"
    their_copy.name = name
    scene.world.node_tree.nodes.new("ShaderNodeGroup").node_tree = their_copy
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED", date="2026-03-04"))
    REPORT.check("copy_with_the_originals_name_stays", their_copy.name in bpy.data.node_groups,
                 str(list(bpy.data.node_groups.keys())))
    # As in a fresh process: neither module loaded, nor bound on the package (``from . import`` reuses a binding).
    package = sys.modules["angelo_agent"]
    names = ("sky_clip", "sky_system")
    saved = {name: sys.modules.pop("angelo_agent." + name) for name in names}
    bound = {name: package.__dict__.pop(name) for name in names if name in package.__dict__}
    try:
        import importlib
        fresh = importlib.import_module("angelo_agent.sky_clip")
        imported = hasattr(fresh, "settle_clips") and hasattr(sys.modules["angelo_agent.sky_system"], "apply")
    except Exception as error:   # noqa: BLE001  The check reports it.
        imported = "%s: %s" % (type(error).__name__, error)
    finally:
        sys.modules.update({"angelo_agent." + name: module for name, module in saved.items()})
        for name in names:
            package.__dict__.pop(name, None)
        package.__dict__.update(bound)
    REPORT.check("sky_clip_imports_first", imported is True, str(imported))



def _cloud_node(world, group):
    return next(n for n in world.node_tree.nodes if n.type == "GROUP" and n.node_tree == group)


def round_seven_phase():
    """Review of f7a2a5925de. MUST-5: the World records the groups it made by pointer, never by a mark a copy would
    carry. A Full Copy's new sky leaves the source's groups alone. The person swaps an edited copy in for the sky's
    cloud group and saves with the original's Fake User off: the record keeps the original in the file, and after
    reopening neither Apply nor Take Off removes the copy, while the sky uses its own unchanged original again."""
    scene = sl.pole_scene()
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED"))
    source_group = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    full = copy(scene, "FULL_COPY")
    sky_system.apply(full, dict(DAY, clouds="SCATTERED"))
    REPORT.check("full_copy_sky_leaves_the_source_groups", source_group.name in bpy.data.node_groups
                 and _cloud_node(scene.world, source_group) is not None, str(list(bpy.data.node_groups.keys())))
    scene = sl.pole_scene()
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED"))
    original = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    their_copy = original.copy()
    their_copy.nodes.new("NodeFrame").name = "Their Edit"
    _cloud_node(scene.world, original).node_tree = their_copy
    original.use_fake_user = False
    names = scene.name, their_copy.name, original.name
    reopen("sky-edges-swapped-group.blend")
    scene = bpy.data.scenes[names[0]]
    original = bpy.data.node_groups.get(names[2])
    kept = original is not None and scene.world.get(sky_nodes.GROUP_REFS["clouds"]) == original
    original_uid = original.session_uid if original is not None else None
    sky_system.apply(scene, dict(NIGHT, clouds="SCATTERED", date="2026-03-04"))
    their_copy = bpy.data.node_groups.get(names[1])
    after_apply = their_copy is not None and "Their Edit" in their_copy.nodes
    original_used = scene.world[sky_nodes.GROUP_REFS["clouds"]].session_uid == original_uid   # Used again.
    sky_system.clear(scene)
    after_take_off = names[1] in bpy.data.node_groups
    detail = "kept=%s apply=%s original_used=%s take_off=%s %s" % (
        kept, after_apply, original_used, after_take_off, list(bpy.data.node_groups.keys()))
    REPORT.check("swapped_in_copy_stays_after_reopen", kept and after_apply and original_used and after_take_off,
                 detail)



def _edited_copy(group):
    their = group.copy()
    their.nodes.new("NodeFrame").name = "Their Edit"
    return their


def _by_uid(session_uid):
    return next((group for group in bpy.data.node_groups if group.session_uid == session_uid), None)


def round_eight_phase():
    """Review of c2787902cfa. MUST-5: the sky removes a group it leaves unused only while the group is still what it
    built (its print), and keeps any other with a Fake User: Take Off right after reopening a swapped-in copy, then a
    save; Blender's Remap Users rewriting the record to the person's copy; the person's edit inside the sky's own
    group. One group named by both records (the night group remapped onto the clouds') finishes Apply and Take Off."""
    cloudy = dict(NIGHT, clouds="SCATTERED")
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    original = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    original.use_fake_user = False
    their = _edited_copy(original)
    _cloud_node(scene.world, original).node_tree = their
    names = scene.name, their.name
    reopen("sky-edges-swap-take-off.blend")
    scene = bpy.data.scenes[names[0]]
    original_uid = scene.world[sky_nodes.GROUP_REFS["clouds"]].session_uid
    sky_system.clear(scene)
    original_gone = _by_uid(original_uid) is None
    reopen("sky-edges-swap-saved.blend")
    their = bpy.data.node_groups.get(names[1])
    REPORT.check("take_off_after_reopen_keeps_the_copy_in_the_file",
                 original_gone and their is not None and "Their Edit" in their.nodes,
                 "original_gone=%s %s" % (original_gone, list(bpy.data.node_groups.keys())))
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    original = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    original.use_fake_user = False
    their = _edited_copy(original)
    their_uid = their.session_uid
    original.user_remap(their)   # Remap Users: Blender rewrites the World's record too.
    rewritten = scene.world.get(sky_nodes.GROUP_REFS["clouds"]) == their
    sky_system.apply(scene, dict(cloudy, date="2026-03-04"))
    their = next((g for g in bpy.data.node_groups if g.session_uid == their_uid), None)
    REPORT.check("remapped_copy_stays_through_apply", rewritten and their is not None and "Their Edit" in their.nodes
                 and their.use_fake_user, "rewritten=%s %s" % (rewritten, list(bpy.data.node_groups.keys())))
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    own = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    night_uid = scene.world[sky_nodes.GROUP_REFS["night"]].session_uid
    next(n for n in own.nodes if n.type == "TEX_NOISE").inputs["Detail"].default_value = 3.0
    own_uid = own.session_uid
    sky_system.apply(scene, dict(cloudy, date="2026-03-04"))
    edited = next((g for g in bpy.data.node_groups if g.session_uid == own_uid), None)
    rebuilt = scene.world[sky_nodes.GROUP_REFS["clouds"]].session_uid != own_uid   # A fresh one for the sky.
    night_again = scene.world[sky_nodes.GROUP_REFS["night"]].session_uid == night_uid   # Unchanged: used again.
    REPORT.check("persons_edit_of_the_sky_group_stays", edited is not None and edited.use_fake_user and rebuilt
                 and night_again, str(list(bpy.data.node_groups.keys())))
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    scene.world[sky_nodes.GROUP_REFS["night"]].user_remap(scene.world[sky_nodes.GROUP_REFS["clouds"]])
    try:
        sky_system.apply(scene, dict(cloudy, date="2026-03-04"))
        sky_system.clear(scene)
        finished = scene.world is None or sky_system.OWNER not in scene.world
    except Exception as error:   # noqa: BLE001  The check reports it.
        finished = "%s: %s" % (type(error).__name__, error)
    REPORT.check("one_group_in_both_records_finishes", finished is True, str(finished))



def round_nine_phase():
    """Review of aa1179b1679. MUST-5: a muted link inside the sky's group is an edit (never used again, kept); an
    edited group the person swapped out, held only by the record, is kept for the file; node names (Translate New
    Names makes them in the interface language) are no edit, so the sky's own group is still used again."""
    cloudy = dict(NIGHT, clouds="SCATTERED")
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    own = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    output = next(n for n in own.nodes if n.type == "GROUP_OUTPUT")
    next(link for link in own.links if link.to_node == output).is_muted = True
    own_uid = own.session_uid
    sky_system.apply(scene, dict(cloudy, date="2026-03-04"))
    muted = _by_uid(own_uid)
    REPORT.check("muted_link_is_an_edit", muted is not None and muted.use_fake_user
                 and scene.world[sky_nodes.GROUP_REFS["clouds"]].session_uid != own_uid, str(muted))
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    own = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    own.use_fake_user = False
    next(n for n in own.nodes if n.type == "TEX_NOISE").inputs["Detail"].default_value = 3.0
    other = bpy.data.node_groups.new("Their Clouds", "ShaderNodeTree")
    _cloud_node(scene.world, own).node_tree = other
    own_uid = own.session_uid
    sky_system.clear(scene)
    swapped_out = _by_uid(own_uid)
    REPORT.check("swapped_out_edit_kept_for_the_file", swapped_out is not None and swapped_out.use_fake_user,
                 str(list(bpy.data.node_groups.keys())))
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    own = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    for index, node in enumerate(own.nodes):
        node.name = "Nœud %d" % index   # As another interface language names new nodes.
    own_uid = own.session_uid
    sky_system.apply(scene, dict(cloudy, date="2026-03-04"))
    REPORT.check("node_names_are_no_edit", scene.world[sky_nodes.GROUP_REFS["clouds"]].session_uid == own_uid
                 and not _by_uid(own_uid).use_fake_user, str(list(bpy.data.node_groups.keys())))
    # Review of ae23e374ffb: a remapped copy whose node is renamed and whose Detail is keyed (6 at frame 1, 3 at 20),
    # taken off at frame 1 (where it holds the built value), is the person's.
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    original = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    original.use_fake_user = False
    their = original.copy()
    noise = next(n for n in their.nodes if n.type == "TEX_NOISE")
    noise.name = "Their Noise"
    for frame, detail in ((1, 6.0), (20, 3.0)):
        noise.inputs["Detail"].default_value = detail
        noise.inputs["Detail"].keyframe_insert("default_value", frame=frame)
    original.user_remap(their)
    scene.frame_set(1)
    their_uid = their.session_uid
    ready = scene.world[sky_nodes.GROUP_REFS["clouds"]] == their and noise.inputs["Detail"].default_value == 6.0
    sky_system.clear(scene)
    keyed = _by_uid(their_uid)
    REPORT.check("keyed_remapped_copy_stays", ready and keyed is not None and keyed.use_fake_user,
                 "ready=%s %s" % (ready, list(bpy.data.node_groups.keys())))
    # Review of 6f6289c471a: a remapped copy whose interface default (Cover) is changed is the person's.
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    original = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    original.use_fake_user = False
    their = original.copy()
    their.interface.items_tree["Cover"].default_value = 0.5
    original.user_remap(their)
    their_uid = their.session_uid
    remapped = scene.world[sky_nodes.GROUP_REFS["clouds"]] == their
    sky_system.clear(scene)
    kept = _by_uid(their_uid)
    REPORT.check("interface_edit_is_the_persons", remapped and kept is not None and kept.use_fake_user,
                 str(list(bpy.data.node_groups.keys())))
    # Review of 6603257e3b5: an edit below the old rounding (2**-22) is an edit too.
    scene = sl.pole_scene()
    sky_system.apply(scene, cloudy)
    original = scene.world[sky_nodes.GROUP_REFS["clouds"]]
    original.use_fake_user = False
    their = original.copy()
    their.interface.items_tree["Cover"].default_value = 2.0 ** -22
    original.user_remap(their)
    their_uid, remapped = their.session_uid, scene.world[sky_nodes.GROUP_REFS["clouds"]] == their
    sky_system.clear(scene)
    kept = _by_uid(their_uid)
    REPORT.check("tiny_interface_edit_is_the_persons", remapped and kept is not None and kept.use_fake_user,
                 str(list(bpy.data.node_groups.keys())))


def main():
    try:
        for phase in (linked_copy_cleanup_phase, picks_phase, own_scene_uses_phase, camera_phase, card_phase,
                      artist_group_phase, internal_keys_phase, round_four_ownership_phase,
                      round_five_phase, round_six_phase, round_seven_phase, round_eight_phase,
                      round_nine_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_SCENE_EDGES", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
