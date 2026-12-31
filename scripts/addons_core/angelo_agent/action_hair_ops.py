# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernels for the Stylized Hair Toolkit scene-program verbs.

All operations run strictly on disposable staged IDs owned by ``StagedActionContext``
with atomic commit/rollback, strict refusal codes, and zero mutation of linked/read-only targets.
"""

import bpy

from . import (
    hair_pose_lock as pose_lock,
    hair_sculpt_core as core,
    hair_sculpt_extrude as extrude,
    hair_sculpt_live as hlive,
    hair_sculpt_profiles as hprof,
)
from .action_budget import _update_stage
from .action_context import _mesh, _readback, _set_initial_transform
from .anime_char_shaders import build_stylized_hair_highlight_material
from .hair_sculpt_spec import SCALP_REF_PROP, highlight_preset_params
from .program_names import current_name, name_created
from .refusal_codes import RefusalError


def _resolve_colliders(context, scalp_ref, extra_refs, depsgraph):
    """Resolve ``scalp_object`` + ``collision_objects`` into ``(scalp_obj, bvh, ref_center, radii)``."""
    scalp_obj = None
    colliders, seen = [], set()
    if scalp_ref is not None:
        scalp_obj = context.resolve(scalp_ref)
        _mesh(context, scalp_obj, readonly=True)
        colliders.append(scalp_obj)
        seen.add(scalp_obj.session_uid)
    for ref in extra_refs or ():
        c_obj = context.resolve(ref)
        _mesh(context, c_obj, readonly=True)
        if c_obj.session_uid not in seen:
            colliders.append(c_obj)
            seen.add(c_obj.session_uid)
    bvh = core.build_multi_world_bvh(colliders, depsgraph=depsgraph) if colliders else None
    frame_src = scalp_obj if scalp_obj is not None else (colliders[0] if colliders else None)
    wf = core.head_world_frame(frame_src, depsgraph=depsgraph) if frame_src is not None else None
    ref_center = wf['center'] if wf is not None else None
    radii = wf['radii'] if wf is not None else None
    return scalp_obj, bvh, ref_center, radii


def _register_created(context, obj, wanted_name, alias_raw, kind):
    context.add_object(obj, alias_raw)
    alias = ('$' + alias_raw) if alias_raw else None
    committed = name_created(context, obj, wanted_name, alias, bpy.data.objects.get)
    if committed != wanted_name:
        raise RefusalError(f'{kind} NAME_TAKEN: another object is named {wanted_name[:64]!r}', code='VALIDATION')
    return committed, alias


def apply_stylized_hair_panel(context, operation):
    """Build, shape, paint, compile, sketch, migrate, or inspect Drawing Panel hair workflows."""
    from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
    from .hair_sculpt_spec import PANEL_TAG

    params = operation['parameters']
    op = str(params.get('operation') or 'CREATE').upper()
    head_obj = None
    head_live_name = None
    depsgraph = None
    if params.get('head_object') is not None:
        head_obj = context.resolve(params['head_object'])
        _mesh(context, head_obj, readonly=True)
        _update_stage(context)
        depsgraph = context.view_layer.depsgraph
        head_live_name = current_name(context.extras, params['head_object'], head_obj)

    if op == 'INSPECT':
        panels_info = []
        sketches, proxies, subassemblies = [], [], []
        staged_map = getattr(context, 'objects', {}) or {}
        alias_objs = list((getattr(context, 'aliases', {}) or {}).values())
        live_scene = getattr(context, 'live_scene', None)
        win = getattr(context, 'window', None)
        from . import scene_queries as _sq
        filter_panels = set()
        if params.get('panel_object') is not None:
            filter_panels.add(context.resolve(params['panel_object']))
        for pref in params.get('panel_objects') or ():
            filter_panels.add(context.resolve(pref))

        # Prefer staged copies over live originals so INSPECT sees fresh in-program edits!
        inspect_entries = []
        replaced_live_names = set()
        seen_ids = set()
        for h_ref, st_obj in staged_map.items():
            live_nm = current_name(context.extras, h_ref, st_obj)
            replaced_live_names.add(live_nm)
            inspect_entries.append((st_obj, live_nm, h_ref))
            seen_ids.add(id(st_obj))
        for a_obj in alias_objs:
            if id(a_obj) not in seen_ids:
                inspect_entries.append((a_obj, a_obj.name, None))
                seen_ids.add(id(a_obj))
        for obj in context.scene.objects:
            if id(obj) not in seen_ids:
                h_val = _sq.object_handle(obj) if win is not None else None
                inspect_entries.append((obj, obj.name, h_val))
                seen_ids.add(id(obj))
        if live_scene is not None:
            for obj in live_scene.objects:
                if obj.name not in replaced_live_names and id(obj) not in seen_ids:
                    h_val = _sq.object_handle(obj) if win is not None else None
                    inspect_entries.append((obj, obj.name, h_val))
                    seen_ids.add(id(obj))

        for obj, disp_name, h_val in inspect_entries:
            if obj.get(PANEL_TAG):
                if filter_panels and obj not in filter_panels:
                    continue
                if head_live_name:
                    p_meta_head = str(obj.get(SCALP_REF_PROP) or hpops._read_panel_meta(obj).get('head') or '')
                    if p_meta_head and p_meta_head != head_live_name:
                        continue
                canvas, valid, err_msg = hpops.read_panel_strands_checked(obj)
                meta = hpops._read_panel_meta(obj)
                su, sv = hpops.infer_panel_grid_dims(obj)
                islands_m = meta.get('islands') or ()
                strand_summaries = []
                for st in (canvas.get('strands') or ())[:64]:
                    cuv = st.get('center_uv') or ()
                    us = [p[0] for p in cuv] if cuv else [0.0]
                    vs = [p[1] for p in cuv] if cuv else [0.0]
                    strand_summaries.append({
                        'id': st.get('id', ''),
                        'island': int(st.get('island', 0)),
                        'tier': st.get('tier', 'TRUNK'),
                        'parent_id': st.get('parent_id', ''),
                        'mirrored_from': st.get('mirrored_from', ''),
                        'point_count': len(cuv),
                        'uv_bounds': [round(min(us), 3), round(min(vs), 3), round(max(us), 3), round(max(vs), 3)],
                    })
                entry = {
                    'name': disp_name,
                    'preset': meta.get('preset', ''),
                    'side': meta.get('side', ''),
                    'head_object': meta.get('head') or obj.get(SCALP_REF_PROP) or None,
                    'segments_u': su,
                    'segments_v': sv,
                    'island_count': len(islands_m) or (2 if (obj.data and len(obj.data.vertices) == (su + 1) * (sv + 1) * 2) else 1),
                    'vertices': len(obj.data.vertices) if (obj.type == 'MESH' and obj.data) else 0,
                    'canvas_valid': valid,
                    'strand_count': len(canvas.get('strands') or ()),
                    'strands': strand_summaries,
                }
                if h_val:
                    entry['handle'] = h_val
                if not valid:
                    entry['canvas_error'] = err_msg
                panels_info.append(entry)
            if obj.get(pmath.SKETCH_TAG):
                sketches.append(disp_name)
            if obj.get(pmath.HEAD_PROXY_TAG):
                proxies.append(disp_name)
            if obj.get(pmath.SUBASSEMBLY_TAG):
                subassemblies.append(disp_name)
        return {
            'operation': 'INSPECT',
            'panels': panels_info,
            'sketches': sketches,
            'head_proxies': proxies,
            'subassemblies': subassemblies,
        }

    if op in ('SHAPE_POINTS', 'PAINT_STRAND', 'ERASE_STRAND'):
        if params.get('panel_object') is None:
            raise RefusalError(f'stylized_hair_panel {op} requires panel_object', code='VALIDATION')
        panel_ref = params['panel_object']
        panel_obj = context.resolve(panel_ref)
        _mesh(context, panel_obj, readonly=False)
        if op == 'SHAPE_POINTS':
            receipt = hpops.shape_panel_soft(
                panel_obj, head_obj=head_obj,
                vertex_index=params.get('vertex_index'),
                anchor_xyz=params.get('anchor_xyz'),
                delta_xyz=tuple(params.get('delta', (0.0, -0.012, -0.005))),
                soft_radius_m=float(params.get('soft_radius_m', 0.055)),
                mirror_x=bool(params.get('mirror_x', False)),
                clearance_mm=float(params.get('clearance_mm', 3.5)),
                depsgraph=depsgraph,
            )
        elif op == 'PAINT_STRAND':
            receipt = hpops.paint_strand_on_panel(
                panel_obj, params.get('points_uv') or (),
                width_u=float(params.get('width_u', 0.11)),
                tier=str(params.get('tier', 'TRUNK')),
                parent_id=str(params.get('parent_id') or ''),
                mirror_x=bool(params.get('mirror_x', False)),
                outline_fill=bool(params.get('outline_fill', False)),
                fill_seed_uv=params.get('fill_seed_uv'),
                island=int(params.get('island', 0)),
            )
        else:
            receipt = hpops.erase_strands_on_panel(
                panel_obj, params.get('points_uv') or (),
                radius_u=float(params.get('radius_u', 0.06)),
                mirror_x=bool(params.get('mirror_x', False)),
                strand_id=str(params.get('strand_id') or ''),
                island=int(params.get('island', 0)) if params.get('points_uv') else None,
            )
        is_existing = not (isinstance(panel_ref, str) and panel_ref.startswith('$'))
        if is_existing:
            context.extras.setdefault('v330_hair_panel_commits', []).append({
                'target': panel_ref,
                'props': {
                    k: panel_obj[k]
                    for k in ('angelo_hair_panel_meta', pmath.PANEL_STRANDS_PROP)
                    if k in panel_obj
                },
            })
        _update_stage(context)
        out = {**_readback(panel_obj, operation, **receipt), 'operation': op}
        if is_existing and op == 'SHAPE_POINTS':
            # Native copy-on-write mesh swap via program_commit.py DATA_SWAP_RESOURCES!
            out['writes'] = {panel_ref: ['mesh']}
        return out

    if op == 'COMPILE_LOCKS':
        panel_refs = list(params.get('panel_objects') or ())
        if params.get('panel_object') is not None and params['panel_object'] not in panel_refs:
            panel_refs.insert(0, params['panel_object'])
        panel_names = {}
        if panel_refs:
            panel_objs = []
            for ref in panel_refs:
                p_obj = context.resolve(ref)
                panel_objs.append(p_obj)
                panel_names[p_obj] = current_name(context.extras, ref, p_obj)
        else:
            panel_objs = [o for o in context.scene.objects if o.type == 'MESH' and o.get(PANEL_TAG)]
        root_name = params.get('name') or 'StylizedHairPanelLocks'
        root_obj, built_objs, receipt = hpops.compile_panel_strands(
            context, panel_objs, head_obj=head_obj,
            profile=str(params.get('profile', 'DIAMOND')),
            thickness=float(params.get('thickness', 0.014)),
            clearance_mm=float(params.get('clearance_mm', 2.5)),
            root_name=root_name, collection=None, link_objects=False,
            track_id=context.track_id, depsgraph=depsgraph,
            panel_names=panel_names, head_name=head_live_name,
        )
        committed, alias = _register_created(context, root_obj, root_obj.name, params.get('alias'), 'stylized_hair_panel')
        created_names = []
        for obj in built_objs:
            context.add_object(obj, None)
            created_names.append(name_created(context, obj, obj.name, None, bpy.data.objects.get))
        _update_stage(context)
        return {
            **_readback(
                root_obj, operation, created=True, alias=alias, object=committed, name=committed,
                lock_count=len(created_names), locks=created_names,
                panel_count=receipt['panel_count'], total_tris=receipt['total_tris'],
                total_quads=receipt.get('total_quads', 0),
            ),
            'operation': op,
        }

    if op == 'SKETCH_PLAN':
        if params.get('clear_sketch', False):
            live_scene = getattr(context, 'live_scene', None)
            queued = []
            if live_scene is not None:
                for obj in live_scene.objects:
                    if not obj.get(pmath.SKETCH_TAG):
                        continue
                    owner = str(obj.get(SCALP_REF_PROP) or '')
                    if head_live_name and owner and owner != head_live_name:
                        continue
                    queued.append({'session_uid': int(obj.session_uid), 'name': obj.name})
                if queued:
                    context.extras.setdefault('v330_hair_panel_deletes', []).extend(queued)
            return {'operation': op, 'action': 'sketch_plan_clear', 'removed': len(queued), 'removed_names': [q['name'] for q in queued]}
        strokes = params.get('strokes_world') or None
        sketch_name = params.get('name') or 'Angelo_HairSketch'
        sketch_obj, receipt = hpops.run_sketch_plan(
            context, head_obj=head_obj, strokes_world=strokes,
            preset=str(params.get('sketch_preset', 'ANIME_BOB')),
            name=sketch_name, collection=None, link_objects=False,
            track_id=context.track_id, head_name=head_live_name,
        )
        committed, alias = _register_created(context, sketch_obj, sketch_obj.name, params.get('alias'), 'stylized_hair_panel')
        _update_stage(context)
        return {
            **_readback(
                sketch_obj, operation, created=True, alias=alias, object=committed, name=committed,
                preset=receipt['preset'], total_strokes=receipt['total_strokes'],
            ),
            'operation': op,
        }

    if op == 'MIGRATE_SUBASSEMBLY':
        root_name = params.get('name') or ''
        root_obj, parts, receipt = hpops.migrate_subassembly(
            context, head_obj=head_obj,
            preset=str(params.get('subassembly_preset', 'FLUFFY_TAIL')),
            source_blend=str(params.get('source_blend') or ''),
            auto_refit=bool(params.get('auto_refit', True)),
            name=root_name, collection=None, link_objects=False,
            track_id=context.track_id, depsgraph=depsgraph, head_name=head_live_name,
        )
        committed, alias = _register_created(context, root_obj, root_obj.name, params.get('alias'), 'stylized_hair_panel')
        part_names = [committed] if root_obj in parts else []
        for obj in parts:
            if obj is not root_obj:
                context.add_object(obj, None)
                part_names.append(name_created(context, obj, obj.name, None, bpy.data.objects.get))
        _update_stage(context)
        return {
            **_readback(
                root_obj, operation, created=True, alias=alias, object=committed, name=committed,
                preset=receipt.get('preset', ''), objects=part_names or [committed],
                object_count=receipt['object_count'], imported_count=receipt.get('imported_count', receipt['object_count']),
                refitted_count=receipt.get('refitted_count', 0),
                refit_results=receipt.get('refit_results', []),
                refit_warnings=receipt.get('refit_warnings', []),
                head_object=head_live_name,
            ),
            'operation': op,
        }

    if op == 'HEAD_PROXY':
        proxy_name = params.get('name') or 'Angelo_HeadProxy'
        proxy_obj, receipt = hpops.spawn_or_measure_head_proxy(
            context, head_obj=head_obj,
            shape=str(params.get('proxy_shape', 'ANIME_HEAD')),
            scale_factor=float(params.get('scale_factor', 1.0)),
            z_offset_m=float(params.get('z_offset_m', 0.0)),
            name=proxy_name, collection=None, link_objects=False, track_id=context.track_id, depsgraph=depsgraph,
        )
        committed, alias = _register_created(context, proxy_obj, proxy_obj.name, params.get('alias'), 'stylized_hair_panel')
        _update_stage(context)
        return {
            **_readback(
                proxy_obj, operation, created=True, alias=alias, object=committed, name=committed,
                shape=receipt['shape'], patch_match_ratio=receipt['patch_match_ratio'],
                mean_abs_error_mm=receipt['mean_abs_error_mm'], x_centered=receipt['x_centered'],
                verdict=receipt['verdict'],
            ),
            'operation': op,
        }

    panel_name = params.get('name') or 'StylizedHairPanel'
    panel_obj = core.build_panel_object(
        panel_name, params['preset'], head_obj=head_obj,
        side=params['side'], clearance_mm=params['clearance_mm'],
        width=params['width'], length=params['length'], arch=params['arch'],
        segments_u=params['segments_u'], segments_v=params['segments_v'],
        track_id=context.track_id, head_name=head_live_name, depsgraph=depsgraph,
    )
    if head_obj is None or params['preset'] == 'FREE_RIBBON':
        _set_initial_transform(panel_obj, params)
    committed, alias = _register_created(context, panel_obj, panel_name, params['alias'], 'stylized_hair_panel')
    _update_stage(context)
    return _readback(
        panel_obj, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        preset=params['preset'],
        side=params['side'],
        head_object=head_live_name,
        clearance_mm=float(params['clearance_mm']),
    )


def apply_stylized_hair_wall(context, operation):
    """Bridge 2+ guide curves/points (or 1 spine with single_spine_width) into a hair wall."""
    params = operation['parameters']
    if (params['curves'] or params['scalp_object'] is not None or params['collision_objects']
            or params['armature'] is not None):
        _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    curves_world = []
    curve_names = []
    for ref in params['curves']:
        c_obj = context.resolve(ref)
        if c_obj.type != 'CURVE':
            raise RefusalError(f'stylized_hair_wall curve reference {c_obj.name!r} is not a CURVE object',
                               code='VALIDATION')
        curves_world.append(core.sample_curve_world(c_obj, samples_v=params['samples_v']))
        curve_names.append(current_name(context.extras, ref, c_obj))
    for raw_pts in params['guide_points']:
        curves_world.append([(float(p[0]), float(p[1]), float(p[2])) for p in raw_pts])

    scalp_obj, scalp_bvh, ref_center, head_radii = _resolve_colliders(
        context, params['scalp_object'], params['collision_objects'], depsgraph,
    )

    arm_obj = None
    if params['armature'] is not None:
        arm_obj = context.resolve(params['armature'])
        if arm_obj.type != 'ARMATURE':
            raise RefusalError(f'stylized_hair_wall armature {arm_obj.name!r} is not an ARMATURE object',
                               code='VALIDATION')

    extras = []
    if abs(float(params['curl_turns'])) > 1e-4:
        extras.append({'kind': 'CURL', 'turns': float(params['curl_turns']),
                       'radius': float(params['curl_radius']), 'thin_crowded': True})
    if float(params['noise_amplitude']) > 1e-5:
        extras.append({'kind': 'NOISE', 'amplitude': float(params['noise_amplitude']),
                       'frequency': float(params['noise_frequency'])})
    custom_prof = params['profile_points'] if len(params['profile_points']) >= 3 else params['custom_profile']
    prof_mid = params['profile_mid_points'] if len(params['profile_mid_points']) >= 3 else None
    prof_tip = params['profile_tip_points'] if len(params['profile_tip_points']) >= 3 else None

    wall_kw = dict(
        samples_v=params['samples_v'], cyclic_u=params['cyclic_u'], auto_order=params['auto_order'],
        weld_radius=params['weld_radius'], clearance_m=float(params['clearance_mm']) * 0.001,
        extrude_thickness=params['extrude_thickness'], profile=params['profile'],
        root_taper=params['root_taper'], tip_taper=params['tip_taper'],
        tip_collapse=params['tip_collapse'], tip_collapse_start=params['tip_collapse_start'],
        preserve_drawn_width=params['preserve_drawn_width'], compact_profile=params['compact_profile'],
        close_top_pole=params['close_top_pole'], single_spine_width=params['single_spine_width'],
        roll_deg=params['roll_deg'], arch_ratio=params['arch_ratio'],
        root_exempt_v=params['root_exempt_v'], rigid_ring_clearance=params['rigid_ring_clearance'],
        crown_normal_mix=params['crown_normal_mix'], layer_name=params['layer_name'],
        custom_profile=custom_prof, profile_mid=prof_mid, profile_tip=prof_tip,
        extras=extras, split_end_v=params['split_end_v'], split_spread=params['split_spread'],
        loop_guide_zs=params['loop_guide_zs'],
    )
    wall_obj, info = core.build_wall_object(
        params['name'], curves_world, scalp_bvh=scalp_bvh, ref_center=ref_center,
        crown_normal_radii=head_radii, track_id=context.track_id, **wall_kw,
    )
    scalp_live = current_name(context.extras, params['scalp_object'], scalp_obj) if scalp_obj is not None else ''
    if scalp_obj is not None:
        wall_obj[SCALP_REF_PROP] = scalp_live
    mirror_committed = None
    if params['mirror_x']:
        cx = float(ref_center[0]) if ref_center is not None else 0.0
        m_curves = hprof.mirror_curves_x(curves_world, center_x=cx)
        m_kw = dict(wall_kw)
        if len(m_curves) == 1:
            m_kw['roll_deg'] = -float(m_kw['roll_deg'])
        m_name = params['name'][:54] + '_Mirror'
        m_obj, _m_info = core.build_wall_object(
            m_name, m_curves, scalp_bvh=scalp_bvh, ref_center=ref_center,
            crown_normal_radii=head_radii, track_id=context.track_id, **m_kw,
        )
        if scalp_obj is not None:
            m_obj[SCALP_REF_PROP] = scalp_live
        mirror_committed, _ma = _register_created(context, m_obj, m_name, None, 'stylized_hair_wall')
    if params['live'] and curve_names:
        col_names = [current_name(context.extras, r, context.resolve(r)) for r in params['collision_objects']]
        hlive.attach_live_recipe(
            wall_obj, curve_names, scalp_name=scalp_live, collision_names=col_names,
            mirror_x=bool(params['mirror_x']), mirror_partner=mirror_committed or '', live=True, params=wall_kw,
        )
    committed, alias = _register_created(context, wall_obj, params['name'], params['alias'], 'stylized_hair_wall')
    _update_stage(context)

    pose_receipt = None
    if params['unpose_to_rest']:
        def _stage_dg():
            _update_stage(context)
            return context.view_layer.depsgraph
        pose_receipt = pose_lock.unpose_object_to_rest(wall_obj, scalp_obj, arm_obj, eval_depsgraph=_stage_dg)

    extra = {'pose_lock': pose_receipt} if pose_receipt is not None else {}
    if mirror_committed: extra['mirror_object'] = mirror_committed
    if params['live'] and curve_names: extra['live'] = True
    return _readback(
        wall_obj, operation, created=True, alias=alias, object=committed, name=committed,
        profile=params['profile'], uv_map='UVMap', **info, **extra,
    )


def apply_stylized_hair_braid(context, operation):
    """Sweep a modular all-quad link-based braid array along a curve or inline guide points."""
    from .action_hair_spec_ops import apply_stylized_hair_braid as _impl
    return _impl(context, operation, resolve_colliders=_resolve_colliders, register_created=_register_created)


def apply_stylized_hair_texture(context, obj, operation):
    from .hair_texture_ops import apply_texture
    _mesh(context, obj)
    try: receipt = apply_texture(obj, operation["parameters"], stage=context)
    except RefusalError: raise
    except ValueError as error: raise RefusalError(str(error), code="VALIDATION") from error
    return _readback(obj, operation, **receipt)


def apply_stylized_hair_highlight(context, obj, operation):
    from .action_hair_spec_ops import apply_stylized_hair_highlight as _impl
    return _impl(context, obj, operation)


def apply_stylized_hair_spec(context, operation):
    from .action_hair_spec_ops import apply_stylized_hair_spec as _impl
    return _impl(context, operation, register_created=_register_created)
