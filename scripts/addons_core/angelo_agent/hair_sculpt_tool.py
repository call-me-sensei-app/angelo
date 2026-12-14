# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Modal 3D viewport interactive hair curve & wall drawing tool.

Hotkeys: LMB drag curve | F / Shift+F bridge | E thicken | B braid | X mirror | M live |
K scissors | Y split end | C curl | W crown part | P panel | L lock | 1-4 profile | Backspace undo | Esc finish.
"""

import bpy

from . import (
    hair_pose_lock as pose_lock, hair_sculpt_core as core, hair_sculpt_draw as draw_mod,
    hair_sculpt_live as hlive, hair_sculpt_math as hmath, hair_sculpt_modal_helpers as mhelp,
    hair_sculpt_ops as ops, hair_sculpt_profiles as hprof, input_policy, scene_homes,
)
from .hair_sculpt_spec import PARTING_TAG, SCALP_REF_PROP, WALL_TAG
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Draw Stylized Hair Guides")
WHY = n_("Draw hair guide curves with live weld, panels, F bridge, E thicken and Pose Lock")

PROFILE_KEYS = {"ONE": "DIAMOND", "TWO": "CRESCENT", "THREE": "FLAT_RIBBON", "FOUR": "OVAL"}
PROFILE_LABELS = ops.PROFILE_LABELS
NAV_GESTURES = input_policy.FOCUS_GESTURES - {"RIGHTMOUSE"}
MIN_STROKE_STEP = 0.006

_ray = draw_mod.ray
_raycast_surface = draw_mod.raycast_surface
_project_to_depth_plane = draw_mod.project_to_depth_plane
_scene_guide_polylines = draw_mod.scene_guide_polylines
_find_scalp_in_scene = draw_mod.find_scalp_in_scene
_parse_headless_polylines = draw_mod.parse_headless_polylines
clear_draw_handlers = draw_mod.clear_draw_handlers
next_bridge_selection = hmath.next_bridge_selection


def _emulate_3_button(context):
    inputs = getattr(getattr(context, "preferences", None), "inputs", None)
    return bool(getattr(inputs, "use_mouse_emulate_3_button", False))


class ANGELO_OT_stylized_hair_draw(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_draw"
    bl_label = "Draw Stylized Hair Guides"
    bl_description = "Interactive 3D viewport stylized hair curve drawing, F curve-to-wall bridge and E wall thickening"
    bl_options = {"REGISTER", "UNDO"}

    weld_radius: bpy.props.FloatProperty(name="Weld Radius", default=0.015, min=0.0, max=0.25, unit="LENGTH")
    clearance_mm: bpy.props.FloatProperty(name="Scalp Clearance (mm)", default=2.5, min=0.0, max=25.0)
    snap_panel: bpy.props.BoolProperty(name="Snap to Drawing Panels", default=True)
    snap_scalp: bpy.props.BoolProperty(name="Attach to Scalp Surface", default=True)
    tool_mode: bpy.props.EnumProperty(
        name="Mode",
        items=(("DRAW", "Draw", ""), ("CURVE_BRUSH", "Curve Brush", ""), ("BRUSH", "Anchor Brush", ""),
               ("SCISSORS", "Scissors", ""), ("LOOP_GUIDE", "Loop Disc", "")),
        default="DRAW",
    )
    mirror_x: bpy.props.BoolProperty(name="Live Mirror X", default=False)
    live_sync: bpy.props.BoolProperty(name="Live Curve Sync", default=True)
    island_mask: bpy.props.BoolProperty(name="Auto-Mask Island", default=True)
    brush_radius_px: bpy.props.FloatProperty(name="Brush Radius (px)", default=48.0, min=16.0, max=220.0)
    profile: bpy.props.EnumProperty(name="Profile", items=ops.PROFILE_ITEMS, default="DIAMOND")
    thickness: bpy.props.FloatProperty(name="Wall Thickness", default=0.018, min=0.001, max=0.5, unit="LENGTH")
    samples_v: bpy.props.IntProperty(name="Length Samples", default=14, min=4, max=64)

    points_json: bpy.props.StringProperty(name="Guide Points JSON", default="")
    bridge_after: bpy.props.BoolProperty(name="Bridge Wall After Draw", default=False)
    thicken_after: bpy.props.BoolProperty(name="Thicken Wall After Bridge", default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        """Headless EXEC_DEFAULT path: draw curve(s) with weld + scalp attach, optional F bridge & E thicken."""
        return mhelp.execute_headless_draw(self, context)

    def _context_gone(self, context):
        if (context.area is None or context.area.type != "VIEW_3D"
                or context.region is None or context.region.session_uid != self._region_uid):
            return True
        if context.scene is None or context.scene.session_uid != self._scene_uid:
            return True
        return context.view_layer is None or context.view_layer.name != self._view_layer_name

    def _session_scalp(self, context):
        scene = context.scene
        scalp = _find_scalp_in_scene(scene, getattr(context, "active_object", None))
        if scalp is not None:
            return scalp
        uid = getattr(self, "_scalp_uid", 0)
        return next((o for o in scene.objects if o.type == "MESH" and int(o.session_uid) == uid), None) if uid else None

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D" or context.region is None:
            self.report({"ERROR"}, iface_("Draw stylized hair guides in a 3D Viewport"))
            return {"CANCELLED"}
        self._region_uid, self._scene_uid = context.region.session_uid, context.scene.session_uid
        self._view_layer_name = context.view_layer.name
        init_scalp = _find_scalp_in_scene(context.scene, getattr(context, "active_object", None))
        self._scalp_uid = int(init_scalp.session_uid) if init_scalp is not None else 0
        self._drawing, self._stroke, self._stroke_hit_panel, self._snap_point = False, [], False, None
        self._mouse_xy, self._prev_pt3d, self._scissors_start, self._scissors_end, self._loop_disc_z = (None, None), None, None, None, None
        self._last_wall, self._needs_refresh = "", False
        selected_curves = [o.name for o in ops._ordered_selected(context, "CURVE")]
        self._guide_names, self._unbridged_names, self._session_created_uids = list(selected_curves), list(selected_curves), []
        self._guide_cache, self._older_guide_cache, self._active_guide_cache, self._parting_cache = [], [], [], []
        wf = core.head_world_frame(init_scalp) if init_scalp is not None else {"center": (0.0, 0.0, 0.0), "radii": (0.11, 0.12, 0.12)}
        self._head_center_cache, self._head_radius_cache, self._mirror_cx = wf["center"], max(wf["radii"][0], wf["radii"][1]), float(wf["center"][0])
        self._depth_ref = tuple(context.scene.cursor.location)
        self._handle_3d, self._handle_hud = None, None
        self._refresh_cache(context)
        try:
            self._handle_3d = draw_mod.track_draw_handle(
                bpy.types.SpaceView3D.draw_handler_add(draw_mod.draw_3d, (self, context), "WINDOW", "POST_VIEW"))
            self._handle_hud = draw_mod.track_draw_handle(bpy.types.SpaceView3D.draw_handler_add(
                draw_mod.draw_hud, (self, context, PROFILE_LABELS), "WINDOW", "POST_PIXEL"))
            context.window_manager.modal_handler_add(self)
            self._status(context)
        except Exception:
            self._end(context)
            raise
        return {"RUNNING_MODAL"}

    def _refresh_cache(self, context):
        objs, lines = _scene_guide_polylines(context.scene, self._guide_names)
        live_names = {o.name for o in objs}
        self._guide_names = [o.name for o in objs]
        self._unbridged_names = [n for n in self._unbridged_names if n in live_names]
        active_set = set(self._unbridged_names)
        self._guide_cache = lines
        self._active_guide_cache = [ln for o, ln in zip(objs, lines) if o.name in active_set]
        self._older_guide_cache = [ln for o, ln in zip(objs, lines) if o.name not in active_set]
        self._parting_cache = [
            core.sample_curve_world(o, samples_v=14)
            for o in context.scene.objects if o.type == "CURVE" and o.get(PARTING_TAG)
        ]

    def _status(self, context):
        workspace = getattr(context, "workspace", None)
        if workspace is not None:
            workspace.status_text_set(iface_(
                "Mode {mode} (D draw · V curve brush · G brush · K scissors · U disc) | F bridge | E thicken | X mirror | M live | [ ] size | Esc done",
                mode=self.tool_mode,
            ))

    def _sample_pointer(self, context, event):
        origin, direction = _ray(context, event)
        hit = _raycast_surface(
            context, origin, direction,
            prefer_panels=self.snap_panel, clearance_m=float(self.clearance_mm) * 0.001)
        if hit is not None:
            pt, hit_panel = hit
            self._depth_ref = pt
            if hit_panel:
                self._stroke_hit_panel = True
        else:
            pt = _project_to_depth_plane(context, event, self._depth_ref)

        welded, snaps = hmath.weld_curve_points([pt], self._guide_cache, weld_radius=self.weld_radius)
        if snaps:
            self._snap_point = welded[0]
            return welded[0]
        self._snap_point = None
        return pt

    def _commit_stroke(self, context):
        if len(self._stroke) < 2:
            self._stroke, self._stroke_hit_panel = [], False
            return
        scene = context.scene
        scalp = self._session_scalp(context)
        depsgraph = context.evaluated_depsgraph_get() if scalp is not None else None
        use_scalp_bvh = scalp is not None and self.snap_scalp and not self._stroke_hit_panel
        bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if use_scalp_bvh else None
        ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if scalp is not None else None
        col = scene_homes.home(scene, getattr(scalp, "users_collection", ()) if scalp is not None else ())
        name = ops._unique_name(bpy.data.objects, "HairGuide")
        try:
            c_obj, _snaps = core.create_guide_curve(
                name, self._stroke, weld_curves=self._guide_cache, weld_radius=self.weld_radius,
                scalp_bvh=bvh, clearance_m=float(self.clearance_mm) * 0.001, ref_center=ref_c)
            col.objects.link(c_obj)
            self._guide_names.append(c_obj.name)
            self._unbridged_names.append(c_obj.name)
            self._session_created_uids.append(int(c_obj.session_uid))
            if self.mirror_x:
                cx = float(ref_c[0]) if ref_c is not None else 0.0
                m_pts = hprof.mirror_polyline_x(core.sample_curve_world(c_obj, samples_v=14), center_x=cx)
                mc, _ms = core.create_guide_curve(
                    ops._unique_name(bpy.data.objects, f"{c_obj.name[:54]}_Mirror"),
                    m_pts, weld_radius=0.0, scalp_bvh=bvh, clearance_m=float(self.clearance_mm) * 0.001, ref_center=ref_c)
                col.objects.link(mc)
                self._guide_names.append(mc.name)
            self._refresh_cache(context)
            bpy.ops.ed.undo_push(message="Draw Hair Guide")   # i18n: undo history entry, named in English
        except RefusalError as error:
            self.report({"WARNING"}, str(error))
        self._stroke, self._stroke_hit_panel = [], False

    def _undo_last_stroke(self, context):
        scene = context.scene
        obj = None
        while self._session_created_uids:
            uid = self._session_created_uids.pop()
            found = next((o for o in scene.objects if o.type == "CURVE" and int(o.session_uid) == uid), None)
            if found is not None:
                obj = found
                break
        if obj is None:
            return
        target_name = obj.name
        curve_data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if curve_data is not None and curve_data.users == 0 and curve_data.name in bpy.data.curves:
            bpy.data.curves.remove(curve_data)
        self._unbridged_names = [n for n in self._unbridged_names if n != target_name]
        self._guide_names = [n for n in self._guide_names if n != target_name]
        self._refresh_cache(context)
        bpy.ops.ed.undo_push(message="Remove Hair Guide")   # i18n: undo history entry, named in English
        self.report({"INFO"}, rpt_("Removed last guide curve"))

    def _bridge_wall(self, context, *, keep_last=False):
        scene = context.scene
        selected_names = [o.name for o in ops._ordered_selected(context, "CURVE")]
        try:
            batch_names, remaining = next_bridge_selection(self._unbridged_names, selected_names, keep_last=keep_last)
        except ValueError as error:
            self.report({"WARNING"}, str(error))
            return
        curves = [scene.objects[n] for n in batch_names if n in scene.objects and scene.objects[n].type == "CURVE"]
        if len(curves) < 2:
            self.report({"WARNING"}, rpt_("Draw 2 new guide curves to bridge another wall"))
            return
        scalp = self._session_scalp(context)
        depsgraph = context.evaluated_depsgraph_get() if scalp is not None else None
        bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if scalp is not None else None
        ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if scalp is not None else None
        col = scene_homes.home(scene, getattr(scalp, "users_collection", ()) if scalp is not None else ())
        try:
            sampled = [core.sample_curve_world(c, samples_v=self.samples_v) for c in curves]
            wall_obj, _info = core.build_wall_object(
                ops._unique_name(bpy.data.objects, "StylizedHairWall"),
                sampled, samples_v=self.samples_v, weld_radius=self.weld_radius,
                scalp_bvh=bvh, clearance_m=float(self.clearance_mm) * 0.001,
                extrude_thickness=0.0, profile=self.profile, ref_center=ref_c)
            if scalp is not None:
                wall_obj[SCALP_REF_PROP] = scalp.name
            col.objects.link(wall_obj)
            if self.live_sync:
                hlive.attach_live_recipe(
                    wall_obj, [c.name for c in curves], scalp_name=(scalp.name if scalp else ""),
                    mirror_x=bool(self.mirror_x), live=True,
                    params={"samples_v": int(self.samples_v), "weld_radius": float(self.weld_radius),
                            "clearance_m": float(self.clearance_mm) * 0.001, "extrude_thickness": 0.0,
                            "profile": self.profile},
                )
                if self.mirror_x:
                    hlive.rebuild_live_wall(wall_obj, scene=scene, force=True)
            self._last_wall = wall_obj.name
            self._unbridged_names = remaining
            ops._select_exclusive(context, wall_obj)
            self._refresh_cache(context)
            bpy.ops.ed.undo_push(message="Bridge Hair Wall")   # i18n: undo history entry, named in English
            self.report({"INFO"}, rpt_("Bridged hair wall {name}", name=wall_obj.name))
        except RefusalError as error:
            self.report({"WARNING"}, str(error))

    def _thicken_wall(self, context):
        mhelp.thicken_wall_modal(self, context)

    def _make_braid(self, context):
        mhelp.make_braid_modal(self, context)

    def _run_artist_hotkey(self, context, key):
        ops_by_key = {
            "K": (bpy.ops.angelo.stylized_hair_scissors, {}),
            "Y": (bpy.ops.angelo.stylized_hair_branch, {"mode": "SPLIT_END"}),
            "C": (bpy.ops.angelo.stylized_hair_extras, {"extra_kind": "CURL"}),
            "W": (bpy.ops.angelo.stylized_hair_crown, {"action": "CREATE_PARTING"}),
        }
        op_fn, kw = ops_by_key[key]
        try:
            op_fn("EXEC_DEFAULT", **kw)
        except RuntimeError as err:
            self.report({"WARNING"}, str(err))
        self._refresh_cache(context)

    def _handle_pose_lock(self, context, *, force_clear=False):
        lock_data = pose_lock.read_pose_lock(context.scene)
        if lock_data is not None:
            if force_clear:
                result = bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="UNLOCK")
                if result & {"FINISHED"}:
                    self.report({"INFO"}, rpt_("Cleared Hair Pose Lock"))
            else:
                self.report({"INFO"}, rpt_(
                    "Pose Lock active on {armature} — use Bake to Rest on the card, or Shift+L to clear lock",
                    armature=lock_data["armature"]))
            return
        result = bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", action="LOCK")
        if not (result & {"FINISHED"}):
            self.report({"WARNING"}, rpt_("Select a character mesh and its armature to lock pose"))

    def modal(self, context, event):
        if self._context_gone(context):
            try:
                self._drawing, self._stroke, self._snap_point, self._stroke_hit_panel = False, [], None, False
            finally:
                self._end(context)
            return {"CANCELLED", "PASS_THROUGH"}
        if self._needs_refresh:
            self._needs_refresh = False
            self._refresh_cache(context)
            self._status(context)
        if self._drawing and (event.type == "WINDOW_DEACTIVATE" or (event.type == "LEFTMOUSE" and event.value == "RELEASE")):
            self._drawing = False
            if self.tool_mode == "DRAW":
                self._commit_stroke(context)
            elif self.tool_mode == "CURVE_BRUSH" and len(self._stroke) >= 2:
                mhelp.apply_viewport_curve_brush(context, self._stroke, island_mask=self.island_mask, scalp=self._session_scalp(context))
                bpy.ops.ed.undo_push(message="Hair Curve Brush")   # i18n: undo history entry, named in English
                self._stroke = []
            elif self.tool_mode == "SCISSORS" and self._scissors_start and self._scissors_end:
                if mhelp.cut_curves_by_screen_line(context, self._scissors_start, self._scissors_end):
                    bpy.ops.ed.undo_push(message="Hair Scissors Cut")   # i18n: undo history entry, named in English
                self._scissors_start = self._scissors_end = None
                self._refresh_cache(context)
            elif self.tool_mode == "BRUSH":
                bpy.ops.ed.undo_push(message="Hair Anchor Brush")   # i18n: undo history entry, named in English
                self._prev_pt3d = None
            context.area.tag_redraw()
            if event.type == "WINDOW_DEACTIVATE" or not input_policy.over_region(event, context.area, context.region):
                return {"PASS_THROUGH"}
            return {"RUNNING_MODAL"}
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if not input_policy.over_region(event, context.area, context.region):
            if self._snap_point is not None:
                self._snap_point = None
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        context.area.tag_redraw()
        if (event.type in input_policy.POINTER_KEYS or event.type in NAV_GESTURES
                or event.type.startswith("NDOF_")
                or (event.type == "LEFTMOUSE" and event.alt and _emulate_3_button(context))
                or (event.type == "Z" and not self._drawing and not (event.ctrl or event.oskey))):
            return {"PASS_THROUGH"}
        if event.type == "Z" and (event.ctrl or event.oskey) and not self._drawing:
            self._needs_refresh = True
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            if self._drawing:
                self._drawing, self._stroke, self._snap_point, self._stroke_hit_panel = False, [], None, False
                return {"RUNNING_MODAL"}
            self._end(context)
            return {"CANCELLED"}
        if event.value == "PRESS" and not self._drawing:
            if event.type in PROFILE_KEYS:
                self.profile = PROFILE_KEYS[event.type]; self._status(context); return {"RUNNING_MODAL"}
            if event.type in {"D", "V", "G", "K", "U"}:
                self.tool_mode = {"D": "DRAW", "V": "CURVE_BRUSH", "G": "BRUSH", "K": "SCISSORS", "U": "LOOP_GUIDE"}[event.type]
                self._status(context); return {"RUNNING_MODAL"}
            if event.type in {"LEFT_BRACKET", "RIGHT_BRACKET"}:
                step = -8.0 if event.type == "LEFT_BRACKET" else 8.0
                self.brush_radius_px = max(16.0, min(220.0, self.brush_radius_px + step)); return {"RUNNING_MODAL"}
            if event.type in {"P", "X", "M", "I"}:
                attr = {"P": "snap_panel", "X": "mirror_x", "M": "live_sync", "I": "island_mask"}[event.type]
                setattr(self, attr, not getattr(self, attr)); self._status(context); return {"RUNNING_MODAL"}
            if event.type == "L":
                self._handle_pose_lock(context, force_clear=bool(event.shift)); self._status(context); return {"RUNNING_MODAL"}
            if event.type == "F":
                self._bridge_wall(context, keep_last=bool(event.shift)); return {"RUNNING_MODAL"}
            if event.type == "E":
                self._thicken_wall(context); return {"RUNNING_MODAL"}
            if event.type == "B":
                self._make_braid(context); return {"RUNNING_MODAL"}
            if event.type in {"Y", "C", "W"}:
                self._run_artist_hotkey(context, event.type); return {"RUNNING_MODAL"}
            if event.type == "BACK_SPACE":
                self._undo_last_stroke(context); return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            self._mouse_xy = (float(event.mouse_region_x), float(event.mouse_region_y))
            if self.tool_mode == "SCISSORS":
                self._drawing, self._scissors_start, self._scissors_end = True, self._mouse_xy, self._mouse_xy
                return {"RUNNING_MODAL"}
            pt = self._sample_pointer(context, event)
            if self.tool_mode == "LOOP_GUIDE":
                mhelp.apply_loop_guide_z(context.scene, pt[2])
                bpy.ops.ed.undo_push(message="Add Hair Loop Guide")   # i18n: undo history entry, named in English
                return {"RUNNING_MODAL"}
            self._stroke_hit_panel, self._prev_pt3d = False, pt
            self._drawing, self._stroke = True, [pt]
            return {"RUNNING_MODAL"}
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self._mouse_xy = (float(event.mouse_region_x), float(event.mouse_region_y))
            if self.tool_mode == "SCISSORS":
                if self._drawing:
                    self._scissors_end = self._mouse_xy
                return {"RUNNING_MODAL"}
            pt = self._sample_pointer(context, event)
            self._loop_disc_z = pt[2] if self.tool_mode == "LOOP_GUIDE" else None
            if self._drawing:
                if self.tool_mode == "BRUSH" and self._prev_pt3d is not None:
                    delta = tuple(pt[a] - self._prev_pt3d[a] for a in range(3))
                    bmode = "SMOOTH" if event.shift else ("SHRINK" if event.alt else ("INFLATE" if event.ctrl else "MOVE"))
                    mhelp.apply_viewport_brush_step(
                        context, pt, delta, radius_m=max(0.015, self.brush_radius_px * 0.001),
                        mode=bmode, island_mask=self.island_mask, scalp=self._session_scalp(context),
                    )
                    self._prev_pt3d = pt
                    self._refresh_cache(context)
                elif not self._stroke or hmath.v_dist(self._stroke[-1], pt) >= MIN_STROKE_STEP:
                    self._stroke.append(pt)
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        self._drawing, self._stroke = False, []
        self._end(context)

    def _end(self, context):
        for attr in ("_handle_3d", "_handle_hud"):
            handle = getattr(self, attr, None)
            if handle is not None:
                setattr(self, attr, None)
                draw_mod.remove_draw_handle(handle)
        workspace = getattr(context, "workspace", None)
        if workspace is not None:
            workspace.status_text_set(None)
        area = getattr(context, "area", None)
        if area is not None:
            area.tag_redraw()


def start(window, area, *, profile="DIAMOND", tool_mode="DRAW"):
    """Launch ``angelo.stylized_hair_draw`` on a 0.0s timer once the card's click finishes."""
    from . import live_windows
    window_uid, area_uid = window.session_uid, area.session_uid
    scene_uid = window.scene.session_uid if window.scene is not None else 0
    view_layer_name = window.view_layer.name if window.view_layer is not None else ""

    def run(target):
        if (target is None or target.scene is None or target.scene.session_uid != scene_uid
                or target.view_layer is None or target.view_layer.name != view_layer_name):
            return None
        found = next((a for a in live_windows.areas(target) if a.session_uid == area_uid
                      and a.type == "VIEW_3D"), None)
        region = next((r for r in found.regions if r.type == "WINDOW"), None) if found is not None else None
        if region is None:
            return None
        with bpy.context.temp_override(window=target, area=found, region=region):
            if getattr(bpy.context, "mode", "OBJECT") == "POSE":
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.angelo.stylized_hair_draw("INVOKE_DEFAULT", profile=profile, tool_mode=tool_mode)
        return None
    bpy.app.timers.register(
        live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_uid), run),
        first_interval=0.0)


CLASSES = (ANGELO_OT_stylized_hair_draw,)
