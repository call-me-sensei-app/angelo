# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose-Mode interactive Persistent Multi-Pivot Bank modal & cross-platform GPU marker overlay.

Never switches out of Pose Mode (or Object Mode). Lets animators switch between up to 12 named
local pivots (click marker, ``1..9``, ``Tab``), pick a new surface contact (``P`` + LMB raycast),
and drag-rotate smoothly around the active pivot (``X``/``Y``/``Z`` axis lock, ``Shift`` precision,
native Auto-Key support, ``RMB``/``Esc`` exact rollback).
"""

import math

import bpy
from bpy.props import StringProperty
from mathutils import Matrix, Quaternion, Vector

from . import animator_pivot_bank as pbank, animator_pivot_core as pcore, input_policy
from .input_policy import modal_options
from .ui_text import iface_, n_, rpt_

_COLOR_ACTIVE = (1.0, 0.56, 0.14, 0.96)
_COLOR_OTHER = (0.24, 0.80, 0.96, 0.84)
_COLOR_PICK = (0.32, 0.96, 0.52, 0.96)


def _diamond_triangles(center, right_v, up_v, radius):
    cx, cy, cz = center
    rx, ry, rz = right_v
    ux, uy, uz = up_v
    r = float(radius)
    top = (cx + ux * r, cy + uy * r, cz + uz * r)
    bot = (cx - ux * r, cy - uy * r, cz - uz * r)
    lft = (cx - rx * r, cy - ry * r, cz - rz * r)
    rgt = (cx + rx * r, cy + ry * r, cz + rz * r)
    return [top, rgt, bot, top, bot, lft]


def _raycast_surface_or_floor(context, mx, my):
    """Raycast visible evaluated scene geometry from viewport pixel, falling back to Z=0 plane."""
    from bpy_extras import view3d_utils

    region = context.region
    rv3d = context.region_data
    if region is None or rv3d is None:
        return None, False
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, (mx, my))
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, (mx, my))
    if direction.length <= 1e-9:
        return None, False
    direction = direction.normalized()
    depsgraph = context.evaluated_depsgraph_get()
    hit, loc, _norm, _idx, _obj, _mat = context.scene.ray_cast(depsgraph, origin, direction)
    if hit:
        return (float(loc.x), float(loc.y), float(loc.z)), True
    if abs(direction.z) > 1e-6:
        t = -origin.z / direction.z
        if t > 0.0 and t < 5000.0:
            p = origin + direction * t
            return (float(p.x), float(p.y), 0.0), False
    return None, False


class ANGELO_OT_anim_pivot_bank_modal(bpy.types.Operator):
    """Interactive Pose-Mode Multi-Pivot rotate & surface contact picker (zero mode switching)"""

    bl_idname = "angelo.anim_pivot_bank_modal"
    bl_label = "Pose-Mode Multi-Pivot"
    bl_description = (
        "Rotate around persistent named pivots in Pose/Object Mode: 1-9/Tab switch pivot, "
        "P+Click pick mesh contact, X/Y/Z lock axis, Shift precision, LMB/Enter commit, RMB/Esc cancel"
    )
    bl_options = {"REGISTER", "UNDO", *modal_options("angelo.anim_pivot_bank_modal")}

    target_name: StringProperty(name="Target", default="")
    bone_name: StringProperty(name="Bone", default="")

    def _cleanup_draw(self, context):
        for attr in ("_draw_handle", "_pixel_handle"):
            handle = getattr(self, attr, None)
            if handle is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
                except Exception:
                    pass
                setattr(self, attr, None)
        if getattr(context, "area", None) is not None:
            context.area.header_text_set(None)
            context.area.tag_redraw()

    def _draw_pixel_labels(self):
        """Render numbered pivot names (1:heel, 2:ball…) and live degree readout in POST_PIXEL."""
        try:
            import blf
            import gpu
            from bpy_extras import view3d_utils
            from . import ui_tokens as tk, viewport_hud

            ctx = bpy.context
            region, rv3d = getattr(ctx, "region", None), getattr(ctx, "region_data", None)
            if region is None or rv3d is None:
                return
            obj = bpy.data.objects.get(self._target_name)
            if obj is None:
                return
            w0 = pcore._read_world_rigid(obj, bone_name=self._bone_name)
            act_nm, pivs = pbank.read_target_bank(obj, bone_name=self._bone_name)
            ui_scale = float(getattr(getattr(ctx.preferences, "system", None), "ui_scale", 1.0) or 1.0)
            sh = gpu.shader.from_builtin("UNIFORM_COLOR")
            pad_x, pad_y = 5.0 * ui_scale, 3.0 * ui_scale
            prev_blend = gpu.state.blend_get() if hasattr(gpu.state, "blend_get") else "NONE"
            with tk.themed():
                bg = tk.OVERLAY_FILL
                blf.size(0, max(10.0, 11.0 * ui_scale))
                try:
                    for idx, pv in enumerate(pivs):
                        pw = pbank.local_to_world_pivot(w0, pv["at_local"])
                        p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(pw))
                        if p2d is None:
                            continue
                        is_act = pv["name"] == act_nm
                        num_prefix = f"{idx + 1}:" if idx < 9 else ""
                        lbl = f"{num_prefix}{pv['name']}"
                        if is_act and self._rotating:
                            num_s = getattr(self, "_num_buf", "")
                            ang_s = f"{num_s}°" if num_s else f"{self._angle_deg:+.1f}°"
                            lbl = f"{lbl} [{self._axis_lock} {ang_s}]"
                        col = _COLOR_ACTIVE if is_act else _COLOR_OTHER
                        lx, ly = p2d.x + 10.0 * ui_scale, p2d.y + 6.0 * ui_scale
                        tw, th = blf.dimensions(0, lbl)
                        gpu.state.blend_set("ALPHA")
                        viewport_hud._draw_rounded_box(
                            sh, lx - pad_x, ly - pad_y, tw + 2.0 * pad_x, th + 2.0 * pad_y, 4.0 * ui_scale, bg,
                        )
                        blf.color(0, col[0], col[1], col[2], 0.96 if is_act else 0.88)
                        blf.position(0, lx, ly, 0.0)
                        blf.draw(0, lbl)
                finally:
                    gpu.state.blend_set(prev_blend)
        except Exception:
            pass

    def _draw_markers(self):
        try:
            import gpu
            from gpu_extras.batch import batch_for_shader

            ctx = bpy.context
            rv3d = getattr(ctx, "region_data", None)
            if rv3d is None:
                return
            obj = bpy.data.objects.get(self._target_name)
            if obj is None:
                return
            w0 = pcore._read_world_rigid(obj, bone_name=self._bone_name)
            act_nm, pivs = pbank.read_target_bank(obj, bone_name=self._bone_name)
            if not pivs and self._pick_preview is None:
                return

            view_inv = rv3d.view_matrix.inverted_safe()
            cam_r = tuple(view_inv.to_3x3().col[0].normalized())
            cam_u = tuple(view_inv.to_3x3().col[1].normalized())
            cam_p = view_inv.translation
            is_persp = bool(getattr(rv3d, "is_perspective", True))
            ortho_d = float(getattr(rv3d, "view_distance", 3.0))

            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
            prev_blend = gpu.state.blend_get() if hasattr(gpu.state, "blend_get") else "NONE"
            prev_depth = gpu.state.depth_test_get() if hasattr(gpu.state, "depth_test_get") else "LESS_EQUAL"
            try:
                gpu.state.blend_set("ALPHA")
                gpu.state.depth_test_set("NONE")
                for pv in pivs:
                    pw = pbank.local_to_world_pivot(w0, pv["at_local"])
                    dist = (Vector(pw) - cam_p).length if is_persp else ortho_d
                    ui_scale = float(getattr(getattr(ctx.preferences, "system", None), "ui_scale", 1.0) or 1.0)
                    rad = max(0.014, min(0.16, max(0.25, dist) * (0.018 if pv["name"] == act_nm else 0.012) * max(0.75, min(2.0, ui_scale))))
                    tris = _diamond_triangles(pw, cam_r, cam_u, rad)
                    batch = batch_for_shader(shader, "TRIS", {"pos": tris})
                    shader.bind()
                    shader.uniform_float("color", _COLOR_ACTIVE if pv["name"] == act_nm else _COLOR_OTHER)
                    batch.draw(shader)
                    if pv["name"] == act_nm:
                        # Subtle axis indicator ribbon along the locked pivot axis.
                        axis_idx = {"X": 0, "Y": 1, "Z": 2}.get(self._axis_lock, 0)
                        axis_cols = ((0.96, 0.30, 0.28, 0.88), (0.34, 0.88, 0.38, 0.88), (0.28, 0.56, 0.98, 0.88))
                        ax_local = Vector((1.0 if axis_idx == 0 else 0.0, 1.0 if axis_idx == 1 else 0.0, 1.0 if axis_idx == 2 else 0.0))
                        ax_w = Quaternion(w0[1]) @ ax_local
                        if ax_w.length > 1e-6:
                            ax_w.normalize()
                            perp = ax_w.cross(Vector(cam_p) - Vector(pw))
                            perp = perp.normalized() if perp.length > 1e-6 else Vector(cam_u)
                            half_l = rad * 4.5
                            half_t = rad * 0.14
                            p_a = Vector(pw) - ax_w * half_l
                            p_b = Vector(pw) + ax_w * half_l
                            ax_tris = [
                                tuple(p_a - perp * half_t), tuple(p_b - perp * half_t), tuple(p_b + perp * half_t),
                                tuple(p_a - perp * half_t), tuple(p_b + perp * half_t), tuple(p_a + perp * half_t),
                            ]
                            batch_ax = batch_for_shader(shader, "TRIS", {"pos": ax_tris})
                            shader.bind()
                            shader.uniform_float("color", axis_cols[axis_idx])
                            batch_ax.draw(shader)
                if self._pick_preview is not None:
                    pw = self._pick_preview
                    dist = (Vector(pw) - cam_p).length if is_persp else ortho_d
                    rad = max(0.016, min(0.12, max(0.25, dist) * 0.018))
                    tris = _diamond_triangles(pw, cam_r, cam_u, rad)
                    batch = batch_for_shader(shader, "TRIS", {"pos": tris})
                    shader.bind()
                    shader.uniform_float("color", _COLOR_PICK)
                    batch.draw(shader)
            finally:
                gpu.state.depth_test_set(prev_depth)
                gpu.state.blend_set(prev_blend)
        except Exception:
            pass

    def _capture_invocation_snapshot(self, obj):
        """Capture immutable invocation transform + Pivot Bank property BEFORE any modal mutation."""
        ent = obj.pose.bones[self._bone_name] if (obj.type == "ARMATURE" and self._bone_name) else obj
        self._rot_attr = pcore._rot_data_path(ent)
        self._inv_loc = tuple(float(v) for v in ent.location)
        self._inv_rot = tuple(float(v) for v in getattr(ent, self._rot_attr))
        self._inv_scl = tuple(float(v) for v in ent.scale)
        self._inv_had_bank = pbank.BANK_PROP in obj
        self._inv_bank_raw = obj.get(pbank.BANK_PROP) if self._inv_had_bank else None

    def _restore_invocation_snapshot(self, obj, view_layer):
        """Restore exact pre-invocation transforms AND original Pivot Bank property (including absence)."""
        if obj is None:
            return
        ent = obj.pose.bones.get(self._bone_name) if (obj.type == "ARMATURE" and self._bone_name) else obj
        if ent is not None and hasattr(self, "_inv_loc"):
            ent.location = self._inv_loc
            setattr(ent, self._rot_attr, self._inv_rot)
            ent.scale = self._inv_scl
        if getattr(self, "_inv_had_bank", False):
            obj[pbank.BANK_PROP] = self._inv_bank_raw
        elif pbank.BANK_PROP in obj:
            del obj[pbank.BANK_PROP]
        if view_layer is not None:
            view_layer.update()

    def _capture_drag_baseline(self, obj):
        """Capture per-segment drag baseline without clobbering the immutable invocation snapshot."""
        ent = obj.pose.bones[self._bone_name] if (obj.type == "ARMATURE" and self._bone_name) else obj
        self._drag_loc = tuple(float(v) for v in ent.location)
        self._drag_rot = tuple(float(v) for v in getattr(ent, self._rot_attr))
        self._drag_scl = tuple(float(v) for v in ent.scale)
        self._base_w0 = pcore._read_world_rigid(obj, bone_name=self._bone_name)

    def _restore_drag_baseline(self, obj, view_layer):
        ent = obj.pose.bones[self._bone_name] if (obj.type == "ARMATURE" and self._bone_name) else obj
        ent.location = self._drag_loc
        setattr(ent, self._rot_attr, self._drag_rot)
        ent.scale = self._drag_scl
        if view_layer is not None:
            view_layer.update()

    def _commit_autokey(self, context, obj):
        """Insert keys respecting Blender's Auto-Key & Replace-Only settings atomically."""
        if not getattr(context.scene.tool_settings, "use_keyframe_insert_auto", False):
            return
        ent = obj.pose.bones[self._bone_name] if (obj.type == "ARMATURE" and self._bone_name) else obj
        cur_loc = tuple(float(v) for v in ent.location)
        cur_rot = tuple(float(v) for v in getattr(ent, self._rot_attr))
        loc_changed = any(abs(a - b) > 1e-6 for a, b in zip(cur_loc, self._inv_loc))
        rot_changed = any(abs(a - b) > 1e-6 for a, b in zip(cur_rot, self._inv_rot))
        if not (loc_changed or rot_changed):
            return
        replace_only = getattr(context.scene.tool_settings, "auto_keying_mode", "ADD_REPLACE_KEYS") == "REPLACE_KEYS"
        ad = getattr(obj, "animation_data", None)
        has_act = ad is not None and ad.action is not None
        if replace_only and not has_act:
            return
        opts = {"INSERTKEY_REPLACE"} if replace_only else set()
        f = float(getattr(context.scene, "frame_current_final", context.scene.frame_current))
        if loc_changed:
            if not ent.keyframe_insert(data_path="location", frame=f, options=opts) and not replace_only:
                self.report({"WARNING"}, rpt_(n_("Could not auto-key location channel.")))
        if rot_changed:
            if not ent.keyframe_insert(data_path=self._rot_attr, frame=f, options=opts) and not replace_only:
                self.report({"WARNING"}, rpt_(n_("Could not auto-key rotation channel.")))

    def _apply_live_angle(self, context, obj):
        """Recompute pose preview around the active pivot for ``self._angle_deg`` on ``self._axis_lock``."""
        act_nm, _ = pbank.read_target_bank(obj, bone_name=self._bone_name)
        piv = pbank.find_bank_pivot(obj, act_nm, bone_name=self._bone_name)
        if piv is None:
            return
        self._restore_drag_baseline(obj, context.view_layer)
        d_rot = (
            self._angle_deg if self._axis_lock == "X" else 0.0,
            self._angle_deg if self._axis_lock == "Y" else 0.0,
            self._angle_deg if self._axis_lock == "Z" else 0.0,
        )
        w_new = pbank.rotate_rigid_around_local_pivot(
            self._base_w0, piv["at_local"], piv.get("axes_local_deg"), d_rot,
        )
        goal_mat = Matrix.LocRotScale(Vector(w_new[0]), Quaternion(w_new[1]), Vector((1.0, 1.0, 1.0)))
        pbank._solve_pose_or_object_world(
            obj, goal_mat, bone_name=self._bone_name, key_location=True, key_rotation=True,
        )
        context.view_layer.update()

    def cancel(self, context):
        obj = bpy.data.objects.get(getattr(self, "_target_name", ""))
        self._restore_invocation_snapshot(obj, getattr(context, "view_layer", None))
        self._cleanup_draw(context)

    def _update_header(self, context, obj):
        if getattr(context, "area", None) is None:
            return
        act_nm, pivs = pbank.read_target_bank(obj, bone_name=self._bone_name)
        mode_s = iface_("PICK SURFACE (Click mesh/floor)") if self._picking_surface else (
            iface_("ROTATE {axis} ({deg:+.1f}°)", axis=self._axis_lock, deg=self._angle_deg) if self._rotating
            else iface_("READY (Drag/R rotate)")
        )
        context.area.header_text_set(
            iface_(
                "Multi-Pivot [{pivot}] ({count}) | {mode} | "
                "1-9/Tab: Switch | P: Pick Contact | X/Y/Z: Axis | LMB/Enter: Confirm | Esc/RMB: Cancel",
                pivot=act_nm or iface_("none"), count=len(pivs), mode=mode_s,
            )
        )

    def invoke(self, context, event):
        req_name = self.target_name.strip()
        if req_name:
            obj = context.scene.objects.get(req_name) if context.scene is not None else None
            vl_objs = getattr(getattr(context, "view_layer", None), "objects", None)
            if obj is None or (vl_objs is not None and obj.name not in vl_objs):
                self.report({"ERROR"}, rpt_(n_("Target object '{name}' is not in the current view layer."), name=req_name))
                return {"CANCELLED"}
        else:
            obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(n_("Select a pose bone or object first.")))
            return {"CANCELLED"}
        bname = self.bone_name.strip()
        if not bname and obj.type == "ARMATURE" and obj.data.bones.active is not None:
            bname = obj.data.bones.active.name
        try:
            pcore._guard_pivot_target(obj, bone_name=bname)
            pbank._check_rigid_target_matrix(obj, bone_name=bname)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self._target_name = obj.name
        self._bone_name = bname
        self._picking_surface = False
        self._pick_preview = None
        self._rotating = False
        self._axis_lock = "X"
        self._angle_deg = 0.0
        self._num_buf = ""
        self._last_mouse_x = float(event.mouse_region_x)
        self._draw_handle = None
        self._pixel_handle = None

        # Capture immutable invocation baseline BEFORE auto-populating presets so Esc restores cleanly.
        self._capture_invocation_snapshot(obj)
        try:
            act_nm, pivs = pbank.read_target_bank(obj, bone_name=bname)
            if not pivs:
                pbank.auto_populate_contact_presets(context.scene, obj, bone_name=bname, view_layer=context.view_layer)
            self._capture_drag_baseline(obj)
            self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_markers, (), "WINDOW", "POST_VIEW")
            self._pixel_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_pixel_labels, (), "WINDOW", "POST_PIXEL")
            self._update_header(context, obj)
            context.window_manager.modal_handler_add(self)
        except Exception as exc:
            self._restore_invocation_snapshot(obj, context.view_layer)
            self._cleanup_draw(context)
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if context.area is not None:
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        obj = bpy.data.objects.get(self._target_name)
        if obj is None:
            self._cleanup_draw(context)
            return {"CANCELLED"}
        try:
            return self._modal_step(context, event, obj)
        except Exception as exc:
            self._restore_invocation_snapshot(obj, getattr(context, "view_layer", None))
            self._cleanup_draw(context)
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

    def _modal_step(self, context, event, obj):
        # Always allow cross-platform viewport navigation (MMB, wheel, MacBook/Windows trackpads, NDOF, view numpad).
        if event.type in (
            "MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE",
            "TRACKPADPAN", "TRACKPADZOOM", "MOUSEROTATE", "NDOF_MOTION",
            "NUMPAD_1", "NUMPAD_2", "NUMPAD_3", "NUMPAD_4", "NUMPAD_5",
            "NUMPAD_6", "NUMPAD_7", "NUMPAD_8", "NUMPAD_0", "NUMPAD_PERIOD",
        ):
            return {"PASS_THROUGH"}

        if event.type in ("ESC", "RIGHTMOUSE") and event.value == "PRESS":
            if self._picking_surface:
                self._picking_surface = False
                self._pick_preview = None
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            if self._rotating:
                # Per-segment cancel: abort only the in-flight rotation while preserving picked pivots!
                self._restore_drag_baseline(obj, context.view_layer)
                self._rotating = False
                self._angle_deg = 0.0
                self._num_buf = ""
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            self._restore_invocation_snapshot(obj, context.view_layer)
            self._cleanup_draw(context)
            return {"CANCELLED"}

        if event.type in ("RET", "NUMPAD_ENTER") and event.value == "PRESS":
            self._commit_autokey(context, obj)
            self._cleanup_draw(context)
            return {"FINISHED"}

        # P toggles interactive surface contact picking.
        if event.type == "P" and event.value == "PRESS":
            if self._rotating:
                self._restore_drag_baseline(obj, context.view_layer)
                self._rotating = False
                self._angle_deg = 0.0
            self._picking_surface = not self._picking_surface
            self._pick_preview = None
            self._update_header(context, obj)
            if context.area is not None:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if self._picking_surface:
            if event.type == "MOUSEMOVE":
                pt, _hit = _raycast_surface_or_floor(context, event.mouse_region_x, event.mouse_region_y)
                self._pick_preview = pt
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                pt, hit = _raycast_surface_or_floor(context, event.mouse_region_x, event.mouse_region_y)
                if pt is not None:
                    _, pivs = pbank.read_target_bank(obj, bone_name=self._bone_name)
                    nm = pbank.next_unique_pivot_name(pivs, "contact")
                    try:
                        pbank.upsert_bank_pivot(
                            context.scene, obj, bone_name=self._bone_name,
                            name=nm, at_world=pt, kind="custom",
                            provenance="MESH_SOLE" if hit else "MANUAL",
                            activate=True, view_layer=context.view_layer,
                        )
                    except Exception as exc:
                        self.report({"WARNING"}, str(exc))
                self._picking_surface = False
                self._pick_preview = None
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        # Axis lock toggles (immediately recompute preview when mid-rotation).
        if event.type in ("X", "Y", "Z") and event.value == "PRESS":
            self._axis_lock = event.type
            if self._rotating:
                self._apply_live_angle(context, obj)
            self._update_header(context, obj)
            if context.area is not None:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        # Numeric angle typing while rotating (e.g., -15, 22.5, BackSpace).
        if self._rotating and event.value == "PRESS":
            if event.type == "BACK_SPACE" and self._num_buf:
                self._num_buf = self._num_buf[:-1]
                try:
                    self._angle_deg = float(self._num_buf) if self._num_buf not in ("", "-", ".") else 0.0
                except ValueError:
                    self._angle_deg = 0.0
                self._apply_live_angle(context, obj)
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            ch = getattr(event, "unicode", "") or ""
            if ch in "0123456789.-" and (ch != "-" or not self._num_buf) and (ch != "." or "." not in self._num_buf):
                self._num_buf += ch
                try:
                    self._angle_deg = float(self._num_buf)
                    self._apply_live_angle(context, obj)
                except ValueError:
                    pass
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

        # Switch active pivot via Tab or 1..9 (re-anchors drag baseline if mid-drag).
        num_keys = ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE")
        if event.value == "PRESS" and (event.type == "TAB" or (not self._rotating and event.type in num_keys)):
            act_nm, pivs = pbank.read_target_bank(obj, bone_name=self._bone_name)
            if pivs:
                if self._rotating:
                    self._capture_drag_baseline(obj)
                    self._angle_deg = 0.0
                    self._num_buf = ""
                    self._last_mouse_x = float(event.mouse_region_x)
                if event.type == "TAB":
                    names = [p["name"] for p in pivs]
                    cur_i = names.index(act_nm) if act_nm in names else -1
                    nxt = names[(cur_i + 1) % len(names)]
                else:
                    idx = num_keys.index(event.type)
                    nxt = pivs[idx]["name"] if idx < len(pivs) else act_nm
                if nxt:
                    pbank.set_active_bank_pivot(obj, bone_name=self._bone_name, name=nxt)
            self._update_header(context, obj)
            if context.area is not None:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        # R or LMB starts/commits live rotation around active pivot.
        if event.type == "R" and event.value == "PRESS":
            self._rotating = True
            self._last_mouse_x = float(event.mouse_region_x)
            self._angle_deg = 0.0
            self._num_buf = ""
            self._capture_drag_baseline(obj)
            self._update_header(context, obj)
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if self._rotating:
                self._commit_autokey(context, obj)
                self._cleanup_draw(context)
                return {"FINISHED"}
            # Check if clicking close to a bank marker to activate it (HiDPI-scaled); otherwise start drag-rotate.
            from bpy_extras import view3d_utils
            act_nm, pivs = pbank.read_target_bank(obj, bone_name=self._bone_name)
            w0 = pcore._read_world_rigid(obj, bone_name=self._bone_name)
            ui_scale = float(getattr(getattr(context.preferences, "system", None), "ui_scale", 1.0) or 1.0)
            best_nm, best_d = None, 22.0 * max(0.75, min(2.5, ui_scale))
            if context.region is not None and context.region_data is not None:
                for pv in pivs:
                    pw = pbank.local_to_world_pivot(w0, pv["at_local"])
                    p2d = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, Vector(pw))
                    if p2d is not None:
                        d = math.hypot(p2d.x - event.mouse_region_x, p2d.y - event.mouse_region_y)
                        if d < best_d:
                            best_d, best_nm = d, pv["name"]
            if best_nm is not None and best_nm != act_nm:
                pbank.set_active_bank_pivot(obj, bone_name=self._bone_name, name=best_nm)
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            self._rotating = True
            self._last_mouse_x = float(event.mouse_region_x)
            self._angle_deg = 0.0
            self._num_buf = ""
            self._capture_drag_baseline(obj)
            self._update_header(context, obj)
            return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE" and self._rotating:
            mx = float(event.mouse_region_x)
            step_dx = mx - self._last_mouse_x
            self._last_mouse_x = mx
            if not self._num_buf and abs(step_dx) > 1e-6:
                sens = 0.08 if event.shift else 0.35
                self._angle_deg += step_dx * sens
                self._apply_live_angle(context, obj)
                self._update_header(context, obj)
                if context.area is not None:
                    context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}
