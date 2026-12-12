# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Editable 3D Motion Trails, 3D Mesh Ghosting GPU overlay, and auto-generated 2D Rig Picker."""

import json
import math

try:
    import bpy
    import gpu
    from bpy_extras import view3d_utils
    from gpu_extras.batch import batch_for_shader
    from mathutils import Vector
except ImportError:
    bpy = gpu = view3d_utils = batch_for_shader = Vector = None

from . import canvas_rtl, input_policy, ui_tokens as tk, viewport_hud
from .action_object import _fcurves
from .animator_pack_spec import RIG_PICKER_PROP, filter_bones_by_mask, project_rig_picker_layout, serialize_picker_layout
from .ui_text import iface_, n_, rpt_

HUD_TRAIL_TITLE = n_("Edit 3D Motion Trail — {target} | Knots: {count} | Active Frame: {frame}")
HUD_TRAIL_HINT = n_("LMB Drag: Move Keyframe Knot | MMB/Wheel/Trackpad: Orbit/Zoom | Enter/Space: Commit | Esc/RMB: Restore")

_OVERLAY = {"handler": None, "ghost_lines_past": [], "ghost_lines_future": [], "trail_lines": [], "trail_knots": []}


def _on_load_pre(*_args):
    clear_ghost_overlay()


_on_load_pre._bpy_persistent = True


def _draw_overlay_3d():
    if gpu is None or batch_for_shader is None:
        return
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get(), gpu.state.point_size_get())
    try:
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        with tk.themed():
            gpu.state.depth_test_set("LESS_EQUAL")
            for pts, color, width in (
                (_OVERLAY["ghost_lines_past"], tk.alpha(tk.TEAL, 0.45), 1.2),
                (_OVERLAY["ghost_lines_future"], tk.alpha(tk.AMBER, 0.45), 1.2),
            ):
                if pts:
                    gpu.state.line_width_set(width)
                    shader.bind()
                    shader.uniform_float("color", color)
                    batch_for_shader(shader, "LINES", {"pos": pts}).draw(shader)
            gpu.state.depth_test_set("NONE")
            if _OVERLAY["trail_lines"]:
                gpu.state.line_width_set(2.2)
                shader.bind()
                shader.uniform_float("color", tk.alpha(tk.FOCUS, 0.94))
                batch_for_shader(shader, "LINES", {"pos": _OVERLAY["trail_lines"]}).draw(shader)
            if _OVERLAY["trail_knots"]:
                gpu.state.point_size_set(8.5)
                shader.bind()
                shader.uniform_float("color", tk.CORAL)
                batch_for_shader(shader, "POINTS", {"pos": _OVERLAY["trail_knots"]}).draw(shader)
    finally:
        gpu.state.blend_set(prev[0])
        gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2])
        gpu.state.point_size_set(prev[3])


def overlay_active():
    return _OVERLAY["handler"] is not None


def clear_ghost_overlay():
    """Remove 3D ghosting & motion-trail GPU overlay cleanly."""
    if _OVERLAY["handler"] is not None and bpy is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_OVERLAY["handler"], "WINDOW")
        except Exception:
            pass
    _OVERLAY.update(handler=None, ghost_lines_past=[], ghost_lines_future=[], trail_lines=[], trail_knots=[])
    viewport_hud.tag_3d_redraw()


