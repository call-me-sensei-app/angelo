# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live 2-pane Turnaround Side-by-Side viewport split, Stylized Hair card dispatch, and Blender operators."""

import contextlib
import json
import math

import bpy
from mathutils import Euler, Quaternion

from . import (
    hair_multiview_math as mvmath,
    hair_multiview_program as mv_ops,
    hair_turnaround_view as tview,
    live_windows,
)
from .hair_sculpt_spec import PANEL_TAG
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

_TURNAROUND_SPLIT_STATE = {}
ERR_NEED_VIEW3D = n_("Requires an interactive 3D Viewport")
ERR_NO_SCREEN = n_("Window has no active screen")
ERR_SPLIT_FAILED = n_("Split did not create a companion turnaround pane")
ERR_NEED_OUTPUT_DIR = n_("Choose an output directory to export turnaround comparison sheets")
MSG_SPLIT_CLOSED = n_("Closed Turnaround Side-by-Side view")
MSG_CHOOSE_EXPORT_DIR = n_("Choose a folder to export turnaround sheets")
CARD_ACTIONS = frozenset({
    "hair_tag_trace_view", "hair_multiview_trace", "hair_turnaround_split",
    "hair_turnaround_next", "hair_turnaround_export",
})


_UI_USER_TYPES = (bpy.types.Screen, bpy.types.WorkSpace, bpy.types.WindowManager)


def _cleanup_loaded_images(names):
    """Remove temporary preview images loaded by the split ONLY when unused by any non-UI datablock and clean."""
    for img_name in list(names or ()):
        img = bpy.data.images.get(img_name)
        if img is None or getattr(img, "use_fake_user", False) or getattr(img, "is_dirty", False) or img.packed_file is not None:
            continue
        users = bpy.data.user_map(subset=[img]).get(img, ())
        if any(not isinstance(u, _UI_USER_TYPES) for u in users):
            continue
        with contextlib.suppress(RuntimeError, ReferenceError):
            bpy.data.images.remove(img, do_unlink=True)


def clear_turnaround_side_by_side(scene=None):
    """Idempotently clear tracked Turnaround Side-by-Side split handles (safe on ``load_pre``/``unregister``)."""
    _TURNAROUND_SPLIT_STATE.clear()


def _on_load_pre(*_args):
    clear_turnaround_side_by_side()


_on_load_pre._bpy_persistent = True


def _angle_to_view_quat(raw_angle):
    _cid, yaw_deg, _lbl, is_top = mvmath.normalize_angle_id(raw_angle)
    if is_top:
        return Euler((0.0, 0.0, 0.0), "XYZ").to_quaternion()
    return Euler((math.pi * 0.5, 0.0, -math.radians(yaw_deg)), "XYZ").to_quaternion()


def _load_or_preview_angle_image(scene, angle_id, loaded_images=None):
    cid, _y, _l, _t = mvmath.normalize_angle_id(angle_id)
    want = f"angelo_ref_{cid.lower()}"
    for obj in scene.objects:
        if obj.type == "EMPTY" and obj.empty_display_type == "IMAGE" and obj.name.lower() == want and obj.data is not None:
            return obj.data
    _u8, paths = tview.discover_scene_ref_images(scene)
    safe = tview._safe_existing_read_path(paths.get(cid))
    if safe is not None:
        before = {i.name for i in bpy.data.images}
        img = bpy.data.images.load(str(safe), check_existing=True)
        if loaded_images is not None and img.name not in before:
            loaded_images.add(img.name)
        return img
    return None


def _apply_angle_to_split(scene, view_area, img_area, angle_id, loaded_images=None):
    cid, _yaw, label, _top = mvmath.normalize_angle_id(angle_id)
    if view_area is not None and view_area.type == "VIEW_3D":
        r3d = view_area.spaces.active.region_3d
        if r3d is not None:
            r3d.view_perspective = "ORTHO"
            r3d.view_rotation = _angle_to_view_quat(cid)
    img = _load_or_preview_angle_image(scene, cid, loaded_images=loaded_images)
    if img_area is not None and img_area.type == "IMAGE_EDITOR":
        img_area.spaces.active.image = img
    return {"angle": cid, "label": label, "has_image": img is not None}


