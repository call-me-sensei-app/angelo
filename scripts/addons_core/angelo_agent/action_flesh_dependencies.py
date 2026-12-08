# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh's collection inputs and contact work bound, without evaluating Blender data."""

from .scene_read_fields import MODIFIER_OBJECT_COLLECTIONS

# The object kinds MOD_flesh presses with (is_collider_type): every walk skips other members unless linked.
COLLIDER_KINDS = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META"})
NON_GEOMETRY_OBJECTS = frozenset({"EMPTY", "CAMERA", "LIGHT", "LIGHT_PROBE", "SPEAKER"})
# Still colliders admitted when copied exactly with a proven pre-evaluation bound (doc/angelo/flesh.rst, Limits).
EXPLICIT_COLLIDER_FACTORS = frozenset({"SUBSURF", "MIRROR", "SOLIDIFY", "BEVEL", "ARRAY", "SCREW", "REMESH",
                                       "TRIANGULATE", "WIREFRAME", "SKIN", "EDGE_SPLIT"})
# Output bounds in max(V, 2E, 4F, L) units: Triangulate 4, Edge Split 3, Wireframe 16, Skin 5420 (128 cuts/edge).
FIXED_FACTORS = {"TRIANGULATE": 4, "EDGE_SPLIT": 3, "WIREFRAME": 16, "SKIN": 5420}
TARGET_DEFORMS = frozenset({"CURVE", "SHRINKWRAP"})
NOT_EXACT = {"MULTIRES": "its sculpt displacement cannot be fingerprinted from Python in this version",
             "NODES": "Geometry Nodes have no bound before evaluation",
             "BOOLEAN": "a Boolean's operands have no bound before evaluation"}
MAX_COLLIDER_BEVEL_SEGMENTS = 8
MAX_COLLIDER_ARRAY_COUNT = 1024
# Subdivision Surface is the scene-settings reader in the admitted collider stacks. The render cap also
# determines which surface the committed modifier sees during a render. Set the caps before enabling Simplify.
SUBDIVISION_SETTINGS = ("simplify_subdivision", "simplify_subdivision_render", "use_simplify")
# What a frame is: a Build or Wave collider reads the scene time, the frame scaled by Time Stretching's maps
# (BKE_scene_ctime_get), and seconds read the frame rate (tk-flesh4 MUST 4). Every stage copies them
# (program_objects); the Flesh binding fences them, as the frame itself is fenced for every program.
TIME_SETTINGS = ("frame_map_old", "frame_map_new", "fps", "fps_base")
EVALUATION_SETTINGS = SUBDIVISION_SETTINGS + TIME_SETTINGS   # RenderSettings, in staging order.

# Match MOD_flesh.cc's deform_contact. With C colliders, pass 1 (nearest), pass 2 (bounds) and entry
# to pass 3 (outside_all) each scan C. Each of at most 2*C+2 exit steps scans C for a ray and C for
# clearance. The fallback does one surface query for each collider (blocks() hands its hit on, so no
# second query) and at most one clearance scan for each.
# Per vertex the total is 3*C + (2*C+2)*2*C + C*(1+C), or C*(5*C+8).
CONTACT_PASS_SCANS, EXIT_STEPS_PER_COLLIDER, EXIT_EXTRA_STEPS = 3, 2, 2
EXIT_SCANS_PER_STEP, FALLBACK_NEAREST_PER_COLLIDER, FALLBACK_SCANS_PER_COLLIDER = 2, 1, 1


def flesh_contact_checks(vertices, colliders):
    """Bound the per-collider tests and spatial queries, including failed exits."""
    exit_steps = EXIT_STEPS_PER_COLLIDER * colliders + EXIT_EXTRA_STEPS
    checks_per_collider = (CONTACT_PASS_SCANS + exit_steps * EXIT_SCANS_PER_STEP
                           + FALLBACK_NEAREST_PER_COLLIDER + FALLBACK_SCANS_PER_COLLIDER * colliders)
    return vertices * colliders * checks_per_collider


