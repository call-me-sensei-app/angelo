# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's wind and Make Editable in the running app (doc/angelo/scatter.rst, "Wind", "Make Editable").

Background, on two unrelated scenes: a rolling field (a height field, two layers, one of stones) and a hill that is
a moved, turned and squashed sphere with assets that are parented, delta-transformed, keyed, carry an object-linked
material and a modifier. On each:

* a layer of several assets places exactly one asset per point, drawn by the weights;
* the instances read from the system's geometry match the depsgraph's, matrix for matrix;
* wind: a wind object shows every instance while the system is hidden, with no keyframe anywhere; between frames
  swaying layers move and a still layer does not; every instance keeps its ground point; each lean is within 10% to
  100% of strength times sway, about a horizontal axis across the wind, toward it; the same seed gives the same pose
  and another seed another; a frame change updates the wind object but not the system; Cycles renders the motion
  and the same frame twice alike; strength 0 removes the wind object and its group; refusals;
* Make Editable: one object per instance as the system renders (render culling kept, Proxy and Viewport Display set
  aside and restored), in one collection per layer, each in its instance's place, sharing its asset's mesh, keeping
  its object material and modifiers, recording system, layer, asset, seed and index; the system and its wind hidden
  with their modifiers off; one object moved or deleted leaves the rest and the asset; refusals (twice, over the cap,
  not a system, wind on an editable system), with nothing made.

