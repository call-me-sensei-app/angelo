# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D Viewport Body Jiggle Region Editor Modal & 1-click user operators."""

import math
import time
import numpy as np

import bpy
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import app_hooks, card_identity, input_policy, viewport_hud
from .display_text import error_message
from .studios.body_jiggle import ops as bj_ops, regions as bj_regions, sample as bj_sample, weights as bj_weights
from .studios.body_jiggle.spec import REGION_KEYS
from .ui_text import iface_, n_, rpt_

_ACTIVE = None

HUD_TITLE = n_("Body Jiggle Regions")
HUD_HINT = n_("Drag center: Move · Drag rim / Wheel: Resize · E: Toggle ({active}) · M: Mirror ({mirror}) · H: Heatmap ({heat}) · T: Bounce · R: Reset · Enter: Apply · Esc: Cancel")
HUD_ON = n_("On")
HUD_OFF = n_("Off")

_MIRROR_PAIRS = {
    "BREAST_L": "BREAST_R",
    "BREAST_R": "BREAST_L",
    "GLUTE_L": "GLUTE_R",
    "GLUTE_R": "GLUTE_L",
}


@bpy.app.handlers.persistent
def _on_load_pre(_dummy=None):
    global _ACTIVE
    op, _ACTIVE = _ACTIVE, None
    if op is not None:
        try:
            op._cleanup(None)
        except Exception:
            pass
    bj_ops.stop_test_bounce_preview()


def _ellipsoid_wire_lines(center, ax_x, ax_y, ax_z, radii, segs=32):
    """Build 3 orthogonal great-circle line-segment pairs in world space for one region ellipsoid."""
    c = np.asarray(center, dtype=np.float64)
    bx = np.asarray(ax_x, dtype=np.float64) * float(radii[0])
    by = np.asarray(ax_y, dtype=np.float64) * float(radii[1])
    bz = np.asarray(ax_z, dtype=np.float64) * float(radii[2])
    ang = np.linspace(0.0, 2.0 * math.pi, segs + 1)
    ca, sa = np.cos(ang), np.sin(ang)
    pts = []
    for u, v in ((bx, bz), (bx, by), (by, bz)):
        ring = c[None, :] + ca[:, None] * u[None, :] + sa[:, None] * v[None, :]
        for i in range(segs):
            pts.append(tuple(float(x) for x in ring[i]))
            pts.append(tuple(float(x) for x in ring[i + 1]))
    return pts


def _draw_regions_3d(op):
    if not getattr(op, "_regions", None):
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("NONE")
    gpu.state.line_width_set(2.0)

    # Cached GPU heatmap point cloud (zero per-redraw VBO rebuilds!)
    if op._show_heatmap and op._heat_batch is not None:
        pt_shader = gpu.shader.from_builtin("SMOOTH_COLOR")
        gpu.state.point_size_set(6.5)
        pt_shader.bind()
        op._heat_batch.draw(pt_shader)

    # Cached wireframe + center dot batches per region (rebuilt only when regions/selection change)
    if op._wire_batches is None:
        op._rebuild_wire_batches()

    for rkey, line_batch, dot_batch, enabled in op._wire_batches:
        is_sel = (rkey == op._active)
        is_hov = (rkey == op._hover)
        if not enabled:
            col = (0.85, 0.85, 0.85, 0.55) if (is_sel or is_hov) else (0.65, 0.65, 0.65, 0.28)
        elif is_sel:
            col = (1.0, 0.72, 0.18, 0.95)
        elif is_hov:
            col = (0.45, 0.92, 1.0, 0.90)
        elif "BREAST" in rkey:
            col = (0.95, 0.42, 0.65, 0.80)
        else:
            col = (0.35, 0.78, 0.98, 0.80)
        gpu.state.line_width_set(2.4 if (is_sel or is_hov) else (1.8 if enabled else 1.2))
        shader.bind()
        shader.uniform_float("color", col)
        line_batch.draw(shader)

        gpu.state.point_size_set(9.0 if is_sel else (7.0 if enabled else 5.5))
        shader.bind()
        shader.uniform_float("color", (1.0, 1.0, 1.0, 0.95) if is_sel else col)
        dot_batch.draw(shader)

    gpu.state.point_size_set(1.0)
    gpu.state.line_width_set(1.0)
    gpu.state.blend_set("NONE")