def free_profile_handles(modifier):
    """Whether ``modifier`` is a custom-profile Bevel with a free or aligned handle: Blender keeps those handles'
    positions outside RNA (CurveProfilePoint h1_loc/h2_loc), so no revision can observe a handle-only edit."""
    return (modifier.type == "BEVEL" and getattr(modifier, "profile_type", "") == "CUSTOM" and any(
        {point.handle_type_1, point.handle_type_2} & {"FREE", "ALIGN"}
        for point in getattr(getattr(modifier, "custom_profile", None), "points", None) or ()))


def collider_modifier_problem(modifier):
    """None when a still collider's ``modifier`` is copied exactly and charged a proven bound, else the reason."""
    from .generic_settings import DEFORM_MODIFIERS, DENIED_MODIFIERS, foreign_ids
    kind = modifier.type
    if kind in NOT_EXACT:
        return "a %s modifier is not supported on a Flesh collider in this version: %s" % (kind, NOT_EXACT[kind])
    if kind in DENIED_MODIFIERS or not (kind in EXPLICIT_COLLIDER_FACTORS or kind in DEFORM_MODIFIERS
                                        or kind in TARGET_DEFORMS):
        return ("a %s modifier is not supported on a Flesh collider in this version (no proven topology bound for "
                "its private copy)" % kind)
    if free_profile_handles(modifier):
        return ("its custom Bevel profile has free or aligned handles, whose positions are not part of the "
                "collider's revision in this version")
    for field in foreign_ids(modifier):   # A texture is copied with the stage; a moving picture is not still.
        value = getattr(modifier, field)
        image = getattr(value, "image", None) if getattr(value, "bl_rna", None) is not None else None
        texture = "Texture" in getattr(getattr(value, "bl_rna", None), "identifier", "")
        if not texture or getattr(image, "source", "FILE") in {"SEQUENCE", "MOVIE"}:
            return ("its %s modifier reads %s, which the collider's private copy does not follow in this version"
                    % (kind, "a moving image" if texture else "a data-block other than a texture"))
    return None


def collider_modifier_factor(obj, modifier, subdivision_factor, bevel_factor, first=False, extents=None):
    """``(factor, replaced)``: how many times ``modifier`` (``collider_modifier_problem`` passed) can grow ``obj``'s
    loop-scale bound ``max(V, 2E, 4F, L)``, from the counts Blender builds, or the bound a Remesh can replace it with
    (``first``: no enabled modifier before it in the stack being charged). A Remesh can also pass its input through
    (MOD_remesh returns it when the grid fails), so the caller keeps the larger of the two. ``extents`` shares a
    Voxel Remesh's input extents within one pass. Refuses a setting past the bounded capability."""
    kind = modifier.type
    if kind == "REMESH":
        return 1, _remesh_bound(obj, modifier, first, {} if extents is None else extents)
    return _factor(obj, modifier, subdivision_factor, bevel_factor), None


def collider_stack_bound(obj, base, subdivision_factor, bevel_factor, limit, refuse):
    """``obj``'s collider bound from ``base``: the larger of the stacks Blender evaluates, the viewport stack (the
    stage) and the render stack (the live collider renders), each over its enabled modifiers in order (tk-flesh4
    MUST 2: a Remesh off in the viewport passes the Subdivision after it the whole input). ``refuse()`` past
    ``limit``."""
    extents, bounds = {}, []
    for visible in ("show_viewport", "show_render"):
        bound, first = base, True
        for modifier in obj.modifiers:
            if not getattr(modifier, visible, True):
                continue
            factor, replaced = collider_modifier_factor(obj, modifier, subdivision_factor, bevel_factor,
                                                        first=first, extents=extents)
            bound = max(bound, replaced if replaced is not None else 0) * factor
            first = False
            if bound > limit:
                refuse()
        bounds.append(bound)
    return max(bounds)


def virtual_deform(obj):
    """Whether Blender may deform ``obj``'s mesh before its first modifier with its parent (a virtual Armature,
    Lattice or Curve modifier: BKE_modifiers_get_virtual_modifierlist). RNA lists that parent mode only for Armature
    and Lattice parents, so a saved legacy Curve one reads as neither of the plain modes: anything else counts."""
    return (getattr(obj, "parent", None) is not None
            and getattr(obj, "parent_type", "OBJECT") not in {"OBJECT", "VERTEX", "VERTEX_3", "BONE"})


