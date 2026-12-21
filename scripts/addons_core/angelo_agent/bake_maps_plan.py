# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a texture-set bake will do for each target, decided before it starts: channels, bakes, tiles, constants.

Contract: doc/angelo/long_jobs.rst, "Texture sets". A target's channels come
from its materials (or, high to low, the sources' materials), read without
changing anything (``bake_maps_graph.analyse``):

* ``maps`` named in the request are the channels; without it every channel the
  materials use: base colour, metallic and roughness always; emission and alpha
  when they are not black or opaque everywhere; normal when a BSDF's Normal input
  is linked, a bump displacement is set, or the bake is from sources; height when
  a Displacement node is on the output, or from sources (the distance from the
  target's surface to theirs); ambient occlusion when the packing has a slot for
  it or the bake is from sources.
* A channel that folds to one constant on every material is filled, not baked
  (``Step``s are only the rest), so a plain material costs only its varying maps.
* A target whose UVs lie outside the first UDIM tile bakes every tile its faces
  lie in, one file per tile.
* Lighting maps (``light_maps``) are one multi-pass Cycles bake (``bake_maps_steps.LIGHTS``), each map a pass of
  that type with the request's samples, else the scene's (as a single-map bake), and a coverage pass saying which
  texels that bake covers; node maps (``node_maps``) one Emit bake each of the node's output
  (``bake_maps_nodes``).

Main thread only (reads Blender data). Model-facing refusals are English.
"""

from dataclasses import dataclass, field

from . import bake_maps_extra as extra, bake_maps_graph as graph, bake_maps_nodes, mesh_buffers
from . import bake_maps_pack as pack
from .bake_maps_writers import check_writers  # noqa: F401  (admission's first check; job_bake_maps)
from . import job_bake_targets as targets
from .bake_maps_emit import PACK
from .bake_maps_names import material_ids  # noqa: F401  (runner and native fixtures)
from .bake_maps_spec import HIGH_POSITION, LOW_NORMAL, LOW_POSITION  # noqa: F401  (named here too)
from .bake_maps_spec import AO_SAMPLES, DATA_SAMPLES, LAYERS, UNUSED_WHEN, slot_channels
from .job_spec import JobRequestError
from .ui_text import n_

# The sums a channel is made from (bake_maps_graph.SUMS: alpha from transparency; colours divided by the weight).
SUMS_OF = {"BASE_COLOR": ("BASE_COLOR", "WEIGHT"), "METALLIC": ("METALLIC", "WEIGHT"),
           "ROUGHNESS": ("ROUGHNESS", "WEIGHT"), "EMISSION": ("EMISSION",), "ALPHA": ("TRANSPARENCY",),
           "MATERIAL_ID": ("MATERIAL_ID",), "CURVATURE": ("CURVATURE",), "THICKNESS": ("THICKNESS",),
           **{layer: (layer, "WEIGHT") for layer in LAYERS}}
# A fixed sentence: the card shows it translated (review r3 S7).
NO_MULTI_PASS = n_("This build's bake cannot bake lighting maps (it has no multi-pass bake); bake them in "
                   "Angelo")
GEOMETRY_KIND = "GEOMETRY"   # An Emit step reading Cycles' Geometry node (bake_maps_steps.GEOMETRY): it keeps its alpha.
# A high-to-low height: where the sources' surface is, where the target's is, and the target's normal there.
GEOMETRY = {HIGH_POSITION: ("GEOMETRY", "Position"), LOW_POSITION: ("GEOMETRY", "Position"),
            LOW_NORMAL: ("GEOMETRY", "Normal")}
MAX_TILES = 100
COLOURS = frozenset({"BASE_COLOR", "EMISSION", "MATERIAL_ID"})   # Three components each: a bake of their own.
# The curvature map's bevel radius in texels (``mesh_settings``) and the thickness map's reach as a share of the
# bounding-box diagonal of what it reads.
CURVATURE_TEXELS, THICKNESS_REACH = 8.0, 0.5


def ao_settings(scene, samples, data_samples):
    """The AO node's distance (the world's AO distance, as an AO bake reads it) and samples per bake sample."""
    world = scene.world
    distance = world.light_settings.distance if world is not None else 10.0
    return float(distance), max(1, -(-(samples or AO_SAMPLES) // data_samples))


@dataclass
class Step:
    """One Cycles bake: its type, what the materials emit (EMIT), and whether it reads the sources."""
    key: object               # The sum, map or geometry it fills; a tuple of the sums a packed/bundled bake holds.
    bake_type: str            # EMIT, NORMAL, or a lighting map's (COMBINED, SHADOW, DIFFUSE, GLOSSY, TRANSMISSION).
    from_sources: bool
    samples: int
    emits: object = None      # bake_maps_graph.emit's channel for EMIT steps.
    bundle: tuple = ()        # Non-empty tuple of member Steps for a single-session multi-AOV bake.


@dataclass
class TargetPlan:
    target: object
    sources: list
    cage: object
    channels: list            # The channels the set holds (baked or filled).
    steps: list
    constants: dict           # {sum: RGB tuple} folded without a bake.
    tiles: list               # UDIM tile numbers, or [] for an ordinary image.
    facts: dict = field(default_factory=dict)
    # High to low: where rays start and how far they reach (the request's, measured, or the scene's), set at
    # admission (job_bake_maps), with the measured distances when they were measured.
    extrusion: float = 0.0
    ray_distance: float = 0.0
    measured: object = None
    scale: object = None   # The target's uniform scale the distances were measured at (each step checks it again).
    # Each mesh map's own settings (``mesh_settings``): the curvature radius, the thickness distance, the IDs.
    mesh: dict = field(default_factory=dict)
    scene_samples: object = None   # The scene's Cycles samples: a lighting map's without the request's.
    # The job's view layer, which the bake evaluates for render, and what its objects render with there, read once
    # at admission (``materials_of``'s ``rendered``).
    view_layer: object = None
    rendered: dict = field(default_factory=dict)
    dirty_tiles: list = field(default_factory=list)   # Optional UDIM subset to rebake incrementally.

    @property
    def graph_materials(self):
        """The materials whose shading a bake reads: the sources' when there are sources."""
        return materials_of(self.sources or [self.target], self.view_layer, self.rendered)

    def step_materials(self, step):
        """The materials a step's bake shades, as admission read them (the native bake refuses any other one)."""
        return materials_of(self.sources if step.from_sources and self.sources else [self.target], self.view_layer,
                            self.rendered)

    @property
    def destinations(self):
        """The target's materials whose active image node the bake writes through."""
        return destination_materials(self.target, self.view_layer, self.rendered)


def materials_of(objects, view_layer=None, rendered=None):
    """Every material the bake shades on ``objects``, as the native bake evaluates them: for render in
    ``view_layer`` (the context's when None), the materials their evaluated faces use. A Geometry Nodes Set Material
    gives faces a material no slot holds, a modifier enabled only for render or an Is Viewport switch gives them one
    the viewport never shows, and a material that a modifier takes from every face is not shaded at all; Cycles
    shades exactly what this lists, so the Emit graphs, readings and node maps follow it (2.2.0 bake reviews r6 to
    r9). The native bake refuses a material this missed. Originals, in that order, each once. ``rendered``: a cache of
    each object's materials, filled as they are read."""
    found = []
    for obj in objects:
        for material in _shaded(obj, view_layer, rendered):
            if material not in found:
                found.append(material)
    return found


def destination_materials(target, view_layer=None, rendered=None):
    """The target's materials the bake takes its image from: its slots', every one its evaluation gives (a
    modifier's own material) and every one in the native bake's image table (a slot Replace Material swaps at
    render, reached by faces or not: the bake registers each table slot's image, so each must be the job's;
    2.2.0 bake reviews r10 M3, r11 M1), each pointed at the job's image (``TargetNodes``)."""
    found = [slot.material for slot in target.material_slots if slot.material is not None]
    for material in _shaded(target, view_layer, rendered) + [m for m in _image_slots(target, view_layer, rendered)
                                                              if m is not None]:
        if material not in found:
            found.append(material)
    return list(dict.fromkeys(found))


def _image_slots(obj, view_layer, rendered):
    """The materials of ``obj``'s own slots, as the native bake's image table reads them at render; None for a slot
    its faces reach that has no material; [] without the native query (the slots then are the object's own, which
    ``destination_materials`` lists)."""
    return _render_read(obj, view_layer, rendered)[1]


def _shaded(obj, view_layer, rendered):
    return [material for material in _render_read(obj, view_layer, rendered)[0] if material is not None]


def _render_read(obj, view_layer, rendered):
    """``(shaded, image_slots)`` of ``obj`` from one render evaluation (``_rendered_materials``), cached in
    ``rendered`` per object (one evaluation per object and plan). Without the native query: the slots and the
    viewport's evaluated materials, and no image slots."""
    key = obj.session_uid
    if rendered is not None and key in rendered:
        return rendered[key]
    read = _rendered_materials(obj, view_layer)
    if read is None:   # No native query here (a stand-in): the slots and the viewport's evaluated ones.
        slots = [slot.material for slot in obj.material_slots]
        materials = [material for material in slots if material is not None]
        materials += [material for material in _viewport_materials(obj, view_layer) if material not in materials]
        faces = getattr(getattr(obj, "data", None), "polygons", ())
        empty_reached = None in slots and any(slots[min(max(face.material_index, 0), len(slots) - 1)] is None
                                              for face in faces)
        read = (materials + [None], [None]) if empty_reached else (materials, [])
    if rendered is not None:
        rendered[key] = read
    return read


def _rendered_materials(obj, view_layer=None):
    """``(shaded, image_slots)``: the original materials ``obj``'s faces render with in ``view_layer`` (None for
    faces Cycles shades with its default surface) and those of its own slots as the bake's image table reads them
    (None for a reached slot without one), from native
    ``ViewLayer.angelo_render_materials`` (one fresh render graph of the object and what it depends on, evaluated
    without handlers, write-back or the scene's Python: a scripted driver that needs Python keeps its value), or
    None without the native query."""
    import bpy
    check_writers()   # Again here: every caller of the query holds it (reviews r22, r23).
    try:
        if view_layer is None:
            view_layer = bpy.context.view_layer
        shaded, table = view_layer.angelo_render_materials(obj)
    except AttributeError:   # A build or stand-in without the native query.
        return None
    except (RuntimeError, TypeError, ValueError):
        return None
    shaded, table = list(shaded), list(table)
    by_uid = {material.session_uid: material for material in bpy.data.materials} if shaded or table else {}
    return ([None if uid == 0 else by_uid[uid] for uid in shaded if uid == 0 or uid in by_uid],
            [None if uid == 0 else by_uid[uid] for uid in table if uid == 0 or uid in by_uid])


def _viewport_materials(obj, view_layer=None):
    """The original materials ``obj``'s viewport graph shows as last evaluated (read, never refreshed)."""
    try:
        import bpy
        depsgraph = (view_layer if view_layer is not None else bpy.context.view_layer).depsgraph
        evaluated = obj.evaluated_get(depsgraph)
    except (AttributeError, RuntimeError, TypeError):
        return []
    return [slot.material.original for slot in getattr(evaluated, "material_slots", ())
            if slot.material is not None]


def _check_materials(target, sources, view_layer=None, rendered=None):
    """Every material a job reads or points at an image must be this file's own, with nodes."""
    if None in _image_slots(target, view_layer, rendered):
        raise JobRequestError("%s renders with an empty material slot its faces bake through (a modifier replaces "
                              "or clears its material); give that slot a material as it renders before baking"
                              % target.name, code="VALIDATION")
    for obj in [target, *sources]:
        if not any(slot.material for slot in obj.material_slots):
            raise JobRequestError("%s has no material; give it one before baking its maps" % obj.name,
                                  code="VALIDATION")
        read, _table = _render_read(obj, view_layer, rendered)
        shaded = [material for material in read if material is not None]
        if (None in read and (obj in sources or not sources)) or (not sources and not shaded):
            raise JobRequestError("%s renders with no material (a modifier takes them from its faces); give its "
                                  "faces a material before baking" % obj.name, code="VALIDATION")
        for material in shaded:   # As it renders.
            if material.library is not None or material.node_tree is None or not material.is_editable:
                raise JobRequestError("The material %s is linked or has no nodes, so its maps can't be baked"
                                      % material.name, code="UNSUPPORTED")
    targets.TargetNodes(target, None, destination_materials(target, view_layer, rendered)).materials()


def check_override(plan):
    """A view layer's Material Override is what Cycles shades in place of every material: a set that reads the
    materials (an Emit step, or a channel folded from them without one) or covers a shared set's faces through them
    there would bake the override's, so it is refused with its fix; so is an object an Emit step shades whose faces
    render with no material. Checked on the finished plan (``add_coverage``)."""
    import bpy
    layer = plan.view_layer if plan.view_layer is not None else bpy.context.view_layer
    override = getattr(layer, "material_override", None)
    if override is not None and (plan.constants or any(step.bake_type == "EMIT" or step.bundle for step in plan.steps)):
        raise JobRequestError("The view layer %s has a Material Override (%s), which renders in place of every "
                              "material, so the materials' maps can't be baked there; clear it under View Layer "
                              "Properties > Override, or bake from another view layer" % (layer.name, override.name),
                              code="VALIDATION")
    # Every object an Emit step shades (high to low the target too: its position and normal passes for Height, a
    # shared set's coverage) must render every face with a material, or the bake shades Cycles' default surface
    # there (review r13).
    for step in plan.steps:
        for sub in step.bundle or (step,):
            if sub.bake_type == "EMIT":
                for obj in plan.sources if sub.from_sources and plan.sources else [plan.target]:
                    read = _render_read(obj, plan.view_layer, plan.rendered)[0]
                    if None in read or (obj == plan.target and not read):
                        raise JobRequestError("%s renders with no material (a modifier takes them from its faces); give "
                                              "its faces a material before baking" % obj.name, code="VALIDATION")


class _EveryTile:
    """Stands in for an image with every UDIM tile, so ``covered_tiles`` lists all the tiles the faces lie in."""
    tiles = [type("Tile", (), {"number": number})() for number in range(1001, 2001)]


def uv_tiles(target):
    """The UDIM tiles the target's faces lie in; [] when they all lie in the first one (an ordinary image)."""
    tiles = targets.covered_tiles(target, _EveryTile, explicit=True)
    if not tiles:
        raise JobRequestError("None of %s's faces lie in a UV tile (its active UV map); move its UVs into 0 to 1"
                              % target.name, code="VALIDATION")
    if len(tiles) > MAX_TILES:
        raise JobRequestError("%s's UVs span %d UDIM tiles; a bake does at most %d" % (target.name, len(tiles),
                                                                                       MAX_TILES),
                              code="LIMIT_EXCEEDED")
    return [] if tiles == [1001] else tiles


def _folded(values):
    """The one constant ``values`` (one per material) share as an RGB tuple, else None."""
    if any(not isinstance(value, graph.Const) for value in values):
        return None
    return pack.constant_of([value.rgb for value in values])


def plan(target, sources, cage, request, scene_samples=None, view_layer=None, *, node_bindings=None):
    """The ``TargetPlan`` of one target (raises JobRequestError for what the bake could not do). ``scene_samples``:
    the scene's Cycles samples, which a lighting map bakes with when the request names none. ``view_layer``: the
    job's, which the bake evaluates (the context's when None). A standalone plan admits its own node maps."""
    if node_bindings is None:
        node_bindings = bake_maps_nodes.check_bindings(request, None)
    rendered = {}
    _check_materials(target, sources, view_layer, rendered)
    materials = materials_of(sources or [target], view_layer, rendered)
    if not materials:
        raise JobRequestError(n_("The bake's sources have no faces with materials"), code="VALIDATION")
    readings = [graph.analyse(material) for material in materials]
    values = {key: [reading["values"][key] for reading in readings] for key in readings[0]["values"]}
    folded = {key: _folded(found) for key, found in values.items() if key != "HEIGHT"}
    requested = request.get("maps")
    high_to_low = bool(sources)
    if requested is not None:   # A shared set's own list (bake_maps_atlas_job) holds its extra maps too.
        channels = [channel for channel in requested if not extra.is_extra(channel)]
    else:
        channels = ["BASE_COLOR", "METALLIC", "ROUGHNESS"]
        if folded["EMISSION"] != (UNUSED_WHEN["EMISSION"],) * 3:
            channels.append("EMISSION")
        if folded["TRANSPARENCY"] != (0.0, 0.0, 0.0):
            channels.append("ALPHA")
        if high_to_low or any(reading["normal"] for reading in readings):
            channels.append("NORMAL")
        if high_to_low or any(value is not None for value in values["HEIGHT"]):
            channels.append("HEIGHT")
        if high_to_low or "AO" in slot_channels(request["packing"]):
            channels.append("AO")
        for layer in LAYERS:   # A layer the materials use (anything but its unused value somewhere).
            if folded[layer] != (UNUSED_WHEN.get(layer, -1.0),) * 3 and (layer != "COAT_ROUGHNESS" or "COAT" in channels):
                channels.append(layer)
        if request["packing"] == "SEPARATE":   # A separate map of a channel's unused value says nothing.
            channels = [channel for channel in channels if channel != "METALLIC"
                        or folded["METALLIC"] != (UNUSED_WHEN["METALLIC"],) * 3]
    channels += [channel for channel in request.get("mesh_maps", ()) if channel not in channels]
    from .bake_maps_spec import CHANNELS, pack_channels   # Custom packed files bake what they read.
    needed = set(pack_channels(request.get("pack_files")))
    channels += [channel for channel in CHANNELS if channel in needed and channel not in channels]
    lights = extra.light_channels(request)
    nodes = bake_maps_nodes.planned(node_bindings, materials, shared=bool(request.get("atlas")))
    channels += lights + [channel for channel, _emits in nodes]
    steps, constants = [], {}
    samples = request.get("samples")
    data_samples = DATA_SAMPLES if samples is None else min(samples, DATA_SAMPLES * 2)

    def emit_step(key, emits=None, from_sources=high_to_low):
        steps.append(Step(key, "EMIT", from_sources, data_samples, emits if emits is not None else key))

    sums = []
    for channel in channels:
        for key in SUMS_OF.get(channel, ()):
            if key not in sums:
                sums.append(key)
    scalars = []   # Packed three to a bake (bake_maps_emit.PACK): every bake is a Cycles session of its own.
    for key in sums:
        if folded.get(key) is not None:
            constants[key] = folded[key]
        elif key in COLOURS:
            emit_step(key)
        else:
            scalars.append(key)
    if "AO" in channels:   # Cycles' AO node in a packed bake: as many AO rays a texel as an AO bake's samples.
        scalars.append("AO")
    facts = {"approximated": sorted({name for reading in readings for name in reading["approximated"]})}
    if "HEIGHT" in channels:
        if high_to_low:
            emit_step(HIGH_POSITION, GEOMETRY[HIGH_POSITION], True)
            emit_step(LOW_POSITION, GEOMETRY[LOW_POSITION], False)
            emit_step(LOW_NORMAL, GEOMETRY[LOW_NORMAL], False)
        elif all(value is None for value in values["HEIGHT"]):
            channels.remove("HEIGHT")
            facts["no_height"] = True
        elif _folded(values["HEIGHT"]) is not None and None not in values["HEIGHT"]:
            constants["HEIGHT"] = _folded(values["HEIGHT"])
        else:
            scalars.append("HEIGHT")
    for channel, emits in nodes:   # A value node map is one component of a packed Emit bake (its node's output).
        if extra.width(channel) == 1:
            scalars.append(channel)
    node_emits = {channel: emits for channel, emits in nodes}
    for start in range(0, len(scalars), 3):
        keys = tuple(scalars[start:start + 3])
        emit_step(keys, (PACK, keys + (None,) * (3 - len(keys))))
    if "NORMAL" in channels:
        steps.append(Step("NORMAL", "NORMAL", high_to_low, data_samples))
    if "OBJECT_NORMAL" in channels:   # Cycles' normal bake in the target's object space.
        steps.append(Step("OBJECT_NORMAL", "NORMAL", high_to_low, data_samples))
    for channel, emits in nodes:   # A colour or vector node output as emission (a value is packed, above).
        if extra.width(channel) == 3:
            steps.append(Step(channel, "EMIT", high_to_low, data_samples, emits))
    light_samples = samples or scene_samples or extra.LIGHT_SAMPLES
    from .bake_maps_steps import LIGHTS, multi_pass
    # A Shadow map last: marking its object a shadow catcher changes the scene the next pass would sync again.
    lights = [c for c in lights if extra.parse(c)[1] != "SHADOW"] + [c for c in lights if extra.parse(c)[1] == "SHADOW"]
    if lights:
        # Every lighting map in one Cycles session, each into its own image with its own passes, and the texels that
        # bake covers from its own projection and margin (a lighting map's alpha is the surface's opacity; another
        # bake's texels are another raster's). A build whose bake cannot do this bakes no lighting map.
        if not multi_pass():
            raise JobRequestError(NO_MULTI_PASS, code="UNSUPPORTED")
        steps.append(Step(tuple(lights), LIGHTS, high_to_low, light_samples))
        facts["light_samples"] = light_samples
    if any(reading["displacement"] == "vector" for reading in readings):
        facts["vector_displacement"] = True
    from . import bake_maps_aov
    opaque_surface = (folded.get("TRANSPARENCY") == (0.0, 0.0, 0.0) and folded.get("WEIGHT") == (1.0, 1.0, 1.0))
    steps = bake_maps_aov.bundle_steps(steps, high_to_low, opaque_surface)
    tiles = uv_tiles(target)
    mesh = mesh_settings(target, sources, request, tiles) if {"CURVATURE", "THICKNESS"} & set(channels) else {}
    if node_emits:   # What a packed bake's node map component reads (bake_maps_emit._scalar).
        mesh = dict(mesh, nodes=node_emits)
    finished = TargetPlan(target, list(sources), cage, channels, steps, constants, tiles, facts, mesh=mesh,
                          scene_samples=scene_samples, view_layer=view_layer, rendered=rendered)
    check_override(finished)
    return finished


def plan_all(pairs, request, scene_samples=None, view_layer=None, *, node_bindings=None, rechecking=False):
    """Every ``(target, sources, cage)`` pair's plan; every node map must be read by one of them."""
    if node_bindings is None:
        node_bindings = bake_maps_nodes.check_bindings(request, None)
    plans = [plan(target, sources, cage, request, scene_samples, view_layer, node_bindings=node_bindings)
             for target, sources, cage in pairs]
    bake_maps_nodes.check_read(node_bindings, plans, rechecking=rechecking)
    return plans


def add_coverage(plan):
    """A shared set's coverage bake (``bake_maps_atlas``): 1 where the target's faces are, one sample, no margin."""
    from .bake_maps_emit import COVERAGE
    plan.steps.append(Step(COVERAGE, "EMIT", False, 1, COVERAGE))
    check_override(plan)


def _world_area(obj):
    """The object's evaluated surface area in world units and the area its faces cover in UV space."""
    import numpy
    mesh = obj.data
    count = len(mesh.polygons)
    if not count or not mesh.uv_layers.active:
        return 0.0, 0.0
    vertices = numpy.empty(len(mesh.vertices) * 3, dtype=numpy.float64)
    mesh_buffers.read_positions(mesh, vertices)
    matrix = numpy.asarray(obj.matrix_world, dtype=numpy.float64)
    vertices = vertices.reshape(-1, 3) @ matrix[:3, :3].T
    loops = numpy.empty(len(mesh.loops), dtype=numpy.int64)
    mesh.loops.foreach_get("vertex_index", loops)
    uvs = numpy.empty(len(mesh.loops) * 2, dtype=numpy.float64)
    mesh.uv_layers.active.uv.foreach_get("vector", uvs)
    uvs = uvs.reshape(-1, 2)
    starts = numpy.empty(count, dtype=numpy.int64)
    totals = numpy.empty(count, dtype=numpy.int64)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    # Each polygon fanned from its first corner: corner k with k + 1, for k = 1 .. total - 2.
    fans = totals - 2
    first = numpy.repeat(starts, fans)
    offsets = numpy.arange(len(first)) - numpy.repeat(numpy.cumsum(fans) - fans, fans)
    corner = first + 1 + offsets
    a, b, c = vertices[loops[first]], vertices[loops[corner]], vertices[loops[corner + 1]]
    world = 0.5 * numpy.linalg.norm(numpy.cross(b - a, c - a), axis=1).sum()
    ua, ub, uc = uvs[first], uvs[corner], uvs[corner + 1]
    uv = 0.5 * numpy.abs((ub[:, 0] - ua[:, 0]) * (uc[:, 1] - ua[:, 1]) - (uc[:, 0] - ua[:, 0]) * (ub[:, 1] - ua[:, 1])).sum()
    return float(world), float(uv)


def _diagonal(objects):
    import numpy
    from mathutils import Vector
    corners = numpy.asarray([obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box],
                            dtype=numpy.float64)
    return float(numpy.linalg.norm(corners.max(axis=0) - corners.min(axis=0))) if len(corners) else 1.0


def mesh_settings(target, sources, request, tiles):
    """The curvature and thickness maps' scales for one target, from its own geometry, never a fixed distance:
    the curvature's bevel radius is ``CURVATURE_TEXELS`` texels of this bake (the target's surface area over the UV
    area its faces cover, at the request's resolution), so an edge reads a few texels wide at any size or density;
    the thickness reaches ``THICKNESS_REACH`` of the bounding-box diagonal of what it reads (the sources' when there
    are sources)."""
    world, uv = _world_area(target)
    width, height = request["resolution"]
    texel = (world / (uv * width * height)) ** 0.5 if world > 0 and uv > 0 else 0.0
    diagonal = _diagonal(list(sources) or [target])
    radius = CURVATURE_TEXELS * texel if texel > 0 else diagonal / 256.0
    return {"curvature_radius": radius, "thickness_distance": max(radius, THICKNESS_REACH * diagonal)}
