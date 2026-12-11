# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit-Mode & Object-Mode Hair Mesh Brushes (Nyanneco Editmode Brush parity + Island Auto-Masking).

Provides shape-key-safe, island-masked brushes that work directly on polygon hair meshes in BOTH
Object Mode and Edit Mode without tangling neighboring hair strands:
- ``CURVE_BRUSH``: bends the active connected hair island smoothly along a drawn 3D stroke while
  preserving local cross-section width/thickness (ideal for hair tip tweaks & hair shape keys!)
- ``SHAPE_GRAB``: rigid-preserving directional grab with smooth cubic falloff
- ``RELAX``: tangential Laplacian topology relaxation preserving silhouette volume
- ``SURFACE_SNAP``: pulls brushed vertices smoothly onto head/ear/layer colliders at ``offset_mm``
"""

import json
import math

try:
    import bmesh
    import bpy
    from mathutils import Vector
    _HAS_BPY = True
except ImportError:
    bmesh = bpy = Vector = None
    _HAS_BPY = False

from . import hair_sculpt_math as hmath
from .refusal_codes import RefusalError
from .ui_text import n_, plural_, rpt_

MESH_BRUSH_MODES = (
    ('CURVE_BRUSH', n_('Curve Brush'), 'Sweep hair tips along a 3D guide stroke with island auto-masking'),
    ('SHAPE_GRAB', n_('Shape-Preserving Grab'), 'Move hair lock tips smoothly while preserving cross-section'),
    ('RELAX', n_('Relax Topology'), 'Untangle pinched mesh loops tangentially while preserving silhouette'),
    ('SURFACE_SNAP', n_('Snap to Surface'), 'Pull brushed vertices onto head/ear/layer colliders at offset_mm'),
)


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _smoothstep(t):
    s = _clamp(t, 0.0, 1.0)
    return s * s * (3.0 - 2.0 * s)


def connected_island_indices(adj, seed_indices):
    """BFS connected components containing ``seed_indices`` (pure Python, host-testable)."""
    visited = set()
    stack = [int(i) for i in seed_indices if int(i) in adj]
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        for nb in adj.get(cur, ()):
            if nb not in visited:
                stack.append(nb)
    return visited


def deform_points_along_curve(
    world_coords,
    active_indices,
    stroke_pts,
    *,
    strength=1.0,
    preserve_root_frac=0.22,
    radius=0.08,
):
    """Shape-preserving Curve Brush math (pure Python): bends ``active_indices`` along ``stroke_pts``.

    Projects each active vertex onto the chord between its island root (highest/start end closest to
    ``stroke_pts[0]``) and tip, preserves its perpendicular cross-section offset, and maps its
    longitudinal frame onto ``stroke_pts`` so diamond/crescent cross-sections NEVER squash flat!
    """
    if not active_indices or len(stroke_pts) < 2:
        return dict()
    st = _clamp(float(strength), 0.0, 1.0)
    if st <= 1e-5:
        return dict()
    target = hmath.resample_polyline([tuple(map(float, p)) for p in stroke_pts], 16, cyclic=False)
    n_t = len(target)
    t_start, t_end = target[0], target[-1]
    t_axis = hmath.v_sub(t_end, t_start)
    t_len = hmath.v_len(t_axis)
    if t_len < 1e-5:
        return dict()

    # Estimate original island spine from active vertices sorted along stroke start->end direction.
    dir_n = hmath.v_norm(t_axis)
    proj_vals = [(i, hmath.v_dot(hmath.v_sub(world_coords[i], t_start), dir_n)) for i in active_indices]
    p_min = min(v for _, v in proj_vals)
    p_max = max(v for _, v in proj_vals)
    span = max(p_max - p_min, 1e-4)

    # Bin active vertices into 16 slices to compute the original local centerline of the strand.
    bins = [[] for _ in range(n_t)]
    for i, pv in proj_vals:
        u = _clamp((pv - p_min) / span, 0.0, 1.0)
        bins[min(n_t - 1, int(round(u * (n_t - 1))))].append(world_coords[i])

    orig_spine = []
    last_good = None
    for k in range(n_t):
        if bins[k]:
            c = tuple(sum(p[a] for p in bins[k]) / len(bins[k]) for a in range(3))
            orig_spine.append(c)
            last_good = c
        else:
            orig_spine.append(last_good)
    first_good = next((p for p in orig_spine if p is not None), t_start)
    orig_spine = [p if p is not None else first_good for p in orig_spine]
    # Fill empty trailing/leading bins linearly for smooth tangent frames.
    orig_spine = hmath.resample_polyline(orig_spine, n_t, cyclic=False)

    # Compute local frames (tangent, u_vec, v_vec) along orig_spine and target stroke.
    def _build_frames(seq):
        out_f = []
        prev_u = None
        for k in range(len(seq)):
            tg = hmath.v_norm(hmath.v_sub(seq[min(len(seq) - 1, k + 1)], seq[max(0, k - 1)]))
            if hmath.v_len(tg) < 1e-6:
                tg = dir_n
            if prev_u is None:
                ref = (1.0, 0.0, 0.0) if abs(tg[0]) < 0.85 else (0.0, 1.0, 0.0)
                u_v = hmath.v_norm(hmath.v_sub(ref, hmath.v_scale(tg, hmath.v_dot(ref, tg))))
            else:
                u_v = hmath.v_sub(prev_u, hmath.v_scale(tg, hmath.v_dot(prev_u, tg)))
                u_v = hmath.v_norm(u_v) if hmath.v_len(u_v) > 1e-5 else prev_u
            v_v = hmath.v_norm(hmath.v_cross(tg, u_v))
            prev_u = u_v
            out_f.append((tg, u_v, v_v))
        return out_f

    f_orig = _build_frames(orig_spine)
    f_targ = _build_frames(target)
    rad = max(float(radius), 1e-3)
    pr = _clamp(float(preserve_root_frac), 0.0, 0.85)

    updates = {}
    for i, pv in proj_vals:
        co = world_coords[i]
        u = _clamp((pv - p_min) / span, 0.0, 1.0)
        # Anchor root portion smoothly so hair stays rooted on scalp while tips sweep freely!
        root_w = _smoothstep((u - pr) / max(1.0 - pr, 1e-4)) if pr > 1e-4 else 1.0
        if root_w <= 1e-5:
            continue
        pos = u * (n_t - 1)
        k0 = min(n_t - 2, int(math.floor(pos)))
        frac = pos - k0
        c0 = hmath.v_lerp(orig_spine[k0], orig_spine[k0 + 1], frac)
        ct = hmath.v_lerp(target[k0], target[k0 + 1], frac)
        # Distance falloff relative to stroke proximity so far-away island parts stay calm if radius is small.
        d_stroke = min(hmath.v_dist(co, c0), hmath.v_dist(co, ct))
        r_w = 1.0 if d_stroke <= rad else max(0.0, 1.0 - _smoothstep((d_stroke - rad) / rad))
        w = st * root_w * r_w
        if w <= 1e-5:
            continue
        _tg0, u0, v0 = f_orig[k0]
        _tgt, ut, vt = f_targ[k0]
        rel = hmath.v_sub(co, c0)
        cu, cv = hmath.v_dot(rel, u0), hmath.v_dot(rel, v0)
        # Reconstruct cross-section offset rigidly in target frame!
        mapped = hmath.v_add(ct, hmath.v_add(hmath.v_scale(ut, cu), hmath.v_scale(vt, cv)))
        updates[i] = hmath.v_lerp(co, mapped, w)
    return updates


def relax_points_tangential(world_coords, normals, adj, active_indices, center, radius, *, strength=0.5, iterations=2):
    """Tangential Laplacian relaxation (pure Python): smooths pinched loops without shrinking silhouette."""
    coords = dict((i, world_coords[i]) for i in active_indices)
    st = _clamp(float(strength), 0.0, 1.0)
    rad = max(float(radius), 1e-4)
    c = tuple(map(float, center))
    for _ in range(max(1, int(iterations))):
        nxt = {}
        for i in active_indices:
            p = coords[i]
            dist = hmath.v_dist(p, c)
            if dist >= rad:
                continue
            nbs = [nb for nb in adj.get(i, ()) if nb in world_coords]
            if len(nbs) < 2:
                continue
            avg = tuple(sum(coords.get(nb, world_coords[nb])[a] for nb in nbs) / len(nbs) for a in range(3))
            diff = hmath.v_sub(avg, p)
            n = normals.get(i, (0.0, 0.0, 1.0))
            n_len = hmath.v_len(n)
            if n_len > 1e-6:
                nn = hmath.v_scale(n, 1.0 / n_len)
                # Remove normal component so relaxation slides along the hair surface without flattening!
                diff = hmath.v_sub(diff, hmath.v_scale(nn, hmath.v_dot(diff, nn)))
            w = (1.0 - _smoothstep(dist / rad)) * st
            nxt[i] = hmath.v_add(p, hmath.v_scale(diff, w))
        coords.update(nxt)
    return coords


def grab_points_shape_preserving(world_coords, active_indices, center, radius, delta, *, strength=0.8):
    """Shape-preserving directional grab with smooth cubic radial falloff (pure Python)."""
    rad = max(float(radius), 1e-4)
    st = _clamp(float(strength), 0.0, 1.0)
    c = tuple(map(float, center))
    dv = tuple(map(float, delta))
    out = {}
    for i in active_indices:
        p = world_coords[i]
        dist = hmath.v_dist(p, c)
        if dist >= rad:
            continue
        w = (1.0 - _smoothstep(dist / rad)) * st
        if w > 1e-5:
            out[i] = hmath.v_add(p, hmath.v_scale(dv, w))
    return out


# ---------------------------------------------------------------------------
# Blender Kernel (Object Mode + Edit Mode + Active Shape Key Safe!)
# ---------------------------------------------------------------------------

def apply_mesh_brush_to_object(
    obj,
    mode,
    *,
    stroke_pts=(),
    center=None,
    radius=0.06,
    delta=(0.0, 0.0, 0.0),
    strength=0.85,
    island_mask=True,
    preserve_root_frac=0.20,
    collider_bvh=None,
    offset_m=0.003,
    ref_center=None,
):
    """Apply a hair mesh brush directly to ``obj`` in Object Mode or Edit Mode (honors Shape Keys!)."""
    from . import hair_sculpt_collision as hcol
    if obj is None or obj.type != 'MESH' or obj.data is None or not len(obj.data.vertices):
        raise RefusalError('Hair mesh brush requires a non-empty MESH object', code='VALIDATION')
    mw = obj.matrix_world.copy()
    if abs(mw.to_3x3().determinant()) < 1e-8:
        raise RefusalError(f'Mesh {obj.name!r} has zero scale', code='VALIDATION')
    mw_inv = mw.inverted()
    m3_norm = mw.to_3x3().inverted().transposed()
    in_edit = (getattr(obj, 'mode', 'OBJECT') == 'EDIT' or bool(obj.data.is_editmode))

    bm = bmesh.from_edit_mesh(obj.data) if in_edit else bmesh.new()
    try:
        if not in_edit:
            bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        bm.normal_update()

        # Shape-key support in Object Mode: read/write active shape key layer when present!
        sk_layer = None
        if not in_edit and obj.data.shape_keys and obj.active_shape_key_index > 0:
            sk_name = obj.active_shape_key.name
            sk_layer = bm.verts.layers.shape.get(sk_name)

        world_coords = {}
        normals = {}
        adj = {}
        for v in bm.verts:
            co_local = v[sk_layer] if sk_layer is not None else v.co
            wco = mw @ co_local
            wn = (m3_norm @ v.normal)
            world_coords[v.index] = (float(wco.x), float(wco.y), float(wco.z))
            normals[v.index] = tuple(wn.normalized()) if wn.length > 1e-6 else (0.0, 0.0, 1.0)
            adj[v.index] = [e.other_vert(v).index for e in v.link_edges]

        if center is None:
            if stroke_pts:
                center = stroke_pts[len(stroke_pts) // 2]
            else:
                pts_all = list(world_coords.values())
                center = tuple(sum(p[a] for p in pts_all) / len(pts_all) for a in range(3))

        # Determine active vertex set: Edit Mode respects selected verts; island_mask isolates connected strand!
        if in_edit and any(v.select for v in bm.verts):
            candidate = {v.index for v in bm.verts if v.select}
        else:
            candidate = set(world_coords.keys())

        if island_mask and candidate:
            # Find nearest vertex to brush start/center and isolate its connected mesh island(s)!
            probe = tuple(map(float, stroke_pts[0] if stroke_pts else center))
            seed = min(candidate, key=lambda idx: hmath.v_dist(world_coords[idx], probe))
            island = connected_island_indices(adj, [seed])
            active = candidate & island
        else:
            active = candidate

        md = str(mode or 'RELAX').upper()
        if md == 'CURVE_BRUSH':
            if len(stroke_pts) < 2:
                raise RefusalError('Curve Brush requires a stroke with at least 2 world points', code='VALIDATION')
            updates = deform_points_along_curve(
                world_coords, active, stroke_pts, strength=strength,
                preserve_root_frac=preserve_root_frac, radius=radius,
            )
        elif md == 'SHAPE_GRAB':
            updates = grab_points_shape_preserving(world_coords, active, center, radius, delta, strength=strength)
        elif md == 'SURFACE_SNAP':
            if collider_bvh is None:
                raise RefusalError('Surface Snap brush requires a head or collider mesh in the scene', code='VALIDATION')
            updates = {}
            rad = max(float(radius), 1e-4)
            st = _clamp(float(strength), 0.0, 1.0)
            for idx in active:
                p = world_coords[idx]
                dist = hmath.v_dist(p, center)
                if dist >= rad:
                    continue
                snapped = hcol.project_points_to_bvh([p], collider_bvh, clearance_m=offset_m,
                                                     ref_center=ref_center, snap_to_surface=True)[0]
                w = (1.0 - _smoothstep(dist / rad)) * st
                updates[idx] = hmath.v_lerp(p, snapped, w)
        else:  # RELAX
            updates = relax_points_tangential(
                world_coords, normals, adj, active, center, radius, strength=strength, iterations=2,
            )

        moved_count = 0
        for idx, new_w in updates.items():
            if hmath.v_dist(world_coords[idx], new_w) < 1e-7:
                continue
            new_local = mw_inv @ Vector(new_w)
            v = bm.verts[idx]
            if sk_layer is not None:
                v[sk_layer] = new_local
            else:
                v.co = new_local
            moved_count += 1

        if collider_bvh is not None and offset_m > 0.0 and md in ('CURVE_BRUSH', 'SHAPE_GRAB'):
            # Optional post-brush collision clearance on moved vertices (keeps shape keys clean too!).
            for idx in updates:
                v = bm.verts[idx]
                co_w = mw @ (v[sk_layer] if sk_layer is not None else v.co)
                cleared = hcol.project_points_to_bvh([tuple(co_w)], collider_bvh, clearance_m=offset_m,
                                                     ref_center=ref_center, snap_to_surface=False)[0]
                if hmath.v_dist(tuple(co_w), cleared) > 1e-6:
                    cl_local = mw_inv @ Vector(cleared)
                    if sk_layer is not None:
                        v[sk_layer] = cl_local
                    else:
                        v.co = cl_local

        bm.normal_update()
        if in_edit:
            bmesh.update_edit_mesh(obj.data)
        else:
            bm.to_mesh(obj.data)
            obj.data.update()
        return {
            'object': obj.name, 'mode': md, 'active_verts': len(active),
            'moved_verts': moved_count, 'island_masked': bool(island_mask),
            'edit_mode': in_edit, 'shape_key': (obj.active_shape_key.name if sk_layer is not None else ''),
        }
    finally:
        if not in_edit:
            bm.free()


if _HAS_BPY:
    from . import hair_sculpt_core as core, hair_sculpt_curve_ops as curve_ops, hair_sculpt_ops as hops
    from .hair_sculpt_spec import PANEL_TAG, SCALP_REF_PROP, WALL_TAG

    class ANGELO_OT_stylized_hair_mesh_brush(bpy.types.Operator):
        bl_idname = 'angelo.stylized_hair_mesh_brush'
        bl_label = 'Hair Mesh Brush (Curve Brush / Relax / Grab / Snap)'
        bl_description = 'Edit hair mesh tips & shape keys in Object or Edit Mode with automatic connected-island masking'
        bl_options = {'REGISTER', 'UNDO'}

        mode: bpy.props.EnumProperty(name='Brush Mode', items=MESH_BRUSH_MODES, default='RELAX')
        radius: bpy.props.FloatProperty(name='Radius', default=0.12, min=0.005, max=2.0, unit='LENGTH')
        strength: bpy.props.FloatProperty(name='Strength', default=0.80, min=0.05, max=1.0)
        island_mask: bpy.props.BoolProperty(name='Auto-Mask Connected Strand', default=True)
        preserve_root_frac: bpy.props.FloatProperty(name='Anchor Root Fraction', default=0.22, min=0.0, max=0.8)
        offset_mm: bpy.props.FloatProperty(name='Surface Offset (mm)', default=3.0, min=0.0, max=30.0)
        delta: bpy.props.FloatVectorProperty(name='Grab Delta', size=3, default=(0.0, 0.0, 0.0))
        stroke_json: bpy.props.StringProperty(name='Curve Brush Stroke JSON', default='')

        @classmethod
        def poll(cls, context):
            return context.scene is not None and context.mode in {'OBJECT', 'EDIT_MESH'}

        def execute(self, context):
            obj = context.active_object
            if obj is None or obj.type != 'MESH':
                meshes = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
                obj = meshes[0] if meshes else None
            if obj is None:
                self.report({'ERROR'}, rpt_(hops.NEED_MESH_ERR))
                return {'CANCELLED'}
            for blk in (obj, obj.data):
                if blk is not None and (blk.library is not None or getattr(blk, 'override_library', None) is not None):
                    self.report({'ERROR'}, rpt_(hops.LINKED_ERR, name=obj.name))
                    return {'CANCELLED'}

            stroke_pts = []
            if self.stroke_json.strip():
                try:
                    raw = json.loads(self.stroke_json)
                    stroke_pts = [tuple(map(float, p)) for p in raw]
                except (ValueError, TypeError) as err:
                    self.report({'ERROR'}, str(err))
                    return {'CANCELLED'}
            elif self.mode == 'CURVE_BRUSH':
                curves = [o for o in context.selected_objects if o.type == 'CURVE']
                if curves:
                    stroke_pts = core.sample_curve_world(curves[0], samples_v=16)

            head = (context.scene.objects.get(obj.get(SCALP_REF_PROP, ''))
                    or curve_ops.find_head_ref(context, exclude=(obj,)))
            colliders = [head] if head is not None else [
                o for o in context.scene.objects
                if o != obj and o.type == 'MESH' and o.data is not None and len(o.data.polygons) > 0
                and not o.get(WALL_TAG) and not o.get(PANEL_TAG) and o.visible_get()
            ]
            bvh = core.build_multi_world_bvh(colliders) if colliders else None
            ref_obj = head if head is not None else (colliders[0] if colliders else None)
            ref_c = core.head_world_center(ref_obj) if ref_obj is not None else None
            try:
                res = apply_mesh_brush_to_object(
                    obj, self.mode, stroke_pts=stroke_pts, radius=self.radius, delta=tuple(self.delta),
                    strength=self.strength, island_mask=self.island_mask, preserve_root_frac=self.preserve_root_frac,
                    collider_bvh=bvh, offset_m=float(self.offset_mm) * 0.001, ref_center=ref_c,
                )
            except (RefusalError, ValueError, RuntimeError) as error:
                self.report({'ERROR'}, str(error))
                return {'CANCELLED'}
            hops._set_result({'action': 'mesh_brush', **res})
            self.report({'INFO'}, rpt_('Applied {mode} to {verts}',
                                       mode=self.mode.lower().replace('_', ' '),
                                       verts=plural_(res['moved_verts'], '{count} vertex', '{count} vertices')))
            return {'FINISHED'}

    CLASSES = (ANGELO_OT_stylized_hair_mesh_brush,)
else:
    CLASSES = ()
