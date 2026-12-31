# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D Landmark Pin modal operator, storage helpers, and GPU/HUD drawing for Character Conform."""

import json, re

import blf, bpy, gpu, numpy as np
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import canvas_rtl, input_policy, ui_tokens as tk, viewport_hud
from .char_conform_spec import PIN_META_PROP
from .cloth_refit_pipeline import _mesh_world_arrays
from .ui_text import iface_, n_, plural_, rpt_

_PIN_NUM_RE = re.compile(r"^pin_(\d+)(?:_mirror)?$")
HUD_PIN_TITLE = n_("Pin Landmarks ({pairs} — {stage})")
HUD_STAGE_SRC, HUD_STAGE_TGT = n_("Click Source Mesh"), n_("Click Target Mesh")
HUD_PIN_HINT = n_(
    "LMB: Pin | Backspace: Undo | M: Mirror ({mirror}) | H: Solo ({solo}) | "
    "X: X-Ray ({xray}) | C: Clear | RMB: Cancel Step | Enter: Save | Esc: Cancel"
)
HUD_ON, HUD_OFF = n_("On"), n_("Off")


def load_pins(mesh_data):
    """Read stored landmark pins list from ``mesh_data[PIN_META_PROP]`` safely."""
    raw = mesh_data.get(PIN_META_PROP) if mesh_data is not None else None
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    try:
        parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else []
        return [dict(item) for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def save_pins(mesh_data, pins):
    """Persist landmark pins list onto ``mesh_data[PIN_META_PROP]``."""
    if mesh_data is None:
        return 0
    clean = [dict(p) for p in (pins or ()) if isinstance(p, dict)]
    mesh_data[PIN_META_PROP] = json.dumps(clean)
    return len(clean)


def clear_pins(mesh_data):
    """Remove all saved landmark pins from ``mesh_data`` and return cleared count."""
    count = len(load_pins(mesh_data))
    if mesh_data is not None and PIN_META_PROP in mesh_data:
        del mesh_data[PIN_META_PROP]
    return count


def next_pin_id(pins):
    """Return a strictly monotonic unique pin integer ID (``max_existing + 1``)."""
    highest = 0
    for item in (pins or ()):
        if isinstance(item, dict):
            grp = item.get("group")
            if isinstance(grp, int) and not isinstance(grp, bool):
                highest = max(highest, grp)
            m = _PIN_NUM_RE.match(str(item.get("name") or ""))
            if m:
                highest = max(highest, int(m.group(1)))
    return highest + 1


def mirror_point_x(pt, pivot_x):
    """Mirror a 3D point across ``x = pivot_x`` (per-mesh median X for side-by-side meshes)."""
    return Vector((2.0 * float(pivot_x) - float(pt[0]), float(pt[1]), float(pt[2])))


def _build_bvh(verts, tris):
    return BVHTree.FromPolygons([Vector(tuple(map(float, p))) for p in verts], [tuple(map(int, t)) for t in tris], all_triangles=True)


def _nearest_vidx(verts, pt):
    if verts is None or len(verts) == 0:
        return -1
    q = np.array([float(pt[0]), float(pt[1]), float(pt[2])], dtype=np.float64)
    return int(np.argmin(np.sum((verts - q[None, :]) ** 2, axis=1)))


def _pin_badge_label(pin, fallback_idx):
    name = str(pin.get("name") or "")
    m = _PIN_NUM_RE.match(name)
    return (f"{m.group(1)}M" if name.endswith("_mirror") else m.group(1)) if m else str(fallback_idx + 1)


def _draw_pin_3d(op):
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get(), gpu.state.point_size_get())
    try:
        gpu.state.depth_test_set("NONE"); gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.0); gpu.state.point_size_set(10.0)
        sh = gpu.shader.from_builtin("UNIFORM_COLOR"); sh.bind()
        with tk.themed():
            src_pts = [tuple(p["source"]) for p in op._pins] + ([tuple(op._pending_src)] if op._pending_src is not None else [])
            tgt_pts = [tuple(p["target"]) for p in op._pins]
            lines = [pt for p in op._pins for pt in (tuple(p["source"]), tuple(p["target"]))]
            if op._pending_src is not None and op._hover_pt is not None:
                lines.extend((tuple(op._pending_src), tuple(op._hover_pt)))
            hover_pts = [tuple(op._hover_pt)] if op._hover_pt is not None else []
            for prim, pts, col in (("LINES", lines, tk.alpha(tk.LINE, 0.95)), ("POINTS", src_pts, tk.TEAL),
                                   ("POINTS", tgt_pts, tk.AMBER), ("POINTS", hover_pts, tk.FOCUS)):
                if pts:
                    sh.uniform_float("color", col)
                    batch_for_shader(sh, prim, {"pos": pts}).draw(sh)
    finally:
        gpu.state.blend_set(prev[0]); gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2]); gpu.state.point_size_set(prev[3])


