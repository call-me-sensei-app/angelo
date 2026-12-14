# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive Floating 2D Cross-Section Profile Editor & Live HairCard Thumbnail Painter.

Matches HairMesh/HairHarpy's 2D Profile Editor + 3-stage Root→Mid→Tip morphing + Copy/Paste
clipboard in Angelo's native Liquid Glass UI language:
- Pure-Python ``ProfileEditorState`` (host-testable without bpy)
- ``draw_profile_thumbnail(rect, root_pts, mid_pts=None, tip_pts=None)`` GPU painter for HairCard
- ``ANGELO_OT_stylized_hair_profile_editor`` floating 2D canvas modal with live 3D wall preview
"""

import json
import math

try:
    import bpy
    _HAS_BPY = True
except ImportError:
    bpy = None
    _HAS_BPY = False

from . import hair_sculpt_profiles as hprof
from .ui_text import iface_, n_

STAGES = ('ROOT', 'MID', 'TIP')
STAGE_LABELS = {'ROOT': n_('Root'), 'MID': n_('Mid'), 'TIP': n_('Tip')}
PRESET_SHORT = (
    ('DIAMOND', n_('Diamond')), ('CRESCENT', n_('Crescent')), ('FLAT_RIBBON', n_('Ribbon')),
    ('OVAL', n_('Oval')), ('TRIANGLE', n_('Triangle')), ('TRAPEZOID', n_('Trapezoid')),
    ('HALF_CIRCLE', n_('Half')), ('STAR', n_('Star')), ('WING', n_('Wing')),
)
CLIPBOARD = {'ROOT': None, 'MID': None, 'TIP': None}
_ACTIVE_HANDLES = set()


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def profile_to_canvas(pt, rect):
    """Map normalized 2D profile point in ``[-1.25, 1.25]^2`` to pixel ``(x, y)`` inside ``rect=(rx, ry, rw, rh)``."""
    rx, ry, rw, rh = rect
    sc = min(rw, rh) * 0.38
    return (rx + 0.5 * rw + float(pt[0]) * sc, ry + 0.5 * rh + float(pt[1]) * sc)


def canvas_to_profile(x, y, rect):
    """Map pixel ``(x, y)`` inside ``rect`` back into clamped 2D profile coordinates ``[-1.35, 1.35]^2``."""
    rx, ry, rw, rh = rect
    sc = max(min(rw, rh) * 0.38, 1.0)
    return (_clamp((x - (rx + 0.5 * rw)) / sc, -1.35, 1.35), _clamp((y - (ry + 0.5 * rh)) / sc, -1.35, 1.35))


class ProfileEditorState:
    """Pure-Python 3-stage 2D cross-section editor state (100% unit-testable without bpy)."""

    def __init__(self, root='DIAMOND', mid=None, tip=None):
        r_pts = hprof.normalize_profile_2d(root)
        m_pts = hprof.normalize_profile_2d(mid) if mid is not None else [tuple(p) for p in r_pts]
        t_pts = hprof.normalize_profile_2d(tip) if tip is not None else [tuple(p) for p in m_pts]
        self.stages = {'ROOT': r_pts, 'MID': m_pts, 'TIP': t_pts}
        self.active_stage, self.selected_idx, self.hover_idx, self.dragging = 'ROOT', 0, -1, False

    def active_points(self):
        return self.stages[self.active_stage]

    def set_stage(self, stage):
        st = str(stage).upper()
        if st in self.stages:
            self.active_stage = st
            self.selected_idx = min(self.selected_idx, len(self.stages[st]) - 1)
            self.hover_idx = -1

    def apply_preset(self, preset_name, *, all_stages=False):
        pts = hprof.normalize_profile_2d(preset_name)
        if all_stages:
            for st in STAGES:
                self.stages[st] = [tuple(p) for p in pts]
        else:
            self.stages[self.active_stage] = pts
        self.selected_idx = 0

    def pick_vertex(self, x, y, canvas_rect, *, pick_px=11.0):
        best_i, best_d = -1, float(pick_px)
        for i, p in enumerate(self.active_points()):
            px, py = profile_to_canvas(p, canvas_rect)
            d = math.hypot(x - px, y - py)
            if d < best_d:
                best_d, best_i = d, i
        return best_i

    def drag_vertex(self, idx, x, y, canvas_rect, *, snap=False):
        nx, ny = canvas_to_profile(x, y, canvas_rect)
        self.stages[self.active_stage] = hprof.move_profile_point(
            self.active_points(), idx, nx, ny, snap_step=(0.05 if snap else 0.0),
        )
        self.selected_idx = idx % len(self.active_points())
        return self.stages[self.active_stage][self.selected_idx]

    def insert_at_canvas(self, x, y, canvas_rect):
        nx, ny = canvas_to_profile(x, y, canvas_rect)
        self.stages[self.active_stage] = hprof.insert_profile_point(self.active_points(), nx, ny)
        return len(self.active_points())

    def delete_vertex(self, idx=None):
        pts = self.active_points()
        if len(pts) <= 3:
            return False
        target = self.selected_idx if idx is None else int(idx)
        self.stages[self.active_stage] = hprof.delete_profile_point(pts, target)
        self.selected_idx = min(self.selected_idx, len(self.active_points()) - 1)
        return True

    def copy_to_clipboard(self):
        for st in STAGES:
            CLIPBOARD[st] = [list(p) for p in self.stages[st]]
        return True

    def paste_from_clipboard(self):
        if not CLIPBOARD.get('ROOT'):
            return False
        for st in STAGES:
            if CLIPBOARD.get(st):
                self.stages[st] = hprof.normalize_profile_2d(CLIPBOARD[st])
        self.selected_idx = 0
        return True

    def snapshot_dict(self):
        return {
            'custom_profile': [[round(p[0], 4), round(p[1], 4)] for p in self.stages['ROOT']],
            'profile_mid': [[round(p[0], 4), round(p[1], 4)] for p in self.stages['MID']],
            'profile_tip': [[round(p[0], 4), round(p[1], 4)] for p in self.stages['TIP']],
        }


def _draw_poly_2d(pts, rect, fill_col, line_col, line_w=2.0, *, draw_dots=False, hover_idx=-1, sel_idx=-1):
    import gpu
    from gpu_extras.batch import batch_for_shader
    from . import ui_tokens as tk

    screen_pts = [profile_to_canvas(p, rect) for p in pts]
    if len(screen_pts) < 3:
        return
    cx = sum(p[0] for p in screen_pts) / len(screen_pts)
    cy = sum(p[1] for p in screen_pts) / len(screen_pts)
    n = len(screen_pts)
    tri_verts = [v for i in range(n) for v in ((cx, cy), screen_pts[i], screen_pts[(i + 1) % n])]
    flat_sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    if fill_col is not None and fill_col[3] > 1e-4:
        flat_sh.uniform_float('color', fill_col)
        batch_for_shader(flat_sh, 'TRIS', {'pos': tri_verts}).draw(flat_sh)
    poly_sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    poly_sh.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
    poly_sh.uniform_float('lineWidth', float(line_w))
    poly_sh.uniform_float('color', line_col)
    batch_for_shader(poly_sh, 'LINE_STRIP', {'pos': screen_pts + [screen_pts[0]]}).draw(poly_sh)
    if draw_dots:
        for i, sp in enumerate(screen_pts):
            is_hi = (i == hover_idx or i == sel_idx)
            gpu.state.point_size_set(9.0 if is_hi else 5.5)
            flat_sh.uniform_float('color', tk.AMBER if is_hi else tk.TEAL)
            batch_for_shader(flat_sh, 'POINTS', {'pos': [sp]}).draw(flat_sh)
        gpu.state.point_size_set(1.0)


def draw_profile_thumbnail(rect, profile_root='DIAMOND', profile_mid=None, profile_tip=None):
    """GPU ``paint`` callback for ``HairCard``: draws a crisp 2D cross-section preview inside ``rect``."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    from . import chat_view, ui_kit, ui_tokens as tk

    rx, ry, rw, rh = rect
    with tk.themed():
        gpu.state.blend_set('ALPHA')
        chat_view.shape(rx, ry, rw, rh, tk.PANEL, 6.0)
        ui_kit.outline(rect, 6.0, 1.0, tk.EDGE)
        sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        sh.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
        sh.uniform_float('lineWidth', 1.0)
        sh.uniform_float('color', tk.alpha(tk.MUTED, 0.22))
        cx, cy = rx + 0.5 * rw, ry + 0.5 * rh
        batch_for_shader(sh, 'LINES', {'pos': [(rx + 4, cy), (rx + rw - 4, cy), (cx, ry + 4), (cx, ry + rh - 4)]}).draw(sh)
        try:
            r_pts = hprof.normalize_profile_2d(profile_root)
        except ValueError:
            r_pts = hprof.normalize_profile_2d('DIAMOND')
        if profile_tip is not None:
            try:
                _draw_poly_2d(hprof.normalize_profile_2d(profile_tip), rect, None, tk.alpha(tk.AMBER, 0.45), 1.2)
            except ValueError:
                pass
        _draw_poly_2d(r_pts, rect, tk.alpha(tk.TEAL, 0.24), tk.TEAL, 1.8, draw_dots=True)
        gpu.state.blend_set('NONE')


