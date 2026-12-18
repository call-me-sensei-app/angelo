# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Volume Builder SDF, Parametric Array, Real-World Map Size UV & 2.5D Snap operators and UI."""

import contextlib

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    live_windows,
    parametric_array_engine as arr_eng,
    volume_array_card as card_mod,
    volume_sdf_engine as sdf_eng,
)
from .display_text import operator_reason
from .ui_text import iface_, n_, plural_, rpt_
from .volume_array_spec import ARRAY_MODES, SDF_OPERATIONS, SNAP_PLANES

TITLE = n_("Volume, Array & Metric UV")
WHY = n_("Smooth volume booleans, grid/radial/spline/spiral arrays, real-world UV scale, and 2.5D snap")
GLYPH = "volume_array"

_MSG_NEED_MESH = n_("Select a mesh object in the 3D view.")
_MSG_NEED_OTHER = n_("Select a second mesh object as the 2.5D snap surface.")
_MSG_LINKED = n_("Cannot modify a linked scene or object.")
_MSG_SDF_DONE = n_("Built Volume SDF ({faces} faces, {backend}).")
_MSG_ARRAY_DONE = n_("Built {mode} Parametric Array ({count} instances).")
_MSG_RW_ON = n_("Enabled Real-World Map Size UV ({tile:.2f} m default).")
_MSG_RW_OFF = n_("Disabled Real-World Map Size UV scene default.")
_MSG_SNAP_DONE = n_("Snapped {obj} in 2.5D ({plane}).")
_MSG_RETOPO_STARTED = n_("Click 4 dots on the SDF mesh to draw clean quads (M: Mirror, R: Relax, Enter: Finish).")
_MSG_RETOPO_FAILED = n_("Manual Retopo requires a 3D Viewport.")


def _is_linked(datablock):
    return (
        datablock is not None
        and (getattr(datablock, "library", None) is not None or getattr(datablock, "override_library", None) is not None)
    )


def _ensure_metric_box_uv(target):
    """Auto-create a clean box-projected UVMap when an SDF/remeshed target (Object or Mesh) has no UV layer yet."""
    arr_eng.ensure_metric_box_uv(target)


def _detect_all_targets(view_layer):
    if view_layer is None:
        return None, None, [], None
    active = getattr(view_layer.objects, "active", None)
    mesh = active if (active and active.type == "MESH") else None
    extra_meshes = []
    curve = None
    for obj in view_layer.objects.selected:
        if mesh is None and obj.type == "MESH":
            mesh = obj
        elif obj != mesh and obj.type == "MESH":
            extra_meshes.append(obj)
        elif obj != mesh and obj.type == "CURVE" and curve is None:
            curve = obj
    other = extra_meshes[0] if extra_meshes else curve
    return mesh, other, extra_meshes, curve


def _detect_targets(view_layer):
    mesh, other, _extra, _curve = _detect_all_targets(view_layer)
    return mesh, other