class ANGELO_OT_body_jiggle_regions_modal(bpy.types.Operator):
    bl_idname = "angelo.body_jiggle_regions_modal"
    bl_label = "Adjust Body Jiggle Regions"
    bl_description = "Interactively move, resize, and toggle mirrored Breast & Glute jiggle ellipsoids with live weight heatmap"
    bl_options = {"REGISTER"}

    armature_name: bpy.props.StringProperty(name="Armature", default="", options={"SKIP_SAVE"})
    mirror_x: bpy.props.BoolProperty(name="Mirror X", default=True)
    show_heatmap: bpy.props.BoolProperty(name="Show Weight Heatmap", default=True)

    def _status_text(self):
        act_lbl = self._active or self._hover or "—"
        return iface_(
            HUD_HINT,
            active=act_lbl,
            mirror=iface_(HUD_ON if self._mirror else HUD_OFF),
            heat=iface_(HUD_ON if self._show_heatmap else HUD_OFF),
        )

    def _rebuild_wire_batches(self):
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        batches = []
        for rkey, reg in self._regions.items():
            center = bj_regions.region_ellipsoid_center(reg)
            lines = _ellipsoid_wire_lines(
                center, reg["axis_x_world"], reg["axis_y_world"], reg["axis_z_world"], reg["radii"],
            )
            line_b = batch_for_shader(shader, "LINES", {"pos": lines})
            dot_b = batch_for_shader(shader, "POINTS", {"pos": [tuple(float(x) for x in center)]})
            batches.append((rkey, line_b, dot_b, bool(reg.get("enabled", False))))
        self._wire_batches = batches

    def _rebuild_heatmap(self, *, throttle=False):
        if not self._show_heatmap or self._verts_w is None or len(self._verts_w) == 0:
            self._heat_batch = None
            return
        now = time.monotonic()
        if throttle and (now - self._last_heat_ts) < 0.045:
            return
        self._last_heat_ts = now
        rw = bj_weights.compute_body_weights(self._verts_w, self._nrms_w, self._regions)
        w_tot = np.zeros(len(self._verts_w), dtype=np.float64)
        for arr in rw.values():
            w_tot = np.maximum(w_tot, arr)
        idx = np.flatnonzero(w_tot > 0.02)
        if len(idx) == 0:
            self._heat_batch = None
            return
        if len(idx) > 8000:
            idx = idx[np.linspace(0, len(idx) - 1, 8000).astype(np.int64)]
        pts = np.ascontiguousarray(self._verts_w[idx], dtype=np.float32)
        t = np.clip(w_tot[idx], 0.0, 1.0).astype(np.float32)
        r = np.clip(2.0 * t - 0.5, 0.0, 1.0)
        g = np.clip(np.where(t < 0.5, 2.0 * t, 2.0 * (1.0 - t)), 0.0, 1.0)
        b = np.clip(1.0 - 2.0 * t, 0.0, 1.0)
        a = np.full_like(t, 0.85)
        cols = np.ascontiguousarray(np.column_stack((r, g, b, a)), dtype=np.float32)
        pt_shader = gpu.shader.from_builtin("SMOOTH_COLOR")
        self._heat_batch = batch_for_shader(pt_shader, "POINTS", {"pos": pts, "color": cols})

    def _push_undo(self):
        snap = {k: {kk: (list(vv) if isinstance(vv, list) else vv) for kk, vv in v.items()} for k, v in self._regions.items()}
        self._undo_stack.append(snap)
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)

    def _region_center(self, reg):
        return bj_regions.region_ellipsoid_center(reg)

    def _sagittal_normal(self, rkey):
        """Return unit mirror plane normal (L -> R axis) in world space for rotated characters."""
        opp = _MIRROR_PAIRS.get(rkey)
        if opp and opp in self._regions:
            c1 = self._region_center(self._regions[rkey])
            c2 = self._region_center(self._regions[opp])
            dv = c1 - c2
            n = float(np.linalg.norm(dv))
            if n > 1e-4:
                return dv / n
        arm = self._arm_ref.get() if getattr(self, "_arm_ref", None) else None
        if arm is not None:
            x_ax = np.array(arm.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0)), dtype=np.float64)
            n = float(np.linalg.norm(x_ax))
            if n > 1e-6:
                return x_ax / n
        return np.array([1.0, 0.0, 0.0], dtype=np.float64)

    def _pick_region(self, context, mx, my):
        """Pick center (MOVE) or projected silhouette rim (SCALE) across both enabled & disabled regions."""
        region = context.region
        rv3d = context.region_data
        if region is None or rv3d is None:
            return None, "MOVE"
        best_key, best_mode, best_d = None, "MOVE", 1e9
        for rkey, reg in self._regions.items():
            c = self._region_center(reg)
            p2 = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(c))
            if p2 is None:
                continue
            d_c = math.hypot(mx - p2.x, my - p2.y)
            # Project all 3 principal axes so side views never collapse the resize rim handle!
            rads = reg.get("radii") or (0.06, 0.06, 0.06)
            r_px = 14.0
            for ax_k, rad_v in (("axis_x_world", rads[0]), ("axis_y_world", rads[1]), ("axis_z_world", rads[2])):
                rim_3d = c + np.asarray(reg[ax_k], dtype=np.float64) * float(rad_v)
                r2 = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(rim_3d))
                if r2 is not None:
                    r_px = max(r_px, math.hypot(r2.x - p2.x, r2.y - p2.y))
            # Slightly prefer enabled regions on ties
            tie_bias = 0.0 if reg.get("enabled", False) else 4.0
            if d_c < min(20.0, 0.45 * r_px) and (d_c + tie_bias) < best_d:
                best_key, best_mode, best_d = rkey, "MOVE", d_c + tie_bias
            elif abs(d_c - r_px) < 14.0 and (abs(d_c - r_px) + tie_bias) < best_d:
                best_key, best_mode, best_d = rkey, "SCALE", abs(d_c - r_px) + tie_bias
        return best_key, best_mode

    def _cleanup(self, context=None):
        global _ACTIVE
        if _ACTIVE is self:
            _ACTIVE = None
        if getattr(self, "_h3d", None) is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._h3d, "WINDOW")
            except (ValueError, RuntimeError):
                pass
            self._h3d = None
        self._heat_batch = None
        self._wire_batches = None
        bj_ops.stop_test_bounce_preview()
        arm = self._arm_ref.get() if getattr(self, "_arm_ref", None) is not None else None
        if arm is not None and getattr(self, "_orig_pose_pos", None) is not None:
            try:
                arm.data.pose_position = self._orig_pose_pos
            except (ReferenceError, AttributeError):
                pass
        viewport_hud.clear_status(context or bpy.context)
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        self._cleanup(context)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        global _ACTIVE
        if _ACTIVE is not None:
            try:
                _ACTIVE._cleanup(context)
            except Exception:
                pass
            _ACTIVE = None
        if context.area is None or context.area.type != "VIEW_3D" or context.region is None:
            self.report({"ERROR"}, rpt_("Run Adjust Body Jiggle Regions from a 3D Viewport"))
            return {"CANCELLED"}

        scene = context.scene
        try:
            arm, body, _garms = bj_ops._resolve_armature_and_body(scene, {"armature": self.armature_name or None})
        except Exception as exc:
            self.report({"ERROR"}, error_message(exc))
            return {"CANCELLED"}
        if arm is None or body is None:
            self.report({"ERROR"}, rpt_("Select a rigged character mesh or armature first"))
            return {"CANCELLED"}

        self._arm_ref = card_identity.Ref(arm)
        self._body_ref = card_identity.Ref(body)
        self._orig_pose_pos = arm.data.pose_position
        self._h3d = None
        self._heat_batch = None
        self._wire_batches = None
        try:
            state = bj_sample.read_jiggle_state(arm)
            verts_w, nrms_w = bj_sample.read_mesh_rest_arrays(body)
            if state is not None and state.get("regions"):
                regs = bj_sample.resolve_regions_to_world(arm, state["regions"])
            else:
                bones_w, df = bj_sample.read_armature_bones_world(arm)
                det = bj_regions.detect_body_regions(verts_w, bones_w, force_enable=True, deform_flags=df)
                regs = det["regions"]

            # Pre-filter mesh vertices to torso+pelvis band once so drag heatmaps stay instant on 150k-vert meshes!
            if len(verts_w) > 0 and regs:
                centers = np.array([bj_regions.region_ellipsoid_center(r) for r in regs.values()], dtype=np.float64)
                max_r = max(0.25, max(float(r.get("radius_mean", 0.08)) for r in regs.values()) * 4.0)
                v_min = centers.min(axis=0) - max_r
                v_max = centers.max(axis=0) + max_r
                t_mask = np.all((verts_w >= v_min) & (verts_w <= v_max), axis=1)
                if np.count_nonzero(t_mask) >= 16:
                    verts_w = verts_w[t_mask]
                    nrms_w = nrms_w[t_mask]

            arm.data.pose_position = "REST"
            self._verts_w = verts_w
            self._nrms_w = nrms_w
            self._orig_regions = {k: {kk: (list(vv) if isinstance(vv, list) else vv) for kk, vv in v.items()} for k, v in regs.items()}
            self._regions = regs
            self._mirror = bool(self.mirror_x)
            self._show_heatmap = bool(self.show_heatmap)
            self._undo_stack = []
            self._active = None
            self._hover = None
            self._drag_mode = None
            self._drag_start_pt = None
            self._drag_start_center = None
            self._drag_start_radii = None
            self._drag_start_base = None
            self._drag_start_apex = None
            self._drag_start_opp_base = None
            self._drag_start_opp_apex = None
            self._drag_mirror_normal = None
            self._armed = False
            self._last_heat_ts = 0.0
            self._rebuild_wire_batches()
            self._rebuild_heatmap(throttle=False)

            app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)
            self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_regions_3d, (self,), "WINDOW", "POST_VIEW")
            _ACTIVE = self
            viewport_hud.set_status(context, self._status_text())
            context.window_manager.modal_handler_add(self)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        except Exception as exc:
            self._cleanup(context)
            self.report({"ERROR"}, error_message(exc))
            return {"CANCELLED"}

    def _apply_delta(self, rkey, delta_w=None, radius_scale=None):
        reg = self._regions[rkey]
        if delta_w is not None:
            reg["base_world"] = [round(float(self._drag_start_base[i] + delta_w[i]), 6) for i in range(3)]
            reg["apex_world"] = [round(float(self._drag_start_apex[i] + delta_w[i]), 6) for i in range(3)]
            reg["needs_check"] = False
        if radius_scale is not None:
            sc = max(0.25, min(3.0, float(radius_scale)))
            rads = [max(0.01, round(float(self._drag_start_radii[i]) * sc, 6)) for i in range(3)]
            reg["radii"] = rads
            reg["radius_mean"] = round(0.5 * (rads[0] + rads[2]), 6)
            reg["needs_check"] = False

        if self._mirror:
            opp = _MIRROR_PAIRS.get(rkey)
            if opp and opp in self._regions:
                o_reg = self._regions[opp]
                if delta_w is not None and self._drag_start_opp_base is not None:
                    # Reflect delta across armature's true sagittal plane (works under arbitrary Z rotation!)
                    n_hat = self._drag_mirror_normal if self._drag_mirror_normal is not None else self._sagittal_normal(rkey)
                    dv = np.asarray(delta_w, dtype=np.float64)
                    mir_d = dv - 2.0 * float(np.dot(dv, n_hat)) * n_hat
                    o_reg["base_world"] = [round(float(self._drag_start_opp_base[i] + mir_d[i]), 6) for i in range(3)]
                    o_reg["apex_world"] = [round(float(self._drag_start_opp_apex[i] + mir_d[i]), 6) for i in range(3)]
                    o_reg["needs_check"] = False
                if radius_scale is not None:
                    o_reg["radii"] = list(reg["radii"])
                    o_reg["radius_mean"] = reg["radius_mean"]
                    o_reg["needs_check"] = False
        self._wire_batches = None

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if event.type in {"MOUSEMOVE", "LEFTMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self._armed = True

        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            if self._drag_mode:
                # Cancel the active drag cleanly without closing the modal or opening Blender's context menu
                self._drag_mode = None
                if self._undo_stack:
                    self._regions = self._undo_stack.pop()
                    self._wire_batches = None
                    self._rebuild_heatmap(throttle=False)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            return {"CANCELLED"}

        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS" and self._armed:
            arm = self._arm_ref.get()
            body = self._body_ref.get()
            if arm is not None and body is not None:
                overrides = []
                for rkey in REGION_KEYS:
                    cur = self._regions[rkey]
                    orig = self._orig_regions[rkey]
                    dx = [cur["base_world"][i] - orig["base_world"][i] for i in range(3)]
                    overrides.append({
                        "region": rkey,
                        "enabled": bool(cur.get("enabled", False)),
                        "center_offset": dx,
                        "radii": list(cur["radii"]),
                    })
                try:
                    # Temporarily restore pose position for baking; if apply fails, stay open so edits aren't lost!
                    arm.data.pose_position = self._orig_pose_pos
                    bj_ops.setup_or_update_body_jiggle(
                        context.scene,
                        {"armature": arm.name, "target_object": body.name, "region_overrides": overrides},
                        is_update=True,
                        is_region_adjust=True,
                    )
                    bpy.ops.ed.undo_push(message=iface_(HUD_TITLE))
                except Exception as exc:
                    arm.data.pose_position = "REST"
                    self.report({"ERROR"}, error_message(exc))
                    context.area.tag_redraw()
                    return {"RUNNING_MODAL"}
            self._cleanup(context)
            return {"FINISHED"}

        if event.type == "E" and event.value == "PRESS":
            tgt_key = self._active or self._hover
            if tgt_key and tgt_key in self._regions:
                self._push_undo()
                new_en = not bool(self._regions[tgt_key].get("enabled", False))
                self._regions[tgt_key]["enabled"] = new_en
                if new_en:
                    self._regions[tgt_key]["needs_check"] = False
                if self._mirror:
                    opp = _MIRROR_PAIRS.get(tgt_key)
                    if opp and opp in self._regions:
                        self._regions[opp]["enabled"] = new_en
                        if new_en:
                            self._regions[opp]["needs_check"] = False
                self._wire_batches = None
                self._rebuild_heatmap(throttle=False)
                viewport_hud.set_status(context, self._status_text())
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "M" and event.value == "PRESS":
            self._mirror = not self._mirror
            viewport_hud.set_status(context, self._status_text())
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "H" and event.value == "PRESS":
            self._show_heatmap = not self._show_heatmap
            self._rebuild_heatmap(throttle=False)
            viewport_hud.set_status(context, self._status_text())
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "R" and event.value == "PRESS":
            self._push_undo()
            self._regions = {k: {kk: (list(vv) if isinstance(vv, list) else vv) for kk, vv in v.items()} for k, v in self._orig_regions.items()}
            self._wire_batches = None
            self._rebuild_heatmap(throttle=False)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "T" and event.value == "PRESS":
            arm = self._arm_ref.get()
            if arm is not None:
                if bj_sample.read_jiggle_state(arm) is None:
                    self.report({"WARNING"}, rpt_("Press Enter to apply Body Jiggle before running Test Bounce."))
                else:
                    arm.data.pose_position = "POSE"
                    ok, msg = bj_ops.start_test_bounce_preview(
                        context.scene, arm, restore_pose_position="REST",
                    )
                    if not ok:
                        arm.data.pose_position = "REST"
                        self.report({"WARNING"}, msg)
            return {"RUNNING_MODAL"}

        if event.type == "Z" and event.value == "PRESS" and (event.ctrl or event.oskey):
            if self._undo_stack:
                self._regions = self._undo_stack.pop()
                self._wire_batches = None
                self._rebuild_heatmap(throttle=False)
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        mx, my = float(event.mouse_region_x), float(event.mouse_region_y)

        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            hit_key, _ = self._pick_region(context, mx, my)
            if hit_key is not None:
                self._push_undo()
                self._active = hit_key
                reg = self._regions[hit_key]
                self._drag_start_radii = list(reg["radii"])
                self._drag_start_opp_base = None
                self._drag_start_opp_apex = None
                sc = 1.08 if event.type == "WHEELUPMOUSE" else (1.0 / 1.08)
                self._apply_delta(hit_key, radius_scale=sc)
                self._rebuild_heatmap(throttle=False)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}

        if event.type == "LEFTMOUSE":
            if event.value == "PRESS":
                hit_key, hit_mode = self._pick_region(context, mx, my)
                if hit_key is not None:
                    self._push_undo()
                    self._active = hit_key
                    self._drag_mode = hit_mode
                    reg = self._regions[hit_key]
                    # Auto-enable a disabled region when the artist grabs and moves it
                    if not reg.get("enabled", False):
                        reg["enabled"] = True
                        reg["needs_check"] = False
                        if self._mirror:
                            opp_e = _MIRROR_PAIRS.get(hit_key)
                            if opp_e and opp_e in self._regions:
                                self._regions[opp_e]["enabled"] = True
                                self._regions[opp_e]["needs_check"] = False
                    c3 = Vector(self._region_center(reg))
                    self._drag_start_center = c3.copy()
                    self._drag_start_pt = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, (mx, my), c3)
                    self._drag_start_base = list(reg["base_world"])
                    self._drag_start_apex = list(reg["apex_world"])
                    self._drag_start_radii = list(reg["radii"])
                    self._drag_mirror_normal = self._sagittal_normal(hit_key)
                    opp = _MIRROR_PAIRS.get(hit_key)
                    if opp and opp in self._regions:
                        self._drag_start_opp_base = list(self._regions[opp]["base_world"])
                        self._drag_start_opp_apex = list(self._regions[opp]["apex_world"])
                    else:
                        self._drag_start_opp_base = None
                        self._drag_start_opp_apex = None
                    self._wire_batches = None
                    viewport_hud.set_status(context, self._status_text())
                    context.area.tag_redraw()
                    return {"RUNNING_MODAL"}
                return {"PASS_THROUGH"}
            elif event.value == "RELEASE" and self._drag_mode:
                self._drag_mode = None
                self._rebuild_heatmap(throttle=False)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE":
            if self._drag_mode and self._active is not None:
                c3 = self._drag_start_center
                cur_3d = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, (mx, my), c3)
                if self._drag_mode == "MOVE":
                    delta = cur_3d - self._drag_start_pt
                    self._apply_delta(self._active, delta_w=(delta.x, delta.y, delta.z))
                elif self._drag_mode == "SCALE":
                    d0 = max(1e-4, (self._drag_start_pt - c3).length)
                    d1 = max(1e-4, (cur_3d - c3).length)
                    self._apply_delta(self._active, radius_scale=d1 / d0)
                self._rebuild_heatmap(throttle=True)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            new_hover, _ = self._pick_region(context, mx, my)
            if new_hover != self._hover:
                self._hover = new_hover
                viewport_hud.set_status(context, self._status_text())
                context.area.tag_redraw()
            return {"PASS_THROUGH"}

        return {"PASS_THROUGH"}