def _editor_layout(region_w, region_h, scale=1.0):
    """Compute floating 2D Profile Editor box & interactive button hit rects (pure Python)."""
    w, h, pad = 320.0 * scale, 412.0 * scale, 14.0 * scale
    x, y, inner = max(16.0 * scale, 0.5 * (region_w - w)), max(16.0 * scale, 0.5 * (region_h - h)), w - 2.0 * pad
    title_y = y + h - pad - 20.0 * scale
    tab_h, tab_w = 26.0 * scale, (inner - 8.0 * scale) / 3.0
    tab_y = title_y - 10.0 * scale - tab_h
    tabs = {st: (x + pad + i * (tab_w + 4.0 * scale), tab_y, tab_w, tab_h) for i, st in enumerate(STAGES)}
    canvas_h = 194.0 * scale
    canvas_y = tab_y - 10.0 * scale - canvas_h
    canvas_rect = (x + pad, canvas_y, inner, canvas_h)
    btn_h, pw = 24.0 * scale, (inner - 8.0 * scale) / 3.0
    presets = {
        pkey: (x + pad + (idx % 3) * (pw + 4.0 * scale),
               canvas_y - 10.0 * scale - (idx // 3 + 1) * btn_h - (idx // 3) * 4.0 * scale, pw, btn_h)
        for idx, (pkey, _plbl) in enumerate(PRESET_SHORT)
    }
    foot_y, fw = y + pad, (inner - 12.0 * scale) / 4.0
    footer = {k: (x + pad + i * (fw + 4.0 * scale), foot_y, fw, 28.0 * scale)
              for i, k in enumerate(('COPY', 'PASTE', 'CANCEL', 'APPLY'))}
    return {'card': (x, y, w, h), 'title_pos': (x + pad, title_y), 'tabs': tabs,
            'canvas': canvas_rect, 'presets': presets, 'footer': footer}


def _in_rect(r, x, y):
    return r[0] <= x <= r[0] + r[2] and r[1] <= y <= r[1] + r[3]


def _draw_btn(rect, label, fill_col, text_col, font_sz, radius):
    from . import chat_view
    chat_view.shape(*rect, fill_col, radius)
    tw = chat_view.measure(label, font_sz, font=0, scale=1.0)
    chat_view.text(label, rect[0] + 0.5 * (rect[2] - tw), rect[1] + 0.30 * rect[3], font_sz, text_col, font=0)


def _draw_editor_overlay(op, context):
    import gpu
    from gpu_extras.batch import batch_for_shader
    from . import chat_view, ui_kit, ui_tokens as tk

    if bpy.app.background or context.region is None or context.region.session_uid != op._region_uid:
        return
    region = context.region
    scale = float(getattr(getattr(getattr(context, 'preferences', None), 'system', None), 'ui_scale', 1.0) or 1.0)
    ly = _editor_layout(region.width, region.height, scale)
    op._layout, st = ly, op._state
    with tk.themed():
        gpu.state.blend_set('ALPHA')
        try:
            chat_view.shape(*ly['card'], tk.CARD, 14.0 * scale)
            ui_kit.outline(ly['card'], 14.0 * scale, 1.2, tk.EDGE)
            chat_view.text(iface_(n_('2D Hair Profile Editor (Root · Mid · Tip)')),
                           ly['title_pos'][0], ly['title_pos'][1], 13.5 * scale, tk.TEXT, font=0)
            for sk, rect in ly['tabs'].items():
                act = (sk == st.active_stage)
                _draw_btn(rect, iface_(STAGE_LABELS[sk]), tk.TEAL_SOFT if act else tk.LINE,
                          tk.TEAL if act else tk.TEXT, 11.5 * scale, 6.0 * scale)
            crect = ly['canvas']
            chat_view.shape(*crect, tk.PANEL, 8.0 * scale)
            ui_kit.outline(crect, 8.0 * scale, 1.0, tk.EDGE)
            sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
            sh.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
            sh.uniform_float('lineWidth', 1.0)
            sh.uniform_float('color', tk.alpha(tk.MUTED, 0.16))
            grid = [pt for g in (-1.0, -0.5, 0.0, 0.5, 1.0) for pt in (
                profile_to_canvas((g, -1.2), crect), profile_to_canvas((g, 1.2), crect),
                profile_to_canvas((-1.2, g), crect), profile_to_canvas((1.2, g), crect))]
            batch_for_shader(sh, 'LINES', {'pos': grid}).draw(sh)
            for sk in STAGES:
                if sk != st.active_stage:
                    _draw_poly_2d(st.stages[sk], crect, None, tk.alpha(tk.MUTED, 0.36), 1.3)
            _draw_poly_2d(st.active_points(), crect, tk.alpha(tk.TEAL, 0.24), tk.TEAL, 2.2,
                          draw_dots=True, hover_idx=st.hover_idx, sel_idx=st.selected_idx)
            for pk, plbl in PRESET_SHORT:
                _draw_btn(ly['presets'][pk], iface_(plbl), tk.LINE, tk.TEXT, 10.5 * scale, 5.0 * scale)
            foot_lbls = {'COPY': n_('Copy'), 'PASTE': n_('Paste'), 'CANCEL': n_('Cancel'), 'APPLY': n_('Apply')}
            for fk, rect in ly['footer'].items():
                pri = (fk == 'APPLY')
                _draw_btn(rect, iface_(foot_lbls[fk]), tk.TEAL if pri else tk.LINE,
                          tk.INK if pri else tk.TEXT, 11.5 * scale, 6.0 * scale)
        finally:
            gpu.state.blend_set('NONE')


def clear_profile_editor_handlers():
    if not _HAS_BPY:
        return
    for h in list(_ACTIVE_HANDLES):
        _ACTIVE_HANDLES.discard(h)
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
        except (ValueError, ReferenceError, RuntimeError):
            pass


def start(window, area):
    """Launch ``angelo.stylized_hair_profile_editor`` on a 0.0s timer once the card's click finishes."""
    from . import live_windows
    window_uid, area_uid = window.session_uid, area.session_uid
    scene_uid = window.scene.session_uid if window.scene is not None else 0
    view_layer_name = window.view_layer.name if window.view_layer is not None else ''

    def run(target):
        if (target is None or target.scene is None or target.scene.session_uid != scene_uid
                or target.view_layer is None or target.view_layer.name != view_layer_name):
            return None
        found = next((a for a in live_windows.areas(target) if a.session_uid == area_uid and a.type == 'VIEW_3D'), None)
        region = next((r for r in found.regions if r.type == 'WINDOW'), None) if found is not None else None
        if region is None:
            return None
        with bpy.context.temp_override(window=target, area=found, region=region):
            bpy.ops.angelo.stylized_hair_profile_editor('INVOKE_DEFAULT')
        return None
    bpy.app.timers.register(
        live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_uid), run),
        first_interval=0.0)