class _VolumeArraySource:
    """Undo-safe adapter binding ``VolumeArrayCard`` to the card's bound scene via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def snapshot(self):
        _window, scene, vl = self._scene_and_layer()
        mesh, other, extra_meshes, curve = _detect_all_targets(vl)
        tracked = [o for o in ([mesh] + extra_meshes + ([curve] if curve else [])) if o is not None]
        rw_on, rw_tile = arr_eng.get_real_world_map_size_state(scene)
        return card_mod.Snapshot(
            mesh_name=mesh.name if mesh else "",
            other_name=other.name if other else "",
            other_type=other.type if other else "",
            operand_names=tuple(o.name for o in extra_meshes),
            curve_name=curve.name if curve else "",
            real_world_uv_enabled=rw_on,
            real_world_tile_m=rw_tile,
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
        )

    def apply(self, action, options, host=None):
        window, scene, vl = self._scene_and_layer(host)
        if scene is None or vl is None:
            return False, "error", iface_(card_scene.SCENE_GONE), ""
        if _is_linked(scene):
            return False, "error", iface_(_MSG_LINKED), ""
        mesh, _other, extra_meshes, curve = _detect_all_targets(vl)
        opts = options or {}

        if action == "toggle_real_world_uv":
            cur_on, cur_tile = arr_eng.get_real_world_map_size_state(scene)
            new_on, tile = arr_eng.set_real_world_map_size_state(scene, not cur_on, tile_size_m=cur_tile)
            if new_on and mesh is not None and not (_is_linked(mesh) or _is_linked(mesh.data)):
                _ensure_metric_box_uv(mesh)
                arr_eng.apply_real_world_uv_scale(mesh, tile_size_m=tile, per_island=True)
            bpy.ops.ed.undo_push(message="Toggle Real-World Map Size UV")  # i18n: Blender undo step label
            msg = iface_(_MSG_RW_ON).format(tile=tile) if new_on else iface_(_MSG_RW_OFF)
            return True, "success", msg, ""

        if mesh is None:
            return False, "error", iface_(_MSG_NEED_MESH), ""
        if _is_linked(mesh) or (action != "snap_25d" and _is_linked(mesh.data)):
            return False, "error", iface_(_MSG_LINKED), ""

        try:
            if action == "build_sdf":
                voxel_size = float(opts.get("voxel_size", 0.025))
                smooth_iters = int(opts.get("smooth_iters", 2))
                dilate_mm = float(opts.get("dilate_mm", 0.0))
                bake = bool(opts.get("bake_mesh", not bool(opts.get("sdf_live", False))))
                res = sdf_eng.build_volume_sdf(
                    scene, mesh, operands=extra_meshes, operation=opts.get("sdf_op", "UNION"),
                    voxel_size=voxel_size, smooth_iters=smooth_iters, dilate_mm=dilate_mm,
                    bake_mesh=bake, view_layer=vl,
                )
                bpy.ops.ed.undo_push(message="Volume SDF Build")  # i18n: Blender undo step label
                backend_lbl = card_mod.sdf_backend_label(res["backend"])
                return True, "success", iface_(_MSG_SDF_DONE).format(faces=res["faces"], backend=backend_lbl), ""
            if action == "retopo_handoff":
                outer = {"window": window} if window is not None else {}
                area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
                if area is not None:
                    outer["area"] = area
                inner = {"scene": scene, "view_layer": vl, "active_object": mesh, "object": mesh}
                with contextlib.ExitStack() as stack:
                    stack.enter_context(bpy.context.temp_override(**outer))
                    stack.enter_context(bpy.context.temp_override(**inner))
                    res = bpy.ops.angelo.retopo_surface_draw("INVOKE_DEFAULT")
                if res & {"RUNNING_MODAL", "FINISHED"}:
                    return True, "info", iface_(_MSG_RETOPO_STARTED), ""
                return False, "error", iface_(_MSG_RETOPO_FAILED), ""
            if action == "build_array":
                mode = opts.get("array_mode", "RADIAL")
                count = max(1, min(256, int(opts.get("array_count", 8))))
                radius = float(opts.get("array_radius", 1.5))
                spacing = tuple(opts.get("array_spacing") or (radius, radius, radius))
                if bool(opts.get("non_destructive", True)):
                    res = arr_eng.build_parametric_array_geonodes(
                        mesh, mode=mode, count=count, spacing=spacing, radius=radius, curve_obj=curve,
                    )
                else:
                    res = arr_eng.build_parametric_array_bmesh(
                        mesh, mode=mode, count=count, spacing=spacing, radius=radius, curve_obj=curve,
                    )
                bpy.ops.ed.undo_push(message=f"Parametric Array {mode}")  # i18n: Blender undo step label
                mode_lbl = card_mod.array_mode_label(mode)
                return True, "success", iface_(_MSG_ARRAY_DONE).format(mode=mode_lbl, count=res["instance_count"]), ""
            if action in ("uv_1m", "uv_05m"):
                tile = 1.0 if action == "uv_1m" else 0.5
                _ensure_metric_box_uv(mesh)
                res = arr_eng.apply_real_world_uv_scale(mesh, tile_size_m=tile, per_island=True)
                arr_eng.set_real_world_map_size_state(scene, True, tile_size_m=tile)
                bpy.ops.ed.undo_push(message="Real-World Metric UV")  # i18n: Blender undo step label
                return True, "success", plural_(
                    int(res["islands_scaled"]),
                    "Scaled {count} UV island to {tile:.2f} m/UV.",
                    "Scaled {count} UV islands to {tile:.2f} m/UV.",
                    tile=tile,
                ), ""
            if action == "snap_25d":
                snap_target = extra_meshes[0] if extra_meshes else None
                if snap_target is None:
                    return False, "error", iface_(_MSG_NEED_OTHER), ""
                plane = opts.get("snap_plane", "XY")
                arr_eng.snap_object_25d(mesh, snap_target, lock_plane=plane, view_layer=vl)
                bpy.ops.ed.undo_push(message=f"Snap 2.5D {plane}")  # i18n: Blender undo step label
                plane_lbl = card_mod.snap_plane_label(plane)
                return True, "success", iface_(_MSG_SNAP_DONE).format(obj=mesh.name, plane=plane_lbl), ""
        except (ValueError, TypeError, ReferenceError, RuntimeError) as exc:
            return False, "error", operator_reason(exc), ""
        return False, "error", str(action), ""


class ANGELO_OT_volume_sdf_build(bpy.types.Operator):
    """Run Volume Builder SDF CSG, smoothing, and dilate/erode on the active mesh"""

    bl_idname = "angelo.volume_sdf_build"
    bl_label = "Volume Builder SDF"
    bl_description = "Run Volume Builder SDF CSG, smoothing, and dilate/erode on the active mesh"
    bl_options = {"REGISTER", "UNDO"}

    operation: bpy.props.EnumProperty(name="Operation", items=[(o, o.title(), "") for o in SDF_OPERATIONS], default="UNION")
    voxel_size: bpy.props.FloatProperty(name="Voxel Size", default=0.025, min=0.00005, max=0.5, precision=5)
    smooth_iters: bpy.props.IntProperty(name="Smooth Iterations", default=2, min=0, max=16)
    dilate_mm: bpy.props.FloatProperty(name="Dilate/Erode (mm)", default=0.0, min=-50.0, max=50.0)
    bake_mesh: bpy.props.BoolProperty(name="Bake Mesh", default=True)

    def execute(self, context):
        mesh, _other, extra_meshes, _curve = _detect_all_targets(context.view_layer)
        if _is_linked(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        if mesh is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_MESH))
            return {"CANCELLED"}
        if _is_linked(mesh) or _is_linked(mesh.data):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        res = sdf_eng.build_volume_sdf(
            context.scene, mesh, operands=extra_meshes, operation=self.operation,
            voxel_size=self.voxel_size, smooth_iters=self.smooth_iters, dilate_mm=self.dilate_mm,
            bake_mesh=self.bake_mesh, view_layer=context.view_layer,
        )
        backend_lbl = card_mod.sdf_backend_label(res["backend"])
        self.report({"INFO"}, rpt_(_MSG_SDF_DONE).format(faces=res["faces"], backend=backend_lbl))
        return {"FINISHED"}


class ANGELO_OT_parametric_array_build(bpy.types.Operator):
    """Build a Grid, Radial, Spline, or Phyllotaxis Parametric Array from the active mesh"""

    bl_idname = "angelo.parametric_array_build"
    bl_label = "Parametric Array"
    bl_description = "Build a live Geometry Nodes or baked Grid, Radial, Spline, or Phyllotaxis Parametric Array"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(name="Mode", items=[(m, m.title(), "") for m in ARRAY_MODES], default="RADIAL")
    count: bpy.props.IntProperty(name="Count", default=8, min=1, max=256)
    radius: bpy.props.FloatProperty(name="Radius", default=1.5, min=0.0005, max=100.0, precision=4)
    seed: bpy.props.IntProperty(name="Seed", default=42, min=0, max=999999)
    non_destructive: bpy.props.BoolProperty(name="Non-Destructive Instances", default=False)

    def execute(self, context):
        if _is_linked(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        mesh, _other, _extra, curve = _detect_all_targets(context.view_layer)
        if mesh is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_MESH))
            return {"CANCELLED"}
        if _is_linked(mesh) or _is_linked(mesh.data):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        if self.non_destructive:
            res = arr_eng.build_parametric_array_geonodes(
                mesh, mode=self.mode, count=self.count, radius=self.radius, seed=self.seed, curve_obj=curve,
            )
        else:
            res = arr_eng.build_parametric_array_bmesh(
                mesh, mode=self.mode, count=self.count, radius=self.radius, seed=self.seed, curve_obj=curve,
            )
        mode_lbl = card_mod.array_mode_label(self.mode)
        self.report({"INFO"}, rpt_(_MSG_ARRAY_DONE).format(mode=mode_lbl, count=res["instance_count"]))
        return {"FINISHED"}


class ANGELO_OT_uv_real_world_scale(bpy.types.Operator):
    """Scale UV islands to exact 1:1 Real-World Map Size (meters per UV unit)"""

    bl_idname = "angelo.uv_real_world_scale"
    bl_label = "Real-World Map Size UV"
    bl_description = "Auto-project missing UVs and scale islands to exact 1:1 Real-World Map Size"
    bl_options = {"REGISTER", "UNDO"}

    tile_size_m: bpy.props.FloatProperty(name="Tile Size (m)", default=1.0, min=0.01, max=100.0)
    per_island: bpy.props.BoolProperty(name="Per Island", default=True)

    def execute(self, context):
        if _is_linked(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        mesh, _ = _detect_targets(context.view_layer)
        if mesh is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_MESH))
            return {"CANCELLED"}
        if _is_linked(mesh) or _is_linked(mesh.data):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        try:
            _ensure_metric_box_uv(mesh)
            res = arr_eng.apply_real_world_uv_scale(mesh, tile_size_m=self.tile_size_m, per_island=self.per_island)
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, plural_(
            int(res["islands_scaled"]),
            "Scaled {count} UV island to {tile:.2f} m/UV.",
            "Scaled {count} UV islands to {tile:.2f} m/UV.",
            tile=self.tile_size_m,
        ))
        return {"FINISHED"}


class ANGELO_OT_snap_25d(bpy.types.Operator):
    """Snap active object to second selected mesh in 2.5D, preserving the locked work-plane axis"""

    bl_idname = "angelo.snap_25d"
    bl_label = "2.5D Surface Snap"
    bl_description = "Snap the active object onto the second selected mesh while locking the third axis"
    bl_options = {"REGISTER", "UNDO"}

    lock_plane: bpy.props.EnumProperty(name="Plane", items=[(p, p, "") for p in SNAP_PLANES], default="XY")

    def execute(self, context):
        if _is_linked(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        mesh, _other, extra_meshes, _curve = _detect_all_targets(context.view_layer)
        snap_target = extra_meshes[0] if extra_meshes else None
        if mesh is None or snap_target is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_OTHER))
            return {"CANCELLED"}
        if _is_linked(mesh):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        arr_eng.snap_object_25d(mesh, snap_target, lock_plane=self.lock_plane, view_layer=context.view_layer)
        plane_lbl = card_mod.snap_plane_label(self.lock_plane)
        self.report({"INFO"}, rpt_(_MSG_SNAP_DONE).format(obj=mesh.name, plane=plane_lbl))
        return {"FINISHED"}


class ANGELO_OT_volume_array_card(bpy.types.Operator):
    """Open the Angelo Volume Builder SDF, Parametric Array & Metric UV card"""

    bl_idname = "angelo.volume_array_card"
    bl_label = "Volume, Array & Metric UV"
    bl_description = "Open the Volume Builder SDF, Parametric Array, Metric UV, and 2.5D Snap corner card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            mesh, other = _detect_targets(scope.view_layer())
            scope.take([o for o in (mesh, other) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _VolumeArraySource(scope)
        card = card_mod.VolumeArrayCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_volume_sdf_build,
    ANGELO_OT_parametric_array_build,
    ANGELO_OT_uv_real_world_scale,
    ANGELO_OT_snap_25d,
    ANGELO_OT_volume_array_card,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "volume_array", TITLE, WHY, glyph=GLYPH, order=63,
        operator="angelo.volume_array_card", owner="volume_array_ui", opens="card",
        keywords=("sdf", "boolean", "voxel", "volume", "array", "radial", "spline", "phyllotaxis", "cloner", "metric uv", "2.5d", "snap"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("volume_array")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
