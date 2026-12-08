# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's star and keys in the running app (doc/angelo/sky_atmosphere.rst, "The star", "Keys").

Background, Cycles on the CPU at small sizes. The star: a red dwarf tints the sky red against the sun's at the same
sunlit brightness of a grey card; its disc, seen through a long lens, has the same total light as the sun's however
large it is drawn, and a stronger limb-darkening coefficient darkens its edge against its centre at equal flux. Keys:
a keyed day from morning to an overcast evening runs the sun over its true path between the keys, keys every other
value at the keys (cloud cover, haze, the star), drifts the deck by the wind's integral, is read back per key by
``facts``, survives a saved file, is put back by the card's restore, is replaced by a still sky and taken off with
nothing left; a linked scene copy that keys never changes the source's keyed sky. Writes sky-star-keys.json under
ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import datetime
import math
import traceback

import bpy
import numpy as np
from mathutils import Vector

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import sky_keyed, sky_nodes, sky_places, sky_preview, sky_spec, sky_star, sky_system  # noqa: E402
from angelo_agent.anim_channels import channelbag  # noqa: E402

REPORT = sl.Report("sky-star-keys.json")
TODAY = datetime.date(2026, 12, 1)
SUN = {"elevation": 32.0, "azimuth": 140.0}


def made():
    return {"worlds": sorted(w.name for w in bpy.data.worlds if sky_system.OWNER in w),
            "objects": sorted(o.name for o in bpy.data.objects if sky_system.OWNER in o)}


def look_at_sky(scene, direction, lens):
    """A camera at the origin looking along ``direction`` (scene axes) with ``lens`` mm on a 36 mm sensor."""
    cam = sl.camera(scene, (0.0, 0.0, 0.0), tuple(Vector(direction) * 10.0), lens=lens)
    cam.data.sensor_fit, cam.data.sensor_width = "HORIZONTAL", 36.0
    return cam


