# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D Viewport Joint-Nudge & 1-Click Refit modal for Rig & Skinning Transfer."""

import json

import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Vector

from . import (
    card_identity,
    char_conform_landmarks as lm_mod,
    char_conform_mesh3d as mesh3d,
    char_conform_ops as conform_ops,
    input_policy,
    rig_edit,
    rig_transfer_geom as geom_mod,
    rig_transfer_joints_draw as draw_mod,
    rig_transfer_ops as ops_mod,
    rig_transfer_refit as refit_mod,
    viewport_hud,
)
from .cloth_refit_ops import check_writable_targets
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .rig_transfer_joints_draw import (  # noqa: F401
    HUD_HINT_REFIT,
    HUD_HINT_SAVE,
    HUD_NONE,
    HUD_OFF,
    HUD_ON,
    HUD_TITLE,
    JOINT_LABELS as _JOINT_LABELS,
    draw_joint_badges_2d as _draw_joint_badges_2d,
    draw_joints_3d as _draw_joints_3d,
    draw_joints_hud as _draw_joints_hud,
    is_overridden as _is_overridden,
    pick_joints as _pick_joints,
    region_matches as _region_matches,
    visible_joint_names as _visible_joint_names,
)
from .rig_transfer_spec import RIG_TRANSFER_JOINTS_PROP, mirror_joint_name
from .ui_text import iface_, plural_, rpt_
from .display_text import error_message

_ACTIVE = None


@bpy.app.handlers.persistent
def _on_load_pre(_dummy=None):
    global _ACTIVE
    op, _ACTIVE = _ACTIVE, None
    if op is not None:
        try:
            op._cleanup(None)
        except Exception:
            pass