def _restore_view_state(view_area, state):
    if view_area is None or view_area.type != "VIEW_3D":
        return
    r3d = getattr(view_area.spaces.active, "region_3d", None)
    if r3d is None:
        return
    if state.get("prev_perspective"):
        with contextlib.suppress(TypeError, ValueError, RuntimeError):
            r3d.view_perspective = state["prev_perspective"]
    if state.get("prev_rotation"):
        with contextlib.suppress(TypeError, ValueError, RuntimeError):
            r3d.view_rotation = Quaternion(state["prev_rotation"])


def toggle_turnaround_side_by_side(window, area, scene, *, angle="FRONT", step=0):
    """Toggle or step a synchronized 2-pane ``[Turnaround Reference | Orthographic 3D View]`` split."""
    if window is None or area is None or area.type != "VIEW_3D" or bpy.app.background:
        return {"active": False, "error": True, "reason_key": ERR_NEED_VIEW3D, "reason": iface_(ERR_NEED_VIEW3D)}
    screen = window.screen
    if screen is None:
        return {"active": False, "error": True, "reason_key": ERR_NO_SCREEN, "reason": iface_(ERR_NO_SCREEN)}
    key = screen.name
    existing = _TURNAROUND_SPLIT_STATE.get(key)

    if existing is not None:
        ref_area = next(
            (a for a in live_windows.areas(window) if a.as_pointer() == existing["ref_area_ptr"] and a.type == "IMAGE_EDITOR"),
            None,
        )
        view_area = next(
            (a for a in live_windows.areas(window) if a.as_pointer() == existing["view_area_ptr"] and a.type == "VIEW_3D"),
            None,
        )
        if ref_area is not None and view_area is not None:
            if int(step) != 0:
                angles = existing["angles"]
                cur_idx = angles.index(existing["angle"]) if existing["angle"] in angles else 0
                nxt = angles[(cur_idx + int(step)) % len(angles)]
                info = _apply_angle_to_split(scene, view_area, ref_area, nxt, loaded_images=existing["loaded_images"])
                existing["angle"] = info["angle"]
                return {"active": True, **info}
            _TURNAROUND_SPLIT_STATE.pop(key, None)
            with contextlib.suppress(AttributeError, RuntimeError):
                ref_area.spaces.active.image = None
            _restore_view_state(view_area, existing)
            try:
                with bpy.context.temp_override(window=window, screen=screen, area=ref_area):
                    bpy.ops.screen.area_close()
            except RuntimeError:
                pass
            _cleanup_loaded_images(existing.get("loaded_images"))
            return {"active": False, "restored": True}
        # One or both tracked areas were closed manually; restore saved view first, then reopen cleanly.
        _TURNAROUND_SPLIT_STATE.pop(key, None)
        _restore_view_state(view_area, existing)
        _cleanup_loaded_images(existing.get("loaded_images"))

    r3d_before = getattr(area.spaces.active, "region_3d", None)
    saved_state = {
        "prev_perspective": getattr(r3d_before, "view_perspective", None) if r3d_before is not None else None,
        "prev_rotation": tuple(r3d_before.view_rotation) if r3d_before is not None else None,
    }
    before_ptrs = {a.as_pointer() for a in live_windows.areas(window)}
    try:
        with bpy.context.temp_override(window=window, screen=screen, area=area):
            bpy.ops.screen.area_split(direction="VERTICAL", factor=0.45)
    except RuntimeError as exc:
        return {"active": False, "error": True, "reason": str(exc)}
    new_area = next((a for a in live_windows.areas(window) if a.as_pointer() not in before_ptrs), None)
    if new_area is None:
        return {"active": False, "error": True, "reason_key": ERR_SPLIT_FAILED, "reason": iface_(ERR_SPLIT_FAILED)}

    ref_area, view_area = (area, new_area) if area.x <= new_area.x else (new_area, area)
    loaded_images = set()
    try:
        ref_area.type = "IMAGE_EDITOR"
        view_area.type = "VIEW_3D"
        refs_u8, paths = tview.discover_scene_ref_images(scene)
        known_angles = set(refs_u8.keys()) | set(paths.keys())
        avail = [a for a in tview.TURNAROUND_CYCLE_ORDER if a in known_angles] or list(tview.DEFAULT_ANGLES)
        start_cid, _y, _l, _t = mvmath.normalize_angle_id(angle)
        if start_cid not in avail:
            avail.insert(0, start_cid)
        if int(step) != 0:
            start_cid = avail[(avail.index(start_cid) + int(step)) % len(avail)]
        info = _apply_angle_to_split(scene, view_area, ref_area, start_cid, loaded_images=loaded_images)
    except Exception as exc:
        with contextlib.suppress(AttributeError, RuntimeError):
            if ref_area.type == "IMAGE_EDITOR":
                ref_area.spaces.active.image = None
        _restore_view_state(view_area, saved_state)
        with contextlib.suppress(RuntimeError):
            with bpy.context.temp_override(window=window, screen=screen, area=new_area):
                bpy.ops.screen.area_close()
        _cleanup_loaded_images(loaded_images)
        return {"active": False, "error": True, "reason": str(exc)}

    _TURNAROUND_SPLIT_STATE[key] = {
        "ref_area_ptr": ref_area.as_pointer(),
        "view_area_ptr": view_area.as_pointer(),
        "angle": info["angle"],
        "angles": avail,
        "loaded_images": loaded_images,
        **saved_state,
    }
    return {"active": True, **info}