def _remesh_bound(obj, modifier, first, extents):
    """Voxel: <= 3 quads/cell over local extents padded by 4 cells per axis; octree: fixed ``2^depth`` grid."""
    import math
    from .refusal_codes import RefusalError
    name = obj.name[:64]
    if modifier.mode != "VOXEL":
        return 12 * (2 ** modifier.octree_depth + 1) ** 3
    if not first or virtual_deform(obj):
        raise RefusalError("FLESH collider %r: a Voxel Remesh after other modifiers (or after its parent deforms it) "
                           "is not supported in this version (its input's extents are not known before evaluation)"
                           % name, code="UNSUPPORTED")
    if not modifier.voxel_size > 0:
        raise RefusalError("FLESH collider %r: Remesh voxel size must be positive" % name, code="VALIDATION")
    if "box" not in extents:
        extents["box"] = _local_extents(obj)
    low, high = extents["box"]
    if low is None:
        return 0
    cells = 1
    for axis in range(3):
        cells *= math.ceil((high[axis] - low[axis]) / modifier.voxel_size) + 4
    return 12 * cells


def _coordinates(points):
    import numpy
    if hasattr(points, "foreach_get"):   # Blender's own float buffer, copied once.
        values = numpy.empty(len(points) * 3, dtype=numpy.float32)
        points.foreach_get("co", values)
        return values.reshape(-1, 3).astype(numpy.float64)
    return numpy.array([tuple(point.co) for point in points], dtype=numpy.float64).reshape(-1, 3)


def _vertex_group_weights(obj, name, count):
    """Blender's ``get_weights_array`` (key.cc:791): ``("full", None)`` when unnamed or missing on ``obj``;
    ``("weights", col)`` from vertex weights; ``("uniform_0_or_1", None)`` when named group exists with no vertex
    entries (dvert may be null -> 1 or empty -> 0); ``("hull", None)`` for stand-ins without ``vertex_groups``."""
    import numpy
    if not name:
        return "full", None
    groups = getattr(obj, "vertex_groups", None)
    if groups is None:
        return "hull", None
    group = (groups.get(name) if hasattr(groups, "get")
             else next((item for item in groups if getattr(item, "name", None) == name), None))
    if group is None:
        return "full", None
    group_index, weights, has_any = group.index, numpy.zeros(count, dtype=numpy.float64), False
    for index, vertex in enumerate(obj.data.vertices):
        for item in getattr(vertex, "groups", ()):
            has_any = True
            if item.group == group_index:
                weights[index] = item.weight
                break
    return ("weights", weights.reshape(-1, 1)) if has_any else ("uniform_0_or_1", None)