class ANGELO_OT_rig_transfer_joints_modal(bpy.types.Operator):
    bl_idname = "angelo.rig_transfer_joints_modal"
    bl_label = "Adjust Transfer Joints"
    bl_description = "Drag transferred joint pivots in the 3D Viewport with L/R symmetry and refit on Enter"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="", options={"SKIP_SAVE"})
    mirror_x: bpy.props.BoolProperty(name="Mirror X", default=True)
    show_fingers: bpy.props.BoolProperty(name="Show Fingers", default=False)
    reproject_weights: bpy.props.BoolProperty(name="Refresh Local Weights", default=True)

    def _status_text(self):
        tmpl = HUD_HINT_REFIT if getattr(self, "_has_rig", False) else HUD_HINT_SAVE
        return iface_(
            tmpl,
            mirror=iface_(HUD_ON if self._mirror else HUD_OFF),
            fingers=iface_(HUD_ON if self._show_fingers else HUD_OFF),
            xray=iface_(HUD_ON if self._xray else HUD_OFF),
        )

    def _cleanup(self, context=None):
        global _ACTIVE
        if _ACTIVE is self:
            _ACTIVE = None
        for attr in ("_h2d", "_h3d"):
            h = getattr(self, attr, None)
            if h is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                except (ValueError, RuntimeError):
                    pass
                setattr(self, attr, None)
        space, orig_xray = getattr(self, "_space", None), getattr(self, "_orig_xray", None)
        if space is not None and orig_xray is not None:
            try:
                space.shading.show_xray = bool(orig_xray)
            except (ReferenceError, AttributeError):
                pass
        arm_ref, orig_pose = getattr(self, "_arm_ref", None), getattr(self, "_orig_pose_pos", None)
        if arm_ref is not None and orig_pose is not None:
            arm = arm_ref.get()
            if arm is not None and getattr(arm, "data", None) is not None:
                try:
                    arm.data.pose_position = orig_pose
                except (ReferenceError, AttributeError):
                    pass
        viewport_hud.clear_status(context or bpy.context)
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        self._cleanup(context)

    def _push_undo(self):
        self._undo_stack.append({k: v.copy() for k, v in self._joints.items()})
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)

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
            self.report({"ERROR"}, rpt_("Run Adjust Transfer Joints from a 3D Viewport"))
            return {"CANCELLED"}
        scene = context.scene
        tgt = scene.objects.get(self.target_name) if self.target_name else context.active_object
        if tgt is None or tgt.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a target character mesh first"))
            return {"CANCELLED"}
        try:
            check_writable_targets([tgt])
        except ValueError as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass

        self._target_ref = card_identity.Ref(tgt)
        arm = find_body_armature(tgt)
        self._has_rig = arm is not None
        self._arm_ref = card_identity.Ref(arm) if arm is not None else None
        self._orig_pose_pos = arm.data.pose_position if (arm is not None and getattr(arm, "data", None) is not None) else None
        if arm is not None and getattr(arm, "data", None) is not None and arm.data.pose_position != "REST":
            arm.data.pose_position = "REST"

        tv, _te, tt = _mesh_world_arrays(tgt)
        self._frame = geom_mod.compute_character_frame(tv, tt)
        tv_c = geom_mod.to_canonical(tv, self._frame)
        self._bounds_lo, self._bounds_hi = (tv.min(axis=0), tv.max(axis=0)) if len(tv) else (np.zeros(3), np.ones(3))
        stored = conform_ops.parse_json_prop(tgt.data, RIG_TRANSFER_JOINTS_PROP, {})
        if not isinstance(stored, dict):
            stored = {}
        mw = np.array(tgt.matrix_world, dtype=np.float64)
        if isinstance(stored.get("auto_local"), dict) and stored["auto_local"]:
            auto_raw = {k: (np.asarray(p, dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3]).tolist() for k, p in stored["auto_local"].items()}
        else:
            auto_raw = stored.get("auto") or {}
        if not auto_raw:
            tgt_lm_c = lm_mod.extract_mesh_landmarks(tv_c, tt)
            auto_raw, _ = ops_mod.collect_auto_joints(tv_c, tt, mesh3d.build_mesh_edges(tt), tgt_lm_c, include_fingers=True, frame=self._frame)
        self._auto = {k: Vector(tuple(map(float, p))) for k, p in auto_raw.items()}
        self._joints = {k: v.copy() for k, v in self._auto.items()}
        if isinstance(stored.get("overrides_local"), dict) and stored["overrides_local"]:
            ov_raw = {k: (np.asarray(p, dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3]).tolist() for k, p in stored["overrides_local"].items()}
        else:
            ov_raw = stored.get("overrides") or {}
        self._had_initial_overrides = bool(ov_raw)
        for k, p in ov_raw.items():
            if k in self._joints and isinstance(p, (list, tuple)) and len(p) == 3:
                self._joints[k] = Vector(tuple(map(float, p)))

        self._stored_raw, self._undo_stack, self._was_reset = stored, [], False
        self._active, self._hover, self._dragging = None, None, False
        self._mirror, self._show_fingers, self._hand_framed = bool(self.mirror_x), bool(self.show_fingers), False
        self._saved_view = None
        self._area_uid, self._region_uid = context.area.session_uid, context.region.session_uid
        space = getattr(context, "space_data", None)
        self._space = space if getattr(space, "type", "") == "VIEW_3D" else None
        self._orig_xray = bool(self._space.shading.show_xray) if self._space is not None else None
        self._xray = True
        if self._space is not None:
            self._space.shading.show_xray = True
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_joints_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(_draw_joints_hud, (self,), "WINDOW", "POST_PIXEL")
        _ACTIVE = self
        self._armed = False
        viewport_hud.set_status(context, self._status_text())
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _move_joint(self, name, new_pt):
        pt_arr = np.array([new_pt.x, new_pt.y, new_pt.z], dtype=np.float64)
        opp = mirror_joint_name(name)
        if self._mirror and opp is None:
            pt_arr = geom_mod.project_to_symmetry_plane(pt_arr, self._frame)
        self._joints[name] = Vector(tuple(map(float, pt_arr)))
        if self._mirror and opp is not None and opp in self._joints:
            self._joints[opp] = Vector(tuple(map(float, geom_mod.reflect_across_frame(pt_arr, self._frame))))

    def _frame_toggle(self, context, event):
        rv3d = getattr(context, "region_data", None)
        if rv3d is None:
            return
        if self._hand_framed and self._saved_view is not None:
            rv3d.view_location, rv3d.view_distance, rv3d.view_rotation = (
                self._saved_view[0].copy(), float(self._saved_view[1]), self._saved_view[2].copy(),
            )
            self._hand_framed = False
            return
        cands = [p for p in (self._joints.get("WRIST_L"), self._joints.get("WRIST_R")) if p is not None]
        if not cands:
            return
        self._saved_view = (rv3d.view_location.copy(), float(rv3d.view_distance), rv3d.view_rotation.copy())
        pick = cands[0]
        if len(cands) == 2 and context.region is not None:
            p0 = view3d_utils.location_3d_to_region_2d(context.region, rv3d, cands[0])
            p1 = view3d_utils.location_3d_to_region_2d(context.region, rv3d, cands[1])
            if p0 is not None and p1 is not None:
                d0 = (p0.x - event.mouse_region_x) ** 2 + (p0.y - event.mouse_region_y) ** 2
                d1 = (p1.x - event.mouse_region_x) ** 2 + (p1.y - event.mouse_region_y) ** 2
                pick = cands[0] if d0 <= d1 else cands[1]
        rv3d.view_location = pick.copy()
        rv3d.view_distance = max(0.28, 0.18 * float(self._bounds_hi[2] - self._bounds_lo[2]))
        self._show_fingers, self._hand_framed = True, True

    def _commit(self, context):
        tgt = self._target_ref.get()
        if tgt is None or tgt.type != "MESH":
            raise ValueError(rpt_("Target mesh is no longer available"))
        inv_mw = np.array(tgt.matrix_world.inverted(), dtype=np.float64)
        to_loc = lambda v: (np.array([v.x, v.y, v.z], dtype=np.float64) @ inv_mw[:3, :3].T + inv_mw[:3, 3]).tolist()
        overrides = {k: [round(float(c), 5) for c in self._joints[k]] for k in self._joints if _is_overridden(self, k)}
        stored = dict(self._stored_raw)
        stored["auto"] = {k: [round(float(c), 5) for c in v] for k, v in self._auto.items()}
        stored["auto_local"] = {k: [round(float(c), 6) for c in to_loc(v)] for k, v in self._auto.items()}
        stored["overrides"] = overrides
        stored["overrides_local"] = {k: [round(float(c), 6) for c in to_loc(self._joints[k])] for k in overrides}
        arm = find_body_armature(tgt)
        stored["dirty"] = bool(overrides and arm is None)
        tgt.data[RIG_TRANSFER_JOINTS_PROP] = json.dumps(stored)
        if arm is not None and (overrides or self._had_initial_overrides or self._was_reset):
            res = refit_mod.run_rig_transfer_refit_joints(
                tgt, armature_obj=arm, joint_overrides=overrides,
                symmetry_x=self._mirror, reproject_weights=bool(self.reproject_weights),
                view_layer=context.view_layer,
            )
            b_txt = plural_(int(res["moved_bones"]), "{count} bone", "{count} bones")
            j_txt = plural_(int(res["moved_joints"]), "{count} adjusted joint", "{count} adjusted joints")
            self.report({"INFO"}, rpt_("Refitted {bones_text} from {joints_text}", bones_text=b_txt, joints_text=j_txt))
        else:
            self.report({"INFO"}, plural_(len(overrides), "Saved {count} joint override", "Saved {count} joint overrides"))

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        try:
            return self._modal_step(context, event)
        except Exception:
            self._cleanup(context)
            raise

    def _modal_step(self, context, event):
        if self._target_ref.get() is None:
            self._cleanup(context)
            return {"CANCELLED"}
        if not self._dragging and (
            event.type in viewport_hud.NAV_EVENTS
            or event.type in input_policy.POINTER_KEYS
            or (event.type == "LEFTMOUSE" and event.alt)
        ):
            return {"PASS_THROUGH"}
        region, rv3d = context.region, context.region_data
        if event.type in input_policy.POINTER_EVENTS and not self._dragging:
            if not _region_matches(self, region) or not input_policy.over_region(event, context.area, region):
                return {"PASS_THROUGH"}
        if context.area:
            context.area.tag_redraw()

        if event.type == "MOUSEMOVE":
            self._armed = True
            if self._dragging and self._active is not None and region is not None and rv3d is not None:
                pt = view3d_utils.region_2d_to_location_3d(
                    region, rv3d, (event.mouse_region_x, event.mouse_region_y), self._joints[self._active],
                )
                if pt is not None:
                    self._move_joint(self._active, pt)
            else:
                hits = _pick_joints(self, region, rv3d, event.mouse_region_x, event.mouse_region_y)
                self._hover = hits[0] if hits else None
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE":
            self._armed = True
            if event.value == "PRESS":
                hits = _pick_joints(self, region, rv3d, event.mouse_region_x, event.mouse_region_y)
                if hits:
                    self._push_undo()
                    self._active = hits[(hits.index(self._active) + 1) % len(hits)] if (self._active in hits and len(hits) > 1) else hits[0]
                    self._dragging = True
                    return {"RUNNING_MODAL"}
                return {"PASS_THROUGH"}
            if event.value == "RELEASE" and self._dragging:
                self._dragging = False
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}

        if event.value != "PRESS":
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type in {"RET", "NUMPAD_ENTER"}:
            if not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            try:
                self._commit(context)
            except rig_edit.RigError as err:
                self.report({"ERROR"}, rig_edit.explain(err))
                return {"CANCELLED"}
            except ValueError as err:
                self.report({"ERROR"}, error_message(err))
                return {"CANCELLED"}
            return {"FINISHED"}
        if event.type == "BACK_SPACE" or (event.type == "Z" and (event.ctrl or event.oskey)):
            if self._undo_stack:
                self._joints = self._undo_stack.pop()
            return {"RUNNING_MODAL"}
        if event.type == "M":
            self._mirror = not self._mirror
        elif event.type == "G":
            self._show_fingers = not self._show_fingers
        elif event.type == "X":
            self._xray = not self._xray
            if self._space is not None:
                self._space.shading.show_xray = self._xray
        elif event.type == "F":
            self._frame_toggle(context, event)
        elif event.type == "R":
            self._push_undo()
            if event.shift:
                self._joints = {k: v.copy() for k, v in self._auto.items()}
                self._was_reset = True
            else:
                key = self._active or self._hover
                if key is not None and key in self._auto:
                    self._joints[key] = self._auto[key].copy()
                    opp = mirror_joint_name(key) if self._mirror else None
                    if opp is not None and opp in self._auto:
                        self._joints[opp] = self._auto[opp].copy()
                    self._was_reset = True
        else:
            return {"PASS_THROUGH"}
        viewport_hud.set_status(context, self._status_text())
        return {"RUNNING_MODAL"}


CLASSES = (ANGELO_OT_rig_transfer_joints_modal,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    _on_load_pre()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
