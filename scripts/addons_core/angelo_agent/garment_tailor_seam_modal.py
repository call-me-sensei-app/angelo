# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive multi-seam 3D Viewport Tailor Seam Picker with BLF ease gauge & canonical seam sync."""

import blf
import bpy
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
import numpy as np

from . import canvas_rtl, input_policy, viewport_hud
from .studios.tailor.seam_match import compute_seam_ease_metrics, extract_boundary_chains
from .studios.tailor.seam_service import (
    apply_seam_canonical,
    compute_mesh_topology_revision,
    read_occupied_and_sewn_seams,
    suggest_seams_canonical,
)
from .ui_text import iface_, n_, rpt_

_ACTIVE_3D_HANDLES = set()
_ACTIVE_2D_HANDLES = set()

_EASE_COLORS = {
    "GREEN": (0.20, 0.85, 0.42, 0.95),
    "AMBER": (0.96, 0.72, 0.16, 0.95),
    "RED": (0.95, 0.28, 0.25, 0.95),
}


class ANGELO_OT_garment_tailor_seam_modal(bpy.types.Operator):
    """Multi-seam 3D viewport picker with live arc-length tie preview, BLF ease gauge & Tab/A auto-suggest cycle."""

    bl_idname = "angelo.garment_tailor_seam_modal"
    bl_label = "Tailor Mode Seam Picker"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    auto_suggest_on_exec: bpy.props.BoolProperty(name="Auto Suggest (Headless/Exec)", default=False)

    def _world_verts(self, obj):
        me = obj.data
        n = len(me.vertices)
        co = np.empty(n * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        mw = np.array(obj.matrix_world, dtype=np.float64)
        return co.reshape(n, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]

    def _refresh_mesh_snapshot(self, obj):
        self._topo_rev = compute_mesh_topology_revision(obj)
        self._mw_sig = tuple(round(float(x), 6) for row in obj.matrix_world for x in row)
        self._verts_w = self._world_verts(obj)
        faces = [list(p.vertices) for p in obj.data.polygons]
        self._chains = extract_boundary_chains(self._verts_w, faces)
        self._occupied_verts, self._sewn_pairs = read_occupied_and_sewn_seams(obj)
        sug_res = suggest_seams_canonical(obj, max_suggestions=24, exclude_occupied=True)
        self._suggestions = list(sug_res.get("suggestions") or ())
        self._sug_idx = -1

    def _topology_or_xform_changed(self, obj):
        if obj is None or getattr(obj, "data", None) is None:
            return True
        if compute_mesh_topology_revision(obj) != self._topo_rev:
            return True
        cur_mw = tuple(round(float(x), 6) for row in obj.matrix_world for x in row)
        return cur_mw != self._mw_sig

    def execute(self, context):
        if not self.auto_suggest_on_exec:
            self.report({"INFO"}, rpt_("Select a garment mesh first"))
            return {"CANCELLED"}
        obj = context.scene.objects.get(self.garment_name) if self.garment_name else context.active_object
        if obj is None or obj.type != "MESH" or not obj.data.vertices:
            self.report({"ERROR"}, rpt_("Select a garment mesh first"))
            return {"CANCELLED"}
        sug_res = suggest_seams_canonical(obj, max_suggestions=16, exclude_occupied=True)
        sugs = sug_res.get("suggestions") or ()
        if not sugs:
            self.report({"INFO"}, rpt_("No open matching borders found on garment"))
            return {"FINISHED"}
        added, committed_seams = 0, 0
        for s in sugs:
            if s.get("mutual_best") and not s.get("ambiguous"):
                res = apply_seam_canonical(
                    obj, seam_pairs=s["seam_pairs"], seam_id=s.get("suggestion_handle") or None,
                    expected_revision=sug_res["topology_revision"],
                )
                added += int(res.get("added_pairs", 0))
                committed_seams += 1
        self.report({"INFO"}, rpt_("Tailor Mode committed {ties} seam tie pairs across {borders} borders", ties=added, borders=committed_seams * 2))
        return {"FINISHED"}

    def _cleanup(self, context):
        for h_attr, h_set in (("_draw_handle", _ACTIVE_3D_HANDLES), ("_hud_handle", _ACTIVE_2D_HANDLES)):
            h = getattr(self, h_attr, None)
            if h is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                except Exception:
                    pass
                h_set.discard(h)
                setattr(self, h_attr, None)
        area = getattr(self, "_area", None) or getattr(context, "area", None)
        if area is not None:
            try:
                area.header_text_set(None)
                area.tag_redraw()
            except ReferenceError:
                pass

    def cancel(self, context):
        self._cleanup(context)

    @staticmethod
    def _pt_seg_dist_2d(px, py, ax, ay, bx, by):
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        if l2 < 1e-12:
            return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
        cx, cy = ax + t * dx, ay + t * dy
        return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5

    def _pick_chain(self, context, event):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None or not self._chains:
            return None
        mx, my = float(event.mouse_region_x), float(event.mouse_region_y)
        ray_orig, ray_hit_dist = None, None
        try:
            ray_orig = view3d_utils.region_2d_to_origin_3d(region, rv3d, (mx, my))
            ray_dir = view3d_utils.region_2d_to_vector_3d(region, rv3d, (mx, my))
            hit_ok, hit_loc, _nrm, _fi, _ho, _hm = context.scene.ray_cast(
                context.view_layer.depsgraph, ray_orig, ray_dir,
            )
            if hit_ok:
                ray_hit_dist = float((hit_loc - ray_orig).length)
        except Exception:
            ray_orig, ray_hit_dist = None, None

        ui_scale = max(1.0, float(getattr(context.preferences.system, "ui_scale", 1.0)))
        pick_r = 22.0 * ui_scale
        best_idx, best_score = None, pick_r
        for idx, ch in enumerate(self._chains):
            pts = self._verts_w[ch["verts"]]
            proj = [view3d_utils.location_3d_to_region_2d(region, rv3d, p) for p in pts]
            for k in range(len(proj)):
                s0 = proj[k]
                if s0 is None:
                    continue
                if k + 1 < len(proj) and proj[k + 1] is not None:
                    s1 = proj[k + 1]
                    d2 = self._pt_seg_dist_2d(mx, my, s0.x, s0.y, s1.x, s1.y)
                    mid3 = 0.5 * (pts[k] + pts[k + 1])
                else:
                    d2 = ((s0.x - mx) ** 2 + (s0.y - my) ** 2) ** 0.5
                    mid3 = pts[k]
                if d2 >= pick_r:
                    continue
                if ray_hit_dist is not None and ray_orig is not None:
                    cam_d = float(np.linalg.norm(mid3 - np.array([ray_orig.x, ray_orig.y, ray_orig.z])))
                    if cam_d > ray_hit_dist + 0.02:
                        continue
                if d2 < best_score:
                    best_score, best_idx = d2, idx
        return best_idx

    def _draw_3d(self):
        if bpy.context.region != self._region or not self._chains:
            return
        try:
            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        except Exception:
            return
        prev_blend, prev_lw = gpu.state.blend_get(), gpu.state.line_width_get()
        gpu.state.blend_set("ALPHA")
        try:
            # 1. Draw already-sewn seams cleanly in muted teal so artists see progress across multi-seam loop.
            if self._sewn_pairs:
                sewn_pts = []
                nv = len(self._verts_w)
                for a, b in self._sewn_pairs:
                    if 0 <= a < nv and 0 <= b < nv:
                        sewn_pts.append(self._verts_w[a].astype(np.float32).tolist())
                        sewn_pts.append(self._verts_w[b].astype(np.float32).tolist())
                if sewn_pts:
                    gpu.state.line_width_set(1.5)
                    batch = batch_for_shader(shader, "LINES", {"pos": sewn_pts})
                    shader.bind()
                    shader.uniform_float("color", (0.16, 0.72, 0.72, 0.55))
                    batch.draw(shader)
            # 2. Draw border chains.
            gpu.state.line_width_set(3.0)
            for idx, ch in enumerate(self._chains):
                pts = self._verts_w[ch["verts"]].astype(np.float32).tolist()
                if len(pts) < 2:
                    continue
                if idx == self._pick_a:
                    col = (0.98, 0.54, 0.14, 0.98)
                elif idx == self._pick_b:
                    col = (0.20, 0.62, 0.98, 0.98)
                elif idx == self._hover:
                    col = (0.96, 0.88, 0.30, 0.92)
                else:
                    col = (0.55, 0.62, 0.70, 0.45)
                batch = batch_for_shader(shader, "LINE_STRIP", {"pos": pts})
                shader.bind()
                shader.uniform_float("color", col)
                batch.draw(shader)
            # 3. Draw active preview ties colored by ease band.
            if self._preview is not None:
                tcol = _EASE_COLORS.get(self._preview["ease_band"], (0.2, 0.85, 0.4, 0.9))
                seg_pts = []
                for a, b in self._preview["seam_pairs"]:
                    seg_pts.append(self._verts_w[a].astype(np.float32).tolist())
                    seg_pts.append(self._verts_w[b].astype(np.float32).tolist())
                if seg_pts:
                    gpu.state.line_width_set(2.0)
                    batch = batch_for_shader(shader, "LINES", {"pos": seg_pts})
                    shader.bind()
                    shader.uniform_float("color", tcol)
                    batch.draw(shader)
        finally:
            gpu.state.line_width_set(prev_lw)
            gpu.state.blend_set(prev_blend)

    def _draw_2d_hud(self):
        """DPI-scaled, theme-aware ease-gauge HUD bar pinned to bottom-left of originating 3D region."""
        reg = bpy.context.region
        if reg != self._region or reg is None:
            return
        try:
            ui_s = max(1.0, float(getattr(bpy.context.preferences.system, "ui_scale", 1.0)))
            font_id = 0
            x0, y0 = 18.0 * ui_s, 22.0 * ui_s
            if self._preview is not None:
                pr = self._preview
                line1 = iface_(
                    n_("Seam Preview: A={la:.1f}mm  B={lb:.1f}mm  Ease={ease:+.1f}% ({band})"),
                    la=pr["length_a_mm"], lb=pr["length_b_mm"], ease=pr["ease_pct"], band=pr["ease_band"],
                )
                c1 = _EASE_COLORS.get(pr["ease_band"], (0.9, 0.9, 0.9, 1.0))
            else:
                line1 = iface_(n_("Tailor Seam Picker ({n} sewn, {u} suggested)"), n=self._sewn_count, u=len(self._suggestions))
                c1 = (0.92, 0.94, 0.98, 0.96)
            line2 = iface_(n_("LMB: Pick A/B  |  Enter: Sew  |  R: Flip  |  A/Tab: Cycle Suggest  |  RMB/Esc: Done"))
            canvas_rtl.begin(reg.width)
            try:
                with canvas_rtl.unmirrored():
                    viewport_hud.draw_hud_pill(reg, canvas_rtl.visual(line1), canvas_rtl.visual(line2))
            finally:
                canvas_rtl.end()
        except Exception:
            pass

    def _commit_pairs(self, obj, pairs, *, seam_id=None, expected_revision=None):
        """Canonical seam commit delegating directly to the shared Tailor seam service."""
        return apply_seam_canonical(
            obj, seam_pairs=pairs, seam_id=seam_id, expected_revision=expected_revision,
        )

    def _update_header(self, context):
        area = getattr(self, "_area", None) or getattr(context, "area", None)
        if area is None:
            return
        if self._preview is not None:
            pr = self._preview
            txt = iface_(
                n_("Tailor Mode ({n} sewn): A={la}mm B={lb}mm Ease={ease} ({band}) [Enter: Sew | R: Flip | A/Tab: Next | RMB/Esc: Done]"),
                n=self._sewn_count, la=pr["length_a_mm"], lb=pr["length_b_mm"],
                ease=f"{pr['ease_pct']:+.1f}%", band=pr["ease_band"],
            )
        else:
            txt = iface_(n_("Tailor Mode ({n} sewn): Click border A then B  [A/Tab: Auto-Suggest | RMB/Esc: Done]"), n=self._sewn_count)
        area.header_text_set(txt)

    def invoke(self, context, event):
        if bpy.app.background or context.area is None or context.area.type != "VIEW_3D":
            return self.execute(context)
        obj = context.scene.objects.get(self.garment_name) if self.garment_name else context.active_object
        if obj is None or obj.type != "MESH" or not obj.data.vertices:
            self.report({"ERROR"}, rpt_("Select a garment mesh first"))
            return {"CANCELLED"}
        self._obj = obj
        self._win, self._area, self._region = context.window, context.area, context.region
        self._hover = self._pick_a = self._pick_b = self._preview = None
        self._reversed = False
        self._sewn_count = 0
        self._refresh_mesh_snapshot(obj)
        self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_3d, (), "WINDOW", "POST_VIEW")
        self._hud_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_2d_hud, (), "WINDOW", "POST_PIXEL")
        _ACTIVE_3D_HANDLES.add(self._draw_handle)
        _ACTIVE_2D_HANDLES.add(self._hud_handle)
        try:
            self._update_header(context)
            context.window_manager.modal_handler_add(self)
            self._area.tag_redraw()
        except Exception:
            self._cleanup(context)
            raise
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        try:
            return self._modal_body(context, event)
        except Exception:
            self._cleanup(context)
            return {"CANCELLED"}

    def _modal_body(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            done_n = self._sewn_count
            self._cleanup(context)
            return {"FINISHED"} if done_n > 0 else {"CANCELLED"}
        if context.window != self._win or context.area != self._area or context.region != self._region:
            return {"PASS_THROUGH"}
        if event.type == "MOUSEMOVE":
            self._hover = self._pick_chain(context, event)
            self._area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            hit = self._pick_chain(context, event)
            if hit is not None:
                if self._pick_a is None or self._pick_b is not None:
                    self._pick_a, self._pick_b, self._preview = hit, None, None
                elif hit != self._pick_a:
                    self._pick_b = hit
                    self._preview = compute_seam_ease_metrics(
                        self._verts_w, self._chains[self._pick_a]["verts"],
                        self._chains[self._pick_b]["verts"], reversed_b=self._reversed,
                    )
                self._update_header(context)
                self._area.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}
        if event.type == "R" and event.value == "PRESS" and self._pick_a is not None and self._pick_b is not None:
            self._reversed = not self._reversed
            self._preview = compute_seam_ease_metrics(
                self._verts_w, self._chains[self._pick_a]["verts"],
                self._chains[self._pick_b]["verts"], reversed_b=self._reversed,
            )
            self._update_header(context)
            self._area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type in {"A", "TAB"} and event.value == "PRESS":
            if self._topology_or_xform_changed(self._obj):
                self._refresh_mesh_snapshot(self._obj)
            if self._suggestions:
                self._sug_idx = (self._sug_idx + 1) % len(self._suggestions)
                top = self._suggestions[self._sug_idx]
                self._pick_a = next((i for i, c in enumerate(self._chains) if c["chain_id"] == top["chain_a_id"]), None)
                self._pick_b = next((i for i, c in enumerate(self._chains) if c["chain_id"] == top["chain_b_id"]), None)
                self._reversed = bool(top["reversed"])
                self._preview = top
                self._update_header(context)
                self._area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS" and self._preview is not None:
            if self._topology_or_xform_changed(self._obj):
                self._refresh_mesh_snapshot(self._obj)
                self._pick_a = self._pick_b = self._preview = None
                self.report({"WARNING"}, rpt_("Garment mesh changed externally; seam preview refreshed — re-pick to sew"))
                self._update_header(context)
                self._area.tag_redraw()
                return {"RUNNING_MODAL"}
            res = apply_seam_canonical(
                self._obj, seam_pairs=self._preview["seam_pairs"],
                seam_id=(self._preview.get("suggestion_handle") or None),
                expected_revision=self._topo_rev,
            )
            self._sewn_count += 1
            try:
                bpy.ops.ed.undo_push(message=f"Tailor Sew Seam #{self._sewn_count}")  # i18n: Blender undo step label
            except Exception:
                pass
            self.report({"INFO"}, rpt_(
                "Sewed seam #{n} ({ties} ties, ease {ease}) — pick next or RMB/Esc to finish",
                n=self._sewn_count, ties=res.get("added_pairs", 0), ease=f"{self._preview['ease_pct']:+.1f}%",
            ))
            self._pick_a = self._pick_b = self._preview = None
            self._reversed = False
            self._refresh_mesh_snapshot(self._obj)
            self._update_header(context)
            self._area.tag_redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


CLASSES = (ANGELO_OT_garment_tailor_seam_modal,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for h_set in (_ACTIVE_3D_HANDLES, _ACTIVE_2D_HANDLES):
        for h in list(h_set):
            try:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
            except Exception:
                pass
        h_set.clear()
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
