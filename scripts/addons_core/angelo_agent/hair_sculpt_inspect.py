# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive Hair Topology, Normals, Layers & UV Flow Inspection Overlay (HairHarpy Topology Room parity)
plus one-click Smooth Crown Normals and Tip-Safe Ink Outline operators.

Zero ``.blend`` mutation occurs inside inspection overlays; all GPU draw handlers tear down cleanly on
``OFF``, ``load_pre``, and add-on ``unregister``.
"""

import bmesh
import bpy
from bpy.app.handlers import persistent
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import (
    action_anime_shaders,
    hair_sculpt_collision as hcol,
    hair_sculpt_core as core,
    hair_sculpt_curve_ops as curve_ops,
    hair_sculpt_ops as hops,
    ui_tokens,
)
from .hair_sculpt_spec import LAYER_TAG, PANEL_TAG, SCALP_REF_PROP, WALL_TAG
from .ui_text import n_, plural_, rpt_

INSPECT_MODES = (
    ('OFF', n_('Off'), 'Hide hair inspection overlay'),
    ('TOPOLOGY', n_('Topology'), 'Audit tri budget, non-manifold/boundary edges, and scalp clipping'),
    ('NORMALS', n_('Normals'), 'Visualize split vertex normal combs across crown dome and tips'),
    ('LAYERS', n_('Layers'), 'Color-code locks by angelo_hair_layer (L1..L5)'),
    ('UV_FLOW', n_('UV Flow'), 'Audit root-to-tip V-UV continuity and zero-area UV faces'),
    ('LOCK_ID', n_('Lock ID'), 'Color-code each individual hair strand with a distinct solid pastel ID hue'),
)


def lock_id_pastel_rgba(lock_key, alpha=0.90):
    """Deterministic golden-angle pastel RGBA per hair lock ID for clear viewport separation."""
    h_val = sum((i + 1) * ord(ch) for i, ch in enumerate(str(lock_key)))
    hue = (h_val * 0.618033988749895) % 1.0
    sat, val = 0.42, 0.92
    i = int(hue * 6.0)
    f = hue * 6.0 - i
    p, q, t = val * (1.0 - sat), val * (1.0 - f * sat), val * (1.0 - (1.0 - f) * sat)
    r, g, b = ((val, t, p), (q, val, p), (p, val, t), (p, q, val), (t, p, val), (val, p, q))[i % 6]
    return (round(r, 4), round(g, 4), round(b, 4), float(alpha))

_LAYER_PALETTE = (
    (0.24, 0.78, 0.85, 0.88),
    (0.32, 0.86, 0.52, 0.88),
    (0.95, 0.78, 0.24, 0.88),
    (0.96, 0.50, 0.28, 0.88),
    (0.86, 0.36, 0.78, 0.88),
)

_STATE = {
    'mode': 'OFF',
    'scene_name': '',
    'metrics': {},
    'boundary_lines': [],
    'clip_points': [],
    'normal_lines': [],
    'layer_lines': {},
    'lock_id_tris': {},
    'lock_id_lines': {},
    'handle_3d': None,
    'handle_hud': None,
}


def active_inspect_mode():
    return _STATE['mode']


def last_inspect_metrics():
    return dict(_STATE['metrics'])


def audit_hair_scene(scene, *, max_normal_samples=480):
    """Read-only audit of every stylized hair wall in ``scene`` (tris, manifoldness, clips, normals, UVs, layers)."""
    walls = [o for o in scene.objects if o.type == 'MESH' and o.data is not None and o.get(WALL_TAG)]
    # Gather potential head/ear colliders for clip detection
    colliders = []
    for o in scene.objects:
        if o.type == 'MESH' and o.data is not None and not o.get(WALL_TAG) and not o.get(PANEL_TAG):
            if hops.is_character_mesh(o) or any(w.get(SCALP_REF_PROP) == o.name for w in walls):
                colliders.append(o)
    col_bvh = core.build_multi_world_bvh(colliders) if colliders else None

    total_tris = 0
    total_verts = 0
    boundary_lines = []
    clip_points = []
    normal_lines = []
    layer_lines = {}
    lock_id_tris = {}
    lock_id_lines = {}
    uv_missing_locks = 0
    uv_bad_faces = 0
    normal_stride = max(1, sum(len(w.data.vertices) for w in walls) // max(1, max_normal_samples))

    for w in walls:
        mesh = w.data
        mw = w.matrix_world
        m3 = mw.to_3x3()
        total_verts += len(mesh.vertices)
        total_tris += sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)
        layer = str(w.get(LAYER_TAG) or 'Unlayered')
        l_bucket = layer_lines.setdefault(layer, [])
        lock_key = str(w.get('angelo_hair_lock_id') or w.name)
        lid_tri_b = lock_id_tris.setdefault(lock_key, [])
        lid_line_b = lock_id_lines.setdefault(lock_key, [])

        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            for f in bm.faces:
                vs = [tuple(mw @ v.co) for v in f.verts]
                if len(vs) >= 3:
                    for k in range(1, len(vs) - 1):
                        lid_tri_b.extend([vs[0], vs[k], vs[k + 1]])
            for e in bm.edges:
                a = tuple(mw @ e.verts[0].co)
                b = tuple(mw @ e.verts[1].co)
                if len(e.link_faces) != 2:
                    boundary_lines.extend([a, b])
                if len(l_bucket) < 1600:
                    l_bucket.extend([a, b])
                if len(lid_line_b) < 800:
                    lid_line_b.extend([a, b])
            if col_bvh is not None:
                for v in bm.verts:
                    p = mw @ v.co
                    loc, norm, _fi, _d = col_bvh.find_nearest(p)
                    if loc is not None and norm.length > 1e-6 and (p - loc).dot(norm.normalized()) < -0.0005:
                        clip_points.append(tuple(p))
            uv_layer = bm.loops.layers.uv.active
            if uv_layer is None:
                uv_missing_locks += 1
            else:
                for f in bm.faces:
                    uvs = [lp[uv_layer].uv for lp in f.loops]
                    if len(uvs) >= 3:
                        u0 = uvs[0]
                        for k in range(1, len(uvs) - 1):
                            a, b = uvs[k], uvs[k + 1]
                            area2 = abs((a.x - u0.x) * (b.y - u0.y) - (b.x - u0.x) * (a.y - u0.y))
                            if area2 < 1e-8:
                                uv_bad_faces += 1
                                break
        finally:
            bm.free()

        # Sample corner normals (Blender 5.3) for visual crown-dome comb inspection
        has_cn = hasattr(mesh, 'corner_normals') and len(mesh.corner_normals) == len(mesh.loops)
        for li in range(0, len(mesh.loops), max(1, normal_stride * 3)):
            lp = mesh.loops[li]
            p = mw @ mesh.vertices[lp.vertex_index].co
            n_loc = Vector(mesh.corner_normals[li].vector) if has_cn else Vector(mesh.vertices[lp.vertex_index].normal)
            n_w = (m3 @ n_loc).normalized() if n_loc.length > 1e-6 else Vector((0.0, 0.0, 1.0))
            normal_lines.extend([tuple(p), tuple(p + n_w * 0.016)])

    metrics = {
        'locks': len(walls),
        'verts': total_verts,
        'tris': total_tris,
        'belle_budget_pct': round(100.0 * total_tris / 4500.0, 1) if total_tris else 0.0,
        'boundary_edges': len(boundary_lines) // 2,
        'clip_verts': len(clip_points),
        'layers': sorted(layer_lines.keys()),
        'uv_missing_locks': uv_missing_locks,
        'uv_degenerate_faces': uv_bad_faces,
    }
    return metrics, boundary_lines, clip_points, normal_lines, layer_lines, lock_id_tris, lock_id_lines


def _draw_inspect_3d():
    if bpy.app.background or _STATE['mode'] == 'OFF':
        return
    mode = _STATE['mode']
    with ui_tokens.themed():
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        shader.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
        gpu.state.blend_set('ALPHA')
        prev_depth = gpu.state.depth_test_get()
        try:
            gpu.state.depth_test_set('NONE')
            if mode == 'TOPOLOGY':
                if _STATE['boundary_lines']:
                    shader.uniform_float('lineWidth', 2.8)
                    shader.uniform_float('color', ui_tokens.CORAL)
                    batch_for_shader(shader, 'LINES', {'pos': _STATE['boundary_lines']}).draw(shader)
                if _STATE['clip_points']:
                    pt_sh = gpu.shader.from_builtin('UNIFORM_COLOR')
                    gpu.state.point_size_set(7.5)
                    pt_sh.uniform_float('color', ui_tokens.AMBER)
                    batch_for_shader(pt_sh, 'POINTS', {'pos': _STATE['clip_points']}).draw(pt_sh)
                    gpu.state.point_size_set(1.0)
            elif mode == 'NORMALS' and _STATE['normal_lines']:
                shader.uniform_float('lineWidth', 1.6)
                shader.uniform_float('color', ui_tokens.alpha(ui_tokens.TEAL, 0.85))
                batch_for_shader(shader, 'LINES', {'pos': _STATE['normal_lines']}).draw(shader)
            elif mode == 'LAYERS':
                shader.uniform_float('lineWidth', 1.5)
                for idx, (_lname, segs) in enumerate(sorted(_STATE['layer_lines'].items())):
                    if segs:
                        shader.uniform_float('color', _LAYER_PALETTE[idx % len(_LAYER_PALETTE)])
                        batch_for_shader(shader, 'LINES', {'pos': segs}).draw(shader)
            elif mode == 'LOCK_ID':
                gpu.state.depth_test_set('LESS_EQUAL')
                tri_sh = gpu.shader.from_builtin('UNIFORM_COLOR')
                for lock_key, tris in sorted(_STATE['lock_id_tris'].items()):
                    if tris:
                        tri_sh.uniform_float('color', lock_id_pastel_rgba(lock_key, alpha=0.82))
                        batch_for_shader(tri_sh, 'TRIS', {'pos': tris}).draw(tri_sh)
                shader.uniform_float('lineWidth', 1.2)
                shader.uniform_float('color', (0.08, 0.09, 0.12, 0.55))
                for _lk, segs in sorted(_STATE['lock_id_lines'].items()):
                    if segs:
                        batch_for_shader(shader, 'LINES', {'pos': segs}).draw(shader)
        finally:
            gpu.state.depth_test_set(prev_depth)
            gpu.state.blend_set('NONE')


def _draw_inspect_hud():
    if bpy.app.background or _STATE['mode'] == 'OFF':
        return
    from . import chat_view, ui_kit
    region = getattr(bpy.context, 'region', None)
    if region is None:
        return
    m = _STATE['metrics']
    mode = _STATE['mode']
    if mode == 'TOPOLOGY':
        txt = (f"Hair Topo · {m.get('tris', 0):,} tris ({m.get('belle_budget_pct', 0)}% Belle) · "
               f"{m.get('boundary_edges', 0)} open · {m.get('clip_verts', 0)} clips")
    elif mode == 'NORMALS':
        txt = f"Hair Normals · {m.get('locks', 0)} locks · smooth crown combs"
    elif mode == 'LAYERS':
        txt = f"Hair Layers · {len(m.get('layers', ()))} layer groups · {m.get('locks', 0)} locks"
    elif mode == 'LOCK_ID':
        txt = f"Hair Lock IDs · {m.get('locks', 0)} strands · distinct pastel IDs"
    else:
        txt = f"Hair UV Flow · {m.get('uv_missing_locks', 0)} missing · {m.get('uv_degenerate_faces', 0)} zero-UV faces"

    with ui_tokens.themed():
        tw = chat_view.measure(txt, 12.0, font=0, scale=1.0)
        bw, bh = tw + 24.0, 28.0
        x, y = max(16.0, 0.5 * (region.width - bw)), max(16.0, region.height - 54.0)
        gpu.state.blend_set('ALPHA')
        try:
            chat_view.shape(x, y, bw, bh, ui_tokens.OVERLAY_FILL, 14.0)
            ui_kit.outline((x, y, bw, bh), 14.0, 1.0, ui_tokens.DARK["EDGE"])
            chat_view.text(txt, x + 12.0, y + 8.0, 12.0, ui_tokens.OVERLAY_TEXT, font=0)
        finally:
            gpu.state.blend_set('NONE')


def clear_inspect():
    _STATE['mode'] = 'OFF'
    _STATE['metrics'] = {}
    _STATE['boundary_lines'] = []
    _STATE['clip_points'] = []
    _STATE['normal_lines'] = []
    _STATE['layer_lines'] = {}
    _STATE['lock_id_tris'] = {}
    _STATE['lock_id_lines'] = {}
    for key in ('handle_3d', 'handle_hud'):
        h = _STATE.get(key)
        if h is not None:
            _STATE[key] = None
            try:
                bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
            except (ValueError, ReferenceError, RuntimeError):
                pass


def set_inspect_mode(mode, scene=None):
    md = str(mode or 'OFF').upper()
    if md == 'OFF':
        clear_inspect()
        return {'mode': 'OFF'}
    scene = scene or bpy.context.scene
    metrics, bl, cp, nl, ll, lid_tris, lid_lines = audit_hair_scene(scene)
    _STATE.update({
        'mode': md, 'scene_name': scene.name, 'metrics': metrics,
        'boundary_lines': bl, 'clip_points': cp, 'normal_lines': nl, 'layer_lines': ll,
        'lock_id_tris': lid_tris, 'lock_id_lines': lid_lines,
    })
    if not bpy.app.background:
        if _STATE['handle_3d'] is None:
            _STATE['handle_3d'] = bpy.types.SpaceView3D.draw_handler_add(_draw_inspect_3d, (), 'WINDOW', 'POST_VIEW')
        if _STATE['handle_hud'] is None:
            _STATE['handle_hud'] = bpy.types.SpaceView3D.draw_handler_add(_draw_inspect_hud, (), 'WINDOW', 'POST_PIXEL')
        from . import live_windows
        for _win, area in live_windows.window_areas(bpy.context.window_manager):
            if area.type == 'VIEW_3D':
                area.tag_redraw()
    return {'mode': md, **metrics}


@persistent
def _on_load_pre(*_args):
    clear_inspect()


class ANGELO_OT_stylized_hair_inspect(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_inspect'
    bl_label = 'Inspect Hair Topology / Normals / Layers'
    bl_description = 'Toggle non-destructive HairHarpy-style inspection overlay (Topology, Normals, Layers, UV Flow)'
    bl_options = {'REGISTER'}

    mode: bpy.props.EnumProperty(name='Inspect Mode', items=INSPECT_MODES, default='TOPOLOGY')

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        res = set_inspect_mode(self.mode, scene=context.scene)
        hops._set_result({'action': 'inspect', **res})
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_crown_normals(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_crown_normals'
    bl_label = 'Smooth Hair Crown Normals'
    bl_description = 'Blend smooth ellipsoidal anime crown-dome normals onto upper lock vertices while keeping tips crisp'
    bl_options = {'REGISTER', 'UNDO'}

    mix_factor: bpy.props.FloatProperty(name='Crown Mix', default=0.85, min=0.0, max=1.0)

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
        head = curve_ops.find_head_ref(context, exclude=walls)
        wf = core.head_world_frame(head) if head is not None else {'center': (0.0, 0.0, 0.0), 'radii': (0.11, 0.12, 0.12)}
        wc = Vector(wf['center'])
        applied = 0
        for w in walls:
            mw_inv = w.matrix_world.inverted()
            local_c = mw_inv @ wc
            if hcol.apply_crown_dome_normals(w.data, local_c, radii=wf['radii'], mix_factor=self.mix_factor):
                applied += 1
        hops._set_result({'action': 'crown_normals', 'count': applied, 'mix_factor': float(self.mix_factor)})
        self.report({'INFO'}, rpt_('Blended crown normals on {objects}',
                                   objects=plural_(applied, '{count} hair wall', '{count} hair walls')))
        return {'FINISHED'}


class ANGELO_OT_stylized_hair_outline(bpy.types.Operator):
    bl_idname = 'angelo.stylized_hair_outline'
    bl_label = 'Add Tip-Safe Hair Ink Outline'
    bl_description = 'Add a spike-free inverted-hull anime ink outline (even_offset=False, thickness_clamp=1.0) to hair walls'
    bl_options = {'REGISTER', 'UNDO'}

    thickness: bpy.props.FloatProperty(name='Thickness', default=0.0022, min=0.0002, max=0.05, unit='LENGTH')
    color: bpy.props.FloatVectorProperty(name='Ink Color', subtype='COLOR', size=4,
                                         default=(0.04, 0.025, 0.035, 1.0), min=0.0, max=1.0)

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
        live_ctx = hops._LiveContext(context.scene)
        ink_mat = action_anime_shaders.build_ink_outline_material(live_ctx, 'StylizedHair_InkOutline', list(self.color))
        for w in walls:
            mesh = w.data
            if not len(mesh.materials):
                mesh.materials.append(None)
            mod = w.modifiers.get('AnimeOutline') or w.modifiers.new('AnimeOutline', 'SOLIDIFY')
            if mod.material_offset > 0 and len(mesh.materials) >= 2:
                ink_slot = len(mesh.materials) - 1
                mesh.materials[ink_slot] = ink_mat
            else:
                ink_slot = len(mesh.materials)
                mesh.materials.append(ink_mat)
            mod.thickness, mod.offset, mod.use_flip_normals, mod.use_rim = -float(self.thickness), -1.0, True, False
            mod.use_even_offset, mod.material_offset = False, ink_slot
            if hasattr(mod, 'thickness_clamp'):
                mod.thickness_clamp = 1.0
        hops._set_result({'action': 'hair_outline', 'count': len(walls), 'thickness': float(self.thickness)})
        self.report({'INFO'}, rpt_('Added tip-safe ink outline to {objects}',
                                   objects=plural_(len(walls), '{count} hair wall', '{count} hair walls')))
        return {'FINISHED'}


def register():
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_inspect()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)


CLASSES = (
    ANGELO_OT_stylized_hair_inspect,
    ANGELO_OT_stylized_hair_crown_normals,
    ANGELO_OT_stylized_hair_outline,
)
