# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Modal Split-Pane 2D Pattern CAD Editor & Live 2D<->3D GPU Drape Workspace (``angelo.garment_pattern_editor``)."""

import json
import time

import bpy

from . import input_policy, live_windows
from .cloth_fabric_kes import read_panel_fabrics
from .garment_pattern_editor import PatternEditorState, editor_layout
from .garment_pattern_editor_draw import draw_pattern_editor_overlay
from .garment_pattern_editor_input import handle_key_press, route_pointer_event
from .garment_pattern_editor_sim import (
    body_silhouette_mm,
    build_live_session,
    detect_body_and_garment,
    end_live_grab,
    step_live_session,
    sync_fabric_live,
)
from .garment_pattern_graph_mesh import (
    PATTERN_GRAPH_PROP,
    _body_frame_for,
    build_garment_mesh_from_graph,
    manage_pattern_snapshots,
)
from .garment_pattern_graph_ops import read_garment_graph
from .garment_pattern_sim import simulate_pattern_graph_garment
from .garment_pattern_templates import PATTERN_TEMPLATES
from .ui_text import is_rtl

_ACTIVE_HANDLES = set()
_LAST_EDITOR_RESULT = {}


def last_editor_result():
    return dict(_LAST_EDITOR_RESULT)


def clear_pattern_editor_handlers():
    for h in list(_ACTIVE_HANDLES):
        _ACTIVE_HANDLES.discard(h)
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
        except (ValueError, ReferenceError, RuntimeError):
            pass