if _HAS_BPY:
    from . import hair_sculpt_live as hlive, hair_sculpt_ops as hops, input_policy
    from .hair_sculpt_spec import WALL_TAG

    class ANGELO_OT_stylized_hair_profile_editor(bpy.types.Operator):
        bl_idname = 'angelo.stylized_hair_profile_editor'
        bl_label = 'Edit 2D Hair Profile (3-Stage Canvas)'
        bl_description = 'Interactive 2D cross-section profile editor (Root/Mid/Tip morphing, drag points, RMB insert, Copy/Paste)'
        bl_options = {'REGISTER', 'UNDO'}

        preset: bpy.props.StringProperty(name='Preset', default='')
        root_json: bpy.props.StringProperty(name='Root Profile JSON', default='')
        mid_json: bpy.props.StringProperty(name='Mid Profile JSON', default='')
        tip_json: bpy.props.StringProperty(name='Tip Profile JSON', default='')
        copy_clipboard: bpy.props.BoolProperty(name='Copy to Clipboard', default=False)
        paste_clipboard: bpy.props.BoolProperty(name='Paste from Clipboard', default=False)

        @classmethod
        def poll(cls, context):
            return context.scene is not None and context.mode == 'OBJECT'

        def _target_wall(self, context):
            walls = [m for m in hops._ordered_selected(context, 'MESH') if m.get(WALL_TAG)]
            return walls[0] if walls else None

        def _push_to_wall(self, context, wall, snap):
            if wall is None:
                return False
            rec = hlive.read_live_recipe(wall)
            if rec is None:
                return False
            p = dict(rec.get('params') or {})
            p.update(snap)
            rec['params'] = p
            hlive.write_live_recipe(wall, rec)
            hlive.rebuild_live_wall(wall, scene=context.scene, force=True)
            return True

        def execute(self, context):
            wall = self._target_wall(context)
            rec = hlive.read_live_recipe(wall) if wall is not None else None
            p = (rec.get('params') or {}) if rec is not None else {}
            state = ProfileEditorState(
                root=p.get('custom_profile') or p.get('profile') or 'DIAMOND',
                mid=p.get('profile_mid'), tip=p.get('profile_tip'),
            )
            if self.preset.strip():
                state.apply_preset(self.preset.strip(), all_stages=True)
            for key, raw in (('ROOT', self.root_json), ('MID', self.mid_json), ('TIP', self.tip_json)):
                if raw.strip():
                    state.stages[key] = hprof.normalize_profile_2d(json.loads(raw))
            if self.copy_clipboard:
                state.copy_to_clipboard()
            if self.paste_clipboard:
                state.paste_from_clipboard()
            snap = state.snapshot_dict()
            applied = self._push_to_wall(context, wall, snap)
            hops._set_result({'action': 'profile_editor', 'applied': applied, **snap})
            return {'FINISHED'}

        def invoke(self, context, event):
            if bpy.app.background or context.area is None or context.area.type != 'VIEW_3D' or context.region is None:
                return self.execute(context)
            wall = self._target_wall(context)
            self._wall_name = wall.name if wall is not None else ''
            rec = hlive.read_live_recipe(wall) if wall is not None else None
            p = (rec.get('params') or {}) if rec is not None else {}
            self._orig_snap = {'custom_profile': p.get('custom_profile'), 'profile_mid': p.get('profile_mid'),
                               'profile_tip': p.get('profile_tip')}
            self._state = ProfileEditorState(
                root=p.get('custom_profile') or p.get('profile') or 'DIAMOND',
                mid=p.get('profile_mid'), tip=p.get('profile_tip'),
            )
            self._region_uid = context.region.session_uid
            self._layout = _editor_layout(context.region.width, context.region.height)
            self._handle = bpy.types.SpaceView3D.draw_handler_add(_draw_editor_overlay, (self, context), 'WINDOW', 'POST_PIXEL')
            _ACTIVE_HANDLES.add(self._handle)
            context.window_manager.modal_handler_add(self)
            context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        def cancel(self, context):
            self._finish(context, commit=False)

        def _finish(self, context, *, commit=True):
            if getattr(self, '_handle', None) is not None:
                _ACTIVE_HANDLES.discard(self._handle)
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(self._handle, 'WINDOW')
                except (ValueError, ReferenceError, RuntimeError):
                    pass
                self._handle = None
            wall = context.scene.objects.get(self._wall_name) if getattr(self, '_wall_name', '') else None
            if not commit and wall is not None:
                self._push_to_wall(context, wall, self._orig_snap)
            elif commit:
                snap = self._state.snapshot_dict()
                self._push_to_wall(context, wall, snap)
                hops._set_result({'action': 'profile_editor', 'applied': wall is not None, **snap})
                bpy.ops.ed.undo_push(message='Edit 2D Hair Profile')
            if getattr(context, 'area', None):
                context.area.tag_redraw()

        def modal(self, context, event):
            if context.area is None or context.region is None or context.region.session_uid != self._region_uid:
                self._finish(context, commit=False)
                return {'CANCELLED'}
            if input_policy.overlay_passes(event, context.window_manager):
                return {'PASS_THROUGH'}
            mx, my = float(event.mouse_region_x), float(event.mouse_region_y)
            ly, st = self._layout, self._state
            wall = context.scene.objects.get(self._wall_name) if self._wall_name else None
            if event.type == 'ESC' and event.value == 'PRESS':
                self._finish(context, commit=False); return {'CANCELLED'}
            if event.value == 'PRESS' and event.type in {'ONE', 'TWO', 'THREE'}:
                st.set_stage({'ONE': 'ROOT', 'TWO': 'MID', 'THREE': 'TIP'}[event.type])
                context.area.tag_redraw(); return {'RUNNING_MODAL'}
            if event.value == 'PRESS' and event.type in {'X', 'DEL', 'BACK_SPACE'}:
                if st.delete_vertex():
                    self._push_to_wall(context, wall, st.snapshot_dict())
                context.area.tag_redraw(); return {'RUNNING_MODAL'}
            if event.type == 'MOUSEMOVE':
                if st.dragging:
                    st.drag_vertex(st.selected_idx, mx, my, ly['canvas'], snap=bool(event.shift))
                    self._push_to_wall(context, wall, st.snapshot_dict())
                else:
                    st.hover_idx = st.pick_vertex(mx, my, ly['canvas']) if _in_rect(ly['canvas'], mx, my) else -1
                context.area.tag_redraw(); return {'RUNNING_MODAL'}
            if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                st.dragging = False; return {'RUNNING_MODAL'}
            if event.type == 'RIGHTMOUSE' and event.value == 'PRESS' and _in_rect(ly['canvas'], mx, my):
                st.insert_at_canvas(mx, my, ly['canvas'])
                self._push_to_wall(context, wall, st.snapshot_dict())
                context.area.tag_redraw(); return {'RUNNING_MODAL'}
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                if not _in_rect(ly['card'], mx, my):
                    return {'PASS_THROUGH'}
                for sk, r in ly['tabs'].items():
                    if _in_rect(r, mx, my):
                        st.set_stage(sk); context.area.tag_redraw(); return {'RUNNING_MODAL'}
                for pk, r in ly['presets'].items():
                    if _in_rect(r, mx, my):
                        st.apply_preset(pk); self._push_to_wall(context, wall, st.snapshot_dict())
                        context.area.tag_redraw(); return {'RUNNING_MODAL'}
                for fk, r in ly['footer'].items():
                    if _in_rect(r, mx, my):
                        if fk == 'COPY':
                            st.copy_to_clipboard()
                        elif fk == 'PASTE' and st.paste_from_clipboard():
                            self._push_to_wall(context, wall, st.snapshot_dict())
                        elif fk == 'CANCEL':
                            self._finish(context, commit=False); return {'CANCELLED'}
                        elif fk == 'APPLY':
                            self._finish(context, commit=True); return {'FINISHED'}
                        context.area.tag_redraw(); return {'RUNNING_MODAL'}
                if _in_rect(ly['canvas'], mx, my):
                    hit = st.pick_vertex(mx, my, ly['canvas'])
                    if hit >= 0:
                        st.selected_idx, st.dragging = hit, True; context.area.tag_redraw()
            return {'RUNNING_MODAL'}

    CLASSES = (ANGELO_OT_stylized_hair_profile_editor,)
else:
    CLASSES = ()