class ANGELO_OT_body_jiggle_setup(bpy.types.Operator):
    bl_idname = "angelo.body_jiggle_setup"
    bl_label = "Set Up Body Jiggle"
    bl_description = "One-click anatomical breast and butt jiggle physics (opens Body Jiggle in Animator Pack)"
    bl_options = {"REGISTER"}

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[("AUTO", "Mesh Only (Safe)", ""), ("MESH", "Mesh Only (Keep Rig)", ""), ("BONE", "Bones (Game Export)", "")],
        default="AUTO",
    )
    preset: bpy.props.EnumProperty(
        name="Preset",
        items=[("FIRM", "Firm", ""), ("NATURAL", "Natural", ""), ("SOFT", "Soft", ""), ("STYLIZED", "Stylized", "")],
        default="NATURAL",
    )
    support: bpy.props.EnumProperty(
        name="Support",
        items=[("NONE", "None", ""), ("LIGHT", "Light", ""), ("FITTED", "Fitted", ""), ("TIGHT", "Tight", "")],
        default="NONE",
    )

    def execute(self, context):
        try:
            res = bj_ops.setup_or_update_body_jiggle(
                context.scene,
                {"mode": self.mode, "preset": self.preset, "support": self.support},
                is_update=False,
            )
            bpy.ops.ed.undo_push(message=iface_(n_("Set Up Body Jiggle")))
            # Open Animator Pack directly to the Body Jiggle section when in GUI
            if not bpy.app.background and hasattr(bpy.ops.angelo, "animator_pack_card"):
                try:
                    bpy.ops.angelo.animator_pack_card(target_tab="jiggle")
                except Exception:
                    pass
            enabled = ", ".join(res.get("enabled_regions") or ()) or iface_(n_("none (open Adjust Regions)"))
            self.report({"INFO"}, rpt_("Body Jiggle ({mode}) active: {regions}", mode=res["mode"], regions=enabled))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, error_message(exc))
            return {"CANCELLED"}