def star_phase():
    # A grey card lit by the sky, and the sky beside it: the sun's and a red dwarf's.
    results = {}
    for name in ("SUN", "RED_DWARF"):
        scene = sl.pole_scene(size=(64, 64), samples=32)
        sky_system.apply(scene, {"sun": SUN, "star": name})
        pixels = sl.render(scene, "star-card-%s" % name)
        results[name] = {"card": float(np.mean(sl.luminance(pixels[:8, :, :3]))),   # The sunlit ground in front.
                         "sky": pixels[-6:, :, :3].reshape(-1, 3).mean(axis=0).tolist(),
                         "temperature": sky_system.facts(scene)["star_temperature"]}
    sun, red = results["SUN"], results["RED_DWARF"]
    REPORT.fact("star_card_sky", results)
    REPORT.check("red_dwarf_tints_the_sky_red", red["sky"][0] / red["sky"][2] > 1.5 * sun["sky"][0] / sun["sky"][2],
                 str(results))
    REPORT.check("red_dwarf_lights_as_brightly", abs(red["card"] / sun["card"] - 1.0) < 0.15, str(results))
    REPORT.check("facts_read_the_star", sun["temperature"] == 5772.0 and red["temperature"] == 3200.0, str(results))
    # The disc through a long lens: its whole light, and its limb.
    direction = sky_spec.sun_direction(SUN["elevation"], SUN["azimuth"])
    discs = {}
    for label, request, lens in (("sun", {}, 1600.0), ("red", {"star": "RED_DWARF"}, 400.0),
                                 ("red_dark_limb", {"star": "RED_DWARF", "limb_darkening": 0.95}, 400.0),
                                 ("red_flat_limb", {"star": "RED_DWARF", "limb_darkening": 0.1}, 400.0)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.engine, scene.cycles.device, scene.cycles.samples = "CYCLES", "CPU", 16
        scene.cycles.use_denoising, scene.render.resolution_percentage = False, 100
        scene.render.resolution_x = scene.render.resolution_y = 96
        scene.view_settings.view_transform = "Standard"
        look_at_sky(scene, direction, lens)
        sky_system.apply(scene, dict(request, sun=SUN, clouds="CLEAR"))
        pixels = sl.luminance(sl.render(scene, "disc-%s" % label)[..., :3])
        background = float(np.median(pixels))
        disc = np.clip(pixels - background, 0.0, None)
        # Solid angle of one pixel: (sensor / lens / width)^2 radians squared.
        pixel = (36.0 / lens / 96.0) ** 2
        rows, cols = np.indices(disc.shape)
        weight = disc / max(disc.sum(), 1e-12)
        cy, cx = float((rows * weight).sum()), float((cols * weight).sum())
        star = sky_spec.resolve(dict(request, sun=SUN))["star"]
        half_px = math.radians(star["angle"]) / 2.0 / (36.0 / lens / 96.0)
        distance = np.hypot(rows - cy, cols - cx) / half_px
        centre = float(disc[distance < 0.25].mean())
        edge = float(disc[(distance > 0.75) & (distance < 0.88)].mean())
        discs[label] = {"flux": float(disc.sum() * pixel), "centre": centre, "edge": edge, "radius_px": half_px}
    REPORT.fact("discs", discs)
    REPORT.check("disc_light_is_the_same_at_any_size", abs(discs["red"]["flux"] / discs["sun"]["flux"] - 1.0) < 0.08,
                 str(discs))
    REPORT.check("limb_darkening_keeps_the_flux",
                 abs(discs["red_dark_limb"]["flux"] / discs["red_flat_limb"]["flux"] - 1.0) < 0.05, str(discs))
    dark, flat = (discs[k]["edge"] / discs[k]["centre"] for k in ("red_dark_limb", "red_flat_limb"))
    REPORT.check("stronger_limb_darkening_darkens_the_edge", dark < flat - 0.2, "%.3f vs %.3f" % (dark, flat))
    # The correction acts on the disc alone: with the disc's intensity at 0 the limb changes nothing in the sky.
    shots = {}
    for limb in (0.05, 0.95):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.engine, scene.cycles.device, scene.cycles.samples, scene.cycles.seed = "CYCLES", "CPU", 4, 1
        scene.render.resolution_x = scene.render.resolution_y = 48
        look_at_sky(scene, direction, 400.0)
        sky_system.apply(scene, {"sun": SUN, "star": "RED_DWARF", "limb_darkening": limb, "sun_intensity": 0.0})
        shots[limb] = sl.luminance(sl.render(scene, "nodisc-%s" % limb)[..., :3])
    worst = float(np.max(np.abs(shots[0.05] - shots[0.95])) / max(float(np.max(shots[0.05])), 1e-9))
    REPORT.check("limb_never_touches_the_sky_without_a_disc", worst < 1e-4, "relative difference %.2e" % worst)


KEYED = {"place": {"city": "Cape Town"}, "date": "2026-12-01", "keys": [
    {"frame": 1, "time": "07:00", "clouds": "CLEAR", "wind": 2.0},
    {"frame": 101, "time": "17:00", "look": "OVERCAST", "star": "ORANGE_DWARF", "wind": 12.0}]}


def curve_value(holder, path, frame, index=0):
    bag = channelbag(holder)
    curve = bag.fcurves.find(path, index=index) if bag is not None else None
    return None if curve is None else curve.evaluate(frame)


def keys_phase():
    scene = sl.pole_scene(size=(32, 32), samples=4)
    person = bpy.data.worlds.new("Person")
    scene.world = person
    receipt = sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    tree = world.node_tree
    REPORT.check("keyed_sky_is_on", sky_system.facts(scene)["applied"] and world != person, str(receipt))
    from angelo_agent import world_surface
    REPORT.check("world_surface_names_sky_and_suns_sky", world_surface.SKY_AND_SUN_SKY == sky_nodes.SKY_NODE
                 and world_surface.SKY_AND_SUN_OWNER == sky_system.OWNER
                 and world_surface.SKY_AND_SUN_WORLD == sky_system.WORLD_REF
                 and world_surface.shows(world, "CYCLES").get("sky", {}).get("sun_disc") is True,
                 str(world_surface.shows(world, "CYCLES").get("sky")))
    # The sun between the keys: on its true path at the interpolated instant.
    place = sky_places.find("Cape Town")
    start = datetime.datetime.fromisoformat(sky_spec.resolve(dict(place={"city": "Cape Town"}, date="2026-12-01",
                                                                  time="07:00"))["utc"])
    worst = 0.0
    for frame in (1, 23, 50, 77, 101):
        utc = start + datetime.timedelta(hours=10.0 * (frame - 1) / 100.0)
        want = sky_spec.sun_position(place["latitude"], place["longitude"], utc)["apparent_elevation"]
        got = math.degrees(curve_value(tree, 'nodes["%s"].sun_elevation' % sky_nodes.SKY_NODE, frame))
        worst = max(worst, abs(got - want))
    REPORT.check("keyed_sun_on_its_true_path", worst < 0.02, "worst %.4f degrees" % worst)
    cover = 'nodes["%s"].inputs[%d].default_value' % (sky_nodes.CLOUD_NODE, list(
        tree.nodes[sky_nodes.CLOUD_NODE].inputs).index(tree.nodes[sky_nodes.CLOUD_NODE].inputs["Cover"]))
    REPORT.check("cloud_cover_keyed", abs(curve_value(tree, cover, 1)) < 1e-6
                 and abs(curve_value(tree, cover, 101) - 1.0) < 1e-6 and abs(curve_value(tree, cover, 51) - 0.5) < 1e-3)
    temp = 'nodes["%s"].sun_temperature' % sky_nodes.SKY_NODE   # The Sky Texture's own star (native).
    limb = 'nodes["%s"].limb_darkening' % sky_nodes.SKY_NODE
    orange = sky_star.STARS["ORANGE_DWARF"][1]
    REPORT.check("star_keyed", abs(curve_value(tree, temp, 1) - 5772.0) < 0.5
                 and abs(curve_value(tree, temp, 101) - 4500.0) < 0.5)
    REPORT.check("limb_keyed", abs(curve_value(tree, limb, 1) - sky_star.SUN_LIMB) < 1e-5
                 and abs(curve_value(tree, limb, 101) - orange) < 1e-5,
                 "%s %s" % (curve_value(tree, limb, 1), curve_value(tree, limb, 101)))
    haze = sky_system.ref(scene, sky_system.HAZE_REF)
    density = haze is not None and haze.active_material.node_tree
    scatter = next(n for n in density.nodes if n.type == "VOLUME_SCATTER") if density else None
    want_density = sky_spec.extinction(5.0)
    at = 'nodes["%s"].inputs[%d].default_value' % (scatter.name, list(scatter.inputs).index(
        scatter.inputs["Density"])) if scatter else ""
    REPORT.check("haze_keyed", scatter is not None and abs(curve_value(density, at, 1)) < 1e-9
                 and abs(curve_value(density, at, 101) - want_density) < 1e-9, str(haze))
    # The haze facts' one contract (with light-sky's unlinked output): the object is named at every key, and its
    # visibility is None exactly where nothing renders (the clear key), a number where it does.
    # In every engine (light-sky's haze has EEVEE's own output and scatter), the frame's facts and each key's read the
    # scatter that engine renders. EEVEE's own is given twice the density at the hazy key (2.5 km), so a reader of the
    # wrong scatter, or of the playhead's value, fails; the keys are read with the playhead on a frame that is no key.
    haze_tree = haze.active_material.node_tree
    eevee = next(n for n in haze_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.target == "EEVEE")
    own = eevee.inputs["Volume"].links[0].from_node
    own_curve = channelbag(haze_tree).fcurves.find(own.inputs["Density"].path_from_id("default_value"))
    for point in own_curve.keyframe_points:
        if abs(point.co[0] - 101) < 0.5:
            point.co[1] *= 2.0
    own_curve.update()
    want = {"CYCLES": 5.0, "BLENDER_EEVEE": 2.5}
    read = {}
    for engine in want:
        scene.render.engine = engine
        for frame in (1, 101):
            scene.frame_set(frame)
            read[engine, "now", frame] = (sky_system.facts(scene)["haze"] or {}).get("visibility_km", "no object")
        scene.frame_set(50)
        keys = {k.get("frame"): k.get("haze_visibility_km", "no field")   # The clear key must say None itself.
                for k in sky_system.facts(scene).get("keys") or ()}
        read[engine, "key", 1], read[engine, "key", 101] = keys.get(1, "missing"), keys.get(101, "missing")
    scene.render.engine = "CYCLES"
    near = lambda value, km: isinstance(value, float) and abs(value - km) < 1e-3   # noqa: E731
    REPORT.check("haze_facts_clear_key_reads_no_visibility", all(
        read[e, kind, 1] is None and near(read[e, kind, 101], km)
        for e, km in want.items() for kind in ("now", "key")), str(read))
    calls, lookup = [], sky_system.haze_scatter   # Review L3: one haze lookup per facts call, never one per key.
    sky_system.haze_scatter = lambda s: calls.append(s) or lookup(s)
    try:
        keyed = sky_system.facts(scene)
    finally:
        sky_system.haze_scatter = lookup
    REPORT.check("haze_resolved_once_per_facts_call", len(calls) == 1 and len(keyed.get("keys") or ()) == 2,
                 "%d lookups for %d keys" % (len(calls), len(keyed.get("keys") or ())))
    offset = tree.nodes[sky_nodes.CLOUD_NODE].inputs["Offset"]
    # The drift is keyed in metre-frames (the wind's integral over frames) on the World and driven over the rate.
    path = '["%s"]' % sky_nodes.WIND_DRIFT_PROP
    drift = [curve_value(world, path, f) for f in (1, 2, 100, 101, 111)]
    REPORT.check("wind_drift_is_its_integral", None not in drift and abs(drift[0] - drift[1] - 2.0) < 0.2
                 and abs(drift[2] - drift[3] - 12.0) < 0.2 and abs((drift[3] - drift[4]) / 10 - 12.0) < 0.3
                 and not offset.is_linked, str(drift))
    facts = sky_system.facts(scene)
    REPORT.check("facts_read_each_key", [k["frame"] for k in facts.get("keys", ())] == [1, 101]
                 and all(abs(k["sun_elevation"] - r["elevation"] - sky_spec.refraction(r["elevation"])) < 0.02
                         for k, r in zip(facts["keys"], receipt["keys"])), str(facts.get("keys")))
    # Another key from the operator's path: added, the others kept.
    scene.frame_set(60)
    result = bpy.ops.angelo.sky("EXEC_DEFAULT", city="Cape Town", date="2026-12-01", moment="NOON", key=True)
    keys = sky_system.state(scene)["request"]["keys"]
    REPORT.check("operator_adds_a_key", result == {"FINISHED"} and [k["frame"] for k in keys] == [1, 60, 101],
                 str([k["frame"] for k in keys]))
    noon = sky_spec.resolve({"place": {"city": "Cape Town"}, "date": "2026-12-01", "moment": "NOON"})
    got = math.degrees(curve_value(tree if scene.world.node_tree == tree else scene.world.node_tree,
                                   'nodes["%s"].sun_elevation' % sky_nodes.SKY_NODE, 60))
    REPORT.check("added_key_holds_its_sun", abs(got - noon["apparent_elevation"]) < 0.01, "%.4f" % got)
    # Saved and reopened, then the card's restore and a still sky, then Take Off.
    path = str(sl.OUT / "sky-keys.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene = bpy.context.scene
    tree = scene.world.node_tree
    REPORT.check("keys_survive_a_saved_file", curve_value(tree, 'nodes["%s"].sun_elevation' % sky_nodes.SKY_NODE, 60)
                 is not None and len(sky_system.state(scene)["request"]["keys"]) == 3)
    REPORT.check("star_and_limb_keys_survive_a_saved_file",
                 abs(curve_value(tree, temp, 101) - 4500.0) < 0.5 and abs(curve_value(tree, limb, 101) - orange) < 1e-5
                 and abs(curve_value(tree, limb, 1) - sky_star.SUN_LIMB) < 1e-5,
                 "%s %s" % (curve_value(tree, temp, 101), curve_value(tree, limb, 101)))
    kept = sky_system.state(scene)["request"]
    sky_system.apply(scene, {"sun": SUN})
    REPORT.check("still_sky_drops_the_keys", "keys" not in sky_system.state(scene)["request"]
                 and channelbag(scene.world.node_tree) is None, str(sky_system.state(scene)["request"]))
    sky_preview.put_back(scene, kept)
    REPORT.check("put_back_restores_the_keys", len(sky_system.state(scene)["request"]["keys"]) == 3
                 and channelbag(scene.world.node_tree) is not None)
    # Lights' World power on a keyed sky (review of e1714b8b216): its daylight Strength is keyed, so a change there
    # would be reported and then overwritten by playback; it is refused and the value is left as it was. Held out: a
    # still sky's World power still changes.
    from angelo_agent import light_system
    strength = sky_nodes_strength(scene)
    before = strength.default_value
    try:
        light_system.adjust(scene, scene.world, "STOPS", 1.0)
        refused = None
    except light_system.LightError as error:
        refused = error.code
    REPORT.check("lights_refuse_a_keyed_world_power", refused == "UNSUPPORTED" and strength.default_value == before,
                 "%s %s %s" % (refused, before, strength.default_value))
    sky_system.apply(scene, {"sun": SUN})
    strength = sky_nodes_strength(scene)
    before = strength.default_value
    light_system.adjust(scene, scene.world, "STOPS", 1.0)
    REPORT.check("lights_change_a_still_skys_world_power", abs(strength.default_value - 2.0 * before) < 1e-6 * before,
                 "%s %s" % (before, strength.default_value))
    # A driver on that Strength by any path Blender keeps (named, or with a trailing dot) is refused the same way
    # (review of 1ec68e8969d): what the path resolves to is compared, never its text.
    tree = scene.world.node_tree
    node = next(n for n in tree.nodes if n.type == "BACKGROUND")
    for path in ('nodes["%s"].inputs["Strength"].default_value' % node.name,
                 'nodes["%s"].inputs["Strength"].default_value.' % node.name):
        curve = tree.driver_add(path)   # Both spellings are Blender's to keep (rna_path.cc): a refusal fails here.
        REPORT.check("driver_keeps_the_%s_path" % ("dot" if path.endswith(".") else "named"), curve.data_path == path,
                     curve.data_path)
        before = strength.default_value
        try:
            light_system.adjust(scene, scene.world, "STOPS", 1.0)
            refused = None
        except light_system.LightError as error:
            refused = error.code
        REPORT.check("lights_refuse_a_driven_world_power_%s" % ("dot" if path.endswith(".") else "named"),
                     refused == "UNSUPPORTED" and strength.default_value == before,
                     "%s %s %s" % (curve.data_path, refused, strength.default_value))
        tree.driver_remove(curve.data_path)
    sky_system.clear(scene)
    REPORT.check("take_off_leaves_nothing", scene.world is not None and scene.world.name == "Person"
                 and made() == {"worlds": [], "objects": []}, "%s %s" % (scene.world, made()))


def sky_nodes_strength(scene):
    """The Strength socket Lights' World power changes (light_system.adjust: the first Background node)."""
    return next(n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND").inputs["Strength"]


def world_animation_phase():
    """A person's own animation on the sky's World (its mist keyed, its colour driven) survives every Apply, keyed or
    still, and Take Off; only the channels a keyed sky keys there (sun_angle, the wind drift) are replaced (review r6
    of ff52fc73036: the World's whole animation was cleared)."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    scene.world = bpy.data.worlds.new("Person")
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    world.mist_settings.depth = 12.0
    world.mist_settings.keyframe_insert("depth", frame=1)
    world.mist_settings.depth = 40.0
    world.mist_settings.keyframe_insert("depth", frame=50)
    world.driver_add("color", 0).driver.expression = "0.25"

    def own(path):
        bag = channelbag(world)
        return [c for c in (bag.fcurves if bag is not None else ()) if c.data_path == path]
    sky_system.apply(scene, KEYED, today=TODAY)
    mist = own("mist_settings.depth")
    drivers = [d for d in (world.animation_data.drivers if world.animation_data else ()) if d.data_path == "color"]
    REPORT.check("keyed_apply_keeps_the_persons_world_keys", scene.world == world and len(mist) == 1
                 and len(mist[0].keyframe_points) == 2 and len(drivers) == 1 and len(own("sun_angle")) == 1,
                 "%s %s %s" % (len(mist), len(drivers), len(own("sun_angle"))))
    # Review r7: a duplicated World shares the Action (and slot); the first World's Apply never edits it.
    twin = world.copy()
    shared = twin.animation_data.action if twin.animation_data else None

    def twin_has(path):
        return any(c.data_path == path for layer in shared.layers for strip in layer.strips
                   for bag in [strip.channelbag(twin.animation_data.action_slot)] if bag for c in bag.fcurves)
    sky_system.apply(scene, {"sun": SUN})
    REPORT.check("a_shared_action_keeps_the_other_worlds_keys", shared is not None and twin_has("sun_angle")
                 and twin_has("mist_settings.depth") and world.animation_data.action != shared,
                 "%s %s" % (shared, world.animation_data.action))
    bpy.data.worlds.remove(twin)
    REPORT.check("still_apply_drops_only_its_own_world_keys", len(own("mist_settings.depth")) == 1
                 and not own("sun_angle") and sky_nodes.WIND_DRIFT_PROP not in world,
                 "%s %s" % (len(own("mist_settings.depth")), len(own("sun_angle"))))
    sky_system.clear(scene)
    REPORT.check("take_off_leaves_the_sky_worlds_animation_to_its_owner", made() == {"worlds": [], "objects": []}
                 or len(own("mist_settings.depth")) == 1, str(made()))


def linked_copy_phase():
    scene = sl.pole_scene(size=(32, 32), samples=4)
    existing = {group.session_uid for group in bpy.data.node_groups}   # The scene's own, before any sky.
    sky_system.apply(scene, KEYED, today=TODAY)
    source_world = scene.world
    before = (source_world.name, len(channelbag(source_world.node_tree).fcurves), sky_system.state(scene)["request"])
    with bpy.context.temp_override(scene=scene):
        bpy.ops.scene.new(type="LINK_COPY")
    other = next(s for s in bpy.data.scenes if s != scene)
    sky_system.apply(other, {"key": 40, "place": {"city": "Cape Town"}, "date": "2026-12-01", "moment": "NOON"},
                     today=TODAY)
    after = (source_world.name, len(channelbag(source_world.node_tree).fcurves), sky_system.state(scene)["request"])
    REPORT.check("copy_keys_its_own_sky", other.world != source_world and scene.world == source_world
                 and [k["frame"] for k in sky_system.state(other)["request"]["keys"]] == [1, 40, 101],
                 str(other.world))
    REPORT.check("copy_key_leaves_source", before == after, "%s vs %s" % (before[:2], after[:2]))
    groups = {n.name: n.node_tree for n in source_world.node_tree.nodes if n.type == "GROUP"}
    REPORT.check("copy_key_leaves_source_groups", all(tree is not None and len(tree.nodes) > 2 for tree in
                                                      groups.values()) and sky_nodes.CLOUD_NODE in groups, str(groups))
    sky_system.clear(other)
    sky_system.clear(scene)
    # Review of d451c637f9d (SHOULD): what both skies made is gone, told by identity (no group carries a mark now).
    REPORT.check("no_made_group_left", not [g.name for g in bpy.data.node_groups if g.session_uid not in existing],
                 str([g.name for g in bpy.data.node_groups]))


def wind_driver_phase():
    """A still sky's drift follows its own scene's frame rate, fps / fps_base (29.97 here), and drives from it."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    scene.render.fps, scene.render.fps_base = 30, 1.001
    sky_system.apply(scene, {"sun": SUN, "clouds": "FEW", "wind": 10.0})
    scene.frame_set(30)
    offset = scene.world.node_tree.nodes[sky_nodes.CLOUD_NODE].inputs["Offset"]
    driver = scene.world.node_tree.animation_data.drivers[0].driver
    REPORT.check("wind_drift_in_the_scenes_own_frame_rate", abs(offset.default_value[0] + 10.01) < 1e-3
                 and all(v.targets[0].id == scene for v in driver.variables) and driver.is_simple_expression,
                 "offset %.4f" % offset.default_value[0])


def keyed_wind_rate_phase():
    """Review of 9caa0ca7d14, MUST-2: a keyed sky's drift follows the scene's frame rate as it plays, as a still sky's
    does, so rebuilding it (the card's Cancel, a recovered preview) after the rate changed draws the same drift: baked
    at 24 fps, the rate changed to 48 (held out: 29.97 from 25), put back, the deck's offset is unchanged at every frame
    and in metres a second of the new rate."""
    for first, second in (((24, 1.0), (48, 1.0)), ((25, 1.0), (30, 1.001))):
        scene = sl.pole_scene(size=(32, 32), samples=4)
        scene.render.fps, scene.render.fps_base = first
        request = {"sun": SUN, "keys": [{"frame": 1, "clouds": "FEW", "wind": 12.0},
                                        {"frame": 25, "clouds": "FEW", "wind": 12.0}]}
        sky_system.apply(scene, request)
        scene.render.fps, scene.render.fps_base = second
        offset = scene.world.node_tree.nodes[sky_nodes.CLOUD_NODE].inputs["Offset"]

        def offsets():
            values = []
            for frame in (1, 13, 25, 40):
                scene.frame_set(frame)
                values.append(offset.default_value[0])
            return values
        before = offsets()
        sky_preview.put_back(scene, sky_system.state(scene)["request"])
        offset = scene.world.node_tree.nodes[sky_nodes.CLOUD_NODE].inputs["Offset"]
        after = offsets()
        rate = second[0] / second[1]
        driver = next(d.driver for d in scene.world.node_tree.animation_data.drivers
                      if d.data_path.endswith("default_value") and sky_nodes.CLOUD_NODE in d.data_path)
        # Review of 48dc622a515 (MUST-2): the driver reads the World, never the tree it drives (a dependency cycle
        # there leaves the value a frame behind): at each frame, the deck's offset is that frame's drift.
        reads_world = all(v.targets[0].id_type != "NODETREE" and v.targets[0].id != scene.world.node_tree
                          for v in driver.variables)
        current = []
        for frame in (5, 13, 21):
            scene.frame_set(frame)
            want = curve_value(scene.world, '["%s"]' % sky_nodes.WIND_DRIFT_PROP, frame) / rate
            current.append((round(offset.default_value[0], 5), round(want, 5)))
        REPORT.check("keyed_wind_at_its_own_frame_%g" % rate, reads_world
                     and all(abs(a - b) < 1e-4 for a, b in current), str(current))
        REPORT.check("keyed_wind_same_after_put_back_%g" % rate, all(abs(a - b) < 1e-4 for a, b in zip(before, after))
                     and abs((after[0] - after[2]) - 12.0 * 24 / rate) < 0.05 and driver.is_simple_expression,
                     "%s vs %s" % (before, after))
        sky_system.clear(scene)


def night_timeline_phase():
    """Review of 4706c1cfda6, MUST-6: a timeline from a directly stated day sun to a dated night builds the night layer
    and draws the night key's moon; the stated sun's frame draws no moon at a stale direction."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, {"keys": [{"frame": 1, "sun": {"elevation": 40.0, "azimuth": 200.0}},
                                      {"frame": 60, "place": {"city": "Reykjavik"}, "date": "2026-01-03",
                                       "time": "23:00"}]}, today=TODAY)
    tree = scene.world.node_tree
    night = tree.nodes.get(sky_nodes.NIGHT_NODE)
    moon = 'nodes["%s"].inputs[%d].default_value' % (sky_nodes.NIGHT_NODE, list(night.inputs).index(
        night.inputs["Moon"])) if night else ""
    REPORT.check("night_layer_from_the_whole_timeline", night is not None
                 and curve_value(tree, moon, 1) == 0.0 and curve_value(tree, moon, 60) > 0.0,
                 str(night and (curve_value(tree, moon, 1), curve_value(tree, moon, 60))))
    sky_system.clear(scene)


def refusal_phase():
    scene = sl.pole_scene(size=(32, 32), samples=4)
    for request in ({"keys": [{"frame": 1}], "animate": {"to": "NOON", "frames": [1, 2]}},
                    {"key": 3, "keys": []}, {"keys": [{"frame": 1, "star": "QUASAR"}]}):
        try:
            sky_system.apply(scene, request, today=TODAY)
            refused = False
        except sky_spec.SkyError:
            refused = True
        REPORT.check("refused_%s" % ("_".join(sorted(request))), refused and not sky_system.state(scene),
                     str(request))


def main():
    try:
        from angelo_agent import sky_ui   # The add-on is not enabled in a factory-startup background run.
        if not hasattr(bpy.types, "ANGELO_OT_sky"):
            sky_ui.register()
        for phase in (star_phase, keys_phase, world_animation_phase, linked_copy_phase, night_timeline_phase,
                      wind_driver_phase,
                      keyed_wind_rate_phase, refusal_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_STAR_KEYS", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