class ANGELO_OT_garment_pattern_editor(bpy.types.Operator):
    """Interactive Split-Pane 2D Pattern CAD Editor with Live 2D<->3D GPU Drape"""

    bl_idname = "angelo.garment_pattern_editor"
    bl_label = "2D Pattern CAD Editor"
    bl_description = "Interactive 2D garment pattern drafting, color-coded seam stitching, per-panel KES fabric physics, and live 3D GPU drape"
    bl_options = {"REGISTER", "UNDO"}

    body_name: bpy.props.StringProperty(name="Body", default="")
    garment_name: bpy.props.StringProperty(name="Garment", default="")
    template: bpy.props.StringProperty(name="Template", default="PULLOVER_HOODIE")
    simulate_frames: bpy.props.IntProperty(name="Simulate Frames (Headless)", default=0, min=0, max=60)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def _objects(self, context):
        sc = context.scene
        return (sc.objects.get(self._body_name) if self._body_name else None,
                sc.objects.get(self._garment_name) if self._garment_name else None)

    def _close_sim(self):
        if getattr(self, "_state", None) is not None:
            end_live_grab(getattr(self, "_sess", None), self._state)
        if getattr(self, "_sess", None) is not None:
            self._sess.close()
            self._sess = self._sim_ctx = None

    def _ray_hit_3d_garment(self, context, event, depth_ref=None):
        from bpy_extras import view3d_utils
        from mathutils import Vector

        region, rv3d = getattr(context, "region", None), getattr(context, "region_data", None)
        if region is None or rv3d is None:
            return None
        coord = (event.mouse_region_x, event.mouse_region_y)
        if depth_ref is not None:
            pt = view3d_utils.region_2d_to_location_3d(region, rv3d, coord, Vector(depth_ref))
            return (float(pt.x), float(pt.y), float(pt.z))
        _body, garment = self._objects(context)
        if garment is None or garment.type != "MESH" or garment.data is None:
            return None
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        mw, mw_inv = garment.matrix_world, garment.matrix_world.inverted()
        hit, loc_l, _nrm_l, _f = garment.ray_cast(mw_inv @ origin, (mw_inv.to_3x3() @ direction).normalized())
        if not hit:
            return None
        w = mw @ Vector(loc_l)
        return (float(w.x), float(w.y), float(w.z))

    def _rebuild_garment(self, context):
        body, garment = self._objects(context)
        self._close_sim()
        st = self._state
        for p in st.panels():
            fab = st.panel_fabrics.get(str(p["id"]))
            if fab:
                p["fabric_preset"], p["behavior"] = fab["fabric_preset"], fab["behavior"]
        obj, rec = build_garment_mesh_from_graph(
            st.graph, context.scene, body_obj=body,
            collection=context.scene.collection, existing_obj=garment,
        )
        self._garment_name = obj.name
        st.dirty_mesh = st.dirty_fabric = st.dirty_layout = False
        st.sim_stats["verts"] = int(rec.get("vert_count", len(obj.data.vertices)))
        st.sim_stats["stitches"] = int(rec.get("stitch_pair_count", 0))
        if context.view_layer is not None:
            context.view_layer.objects.active = obj
            context.view_layer.update()
        return obj

    def _sync_fabric(self, context):
        _body, garment = self._objects(context)
        sync_fabric_live(self._sess, self._sim_ctx, garment, self._state)

    def _step_live_sim(self, context):
        body, garment = self._objects(context)
        if garment is None or garment.data is None:
            return
        st = self._state
        if st.dirty_mesh:
            garment = self._rebuild_garment(context)
        if self._sess is None:
            self._sess, self._sim_ctx = build_live_session(garment, body, st.thicken_collision_only, context.view_layer)
        if st.dirty_fabric:
            self._sync_fabric(context)
        if self._sess is not None:
            step_live_session(self._sess, self._sim_ctx, garment, context.scene, st)

    def execute(self, context):
        body, garment = detect_body_and_garment(context, self.body_name, self.garment_name)
        self._body_name = body.name if body is not None else ""
        self._garment_name = garment.name if garment is not None else ""
        graph = read_garment_graph(garment, allow_fallback=False) if garment is not None else None
        fabrics = read_panel_fabrics(garment.data) if (garment is not None and garment.data) else {}
        t_u = self.template.strip().upper()
        if t_u not in PATTERN_TEMPLATES:
            t_u = "PULLOVER_HOODIE"
        b_frame = _body_frame_for(body) if (graph is None and body is not None) else None
        self._state = PatternEditorState(graph=graph, panel_fabrics=fabrics, template=t_u, body_frame=b_frame)
        self._sess = self._sim_ctx = None
        obj = self._rebuild_garment(context)
        sim_rec = None
        if self.simulate_frames > 0:
            sim_rec = simulate_pattern_graph_garment(
                obj, body_obj=body, scene=context.scene, frames=self.simulate_frames, view_layer=context.view_layer,
            )
        _LAST_EDITOR_RESULT.clear()
        _LAST_EDITOR_RESULT.update({
            "garment": obj.name, "panels": len(self._state.panels()),
            "seams": len(self._state.seams()), "simulated": sim_rec is not None,
            "backend": sim_rec["compute_backend"] if sim_rec else "NONE",
            "solver_crossings": sim_rec.get("solver_crossings") if sim_rec else None,
            "display_crossings": sim_rec.get("display_crossings") if sim_rec else None,
            "kes_extrapolated_faces": sim_rec.get("kes_extrapolated_faces") if sim_rec else None,
            "quality": sim_rec.get("quality") if sim_rec else None,
        })
        return {"FINISHED"}

    def invoke(self, context, _event):
        if bpy.app.background or context.area is None or context.area.type != "VIEW_3D" or context.region is None:
            return self.execute(context)
        body, garment = detect_body_and_garment(context, self.body_name, self.garment_name)
        self._body_name = body.name if body is not None else ""
        self._created_garment = (garment is None)
        self._orig_mesh_backup = None
        self._orig_mesh_name = ""
        self._orig_shared_mesh = None
        self._temp_preview_mesh = None
        graph = read_garment_graph(garment, allow_fallback=False) if garment is not None else None
        fabrics = read_panel_fabrics(garment.data) if (garment is not None and garment.data) else {}
        existing_snaps = ()
        if garment is not None and garment.data is not None:
            self._orig_mesh_name = garment.data.name
            if getattr(garment.data, "users", 1) > 1:
                # Shared mesh datablock: isolate live preview/sim onto a single-user temporary copy so
                # other objects sharing the original mesh datablock remain completely untouched!
                self._orig_shared_mesh = garment.data
                temp_copy = garment.data.copy()
                self._temp_preview_mesh = temp_copy
                garment.data = temp_copy
            else:
                # Single-user mesh backup: 100% faithful topology/UV/material/shape-key revert on Cancel!
                self._orig_mesh_backup = garment.data.copy()
            try:
                existing_snaps = manage_pattern_snapshots(garment, mode="LIST").get("snapshots", ())
            except Exception:
                existing_snaps = ()
        t_u = self.template.strip().upper() if self.template.strip().upper() in PATTERN_TEMPLATES else "PULLOVER_HOODIE"
        b_frame = _body_frame_for(body) if body is not None else None
        self._state = PatternEditorState(
            graph=graph, panel_fabrics=fabrics, template=t_u,
            silhouette_mm=body_silhouette_mm(body), snapshots=existing_snaps, body_frame=b_frame,
        )
        try:
            from .deformable_native_bridge import native_backend_info
            bi = native_backend_info()
            if bi.get("available"):
                self._state.sim_stats["backend"] = bi.get("recommended_backend", "CPU")
        except Exception:
            pass
        self._garment_name = garment.name if garment is not None else ""
        self._sess = self._sim_ctx = None
        if garment is None or graph is None:
            self._rebuild_garment(context)
        else:
            self._state.sim_stats["verts"] = len(garment.data.vertices)

        self._region_uid, self._fitted, self._last_sim_t = context.region.session_uid, False, 0.0
        scale = float(getattr(getattr(getattr(context, "preferences", None), "system", None), "ui_scale", 1.0) or 1.0)
        self._layout = editor_layout(context.region.width, context.region.height, scale, rtl=is_rtl())
        self._handle = bpy.types.SpaceView3D.draw_handler_add(draw_pattern_editor_overlay, (self, context), "WINDOW", "POST_PIXEL")
        _ACTIVE_HANDLES.add(self._handle)
        self._timer = context.window_manager.event_timer_add(1.0 / 30.0, window=context.window)
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        self._finish(context, commit=False)

    def _finish(self, context, *, commit=True):
        self._close_sim()
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except (ValueError, ReferenceError, RuntimeError):
                pass
            self._timer = None
        if getattr(self, "_handle", None) is not None:
            _ACTIVE_HANDLES.discard(self._handle)
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._handle, "WINDOW")
            except (ValueError, ReferenceError, RuntimeError):
                pass
            self._handle = None
        _body, garment = self._objects(context)
        backup = getattr(self, "_orig_mesh_backup", None)
        orig_shared = getattr(self, "_orig_shared_mesh", None)
        temp_preview = getattr(self, "_temp_preview_mesh", None)
        self._orig_mesh_backup = None
        self._orig_shared_mesh = None
        self._temp_preview_mesh = None
        if not commit:
            if self._created_garment and garment is not None:
                mesh = garment.data
                bpy.data.objects.remove(garment, do_unlink=True)
                if mesh is not None and mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
            elif garment is not None and orig_shared is not None:
                old_mesh = garment.data
                garment.data = orig_shared
                to_drop = [old_mesh] if (temp_preview is None or temp_preview == old_mesh) else [old_mesh, temp_preview]
                for tmp_m in to_drop:
                    if tmp_m is not None and tmp_m != orig_shared and getattr(tmp_m, "users", 0) == 0:
                        bpy.data.meshes.remove(tmp_m)
                garment.data.update()
            elif garment is not None and backup is not None:
                old_mesh = garment.data
                garment.data = backup
                if getattr(self, "_orig_mesh_name", ""):
                    backup.name = self._orig_mesh_name
                if old_mesh is not None and old_mesh != backup and old_mesh.users == 0:
                    bpy.data.meshes.remove(old_mesh)
                garment.data.update()
            else:
                if backup is not None and backup.users == 0:
                    bpy.data.meshes.remove(backup)
                if temp_preview is not None and temp_preview != orig_shared and getattr(temp_preview, "users", 0) == 0:
                    bpy.data.meshes.remove(temp_preview)
        else:
            if backup is not None and backup.users == 0:
                bpy.data.meshes.remove(backup)
            if self._state.dirty_mesh:
                garment = self._rebuild_garment(context)
            elif self._state.dirty_fabric:
                self._sync_fabric(context)
            elif self._state.dirty_layout and garment is not None and garment.data is not None:
                garment.data[PATTERN_GRAPH_PROP] = json.dumps(self._state.graph)
                self._state.dirty_layout = False
            if temp_preview is not None and garment is not None and temp_preview != garment.data and getattr(temp_preview, "users", 0) == 0:
                bpy.data.meshes.remove(temp_preview)
            _LAST_EDITOR_RESULT.clear()
            _LAST_EDITOR_RESULT.update({
                "garment": garment.name if garment else "",
                "panels": len(self._state.panels()), "seams": len(self._state.seams()),
            })
        if getattr(context, "area", None):
            context.area.tag_redraw()

    def modal(self, context, event):
        if context.area is None or context.region is None or context.region.session_uid != self._region_uid:
            self._finish(context, commit=False)
            return {"CANCELLED"}
        st = self._state
        # CRITICAL: Handle TIMER and WINDOW_DEACTIVATE *before* overlay_passes(), which passes TIMER straight through!
        if event.type == "TIMER":
            now = time.monotonic()
            if st.sim_running and (now - self._last_sim_t) >= (1.0 / 32.0):
                self._last_sim_t = now
                try:
                    self._step_live_sim(context)
                except Exception as exc:
                    st.sim_running = False
                    st.set_notice(str(exc), 5.0)
                context.area.tag_redraw()
            elif st.notice and st.notice_until > 0.0 and now > st.notice_until:
                st.notice = ""
                context.area.tag_redraw()
            return {"PASS_THROUGH"}

        if event.type == "WINDOW_DEACTIVATE":
            if st.dragging == "CLOTH_3D":
                end_live_grab(self._sess, st)
            st.dragging, st.scrub_param, st.drag_moved, st.snap_target_mm = None, None, False, None
            context.area.tag_redraw()
            return {"PASS_THROUGH"}

        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}

        mx, my = float(event.mouse_region_x), float(event.mouse_region_y)
        try:
            if event.value == "PRESS":
                key_res = handle_key_press(self, context, event)
                if key_res is not None:
                    return key_res
            return route_pointer_event(self, context, event, mx, my)
        except Exception as exc:
            st.dragging, st.scrub_param, st.drag_moved = None, None, False
            st.set_notice(str(exc), 5.0)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}


