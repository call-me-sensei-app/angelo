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
# Conservative weight for cheap AABB rejections (inside_bounds / segment box test, 6 float compares)
# versus heavy BVH queries (BLI_bvhtree_find_nearest / BLI_bvhtree_ray_cast): 16 box rejects = 1 check.
AABB_CHECK_DIVISOR = 16


def flesh_contact_checks(vertices, colliders):
    """Bound the per-collider tests and spatial queries, including failed exits."""
    exit_steps = EXIT_STEPS_PER_COLLIDER * colliders + EXIT_EXTRA_STEPS
    checks_per_collider = (CONTACT_PASS_SCANS + exit_steps * EXIT_SCANS_PER_STEP
                           + FALLBACK_NEAREST_PER_COLLIDER + FALLBACK_SCANS_PER_COLLIDER * colliders)
    return vertices * colliders * checks_per_collider


def flesh_contact_checks_culled(vertices, total_colliders, pass1_colliders,
                                blocking_colliders=None, pass3_colliders=None):
    """Per-collider AABB culling-aware contact charge bound matching ``MOD_flesh.cc``'s ``deform_contact``.

    * When ``pass1_colliders == 0`` (no collider overlaps Pass 1's expanded body AABB): Pass 1 rejects every
      collider at ``inside_bounds`` (0 BVH queries), ``contact`` is empty, and Passes 2 & 3 never execute.
      Charges ``vertices * total_colliders`` (linear in collider count).
    * When ``pass1_colliders > 0``: charges full weight (1) for every possible BVH query (``pass1_colliders``
      in Pass 1, ``blocking_colliders`` in Pass 3 entry and fallback outer, ``pass3_colliders`` in Pass 3
      exit rays/clearance and fallback ``judge_clearance``) plus ``ceil(aabb_rejects / AABB_CHECK_DIVISOR)``
      for every AABB rejection loop iteration across Passes 1, 2 and 3.
    * When all colliders can overlap in every pass (or bounds are statically unprovable), reduces exactly to
      ``flesh_contact_checks(vertices, total_colliders)``.
    """
    if total_colliders <= 0 or vertices <= 0:
        return 0
    k1 = max(0, min(pass1_colliders, total_colliders))
    if k1 == 0:
        return vertices * total_colliders
    kb = total_colliders if blocking_colliders is None else max(k1, min(blocking_colliders, total_colliders))
    k3 = total_colliders if pass3_colliders is None else max(kb, min(pass3_colliders, total_colliders))
    if k1 == total_colliders and kb == total_colliders and k3 == total_colliders:
        return flesh_contact_checks(vertices, total_colliders)
    exit_steps = EXIT_STEPS_PER_COLLIDER * total_colliders + EXIT_EXTRA_STEPS
    bvh_per_vertex = (
        k1
        + kb
        + exit_steps * EXIT_SCANS_PER_STEP * k3
        + kb * (FALLBACK_NEAREST_PER_COLLIDER + FALLBACK_SCANS_PER_COLLIDER * k3)
    )
    aabb_per_vertex = (
        (total_colliders - k1)
        + total_colliders
        + (total_colliders - kb)
        + exit_steps * EXIT_SCANS_PER_STEP * (total_colliders - k3)
        + (total_colliders - kb)
        + kb * (total_colliders - k3)
    )
    culled_cost = (aabb_per_vertex + AABB_CHECK_DIVISOR - 1) // AABB_CHECK_DIVISOR
    return min(flesh_contact_checks(vertices, total_colliders),
               vertices * (bvh_per_vertex + culled_cost))


def flesh_contact_checks_for_modifier(body, modifier, members, vertices, count):
    """Compute the culling-aware contact charge for ``body``'s ``modifier`` against ``members``."""
    if count <= 0 or vertices <= 0:
        return 0
    from .flesh_bounds import classify_flesh_colliders
    total, k1, kb, k3 = classify_flesh_colliders(body, modifier, members, COLLIDER_KINDS)
    if total <= 0:
        return 0
    return flesh_contact_checks_culled(vertices, total, k1, kb, k3)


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


def collider_modifier_factor(obj, modifier, subdivision_factor, bevel_factor, first=False, extents=None,
                             *, box=None, exact=False):
    """``(factor, replaced)``: how many times ``modifier`` (``collider_modifier_problem`` passed) can grow ``obj``'s
    loop-scale bound ``max(V, 2E, 4F, L)``, from the counts Blender builds, or the bound a Remesh can replace it with
    (``first``: no enabled modifier before it in the stack being charged). A Remesh can also pass its input through
    (MOD_remesh returns it when the grid fails), so the caller keeps the larger of the two. ``extents`` shares a
    Voxel Remesh's input extents within one pass. ``box``/``exact`` carry propagated local-space extents from earlier
    modifiers when available. Refuses a setting past the bounded capability."""
    kind = modifier.type
    if kind == "REMESH":
        return 1, _remesh_bound(obj, modifier, first, {} if extents is None else extents, box=box)
    return _factor(obj, modifier, subdivision_factor, bevel_factor, first=first, extents=extents,
                   box=box, exact=exact), None


def _stack_needs_extents(obj):
    for mod in obj.modifiers:
        if not (getattr(mod, "show_viewport", True) or getattr(mod, "show_render", True)):
            continue
        if mod.type == "REMESH" and getattr(mod, "mode", "VOXEL") == "VOXEL":
            return True
        if mod.type == "ARRAY" and getattr(mod, "fit_type", "FIXED_COUNT") != "FIXED_COUNT":
            return True
    return False