def install_ghost_overlay(past_lines=None, future_lines=None, trail_lines=None, trail_knots=None):
    """Install or update the 3D POST_VIEW overlay, preserving any channel passed as ``None``."""
    if bpy is None:
        return False
    for key, val in (("ghost_lines_past", past_lines), ("ghost_lines_future", future_lines), ("trail_lines", trail_lines), ("trail_knots", trail_knots)):
        if val is not None:
            _OVERLAY[key] = list(val)
    if _OVERLAY["handler"] is None:
        _OVERLAY["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_overlay_3d, (), "WINDOW", "POST_VIEW")
    viewport_hud.tag_3d_redraw()
    return True


def sample_bone_motion_trail(scene, target_obj, bone_name="", frame_start=1, frame_end=24, view_layer=None):
    """Sample world-space 3D motion trail positions and detect keyed knot frames."""
    if target_obj is None:
        raise ValueError("Motion trail requires a target object")
    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    is_bone = target_obj.type == "ARMATURE" and bool(bone_name) and bone_name in target_obj.pose.bones

    key_frames = set()
    ad = target_obj.animation_data
    if ad is not None and ad.action is not None:
        prefix = f'pose.bones["{bone_name}"].' if is_bone else "location"  # i18n: Blender RNA F-Curve data_path prefix
        for fc in _fcurves(ad.action):
            dp = fc.data_path or ""
            if (is_bone and dp.startswith(prefix)) or (not is_bone and dp == "location"):
                for kp in fc.keyframe_points:
                    kf = int(round(kp.co.x))
                    if int(frame_start) <= kf <= int(frame_end):
                        key_frames.add(kf)

    samples = []
    try:
        for f in range(int(frame_start), int(frame_end) + 1):
            scene.frame_set(f)
            vl.update()
            if is_bone:
                pbone = target_obj.pose.bones[bone_name]
                pos = (target_obj.matrix_world @ pbone.matrix).translation
            else:
                pos = target_obj.matrix_world.translation
            samples.append((f, (float(pos.x), float(pos.y), float(pos.z))))
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    lines = []
    for idx in range(len(samples) - 1):
        lines.append(samples[idx][1])
        lines.append(samples[idx + 1][1])
    knots = [pos for f, pos in samples if f in key_frames]
    return {
        "target": target_obj.name,
        "bone_name": bone_name if is_bone else "",
        "samples": samples,
        "knot_frames": sorted(key_frames),
        "trail_lines": lines,
        "trail_knots": knots,
    }


def nudge_motion_trail_keyframe(scene, target_obj, frame, delta_world_xyz, bone_name="", view_layer=None):
    """Directly edit a 3D motion-trail knot at ``frame`` by ``delta_world_xyz`` and re-key it (rotates parent for connected FK)."""
    vl = view_layer or scene.view_layers[0]
    orig_frame = int(scene.frame_current)
    delta = Vector((float(delta_world_xyz[0]), float(delta_world_xyz[1]), float(delta_world_xyz[2])))
    rotated_parent = ""
    try:
        scene.frame_set(int(frame))
        vl.update()
        if target_obj.type == "ARMATURE" and bone_name and bone_name in target_obj.pose.bones:
            pbone = target_obj.pose.bones[bone_name]
            if pbone.bone.use_connect:
                parent = pbone.parent
                if parent is None:
                    raise ValueError(f"Connected bone {bone_name!r} has no parent bone to rotate")
                p_head_w = target_obj.matrix_world @ parent.head
                cur_w = target_obj.matrix_world @ pbone.head
                v0, v1 = cur_w - p_head_w, (cur_w + delta) - p_head_w
                if v0.length > 1e-6 and v1.length > 1e-6:
                    dq_w = v0.normalized().rotation_difference(v1.normalized())
                    rot_w = (target_obj.matrix_world @ parent.matrix).to_3x3()
                    q_loc = (rot_w.inverted_safe() @ dq_w.to_matrix() @ rot_w).to_quaternion()
                    from . import puppet_pose_helpers as _ph
                    _ph._write_local_quat(parent, _ph._read_local_quat(parent) @ q_loc)
                    vl.update()
                    rprop = "rotation_quaternion" if parent.rotation_mode == "QUATERNION" else ("rotation_axis_angle" if parent.rotation_mode == "AXIS_ANGLE" else "rotation_euler")
                    parent.keyframe_insert(data_path=rprop, frame=int(frame))
                    rotated_parent = parent.name
                new_world = (target_obj.matrix_world @ pbone.matrix).translation.copy()
            else:
                world_mat = (target_obj.matrix_world @ pbone.matrix).copy()
                want_world = world_mat.copy()
                want_world.translation += delta
                pbone.matrix_basis = pbone.matrix_basis.copy() @ world_mat.inverted() @ want_world
                vl.update()
                pbone.keyframe_insert(data_path="location", frame=int(frame))
                new_world = (target_obj.matrix_world @ pbone.matrix).translation.copy()
        else:
            target_obj.location = target_obj.location + delta
            vl.update()
            target_obj.keyframe_insert(data_path="location", frame=int(frame))
            new_world = target_obj.matrix_world.translation.copy()
    finally:
        scene.frame_set(orig_frame)
        vl.update()
    out = {"frame": int(frame), "new_world_pos": [round(float(new_world.x), 5), round(float(new_world.y), 5), round(float(new_world.z), 5)]}
    if rotated_parent:
        out["rotated_parent"] = rotated_parent
    return out


def _select_ghost_edges(eval_mesh, ghost_mode):
    if ghost_mode == "WIREFRAME":
        return list(eval_mesh.edges)
    adj = {}
    for poly in eval_mesh.polygons:
        nrm = poly.normal.copy()
        for ek in poly.edge_keys:
            adj.setdefault(ek, []).append(nrm)
    sil = []
    for e in eval_mesh.edges:
        ek = (e.vertices[0], e.vertices[1]) if e.vertices[0] < e.vertices[1] else (e.vertices[1], e.vertices[0])
        ns = adj.get(ek, ())
        if len(ns) == 1:
            sil.append(e)
        elif len(ns) >= 2:
            n0, n1 = ns[0], ns[1]
            if n0.dot(n1) < 0.88 or (n0.y <= 0.0) != (n1.y <= 0.0) or (n0.x <= 0.0) != (n1.x <= 0.0):
                sil.append(e)
    if ghost_mode == "SILHOUETTE":
        return sil if sil else list(eval_mesh.edges)
    return list(eval_mesh.edges)


def capture_mesh_ghosts(scene, mesh_obj, frames=None, max_edges_per_frame=4000, view_layer=None, ghost_mode="WIREFRAME"):
    """Capture evaluated world-space onion-skin edge segments of ``mesh_obj`` across frames."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("3D mesh ghosting requires a MESH object")
    vl = view_layer or scene.view_layers[0]
    cur_frame = int(scene.frame_current)
    frame_list = list(frames) if frames else [cur_frame - 6, cur_frame - 3, cur_frame + 3, cur_frame + 6]
    past_lines, future_lines, counts = [], [], {}

    try:
        for f in frame_list:
            scene.frame_set(int(f))
            vl.update()
            depsgraph = getattr(vl, "depsgraph", None) or bpy.context.evaluated_depsgraph_get()
            eval_obj = mesh_obj.evaluated_get(depsgraph)
            eval_mesh = eval_obj.to_mesh()
            try:
                mw = eval_obj.matrix_world
                verts = [mw @ v.co for v in eval_mesh.vertices]
                edges = _select_ghost_edges(eval_mesh, str(ghost_mode or "WIREFRAME").upper())
                step = max(1, len(edges) // max(1, int(max_edges_per_frame)))
                bucket = past_lines if int(f) <= cur_frame else future_lines
                n_edges = 0
                for idx in range(0, len(edges), step):
                    e = edges[idx]
                    v0, v1 = verts[e.vertices[0]], verts[e.vertices[1]]
                    bucket.append((float(v0.x), float(v0.y), float(v0.z)))
                    bucket.append((float(v1.x), float(v1.y), float(v1.z)))
                    n_edges += 1
                counts[int(f)] = n_edges
            finally:
                eval_obj.to_mesh_clear()
    finally:
        scene.frame_set(cur_frame)
        vl.update()

    return {
        "mesh": mesh_obj.name, "frames": [int(f) for f in frame_list],
        "ghost_mode": str(ghost_mode or "WIREFRAME").upper(),
        "edge_counts": counts, "past_lines": past_lines, "future_lines": future_lines,
    }


def build_rig_picker_data(armature, include_deform_only=False, mask_preset="ALL"):
    """Build and store normalized 2D front-body Rig Picker button layout on ``armature.data``."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Rig Picker requires an ARMATURE object")
    bones = [b for b in armature.data.bones if (not include_deform_only or b.use_deform)]
    admitted = set(filter_bones_by_mask([b.name for b in bones], preset=mask_preset))
    rest_heads = [(b.name, (float(b.head_local.x), float(b.head_local.y), float(b.head_local.z))) for b in bones if b.name in admitted]
    buttons = project_rig_picker_layout(rest_heads)
    armature.data[RIG_PICKER_PROP] = serialize_picker_layout(buttons)
    return {"armature": armature.name, "button_count": len(buttons), "buttons": buttons}


