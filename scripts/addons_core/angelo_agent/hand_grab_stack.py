# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Modifier-stack prediction, replayability and viewport visibility rules for Hand Grab (``hand_grab_displayed``).

Decides what the solver's forward model reproduces (``unpredicted``, ``armature_unpredicted``), what a staged copy
cannot replay because its result depends on earlier frames or a simulation cache (``stateful``, ``simulated``,
``RIGID_BODY``, ``particle_sources``, ``staged_blocker``), and what the viewport actually draws (``shows_self``,
``drawn_particles``).
"""

# What the solver's forward model reproduces (the read-only tool's operations are applied unchecked): the Armature
# modifier reading the mesh's own positions and vertex groups, then modifiers that never move a vertex. Before the
# Armature only modifiers that change neither (``LEAVES_DEFORM_INPUT``): a weight or data modifier there changes
# what it deforms (both meshes can agree at rest). Any other deform (Flesh, Cloth, Displace...) may agree at rest and
# move the skin once a joint bends.
PREDICTED = frozenset({"ARMATURE", "DATA_TRANSFER", "TENSION", "UV_PROJECT", "UV_WARP", "VERTEX_WEIGHT_EDIT",
                       "VERTEX_WEIGHT_MIX", "VERTEX_WEIGHT_PROXIMITY", "VOLUME_DISPLACE", "NORMAL_EDIT",
                       "WEIGHTED_NORMAL"})
LEAVES_DEFORM_INPUT = frozenset({"TENSION", "UV_PROJECT", "UV_WARP", "NORMAL_EDIT", "WEIGHTED_NORMAL"})
# Modifiers whose result depends on frames evaluated before (a simulation cache a staged copy does not carry:
# Object.copy leaves point caches out), and Geometry Nodes keeping state (a simulation zone or Bake node).
CACHED = frozenset({"CLOTH", "SOFT_BODY", "DYNAMIC_PAINT", "EXPLODE", "FLUID", "PARTICLE_INSTANCE"})
STATEFUL_NODES = frozenset({"GeometryNodeSimulationInput", "GeometryNodeSimulationOutput", "GeometryNodeBake"})
# The geometry-set component an object of each type owns; any other component it shows counts as instances
# (Blender's ``object_has_geometry_set_instances``: legacy curves and text own the Curves component).
OWN_COMPONENT = {"MESH": "mesh", "POINTCLOUD": "pointcloud", "VOLUME": "volume", "CURVE": "curves", "FONT": "curves",
                 "CURVES": "curves",
                 "GREASEPENCIL": "grease_pencil"}


def unpredicted(obj, armature_modifier):
    """The first viewport modifier the solver's forward model does not reproduce, or None: before
    ``armature_modifier`` (the one the rig deforms the mesh with; its own settings are ``armature_unpredicted``) one
    not in ``LEAVES_DEFORM_INPUT``, after it one not in ``PREDICTED`` or another Armature modifier."""
    before = True
    for m in obj.modifiers:
        if m == armature_modifier:
            before = False
            continue
        if not m.show_viewport:
            continue
        if (m.type not in LEAVES_DEFORM_INPUT) if before else (m.type not in PREDICTED or m.type == "ARMATURE"):
            return m
    return None


def armature_unpredicted(modifier):
    """What of the rig's Armature modifier the forward model (vertex-group linear blend skinning of the mesh's own
    vertices) does not reproduce, or None: off in the viewport, bone envelopes or no vertex groups, preserve volume,
    a vertex-group mask, multi-modifier."""
    if modifier is None or not modifier.show_viewport:
        return "%r is off in the viewport" % (modifier.name[:64] if modifier is not None else "Armature")
    if not modifier.use_vertex_groups:
        return "%r does not deform by vertex groups" % modifier.name[:64]
    if modifier.use_bone_envelopes:
        return "%r also deforms by bone envelopes" % modifier.name[:64]
    if modifier.use_deform_preserve_volume or modifier.vertex_group or modifier.use_multi_modifier:
        return "%r uses preserve volume, a vertex-group mask or multi-modifier" % modifier.name[:64]
    return None


def stateful(modifier):
    """Whether ``modifier``'s result depends on frames evaluated before (``CACHED``, or a Geometry Nodes group with a
    simulation zone or Bake node at any depth): a staged copy would evaluate it from nothing."""
    if modifier.type in CACHED:
        return True
    if modifier.type != "NODES" or getattr(modifier, "node_group", None) is None:
        return False
    seen, pending = set(), [modifier.node_group]
    while pending:
        group = pending.pop()
        if group is None or group.as_pointer() in seen:
            continue
        seen.add(group.as_pointer())
        for node in group.nodes:
            if node.bl_idname in STATEFUL_NODES:
                return True
            pending.append(getattr(node, "node_tree", None))
    return False


def simulated(modifier):
    """Whether a Particle System modifier's particles come from a simulation (an emitter's particles, hair with
    dynamics): Blender keeps them in a point cache, which a staged copy does not carry."""
    system = getattr(modifier, "particle_system", None)
    if modifier.type != "PARTICLE_SYSTEM" or system is None:
        return False
    return system.settings.type != "HAIR" or bool(getattr(system, "use_hair_dynamics", False))


class _RigidBody:
    """Stands for a rigid body in ``staged_blocker``'s (object, modifier) answer: named by the object."""
    name = None