def _draw_pin_badges_2d(op, region, rv3d):
    if region is None or rv3d is None or not op._pins:
        return
    scale, font_id = viewport_hud.ui_scale(), 0
    blf.size(font_id, max(10, int(round(11.0 * scale))))
    prev_blend, prev_depth = gpu.state.blend_get(), gpu.state.depth_test_get()
    try:
        gpu.state.depth_test_set("NONE"); gpu.state.blend_set("ALPHA")
        sh, pad = gpu.shader.from_builtin("UNIFORM_COLOR"), 3.0 * scale
        with tk.themed():
            for idx, pin in enumerate(op._pins):
                tag = _pin_badge_label(pin, idx)
                tw, th = blf.dimensions(font_id, tag)
                for key, accent in (("source", tk.PICTURE_ACCENT), ("target", tk.DARK["AMBER"])):
                    p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(pin[key]))
                    if p2d is None:
                        continue
                    bx, by = float(p2d.x) + 6.0 * scale, float(p2d.y) + 4.0 * scale
                    if 0 <= bx <= region.width - 12 and 0 <= by <= region.height - 12:
                        viewport_hud._draw_rounded_box(sh, bx - pad, by - pad, tw + 2.0 * pad, th + 2.0 * pad, 3.0 * scale, tk.OVERLAY_FILL, accent)
                        blf.color(font_id, *tk.OVERLAY_TEXT); blf.position(font_id, bx, by, 0)
                        blf.draw(font_id, tag)  # i18n: numeric pin badge
    finally:
        gpu.state.blend_set(prev_blend); gpu.state.depth_test_set(prev_depth)


def _draw_pin_hud(op, context):
    region, rv3d = getattr(context, "region", None), getattr(context, "region_data", None)
    if region is None:
        return
    pairs_txt = plural_(len(op._pins), "{count} pair", "{count} pairs")
    line1 = iface_(HUD_PIN_TITLE, pairs=pairs_txt, stage=iface_(HUD_STAGE_SRC if op._pending_src is None else HUD_STAGE_TGT))
    line2 = iface_(HUD_PIN_HINT, mirror=iface_(HUD_ON if op._mirror else HUD_OFF),
                   solo=iface_(HUD_ON if op._solo else HUD_OFF), xray=iface_(HUD_ON if op._xray else HUD_OFF))
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            _draw_pin_badges_2d(op, region, rv3d)
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(line1), canvas_rtl.visual(line2))
    finally:
        canvas_rtl.end()


def _make_pin_entry(name, src_pt, tgt_pt, src_verts, tgt_name, pid):
    return {
        "name": name, "source": [float(c) for c in src_pt], "target": [float(c) for c in tgt_pt],
        "weight": 1.0, "source_vidx": _nearest_vidx(src_verts, src_pt), "target_name": tgt_name, "group": pid,
    }