def read_rig_picker_data(armature):
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        return []
    raw = armature.data.get(RIG_PICKER_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return list(data.get("buttons") or ())
    except (ValueError, TypeError):
        return []


def select_picker_bone(armature, bone_name):
    """Select and activate ``bone_name`` on ``armature`` from the 2D Rig Picker."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        return False
    bone = armature.data.bones.get(bone_name)
    if bone is None:
        return False
    if armature.pose is not None:
        for pb in armature.pose.bones:
            if hasattr(pb, "select"):
                pb.select = (pb.name == bone_name)
    for b in armature.data.bones:
        if hasattr(b, "select"):
            b.select = (b.name == bone_name)
    armature.data.bones.active = bone
    return True


def _draw_trail_edit_hud(op, context=None):
    region = getattr(context, "region", None) if context is not None else None
    if region is None and bpy is not None:
        region = getattr(bpy.context, "region", None)
    if region is None:
        return
    label = f"{op._target.name}:{op._bone_name}" if op._bone_name else (op._target.name if op._target else "—")
    frame_txt = str(op._active_frame) if op._active_frame is not None else "—"
    title = iface_(HUD_TRAIL_TITLE, target=label, count=len(op._knot_frames), frame=frame_txt)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(HUD_TRAIL_HINT)))
    finally:
        canvas_rtl.end()


if bpy is not None:
    class ANGELO_OT_anim_motion_trail_edit(bpy.types.Operator):
        bl_idname = "angelo.anim_motion_trail_edit"
        bl_label = "Edit 3D Motion Trail Knots"
        bl_description = "Interactively pick and drag 3D motion trail keyframe knots in the viewport"
        bl_options = {"REGISTER", "UNDO"}

        target_name: bpy.props.StringProperty(name="Target", default="", options={"SKIP_SAVE"})
        bone_name: bpy.props.StringProperty(name="Bone", default="")
        frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
        frame_end: bpy.props.IntProperty(name="End Frame", default=60)

        _draw_2d = _target = _orig_knots = _cur_knots = _active_frame = None
        _bone_name = ""
        _fs, _fe = 1, 60
        _knot_frames = ()
        _dragging = _committed = False

        def _cleanup_hud(self, context):
            if self._draw_2d is not None:
                bpy.types.SpaceView3D.draw_handler_remove(self._draw_2d, "WINDOW")
                self._draw_2d = None
            viewport_hud.clear_status(context)
            viewport_hud.tag_3d_redraw(context)

        def _restore_knots(self, context):
            if self._committed or not self._orig_knots or self._target is None:
                return
            for f, orig in self._orig_knots.items():
                cur = (self._cur_knots or {}).get(f, orig)
                diff = orig - cur
                if diff.length > 1e-6:
                    try:
                        nudge_motion_trail_keyframe(
                            context.scene, self._target, f, (diff.x, diff.y, diff.z),
                            bone_name=self._bone_name, view_layer=context.view_layer,
                        )
                    except ValueError:
                        pass
            self._refresh_trail(context)

        def _refresh_trail(self, context):
            res = sample_bone_motion_trail(
                context.scene, self._target, bone_name=self._bone_name,
                frame_start=self._fs, frame_end=self._fe, view_layer=context.view_layer,
            )
            install_ghost_overlay(trail_lines=res["trail_lines"], trail_knots=res["trail_knots"])
            return res

        def invoke(self, context, _event):
            from . import agent_tool_scope
            if agent_tool_scope.agent_acting():
                return {"CANCELLED"}
            if context.area is None or context.area.type != "VIEW_3D":
                self.report({"ERROR"}, rpt_("Run Edit 3D Motion Trail Knots from a 3D Viewport"))
                return {"CANCELLED"}
            tgt = context.scene.objects.get(self.target_name) if self.target_name else context.active_object
            if tgt is None:
                self.report({"ERROR"}, rpt_("Select an animated armature or object first"))
                return {"CANCELLED"}
            for blk in (tgt, getattr(tgt, "data", None)):
                if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                    self.report({"ERROR"}, rpt_("Cannot edit motion trail on a linked or overridden object"))
                    return {"CANCELLED"}
            bname = self.bone_name.strip()
            if tgt.type == "ARMATURE" and not bname and tgt.data.bones.active is not None:
                bname = tgt.data.bones.active.name
            fs, fe = min(int(self.frame_start), int(self.frame_end)), max(int(self.frame_start), int(self.frame_end))
            self._target, self._bone_name, self._fs, self._fe = tgt, bname, fs, fe
            res = self._refresh_trail(context)
            if not res["knot_frames"]:
                self.report({"ERROR"}, rpt_("No keyframes found in frame range for motion trail editing"))
                return {"CANCELLED"}
            kset = set(res["knot_frames"])
            self._knot_frames = tuple(res["knot_frames"])
            self._orig_knots = {f: Vector(pos) for f, pos in res["samples"] if f in kset}
            self._cur_knots = {f: v.copy() for f, v in self._orig_knots.items()}
            self._active_frame, self._dragging, self._committed, self._armed = self._knot_frames[0], False, False, False
            self._draw_2d = bpy.types.SpaceView3D.draw_handler_add(_draw_trail_edit_hud, (self, context), "WINDOW", "POST_PIXEL")
            viewport_hud.set_status(context, iface_(HUD_TRAIL_HINT))
            context.window_manager.modal_handler_add(self)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        def _pick_knot(self, context, mouse_xy):
            mx, my = float(mouse_xy[0]), float(mouse_xy[1])
            best_f, best_d = None, 48.0
            for f, pos in self._cur_knots.items():
                p2d = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, pos)
                if p2d is not None:
                    d = math.hypot(p2d.x - mx, p2d.y - my)
                    if d < best_d:
                        best_f, best_d = f, d
            return best_f

        def modal(self, context, event):
            if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
                return {"PASS_THROUGH"}
            if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
                self._restore_knots(context)
                self._cleanup_hud(context)
                return {"CANCELLED"}
            if event.type in {"LEFTMOUSE", "MOUSEMOVE"}:
                self._armed = True
            if event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS":
                if not getattr(self, "_armed", False):
                    return {"RUNNING_MODAL"}
                self._committed = True
                self._cleanup_hud(context)
                return {"FINISHED"}
            if event.type == "LEFTMOUSE":
                if event.value == "PRESS" and context.region_data is not None:
                    picked = self._pick_knot(context, (event.mouse_region_x, event.mouse_region_y))
                    if picked is not None:
                        self._active_frame, self._dragging = picked, True
                elif event.value == "RELEASE":
                    self._dragging = False
            elif event.type == "MOUSEMOVE" and self._dragging and self._active_frame is not None and context.region_data is not None:
                cur = self._cur_knots[self._active_frame]
                dst = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, (event.mouse_region_x, event.mouse_region_y), cur)
                delta = dst - cur
                if delta.length > 1e-5:
                    try:
                        out = nudge_motion_trail_keyframe(
                            context.scene, self._target, self._active_frame, (delta.x, delta.y, delta.z),
                            bone_name=self._bone_name, view_layer=context.view_layer,
                        )
                        self._cur_knots[self._active_frame] = Vector(out["new_world_pos"])
                        self._refresh_trail(context)
                    except ValueError as err:
                        self.report({"WARNING"}, str(err))
            if context.area is not None:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        def cancel(self, context):
            self._restore_knots(context)
            self._cleanup_hud(context)

    CLASSES = (ANGELO_OT_anim_motion_trail_edit,)
else:
    CLASSES = ()


def register():
    if bpy is not None:
        from . import app_hooks
        app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)
        for cls in CLASSES:
            bpy.utils.register_class(cls)


def unregister():
    clear_ghost_overlay()
    if bpy is not None:
        for cls in reversed(CLASSES):
            bpy.utils.unregister_class(cls)
        from . import app_hooks
        app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