def _local_extents(obj):
    """``(low, high)`` per axis of the mesh a first Voxel Remesh receives in local space (key.cc), or ``(None, None)``.
    Applies actual vertex group weights and Blender's missing-group full-weight fallback (tk-flesh9 MUST 2)."""
    import numpy
    from .refusal_codes import RefusalError
    mesh = obj.data
    count = len(mesh.vertices)
    if not count:
        return None, None
    key = getattr(mesh, "shape_keys", None)
    blocks = list(getattr(key, "key_blocks", None) or ()) if key is not None else []
    if not blocks:
        low = high = _coordinates(mesh.vertices)
    elif getattr(obj, "show_only_shape_key", False):
        locked = getattr(obj, "active_shape_key", None)
        locked = key.reference_key if (locked is None or locked.mute) else locked
        points = _coordinates(locked.data)
        if getattr(locked, "vertex_group", "") and locked != key.reference_key:
            kind, weights = _vertex_group_weights(obj, locked.vertex_group, count)
            if kind == "full":
                low = high = points
            else:
                base = _coordinates(key.reference_key.data)
                if kind == "weights" and len(weights) == len(points):
                    low = high = base + weights * (points - base)
                elif kind == "uniform_0_or_1":
                    span = numpy.maximum(points.max(axis=0) - points.min(axis=0), base.max(axis=0) - base.min(axis=0))
                    return [0.0, 0.0, 0.0], span.tolist()
                else:
                    low, high = numpy.minimum(points, base), numpy.maximum(points, base)
        else:
            low = high = points
    elif not key.use_relative:
        if any(block.interpolation != "KEY_LINEAR" for block in blocks):
            raise RefusalError("FLESH collider %r: a Voxel Remesh over absolute shape keys with curved "
                               "interpolation is not supported in this version" % obj.name[:64], code="UNSUPPORTED")
        low = high = _coordinates(blocks[0].data)
        for block in blocks[1:]:
            points = _coordinates(block.data)
            low, high = numpy.minimum(low, points), numpy.maximum(high, points)
    else:
        reference = key.reference_key
        base = _coordinates(reference.data)
        low, high, uniform_terms, weight_cache = base.copy(), base.copy(), [], {}
        for block in blocks:
            if block == reference or block.mute or not block.value or block.relative_key is None:
                continue
            term = block.value * (_coordinates(block.data) - _coordinates(block.relative_key.data))
            vg_name = getattr(block, "vertex_group", "")
            if vg_name not in weight_cache:
                weight_cache[vg_name] = _vertex_group_weights(obj, vg_name, count)
            kind, weights = weight_cache[vg_name]
            if kind == "full" or (kind == "weights" and len(weights) == len(term)):
                delta = term if kind == "full" else weights * term
                low, high = low + delta, high + delta
            elif kind == "uniform_0_or_1":
                uniform_terms.append(term)
            else:
                low, high = low + numpy.minimum(term, 0.0), high + numpy.maximum(term, 0.0)
        if uniform_terms:
            delta = sum(uniform_terms)
            span = numpy.maximum(high.max(axis=0) - low.min(axis=0),
                                 (high + delta).max(axis=0) - (low + delta).min(axis=0))
            return [0.0, 0.0, 0.0], span.tolist()
    return low.min(axis=0).tolist(), high.max(axis=0).tolist()


def _factor(obj, modifier, subdivision_factor, bevel_factor):
    from .refusal_codes import RefusalError
    kind, name = modifier.type, obj.name[:64]
    if kind in FIXED_FACTORS:
        return FIXED_FACTORS[kind]
    if kind == "SCREW":   # MOD_screw: S = (steps + 1)·iterations − (iterations − 1), at least 2; V = Vin·S,
        steps = max(modifier.steps, modifier.render_steps)   # E <= (Vin + Ein)·S, F = Ein·(S − 1): <= 3·S·b.
        return 3 * max((steps + 1) * modifier.iterations - (modifier.iterations - 1), 2)
    if kind == "SUBSURF":   # Held at render size too: the live collider renders its render levels (A4).
        return (subdivision_factor(modifier.levels, modifier.render_levels)
                * 4 ** max(0, modifier.render_levels - modifier.levels))
    if kind == "DECIMATE":   # Collapse triangulates every face first (bmesh_decimate_collapse): 4.
        return 4 if modifier.decimate_type == "COLLAPSE" and modifier.ratio < 1.0 else 1
    if kind == "MIRROR":
        # Per mirrored axis: a bisect cuts each edge at most once (V <= V + E) and adds at most one cut edge per two
        # crossings of a face's boundary, whatever its shape (concave n-gons included): E <= 2E + L/2, F <= F + L/2,
        # L <= 3L + 2E, so every term stays within 4 times the bound; the mirror then doubles it (merge only removes).
        factor = 1
        for on, cut in zip(modifier.use_axis, modifier.use_bisect_axis):
            factor *= (2 * (4 if cut else 1)) if on else 1
        return factor
    if kind == "SOLIDIFY":   # Simple: two shells plus rim edges per vertex and faces per edge (4); Complex: 16.
        return 4 if getattr(modifier, "solidify_mode", "EXTRUDE") == "EXTRUDE" else 16
    if kind == "BEVEL":   # A custom profile is sampled at the same segment count; its points are fingerprinted.
        if modifier.segments > MAX_COLLIDER_BEVEL_SEGMENTS:
            raise RefusalError("FLESH collider %r: Bevel segments exceed the bounded native capability (up to %d)"
                               % (name, MAX_COLLIDER_BEVEL_SEGMENTS), code="LIMIT_EXCEEDED")
        return bevel_factor(modifier.segments,
                            (modifier.miter_outer, modifier.miter_inner) != ("MITER_SHARP", "MITER_SHARP"))
    if kind == "ARRAY":
        if getattr(modifier, "start_cap", None) is not None or getattr(modifier, "end_cap", None) is not None:
            raise RefusalError("FLESH collider %r: Array caps are not supported on a Flesh collider in this version"
                               % name, code="UNSUPPORTED")
        if modifier.fit_type != "FIXED_COUNT":
            raise RefusalError("FLESH collider %r: an Array fitted to a length or a curve is not supported on a Flesh "
                               "collider in this version" % name, code="UNSUPPORTED")
        if modifier.count > MAX_COLLIDER_ARRAY_COUNT:
            raise RefusalError("FLESH collider %r: Array count exceeds the bounded native capability (up to %d)"
                               % (name, MAX_COLLIDER_ARRAY_COUNT), code="LIMIT_EXCEEDED")
        return modifier.count
    return 1   # A deform type: the vertex count and topology stay the input's.


