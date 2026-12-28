# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scatter system as an object: made, adjusted and read back (doc/angelo/scatter.rst).

``create`` adds a new empty-mesh object at the world origin (so its Geometry Nodes, which read the surface in world
space, place instances where they look) with one Geometry Nodes modifier running a new ``scatter_nodes`` group. The
surface and the assets are only read. ``set_inputs`` changes the modifier's inputs (density scale, seed, culling,
proxy) without a rebuild; ``facts`` reads what the system placed, per layer, for the receipt and the rule audit.
"""

import math

import numpy as np

import bpy

from . import scatter_bounds, scatter_nodes, scatter_spec
from .ui_text import n_

MODIFIER = "Angelo Scatter"   # i18n: the modifier's name, matched by code, never translated
UNMEASURABLE = n_("{asset} draws something whose size cannot be read (a volume inside its instances); scatter the "
                  "objects it is made of instead")
LAYERS_PROPERTY = "angelo_scatter_layers"   # The checked layers as JSON, so the card can show and rebuild them.
REALIZED = "angelo_scatter_realized"         # A system made editable (scatter_realize): its collection.


def _corners(obj):
    """The box around what an instance of ``obj`` draws, in its own space (``scatter_bounds``: nested instances and an
    Empty's collection included), without the object's transform, which Object Info (Original) leaves out
    (``Object.dimensions`` includes the object's scale, so a source scaled to 0.1 used to space and cull its
    full-size instances at a tenth). An asset that draws nothing has no size; one whose size cannot be read is
    refused."""
    try:
        return scatter_bounds.corners(obj) or [(0.0, 0.0, 0.0)] * 8
    except scatter_bounds.Unmeasurable:
        raise scatter_spec.refusal(UNMEASURABLE, asset=obj.name) from None


def footprint(obj):
    """The size of what an instance of ``obj`` draws, in its own space."""
    corners = _corners(obj)
    return tuple(max(c[axis] for c in corners) - min(c[axis] for c in corners) for axis in range(3))


def _surface_normals(surface, system):
    """The surface as evaluated now, in ``system``'s own space (the world when None: instances are placed and aligned
    there): ``(None, corner_cos_z, poly_sizes, None)``, cosines of the slope angle in [-1, 1] (strictly decreasing in
    slope, so range tests and max-slope avoid millions of ``arccos`` calls); None when it has instances or no faces
    (anything may stand on those), or custom normals under a mirroring transform (not measured: see below)."""
    import bpy
    evaluated = surface.evaluated_get(bpy.context.evaluated_depsgraph_get())
    try:
        geometry = bpy.types.GeometrySet.from_evaluated_object(evaluated)
        cloud = geometry.instances_pointcloud()
        if cloud is not None and len(cloud.points):
            return None   # Its instances' normals are not in its mesh.
    except (TypeError, RuntimeError):
        pass
    try:
        mesh = evaluated.to_mesh()
    except RuntimeError:
        return None
    try:
        poly_count = len(mesh.polygons)
        if not poly_count:
            return None
        corner = np.empty(len(mesh.loops) * 3, dtype=np.float32)
        mesh.corner_normals.foreach_get("vector", corner)   # Custom normals included: what placement samples.
        sizes = np.empty(poly_count, dtype=np.int32)
        mesh.polygons.foreach_get("loop_total", sizes)
        custom = "custom_normal" in mesh.attributes
    finally:
        evaluated.to_mesh_clear()
    turn = np.array(surface.matrix_world.to_3x3().inverted_safe().transposed(), dtype=np.float64)   # Normals through transform.
    flip = surface.matrix_world.to_3x3().determinant() < 0.0
    if system is not None:   # Into the system's space: a point goes by its inverse, so a normal by its transpose.
        turn = np.array(system.matrix_world.to_3x3(), dtype=np.float64).T @ turn
        flip ^= system.matrix_world.to_3x3().determinant() < 0.0
    if flip and custom:
        # Blender's own normals follow the faces' winding, which a mirror reverses, but stored custom normals (free
        # ones, or ones kept in each corner's space) go through the transform as they are: which way they end up
        # cannot be told from here, so the surface is not measured (the caller then allows any slope).
        return None
    if flip:   # A mirroring transform reverses the faces' winding, and Blender's normals follow the winding.
        turn = -turn

    vecs = corner.reshape(-1, 3)
    gram = turn.T @ turn
    s2 = float(np.trace(gram)) / 3.0
    if s2 > 1e-12 and float(np.max(np.abs(gram - s2 * np.identity(3)))) <= 1e-5 * max(1.0, s2):
        # Orthogonal * uniform scale: |v @ turn.T| = sqrt(s2) * |v|; corner normals are unit vectors (check tiny zero).
        z_dir = (turn[2] / math.sqrt(s2)).astype(np.float32)
        cos_z = np.clip(vecs @ z_dir, -1.0, 1.0)
    else:
        world = vecs @ turn.astype(np.float32).T
        length = np.maximum(np.linalg.norm(world, axis=1), np.float32(1e-12))
        cos_z = np.clip(world[:, 2] / length, -1.0, 1.0)
    return None, cos_z, sizes, None


def steepest_slope(surface, system=None, rule=None, normals=None):
    """The steepest slope an instance aligned to ``surface`` can stand on, in degrees from horizontal (up to 180 for
    an overhang), over every face where points can land. The distributor reads the density, and so a slope rule, at
    face corners (corner normals: flat, sharp and custom ones as placement samples them), so a face can hold points
    when any of its corners passes the rule; without one, every face can. A point's normal is its face's corner
    normals interpolated: while every corner of the face points up, it is never steeper than the steepest corner;
    when one points down it can point anywhere, so that face bounds the slope at 180. 180 when the surface cannot be
    read (instances)."""
    normals = _surface_normals(surface, system) if normals is None else normals
    if normals is None:
        return 180.0
    _vertex, cos_z, sizes, _corner_vert = normals
    faces = len(sizes)
    if not faces or not len(cos_z):
        return 0.0
    uniform_k = int(sizes[0]) if int(sizes.min()) == int(sizes.max()) else 0
    if rule is None:
        if float(cos_z.min()) < -1e-6:
            return 180.0
        return math.degrees(math.acos(float(np.clip(cos_z.min(), -1.0, 1.0))))
    soft = float(rule.get("soft", 0.0))
    lo_deg = max(0.0, min(180.0, float(rule["min"]) - soft))
    hi_deg = max(0.0, min(180.0, float(rule["max"]) + soft))
    cos_hi = math.cos(math.radians(lo_deg)) + 1e-6
    cos_lo = math.cos(math.radians(hi_deg)) - 1e-6
    passes = (cos_z >= cos_lo) & (cos_z <= cos_hi)
    if uniform_k > 0:
        c2 = cos_z.reshape(faces, uniform_k)
        open_faces = passes.reshape(faces, uniform_k).any(axis=1)
        if not open_faces.any():
            return 0.0
        selected = c2[open_faces]
        min_cos = float(selected.min())
        if min_cos < -1e-6:
            return 180.0
        return math.degrees(math.acos(float(np.clip(min_cos, -1.0, 1.0))))
    face_of_corner = np.repeat(np.arange(faces, dtype=np.int32), sizes)
    open_faces = np.zeros(faces, dtype=bool)
    np.logical_or.at(open_faces, face_of_corner, passes)
    if not open_faces.any():
        return 0.0
    open_corner = open_faces[face_of_corner]
    min_cos = float(cos_z[open_corner].min())
    if min_cos < -1e-6:
        return 180.0
    return math.degrees(math.acos(float(np.clip(min_cos, -1.0, 1.0))))


def layer_slopes(surface, layers, system=None):
    """``steepest_slope`` for each layer (read once; only where a layer aligns to the surface)."""
    if not any(layer.get("transform", {}).get("align", 0.0) > 0.0 for layer in layers):
        return [0.0] * len(layers)
    normals = _surface_normals(surface, system)
    return [steepest_slope(surface, system, layer.get("rules", {}).get("slope"), normals)
            if normals is not None else 180.0 for layer in layers]


def asset_radius(objects, layer, surface_slope=90.0):
    """A layer's collision radius: the largest reach of its assets across the ground about their origins, leaning as
    far as its tilt and its alignment to the surface allow (``scatter_spec.origin_radius``, ``lean``), at its largest
    scale, times its spacing."""
    scale_max = layer["transform"]["scale"][1]
    leaning = scatter_spec.lean(layer, surface_slope)
    return max(scatter_spec.origin_radius(_corners(obj), scale_max, layer["spacing"], leaning=leaning)
               for obj in objects)


def asset_extent(objects, layer):
    """How far a layer's assets reach from an instance's origin in 3D at its largest scale: camera culling widens the
    view by it, whatever the spacing (which may be 0) or the tilt."""
    scale_max = layer["transform"]["scale"][1]
    return max(scatter_spec.origin_radius(_corners(obj), scale_max, planar=False) for obj in objects)


def render_open(assets):
    """For each layer, whether any of its assets can render differently from the viewport
    (``scatter_bounds.render_differs``): its viewport size then says nothing of its render, so renders keep it all."""
    from . import scatter_bounds
    return [any(scatter_bounds.render_differs(obj) for obj in objects) for objects in assets]


def render_stale(system):
    """The layers whose assets now render differently from the viewport although the group culls them in renders by
    their viewport size: the decision is made when the group is built (``render_open``), so a render-only modifier
    or setting added to an asset later leaves it stale until the person scatters again. Renders could then drop an
    instance they show. Empty when the group says nothing (an earlier Angelo's) or render culling is off."""
    mod = modifier(system)
    flags = mod.node_group.get(scatter_nodes.RENDER_OPEN_PROPERTY) if mod is not None else None
    try:
        if flags is None or not get_input(system, "Cull Camera"):   # i18n: an input name
            return []
        cull = getattr(mod.properties.inputs, _identifier(mod.node_group, "Cull Render"))   # i18n: an input name
    except (KeyError, AttributeError):   # An edited interface: Make Editable's own checks name it.
        return []
    if not cull.value and getattr(cull, "type", "VALUE") == "VALUE":
        return []
    layers = _layers(system)
    assets = drawn_assets(mod.node_group)
    if len(assets) != len(layers):   # Not the graph the builder made: judge every asset it draws, as one layer.
        every = [obj for row in assets for obj in row]
        return [layer["name"] for layer, kept in zip(layers, flags) if not kept] if render_open([every])[0] else []
    current = render_open(assets)
    return [layer["name"] for layer, kept, now in zip(layers, flags, current) if now and not kept]


def drawn_assets(group):
    """The objects each layer draws, read from the group itself (rename-proof): the builder makes one Geometry to
    Instance node per layer, in layer order, fed by an Object Info node per asset."""
    rows = []
    for node in group.nodes:
        if node.bl_idname != "GeometryNodeGeometryToInstance":
            continue
        row = []
        for link in node.inputs[0].links:
            source = link.from_node
            obj = source.inputs["Object"].default_value if source.bl_idname == "GeometryNodeObjectInfo" else None
            if obj is not None:
                row.append(obj)
        rows.append(row)
    return rows


def _identifier(group, name):
    for item in group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            return item.identifier
    raise KeyError(name)


def modifier(system):
    mod = system.modifiers.get(MODIFIER)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return None
    return mod


def get_input(system, name):
    mod = modifier(system)
    return getattr(mod.properties.inputs, _identifier(mod.node_group, name)).value


def set_inputs(system, values):
    """Set the system's modifier inputs by name (``scatter_nodes.INPUTS``); unknown names raise KeyError. (Blender
    5.3 keeps a modifier input's value at ``properties.inputs.<identifier>.value``.)"""
    mod = modifier(system)
    for name, value in values.items():
        if name not in scatter_nodes.INPUTS:
            raise KeyError(name)
        getattr(mod.properties.inputs, _identifier(mod.node_group, name)).value = value
    system.update_tag()


def home_collection(scene, obj):
    """Where a new object beside ``obj`` goes in ``scene``: the first of ``obj``'s collections that only ``scene``
    holds, else the scene's own (``scene_homes.home``). A surface linked into two scenes, or in a collection a Linked
    Copy scene shares, never puts the new system where the other scene shows it (W-20 r1 MUST-5, r2 MUST-1)."""
    from . import scene_homes
    return scene_homes.home(scene, obj.users_collection)


def create(context, surface, layers, assets, name="Scatter"):
    """A new scatter system on ``surface`` for checked ``layers``; ``assets[i]`` lists layer i's objects."""
    import json

    slopes = layer_slopes(surface, layers)
    radii = [asset_radius(objects, layer, slope) for objects, layer, slope in zip(assets, layers, slopes)]
    extents = [asset_extent(objects, layer) for objects, layer in zip(assets, layers)]
    collection = home_collection(context.scene, surface)   # Chosen before anything is made.
    group = scatter_nodes.build(layers, assets, radii, name=scatter_nodes.GROUP_NAME, extents=extents,
                                render_open=render_open(assets))
    system = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    collection.objects.link(system)
    system.matrix_world.identity()
    mod = system.modifiers.new(MODIFIER, "NODES")
    mod.node_group = group
    set_inputs(system, {"Surface": surface})
    system[LAYERS_PROPERTY] = json.dumps(layers)
    return system, radii


def outdated(system):
    """Whether ``system``'s group is one Angelo 2.1 built (no version on it: every asset of a layer at each point,
    seeds above 2^24 merged, culling by the collision radius in world space), which Rebuild Scatter brings up to
    date. One decision for the card, Rebuild and Make Editable (``current``)."""
    mod = modifier(system)
    return mod is not None and scatter_nodes.VERSION_PROPERTY not in mod.node_group


def current(system):
    """Whether ``system``'s group is today's builder's (``scatter_nodes.VERSION``); a draft's or a newer Angelo's is
    neither current nor outdated, and only scattering again replaces it."""
    mod = modifier(system)
    return mod is not None and mod.node_group.get(scatter_nodes.VERSION_PROPERTY) == scatter_nodes.VERSION


def readable(system):
    """Whether Make Editable reads ``system``'s group: today's builder's or one it reads the same way
    (``scatter_nodes.READABLE_VERSIONS``)."""
    mod = modifier(system)
    return mod is not None and mod.node_group.get(scatter_nodes.VERSION_PROPERTY) in scatter_nodes.READABLE_VERSIONS


def rebuild(context, system):
    """Rebuild ``system`` with today's builder from its own layers and its group's own objects, keeping every input's
    value; refuses, before any change, a group that is current, newer or edited and a dependency that is gone or
    cannot be told apart (``scatter_rebuild``)."""
    from . import scatter_rebuild
    return scatter_rebuild.rebuild(context, system)


def set_culling(system, scene, camera, viewport, render, distance):
    """Culling by ``camera``. Whether its frame culls is read from the camera at every evaluation (a panoramic one
    has no frame: Camera Info's Is Panoramic); **Cull Frame** stays the person's own switch."""
    set_inputs(system, {"Cull Camera": camera, "Cull Viewport": bool(viewport and camera),
                        "Cull Render": bool(render and camera), "Cull Distance": float(distance)})


def facts(system, depsgraph):
    """What the system placed: ``{"instances", "layers": [count per layer], "positions": [N, 3], "layer": [N]}``
    (instances in the system's own space, where its radii are measured; proxy points are not instances)."""
    geometry = system.evaluated_get(depsgraph).evaluated_geometry()
    cloud = geometry.instances_pointcloud() if geometry is not None else None
    count = len(cloud.points) if cloud is not None else 0
    layers = len(_layers(system))
    if not count:
        return {"instances": 0, "layers": [0] * layers, "positions": np.zeros((0, 3)), "layer": np.zeros(0, int)}
    layer = np.zeros(count, dtype=np.int32)
    cloud.attributes[scatter_nodes.LAYER_ATTRIBUTE].data.foreach_get("value", layer)
    positions = np.zeros(count * 3)
    cloud.attributes["position"].data.foreach_get("vector", positions)
    return {"instances": count, "layers": [int((layer == i).sum()) for i in range(layers)],
            "positions": positions.reshape(-1, 3), "layer": layer}


def _layers(system):
    import json

    return json.loads(system.get(LAYERS_PROPERTY, "[]"))


def min_spacing(positions, layer, radii):
    """The smallest centre distance between two instances over the sum of their radii (1 or more: none overlap)."""
    worst = math.inf
    for i in range(len(positions)):
        delta = np.linalg.norm(positions[i + 1:] - positions[i], axis=1)
        if not len(delta):
            continue
        allowed = np.asarray(radii)[layer[i + 1:]] + radii[layer[i]]
        worst = min(worst, float((delta / allowed).min()))
    return worst