The operators run from their properties alone (the agent's path). Undo is proven in the GUI suite. Writes
scatter-wind.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import scatter_realize, scatter_spec, scatter_system, scatter_ui, scatter_wind  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-wind"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
EPS = 1e-4


def write_report():
    (OUT / "scatter-wind.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def add(kind, name, **props):
    getattr(bpy.ops.mesh, "primitive_%s_add" % kind)(**props)
    obj = bpy.context.active_object
    obj.name = name
    return obj


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    return mat


def field():
    """A rolling 30 m height field; grass and flowers (one layer, weights 3:1) and stones that never sway."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ground = add("grid", "Field", x_subdivisions=60, y_subdivisions=60, size=30.0)
    for vertex in ground.data.vertices:
        vertex.co.z = 1.5 * math.sin(vertex.co.x / 4.0) * math.cos(vertex.co.y / 5.0)
    grass = add("cone", "Blade", radius1=0.12, depth=0.8, location=(0, 0, -40))
    grass.data.materials.append(material("Blade green", (0.2, 0.6, 0.2, 1)))
    flower = add("ico_sphere", "Bloom", radius=0.15, location=(3, 0, -40))
    flower.modifiers.new("Smooth", "SUBSURF").levels = 1
    flower.data.materials.append(None)
    flower.material_slots[0].link = "OBJECT"
    flower.material_slots[0].material = material("Bloom pink", (0.9, 0.3, 0.6, 1))
    stone = add("cube", "Pebble", size=0.3, location=(6, 0, -40))
    layers = [{"name": "Meadow", "assets": [{"object_name": "Blade", "weight": 3}, {"object_name": "Bloom"}],
               "density": 1.2, "seed": 5, "transform": {"scale": [0.8, 1.2], "align": 0.5, "tilt": 6}},
              {"name": "Pebbles", "assets": [{"object_name": "Pebble"}], "density": 0.12, "seed": 9, "wind": 0.0}]
    return ground, layers, {"Blade": 3, "Bloom": 1}


def hill():
    """A moved, turned, squashed sphere; three assets (weights 1:1:2) that are parented, delta-moved and keyed."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ground = add("uv_sphere", "Hill", segments=48, ring_count=24, radius=1.0, location=(5.0, -3.0, 1.0))
    ground.scale = (20.0, 15.0, 3.0)   # Room for more than 150 points at the spacing its leaning reeds need.
    ground.rotation_euler = (0.0, 0.0, math.radians(20))
    holder = bpy.data.objects.new("Holder", None)
    bpy.context.scene.collection.objects.link(holder)
    holder.location = (0, 0, -60)
    reed = add("cylinder", "Reed", radius=0.05, depth=1.2, location=(0, 0, -60))
    reed.parent = holder
    reed.delta_location = (0.0, 0.0, 0.3)
    reed.rotation_mode = "QUATERNION"
    bush = add("ico_sphere", "Bush", radius=0.3, location=(2, 0, -60))
    follow = bush.constraints.new("COPY_LOCATION")    # Moves the asset, never its instances: copies drop it.
    follow.target = holder
    solidify = bush.modifiers.new("Solidify", "SOLIDIFY")
    driver = solidify.driver_add("thickness").driver   # Shapes the geometry: copies keep it.
    driver.type, driver.expression = "SCRIPTED", "0.05"
    bush.keyframe_insert("location", frame=1)        # One action keying a transform and a modifier setting.
    solidify.offset = -1.0
    bush.keyframe_insert('modifiers["Solidify"].offset', frame=1)
    solidify.offset = 1.0
    bush.keyframe_insert('modifiers["Solidify"].offset', frame=30)
    shell = add("cube", "Shell", size=0.2, location=(4, 0, -60))
    shell.keyframe_insert("location", frame=1)
    shell.location.z = -55
    shell.keyframe_insert("location", frame=20)
    layers = [{"name": "Shore", "assets": [{"object_name": "Reed"}, {"object_name": "Bush"},
                                            {"object_name": "Shell", "weight": 2}],
               # Aligned to slopes up to 65 degrees, so spaced by how far its reeds lean (scatter_spec.lean); the
               # spacing, not the density, bounds the count, so the hill is large enough for more than 150 points.
               "density": 3.0, "seed": 2, "rules": {"slope": {"min": 0, "max": 60, "soft": 5}},
               "transform": {"scale": [0.9, 1.1], "align": 1.0}}]
    return ground, layers, {"Reed": 1, "Bush": 1, "Shell": 2}


def camera(location, rotation):
    cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    bpy.context.scene.collection.objects.link(cam)
    cam.location, cam.rotation_euler = location, rotation
    bpy.context.scene.camera = cam
    return cam


def depsgraph_instances(parent):
    dg = bpy.context.evaluated_depsgraph_get()
    return [(inst.instance_object.original.name, np.array(inst.matrix_world))
            for inst in dg.object_instances if inst.is_instance and inst.parent and inst.parent.original == parent]


def match(a, b):
    """The largest difference between two lists of (name, matrix), each matched to its nearest same-named other."""
    if len(a) != len(b):
        return math.inf
    worst = 0.0
    for name in {item[0] for item in a}:
        left = np.array([m.ravel() for n, m in a if n == name])
        right = np.array([m.ravel() for n, m in b if n == name])
        if len(left) != len(right):
            return math.inf
        worst = max(worst, float(np.abs(left[:, None, :] - right[None, :, :]).max(axis=2).min(axis=1).max()))
    return worst


def call(operator, **properties):
    """An operator from its properties alone (the agent's path); a refusal is its CANCELLED (EXEC raises it)."""
    try:
        return operator("EXEC_DEFAULT", **properties)
    except RuntimeError:
        return {"CANCELLED"}


def make(ground, layers, seed=0):
    bpy.context.view_layer.objects.active = ground
    receipt = scatter_ui.apply(bpy.context, ground, scatter_spec.check_layers(layers), seed=seed)
    return bpy.data.objects[receipt["object"]], receipt


def weights(tag, system, wanted):
    placed = depsgraph_instances(system)
    points = scatter_system.facts(system, bpy.context.evaluated_depsgraph_get())["instances"]
    counts = {name: sum(1 for n, _m in placed if n == name) for name in wanted}
    total = sum(wanted.values())
    shares = {name: counts[name] / max(1, sum(counts.values())) for name in wanted}
    near = all(abs(shares[name] - wanted[name] / total) < 0.08 for name in wanted)
    check(tag + "_one_asset_per_point", len(placed) == points, "%d instances for %d points" % (len(placed), points))
    check(tag + "_weights", sum(counts.values()) > 150 and near, "counts %s for weights %s" % (counts, wanted))


def lean(system_items, wind_items, direction):
    """Per instance: (angle, axis) of the wind's rotation, matched by ground point."""
    out = []
    by_point = {tuple(np.round(m[:3, 3], 4)): (n, m) for n, m in system_items}
    d = np.array([math.cos(direction), math.sin(direction), 0.0])
    worst = {"axis": 0.0, "toward": 1.0}
    for name, moved in wind_items:
        key = tuple(np.round(moved[:3, 3], 4))
        if key not in by_point:
            return None
        _n, rest = by_point[key]
        delta = moved[:3, :3] @ np.linalg.inv(rest[:3, :3])
        angle = math.acos(max(-1.0, min(1.0, (np.trace(delta) - 1.0) / 2.0)))
        out.append((name, angle))
        top = delta @ np.array([0.0, 0.0, 1.0])
        if angle > 1e-3:
            axis = np.array([delta[2, 1] - delta[1, 2], delta[0, 2] - delta[2, 0], delta[1, 0] - delta[0, 1]])
            axis /= np.linalg.norm(axis)
            worst["axis"] = max(worst["axis"], abs(axis[2]), abs(float(axis @ d)))
            worst["toward"] = min(worst["toward"], float(top @ d))
    return out, worst


def wind_checks(tag, system, layers, frames=(3, 17)):
    sc = bpy.context.scene
    actions = len(bpy.data.actions)
    sc.frame_set(frames[0])
    rest = depsgraph_instances(system)
    receipt = scatter_wind.apply(bpy.context, system, strength=12.0, direction=30.0, frequency=0.5, seed=7)
    wind = bpy.data.objects[receipt["wind"]]
    check(tag + "_wind_object", wind is not None and scatter_wind.wind_of(system) == wind
          and scatter_wind.system_of(wind) == system, receipt["wind"])
    check(tag + "_system_hidden_but_read", system.hide_viewport and system.hide_render and not wind.hide_render,
          "viewport %s render %s" % (system.hide_viewport, system.hide_render))
    first = depsgraph_instances(wind)
    check(tag + "_every_instance_shown", len(first) == len(rest) and len(rest) > 0,
          "%d of %d" % (len(first), len(rest)))
    check(tag + "_keyframe_free", wind.animation_data is None and system.animation_data is None
          and len(bpy.data.actions) == actions, "actions %d -> %d" % (actions, len(bpy.data.actions)))
    still = {layer["name"] for layer in layers if layer.get("wind", 1.0) == 0.0}
    sway_of = {asset["object_name"]: layer.get("wind", 1.0) for layer in layers for asset in layer["assets"]}
    measured = lean(rest, first, math.radians(30.0))
    if measured is None:
        check(tag + "_ground_points_kept", False, "an instance left its ground point")
        return wind
    angles, worst = measured
    check(tag + "_ground_points_kept", True, "every wind instance sits on a system instance's point")
    over = max((a - math.radians(12.0) * sway_of[n] for n, a in angles), default=0.0)
    under = max((0.1 * math.radians(12.0) * sway_of[n] - a for n, a in angles), default=0.0)
    check(tag + "_lean_within_strength", over <= EPS and under <= EPS,
          "over by %.2g rad, under by %.2g rad" % (over, under))
    check(tag + "_lean_across_and_toward_the_wind", worst["axis"] < 1e-3 and worst["toward"] >= -1e-6,
          "axis off horizontal/across by %.2g, least top along the wind %.3g" % (worst["axis"], worst["toward"]))
    sc.frame_set(frames[1])
    second = depsgraph_instances(wind)
    change = {}
    for (name, a), (_n, b) in zip(sorted(first, key=lambda x: tuple(x[1][:3, 3])),
                                  sorted(second, key=lambda x: tuple(x[1][:3, 3]))):
        change[name] = max(change.get(name, 0.0), float(np.abs(a - b).max()))
    moving = [name for name in change if sway_of[name] > 0.0]
    check(tag + "_sways_between_frames", all(change[name] > 1e-3 for name in moving) and moving,
          "largest change per asset %s" % {k: round(v, 4) for k, v in change.items()})
    check(tag + "_still_layer_still", all(change.get(asset["object_name"], 0.0) < 1e-6 for layer in layers
                                          if layer["name"] in still for asset in layer["assets"]),
          "still layers: %s" % sorted(still))
    # Wind never makes the placement run per frame: only the wind group reads the time (Blender evaluates a Geometry
    # Nodes modifier again on a frame change only when something it reads changes with time; a keyed asset, as on
    # the hill, does that with or without wind). Frame and placement times are reported, not asserted.
    timed = {"GeometryNodeInputSceneTime", "GeometryNodeSimulationInput", "GeometryNodeSimulationOutput"}
    system_group = scatter_system.modifier(system).node_group
    wind_group = scatter_wind.modifier(wind).node_group
    check(tag + "_frame_change_skips_placement",
          not any(node.bl_idname in timed for node in system_group.nodes)
          and any(node.bl_idname == "GeometryNodeInputSceneTime" for node in wind_group.nodes),
          "time read only by %s" % wind_group.name)
    frame_ms, place_ms = [], []
    for frame in range(frames[1] + 1, frames[1] + 25):
        start = time.perf_counter()
        sc.frame_set(frame)
        frame_ms.append(time.perf_counter() - start)
        start = time.perf_counter()
        system.update_tag()
        bpy.context.view_layer.update()
        place_ms.append(time.perf_counter() - start)
    REPORT["facts"][tag + "_frame_ms_median_with_wind"] = round(sorted(frame_ms)[12] * 1e3, 3)
    REPORT["facts"][tag + "_placement_ms_median"] = round(sorted(place_ms)[12] * 1e3, 3)
    REPORT["facts"][tag + "_instances"] = len(rest)
    # Seeded: the same seed gives the same pose; another seed another.
    sc.frame_set(frames[1])
    again = depsgraph_instances(wind)
    scatter_wind.apply(bpy.context, system, seed=8)
    other = depsgraph_instances(wind)
    scatter_wind.apply(bpy.context, system, seed=7)
    back = depsgraph_instances(wind)
    check(tag + "_seeded", match(second, again) < 1e-6 and match(second, back) < 1e-6 and match(second, other) > 1e-4,
          "same %.2g, back %.2g, other seed %.2g" % (match(second, again), match(second, back), match(second, other)))
    return wind


def engine(*names):
    """The first of ``names`` this build renders with, tried on the scene itself (the RNA enum read without a scene
    lists only EEVEE), or None (a development build may have no Cycles)."""
    render = bpy.context.scene.render
    keep = render.engine
    try:
        for name in names:
            try:
                render.engine = name
                return name
            except TypeError:
                continue
        return None
    finally:
        render.engine = keep


def render_checks(tag, wind):
    sc = bpy.context.scene
    if engine("CYCLES") is None:
        REPORT.setdefault("skipped", {})[tag + "_render_moves_and_repeats"] = "this build has no Cycles"
        return
    sc.render.engine = "CYCLES"
    sc.cycles.samples, sc.cycles.device = 1, "CPU"
    sc.render.resolution_x, sc.render.resolution_y, sc.render.film_transparent = 320, 180, True
    pictures = []
    for index, frame in enumerate((5, 21, 5)):
        sc.frame_set(frame)
        sc.render.filepath = str(OUT / ("%s-wind-%d-%02d.png" % (tag, index, frame)))
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(sc.render.filepath, check_existing=False)
        pictures.append(np.array(image.pixels[:]).reshape(-1, 4))
        bpy.data.images.remove(image)
    moved = int((np.abs(pictures[0] - pictures[1]).max(axis=1) > 0.02).sum())
    same = float(np.abs(pictures[0] - pictures[2]).max())
    check(tag + "_render_moves_and_repeats", moved >= 10 and same < 1e-6,
          "%d pixels changed between frames; the same frame twice differs by %.2g" % (moved, same))


def wind_lifecycle(tag, system):
    group = scatter_wind.modifier(scatter_wind.wind_of(system)).node_group.name
    result = call(bpy.ops.angelo.scatter_wind, system=system.name, strength=0.0)
    check(tag + "_strength_zero_removes", result == {"FINISHED"} and scatter_wind.wind_of(system) is None
          and group not in bpy.data.node_groups and not system.hide_viewport and not system.hide_render, group)
    result = call(bpy.ops.angelo.scatter_wind, system=system.name, strength=5.0, direction=-90.0,
                  sway=json.dumps({scatter_system._layers(system)[0]["name"]: 0.25}))
    wind = scatter_wind.wind_of(system)
    settings = scatter_wind.settings(wind) if wind else {}
    first = scatter_system._layers(system)[0]["name"]
    check(tag + "_operator_sets_wind", result == {"FINISHED"} and abs(settings.get("strength", 0) - 5.0) < 1e-4
          and abs(settings.get("direction", 0) + 90.0) < 1e-4
          and abs(scatter_wind.sway_of(system, wind)[first] - 0.25) < 1e-6, str(settings))
    # Values a call leaves out keep the current wind's.
    result = call(bpy.ops.angelo.scatter_wind, system=system.name, direction=135.0)
    after = scatter_wind.settings(wind)
    check(tag + "_unset_values_kept", result == {"FINISHED"} and abs(after["direction"] - 135.0) < 1e-4
          and abs(after["strength"] - 5.0) < 1e-4 and abs(after["frequency"] - settings["frequency"]) < 1e-6,
          str(after))
    refused = []
    for values in ({"strength": 50.0}, {"direction": float("nan")}, {"sway": {"No such layer": 1.0}},
                   {"frequency": -1.0}, {"seed": -3}):
        try:
            scatter_wind.apply(bpy.context, system, **values)
            refused.append(False)
        except scatter_spec.ScatterError:
            refused.append(True)
    check(tag + "_wind_refusals", all(refused) and abs(scatter_wind.settings(wind)["strength"] - 5.0) < 1e-4,
          str(refused))
    # Ownership: a duplicated wind object never takes over, a cleared System input is mended, Off removes the
    # system's own wind and gives it back the visibility it had before (here hidden in renders by the person).
    twin = wind.copy()
    bpy.context.scene.collection.objects.link(twin)
    scatter_wind.set_input(wind, "System", None)
    found = scatter_wind.wind_of(system)
    scatter_wind.apply(bpy.context, system, strength=6.0)
    mended = scatter_wind.get_input(wind, "System") == system
    try:   # A copy of the wind still sways the scatter: Off says so and changes nothing.
        scatter_wind.apply(bpy.context, system, strength=0.0)
        twin_refused = False
    except scatter_spec.ScatterError:
        twin_refused = scatter_wind.wind_of(system) == wind and system.hide_viewport
    twin_ok = scatter_wind.system_of(twin) == system
    bpy.data.objects.remove(twin)
    scatter_wind.apply(bpy.context, system, strength=0.0)
    gone = scatter_wind.wind_of(system) is None and not system.hide_viewport
    system.hide_render = True   # The person's own setting, which wind keeps and Off gives back...
    scatter_wind.apply(bpy.context, system, strength=6.0)
    bpy.data.objects.remove(scatter_wind.wind_of(system))   # ...even when they deleted the wind object by hand.
    scatter_wind.apply(bpy.context, system, strength=0.0)
    kept = system.hide_render and not system.hide_viewport
    scatter_wind.apply(bpy.context, system, strength=0.0)   # No wind: nothing to give back, nothing changes.
    check(tag + "_wind_ownership", found is not None and mended and twin_refused and twin_ok and gone and kept
          and system.hide_render, "found %s mended %s twin refused %s gone %s kept %s"
          % (bool(found), mended, twin_refused, gone, kept))
    system.hide_render = False
    # Layers renamed in the system's own record keep their sway (bound by index); a changed count refuses first.
    scatter_wind.apply(bpy.context, system, strength=5.0, sway={first: 0.25})
    wind = scatter_wind.wind_of(system)
    record = system[scatter_system.LAYERS_PROPERTY]
    renamed = json.loads(record)
    renamed[0]["name"] = "Renamed layer"
    system[scatter_system.LAYERS_PROPERTY] = json.dumps(renamed)
    receipt = scatter_wind.apply(bpy.context, system, strength=6.0)
    grown = json.loads(record) + [dict(json.loads(record)[0], name="Extra layer")]
    system[scatter_system.LAYERS_PROPERTY] = json.dumps(grown)
    try:
        scatter_wind.apply(bpy.context, system, strength=9.0)
        changed_refused = False
    except scatter_spec.ScatterError:
        changed_refused = True
    unchanged = abs(scatter_wind.settings(wind)["strength"] - 6.0) < 1e-4
    system[scatter_system.LAYERS_PROPERTY] = record
    check(tag + "_layers_bound_by_index", abs(receipt["sway"].get("Renamed layer", -1) - 0.25) < 1e-6
          and changed_refused and unchanged, "renamed %s, refused %s, unchanged %s" % (receipt["sway"],
                                                                                       changed_refused, unchanged))
    # The largest seeds are exact integers: two neighbours give two poses (float maths merged them above 2^24).
    scatter_wind.apply(bpy.context, system, seed=2 ** 31 - 1)
    top = depsgraph_instances(wind)
    scatter_wind.apply(bpy.context, system, seed=2 ** 31 - 2)
    below = depsgraph_instances(wind)
    scatter_wind.apply(bpy.context, system, seed=7)
    check(tag + "_largest_seeds_differ", match(top, below) > 1e-4, "%.3g" % match(top, below))


class RenderProbe(bpy.types.RenderEngine):
    """A render engine for this suite only: reads the scatter's instances (assets and matrices) from the depsgraph a
    render evaluates, an independent read of the render set Make Editable plans from the viewport."""
    bl_idname = "ANGELO_TEST_SCATTER_PROBE"
    bl_label = "Scatter Probe"
    target, found = None, None

    def render(self, depsgraph):
        system = bpy.data.objects[RenderProbe.target]
        RenderProbe.found = scatter_realize.instances(system, system.evaluated_get(depsgraph).evaluated_geometry())
        render = depsgraph.scene.render
        scale = render.resolution_percentage / 100.0
        result = self.begin_result(0, 0, max(1, int(render.resolution_x * scale)),
                                   max(1, int(render.resolution_y * scale)))
        self.end_result(result)


def render_set(system):
    sc = bpy.context.scene
    keep = sc.render.engine, sc.render.resolution_percentage
    RenderProbe.target, RenderProbe.found = system.name, None
    sc.render.engine, sc.render.resolution_percentage = RenderProbe.bl_idname, 1
    try:
        bpy.ops.render.render()
    finally:
        sc.render.engine, sc.render.resolution_percentage = keep
    return RenderProbe.found


def listed(found, world=None):
    """``scatter_realize.instances``'s reading as (asset name, matrix) pairs, in world space when ``world`` is given."""
    world = np.eye(4) if world is None else np.array(world)
    return [(obj.name, world @ matrix) for obj, matrix in zip(found["objects"], found["matrices"])]


def realize_checks(tag, system, ground, assets, camera_obj):
    sc = bpy.context.scene
    before = set(bpy.data.objects)
    # Render culling is kept; Proxy and Viewport Display are set aside and restored.
    scatter_system.set_culling(system, sc, camera_obj, False, True, 0.0)
    scatter_system.set_inputs(system, {"Proxy": True, "Viewport Display": 0.3})
    planned = scatter_realize.plan(bpy.context, system)
    expected = listed(planned, system.matrix_world)
    counted = scatter_realize.count(bpy.context, system)[0]
    wind = scatter_wind.wind_of(system)
    hidden = system.hide_viewport, system.hide_render
    scatter_wind.apply(bpy.context, system, strength=0.0)   # Shown, so the render probe reads it as it renders.
    probed = listed(render_set(system), system.matrix_world)
    scatter_wind.apply(bpy.context, system, strength=6.0)
    scatter_system.set_inputs(system, {"Cull Render": False})
    everything = scatter_realize.count(bpy.context, system)[0]
    scatter_system.set_inputs(system, {"Cull Render": True})
    restored = (scatter_system.get_input(system, "Proxy"),
                round(scatter_system.get_input(system, "Viewport Display"), 4))
    # Culling drops instances only where renders cull (layers whose assets are mode-invariant); layers whose assets
    # have modifiers render every instance, and so are made whole.
    from angelo_agent import scatter_nodes
    flags = scatter_system.modifier(system).node_group.get(scatter_nodes.RENDER_OPEN_PROPERTY) or []
    some_culled = counted < everything if not all(flags) else counted == everything
    check(tag + "_render_set", 0 < len(expected) == counted <= everything and some_culled
          and match(expected, probed) < 1e-5
          and restored == (True, 0.3) and hidden == (True, True) and wind is not None,
          "planned %d, counted %d, a render's depsgraph %d (worst %.3g), %d unculled, layers kept whole %s; inputs "
          "after %s" % (len(expected), counted, len(probed), match(expected, probed), everything, list(flags),
                        restored))
    before = set(bpy.data.objects)
    # Refusals first: over the cap and not a system, with nothing made.
    ask = scatter_spec.ASK_ABOVE   # A large conversion asks first, with its estimate, and makes nothing.
    scatter_spec.ASK_ABOVE = 3
    try:
        over = call(bpy.ops.angelo.scatter_realize, system=system.name)
    finally:
        scatter_spec.ASK_ABOVE = ask
    not_system = call(bpy.ops.angelo.scatter_realize, system=ground.name)
    check(tag + "_refusals_make_nothing", over == {"CANCELLED"} and not_system == {"CANCELLED"}
          and set(bpy.data.objects) == before and not system.get(scatter_system.REALIZED), "%s %s" % (over, not_system))
    collections, actions = set(bpy.data.collections), set(bpy.data.actions)
    start = time.perf_counter()
    result = call(bpy.ops.angelo.scatter_realize, system=system.name)
    REPORT["facts"][tag + "_realize_ms"] = round((time.perf_counter() - start) * 1e3, 1)
    bpy.context.view_layer.update()
    made = [obj for obj in set(bpy.data.objects) - before]
    check(tag + "_one_object_per_instance", result == {"FINISHED"} and len(made) == len(expected),
          "%d objects for %d instances" % (len(made), len(expected)))
    placed = [(obj[scatter_realize.SOURCE["asset"]].name, np.array(obj.matrix_world)) for obj in made]
    check(tag + "_objects_in_instance_places", match(placed, expected) < 1e-5, "worst %.3g" % match(placed, expected))
    shared = all(obj.data == obj[scatter_realize.SOURCE["asset"]].data for obj in made)
    kept = all([(slot.link, slot.material) for slot in obj.material_slots] == [
        (slot.link, slot.material) for slot in obj[scatter_realize.SOURCE["asset"]].material_slots]
        and [m.type for m in obj.modifiers] == [m.type for m in obj[scatter_realize.SOURCE["asset"]].modifiers]
        for obj in made)
    moves = [obj.name for obj in made if obj.constraints or obj.parent is not None or obj.animation_data and (
        any(d.data_path in ("location", "rotation_euler", "scale") for d in obj.animation_data.drivers)
        or (obj.animation_data.action is not None and scatter_realize.checks.moves(obj.animation_data.action)))]
    check(tag + "_linked_duplicates", shared and kept and not moves and all(not obj.hide_viewport for obj in made),
          "shared %s, materials+modifiers %s, still moving %s" % (shared, kept, moves[:3]))
    driven = [obj for obj in made if obj.modifiers.get("Solidify") is not None]
    if driven:   # The hill's bush: its driver and its non-transform keys stay; its transform keys do not.
        sample = driven[0]
        curves = [c.data_path for c in scatter_realize.checks.action_curves(sample.animation_data.action)]
        check(tag + "_geometry_keys_and_drivers_kept",
              any(d.data_path == 'modifiers["Solidify"].thickness' for d in sample.animation_data.drivers)
              and curves == ['modifiers["Solidify"].offset'] and set(bpy.data.actions) - actions,
              "drivers %s, curves %s" % ([d.data_path for d in sample.animation_data.drivers], curves))
    layers = scatter_system._layers(system)
    parent = scatter_realize.realized_collection(system)
    per_layer = {child.name: len(child.objects) for child in parent.children} if parent else {}
    recorded = all(obj[scatter_realize.SOURCE["system"]] == system and obj[scatter_realize.SOURCE["layer"]] in
                   {layer["name"] for layer in layers} and obj[scatter_realize.SOURCE["seed"]] ==
                   scatter_system.get_input(system, "Seed") and isinstance(obj[scatter_realize.SOURCE["index"]], int)
                   for obj in made)
    check(tag + "_collections_and_sources", parent is not None and sum(per_layer.values()) == len(made)
          and recorded and all(len(child.objects) for child in parent.children), str(per_layer))
    wind = scatter_wind.wind_of(system)
    off = [obj for obj in (system, wind) if obj is not None]
    check(tag + "_system_hidden_and_off", len(off) == 2 and all(obj.hide_viewport and obj.hide_render and not any(
        m.show_viewport or m.show_render for m in obj.modifiers) for obj in off), [obj.name for obj in off])
    # One object moved and one deleted leave the others and the asset as they were.
    keep = {obj.name: np.array(obj.matrix_world) for obj in made[2:]}
    asset = made[1][scatter_realize.SOURCE["asset"]]
    users = asset.data.users
    made[0].location.x += 2.0
    bpy.data.objects.remove(made[1])
    bpy.context.view_layer.update()
    untouched = all(np.allclose(np.array(bpy.data.objects[name].matrix_world), matrix) for name, matrix in keep.items())
    check(tag + "_edit_one_by_one", untouched and asset.data.users == users - 1 and asset.name in bpy.data.objects,
          "others unchanged %s, mesh users %d -> %d" % (untouched, users, asset.data.users))
    again = call(bpy.ops.angelo.scatter_realize, system=system.name)
    try:
        scatter_wind.apply(bpy.context, system, strength=4.0)
        wind_refused = False
    except scatter_spec.ScatterError:
        wind_refused = True
    check(tag + "_editable_refusals", again == {"CANCELLED"} and wind_refused, str(again))
    # Bring Back Scatter: the objects that came from it go, with what Make Editable made; the system and its wind
    # get back their switches.
    # What the person made stays: a duplicate of one of the objects and a collection of their own inside ours.
    survivor = next(obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system)
    own = survivor.copy()
    bpy.context.scene.collection.objects.link(own)
    theirs = bpy.data.collections.new("Their own")
    scatter_realize.realized_collection(system).children.link(theirs)
    bpy.context.scene.collection.children.link(theirs)
    result = call(bpy.ops.angelo.scatter_realize, system=system.name, restore=True)
    left = [obj.name for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system
            and obj != own]
    wind = scatter_wind.wind_of(system)
    back = wind is not None and system.hide_viewport and not wind.hide_viewport and all(
        m.show_viewport and m.show_render for obj in (system, wind) for m in obj.modifiers if m.type == "NODES")
    kept = own.name in bpy.data.objects and theirs.name in bpy.data.collections
    check(tag + "_bring_back", result == {"FINISHED"} and not left and back and kept
          and not system.get(scatter_system.REALIZED), "left %d, back %s, the person's own kept %s"
          % (len(left), back, kept))
    bpy.data.objects.remove(own)
    bpy.data.collections.remove(theirs)


def realize_edge_cases(tag, ground, layers):
    """Refusals that make nothing, and a skewing system scale held through a parent, on throwaway systems."""
    def refused(system, what):
        before = (set(bpy.data.objects), set(bpy.data.collections))
        result = call(bpy.ops.angelo.scatter_realize, system=system.name)
        made = len(set(bpy.data.objects) - before[0])
        check(tag + "_refuses_" + what.replace(" ", "_").replace("-", "_"), result == {"CANCELLED"} and not made
              and set(bpy.data.collections) == before[1] and not system.get(scatter_system.REALIZED),
              "%s, %d objects made" % (result, made))
    system, _ = make(ground, layers, seed=11)
    displace = ground.modifiers.new("Render bumps", "DISPLACE")   # In renders only: placement could differ.
    displace.show_viewport = False
    refused(system, "render-only modifier on the surface")
    ground.modifiers.remove(displace)
    for node in scatter_system.modifier(system).node_group.nodes:   # The layer tags edited away.
        if node.bl_idname == "GeometryNodeStoreNamedAttribute":
            node.inputs["Name"].default_value = "something_else"
    refused(system, "layer tag gone")
    bpy.data.node_groups.remove(scatter_system.modifier(system).node_group)
    bpy.data.objects.remove(system)
    holder = add("plane", "Holder of children", size=0.4, location=(0, 0, -80))
    leaf = add("cube", "Leaf", size=0.1, location=(0, 0, -80))
    leaf.parent, holder.instance_type = holder, "VERTS"   # Draws its child at each vertex.
    system, _ = make(ground, [{"name": "Instancers", "assets": [{"object_name": holder.name}], "density": 0.2,
                               "seed": 1}])
    refused(system, "asset instancing its children")
    bpy.data.objects.remove(system)
    # A render difference further down the chain: the surface cuts with an object that bumps only in renders.
    system, _ = make(ground, layers, seed=13)
    cutter = add("cube", "Cutter", size=1.0, location=(40, 40, 0))
    cutter.modifiers.new("Render bumps", "DISPLACE").show_viewport = False
    cut = ground.modifiers.new("Cut", "BOOLEAN")
    cut.object = cutter
    refused(system, "render-only modifier down the chain")
    ground.modifiers.remove(cut)
    bpy.data.objects.remove(cutter)
    # A geometry driver reading where the asset itself is: a copy elsewhere would read another value.
    asset = bpy.data.objects[layers[0]["assets"][0]["object_name"]]
    shell = asset.modifiers.new("Driven shell", "SOLIDIFY")
    driver = shell.driver_add("thickness").driver
    variable = driver.variables.new()
    variable.type = "TRANSFORMS"
    variable.targets[0].id, variable.targets[0].transform_type = asset, "LOC_X"
    driver.expression = "0.01 + abs(var) * 0.0"
    refused(system, "driver reading the asset's own place")
    asset.modifiers.remove(shell)
    # A renamed input: refused before anything is written, the system's visibility untouched.
    group = scatter_system.modifier(system).node_group
    socket = next(item for item in group.interface.items_tree if getattr(item, "name", "") == "Cull Render")
    socket.name = "Cull In Renders"
    shown = system.hide_viewport, scatter_system.modifier(system).show_viewport
    refused(system, "renamed input")
    check(tag + "_renamed_input_leaves_the_system", shown == (system.hide_viewport,
                                                             scatter_system.modifier(system).show_viewport))
    socket.name = "Cull Render"
    # A system in two collections, the first not rendered: the objects go under both, so they render as it did.
    first, other = bpy.data.collections.new("Unrendered home"), bpy.data.collections.new("Rendered home")
    for home in (first, other):
        bpy.context.scene.collection.children.link(home)
        home.objects.link(system)
    first.hide_render = True
    homes = list(system.users_collection)   # The scene's own collection too, when the system is in it.
    receipt = scatter_realize.realize(bpy.context, system)
    every = list(bpy.data.collections) + [bpy.context.scene.collection]   # The scene's is not in bpy.data.
    parents = {c.name for c in every if receipt["collection"] in c.children}
    check(tag + "_objects_under_every_home", parents == {home.name for home in homes}, str(sorted(parents)))
    scatter_realize.restore(bpy.context, system)
    bpy.data.objects.remove(system)
    bpy.data.collections.remove(first)
    bpy.data.collections.remove(other)
    # A system scaled unevenly and turned: its objects hang under a parent holding its matrix, exactly in place.
    system, _ = make(ground, layers, seed=12)
    system.scale, system.rotation_euler = (2.0, 1.0, 1.0), (0.0, 0.0, math.radians(30))
    bpy.context.view_layer.update()
    real = depsgraph_instances(system)
    try:
        receipt = scatter_realize.realize(bpy.context, system)
    except scatter_spec.ScatterError as error:
        check(tag + "_skewing_scale_held_by_a_parent", False, str(error))
        return
    bpy.context.view_layer.update()
    made = [obj for obj in bpy.data.objects if obj.get(scatter_realize.SOURCE["system"]) == system]
    placed = [(obj[scatter_realize.SOURCE["asset"]].name, np.array(obj.matrix_world)) for obj in made]
    check(tag + "_skewing_scale_held_by_a_parent", receipt["parent"] is not None and len(made) == len(real)
          and match(placed, real) < 1e-4, "parent %s, worst %.3g" % (receipt["parent"], match(placed, real)))


def scene_round(tag, build, cam):
    ground, layers, wanted = build()
    camera_obj = camera(*cam)
    assets = [obj for obj in bpy.data.objects if obj.type == "MESH" and obj != ground]
    system, receipt = make(ground, layers, seed=3)
    REPORT["facts"][tag + "_layers"] = receipt["layers"]
    weights(tag, system, wanted)
    def flat():
        geometry = system.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
        return listed(scatter_realize.instances(system, geometry), system.matrix_world)
    real = depsgraph_instances(system)
    check(tag + "_flatten_matches_depsgraph", match(flat(), real) < 1e-5, "%d instances" % len(real))
    # A system the person moved and turned: every instance still matches, composed through the system's matrix.
    keep = system.matrix_world.copy()
    system.location, system.rotation_euler = (1.5, -2.0, 0.25), (0.0, 0.0, math.radians(35))
    bpy.context.view_layer.update()
    real_moved = depsgraph_instances(system)
    check(tag + "_flatten_follows_a_moved_system",   # The surface is read relative, so the world places hold.
          match(flat(), real_moved) < 1e-5 and not np.allclose(np.array(system.matrix_world), np.eye(4)),
          "%d instances" % len(real_moved))
    system.matrix_world = keep
    bpy.context.view_layer.update()
    wind = wind_checks(tag, system, layers)
    render_checks(tag, wind)
    wind_lifecycle(tag, system)
    realize_checks(tag, system, ground, assets, camera_obj)
    realize_edge_cases(tag, ground, layers)


def presets():
    """Every preset's stone-like layers are still and its grasses sway (the layer's wind is the Sway default)."""
    still, swaying = [], []
    for path in sorted(scatter_spec.PRESET_DIR.glob("*.angelo-biome.json")):
        for layer in scatter_spec.load_biome(path.read_text(encoding="utf-8"))["layers"]:
            (still if layer["wind"] == 0.0 else swaying).append(layer["name"])
    check("presets_have_still_and_swaying_layers", still and swaying, "still %s" % still)


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_scatter_wind"):
            scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
        bpy.utils.register_class(RenderProbe)
        REPORT["phase"] = "field"
        scene_round("field", field, ((0.0, -26.0, 10.0), (math.radians(70), 0.0, 0.0)))
        REPORT["phase"] = "hill"
        scene_round("hill", hill, ((5.0, -22.0, 6.0), (math.radians(78), 0.0, 0.0)))
        REPORT["phase"] = "presets"
        presets()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    write_report()
    print("ANGELO_SCATTER_WIND", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
