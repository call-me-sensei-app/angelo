# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative staged evaluation budgets and guarded graph updates.

Run these guards before any dependency-graph update and after topology edits.
Node bounds are recomputed from current upstream geometry, never reused as
a stale absolute estimate. Unknown stacks and pre-existing drivers fail closed.

The bound is loop-scale: ``max(V, 2E, 4F, L)`` of the mesh each modifier
passes on. Subdivision counts the viewport levels the stage evaluates (at most
3). Render levels (at most 6) and adaptive dicing are never evaluated by a
stage, a check or a solid or material view: Blender's own evaluation runs the
modifier at its viewport levels, and only a render reads the others. They are
held to a render-time ceiling instead: the staged bound times ``4^(render -
viewport)`` over every Subdivision modifier in the stack and its operands may
not pass ``MAX_RENDER_VERTICES`` (64 times the staged budget, the most the
earlier cap of 3 could leave), unless the object was already above it when it
was staged: then a program may edit or lower it but not raise it. A Bevel of
``s`` segments grows the bound at most
``(s + 1)^2 + 4`` times (strips, corner patches and odd-segment centre
polygons), ``3 (s + 1)^2 + 4`` with arc or patch miters (derived from the
miters' corner rebuild, ``bevel_factor``). Blender 5.2's worst cases over
primitives, Suzanne, every miter and affect mode and 1-8 segments measure
``(s + 1)^2 + 1/3``, ``(2s + 1)(s + 1)`` and ``7s^2/3 + 3s``. A
Boolean's result is estimated as both operands plus the smaller one for the cut
(Exact, Float and Manifold results measured at most 1.04 times both operands),
because a sound bound of its intersection curve before evaluation is quadratic
and refused every everyday cut on a subdivided mesh in recorded requests;
its evaluated result is held to the budget after the update instead
(``assert_evaluated``).
"""

from functools import partial
from .refusal_codes import RefusalError
from .action_catalog import geometry_node_work
from .action_context import _mesh, _counts, _require_subdivision, _check_counts
from .action_flesh_dependencies import (COLLIDER_KINDS, NON_GEOMETRY_OBJECTS, collider_modifier_problem,
                                        collider_stack_bound, collection_label, curve_collider_work,
                                        flesh_contact_checks, flesh_contact_checks_for_modifier, budget_note,
                                        free_profile_handles, record_contact_checks, surface_collider_work)
from .action_node_graphs import _node_parameters
from .action_schema_types import (MAX_EVALUATED_BONES, MAX_EVALUATED_VERTICES, MAX_RENDER_VERTICES,
                                  MAX_SUBDIVISION_LEVELS, MAX_SUBDIVISION_RENDER_LEVELS)
from .generic_settings import DEFORM_MODIFIERS
from .fracture_damage_spec import bounded_fracture_modifier_work
from .v330_modifier_budget import array_modifier_bound, boolean_modifier_bound, displace_modifier_bound

# Collider kinds with no sound pre-evaluation bound/fingerprint from Python without C++ (doc/angelo/flesh.rst).
UNBOUNDED_KINDS = {'FONT': ': a text\'s glyph outlines come from its font, unknown before evaluation',
                   'META': ': a metaball\'s surface comes from its whole family across objects'}
# Keep the one-collider workload admissible up to the evaluated vertex budget.
MAX_FLESH_CONTACT_CHECKS = flesh_contact_checks(MAX_EVALUATED_VERTICES, 1)
# These prefixes preserve mesh topology or have a proven loop-scale bound. Some other stack estimates
# (e.g. Boolean cuts) are only verified after evaluation, too late to bound Flesh's input in the same pass.
# The generators listed have proven factors below (Opus collider review R2: a sculpted or mirrored body).
FLESH_BOUNDED_PREFIX = (DEFORM_MODIFIERS - {'DECIMATE', 'WELD', 'MASK', 'BUILD', 'PARTICLE_SYSTEM'}
                        | {'SUBSURF', 'CURVE', 'SHRINKWRAP', 'MIRROR', 'MULTIRES', 'BEVEL', 'ARRAY', 'SOLIDIFY',
                           'TRIANGULATE'})
OBJECT_ONLY_MESH_EXEMPT_KINDS = frozenset({
    'transform', 'object_delete', 'object_rename', 'visibility_set', 'parent_set', 'collection_link', 'collection_manage',
    'object_shade', 'object_align', 'property_set', 'treegen_studio', 'material_assign', 'material_principled',
    'shader_nodes', 'material_pbr_preset', 'multi_object_property_edit', 'object_duplicate'})

def _mesh_limit_exempt(context, obj):
    if obj.type != 'MESH' or getattr(obj, 'modifiers', None) or not getattr(context, 'operations', None):
        return False
    refs = {r for m in ('objects', 'aliases') for r, s in (getattr(context, m, None) or {}).items() if s == obj}
    def _hits(op):
        p = op.get('parameters') if isinstance(op.get('parameters'), dict) else {}
        a = p.get('alias')
        return op.get('target') in refs or p.get('source') in refs or (isinstance(a, str) and f"${a.lstrip('$')}" in refs)
    matched = [op for op in context.operations if isinstance(op, dict) and _hits(op)]
    return bool(matched) and all(op.get('kind') in OBJECT_ONLY_MESH_EXEMPT_KINDS for op in matched)


def _modifier_bound(context, obj, extra=None, replacing=None, visiting=None, shape_override=None, render=None,
                    prospective=False, contact_checks=None):
    """The staged (viewport) bound of ``obj``'s stack; ``render`` collects its render-over-viewport factor.

    The outermost call holds the stack to the render-time ceiling. ``prospective``: the stack already holds an
    operation's new or reconfigured modifier. ``contact_checks`` can accumulate Flesh's checks across the stage;
    each directly staged object contributes its own modifiers once.
    """
    mesh = _mesh(context, obj, readonly=True)  # Counts only: linked copies may share the data.
    outermost, render = render is None, [1] if render is None else render
    visiting = set(visiting or ())
    if obj in visiting:
        raise RefusalError('Modifier dependencies cannot form a cycle', code='VALIDATION')
    visiting.add(obj)
    counts = shape_override or dict(_counts(mesh), loops=len(mesh.loops))
    bound = max(counts['vertices'], counts['edges'] * 2, counts['faces'] * 4, counts.get('loops', 0))
    particles = 0  # Particle points are separate geometry beside the mesh the stack passes on.
    shares, contact_shares = {}, {}   # BVH input & contact checks per collection (never multiplies with modifiers).
    flesh_checks, prefix_bounded, unobserved = 0, True, False
    entries = [(modifier.type, modifier) for modifier in obj.modifiers if modifier != replacing]
    if extra:
        entries.append((extra['type'], extra['settings']))
    for kind, settings in entries:
        is_dict = isinstance(settings, dict)
        if kind == 'SUBSURF':
            levels, rendered = ((settings['levels'], settings['render_levels']) if is_dict
                                else (settings.levels, settings.render_levels))
            bound *= _subdivision_factor(levels, rendered)  # The stage evaluates viewport levels only.
            render[0] *= 4 ** max(0, rendered - levels)
        elif kind == 'MIRROR':
            axes = settings['axes'] if is_dict else list(settings.use_axis)
            # A bisect splits faces along the plane first: 4 more per bisected axis (action_flesh_dependencies).
            bisect = (False,) * 3 if is_dict else getattr(settings, 'use_bisect_axis', (False,) * 3)
            cuts = sum(1 for on, cut in zip(axes, bisect) if on and cut)
            bound *= 2 ** sum(axes) * 4 ** cuts
        elif kind == 'SOLIDIFY':   # Simple: 4 (two shells, rims); Complex: 16 (MOD_solidify_nonmanifold).
            bound *= 4 if is_dict or getattr(settings, 'solidify_mode', 'EXTRUDE') == 'EXTRUDE' else 16
        elif kind == 'TRIANGULATE':   # Faces <= corners - 2F: every loop-scale term at most 4 times.
            bound *= 4
        elif kind == 'DECIMATE':   # Collapse triangulates every face first (bmesh_decimate_collapse).
            mode = settings.get('decimate_type', 'COLLAPSE') if is_dict else settings.decimate_type
            ratio = settings.get('ratio', 1.0) if is_dict else settings.ratio
            bound *= 4 if mode == 'COLLAPSE' and ratio < 1.0 else 1
        elif kind == 'BEVEL':
            segments = settings['segments'] if is_dict else settings.segments
            if segments > 8:
                raise RefusalError('Existing bevel exceeds the bounded native capability', code='LIMIT_EXCEEDED')
            mitered = ((settings.get('miter_outer', 'MITER_SHARP'), settings.get('miter_inner', 'MITER_SHARP'))
                       if is_dict else (settings.miter_outer, settings.miter_inner)) != ('MITER_SHARP', 'MITER_SHARP')
            bound *= bevel_factor(segments, mitered)
        elif kind == 'BOOLEAN':
            bound = boolean_modifier_bound(context, obj, settings, is_dict, bound, visiting, render, _modifier_bound)
        elif kind == 'NODES':
            ng = settings.node_group
            from .node_generic import mesh_area, tree_bound
            from .v330_live_gn_registry import verify_and_bound_live_gn
            area_fn = (lambda: mesh_area(mesh)) if (obj.modifiers and obj.modifiers[0] == settings) else None
            if (live := bounded_fracture_modifier_work(settings, bound)) is None:
                live = verify_and_bound_live_gn(context, obj, settings, bound, area_fn)
            if live is None:
                parameters = _node_parameters(context, ng)
                from .action_schemas import GEOMETRY_NODE_TYPES
                live = (tree_bound(ng, bound, area_fn, modifier=settings)
                        if any(n['type'] not in GEOMETRY_NODE_TYPES for n in parameters['nodes'])
                        else geometry_node_work(parameters, {'vertices': bound, 'edges': 0, 'faces': 0}))
            bound = context.node_bounds[ng] = live
        elif kind == 'ARRAY':
            bound = array_modifier_bound(context, obj, settings, is_dict, bound, visiting, render, _modifier_bound)
        elif kind == 'DISPLACE':
            displace_modifier_bound(context, settings, is_dict)
        elif kind == 'SCREW':
            steps = max(settings['steps'], settings['render_steps']) if is_dict else max(settings.steps, settings.render_steps)
            iterations = settings['iterations'] if is_dict else settings.iterations
            if not is_dict and settings.object is not None:
                context.assert_staged(settings.object)
            bound *= 3 * max((steps + 1) * iterations - (iterations - 1), 2)   # MOD_screw: V, E and F per step.
        elif kind == 'SHRINKWRAP':
            targets = [context.resolve(settings['target'])] if is_dict else [settings.target, settings.auxiliary_target]
            for target in targets:
                if target is not None:
                    context.assert_staged(target)
                    # Building the target's lookup tree is linear in its evaluated size.
                    bound += (_modifier_bound(context, target, visiting=visiting, render=render)
                              if target.type == 'MESH' else 0)
        elif kind == 'REMESH':
            mode = settings['mode'] if is_dict else settings.mode
            if mode == 'VOXEL':
                # Surface voxels of the evaluated bounds: at most 6 faces of (extent / size)^2 cells.
                size = settings['voxel_size'] if is_dict else settings.voxel_size
                extent = max(max(obj.dimensions), .000001) * 2
                cells = (extent / max(size, .000001)) ** 2 * 6
                if cells > MAX_EVALUATED_VERTICES:
                    raise RefusalError('Remesh voxel size is too small for the bounded native capability', code='LIMIT_EXCEEDED')
                bound = max(bound, int(cells))
            else:
                depth = settings['octree_depth'] if is_dict else settings.octree_depth
                bound = max(bound, 6 * 4 ** depth)
        elif kind == 'PARTICLE_SYSTEM' and not is_dict:
            from .action_particles import modifier_points
            particles += modifier_points(context, obj, settings,
                                         lambda target: _modifier_bound(context, target, visiting=visiting,
                                                                        render=render))
        elif kind == 'FLESH':
            if unobserved:   # Review tk-flesh5 MUST 8: Flesh's input could change under the same observed revision.
                raise RefusalError('FLESH needs an observed input: a custom Bevel profile before it has free or '
                                   'aligned handles, whose positions are not part of the body\'s revision in this '
                                   'version (set them to Auto or Vector)', code='UNSUPPORTED')
            if not is_dict and settings.collection is not None:
                members_for = getattr(context, 'flesh_members', None)
                members = tuple(members_for(obj, settings) if members_for is not None else settings.collection.all_objects)
                topology, count = flesh_collider_work(members)
                cname = collection_label(context, settings.collection)
                shares[cname] = shares.get(cname, 0) + topology
                if count:
                    if not prefix_bounded:
                        raise RefusalError('FLESH contact needs a bounded body modifier stack', code='UNSUPPORTED')
                    checks = flesh_contact_checks_for_modifier(obj, settings, members, bound, count)
                    flesh_checks += checks
                    contact_shares[cname] = contact_shares.get(cname, 0) + checks
        elif kind == 'CURVE':
            curve = context.resolve(settings['object']) if is_dict else settings.object
            if curve is not None:
                context.assert_staged(curve)
        elif not is_dict and kind not in {'ARMATURE', 'SMOOTH', 'LAPLACIANSMOOTH', 'WEIGHTED_NORMAL', 'NORMAL_EDIT',
                                          'DISPLACE', 'TRIANGULATE', 'DECIMATE', 'WELD'}:
            # Any other type: its object dependencies are staged and its factor is known, or it fails closed.
            from .generic_settings import DENIED_MODIFIERS, bound_factor, object_pointers
            if kind in DENIED_MODIFIERS:
                raise RefusalError('Existing modifier topology is outside the bounded native capability: ' + kind, code='UNSUPPORTED')
            for target in object_pointers(settings):
                context.assert_staged(target)
                if target.type == 'MESH' and target != obj:
                    bound += _modifier_bound(context, target, visiting=visiting, render=render)  # Lookups read it.
            bound *= bound_factor(kind, settings)
        elif is_dict and kind not in {'ARMATURE', 'SMOOTH', 'LAPLACIANSMOOTH', 'WEIGHTED_NORMAL', 'NORMAL_EDIT',
                                      'DISPLACE', 'TRIANGULATE', 'DECIMATE', 'WELD'}:
            raise RefusalError('Existing modifier topology is outside the bounded native capability', code='UNSUPPORTED')
        if bound + particles + sum(shares.values()) > MAX_EVALUATED_VERTICES:
            raise RefusalError('Modifier stack exceeds the conservative evaluated topology budget'
                               + budget_note(bound + particles, shares, MAX_EVALUATED_VERTICES), code='LIMIT_EXCEEDED')
        prefix_bounded = prefix_bounded and kind in FLESH_BOUNDED_PREFIX
        unobserved = unobserved or (not is_dict and free_profile_handles(settings))
    record_contact_checks(contact_checks, flesh_checks, contact_shares, MAX_FLESH_CONTACT_CHECKS)
    if outermost and render[0] > 1:
        _hold_render_bound(context, obj, bound * render[0], extra is None and replacing is None and not prospective)
    return bound


def _subdivision_factor(levels, rendered):
    if levels > MAX_SUBDIVISION_LEVELS or rendered > MAX_SUBDIVISION_RENDER_LEVELS:
        raise RefusalError('Existing subdivision exceeds the bounded native capability (viewport levels up '
                           'to %d, render levels up to %d)' % (MAX_SUBDIVISION_LEVELS, MAX_SUBDIVISION_RENDER_LEVELS),
                           code='LIMIT_EXCEEDED')
    _require_subdivision(max(levels, rendered))
    return 4 ** levels


def _mesh_work(mesh):
    return max(len(mesh.vertices), 2 * len(mesh.edges), 4 * len(mesh.polygons), len(mesh.loops))

def flesh_collider_work(objects, depsgraph=None):
    """Total BVH input in staged mesh loop-scale units, and the number of mesh colliders.

    Before evaluation charge a proven bound. After evaluation count actual faces and corners, including the
    triangles in n-gons that four times the face count alone would miss. Each collider builds its own BVH.
    """
    total, count = 0, 0
    for obj in objects:
        if obj.type not in COLLIDER_KINDS:   # What MOD_flesh never presses with (an Empty, an armature, a volume).
            continue
        if obj.type in ('CURVE', 'SURFACE') and depsgraph is None:   # Charged as the mesh it evaluates to.
            work = curve_collider_work(obj) if obj.type == 'CURVE' else surface_collider_work(obj)
            total, count = total + work, count + 1
            if total > MAX_EVALUATED_VERTICES:
                raise RefusalError('FLESH collider BVHs exceed the evaluated topology budget (%r)' % obj.name[:64],
                                   code='LIMIT_EXCEEDED')
            continue
        problem = ('a %s collider is not supported in this version (only meshes, curves and surfaces%s)'
                   % (obj.type, UNBOUNDED_KINDS.get(obj.type, '')) if obj.type not in ('MESH', 'CURVE', 'SURFACE')
                   else next(filter(None, map(collider_modifier_problem, obj.modifiers)), None))
        if problem:
            raise RefusalError('FLESH collider %r needs a mesh with bounded topology: %s' % (obj.name[:64], problem),
                               code='UNSUPPORTED')
        if obj.type in ('CURVE', 'SURFACE'):   # Evaluated: the mesh Blender built.
            evaluated = obj.evaluated_get(depsgraph).to_mesh()
            try:
                total, count = total + _mesh_work(evaluated), count + 1
            finally:
                obj.evaluated_get(depsgraph).to_mesh_clear()
            if total > MAX_EVALUATED_VERTICES:
                raise RefusalError('FLESH collider BVHs exceed the evaluated topology budget', code='LIMIT_EXCEEDED')
            continue
        mesh = obj.data if depsgraph is None else obj.evaluated_get(depsgraph).data
        bound = _mesh_work(mesh)
        if depsgraph is None:
            _check_counts(len(mesh.vertices), len(mesh.edges), len(mesh.polygons))
            bound = collider_stack_bound(obj, bound, _subdivision_factor, bevel_factor, MAX_EVALUATED_VERTICES,
                                         partial(_over_budget, 'FLESH collider BVHs', obj))
        total += bound
        count += 1
        if total > MAX_EVALUATED_VERTICES:
            raise RefusalError('FLESH collider BVHs exceed the evaluated topology budget', code='LIMIT_EXCEEDED')
    return total, count


def _over_budget(what, obj):
    raise RefusalError('%s exceed the evaluated topology budget (%r)' % (what, obj.name[:64]), code='LIMIT_EXCEEDED')


def flesh_dependency_work(objects, colliders=0):
    """What the colliders' dependencies (a target mesh, a lattice, an armature, a pivot) cost to evaluate in the
    stage, added to the colliders' own ``colliders`` work against the same budget: a mesh by its own stack under the
    collider rule, a curve or surface as the mesh it becomes, lattice points, bones; an Empty nothing."""
    total = colliders
    for obj in objects:
        name = obj.name[:64]
        if obj.type == 'MESH':
            problem = next(filter(None, map(collider_modifier_problem, obj.modifiers)), None)
            if problem:
                raise RefusalError('FLESH collider dependency %r: %s' % (name, problem), code='UNSUPPORTED')
            total += collider_stack_bound(obj, _mesh_work(obj.data), _subdivision_factor, bevel_factor,
                                          MAX_EVALUATED_VERTICES, partial(_over_budget, 'FLESH collider BVHs and '
                                                                          'what they read', obj))
        elif obj.type == 'CURVE':
            total += curve_collider_work(obj)
        elif obj.type == 'SURFACE':
            total += surface_collider_work(obj)
        elif obj.type == 'LATTICE':
            total += obj.data.points_u * obj.data.points_v * obj.data.points_w
        elif obj.type == 'ARMATURE':
            total += len(obj.data.bones)
        elif obj.type not in NON_GEOMETRY_OBJECTS:
            raise RefusalError('FLESH collider dependency %r: a %s is not supported in this version' % (name, obj.type),
                               code='UNSUPPORTED')
        if total > MAX_EVALUATED_VERTICES:
            raise RefusalError('FLESH collider BVHs and what they read exceed the evaluated topology budget (%r)'
                               % name, code='LIMIT_EXCEEDED')
    return total


def _hold_render_bound(context, obj, value, existing):
    """Refuse a render-time bound above the ceiling, unless the staged object already had one at least as large.

    ``existing``: the bound of the stack as it is (no prospective modifier), which a stage records the
    first time it sees the object. Binding a live object (no staged context) records nothing and refuses
    nothing: a stage never evaluates render levels.
    """
    baselines = getattr(context, 'render_baselines', None)
    if baselines is None:
        return
    baseline = baselines.setdefault(obj, value) if existing else baselines.get(obj, 0)
    if value > max(MAX_RENDER_VERTICES, baseline):
        raise RefusalError('Subdivision render levels exceed the render-time topology budget: about %d elements at '
                           'render time (limit %d); lower render_levels or the mesh density, or use adaptive '
                           'subdivision with low render levels' % (value, max(MAX_RENDER_VERTICES, baseline)),
                           code='LIMIT_EXCEEDED')

def render_factor(obj):
    """How many times ``obj``'s own Subdivision modifiers grow its staged bound at render time."""
    factor = 1
    for modifier in obj.modifiers:
        if modifier.type == 'SUBSURF': factor *= 4 ** max(0, modifier.render_levels - modifier.levels)
    return factor

def bevel_factor(segments, mitered=False):
    """How many times a Bevel of ``segments`` can grow the loop-scale bound (module docstring). Arc and patch miters
    add up to ``2·b_v + 1`` boundary vertices and ``s`` loops per rebuilt corner (bmesh_bevel): the derived ceiling
    is ``3(s + 1)² + 4`` (Fable collider review Q2), above the measured ``(2s + 1)(s + 1)`` and ``7s²/3 + 3s`` (Opus)
    at every segment count; ``2(s + 1)² + 4`` undercharged from 6 segments."""
    if not mitered: return (segments + 1) ** 2 + 4
    return 3 * (segments + 1) ** 2 + 4

def assert_evaluated(depsgraph, objects):
    """After an update: check Boolean results and the evaluated mesh inputs to Flesh's BVHs."""
    for obj in objects:
        if obj.type != 'MESH':
            continue
        boolean, collections = False, []
        for modifier in obj.modifiers:
            if modifier.type == 'BOOLEAN' and modifier.show_viewport:
                boolean = True
            elif modifier.type == 'FLESH' and modifier.show_viewport and modifier.collection is not None:
                collections.append(modifier.collection)
        if not (boolean or collections):
            continue
        body_work = _mesh_work(obj.evaluated_get(depsgraph).data)
        if boolean and body_work > MAX_EVALUATED_VERTICES:
            raise RefusalError('Boolean result exceeds the evaluated topology budget', code='LIMIT_EXCEEDED')
        if collections:
            work = sum(flesh_collider_work(collection.all_objects, depsgraph)[0] for collection in collections)
            if work + body_work > MAX_EVALUATED_VERTICES:
                raise RefusalError('FLESH body and collider BVHs exceed the evaluated topology budget', code='LIMIT_EXCEEDED')


def assert_evaluation_budget(context, obj, drivers=True, *, contact_checks=None):
    """Fail closed BEFORE any depsgraph update, including transform/UV programs.

    ``drivers``: also scan every staged datablock for drivers. That scan does
    not depend on ``obj``, so a caller checking every staged object asks for it
    once (``assert_stage_budgets``) so a pass over the stage stays linear.

    Call for every staged input/dependency after copying but before linking an
    evaluated view layer or finish_stage. Existing ARRAY/REMESH/unknown node
    graphs and too-large stacks are rejected without evaluating them. Call
    again after each operation; node graphs are rebound to current upstream
    geometry rather than trusting an absolute bound from their creation.
    """
    context.assert_staged(obj)
    if drivers:
        assert_staged_drivers(context)
    if obj.type == 'MESH':
        if _mesh_limit_exempt(context, obj):
            getattr(context, 'require_owned', context.require_private)(obj.data)
            return 0
        return _modifier_bound(context, obj, contact_checks=contact_checks)
    if obj.type == 'ARMATURE' and len(obj.data.bones) > MAX_EVALUATED_BONES:
        raise RefusalError('Existing armature exceeds the bounded evaluation budget', code='LIMIT_EXCEEDED')
    if obj.type == 'GREASEPENCIL' and len(obj.modifiers):
        if all(modifier.type == 'LINEART' for modifier in obj.modifiers):
            total = 0
            for modifier in obj.modifiers:
                if modifier.source_type == 'OBJECT':
                    src = modifier.source_object
                    if src is None:
                        raise RefusalError('Line Art OBJECT modifier requires a valid source_object', code='VALIDATION')
                    if src not in context.owned_ids or src.type != 'MESH':
                        raise RefusalError('Line Art source_object must be a staged mesh in this program',
                                           code='UNSUPPORTED')
                    try:
                        context.assert_staged(src)
                    except RefusalError as err:
                        raise RefusalError(str(err), code='UNSUPPORTED') from None
                    total += _modifier_bound(context, src)
                elif modifier.source_type in ('COLLECTION', 'SCENE'):
                    for member in context.collection.objects:
                        if member.type == 'MESH' and member in context.owned_ids:
                            total += _modifier_bound(context, member)
                else:
                    raise RefusalError(f'Unsupported Line Art source_type: {modifier.source_type!r}', code='UNSUPPORTED')
            if total > MAX_EVALUATED_VERTICES:
                raise RefusalError('Line Art evaluated source geometry exceeds the bounded work limit',
                                   code='LIMIT_EXCEEDED')
            return total
        raise RefusalError('Existing Grease Pencil or hair-curve modifiers are outside the bounded native capability',
                           code='UNSUPPORTED')
    if obj.type == 'CURVES' and len(obj.modifiers):
        from .studios.hair_dynamics.bake import verified_curves_modifier_budget
        return verified_curves_modifier_budget(obj, MAX_EVALUATED_VERTICES)
    return 0

def assert_staged_drivers(context):
    """Before any evaluation: every driver on every ID the stage owns (and the node tree each embeds) is native and
    reaches only what the stage may evaluate (driver_rules.stage_problem), else refused. It reads every owned ID
    whatever is staged, a World or scene settings with no object included."""
    from .driver_rules import stage_problem, stage_refusal
    inside = stage_reach(context)
    for block in context.owned_ids:
        for holder in (block, getattr(block, 'node_tree', None)):
            animation = getattr(holder, 'animation_data', None)
            for curve in animation.drivers if animation is not None else ():
                found, named = stage_problem(curve, holder, inside)
                if found is not None:  # Python, or data the stage does not own: never evaluated (driver_rules).
                    raise RefusalError(stage_refusal(found, holder, curve, named, context), code='UNSUPPORTED')


def stage_reach(context):
    """What a staged driver may reach (``driver_rules.stage_problem``): an ID the stage owns, or one it embeds.

    The stage's depsgraph builds every ID a driver's targets name and every ID their paths cross, and writes their
    evaluated animation back to the originals, so a driver reaching a live ID refuses before the first evaluation.
    With the stage-links routes (``stage_links.available()``: every link of a staged ID names its staged or reference
    copy, and ``stage_routes.check`` refuses before every evaluation a driver read that crosses anything but owned,
    live or borrowed data, a driver-reached scene, and a destination outside the stage: ``stage_paths``), that check
    decides, and this one defers to it. Without them it is the defence, fail-closed."""
    try:
        from . import stage_links, stage_routes  # noqa: F401  Both, or neither: the routes ship together.
    except ImportError:
        stage_links = None
    if stage_links is not None and stage_links.available():
        return lambda block: True
    owned = set()
    for block in context.owned_ids:
        owned.add(int(block.session_uid))
        tree = getattr(block, 'node_tree', None)
        if tree is not None and getattr(tree, 'is_embedded_data', False):
            owned.add(int(tree.session_uid))
    return lambda block: int(block.session_uid) in owned


def assert_stage_budgets(context):
    """``assert_evaluation_budget`` for every staged object, with one driver scan of every owned ID.

    The pass reads the stage collection once and changes nothing, so membership
    is answered from that snapshot instead of one collection lookup per object.
    """
    from .stage_borrowing import assert_unanimated
    assert_unanimated(context)  # Live materials the stage reads in place: still unanimated, so never evaluated.
    binding = getattr(context, 'collider_binding', None)
    if binding is not None and binding.roots:
        # Reference meshes already belong to the private scene before an operation assigns a Flesh pointer.
        flesh_collider_work({obj for collection in context.collection.children for obj in collection.objects})
    staged_objects = list(context.collection.objects)
    context.members = {int(staged.session_uid) for staged in staged_objects}
    contact_checks = [0, {}]
    try:
        assert_staged_drivers(context)   # Once, and also for a stage that holds no object (a World edit).
        for staged in staged_objects:
            assert_evaluation_budget(context, staged, drivers=False, contact_checks=contact_checks)
    finally:
        context.members = None


def _update_stage(context):
    if getattr(context, 'is_live_card', False):
        context.view_layer.update()
        return
    # Some context-sensitive native kernels require a current view layer. Do not evaluate *any*
    # staged input before every stack/dependency is bounded.
    from .exact_fence import end
    end()
    assert_stage_budgets(context)
    from .kept_values import kept_update
    from . import stage_routes
    stage_routes.guarded(context, lambda: kept_update(context, context.view_layer.update))
    assert_evaluated(context.view_layer.depsgraph, context.collection.objects)
