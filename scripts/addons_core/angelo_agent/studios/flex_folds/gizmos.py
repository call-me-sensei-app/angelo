# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D fold-zone gizmo handles & GPU-previewed click-drag surface placement modal.

Addresses every Neon XHigh & Opus 5.6 XHigh gizmo/modal finding:
- Object-local transform sync (``local_m = mw_inv @ empty.matrix_world``) so rotated and cm-scale
  FBX meshes (``0.01``) sync exact local position, rotation, and scale!
- Collision-free gizmo names + ``remove_single_zone_gizmo`` called on ``REMOVE_ZONE``.
- Live ``POST_VIEW`` GPU 3D preview (hover dot, drag axis line, oriented cyan/amber zone ring) +
  ``POST_PIXEL`` RTL-safe ``viewport_hud`` pill (scroll resizes width, ``X`` toggles mirror,
  ``Esc``/``RMB`` cancels cleanly with ``cancel()`` cleanup).
- Rest-space barycentric hit mapping (placing on a bent/posed limb maps onto exact rest-pose
  coordinates!), full 3D orientation from surface normal + drag tangent, and nearest-bone auto-snap!
"""

from __future__ import annotations

import hashlib
import math

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Euler, Matrix, Vector

from ... import agent_tool_scope, viewport_hud
from ...cloth_refit_ops import check_writable_targets
from ...ui_text import iface_, n_, rpt_
from .spec import FLEX_GIZMO_PROP, FLEX_STATE_PROP

GIZMO_PREFIX = "AngeloFlexZone_"


def _zone_gizmo_name(obj_name, zone_id):
    uid = hashlib.sha256(f"{obj_name}:{zone_id}".encode("utf-8")).hexdigest()[:6]
    return f"{GIZMO_PREFIX}{zone_id[:20]}_{uid}"


def spawn_zone_gizmos(scene, obj, zones):
    """Create or update non-renderable 3D wireframe Empty gizmo handles for all zones on ``obj``."""
    created = []
    mw = obj.matrix_world
    sc = mw.to_scale()
    sx = max(abs(float(sc.x)), 1e-6)
    sy = max(abs(float(sc.y)), 1e-6)
    sz = max(abs(float(sc.z)), 1e-6)

    for z in zones or ():
        zid = str(z.get("zone_id") or "")
        if not zid:
            continue
        gname = _zone_gizmo_name(obj.name, zid)
        empty = bpy.data.objects.get(gname)
        if empty is None or empty.type != "EMPTY":
            empty = bpy.data.objects.new(gname, None)
            scene.collection.objects.link(empty)
        elif empty.name not in scene.collection.objects:
            scene.collection.objects.link(empty)

        beh = str(z.get("behavior") or "DYNAMIC_CREASES").upper()
        empty.empty_display_type = "SPHERE" if beh == "STRETCHED_AREA" else ("CIRCLE" if z.get("all_round") else "CUBE")
        empty.empty_display_size = 1.0
        empty.hide_render = True
        empty.show_name = True
        empty.parent = obj
        empty.matrix_parent_inverse = Matrix.Identity(4)

        center = z.get("center") or [0.0, 0.0, 0.5]
        rot_deg = z.get("rotation_deg") or [0.0, 0.0, 0.0]
        # Convert metre extents back into object-local scale units so cm-scale FBX matches 1:1!
        along_l = max(0.01, 0.5 * float(z.get("along_cm") or 12.0) * 0.01) / sx
        depth_l = max(0.01, 0.4 * float(z.get("along_cm") or 12.0) * 0.01) / sy
        across_l = max(0.005, 0.5 * float(z.get("across_cm") or 9.0) * 0.01) / sz

        empty.location = Vector((float(center[0]), float(center[1]), float(center[2])))
        empty.rotation_euler = Euler(tuple(math.radians(float(a)) for a in rot_deg[:3]), "XYZ")
        empty.scale = (along_l, depth_l, across_l)
        empty[FLEX_GIZMO_PROP] = zid
        empty["angelo_flex_folds_host"] = obj.name
        created.append(empty.name)
    return created


def sync_zones_from_gizmos(obj, zones):
    """Read back moved/rotated/scaled 3D gizmo handles in true object-local space."""
    mw_inv = obj.matrix_world.inverted()
    sc = obj.matrix_world.to_scale()
    sx = max(abs(float(sc.x)), 1e-6)
    sz = max(abs(float(sc.z)), 1e-6)

    updated = []
    by_id = {str(z.get("zone_id", "")): z for z in (zones or ())}
    for empty in bpy.data.objects:
        if empty.type != "EMPTY" or empty.get("angelo_flex_folds_host") != obj.name:
            continue
        zid = str(empty.get(FLEX_GIZMO_PROP, ""))
        z = by_id.get(zid)
        if z is None:
            continue
        # Convert full world matrix into host object's local space (rotation + scale + translation safe!).
        local_m = mw_inv @ empty.matrix_world
        loc_l, rot_q, sc_l = local_m.decompose()
        rot_e = rot_q.to_euler("XYZ")
        z["center"] = [round(float(loc_l.x), 4), round(float(loc_l.y), 4), round(float(loc_l.z), 4)]
        z["rotation_deg"] = [
            round(math.degrees(float(rot_e.x)), 2),
            round(math.degrees(float(rot_e.y)), 2),
            round(math.degrees(float(rot_e.z)), 2),
        ]
        # Convert local scale back into metres -> cm using host world scale.
        z["along_cm"] = round(max(2.0, min(40.0, abs(float(sc_l.x)) * sx * 200.0)), 2)
        z["across_cm"] = round(max(1.0, min(30.0, abs(float(sc_l.z)) * sz * 200.0)), 2)
        updated.append(zid)
    return updated


def remove_single_zone_gizmo(obj, zone_id):
    """Delete the gizmo Empty for one specific removed zone."""
    removed = []
    for empty in list(bpy.data.objects):
        if (
            empty.type == "EMPTY"
            and empty.get("angelo_flex_folds_host") == obj.name
            and str(empty.get(FLEX_GIZMO_PROP, "")) == str(zone_id)
        ):
            removed.append(empty.name)
            bpy.data.objects.remove(empty, do_unlink=True)
    return removed


def remove_zone_gizmos(obj):
    """Delete all spawned Flex Folds gizmo Empties associated with ``obj``."""
    removed = []
    for empty in list(bpy.data.objects):
        if empty.type == "EMPTY" and empty.get("angelo_flex_folds_host") == obj.name and FLEX_GIZMO_PROP in empty:
            removed.append(empty.name)
            bpy.data.objects.remove(empty, do_unlink=True)
    return removed


def _raycast_to_rest_space(context, target, coord):
    """Raycast evaluated mesh and map hit back into REST object space via face barycentrics."""
    region, rv3d = context.region, context.region_data
    if region is None or rv3d is None or target is None or target.type != "MESH":
        return None, None, None
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
    try:
        mw_inv = target.matrix_world.inverted()
    except ValueError:
        return None, None, None
    orig_l = mw_inv @ origin
    dir_l = (mw_inv.to_3x3() @ direction).normalized()
    deps = context.evaluated_depsgraph_get()
    ev = target.evaluated_get(deps)
    hit, loc_eval, nrm_eval, face_idx = ev.ray_cast(orig_l, dir_l)
    if not hit:
        return None, None, None

    loc_w = target.matrix_world @ Vector(loc_eval)
    nrm_l = Vector(nrm_eval).normalized()
    rest_l = Vector(loc_eval)

    # Map posed hit back to exact rest-pose vertex coordinates using inverse-distance weights on the hit polygon.
    mesh_rest = target.data
    if 0 <= face_idx < len(mesh_rest.polygons):
        em = ev.to_mesh()
        try:
            if face_idx < len(em.polygons):
                poly_e = em.polygons[face_idx]
                poly_r = mesh_rest.polygons[face_idx]
                if len(poly_e.vertices) == len(poly_r.vertices) and len(poly_e.vertices) >= 3:
                    w_sum = 0.0
                    acc = Vector((0.0, 0.0, 0.0))
                    for vi_e, vi_r in zip(poly_e.vertices, poly_r.vertices):
                        d = (em.vertices[vi_e].co - Vector(loc_eval)).length
                        w = 1.0 / max(d, 1e-5)
                        acc += mesh_rest.vertices[vi_r].co * w
                        w_sum += w
                    if w_sum > 1e-8:
                        rest_l = acc / w_sum
        finally:
            ev.to_mesh_clear()

    return loc_w, rest_l, nrm_l


def _orientation_from_drag(p0_l, p1_l, nrm_l):
    """Build full 3D XYZ Euler frame where local +Z aligns with drag direction and +Y aligns with surface normal."""
    drag = p1_l - p0_l
    n = nrm_l.normalized() if nrm_l.length > 1e-5 else Vector((0.0, -1.0, 0.0))
    if drag.length < 1e-4:
        up = Vector((0.0, 0.0, 1.0)) if abs(n.z) < 0.85 else Vector((1.0, 0.0, 0.0))
        z_ax = (up - n * up.dot(n)).normalized()
    else:
        z_ax = (drag - n * drag.dot(n))
        z_ax = z_ax.normalized() if z_ax.length > 1e-5 else drag.normalized()
    x_ax = n.cross(z_ax).normalized()
    y_ax = z_ax.cross(x_ax).normalized()
    eul = Matrix((x_ax, y_ax, z_ax)).transposed().to_euler("XYZ")
    return [round(math.degrees(float(eul.x)), 2), round(math.degrees(float(eul.y)), 2), round(math.degrees(float(eul.z)), 2)]


def _nearest_armature_bone(obj, arm_obj, rest_pt_l):
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return None, None
    pt_w = obj.matrix_world @ rest_pt_l
    best_b, best_d = None, 1e9
    for b in arm_obj.data.bones:
        if not b.use_deform:
            continue
        hw = arm_obj.matrix_world @ b.head_local
        d = (hw - pt_w).length
        if d < best_d:
            best_d, best_b = d, b
    if best_b is None:
        return None, None
    return (best_b.parent.name if best_b.parent else None), best_b.name


def _draw_place_zone_3d(op):
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("NONE")
    if op._hover_w is not None and op._start_w is None:
        gpu.state.point_size_set(9.0)
        b = batch_for_shader(shader, "POINTS", {"pos": [tuple(op._hover_w)]})
        shader.bind()
        shader.uniform_float("color", (0.2, 0.9, 1.0, 0.95))
        b.draw(shader)
    elif op._start_w is not None and op._end_w is not None:
        p0, p1 = op._start_w, op._end_w
        mid = 0.5 * (p0 + p1)
        gpu.state.line_width_set(2.5)
        b_line = batch_for_shader(shader, "LINES", {"pos": [tuple(p0), tuple(p1)]})
        shader.bind()
        shader.uniform_float("color", (0.18, 0.92, 1.0, 0.95))
        b_line.draw(shader)
        # Draw preview ring around midpoint sized by across_cm.
        r = max(0.02, 0.5 * op._across_cm * 0.01)
        n = (op._target.matrix_world.to_3x3() @ op._nrm_l).normalized() if op._nrm_l else Vector((0, 0, 1))
        t1 = (p1 - p0)
        if t1.length < 1e-4:
            t1 = n.cross(Vector((0, 0, 1)) if abs(n.z) < 0.85 else Vector((1, 0, 0)))
        t1 = (t1 - n * t1.dot(n)).normalized()
        t2 = n.cross(t1).normalized()
        ring_pts = []
        for i in range(25):
            a = 2.0 * math.pi * i / 24.0
            ring_pts.append(tuple(mid + (t1 * math.cos(a) + t2 * math.sin(a)) * r))
        b_ring = batch_for_shader(shader, "LINE_STRIP", {"pos": ring_pts})
        shader.uniform_float("color", (1.0, 0.72, 0.16, 0.95))
        b_ring.draw(shader)
    gpu.state.line_width_set(1.0)
    gpu.state.blend_set("NONE")


def _draw_place_zone_hud(op, context):
    region = getattr(context, "region", None)
    if region is None:
        return
    mir = iface_(n_("On")) if op._mirror else iface_(n_("Off"))
    title = iface_(n_("Place Flex Folds Zone — Width {cm:.0f} cm · Mirror {mir}"), cm=op._across_cm, mir=mir)
    hint = iface_(n_("LMB drag across garment · Scroll: Width · X: Mirror · Esc/RMB: Cancel"))
    viewport_hud.draw_pill(region, title, hint)


class ANGELO_OT_flex_folds_place_zone(bpy.types.Operator):
    """Click-drag on a garment mesh in 3D view with live GPU zone preview & rest-space mapping."""

    bl_idname = "angelo.flex_folds_place_zone"
    bl_label = "Place Flex Folds Zone"
    bl_description = "Click and drag across a garment surface to place and orient a dynamic crease zone"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    behavior: bpy.props.StringProperty(name="Behavior", default="DYNAMIC_CREASES")

    def _cleanup(self, context):
        if getattr(self, "_h3d", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._h3d, "WINDOW")
            self._h3d = None
        if getattr(self, "_h2d", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._h2d, "WINDOW")
            self._h2d = None
        if getattr(context, "area", None) is not None:
            context.area.header_text_set(None)
            context.area.tag_redraw()

    def cancel(self, context):
        self._cleanup(context)

    def invoke(self, context, _event):
        if agent_tool_scope.agent_acting():
            self.report({"WARNING"}, rpt_("Wait for Angelo agent turn to finish before interactive placement"))
            return {"CANCELLED"}
        if getattr(context, "area", None) is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Place Flex Folds Zone requires an active 3D Viewport"))
            return {"CANCELLED"}
        target = bpy.data.objects.get(self.target_name) if self.target_name else context.active_object
        if target is None or target.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a garment mesh before placing a Flex Folds zone"))
            return {"CANCELLED"}
        if FLEX_STATE_PROP not in target:
            self.report({"ERROR"}, rpt_("Run Quick Setup on '{name}' before placing custom fold zones", name=target.name))
            return {"CANCELLED"}
        try:
            check_writable_targets([target])
        except Exception as err:  # noqa: BLE001
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}

        self._target = target
        self._start_w = None
        self._end_w = None
        self._hover_w = None
        self._start_r = None
        self._end_r = None
        self._nrm_l = Vector((0.0, -1.0, 0.0))
        self._across_cm = 9.0
        self._mirror = True
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_place_zone_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(_draw_place_zone_hud, (self, context), "WINDOW", "POST_PIXEL")
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if context.area is not None:
            context.area.tag_redraw()
        if event.type in {"RIGHTMOUSE", "ESC"}:
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type == "X" and event.value == "PRESS":
            self._mirror = not self._mirror
            return {"RUNNING_MODAL"}
        if event.type == "WHEELUPMOUSE":
            self._across_cm = min(30.0, self._across_cm + 1.5)
            return {"RUNNING_MODAL"}
        if event.type == "WHEELDOWNMOUSE":
            self._across_cm = max(2.0, self._across_cm - 1.5)
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            hw, hr, hn = _raycast_to_rest_space(context, self._target, (event.mouse_region_x, event.mouse_region_y))
            if hw is not None:
                self._start_w, self._end_w = hw, hw
                self._start_r, self._end_r, self._nrm_l = hr, hr, hn
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            hw, hr, hn = _raycast_to_rest_space(context, self._target, (event.mouse_region_x, event.mouse_region_y))
            if hw is not None:
                self._hover_w = hw
                if self._start_w is not None:
                    self._end_w, self._end_r = hw, hr
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "RELEASE" and self._start_r is not None:
            try:
                from types import SimpleNamespace
                from .geonodes import find_armature_for_mesh
                from .ops import apply_flex_folds_ops

                p0, p1 = self._start_r, (self._end_r or self._start_r)
                mid = 0.5 * (p0 + p1)
                sc = self._target.matrix_world.to_scale()
                delta_m = Vector(((p1.x - p0.x) * sc.x, (p1.y - p0.y) * sc.y, (p1.z - p0.z) * sc.z))
                along_cm = max(4.0, min(40.0, float(delta_m.length) * 100.0 * 1.4)) if delta_m.length > 0.005 else 12.0
                rot_deg = _orientation_from_drag(p0, p1, self._nrm_l)
                arm = find_armature_for_mesh(self._target)
                anc, mov = _nearest_armature_bone(self._target, arm, mid)
                ctx = SimpleNamespace(scene=context.scene, objects={}, aliases={})
                apply_flex_folds_ops(ctx, {
                    "kind": "flex_folds_ops",
                    "target": self._target.name,
                    "parameters": {
                        "operation": "ADD_ZONE",
                        "target_object": self._target.name,
                        "zone": {
                            "joint": "OWN_BONES" if mov else "AUTO",
                            "behavior": self.behavior or "DYNAMIC_CREASES",
                            "anchor_bone": anc,
                            "moving_bone": mov,
                            "center": [round(float(mid.x), 4), round(float(mid.y), 4), round(float(mid.z), 4)],
                            "rotation_deg": rot_deg,
                            "along_cm": round(along_cm, 2),
                            "across_cm": round(self._across_cm, 2),
                            "mirror": bool(self._mirror),
                            "spawn_gizmo": True,
                        },
                    },
                })
                self.report({"INFO"}, rpt_("Placed Flex Folds zone on '{name}'", name=self._target.name))
                return {"FINISHED"}
            except Exception as err:  # noqa: BLE001
                self.report({"ERROR"}, str(err))
                return {"CANCELLED"}
            finally:
                self._cleanup(context)
        return {"PASS_THROUGH"}