def collider_stack_bound(obj, base, subdivision_factor, bevel_factor, limit, refuse):
    """``obj``'s collider bound from ``base``: the larger of the stacks Blender evaluates, the viewport stack (the
    stage) and the render stack (the live collider renders), each over its enabled modifiers in order (tk-flesh4
    MUST 2: a Remesh off in the viewport passes the Subdivision after it the whole input). ``refuse()`` past
    ``limit``."""
    from .flesh_bounds import EMPTY, local_mesh_extents, propagate_modifier_box, world_matrix

    extents, bounds = {}, []
    track_box = _stack_needs_extents(obj)
    base_box, base_exact, obj_world = None, False, None
    if track_box and not virtual_deform(obj):
        has_voxel = any(m.type == "REMESH" and getattr(m, "mode", "VOXEL") == "VOXEL"
                        and (getattr(m, "show_viewport", True) or getattr(m, "show_render", True))
                        for m in obj.modifiers)
        base_box, base_exact = local_mesh_extents(obj, strict_keys=has_voxel)
        obj_world = world_matrix(obj)
    for visible in ("show_viewport", "show_render"):
        bound, first = base, True
        cur_box, cur_exact = base_box, base_exact
        for modifier in getattr(obj, "modifiers", None) or ():
            if not getattr(modifier, visible, True):
                continue
            factor, replaced = collider_modifier_factor(
                obj, modifier, subdivision_factor, bevel_factor,
                first=first, extents=extents, box=cur_box, exact=cur_exact)
            bound = max(bound, replaced if replaced is not None else 0) * factor
            if track_box and cur_box is not None:
                if modifier.type == "REMESH":
                    cur_box, cur_exact = None, False
                elif modifier.type == "ARRAY":
                    cur_box, cur_exact = propagate_modifier_box(
                        obj, modifier, cur_box, cur_exact, obj_world=obj_world, array_count=factor)
                else:
                    cur_box, cur_exact = propagate_modifier_box(
                        obj, modifier, cur_box, cur_exact, obj_world=obj_world)
            elif track_box and cur_box == EMPTY:
                pass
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


def _remesh_bound(obj, modifier, first, extents, *, box=None):
    """Voxel: <= 3 quads/cell over local extents padded by 4 cells per axis; octree: fixed ``2^depth`` grid.

    Admits Voxel Remesh as the first enabled modifier OR after an extent-bounded modifier prefix (e.g. Mirror,
    Subdivision Surface, pure-translation Array, Triangulate, Edge Split, Decimate UNSUBDIV/DISSOLVE, Weld, Mask,
    Build, Smooth with factor in [0, 1]); refuses after extent-unbounded modifiers or virtual parent deformation.
    """
    import math
    from .flesh_bounds import EMPTY
    from .refusal_codes import RefusalError
    name = obj.name[:64]
    if modifier.mode != "VOXEL":
        depth = int(modifier.octree_depth)
        if depth < 0:
            raise RefusalError("FLESH collider %r: Remesh octree depth must be non-negative" % name, code="VALIDATION")
        if depth > 20:
            raise RefusalError("FLESH collider %r: Remesh octree depth exceeds the bounded native capability" % name,
                               code="LIMIT_EXCEEDED")
        return 12 * (2 ** depth + 1) ** 3
    if virtual_deform(obj) or (not first and box is None):
        raise RefusalError("FLESH collider %r: a Voxel Remesh after other modifiers (or after its parent deforms it) "
                           "is not supported in this version (its input's extents are not known before evaluation)"
                           % name, code="UNSUPPORTED")
    voxel_size = getattr(modifier, "voxel_size", 0.0)
    if (not isinstance(voxel_size, (int, float)) or isinstance(voxel_size, bool)
            or not math.isfinite(voxel_size) or voxel_size <= 0.0):
        raise RefusalError("FLESH collider %r: Remesh voxel size must be a finite positive number" % name,
                           code="VALIDATION")
    voxel_size = float(voxel_size)
    if first:
        if "box" not in extents:
            extents["box"] = _local_extents(obj)
        low, high = extents["box"]
    elif box == EMPTY:
        low, high = None, None
    else:
        low, high = box
    if low is None:
        return 0
    cells = 1
    for axis in range(3):
        lo_a, hi_a = float(low[axis]), float(high[axis])
        if not (math.isfinite(lo_a) and math.isfinite(hi_a)):
            raise RefusalError("FLESH collider %r: Remesh input extents are not finite" % name, code="VALIDATION")
        span = hi_a - lo_a
        if not math.isfinite(span) or span < 0.0:
            raise RefusalError("FLESH collider %r: Remesh input extents are not finite" % name, code="VALIDATION")
        try:
            ratio = span / voxel_size
        except OverflowError as err:
            raise RefusalError("FLESH collider %r: Remesh voxel size is too small to bound safely" % name,
                               code="LIMIT_EXCEEDED") from err
        if not math.isfinite(ratio) or ratio > 1e9:
            raise RefusalError("FLESH collider %r: Remesh voxel count exceeds the bounded native capability" % name,
                               code="LIMIT_EXCEEDED")
        cells *= math.ceil(ratio) + 4
    return 12 * cells


from .action_flesh_extents import (
    _coordinates, _local_extents, _spline_positions, _vertex_group_weights,
    curve_collider_work, surface_collider_work,
)


def _factor(obj, modifier, subdivision_factor, bevel_factor, *, first=False, extents=None, box=None, exact=False):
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
        from .flesh_bounds import array_count_bound, local_mesh_extents
        if modifier.fit_type != "FIXED_COUNT" and box is None and first and not virtual_deform(obj):
            box, exact = local_mesh_extents(obj, strict_keys=False)
        return array_count_bound(obj, modifier, box, exact)
    return 1   # A deform type: the vertex count and topology stay the input's.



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
    for modifier in getattr(obj, "modifiers", None) or ():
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
