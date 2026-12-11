# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Curve & topology artist operators for Angelo's Stylized Hair Toolkit:
Crown Parting & Whorl attachment, Anchor Sculpt Brush (Smooth/Inflate/Shrink/Move),
Average Curve, Optimize Anchors, Edges-to-Curves extraction, and Hair Wall Gap Fill.
"""

import bmesh
import bpy
from mathutils import Vector

from . import (
    hair_sculpt_branch_math as hbranch,
    hair_sculpt_core as core,
    hair_sculpt_live as live,
    hair_sculpt_math as hmath,
    hair_sculpt_ops as hops,
)
from .hair_sculpt_spec import PARTING_TAG, SCALP_REF_PROP, WALL_TAG
from .ui_text import n_, plural_, rpt_

PARTING_STYLE_ITEMS = (
    ('CENTER', n_('Center Part'), ''), ('LEFT_SIDE', n_('Left Part'), ''),
    ('RIGHT_SIDE', n_('Right Part'), ''), ('DIAGONAL', n_('Diagonal Part'), ''),
    ('WHORL', n_('Crown Whorl'), ''),
)
CROWN_ACTION_ITEMS = (
    ('CREATE_PARTING', n_('Create Parting'), ''), ('ATTACH', n_('Attach Roots'), ''),
    ('DETACH', n_('Detach Roots'), ''),
)
BRUSH_ACTION_ITEMS = (
    ('SMOOTH', n_('Smooth Anchors'), ''), ('INFLATE', n_('Inflate Outward'), ''),
    ('SHRINK', n_('Shrink Inward'), ''), ('MOVE', n_('Move Anchors'), ''),
    ('AVERAGE', n_('Average Curve'), ''), ('OPTIMIZE', n_('Optimize Anchors'), ''),
)


def rewrite_curve_points(curve_obj, pts_world):
    """Overwrite ``curve_obj``'s first spline cleanly in local space with smooth auto handles."""
    mw_inv = curve_obj.matrix_world.inverted()
    local_pts = [mw_inv @ Vector(p) for p in pts_world]
    cdata = curve_obj.data
    cdata.splines.clear()
    sp = cdata.splines.new('BEZIER')
    sp.bezier_points.add(len(local_pts) - 1)
    handles = core._bezier_auto_handles(local_pts, cyclic=False)
    for bp, co, (hl, hr) in zip(sp.bezier_points, local_pts, handles):
        bp.co, bp.handle_left, bp.handle_right = co, hl, hr
        bp.handle_left_type = bp.handle_right_type = 'FREE'
    cdata.update_tag()


def find_head_ref(context, exclude=()):
    scalp = hops._find_scalp_mesh(context, exclude=exclude)
    if scalp is not None:
        return scalp
    for obj in context.scene.objects:
        if obj.type == 'MESH' and not obj.get(WALL_TAG) and not obj.get('angelo_hair_panel'):
            if hops.is_character_mesh(obj):
                return obj
    return None


def rebuild_referencing_walls(scene, curve_names):
    rebuilt = 0
    for wname in live._referenced_live_walls(scene, set(curve_names)):
        wobj = scene.objects.get(wname)
        if wobj is not None and live.rebuild_live_wall(wobj, scene=scene) is not None:
            rebuilt += 1
    return rebuilt