def start(window, area, *, body_name="", garment_name=""):
    """Deferred launcher from ``GarmentStudioCard`` once the card's click handler finishes."""
    window_uid, area_uid = window.session_uid, area.session_uid
    scene_uid = window.scene.session_uid if window.scene is not None else 0
    view_layer_name = window.view_layer.name if window.view_layer is not None else ""

    def run(target):
        if (target is None or target.scene is None or target.scene.session_uid != scene_uid
                or target.view_layer is None or target.view_layer.name != view_layer_name):
            return None
        found = next((a for a in live_windows.areas(target) if a.session_uid == area_uid and a.type == "VIEW_3D"), None)
        region = next((r for r in found.regions if r.type == "WINDOW"), None) if found is not None else None
        if region is None:
            return None
        with bpy.context.temp_override(window=target, area=found, region=region):
            bpy.ops.angelo.garment_pattern_editor("INVOKE_DEFAULT", body_name=body_name, garment_name=garment_name)
        return None

    bpy.app.timers.register(
        live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_uid), run),
        first_interval=0.0,
    )


CLASSES = (ANGELO_OT_garment_pattern_editor,)


@bpy.app.handlers.persistent
def _on_load_pre(_dummy):
    clear_pattern_editor_handlers()


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_pattern_editor_handlers()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