class ANGELO_OT_body_jiggle_test_bounce(bpy.types.Operator):
    bl_idname = "angelo.body_jiggle_test_bounce"
    bl_label = "Test Body Jiggle Bounce"
    bl_description = "Run a non-destructive 2-hop viewport bounce preview on the active character"
    bl_options = {"REGISTER"}

    def execute(self, context):
        arm, _body, _g = bj_ops._resolve_armature_and_body(context.scene, {})
        if arm is None:
            self.report({"ERROR"}, rpt_("Select a rigged character mesh or armature first"))
            return {"CANCELLED"}
        ok, msg = bj_ops.start_test_bounce_preview(context.scene, arm)
        self.report({"INFO" if ok else "WARNING"}, msg)
        return {"FINISHED" if ok else "CANCELLED"}


class ANGELO_OT_body_jiggle_remove(bpy.types.Operator):
    bl_idname = "angelo.body_jiggle_remove"
    bl_label = "Remove Body Jiggle"
    bl_description = "Remove Body Jiggle modifiers, proxies, layers, injected bones and restore exact original weights"
    bl_options = {"REGISTER"}

    def execute(self, context):
        try:
            res = bj_ops.remove_body_jiggle(context.scene, {})
            if not res.get("removed"):
                self.report({"INFO"}, rpt_("Nothing to remove — Body Jiggle is not set up on this rig."))
                return {"FINISHED"}
            bpy.ops.ed.undo_push(message=iface_(n_("Remove Body Jiggle")))
            self.report({"INFO"}, rpt_("Body Jiggle removed ({count} vertices restored)", count=res.get("restored_vertices", 0)))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, error_message(exc))
            return {"CANCELLED"}


_CLASSES = (
    ANGELO_OT_body_jiggle_regions_modal,
    ANGELO_OT_body_jiggle_setup,
    ANGELO_OT_body_jiggle_test_bounce,
    ANGELO_OT_body_jiggle_remove,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)


def unregister():
    bj_ops.stop_test_bounce_preview()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