def invoke_card_action(action, options):
    """Dispatch Stylized Hair card multiview/turnaround actions (keeps ``hair_ui.py`` concise)."""
    if action == "hair_tag_trace_view":
        return bpy.ops.angelo.hair_tag_trace_view("EXEC_DEFAULT", True, view="CYCLE")
    if action == "hair_multiview_trace":
        return bpy.ops.angelo.hair_trace_multiview_lock("EXEC_DEFAULT", True, profile=options["profile"])
    if action == "hair_turnaround_split":
        return bpy.ops.angelo.hair_turnaround_side_by_side("EXEC_DEFAULT", True, step=0)
    if action == "hair_turnaround_next":
        return bpy.ops.angelo.hair_turnaround_side_by_side("EXEC_DEFAULT", True, step=1)
    return bpy.ops.angelo.hair_turnaround_compare("INVOKE_DEFAULT", True)


def feedback_card_action(action, result_flags=None):
    """Return localized card notice string for multiview/turnaround card actions."""
    if action == "hair_tag_trace_view":
        r = mv_ops.last_trace_receipt()
        return iface_(n_("Tagged {name} → {view}"), name=r.get("object", "Curve"), view=r.get("view", "FRONT"))
    if action == "hair_multiview_trace":
        r = mv_ops.last_trace_receipt()
        return iface_(n_("Traced {name} across {n} views"), name=r.get("object", "StylizedHairRibbon"), n=int(r.get("view_count", 2)))
    if action == "hair_turnaround_export":
        if result_flags and "RUNNING_MODAL" in result_flags:
            return iface_(MSG_CHOOSE_EXPORT_DIR)
        r = tview.last_compare_receipt()
        return iface_(n_("Exported turnaround sheet ({n} angles)"), n=len(r.get("angles") or ()))
    r = tview.last_compare_receipt()
    if r.get("active"):
        return iface_(n_("Turnaround Side-by-Side: {label}"), label=r.get("label", "FRONT"))
    return iface_(MSG_SPLIT_CLOSED)


class ANGELO_OT_hair_turnaround_side_by_side(bpy.types.Operator):
    bl_idname = "angelo.hair_turnaround_side_by_side"
    bl_label = "Toggle Turnaround Side-by-Side View"
    bl_description = "Open or step a synchronized side-by-side turnaround reference pane beside the matching orthographic 3D view"
    bl_options = {"REGISTER"}

    angle: bpy.props.StringProperty(name="Angle", default="FRONT")
    step: bpy.props.IntProperty(name="Step Angle", default=0, min=-1, max=1)

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        window = getattr(context, "window", None)
        area = getattr(context, "area", None)
        if (area is None or area.type != "VIEW_3D") and window is not None:
            area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
        res = toggle_turnaround_side_by_side(window, area, context.scene, angle=self.angle, step=self.step)
        tview.set_compare_receipt({"action": "hair_turnaround_side_by_side", **res})
        if res.get("active"):
            self.report({"INFO"}, rpt_("Turnaround Side-by-Side: {label}", label=res.get("label", self.angle)))
            return {"FINISHED"}
        if res.get("restored"):
            self.report({"INFO"}, rpt_(MSG_SPLIT_CLOSED))
            return {"FINISHED"}
        self.report({"ERROR"}, res.get("reason") or rpt_(ERR_SPLIT_FAILED))
        return {"CANCELLED"}