def curve_collider_work(obj):
    """Modifier-free Curve collider loop-scale mesh bound from spline positions, ring points, caps, and emitted fills."""
    from .refusal_codes import RefusalError
    data, name = obj.data, obj.name[:64]
    mode = getattr(data, "bevel_mode", "ROUND")
    profile = data.bevel_object if mode == "OBJECT" else None
    helpers = [helper for helper in (profile, data.taper_object) if helper is not None]
    unsupported = ("its modifiers" if len(obj.modifiers) else
                   "a profile bevel" if mode == "PROFILE" else
                   "a bevel or taper object that is not a modifier-free Curve"
                   if any(helper.type != "CURVE" or len(helper.modifiers) for helper in helpers) else None)
    fill_mode = getattr(data, "fill_mode", "NONE")
    two_d = getattr(data, "dimensions", "3D") == "2D" and fill_mode != "NONE"
    if unsupported:
        raise RefusalError("FLESH collider %r: a Curve collider with %s is not supported in this version"
                           % (name, unsupported), code="UNSUPPORTED")
    delaunay = getattr(data, "fill_solver", "CDT") != "SWEEP_LINE"
    fill_side = lambda outline: 12 * (outline + (outline * (outline - 1) // 2 if delaunay else 0))
    fill = lambda outline: 2 * fill_side(outline)
    if profile is not None:   # Its outline's samples are each ring's points (curve_bevel_make_from_object); a
        ring = max(1, sum(_spline_positions(profile.data, spline) for spline in profile.data.splines))   # taper
        swept = (getattr(profile.data, "extrude", 0.0) == 0.0 and getattr(profile.data, "bevel_depth", 0.0) == 0.0
                 and len(profile.data.splines) > 0)
    else:   # object scales the rings it makes without adding any (tk-flesh4 MUST 6).
        ring = 4 * (data.bevel_resolution + 1) + 2 if data.bevel_depth > 0 else (2 if data.extrude > 0 else 1)
        swept = data.bevel_depth != 0.0 or data.extrude != 0.0
    total, groups, cyclic_groups = 0, {}, {}
    for spline in data.splines:
        positions = _spline_positions(data, spline)
        group = getattr(spline, "material_index", 0)
        groups[group] = groups.get(group, 0) + positions
        if getattr(spline, "use_cyclic_u", False):
            cyclic_groups[group] = cyclic_groups.get(group, 0) + positions
        total += 4 * positions * (ring + 2) + 10 * ring + 8   # Caps: two ring n-gons and their corners (Fable).
        if profile is not None and getattr(data, "use_fill_caps", False) and not getattr(spline, "use_cyclic_u", False):
            # Fill Caps fills the profile's outlines at each end of an open path, each end its own fill (displist.cc
            # curve_to_displist), so a crossing profile is charged per end (review tk-flesh7 MUST 2).
            total += 2 * fill(ring)
    if two_d:
        if swept:
            # Sweep branch (displist.cc:170,247,1563): open profiles (and 2-sample cyclic Poly/Bezier -> DL_SEGM) fill.
            def _open_profile(s):
                if not getattr(s, "use_cyclic_u", False) or (getattr(s, "type", "") == "POLY" and len(s.points) == 2):
                    return True
                if getattr(s, "type", "") == "BEZIER" and len(s.bezier_points) == 2:
                    r0 = max(getattr(s, "resolution_u", 1), 1)
                    r = min(r0, getattr(profile.data, "render_resolution_u", 0) or r0)
                    a, b = s.bezier_points
                    return (1 if getattr(a, "handle_right_type", "") == "VECTOR" and getattr(b, "handle_left_type", "") == "VECTOR" else r) + (
                        1 if getattr(b, "handle_right_type", "") == "VECTOR" and getattr(a, "handle_left_type", "") == "VECTOR" else r) == 2
                return False
            open_parts = sum(_open_profile(s) for s in profile.data.splines) if profile is not None else 1
            sides = 2 if fill_mode == "BOTH" else (1 if fill_mode in ("FRONT", "BACK") else 0)
            if open_parts and sides:
                for outline in cyclic_groups.values():
                    total += sides * fill_side(open_parts * outline)
        else:
            for outline in groups.values():
                total += fill(outline)
    return total


def _spline_positions(data, spline):
    """The points Blender samples along a curve spline: a Bezier's or NURBS's points times the larger of its viewport
    and render resolutions (A4), plus one; a Poly's points."""
    points = len(spline.bezier_points) if spline.type == "BEZIER" else len(spline.points)
    if spline.type == "POLY":
        return points
    return points * max(spline.resolution_u, getattr(data, "render_resolution_u", 0) or 0, 1) + 1


def surface_collider_work(obj):
    """A modifier-free NURBS Surface collider's mesh bound: per spline a grid of ``nu × nv`` points (points times
    the resolution along each direction, plus one), quads between them: ``4·nu·nv + 2·(nu + nv) + 8``."""
    from .refusal_codes import RefusalError
    if len(obj.modifiers):
        raise RefusalError("FLESH collider %r: a Surface collider with modifiers is not supported in this version"
                           % obj.name[:64], code="UNSUPPORTED")
    total = 0
    for spline in obj.data.splines:
        data = obj.data   # Held at the larger of the viewport and render resolutions (A4).
        nu = spline.point_count_u * max(1, spline.resolution_u, getattr(data, "render_resolution_u", 0) or 0) + 1
        nv = spline.point_count_v * max(1, spline.resolution_v, getattr(data, "render_resolution_v", 0) or 0) + 1
        total += 4 * nu * nv + 2 * (nu + nv) + 8
    return total


def collider_scene_settings(scene):
    return tuple(getattr(scene.render, name) for name in EVALUATION_SETTINGS)


def scene_member_ids(scene, work):
    """The master's recursive object membership by ID, charged once per observation pass."""
    shared = getattr(work, "shared", None)
    key = ("flesh_scene_members", int(scene.session_uid))
    if shared is not None and key in shared:
        return shared[key]
    members = set()
    for obj in scene.objects:
        work.take(items=1)
        members.add(int(obj.session_uid))
    if shared is not None:
        shared[key] = members
    return members


def object_collection_pointers(obj):
    """The registered modifier, field and collection links in this stack, in order, with nulls omitted."""
    for modifier in obj.modifiers:
        for field in MODIFIER_OBJECT_COLLECTIONS.get(modifier.type, ()):
            collection = getattr(modifier, field, None)
            if collection is not None:
                yield modifier, field, collection


def collection_membership(root, take):
    """Ordered direct links of every descendant and the distinct objects they reach, bounded by ``take(items)``.

    The member order matches Blender's recursive collection walk. The links also distinguish edits that preserve
    the flat set, such as moving an object between two children or unlinking a redundant link.
    """
    rows, objects, pending = {}, {}, [root]
    while pending:
        collection = pending.pop()
        uid = int(collection.session_uid)
        if uid in rows:
            continue
        take(1)
        members, children = [], []
        for member in collection.objects:
            take(1)
            identity = int(member.session_uid)
            members.append(identity)
            objects.setdefault(identity, member)
        for child in collection.children:
            take(1)
            children.append(child)
        rows[uid] = (collection.name, tuple(members), tuple(int(child.session_uid) for child in children))
        pending.extend(reversed(children))
    return tuple(rows.items()), tuple(objects.values())


# Constraints that read what the scene names rather than a pointer of their own (constraint.cc): the active movie
# clip, the scene camera a Follow Track or Object Solver projects through, and the output size and aspect a 2D Follow
# Track crops or fits to. A private stage scene has none of them.
SCENE_DEFAULT_CONSTRAINTS = frozenset({"FOLLOW_TRACK", "OBJECT_SOLVER", "CAMERA_SOLVER"})


def scene_default_reads(obj):
    """The first of ``obj``'s constraints (object or bone) that reads the scene's active clip or camera, or None."""
    pose = getattr(obj, "pose", None)
    owners = [*getattr(obj, "constraints", ()),
              *(owner for bone in (getattr(pose, "bones", None) or ()) for owner in bone.constraints)]
    for constraint in owners:
        if constraint.type not in SCENE_DEFAULT_CONSTRAINTS:
            continue
        camera = constraint.type != "CAMERA_SOLVER" and getattr(constraint, "camera", None) is None
        # A 2D Follow Track that crops or fits reads the scene's output size and aspect (followtrack_fit_frame).
        frame = (constraint.type == "FOLLOW_TRACK" and not getattr(constraint, "use_3d_position", False)
                 and getattr(constraint, "frame_method", "STRETCH") != "STRETCH")
        if getattr(constraint, "use_active_clip", False) or camera or frame:
            return constraint
    return None


def collection_label(context, collection):
    """The live collection's public name, even for a staged reference copy."""
    binding = getattr(context, "collider_binding", None)
    if binding is not None and hasattr(collection, "get"):
        uid = collection.get("_angelo_stage_reference_uid")
        if uid is not None:
            for source, member_uid, _rows, _members in binding.memberships:
                if member_uid == uid:
                    return source
    extras = getattr(context, "extras", None)
    if extras is not None:
        from .stage_names import public
        return public(extras, collection.name)
    return collection.name


def budget_note(stack, shares, limit):
    """What a combined evaluation budget refusal adds when Flesh colliders take part (review tk-flesh8 MUST 6): each
    collection's share and what lowers it. Admission charges the stored Subdivision levels, so Simplify does not."""
    if not shares:
        return ""
    parts = ", ".join("%r %s" % (name[:64], format(work, ",")) for name, work in sorted(shares.items())[:4])
    return (" (the stack %s units and its Flesh colliders %s, of %s: lower the colliders' or the stack's "
            "Subdivision levels, remove colliders from the collection, or use a script)"
            % (format(stack, ","), parts, format(limit, ",")))


def contact_budget_note(total, shares, limit):
    """What a contact-work refusal adds (review tk-flesh9 MUST 4): contact charge, limit, contributing collections,
    and what lowers it."""
    parts = ", ".join("%r %s" % (name[:64], format(checks, ",")) for name, checks in sorted(shares.items())[:4])
    sources = (" from %s" % parts) if parts else ""
    return (" (%s checks%s, limit %s: lower the body's input density or Subdivision levels before Flesh, "
            "reduce the collider count in the collection, or use a script)"
            % (format(total, ","), sources, format(limit, ",")))


def record_contact_checks(contact_checks, flesh_checks, contact_shares, limit):
    """Accumulate Flesh contact checks and per-collection shares; refuse with recovery guidance past ``limit``."""
    from .refusal_codes import RefusalError
    if contact_checks is not None:
        contact_checks[0] += flesh_checks
        flesh_checks = contact_checks[0]
        if len(contact_checks) > 1:
            for cname, checks in contact_shares.items():
                contact_checks[1][cname] = contact_checks[1].get(cname, 0) + checks
            contact_shares = contact_checks[1]
    if flesh_checks > limit:
        raise RefusalError("FLESH contact exceeds the bounded collider checks"
                           + contact_budget_note(flesh_checks, contact_shares, limit), code="LIMIT_EXCEEDED")
