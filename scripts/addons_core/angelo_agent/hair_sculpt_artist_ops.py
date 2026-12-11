# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live, symmetry, scissors, branching, and procedural Extras operators for Stylized Hair.

Re-exports ``hair_sculpt_curve_ops.CLASSES`` inside ``CLASSES`` so ``hair_ui`` registers all 9
human-artist operators while every module stays cleanly under 500 lines.
"""

import json

import bmesh
import bpy

from . import (
    hair_sculpt_branch_math as hbranch,
    hair_sculpt_core as core,
    hair_sculpt_curve_ops as curve_ops,
    hair_sculpt_live as live,
    hair_sculpt_math as hmath,
    hair_sculpt_ops as hops,
    hair_sculpt_profiles as hprof,
)
from .hair_sculpt_spec import WALL_META_PROP, WALL_TAG
from .refusal_codes import RefusalError
from .ui_text import n_, plural_, rpt_

CUSTOM_PROFILE_ITEMS = tuple((k, k.replace('_', ' ').title(), '') for k in hprof.CUSTOM_PROFILE_PRESETS)
EXTRA_KIND_ITEMS = (
    ('CURL', n_('Curl'), 'Spiral curl wind along the hair lock'),
    ('NOISE', n_('Noise'), 'Organic wave noise along the hair lock'),
    ('TWIST', n_('Twist'), 'Twist/roll along the hair lock'),
    ('THICKNESS', n_('Thickness'), 'Scale width/thickness along the hair lock'),
    ('MASK', n_('Mask'), 'Mask weight along the hair lock'),
    ('CLEAR', n_('Clear Extras'), 'Remove procedural Extras from the lock'),
)
SCISSORS_MODE_ITEMS = (('CURVE', n_('Cut Curves'), ''), ('WALL', n_('Split Wall'), ''))
BRANCH_MODE_ITEMS = (('SPLIT_END', n_('Split End (Y)'), ''), ('MERGE_TRUNKS', n_('Merge Trunks'), ''))


class ANGELO_OT_stylized_hair_live_toggle(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_live_toggle'
    bl_label = 'Toggle Hair Live / Baked'
    bl_description = 'Switch selected hair walls between non-destructive Live curve sync and Baked static mesh'
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(
        name='Mode',
        items=(('TOGGLE', 'Toggle', ''), ('LIVE', 'Live', ''), ('BAKE', 'Bake', ''), ('REBUILD', 'Rebuild Now', '')),
        default='TOGGLE',
    )

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
        if not walls:
            self.report({'ERROR'}, rpt_(hops.NEED_WALL_ERR))
            return {'CANCELLED'}
        err = hops._require_writable(walls)
        if err:
            self.report({'ERROR'}, err)
            return {'CANCELLED'}
        updated, state_label = 0, 'baked'
        try:
            for wall in walls:
                rec = live.read_live_recipe(wall)
                if rec is None:
                    raise RefusalError(f'Hair wall {wall.name!r} has no Live curve recipe', code='VALIDATION')
                if self.mode == 'REBUILD':
                    live.rebuild_live_wall(wall, scene=context.scene, force=True)
                    state_label = 'rebuilt'
                else:
                    target_live = (not rec.get('live', False)) if self.mode == 'TOGGLE' else (self.mode == 'LIVE')
                    live.set_wall_live_mode(wall, target_live)
                    if target_live:
                        live.rebuild_live_wall(wall, scene=context.scene, force=True)
                    state_label = 'live' if target_live else 'baked'
                updated += 1
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'live_toggle', 'count': updated, 'state': state_label})
        self.report({'INFO'}, rpt_('Set {objects} to {state}',
                                   objects=plural_(updated, '{count} hair wall', '{count} hair walls'),
                                   state=state_label))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_mirror(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_mirror'
    bl_label = 'Mirror Hair Across X'
    bl_description = 'Toggle Live X-Mirror symmetry on hair walls or mirror selected hair guide curves across the head'
    bl_options = {'REGISTER', 'UNDO'}

    apply_symmetry: bpy.props.BoolProperty(name='Apply Symmetry (Freeze Mirror)', default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
        curves = hops._ordered_selected(context, 'CURVE')
        if not walls and not curves:
            self.report({'ERROR'}, rpt_('Select a hair wall or guide curve to mirror'))
            return {'CANCELLED'}
        err = hops._require_writable(walls + curves)
        if err:
            self.report({'ERROR'}, err)
            return {'CANCELLED'}

        head = curve_ops.find_head_ref(context, exclude=walls + curves)
        cx = float((core.head_world_center(head) if head is not None else (0.0, 0.0, 0.0))[0])
        created = []
        try:
            for wall in walls:
                rec = live.read_live_recipe(wall)
                if rec is not None:
                    rec['mirror_x'] = not self.apply_symmetry
                    live.write_live_recipe(wall, rec)
                    info = live.rebuild_live_wall(wall, scene=context.scene, force=True)
                    if info and info.get('mirror_partner'):
                        created.append(info['mirror_partner'])
                    if self.apply_symmetry:
                        rec = live.read_live_recipe(wall)
                        rec['mirror_x'], rec['mirror_partner'] = False, ''
                        live.write_live_recipe(wall, rec)
                else:
                    col = hops._home_collection(context, wall)
                    nm = hops._unique_name(bpy.data.objects, f'{wall.name[:54]}_Mirror')
                    m_mesh = wall.data.copy()
                    m_mesh.name = nm
                    bm = bmesh.new()
                    bm.from_mesh(m_mesh)
                    from . import mesh_transform
                    mesh_transform.bake(bm, wall.matrix_world)
                    for v in bm.verts:
                        v.co.x = 2.0 * cx - v.co.x
                    bmesh.ops.reverse_faces(bm, faces=bm.faces)
                    bm.normal_update()
                    bm.to_mesh(m_mesh)
                    bm.free()
                    m_obj = bpy.data.objects.new(nm, m_mesh)
                    m_obj[WALL_TAG] = True
                    col.objects.link(m_obj)
                    created.append(m_obj.name)

            for cobj in curves:
                pts = hprof.mirror_polyline_x(core.sample_curve_world(cobj, samples_v=14), center_x=cx)
                col = hops._home_collection(context, cobj)
                nm = hops._unique_name(bpy.data.objects, f'{cobj.name[:54]}_Mirror')
                mc, _snaps = core.create_guide_curve(nm, pts, weld_radius=0.0)
                col.objects.link(mc)
                created.append(mc.name)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'mirror', 'created': created, 'count': len(created)})
        self.report({'INFO'}, rpt_('Mirrored {objects}', objects=plural_(len(created), '{count} item', '{count} items')))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_scissors(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_scissors'
    bl_label = 'Hair Scissors (Cut Curves / Split Wall)'
    bl_description = 'Cut hair guide curves at cut_t (trimming or splitting) or split a hair wall lengthwise into two locks'
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(name='Mode', items=SCISSORS_MODE_ITEMS, default='CURVE')
    cut_t: bpy.props.FloatProperty(name='Cut Position', default=0.55, min=0.08, max=0.92)
    keep_lower: bpy.props.BoolProperty(name='Keep Lower Segment', default=True)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        curves = hops._ordered_selected(context, 'CURVE')
        walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
        mode = 'WALL' if (self.mode == 'CURVE' and not curves and walls) else (
            'CURVE' if (self.mode == 'WALL' and not walls and curves) else self.mode
        )
        if mode == 'CURVE':
            if not curves:
                self.report({'ERROR'}, rpt_('Select one or more hair guide curves to cut'))
                return {'CANCELLED'}
            err = hops._require_writable(curves)
            if err:
                self.report({'ERROR'}, err)
                return {'CANCELLED'}
            created = []
            for cobj in curves:
                upper, lower = hbranch.cut_polyline_at_t(core.sample_curve_world(cobj, samples_v=16), cut_t=self.cut_t)
                curve_ops.rewrite_curve_points(cobj, upper)
                if self.keep_lower and len(lower) >= 2:
                    col = hops._home_collection(context, cobj)
                    nm = hops._unique_name(bpy.data.objects, f'{cobj.name[:55]}_Cut')
                    c2, _s = core.create_guide_curve(nm, lower, weld_radius=0.0)
                    col.objects.link(c2)
                    created.append(c2.name)
            curve_ops.rebuild_referencing_walls(context.scene, [c.name for c in curves])
            hops._set_result({'action': 'scissors_curve', 'cut': len(curves), 'created': created})
            self.report({'INFO'}, rpt_('Cut {curves}', curves=plural_(len(curves), '{count} curve', '{count} curves')))
            return {'FINISHED'}

        if not walls:
            self.report({'ERROR'}, rpt_(hops.NEED_WALL_ERR))
            return {'CANCELLED'}
        wall = walls[0]
        err = hops._require_writable([wall])
        if err:
            self.report({'ERROR'}, err)
            return {'CANCELLED'}
        meta = json.loads(wall.get(WALL_META_PROP, '{}')) if isinstance(wall.get(WALL_META_PROP), str) else {}
        n_u, n_v = int(meta.get('n_u', 0)), int(meta.get('n_v', 0))
        rec = live.read_live_recipe(wall)
        col = hops._home_collection(context, wall)
        try:
            if rec is not None and rec.get('curve_names'):
                sv = int(rec.get('params', {}).get('samples_v', 14))
                src_c = [core.sample_curve_world(context.scene.objects[n], samples_v=sv)
                         for n in rec['curve_names'] if n in context.scene.objects and context.scene.objects[n].type == 'CURVE']
                wdata = hmath.build_quad_wall_data(src_c, samples_v=sv)
                left_c, right_c = hbranch.split_wall_grid(wdata['verts'], wdata['n_u'], wdata['n_v'], self.cut_t)
                thick = float(rec.get('params', {}).get('extrude_thickness', 0.016))
            elif n_u * n_v == len(wall.data.vertices) and n_u >= 2 and n_v >= 2:
                mw = wall.matrix_world
                left_c, right_c = hbranch.split_wall_grid([tuple(mw @ v.co) for v in wall.data.vertices], n_u, n_v, self.cut_t)
                thick = 0.0
            else:
                raise RefusalError(f'Hair wall {wall.name!r} must be an open sheet or Live wall to split lengthwise', code='VALIDATION')
            prof = meta.get('profile', 'DIAMOND')
            if prof not in ('DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL'):
                prof = 'DIAMOND'
            w_l, _il = core.build_wall_object(
                hops._unique_name(bpy.data.objects, f'{wall.name[:56]}_L'), left_c,
                extrude_thickness=thick, profile=prof, tip_collapse=bool(meta.get('tip_collapsed', False)),
                compact_profile=True, preserve_drawn_width=True)
            w_r, _ir = core.build_wall_object(
                hops._unique_name(bpy.data.objects, f'{wall.name[:56]}_R'), right_c,
                extrude_thickness=thick, profile=prof, tip_collapse=bool(meta.get('tip_collapsed', False)),
                compact_profile=True, preserve_drawn_width=True)
            for m in wall.data.materials:
                w_l.data.materials.append(m)
                w_r.data.materials.append(m)
            col.objects.link(w_l)
            col.objects.link(w_r)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'scissors_wall', 'objects': [w_l.name, w_r.name]})
        self.report({'INFO'}, rpt_('Split wall into {left} and {right}', left=w_l.name, right=w_r.name))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_branch(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_branch'
    bl_label = 'Hair Split End (Y-Branch) / Merge Trunks'
    bl_description = 'Fork a hair guide into a watertight Y-split lock or zip two selected lock trunks cleanly together'
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(name='Mode', items=BRANCH_MODE_ITEMS, default='SPLIT_END')
    split_v: bpy.props.FloatProperty(name='Split Point (V)', default=0.56, min=0.25, max=0.82)
    spread: bpy.props.FloatProperty(name='Fork Spread', default=0.028, min=0.004, max=0.15, unit='LENGTH')
    width: bpy.props.FloatProperty(name='Lock Width', default=0.044, min=0.005, max=0.3, unit='LENGTH')
    thickness: bpy.props.FloatProperty(name='Thickness', default=0.016, min=0.002, max=0.2, unit='LENGTH')
    compact: bpy.props.BoolProperty(name='Compact Low-Poly', default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        curves = hops._ordered_selected(context, 'CURVE')
        if self.mode == 'MERGE_TRUNKS':
            if len(curves) < 2:
                self.report({'ERROR'}, rpt_('Select at least 2 guide curves to merge trunks'))
                return {'CANCELLED'}
            err = hops._require_writable(curves)
            if err:
                self.report({'ERROR'}, err)
                return {'CANCELLED'}
            mid = len(curves) // 2
            za, zb = hbranch.merge_wall_trunks(
                [core.sample_curve_world(c, samples_v=14) for c in curves[:mid]],
                [core.sample_curve_world(c, samples_v=14) for c in curves[mid:]],
                merge_v=self.split_v,
            )
            for cobj, pts in zip(curves[:mid] + curves[mid:], za + zb):
                curve_ops.rewrite_curve_points(cobj, pts)
            curve_ops.rebuild_referencing_walls(context.scene, [c.name for c in curves])
            hops._set_result({'action': 'merge_trunks', 'count': len(curves)})
            self.report({'INFO'}, rpt_('Merged upper trunks of {curves}', curves=plural_(len(curves), '{count} curve', '{count} curves')))
            return {'FINISHED'}

        if not curves:
            self.report({'ERROR'}, rpt_('Select a hair guide curve to create a Y-split lock'))
            return {'CANCELLED'}
        head = curve_ops.find_head_ref(context, exclude=curves)
        bvh = core.build_world_bvh(head) if head is not None else None
        ref_c = core.head_world_center(head) if head is not None else None
        col = hops._home_collection(context, curves[0])
        try:
            sampled = [core.sample_curve_world(c, samples_v=14) for c in curves]
            nm = hops._unique_name(bpy.data.objects, 'StylizedHairYBranch')
            wall, info = core.build_wall_object(
                nm, sampled, samples_v=14, extrude_thickness=self.thickness,
                single_spine_width=self.width, split_end_v=self.split_v, split_spread=self.spread,
                compact_profile=self.compact, scalp_bvh=bvh, ref_center=ref_c,
            )
            live.attach_live_recipe(
                wall, [c.name for c in curves], scalp_name=(head.name if head else ''), live=True,
                params={'samples_v': 14, 'extrude_thickness': float(self.thickness),
                        'single_spine_width': float(self.width), 'split_end_v': float(self.split_v),
                        'split_spread': float(self.spread), 'compact_profile': bool(self.compact)},
            )
            col.objects.link(wall)
            hops._select_exclusive(context, wall)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'y_branch', 'object': wall.name, **info})
        self.report({'INFO'}, rpt_('Created Y-branch hair lock {name}', name=wall.name))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_extras(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_extras'
    bl_label = 'Hair Modifiers & Custom Profile (Extras)'
    bl_description = 'Add procedural Curl, Noise, Twist, Thickness, Mask Extras or custom 2D/3-stage profiles to a hair lock'
    bl_options = {'REGISTER', 'UNDO'}

    extra_kind: bpy.props.EnumProperty(name='Extra', items=EXTRA_KIND_ITEMS, default='CURL')
    profile_shape: bpy.props.EnumProperty(name='Profile Shape', items=CUSTOM_PROFILE_ITEMS, default='DIAMOND')
    custom_profile_json: bpy.props.StringProperty(name='Custom 2D Points JSON', default='')
    turns: bpy.props.FloatProperty(name='Curl Turns', default=2.0, min=-8.0, max=8.0)
    radius: bpy.props.FloatProperty(name='Curl Radius', default=0.018, min=0.002, max=0.15, unit='LENGTH')
    amplitude: bpy.props.FloatProperty(name='Noise Amplitude', default=0.010, min=0.001, max=0.10, unit='LENGTH')
    frequency: bpy.props.FloatProperty(name='Noise Frequency', default=3.5, min=0.5, max=20.0)
    twist_deg: bpy.props.FloatProperty(name='Twist (deg)', default=90.0, min=-720.0, max=720.0)
    thickness_scale: bpy.props.FloatProperty(name='Thickness Scale', default=1.35, min=0.2, max=3.0)
    start_v: bpy.props.FloatProperty(name='Start V', default=0.15, min=0.0, max=0.95)
    end_v: bpy.props.FloatProperty(name='End V', default=1.0, min=0.05, max=1.0)
    affects_only: bpy.props.StringProperty(name='Mask Affects Only (CSV)', default='')

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def _build_extra_dict(self):
        k = self.extra_kind
        if k == 'CURL':
            return {'kind': 'CURL', 'turns': float(self.turns), 'radius': float(self.radius),
                    'start_v': float(self.start_v), 'end_v': float(self.end_v), 'thin_crowded': True}
        if k == 'NOISE':
            return {'kind': 'NOISE', 'amplitude': float(self.amplitude), 'frequency': float(self.frequency),
                    'start_v': float(self.start_v), 'end_v': float(self.end_v)}
        if k == 'TWIST':
            return {'kind': 'TWIST', 'weights': [[0.0, 0.0], [float(self.start_v), 0.0], [float(self.end_v), float(self.twist_deg)]]}
        if k == 'THICKNESS':
            return {'kind': 'THICKNESS', 'weights': [[0.0, 1.0], [float(self.start_v), 1.0], [0.5 * (self.start_v + self.end_v), float(self.thickness_scale)], [1.0, 1.0]]}
        if k == 'MASK':
            only = [s.strip().upper() for s in self.affects_only.split(',') if s.strip()]
            return {'kind': 'MASK', 'weights': [[0.0, 1.0], [float(self.start_v), 1.0], [float(self.end_v), 0.0]], 'affects_only': only}
        return None

    def execute(self, context):
        walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
        curves = hops._ordered_selected(context, 'CURVE')
        if not walls and not curves:
            self.report({'ERROR'}, rpt_('Select a Live hair wall or guide curve first'))
            return {'CANCELLED'}
        err = hops._require_writable(walls + curves)
        if err:
            self.report({'ERROR'}, err)
            return {'CANCELLED'}

        custom_prof = None
        if self.custom_profile_json.strip():
            try:
                custom_prof = hprof.normalize_profile_2d(json.loads(self.custom_profile_json))
            except (ValueError, TypeError) as error:
                self.report({'ERROR'}, str(error))
                return {'CANCELLED'}
        elif self.profile_shape != 'DIAMOND':
            custom_prof = self.profile_shape

        ex, updated = self._build_extra_dict(), []
        try:
            for wall in walls:
                rec = live.read_live_recipe(wall)
                if rec is None:
                    raise RefusalError(f'Hair wall {wall.name!r} is baked; bridge with Live mode or select curves', code='VALIDATION')
                params = dict(rec.get('params') or {})
                extras = [] if self.extra_kind == 'CLEAR' else list(params.get('extras') or [])
                if ex is not None:
                    extras.append(ex)
                params['extras'] = extras
                if custom_prof is not None:
                    params['custom_profile'] = custom_prof
                rec['params'] = params
                live.write_live_recipe(wall, rec)
                live.rebuild_live_wall(wall, scene=context.scene, force=True)
                updated.append(wall.name)

            if not walls and curves:
                head = curve_ops.find_head_ref(context, exclude=curves)
                bvh = core.build_world_bvh(head) if head is not None else None
                ref_c = core.head_world_center(head) if head is not None else None
                col = hops._home_collection(context, curves[0])
                sampled = [core.sample_curve_world(c, samples_v=18) for c in curves]
                extras = [ex] if ex is not None else []
                nm = hops._unique_name(bpy.data.objects, 'StylizedHairLock')
                wall, _info = core.build_wall_object(
                    nm, sampled, samples_v=18, extrude_thickness=0.016,
                    single_spine_width=0.040, tip_collapse=True,
                    custom_profile=custom_prof or self.profile_shape, extras=extras,
                    scalp_bvh=bvh, ref_center=ref_c,
                )
                live.attach_live_recipe(
                    wall, [c.name for c in curves], scalp_name=(head.name if head else ''), live=True,
                    params={'samples_v': 18, 'extrude_thickness': 0.016, 'single_spine_width': 0.040,
                            'tip_collapse': True, 'custom_profile': custom_prof or self.profile_shape, 'extras': extras},
                )
                col.objects.link(wall)
                hops._select_exclusive(context, wall)
                updated.append(wall.name)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        hops._set_result({'action': 'extras', 'extra_kind': self.extra_kind, 'objects': updated})
        self.report({'INFO'}, rpt_('Applied hair extra ({kind})', kind=self.extra_kind.lower()))
        return {'FINISHED'}


CLASSES = (
    ANGELO_OT_stylized_hair_live_toggle,
    ANGELO_OT_stylized_hair_mirror,
    ANGELO_OT_stylized_hair_scissors,
    ANGELO_OT_stylized_hair_branch,
    ANGELO_OT_stylized_hair_extras,
    *curve_ops.CLASSES,
)
