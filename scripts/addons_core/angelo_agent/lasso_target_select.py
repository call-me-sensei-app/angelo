# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Direct 3D viewport lasso target selection for AI agent edits (``angelo.lasso_target_select``).

Lets the artist circle any target region directly in the 3D Viewport, captures that view cleanly offscreen without
UI chrome, collects read-only 3D spatial grounding (enclosed objects, vertex/face counts, sample face indices, world
bounds and camera view), seeds a ``MarkupDoc`` with the closed teal lasso and opens the picture viewer with the
instructions field focused so the artist can immediately tell Angelo what to change.
"""

import math

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.types import Operator

from . import canvas_rtl, chat_view, input_policy, lasso_target_math as ltm, live_windows, markup_draw
from . import scissor_rect, ui_tokens
from .ui_text import iface_, n_

MENU_LABEL = n_("Lasso Target Area")
MENU_WHY = n_("Circle a target area in the 3D view to send to the agent")
KEYWORDS = ("lasso", "region", "area", "target", "select", "circle", "mask", "highlight")  # i18n: search aliases
HINT = n_("Drag around the target area in the 3D view")
CANCEL_HINT = n_("Esc cancels")
TOO_SMALL = n_("That region is too small; draw a larger loop")
VIEW_NAME = n_("3D view")
NO_VIEW = n_("Open a 3D view to select a target area")
BUSY = n_("Finish what you're doing in the 3D view first")
RENDERED_VIEW = n_("Switch the 3D view to Solid or Material Preview to select a target area")
OTHER_SCENE = n_("This chat's scene isn't the one shown: switch back to it to select a target area")
FAILED = n_("Couldn't capture the selected area: {reason}")

NAVIGATION = frozenset({'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'MIDDLEMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM',
                        'MOUSEROTATE', 'NDOF_MOTION'})
MIN_SPAN_PX, MIN_AREA_PX, STEP_PX = 12.0, 100.0, 2.0
MAX_DRAG_POINTS, MAX_SAMPLE_VERTS, MAX_SAMPLE_FACES = 4096, 4096, 4096
_tool = {"op": None}


def _largest_view3d(window):
    areas = [a for a in live_windows.areas(window) if a.type == 'VIEW_3D']
    return max(areas, key=lambda a: a.width * a.height, default=None)


def _window_region(area):
    return next((r for r in area.regions if r.type == 'WINDOW'), None) if area is not None else None


def _preflight(controller, window, area, *, check_busy=True):
    """Validate that ``area`` can be lassoed and captured into ``controller``'s chat; raises ValueError otherwise."""
    from . import document_scene, markup_message, markup_ui, view_editor
    if controller is None or window is None or area is None or _window_region(area) is None:
        raise ValueError(NO_VIEW)
    if document_scene.refusal(controller, window) is not None:
        raise ValueError(OTHER_SCENE)
    if check_busy and view_editor.interaction_active(window):
        raise ValueError(BUSY)
    if not markup_ui._drawable(window, area):
        raise ValueError(RENDERED_VIEW)
    markup_message.room(controller)


def _camera_info(space, rv3d, scene):
    inv = rv3d.view_matrix.inverted()
    view_dir = (-inv.to_3x3().col[2]).normalized()
    perspective = str(getattr(rv3d, "view_perspective", "PERSP"))
    info = {"perspective": perspective, "location": [float(v) for v in inv.translation],
            "view_direction": [float(v) for v in view_dir]}
    camera_obj = getattr(scene, "camera", None) if perspective == "CAMERA" else None
    lens = (getattr(getattr(camera_obj, "data", None), "lens", None) if camera_obj is not None
            else getattr(space, "lens", None))
    if lens is not None:
        info["lens_mm"] = float(lens)
    if camera_obj is not None and getattr(camera_obj, "name", ""):
        info["camera_object"] = camera_obj.name
    return info