def _pop_last_pin_group(pins):
    """Pop the last pin addition atomically (including its mirrored partner if added together)."""
    if not pins:
        return 0
    last, popped = pins.pop(), 1
    grp = last.get("group")
    if isinstance(grp, int) and not isinstance(grp, bool):
        while pins and pins[-1].get("group") == grp:
            pins.pop(); popped += 1
        return popped
    name = str(last.get("name") or "")
    if name.endswith("_mirror") and pins and str(pins[-1].get("name") or "") == name[:-7]:
        pins.pop(); popped += 1
    return popped


class ANGELO_OT_char_conform_pin_modal(bpy.types.Operator):
    bl_idname = "angelo.char_conform_pin_modal"
    bl_label = "Pin Character Conform Landmarks"
    bl_description = "Click matching points on source and target meshes to guide Character Conform"
    bl_options = {"REGISTER", "UNDO"}

    source_name: bpy.props.StringProperty(name="Source Mesh", default="", options={"SKIP_SAVE"})
    target_name: bpy.props.StringProperty(name="Target Mesh", default="", options={"SKIP_SAVE"})
    mirror_x: bpy.props.BoolProperty(name="Mirror X", default=True)

    def _status_text(self):
        return iface_(HUD_PIN_HINT, mirror=iface_(HUD_ON if self._mirror else HUD_OFF),
                      solo=iface_(HUD_ON if self._solo else HUD_OFF), xray=iface_(HUD_ON if self._xray else HUD_OFF))

    def _apply_solo(self):
        src, tgt, orig = getattr(self, "_source", None), getattr(self, "_target", None), getattr(self, "_orig_vis", None)
        if src is None or tgt is None or orig is None:
            return
        try:
            if not self._solo:
                src.hide_set(orig[0]); src.hide_viewport = orig[1]
                tgt.hide_set(orig[2]); tgt.hide_viewport = orig[3]
            elif self._pending_src is None:
                src.hide_viewport = False; src.hide_set(False); tgt.hide_set(True)
            else:
                tgt.hide_viewport = False; tgt.hide_set(False); src.hide_set(True)
        except ReferenceError:
            pass

    def _cleanup(self, context=None):
        for attr in ("_h2d", "_h3d"):
            h = getattr(self, attr, None)
            if h is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW"); setattr(self, attr, None)
        self._solo = False; self._apply_solo()
        space, orig_xray = getattr(self, "_space", None), getattr(self, "_orig_xray", None)
        if space is not None and orig_xray is not None:
            try: space.shading.show_xray = bool(orig_xray)
            except (ReferenceError, AttributeError): pass
        viewport_hud.clear_status(context or bpy.context); viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        self._cleanup(context)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Pin Landmarks from a 3D Viewport")); return {"CANCELLED"}
        scene = context.scene
        src = scene.objects.get(self.source_name) if self.source_name else context.active_object
        tgt = scene.objects.get(self.target_name) if self.target_name else next((o for o in context.selected_objects if o.type == "MESH" and o != src), None)
        if src is None or tgt is None or src.type != "MESH" or tgt.type != "MESH":
            self.report({"ERROR"}, rpt_("Select both a source mesh and a target mesh first")); return {"CANCELLED"}
        self._source, self._target = src, tgt
        sv, _se, st = _mesh_world_arrays(src); tv, _te, tt = _mesh_world_arrays(tgt)
        self._src_verts, self._bvh_src, self._bvh_tgt = sv, _build_bvh(sv, st), _build_bvh(tv, tt)
        self._src_pivot_x = float(np.median(sv[:, 0])) if len(sv) else 0.0
        self._tgt_pivot_x = float(np.median(tv[:, 0])) if len(tv) else 0.0
        self._pins = load_pins(src.data)
        self._next_id = next_pin_id(self._pins)
        self._pending_src, self._hover_pt, self._mirror, self._solo, self._armed = None, None, bool(self.mirror_x), False, False
        self._orig_vis = (src.hide_get(), bool(src.hide_viewport), tgt.hide_get(), bool(tgt.hide_viewport))
        space = getattr(context, "space_data", None)
        self._space = space if getattr(space, "type", "") == "VIEW_3D" else None
        self._orig_xray = bool(self._space.shading.show_xray) if self._space is not None else None
        self._xray = bool(self._orig_xray) if self._orig_xray is not None else False
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_pin_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(_draw_pin_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, self._status_text())
        context.window_manager.modal_handler_add(self); context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _raycast(self, context, event, bvh):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return None
        c = (event.mouse_region_x, event.mouse_region_y)
        return bvh.ray_cast(view3d_utils.region_2d_to_origin_3d(region, rv3d, c), view3d_utils.region_2d_to_vector_3d(region, rv3d, c))[0]

    def _append_pin_pair(self, src_pt, tgt_pt):
        pid = max(self._next_id, next_pin_id(self._pins))
        self._next_id, t_name = pid + 1, str(self._target.name)
        self._pins.append(_make_pin_entry(f"pin_{pid}", src_pt, tgt_pt, self._src_verts, t_name, pid))
        if self._mirror and abs(float(src_pt.x) - self._src_pivot_x) > 0.005:
            ms = self._bvh_src.find_nearest(mirror_point_x(src_pt, self._src_pivot_x))[0]
            mt = self._bvh_tgt.find_nearest(mirror_point_x(tgt_pt, self._tgt_pivot_x))[0]
            if ms is not None and mt is not None:
                self._pins.append(_make_pin_entry(f"pin_{pid}_mirror", ms, mt, self._src_verts, t_name, pid))

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
            return {"PASS_THROUGH"}
        if context.area: context.area.tag_redraw()
        bvh = self._bvh_src if self._pending_src is None else self._bvh_tgt
        if event.type == "MOUSEMOVE":
            self._armed = True
            self._hover_pt = self._raycast(context, event, bvh); return {"RUNNING_MODAL"}
        if event.value != "PRESS": return {"PASS_THROUGH"}
        if event.type == "ESC":
            self._cleanup(context); return {"CANCELLED"}
        if event.type == "RIGHTMOUSE":
            if self._pending_src is not None:
                self._pending_src = None; self._apply_solo(); return {"RUNNING_MODAL"}
            self._cleanup(context); return {"CANCELLED"}
        if event.type in {"M", "H", "X"}:
            if event.type == "M": self._mirror = not self._mirror
            elif event.type == "H": self._solo = not self._solo; self._apply_solo()
            else:
                self._xray = not self._xray
                if self._space is not None: self._space.shading.show_xray = self._xray
            viewport_hud.set_status(context, self._status_text()); return {"RUNNING_MODAL"}
        if event.type == "C":
            self._pins.clear(); self._pending_src = None; self._apply_solo(); return {"RUNNING_MODAL"}
        if event.type == "BACK_SPACE":
            if self._pending_src is not None: self._pending_src = None; self._apply_solo()
            else: _pop_last_pin_group(self._pins)
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER"}:
            if not getattr(self, "_armed", False): return {"RUNNING_MODAL"}
            saved = save_pins(self._source.data, self._pins); self._cleanup(context)
            self.report({"INFO"}, plural_(saved, "Saved {count} landmark pin pair", "Saved {count} landmark pin pairs"))
            return {"FINISHED"}
        if event.type == "LEFTMOUSE":
            self._armed = True
            loc = self._raycast(context, event, bvh)
            if loc is not None:
                if self._pending_src is None: self._pending_src = loc.copy(); self._apply_solo()
                else: self._append_pin_pair(self._pending_src, loc); self._pending_src = None; self._apply_solo()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


CLASSES = (ANGELO_OT_char_conform_pin_modal,)


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES): bpy.utils.unregister_class(cls)