RIGID_BODY = _RigidBody()


def particle_sources(obj):
    """The objects ``obj``'s particle systems instance in the viewport now: a system whose modifier is shown, displayed
    as rendered with render type Object or Collection (any other display instances nothing)."""
    out = []
    for system in getattr(obj, "particle_systems", ()):
        settings = system.settings
        modifier = next((m for m in obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == system),
                        None)
        if (modifier is not None and not modifier.show_viewport) or settings.display_method != "RENDER" or \
                settings.render_type not in ("OBJECT", "COLLECTION"):
            continue
        if settings.render_type == "OBJECT" and getattr(settings, "instance_object", None) is not None:
            out.append(settings.instance_object)
        collection = getattr(settings, "instance_collection", None)
        if settings.render_type == "COLLECTION" and collection is not None:
            out.extend(collection.all_objects)
    return out


def staged_blocker(objects):
    """(object, modifier) of the first stateful modifier (``stateful``, or a simulated particle system) shown on
    ``objects`` or on anything their geometry is built from (instanced by nodes, particles or instancing, read by a
    modifier, followed through any depth), or None: a staged copy would evaluate it from an empty cache.
    (object, None) when that goes deeper than followed. A rigid body is a simulation too (``rigid_body``: its shown
    transform comes from the scene's Rigid Body World cache), named by the object. Every given object and every
    particle-instanced source is walked from itself, whatever reached it first (a placement-only reach never
    stands for its shape)."""
    from .object_dependencies import PLACEMENT, SHAPE, walk
    walked, checked, pending = set(), set(), list(objects)
    while pending:
        top = pending.pop(0)
        if top.as_pointer() in walked:
            continue
        walked.add(top.as_pointer())
        reached = walk(top, 64, roles=(PLACEMENT, SHAPE))
        if not reached.complete or len(walked) > 4096:
            return top, None
        for obj in [top, *reached.objects]:
            if obj.as_pointer() in checked:
                continue
            checked.add(obj.as_pointer())
            if getattr(obj, "rigid_body", None) is not None:
                return obj, RIGID_BODY
            found = next((m for m in getattr(obj, "modifiers", ()) if m.show_viewport
                          and (stateful(m) or simulated(m))), None)
            if found is not None:
                return obj, found
            pending.extend(source for source in particle_sources(obj) if source.as_pointer() not in walked)
    return None


def shows_self(obj, depsgraph):
    """Whether the viewport draws ``obj``'s own geometry (Blender's ``BKE_object_visibility``): an object with
    particle systems, instancing on its children, or Geometry Nodes output beyond its own type (instances, or a mesh
    showing a point cloud, curves, a volume or Grease Pencil) draws itself only with Show Instancer
    (``show_instancer_for_viewport``) on."""
    if getattr(obj, "show_instancer_for_viewport", True):
        return True
    if len(getattr(obj, "particle_systems", ())) or getattr(obj, "instance_type", "NONE") != "NONE":
        return False
    source = obj.original if getattr(obj, "original", None) is not None else obj
    geometry = source.evaluated_get(depsgraph).evaluated_geometry()
    if geometry.instances_pointcloud() is not None:
        return False
    own = OWN_COMPONENT.get(getattr(source, "type", ""))
    return not any(getattr(geometry, kind, None) is not None
                   for kind in ("mesh", "curves", "pointcloud", "volume", "grease_pencil") if kind != own)


def drawn_particles(obj):
    """The name of the first particle system modifier through which ``obj`` draws particles as strands or points in
    the viewport (its effective display: a system shown in the viewport, displayed as rendered with render type
    Path, Halo or Line, or as dots, circles, crosses or axes), or None. Rendered with type None draws nothing;
    Object or Collection come as instances."""
    for system in getattr(obj, "particle_systems", ()):
        settings = system.settings
        modifier = next((m for m in obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == system), None)
        if modifier is not None and not modifier.show_viewport:
            continue
        if settings.display_method == "NONE":
            continue
        if settings.display_method == "RENDER" and settings.render_type in ("NONE", "OBJECT", "COLLECTION"):
            continue
        return modifier.name if modifier is not None else system.name
    return None