def _aabb_disjoint(obj, region, rv3d, poly_bbox):
    from bpy_extras import view3d_utils
    from mathutils import Vector
    bbox = getattr(obj, "bound_box", None)
    if not bbox:
        return False
    mw, xs, ys = obj.matrix_world, [], []
    for corner in bbox:
        proj = view3d_utils.location_3d_to_region_2d(region, rv3d, mw @ Vector(corner))
        if proj is None:
            return False   # Corner behind camera: do not reject.
        xs.append(proj[0])
        ys.append(proj[1])
    return bool(xs) and (max(xs) < poly_bbox[0] or min(xs) > poly_bbox[2]
                         or max(ys) < poly_bbox[1] or min(ys) > poly_bbox[3])


def _expand_bounds(lo, hi, co):
    for i in range(3):
        v = float(co[i])
        if v < lo[i]:
            lo[i] = v
        if v > hi[i]:
            hi[i] = v


def _mesh_hit(obj, depsgraph, region, rv3d, poly, poly_bbox):
    from bpy_extras import view3d_utils
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    if mesh is None:
        return None
    try:
        mw = eval_obj.matrix_world
        lo, hi = [math.inf] * 3, [-math.inf] * 3
        n_verts, n_polys = len(mesh.vertices), len(mesh.polygons)
        v_stride = max(1, (n_verts + MAX_SAMPLE_VERTS - 1) // MAX_SAMPLE_VERTS)
        f_stride = max(1, (n_polys + MAX_SAMPLE_FACES - 1) // MAX_SAMPLE_FACES)
        v_hits, f_hits, face_indices = 0, 0, []
        for idx in range(0, n_verts, v_stride):
            world_co = mw @ mesh.vertices[idx].co
            proj = view3d_utils.location_3d_to_region_2d(region, rv3d, world_co)
            if proj is not None and ltm.point_in_polygon(proj[0], proj[1], poly, poly_bbox):
                v_hits += 1
                _expand_bounds(lo, hi, world_co)
        for idx in range(0, n_polys, f_stride):
            face = mesh.polygons[idx]
            world_c = mw @ face.center
            proj = view3d_utils.location_3d_to_region_2d(region, rv3d, world_c)
            if proj is not None and ltm.point_in_polygon(proj[0], proj[1], poly, poly_bbox):
                f_hits += 1
                face_indices.append(face.index)
                _expand_bounds(lo, hi, world_c)
        if not v_hits and not f_hits:
            return None
        return {"name": obj.name, "type": obj.type,
                "enclosed_vertices": v_hits * v_stride, "enclosed_faces": f_hits * f_stride,
                "sample_face_indices": face_indices, "world_bbox_min": lo, "world_bbox_max": hi,
                "sampled": v_stride > 1 or f_stride > 1}
    finally:
        eval_obj.to_mesh_clear()


def _non_mesh_hit(obj, region, rv3d, poly, poly_bbox):
    from bpy_extras import view3d_utils
    from mathutils import Vector
    mw = obj.matrix_world
    lo, hi, hits = [math.inf] * 3, [-math.inf] * 3, 0
    if obj.type == 'ARMATURE' and getattr(obj, "pose", None):
        pts = [pt for bone in obj.pose.bones for pt in (mw @ bone.head, mw @ bone.tail)]
    else:
        pts = []
    for pt in pts or ([mw.translation] + [mw @ Vector(c) for c in (getattr(obj, "bound_box", None) or ())]):
        proj = view3d_utils.location_3d_to_region_2d(region, rv3d, pt)
        if proj is not None and ltm.point_in_polygon(proj[0], proj[1], poly, poly_bbox):
            hits += 1
            _expand_bounds(lo, hi, pt)
    if not hits and pts:
        for pt in [mw.translation] + [mw @ Vector(c) for c in (getattr(obj, "bound_box", None) or ())]:
            proj = view3d_utils.location_3d_to_region_2d(region, rv3d, pt)
            if proj is not None and ltm.point_in_polygon(proj[0], proj[1], poly, poly_bbox):
                hits += 1
                _expand_bounds(lo, hi, pt)
    if not hits:
        return None
    return {"name": obj.name, "type": obj.type, "enclosed_vertices": 0, "enclosed_faces": 0,
            "world_bbox_min": lo, "world_bbox_max": hi}


def _raycast_fallback(scene, depsgraph, region, rv3d, poly, poly_bbox):
    """Catch close-up flat surfaces where a single large face spans the lasso with no vertex or center inside."""
    from bpy_extras import view3d_utils
    cx, cy = sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)
    samples = [(cx, cy)] if ltm.point_in_polygon(cx, cy, poly, poly_bbox) else []
    for pt in poly[::max(1, len(poly) // 4)][:4]:
        mid = (0.5 * (cx + pt[0]), 0.5 * (cy + pt[1]))
        if ltm.point_in_polygon(mid[0], mid[1], poly, poly_bbox):
            samples.append(mid)
    if not samples:
        samples.append((0.5 * (poly_bbox[0] + poly_bbox[2]), 0.5 * (poly_bbox[1] + poly_bbox[3])))
    by_name = {}
    for sample in samples:
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, sample)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, sample)
        found, loc, _normal, face_idx, hit_obj, _mat = scene.ray_cast(depsgraph, origin, direction)
        if not found or hit_obj is None:
            continue
        entry = by_name.setdefault(hit_obj.name, {
            "name": hit_obj.name, "type": hit_obj.type, "enclosed_vertices": 0, "enclosed_faces": 0,
            "sample_face_indices": [], "world_bbox_min": [math.inf] * 3, "world_bbox_max": [-math.inf] * 3})
        if face_idx >= 0 and face_idx not in entry["sample_face_indices"]:
            entry["sample_face_indices"].append(face_idx)
            entry["enclosed_faces"] += 1
        _expand_bounds(entry["world_bbox_min"], entry["world_bbox_max"], loc)
    return list(by_name.values())


def _collect_spatial_context(window, area, region, polygon_region, picture_polygon, depsgraph):
    """Read-only 3D spatial grounding of all visible scene geometry enclosed by ``polygon_region``."""
    space, scene, view_layer = area.spaces.active, window.scene, window.view_layer
    rv3d = space.region_3d
    poly = ltm.simplify_closed_polygon(polygon_region, tolerance=1.5, limit=256)
    poly_bbox = ltm.polygon_aabb(poly)
    hits = []
    if len(poly) >= 3 and poly_bbox is not None:
        local_view = space.local_view is not None
        for obj in view_layer.objects:
            if not obj.visible_get(view_layer=view_layer) or (local_view and not obj.local_view_get(space)):
                continue
            if _aabb_disjoint(obj, region, rv3d, poly_bbox):
                continue
            hit = (_mesh_hit(obj, depsgraph, region, rv3d, poly, poly_bbox) if obj.type == 'MESH'
                   else _non_mesh_hit(obj, region, rv3d, poly, poly_bbox))
            if hit is not None:
                hits.append(hit)
        if not hits:
            hits = _raycast_fallback(scene, depsgraph, region, rv3d, poly, poly_bbox)
    return ltm.summarize_spatial_hits(hits, camera=_camera_info(space, rv3d, scene),
                                      region_px=ltm.polygon_bounds(picture_polygon))


def _capture_and_open(controller, window, area, region, polygon_region, depsgraph):
    """Capture 3D view offscreen, ground 3D hits, seed draft with lasso, attach picture and open markup viewer."""
    from . import markup_doc as md, markup_overlay, markup_store, markup_ui, owned_paths, view_editor
    from .picture_budget import encode_within
    from .view_png import MAX_DIMENSION
    _preflight(controller, window, area, check_busy=False)
    reference = controller.references.new_observation(iface_(VIEW_NAME))
    try:
        rows = markup_ui.view_rows(window, area)
        factor = -(-max(rows.shape[:2]) // MAX_DIMENSION)
        if factor > 1:
            rows = (view_editor.box_downscale(rows.astype("float32"), factor) + 0.5).astype("uint8")
        data, pic_w, pic_h = encode_within(rows.tobytes(), rows.shape[1], rows.shape[0],
                                           controller.references.image_limit)
        with open(owned_paths.require_writable(reference["path"]), "wb") as handle:
            handle.write(data)
        reference["bytes"] = len(data)
        picture_polygon = ltm.region_to_picture_points(polygon_region, (region.width, region.height), (pic_w, pic_h))
        spatial = _collect_spatial_context(window, area, region, polygon_region, picture_polygon, depsgraph)
        doc = md.MarkupDoc(reference["id"], (pic_w, pic_h), spatial=spatial)
        doc.add_mark("lasso", points=picture_polygon, colour="teal", width=md.DEFAULT_WIDTH)
        markup_store.save_draft(controller.references, doc)
    except Exception:
        controller.references.discard_observation(reference)
        raise
    controller.attachments.append(reference)
    controller.version += 1
    if markup_overlay.open_reference(controller, reference):
        state = markup_overlay.current()
        if state is not None and state.reference.get("id") == reference["id"]:
            state.session.set_mode("markup")
            state.session.set_tool("lasso")
            state.session.focus_instructions()
            markup_overlay.redraw()
    return reference


class ANGELO_OT_lasso_target_select(Operator):
    bl_idname = "angelo.lasso_target_select"
    bl_label = "Lasso Target Area"
    bl_description = "Circle a target area in the 3D view to send to the agent"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        from . import ui
        from .markup_edit_host import reason
        controller = ui.get_controller()
        if context.area is None or context.area.type != 'VIEW_3D' or _window_region(context.area) is None:
            window = ui.main_window() or context.window
            area = _largest_view3d(window) if window is not None else None
            region = _window_region(area)
            try:
                _preflight(controller, window, area)
            except ValueError as error:
                self.report({'WARNING'}, reason(error))
                return {'CANCELLED'}
            with context.temp_override(window=window, area=area, region=region):
                result = bpy.ops.angelo.lasso_target_select('INVOKE_DEFAULT')
            return {'FINISHED'} if 'RUNNING_MODAL' in result or 'FINISHED' in result else {'CANCELLED'}
        if _tool["op"] is not None:
            return {'CANCELLED'}
        try:
            _preflight(controller, context.window, context.area)
        except ValueError as error:
            self.report({'WARNING'}, reason(error))
            return {'CANCELLED'}
        self.area_pointer, self.window_uid = context.area.session_uid, context.window.session_uid
        self.points, self.dragging, self.message = [], False, HINT
        space = bpy.types.SpaceView3D
        self._handler = (space, space.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL'))
        context.window.cursor_modal_set('CROSSHAIR')
        context.window_manager.modal_handler_add(self)
        _tool["op"] = self
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}
        area, region = context.area, context.region
        if area is None or region is None or area.session_uid != self.area_pointer:
            return self._end(context, {'CANCELLED'})
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            return self._end(context, {'CANCELLED'})
        if event.type in NAVIGATION and not self.dragging:
            return {'PASS_THROUGH'}
        mx = float(min(max(event.mouse_region_x, 0), region.width))
        my = float(min(max(event.mouse_region_y, 0), region.height))
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            if not input_policy.over_region(event, area, region):
                return {'RUNNING_MODAL'}
            self.dragging, self.points, self.message = True, [(mx, my)], HINT
            area.tag_redraw()
        elif event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'} and self.dragging:
            if len(self.points) < MAX_DRAG_POINTS and math.hypot(mx - self.points[-1][0], my - self.points[-1][1]) >= STEP_PX:
                self.points.append((mx, my))
                area.tag_redraw()
        elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE' and self.dragging:
            if len(self.points) < MAX_DRAG_POINTS and math.hypot(mx - self.points[-1][0], my - self.points[-1][1]) >= 0.5:
                self.points.append((mx, my))
            self.dragging = False
            return self._finish(context)
        return {'RUNNING_MODAL'}

    def _finish(self, context):
        from . import ui
        from .markup_edit_host import reason
        _x, _y, bw, bh = ltm.polygon_bounds(self.points)
        if len(self.points) < 3 or bw < MIN_SPAN_PX or bh < MIN_SPAN_PX or ltm.polygon_area(self.points) < MIN_AREA_PX:
            self.points, self.message = [], TOO_SMALL
            context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        window, area, region = context.window, context.area, context.region
        polygon_region, depsgraph = list(self.points), context.evaluated_depsgraph_get()
        self._end(context, {'FINISHED'})
        try:
            _capture_and_open(ui.get_controller(), window, area, region, polygon_region, depsgraph)
        except (OSError, RuntimeError, ValueError) as error:
            self.report({'WARNING'}, iface_(FAILED, reason=reason(error)))
            return {'CANCELLED'}
        return {'FINISHED'}

    def _end(self, context, result):
        handler = getattr(self, "_handler", None)
        if handler is not None:
            self._handler = None
            handler[0].draw_handler_remove(handler[1], 'WINDOW')
        if _tool["op"] is self:
            _tool["op"] = None
        if getattr(context, "window", None) is not None:
            context.window.cursor_modal_restore()
        if getattr(context, "area", None) is not None:
            context.area.tag_redraw()
        return result

    def cancel(self, context):
        self._end(context, {'CANCELLED'})


def _draw_hint(region, scale, message, cancel):
    """Top-center hint chip drawn inside ``canvas_rtl.begin``/``end`` so LTR and RTL mirror cleanly."""
    size, pad, gap = 13.0 * scale, 12.0 * scale, 12.0 * scale
    max_w = max(120.0 * scale, region.width - 32.0 * scale)
    cancel_w = chat_view.measure(cancel, size)
    shown_msg = chat_view.elide(message, max(40.0 * scale, max_w - cancel_w - 2 * pad - gap), size)
    main_w = chat_view.measure(shown_msg, size)
    width, height = min(max_w, main_w + cancel_w + 2 * pad + gap), 32.0 * scale
    x, y = (region.width - width) / 2.0, region.height - height - 16.0 * scale
    chat_view.shape(x, y, width, height, ui_tokens.OVERLAY_FILL, ui_tokens.RADIUS_CHIP * scale)
    text_y = y + (height - size) / 2.0 + 2.0 * scale
    chat_view.text(shown_msg, x + pad, text_y, size, ui_tokens.OVERLAY_TEXT)
    chat_view.text(cancel, x + pad + main_w + gap, text_y, size, ui_tokens.OVERLAY_MUTED)


@scissor_rect.hosted
def _draw():
    tool, area, region = _tool["op"], bpy.context.area, bpy.context.region
    if tool is None or area is None or region is None or area.session_uid != tool.area_pointer:
        return
    if region.session_uid != next((r.session_uid for r in area.regions if r.type == 'WINDOW'), None):
        return
    scale = chat_view.ui_scale()
    with ui_tokens.themed():
        if len(tool.points) >= 2:
            if len(tool.points) >= 3:
                markup_draw.polygon_fill(tool.points, ui_tokens.TEAL)
            markup_draw.polyline(tool.points, ui_tokens.TEAL, 2.0 * scale, closed=len(tool.points) >= 3)
        canvas_rtl.begin(region.width)
        try:
            _draw_hint(region, scale, iface_(tool.message), iface_(CANCEL_HINT))
        finally:
            canvas_rtl.end()
        gpu.state.blend_set('NONE')


def _clear_active():
    tool = _tool["op"]
    if tool is None:
        return
    _tool["op"] = None
    handler = getattr(tool, "_handler", None)
    if handler is not None:
        tool._handler = None
        try:
            handler[0].draw_handler_remove(handler[1], 'WINDOW')
        except Exception:
            pass


@persistent
def _on_load_pre(*_args):
    _clear_active()


def register():
    from . import chat_destinations
    bpy.utils.register_class(ANGELO_OT_lasso_target_select)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    chat_destinations.register(chat_destinations.Feature(
        "lasso_target", MENU_LABEL, MENU_WHY, glyph="lasso_target", order=45,
        operator="angelo.lasso_target_select", owner="lasso_target_select", opens="tool", keywords=KEYWORDS))


def unregister():
    from . import chat_destinations
    _clear_active()
    chat_destinations.unregister("lasso_target")
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(ANGELO_OT_lasso_target_select)
