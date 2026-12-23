# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive modifier add/configure, remove, move and apply kernels.

Typed types write the settings a call states and keep every other (a new
modifier: Blender's defaults; ``action_schemas.SETTINGS_NOTE``); any other type
of this build writes RNA-checked settings through ``generic_settings``. All
operands resolve through the staged context; topology is budgeted before any
evaluation, and a refused typed step leaves the stack as it was."""

from .action_budget import _modifier_bound, render_factor
from .action_context import _mesh, _readback
from .action_schema_types import adaptive_values
from .refusal_codes import RefusalError, refusal_code, refusal_details


def _configure_modifier(context, obj, modifier, kind, settings):
    """Write the settings the call states, and only those (action_schemas.SETTINGS_NOTE).

    Every other setting keeps its value: on a new modifier, Blender's own default.
    A typed setting writes the RNA property ``MODIFIER_RNA_NAMES`` names (its own
    name otherwise), and ``also_writes`` the properties it implies. Each written
    value is read back.
    """
    from .action_schemas import MODIFIER_RNA_NAMES, also_writes
    renamed, implied, written = MODIFIER_RNA_NAMES.get(kind, {}), also_writes(kind, settings), {}
    if kind == 'MIRROR' and (settings.get('mirror_object') is not None or settings.get('clear')):
        origin = None if settings.get('clear') else context.resolve(settings['mirror_object'])
        if origin == obj:
            raise RefusalError('MIRROR mirror_object resolves to the modified object itself', code='VALIDATION')
        modifier.mirror_object = origin
        if modifier.mirror_object != origin:
            raise RefusalError('MIRROR mirror_object did not retain its approved object identity', code='INTERNAL_ERROR')
    if 'operand_type' in implied:  # A Boolean's stated object operand sets operand_type='OBJECT'.
        operand = context.resolve(settings['operand'])
        if operand == obj:
            raise RefusalError('Boolean operand resolves to the target itself', code='VALIDATION')
        _mesh(context, operand)
        modifier.operand_type = 'OBJECT'
        modifier.object = operand
    elif kind == 'BOOLEAN' and (settings.get('operand_type') == 'COLLECTION' or settings.get('collection') is not None):
        modifier.operand_type = 'COLLECTION'
        if 'collection' in settings:
            collection = boolean_collection(context, obj, settings['collection'])
            modifier.collection = collection
            if modifier.collection != collection:
                raise RefusalError('BOOLEAN collection did not retain its staged collection', code='INTERNAL_ERROR')
    if 'fit_type' in implied:
        modifier.fit_type = settings.get('fit_type', modifier.fit_type)
    if 'collection' in implied:  # A Flesh modifier's stated colliders: a collection of the bound scene, or none.
        collection = flesh_colliders(context, settings['colliders'])
        modifier.collection = collection
        if modifier.collection != collection:
            raise RefusalError('FLESH colliders did not retain its collection', code='INTERNAL_ERROR')
    for key, value in settings.items():
        name = renamed.get(key, key)
        if name is None or key in ('mirror_object', 'operand', 'fit_type') or (
                kind == 'BOOLEAN' and key in ('operand_type', 'collection')):
            continue  # Written above, or (clear, adaptive) not a property of its own.
        if key in OPERAND_SETTINGS:
            value = None if value is None else _operand(context, obj, kind, value, key=key)
        elif kind == 'DISPLACE' and key == 'texture':
            value = None if value is None else _displace_texture(context, obj, value)
        elif kind == 'DISPLACE' and key in ('uv_layer', 'vertex_group'):
            value = _check_displace_layer(obj, key, value)
        elif kind == 'BEVEL' and key == 'vertex_group':
            _check_vgroup(obj, value, 'BEVEL')
        setattr(modifier, name, value)
        written[name] = value
    adaptive = adaptive_values(settings) if kind == 'SUBSURF' else {}
    for name, value in adaptive.items():
        setattr(modifier, name, value)
    written.update(adaptive)
    if kind == 'REMESH':
        require_remesh(modifier.mode)  # The mode it now has, stated or kept.
    if kind == 'MIRROR' and not any(modifier.use_axis):
        raise RefusalError('Mirror requires at least one axis', code='VALIDATION')
    if kind == 'BEVEL' and modifier.limit_method == 'VGROUP':
        _check_vgroup(obj, modifier.vertex_group, 'BEVEL')
    if kind == 'ARRAY' and modifier.fit_type == 'FIT_CURVE' and modifier.curve is None:
        raise RefusalError('ARRAY FIT_CURVE requires a staged curve object', code='VALIDATION')
    _verify_settings(modifier, written)


def _check_vgroup(obj, name, kind):
    if not name or obj.vertex_groups.get(name) is None:
        raise RefusalError('%s vertex_group %r does not exist on target object' % (kind, name), code='VALIDATION')


def _check_displace_layer(obj, key, value):
    if value is None:
        return ''
    if key == 'uv_layer' and obj.data.uv_layers.get(value) is None:
        raise RefusalError('DISPLACE uv_layer %r does not exist on target mesh' % value, code='VALIDATION')
    if key == 'vertex_group':
        _check_vgroup(obj, value, 'DISPLACE')
    return value


def _displace_texture(context, obj, spec):
    """Create a private stage-owned procedural Blender Texture datablock (zero external I/O)."""
    import bpy
    ttype = spec['type']
    tex_name = spec.get('name') or ('Angelo_' + obj.name[:24] + '_' + ttype)
    tex = context.track_id(bpy.data.textures.new(tex_name, type=ttype))
    if 'noise_scale' in spec and hasattr(tex, 'noise_scale'):
        tex.noise_scale = float(spec['noise_scale'])
    if 'noise_depth' in spec and hasattr(tex, 'noise_depth'):
        tex.noise_depth = int(spec['noise_depth'])
    return tex


def _bound_live_scene(context):
    live_scene = getattr(context, 'live_scene', None)
    if live_scene is not None:
        return live_scene
    live_scene = getattr(getattr(context, 'collider_binding', None), 'scene', None)
    if live_scene is not None:
        return live_scene
    live_scene = getattr(getattr(context, 'controller', None), 'scene', None)
    if live_scene is not None:
        return live_scene
    stage_scene = getattr(context, 'scene', None)
    cands = None
    for orig in (getattr(context, 'originals', None) or {}).values():
        usc = [sc for sc in (getattr(orig, 'users_scene', None) or ()) if sc != stage_scene]
        if usc:
            cands = set(usc) if cands is None else (cands & set(usc))
    if cands and len(cands) == 1:
        return next(iter(cands))
    raise RefusalError('BOOLEAN collection requires a bound live scene', code='VALIDATION')


def _xform_sig(src):
    return (
        tuple(round(float(c), 6) for c in getattr(src, 'location', (0.0, 0.0, 0.0))),
        str(getattr(src, 'rotation_mode', 'XYZ')),
        tuple(round(float(c), 6) for c in getattr(src, 'rotation_euler', (0.0, 0.0, 0.0))),
        tuple(round(float(c), 6) for c in getattr(src, 'rotation_quaternion', (1.0, 0.0, 0.0, 0.0))),
        tuple(round(float(c), 6) for c in getattr(src, 'scale', (1.0, 1.0, 1.0))),
    )


def _scene_child_collections(scene):
    seen, pending = set(), list(getattr(scene.collection, 'children', ()))
    while pending:
        col = pending.pop(0)
        uid = int(getattr(col, 'session_uid', id(col)))
        if uid in seen:
            continue
        seen.add(uid)
        yield col
        pending.extend(getattr(col, 'children', ()))


def _strip_ref_copy(dup, dup_data, src):
    mw = getattr(src, 'matrix_world', None)
    if getattr(dup, 'parent', None) is not None:
        dup.parent = None
        if mw is not None and hasattr(dup, 'matrix_world'):
            dup.matrix_world = mw.copy() if hasattr(mw, 'copy') else mw
    for con in list(getattr(dup, 'constraints', ()) or ()):
        dup.constraints.remove(con)
    for blk in (dup, dup_data):
        if getattr(blk, 'animation_data', None) is not None and hasattr(blk, 'animation_data_clear'):
            blk.animation_data_clear()


def boolean_collection(context, obj, name):
    """Resolve a local bound-scene collection into a stage-owned reference copy for BOOLEAN COLLECTION."""
    if name is None:
        return None
    import bpy
    from .action_context import _check_counts
    from .action_schema_types import MAX_EVALUATED_VERTICES
    from .stage_links import REFERENCE, SOURCES
    if not isinstance(name, str) or name == 'Scene Collection' or name.startswith('__angelo_'):
        raise RefusalError('BOOLEAN collection cannot use Scene Collection or private collections', code='VALIDATION')
    live_scene = _bound_live_scene(context)
    if name == getattr(live_scene.collection, 'name', None):
        raise RefusalError('BOOLEAN collection cannot be the scene master collection', code='VALIDATION')
    live_col = next((c for c in _scene_child_collections(live_scene) if c.name == name), None)
    if live_col is None:
        raise RefusalError('BOOLEAN collection %r does not exist in the bound scene' % name[:64], code='VALIDATION')
    if live_col == live_scene.collection:
        raise RefusalError('BOOLEAN collection cannot be the scene master collection', code='VALIDATION')
    if live_col.library is not None or getattr(live_col, 'override_library', None) is not None:
        raise RefusalError('BOOLEAN collection %r must be a local collection' % name[:64], code='UNSUPPORTED')
    originals = getattr(context, 'originals', None) or {}
    orig_to_staged = {int(v.session_uid): context.objects[h] for h, v in originals.items() if h in context.objects}
    target_uid = int(obj.session_uid)
    members = [m for m in live_col.all_objects if m.type == 'MESH']
    if len(members) > 64:
        raise RefusalError('BOOLEAN collection %r exceeds 64 mesh members' % name[:64], code='LIMIT_EXCEEDED')
    resolved_members, total_work, sig = [], 0, []
    topo_vers = getattr(context, 'topology_versions', None) or {}
    for member in members:
        mdata = getattr(member, 'data', None)
        if (getattr(member, 'library', None) is not None or getattr(member, 'override_library', None) is not None
                or mdata is None or getattr(mdata, 'library', None) is not None
                or getattr(mdata, 'override_library', None) is not None):
            raise RefusalError('BOOLEAN collection member %r must be local non-override mesh data' % member.name[:48], code='UNSUPPORTED')
        src = orig_to_staged.get(int(member.session_uid), member)
        if int(src.session_uid) == target_uid:
            raise RefusalError('BOOLEAN collection cannot contain the target object itself', code='VALIDATION')
        sdata = src.data
        _check_counts(len(sdata.vertices), len(sdata.edges), len(sdata.polygons))
        total_work += max(len(sdata.vertices), 2 * len(sdata.edges), 4 * len(sdata.polygons), len(sdata.loops))
        if total_work > MAX_EVALUATED_VERTICES:
            raise RefusalError('BOOLEAN collection members exceed evaluated topology budget', code='LIMIT_EXCEEDED')
        resolved_members.append((member, src))
        sig.append([int(member.session_uid), int(topo_vers.get(src, 0)), _xform_sig(src), len(sdata.vertices)])
    cache = context.extras.setdefault('boolean_collections', {})
    sigs = context.extras.setdefault('boolean_collection_sigs', {})
    existing = context.collection.children.get(cache[name]) if name in cache else None
    if existing is not None and existing in context.owned_ids and sigs.get(name) == sig:
        return existing
    track_ref = getattr(context, 'track_reference_id', context.track_id)
    if existing is not None and existing in context.owned_ids:
        priv = existing
        for old_obj in list(priv.objects):
            priv.objects.unlink(old_obj)
    else:
        priv = track_ref(bpy.data.collections.new('__angelo_bool_' + name[:36]))
        priv[REFERENCE] = int(live_col.session_uid)
        context.collection.children.link(priv)
    sources = context.extras.setdefault(SOURCES, {})
    sources[str(int(live_col.session_uid))] = ['collections', live_col.name]
    for member, src in resolved_members:
        dup_data = track_ref(src.data.copy())
        dup_data.name = '__angelo_bool_ref_' + src.data.name[:32]
        dup_data[REFERENCE] = int(member.data.session_uid)
        sources[str(int(member.data.session_uid))] = ['meshes', member.data.name]
        dup = track_ref(src.copy())
        dup.name = '__angelo_bool_ref_' + member.name[:32]
        dup.data = dup_data
        _strip_ref_copy(dup, dup_data, src)
        dup[REFERENCE] = int(member.session_uid)
        sources[str(int(member.session_uid))] = ['objects', member.name]
        priv.objects.link(dup)
    cache[name] = priv.name
    sigs[name] = sig
    return priv


def require_remesh(mode):
    """Refuse a Remesh mode this build cannot evaluate (it would silently pass geometry through)."""
    import bpy
    options = bpy.app.build_options
    available = getattr(options, 'openvdb', False) if mode == 'VOXEL' else getattr(options, 'mod_remesh', False)
    if not available:
        raise RefusalError('REMESH_UNAVAILABLE: this Blender build lacks %s, so a %s Remesh modifier would do nothing'
                         % ('OpenVDB' if mode == 'VOXEL' else 'the remesh feature', mode), code='UNSUPPORTED')


def flesh_colliders(context, name):
    """A private evaluation copy of the collection bound at admission. None clears the pointer."""
    from .program_flesh import resolve
    return resolve(context, name)


# Staged object pointers checked by _operand.
OPERAND_SETTINGS = frozenset({'target', 'object', 'origin', 'curve', 'offset_object', 'start_cap', 'end_cap', 'texture_object'})
_OPERAND_RNA_NAMES = OPERAND_SETTINGS | {'texture_coords_object', 'texture'}


def _operand(context, obj, kind, reference, key=None):
    operand = context.resolve(reference)
    if operand == obj:
        raise RefusalError('A modifier operand resolves to the target itself', code='VALIDATION')
    if kind == 'SHRINKWRAP' or (kind == 'ARRAY' and key in ('start_cap', 'end_cap')):
        _mesh(context, operand, readonly=True)
    elif (kind == 'CURVE' or (kind == 'ARRAY' and key == 'curve')) and operand.type != 'CURVE':
        raise RefusalError('A %s modifier requires a staged curve object' % kind, code='VALIDATION')
    return operand


def _settings_of(modifier):
    """Every writable stored setting of ``modifier`` (pointers included), to restore after a refused configure."""
    values = {}
    for prop in modifier.bl_rna.properties:
        if prop.is_readonly or prop.type == 'COLLECTION' or prop.identifier == 'rna_type':
            continue
        value = getattr(modifier, prop.identifier)
        values[prop.identifier] = tuple(value) if getattr(prop, 'array_length', 0) else value
    return values


def _restore(modifier, values):
    """Write back each setting that differs from ``values`` (Blender couples some, so only those still apart)."""
    for name, value in values.items():
        current = getattr(modifier, name)
        if (tuple(current) if isinstance(value, tuple) else current) != value:
            try:
                setattr(modifier, name, value)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass  # Never in place of the refusal being raised; the program fails and its stage goes.


def _verify_settings(modifier, settings):
    for key, expected in settings.items():
        actual = getattr(modifier, key)
        if key in _OPERAND_RNA_NAMES:
            if actual != expected:
                raise RefusalError('Native modifier pointer %s did not retain its approved identity' % key, code='INTERNAL_ERROR')
            continue
        if isinstance(expected, list):
            actual = list(actual)
            matched = len(actual) == len(expected) and all(abs(a - e) <= max(1e-6, 4e-7 * abs(e)) for a, e in zip(actual, expected))
        elif isinstance(expected, float):
            matched = abs(actual - expected) <= max(1e-6, 4e-7 * abs(expected))
        else:
            matched = actual == expected
        if not matched:
            raise RefusalError('Native modifier setting %s did not retain its approved value' % key, code='INTERNAL_ERROR')



def _generic_modifier(context, obj, operation):
    """Any other modifier type: created or found, its settings written through RNA, then bounded."""
    from .action_schemas import MODIFIER_SETTINGS
    from . import generic_settings
    params = operation['parameters']
    kind = params['type']
    generic_settings.check_type(kind, MODIFIER_SETTINGS)
    if operation['kind'] == 'modifier_configure':
        modifier = obj.modifiers.get(params['modifier'])
        if modifier is None or modifier.type != kind:
            raise RefusalError('Choose an existing staged %s modifier by its exact name' % kind,
                               code='VALIDATION')
    else:
        name = params['name'] or 'Angelo ' + kind.replace('_', ' ').title()
        if len(obj.modifiers) >= 16 or obj.modifiers.get(name) is not None:
            raise RefusalError('Modifier additions require a unique name and at most 16 staged modifiers', code='VALIDATION')
        try:
            modifier = obj.modifiers.new(name, kind)
        except (TypeError, RuntimeError) as error:
            raise RefusalError('MODIFIER_TYPE_UNAVAILABLE: %s (%s)' % (kind, str(error)[:120]),
                               code=refusal_code(error), details=refusal_details(error)) from error
        if modifier is None:
            raise RefusalError('MODIFIER_TYPE_UNAVAILABLE: %s cannot be added to this object' % kind, code='UNSUPPORTED')
        from .action_particles import adopt_new
        adopt_new(context, modifier)  # A particle system's new settings belong to the stage.
    generic_settings.apply(context, obj, modifier, params['settings'], 'modifier')
    bound = _modifier_bound(context, obj, prospective=True)  # Settings only; nothing has been evaluated yet.
    return _readback(obj, operation, modifier=modifier.name, evaluated_vertex_bound=bound,
                     show_viewport=bool(modifier.show_viewport), show_render=bool(modifier.show_render))


def _modifier(context, obj, operation):
    """A typed modifier added (Blender's defaults) or found, the settings the call states written, then bounded."""
    params = operation['parameters']
    _mesh(context, obj)
    from .action_schemas import MODIFIER_SETTINGS
    if params['type'] not in MODIFIER_SETTINGS:
        return _generic_modifier(context, obj, operation)
    if operation['kind'] == 'modifier_configure':
        modifier = obj.modifiers.get(params['modifier'])
        if modifier is None or modifier.type != params['type']:
            # Name the existing candidates so one corrected plan can succeed.
            names = [repr(item.name[:64]) for item in obj.modifiers if item.type == params['type']][:8]
            raise RefusalError('Choose an existing staged modifier of the exact declared type: no %s modifier is named '
                             '%r on this object; its %s modifiers: %s' % (params['type'], params['modifier'][:64],
                                                                         params['type'], ', '.join(names) or 'none'),
                               code='VALIDATION')
        kept = _settings_of(modifier)
    else:
        if len(obj.modifiers) >= 16 or obj.modifiers.get(params['name']) is not None:
            raise RefusalError('Modifier additions require a unique name and at most 16 staged modifiers', code='VALIDATION')
        active = obj.modifiers.active  # modifiers.new activates the one it adds.
        modifier, kept = obj.modifiers.new(params['name'], params['type']), None
    try:
        _configure_modifier(context, obj, modifier, params['type'], params['settings'])
        # The settings it now has, written or kept, bounded before anything evaluates them.
        bound = _modifier_bound(context, obj, prospective=True)
    except Exception:
        # Refused: the stack as it was, as when the bound preceded the modifier (nothing evaluated it meanwhile).
        if kept is None:
            obj.modifiers.remove(modifier)
            obj.modifiers.active = active
        else:
            _restore(modifier, kept)
        raise
    result = _readback(obj, operation, modifier=modifier.name, evaluated_vertex_bound=bound,
                       show_viewport=bool(modifier.show_viewport), show_render=bool(modifier.show_render))
    if params['type'] == 'SUBSURF':
        # The render-time size the stage never evaluates, and whether Cycles will dice adaptively.
        result.update(render_vertex_bound=bound * render_factor(obj),
                      adaptive=bool(modifier.use_adaptive_subdivision) and obj.modifiers[-1] == modifier)
    return result


# Removing or applying these loses data a rollback or Undo-free retry cannot
# rebuild (Multires displacement, bound deform caches, hook vertex lists, a
# particle system and its settings link).
UNREMOVABLE = frozenset({'MULTIRES', 'MESH_DEFORM', 'SURFACE_DEFORM', 'HOOK', 'LAPLACIANDEFORM', 'PARTICLE_SYSTEM'})


def _restorable(modifier, doing):
    """Refuse a removal or an apply that an undone commit could not reverse exactly: a type that is never removed
    (UNREMOVABLE), or a modifier holding a store no rollback could put back (``modifier_state``, 5.3 inputs too)."""
    from .modifier_state import refusal
    if modifier.type in UNREMOVABLE:
        raise RefusalError('%s this modifier type would discard data the native commit cannot restore' % doing,
                           code='UNSUPPORTED')
    why = refusal(modifier)
    if why is not None:
        raise RefusalError('%s it is refused. %s' % (doing, why), code='UNSUPPORTED')


def _named(obj, name):
    modifier = obj.modifiers.get(name)
    if modifier is None:
        raise RefusalError('No staged modifier has this exact name', code='VALIDATION')
    return modifier


def _stack(obj):
    return [[modifier.name, modifier.type] for modifier in obj.modifiers]


def _remove_modifier(context, obj, operation):
    modifier = _named(obj, operation['parameters']['modifier'])
    _restorable(modifier, 'Removing')
    before = _stack(obj)
    obj.modifiers.remove(modifier)
    return _readback(obj, operation, modifiers_before=before, modifiers_after=_stack(obj))


def _move_modifier(context, obj, operation):
    params = operation['parameters']
    modifier = _named(obj, params['modifier'])
    if params['index'] >= len(obj.modifiers):
        raise RefusalError('The target index is outside the staged modifier stack', code='VALIDATION')
    before = _stack(obj)
    obj.modifiers.move(list(obj.modifiers).index(modifier), params['index'])
    if obj.modifiers[params['index']].name != params['modifier']:
        raise RefusalError('The staged modifier did not move to the approved index', code='INTERNAL_ERROR')
    return _readback(obj, operation, modifiers_before=before, modifiers_after=_stack(obj))


def _apply_modifier(context, obj, operation):
    """Bake the first modifier into the private mesh copy with Blender's own operator."""
    import bpy
    from .action_budget import _update_stage
    mesh = _mesh(context, obj, topology=True)
    modifier = _named(obj, operation['parameters']['modifier'])
    if obj.modifiers[0] != modifier:
        raise RefusalError('Only the first modifier applies exactly; move it to index 0 first', code='VALIDATION')
    _restorable(modifier, 'Applying')
    if not modifier.show_viewport:
        raise RefusalError('A disabled modifier has no evaluated result to apply', code='VALIDATION')
    bound = _modifier_bound(context, obj)
    before = {'stack': _stack(obj), 'vertices': len(mesh.vertices), 'faces': len(mesh.polygons)}
    _update_stage(context)
    layer = context.view_layer
    active = layer.objects.active
    try:
        layer.objects.active = obj
        with bpy.context.temp_override(scene=context.scene, view_layer=layer, object=obj, active_object=obj,
                                       selected_objects=[obj], selected_editable_objects=[obj]):
            result = bpy.ops.object.modifier_apply(modifier=modifier.name)
    finally:
        layer.objects.active = active
    if 'FINISHED' not in result or obj.modifiers.get(operation['parameters']['modifier']) is not None:
        raise RefusalError('Blender did not apply the staged modifier', code='INTERNAL_ERROR')
    if obj.data != mesh:
        raise RefusalError('Applying replaced the private mesh datablock unexpectedly', code='INTERNAL_ERROR')
    _mesh(context, obj)  # Bounded, finite result.
    context.topology_versions[obj] = context.topology_versions.get(obj, 0) + 1
    return _readback(obj, operation, modifiers_before=before['stack'], modifiers_after=_stack(obj),
                     counts_before={'vertices': before['vertices'], 'faces': before['faces']},
                     evaluated_vertex_bound=bound, topology_step=context.topology_versions[obj])