class ANGELO_OT_hair_turnaround_compare(bpy.types.Operator):
    bl_idname = "angelo.hair_turnaround_compare"
    bl_label = "Export Turnaround Side-by-Side Comparison"
    bl_description = "Render side-by-side Turnaround vs 3D Model images and silhouette IoU/mm metrics at each angle"
    bl_options = {"REGISTER"}

    directory: bpy.props.StringProperty(name="Output Folder", subtype="DIR_PATH", default="", options={"SKIP_SAVE"})
    output_dir: bpy.props.StringProperty(name="Output Directory", subtype="DIR_PATH", default="", options={"SKIP_SAVE"})
    angles_csv: bpy.props.StringProperty(name="Angles (CSV)", default="", options={"SKIP_SAVE"})
    reference_images_json: bpy.props.StringProperty(name="Reference Images JSON", default="", options={"SKIP_SAVE"})
    sheet_image: bpy.props.StringProperty(name="Turnaround Sheet Path", subtype="FILE_PATH", default="", options={"SKIP_SAVE"})
    sheet_angles_csv: bpy.props.StringProperty(name="Sheet Angles (CSV)", default="FRONT,LEFT,BACK")
    render_mode: bpy.props.EnumProperty(
        name="Render Mode",
        items=(
            ("FAST_CLAY", "Fast Clay", ""),
            ("OUTLINE_DIFF", "Outline Diff", ""),
            ("SEMANTIC_DIFF", "Semantic cm² Diff", ""),
            ("CYCLES", "Cycles", ""),
        ),
        default="FAST_CLAY",
    )
    layout: bpy.props.EnumProperty(
        name="Layout",
        items=(("BOTH", "Both", ""), ("PER_ANGLE", "Per Angle", ""), ("CONTACT_SHEET", "Contact Sheet", "")),
        default="BOTH",
    )
    resolution: bpy.props.IntProperty(name="Panel Resolution", default=384, min=128, max=1024)
    prefix: bpy.props.StringProperty(name="File Prefix", default="turnaround")

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def invoke(self, context, _event):
        if not (self.output_dir.strip() or self.directory.strip()) and not bpy.app.background:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        out_path = self.output_dir.strip() or self.directory.strip()
        if not out_path:
            self.report({"ERROR"}, rpt_(ERR_NEED_OUTPUT_DIR))
            return {"CANCELLED"}
        sel = [o for o in (context.selected_objects or []) if o.type == "MESH" and not o.get(PANEL_TAG)]
        if not sel and context.active_object and context.active_object.type == "MESH":
            sel = [context.active_object]
        angles = [a.strip() for a in self.angles_csv.split(",") if a.strip()] or None
        s_angles = [a.strip() for a in self.sheet_angles_csv.split(",") if a.strip()] or None
        try:
            ref_imgs = json.loads(self.reference_images_json) if self.reference_images_json.strip() else None
            rec = tview.compare_turnaround_angles(
                context.scene, sel or None, angles=angles, reference_images=ref_imgs,
                sheet_image=self.sheet_image.strip() or None, sheet_angles=s_angles,
                render_mode=self.render_mode, layout=self.layout, resolution=self.resolution,
                output_dir=out_path, prefix=self.prefix.strip() or "turnaround",
            )
        except (RefusalError, ValueError, TypeError, RuntimeError, OSError, json.JSONDecodeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        if rec["min_iou"] is None:
            self.report({"INFO"}, rpt_("Exported turnaround sheets across {n} angles", n=len(rec["angles"])))
        elif rec.get("min_iou_basis") == "UNREGISTERED_BBOX_FIT":
            self.report({"INFO"}, rpt_("Turnaround compared across {n} angles (min fit IoU {iou}, unregistered)", n=len(rec["angles"]), iou=rec["min_iou"]))
        else:
            self.report({"INFO"}, rpt_("Turnaround compared across {n} angles (min IoU {iou})", n=len(rec["angles"]), iou=rec["min_iou"]))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_hair_turnaround_side_by_side, ANGELO_OT_hair_turnaround_compare)