class ANGELO_OT_stylized_hair_crown(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_crown'
    bl_label = 'Crown Parting & Whorl Connector'
    bl_description = 'Place a scalp-fitted crown parting or whorl curve and attach/detach hair guide roots to it'
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.EnumProperty(name='Action', items=CROWN_ACTION_ITEMS, default='CREATE_PARTING')
    style: bpy.props.EnumProperty(name='Style', items=PARTING_STYLE_ITEMS, default='CENTER')
    side_offset: bpy.props.FloatProperty(name='Part Offset', default=0.0, min=-0.65, max=0.65)
    takeoff_lift_mm: bpy.props.FloatProperty(name='Root Arch Lift (mm)', default=8.0, min=0.0, max=30.0)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        curves = hops._ordered_selected(context, 'CURVE')
        if self.action == 'CREATE_PARTING':
            head = find_head_ref(context, exclude=curves)
            wf = core.head_world_frame(head) if head is not None else {'center': (0.0, 0.0, 0.0), 'radii': (0.10, 0.11, 0.12)}
            bvh = core.build_world_bvh(head) if head is not None else None
            pts = hbranch.generate_parting_line(wf['center'], wf['radii'], style=self.style, side_offset=self.side_offset)
            col = hops._home_collection(context, head)
            nm = hops._unique_name(bpy.data.objects, f'HairParting_{self.style.title()}')
            pobj, _s = core.create_guide_curve(
                nm, pts, scalp_bvh=bvh, clearance_m=0.004, ref_center=wf['center'], snap_to_scalp=(bvh is not None),
            )
            pobj[PARTING_TAG] = self.style
            if head is not None:
                pobj[SCALP_REF_PROP] = head.name
            col.objects.link(pobj)
            hops._select_exclusive(context, pobj)
            hops._set_result({'action': 'create_parting', 'object': pobj.name, 'style': self.style})
            self.report({'INFO'}, rpt_('Created crown parting {name}', name=pobj.name))
            return {'FINISHED'}

        partings = [c for c in curves if c.get(PARTING_TAG)]
        targets = [c for c in curves if not c.get(PARTING_TAG)]
        if self.action == 'DETACH':
            walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
            for w in walls:
                rec = live.read_live_recipe(w)
                if rec is not None and rec.get('parting_name'):
                    rec['parting_name'] = ''
                    live.write_live_recipe(w, rec)
                    live.rebuild_live_wall(w, scene=context.scene, force=True)
            hops._set_result({'action': 'detach_parting', 'count': len(walls)})
            return {'FINISHED'}

        part = partings[0] if partings else next((o for o in context.scene.objects if o.type == 'CURVE' and o.get(PARTING_TAG)), None)
        if part is None or not targets:
            self.report({'ERROR'}, rpt_('Create a Crown Parting first and select guide curves to attach'))
            return {'CANCELLED'}
        err = hops._require_writable(targets)
        if err:
            self.report({'ERROR'}, err)
            return {'CANCELLED'}
        head = context.scene.objects.get(part.get(SCALP_REF_PROP, '')) or find_head_ref(context, exclude=curves)
        ref_c = core.head_world_center(head) if head is not None else None
        p_pts = core.sample_curve_world(part, samples_v=16)
        for cobj in targets:
            pts = core.sample_curve_world(cobj, samples_v=14)
            snapped = hbranch.snap_curve_root_to_parting(
                pts, p_pts, takeoff_lift=float(self.takeoff_lift_mm) * 0.001, ref_center=ref_c,
            )
            rewrite_curve_points(cobj, snapped)
        rebuild_referencing_walls(context.scene, [c.name for c in targets])
        hops._set_result({'action': 'attach_parting', 'parting': part.name, 'count': len(targets)})
        self.report({'INFO'}, rpt_('Attached {curves} to parting', curves=plural_(len(targets), '{count} curve', '{count} curves')))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_brush(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_brush'
    bl_label = 'Hair Anchor Brush & Curve Cleanup'
    bl_description = 'Sculpt hair guide curve anchors (Smooth/Inflate/Shrink/Move), build an Average Curve, or Optimize Anchors'
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.EnumProperty(name='Action', items=BRUSH_ACTION_ITEMS, default='SMOOTH')
    radius: bpy.props.FloatProperty(name='Brush Radius', default=0.50, min=0.01, max=5.0, unit='LENGTH')
    strength: bpy.props.FloatProperty(name='Strength', default=0.55, min=0.05, max=1.0)
    delta: bpy.props.FloatVectorProperty(name='Move Delta', size=3, default=(0.0, 0.0, 0.0))
    tolerance: bpy.props.FloatProperty(name='Optimize Tolerance', default=0.004, min=0.0002, max=0.05, unit='LENGTH')

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        curves = hops._ordered_selected(context, 'CURVE')
        if not curves:
            self.report({'ERROR'}, rpt_('Select one or more hair guide curves first'))
            return {'CANCELLED'}
        err = hops._require_writable(curves)
        if err:
            self.report({'ERROR'}, err)
            return {'CANCELLED'}

        if self.action == 'AVERAGE':
            if len(curves) < 2:
                self.report({'ERROR'}, rpt_(hops.NEED_CURVES_ERR))
                return {'CANCELLED'}
            avg = hbranch.average_polylines([core.sample_curve_world(c, samples_v=14) for c in curves], samples_v=14)
            col = hops._home_collection(context, curves[0])
            nm = hops._unique_name(bpy.data.objects, 'HairGuide_Avg')
            cobj, _s = core.create_guide_curve(nm, avg, weld_radius=0.0)
            col.objects.link(cobj)
            hops._select_exclusive(context, cobj)
            hops._set_result({'action': 'average_curve', 'object': cobj.name})
            self.report({'INFO'}, rpt_('Created average guide curve {name}', name=cobj.name))
            return {'FINISHED'}

        head = find_head_ref(context, exclude=curves)
        ref_c = core.head_world_center(head) if head is not None else (0.0, 0.0, 0.0)
        for cobj in curves:
            pts = core.sample_curve_world(cobj, samples_v=16)
            if self.action == 'OPTIMIZE':
                new_pts = hbranch.optimize_polyline_anchors(pts, tolerance=self.tolerance)
            else:
                center = tuple(sum(p[a] for p in pts) / len(pts) for a in range(3))
                new_pts = hbranch.sculpt_polyline_brush(
                    pts, center, self.radius, mode=self.action, delta=tuple(self.delta),
                    strength=self.strength, ref_center=ref_c,
                )
            rewrite_curve_points(cobj, new_pts)
        rebuild_referencing_walls(context.scene, [c.name for c in curves])
        hops._set_result({'action': f'brush_{self.action.lower()}', 'count': len(curves)})
        self.report({'INFO'}, rpt_('Updated {curves}', curves=plural_(len(curves), '{count} guide curve', '{count} guide curves')))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_edges_to_curves(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_edges_to_curves'
    bl_label = 'Hair Mesh Edges to Guide Curves'
    bl_description = 'Convert selected or boundary edge chains on a mesh into editable Angelo hair guide curves'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        meshes = [m for m in hops._ordered_selected(context, 'MESH') if not m.get('angelo_hair_panel')]
        if not meshes:
            self.report({'ERROR'}, rpt_(hops.NEED_MESH_ERR))
            return {'CANCELLED'}
        obj = meshes[0]
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            from . import mesh_transform
            mesh_transform.bake(bm, obj.matrix_world)
            sel_edges = [e for e in bm.edges if e.select] or [e for e in bm.edges if len(e.link_faces) == 1]
            if not sel_edges:
                sel_edges = list(bm.edges[:min(len(bm.edges), 32)])
            adj = {}
            for e in sel_edges:
                a, b = e.verts[0].index, e.verts[1].index
                adj.setdefault(a, []).append(b)
                adj.setdefault(b, []).append(a)
            bm.verts.ensure_lookup_table()
            visited_e, chains = set(), []
            for st in [v for v, nbs in adj.items() if len(nbs) == 1] + list(adj.keys()):
                for nb in adj.get(st, ()):
                    ek = (min(st, nb), max(st, nb))
                    if ek in visited_e:
                        continue
                    chain, cur = [st, nb], nb
                    visited_e.add(ek)
                    while True:
                        nxt = next((x for x in adj.get(cur, ()) if (min(cur, x), max(cur, x)) not in visited_e), None)
                        if nxt is None:
                            break
                        visited_e.add((min(cur, nxt), max(cur, nxt)))
                        chain.append(nxt)
                        cur = nxt
                    if len(chain) >= 2:
                        pts = [tuple(bm.verts[vi].co) for vi in chain]
                        if pts[-1][2] > pts[0][2]:
                            pts.reverse()
                        chains.append(pts)
        finally:
            bm.free()

        if not chains:
            self.report({'ERROR'}, rpt_('No edge chains found to extract as guide curves'))
            return {'CANCELLED'}
        col = hops._home_collection(context, obj)
        created = []
        for idx, pts in enumerate(chains[:16]):
            nm = hops._unique_name(bpy.data.objects, f'{obj.name[:48]}_Guide{idx + 1}')
            cobj, _s = core.create_guide_curve(nm, pts, weld_radius=0.0)
            col.objects.link(cobj)
            created.append(cobj.name)
        hops._set_result({'action': 'edges_to_curves', 'curves': created, 'count': len(created)})
        self.report({'INFO'}, rpt_('Extracted {curves}', curves=plural_(len(created), '{count} guide curve', '{count} guide curves')))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_fill_gap(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_fill_gap'
    bl_label = 'Fill Hair Wall Gap'
    bl_description = 'Bridge the closest side edges between two selected hair walls to fill a scalp gap cleanly'
    bl_options = {'REGISTER', 'UNDO'}

    thickness: bpy.props.FloatProperty(name='Thickness', default=0.014, min=0.0, max=0.2, unit='LENGTH')

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == 'OBJECT'

    def execute(self, context):
        walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
        if len(walls) < 2:
            self.report({'ERROR'}, rpt_('Select two hair walls to bridge the gap between them'))
            return {'CANCELLED'}
        w_a, w_b = walls[0], walls[1]

        def _border_rails(obj):
            mw = obj.matrix_world
            vs = [tuple(mw @ v.co) for v in obj.data.vertices]
            bins = 10
            z_hi, z_lo = max(p[2] for p in vs), min(p[2] for p in vs)
            span = max(z_hi - z_lo, 1e-4)
            r_min, r_max = [], []
            for k in range(bins):
                zt = z_hi - span * (k / float(bins - 1))
                band = sorted(vs, key=lambda p: abs(p[2] - zt))[:max(4, len(vs) // bins)]
                r_min.append(min(band, key=lambda p: p[0]))
                r_max.append(max(band, key=lambda p: p[0]))
            return r_min, r_max

        a0, a1 = _border_rails(w_a)
        b0, b1 = _border_rails(w_b)
        c1, c2 = min(((a0, b0), (a0, b1), (a1, b0), (a1, b1)),
                     key=lambda pair: sum(hmath.v_dist(p, q) for p, q in zip(pair[0], pair[1])))
        head = find_head_ref(context, exclude=walls)
        bvh = core.build_world_bvh(head) if head is not None else None
        ref_c = core.head_world_center(head) if head is not None else None
        col = hops._home_collection(context, w_a)
        nm = hops._unique_name(bpy.data.objects, 'HairGapFill')
        fill_obj, info = core.build_wall_object(
            nm, [c1, c2], samples_v=10, extrude_thickness=self.thickness,
            profile='DIAMOND', compact_profile=True, scalp_bvh=bvh, ref_center=ref_c,
        )
        for m in w_a.data.materials:
            fill_obj.data.materials.append(m)
        col.objects.link(fill_obj)
        hops._select_exclusive(context, fill_obj)
        hops._set_result({'action': 'fill_gap', 'object': fill_obj.name, **info})
        self.report({'INFO'}, rpt_('Filled gap with {name}', name=fill_obj.name))
        return {'FINISHED'}


CLASSES = (
    ANGELO_OT_stylized_hair_crown,
    ANGELO_OT_stylized_hair_brush,
    ANGELO_OT_stylized_hair_edges_to_curves,
    ANGELO_OT_stylized_hair_fill_gap,
)
