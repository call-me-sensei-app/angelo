# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform GPU modal 3D Surface & Part Painter (base-mesh raycast, cached segmentation, live swatch hotkeys)."""

import bpy
from bpy.props import EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils.bvhtree import BVHTree
import numpy as np

from ... import card_host
from ...refusal_codes import RefusalError
from ...ui_text import iface_, n_
from . import ops as peel_ops, surfaces as surf_mod

_MAX_HOVER_FACES = 16000


def _get_active_pbr_card():
    try:
        from ... import image_to_pbr_ui as i2ui
        return i2ui._active_i2pbr_card()
    except Exception:  # noqa: BLE001
        return None


def _point_in_active_card(area, mx, my):
    if area is not None and hasattr(card_host, "takes_input"):
        try:
            if card_host.takes_input(area.session_uid, mx, my):
                return True
        except Exception:  # noqa: BLE001
            pass
    st = getattr(card_host, "_active", None)
    plan = getattr(st, "plan", None) if st is not None else None
    rect = getattr(plan, "card", None) if plan is not None else None
    if not rect or len(rect) < 4:
        return False
    x0, y0, w, h = rect
    return (x0 <= mx <= x0 + w) and (y0 <= my <= y0 + h)


def _base_bvh(obj, bvh_cache):
    """Build or reuse a local-space BVHTree over base ``obj.data`` polygons (immune to modifier stacks)."""
    mesh = obj.data
    key = (obj.name, len(mesh.vertices), len(mesh.polygons))
    hit = bvh_cache.get(key)
    if hit is not None:
        return hit
    verts = [tuple(v.co) for v in mesh.vertices]
    polys = [tuple(p.vertices) for p in mesh.polygons]
    tree = BVHTree.FromPolygons(verts, polys)
    if len(bvh_cache) > 16:
        bvh_cache.clear()
    bvh_cache[key] = tree
    return tree


def _raycast_base_meshes(context, orig, direction, bvh_cache):
    """Raycast against base ``obj.data`` BVH of visible scene meshes so modifier stacks never mismatch polygon indices."""
    scene = context.scene
    best_dist = 1e30
    best_hit = (False, None, -1)
    for obj in scene.objects:
        if obj.type != "MESH" or obj.data is None or not obj.visible_get() or len(obj.data.polygons) == 0:
            continue
        try:
            inv = obj.matrix_world.inverted()
        except ValueError:
            continue
        local_orig = inv @ orig
        local_dir = (inv.to_3x3() @ direction).normalized()
        loc, _nrm, fi, _ld = _base_bvh(obj, bvh_cache).ray_cast(local_orig, local_dir)
        if loc is not None and fi is not None and 0 <= int(fi) < len(obj.data.polygons):
            world_loc = obj.matrix_world @ loc
            dist = (world_loc - orig).length
            if dist < best_dist:
                best_dist = dist
                best_hit = (True, obj, int(fi))
    return best_hit


def _matrix_key(obj):
    m = obj.matrix_world
    return tuple(round(float(m[r][c]), 4) for r in range(4) for c in range(4))


class ANGELO_OT_image_to_pbr_paint_surface(bpy.types.Operator):
    """Click 3D model surfaces or parts in the viewport to paint Photo Peel PBR swatches live."""

    bl_idname = "angelo.image_to_pbr_paint_surface"
    bl_label = "Photo Peel: Paint 3D Surfaces"
    bl_options = {"REGISTER", "UNDO"}

    swatch_name: StringProperty(name="Swatch", default="")
    paint_scope: EnumProperty(
        name="Scope",
        items=[("ONE_SURFACE", "One Surface", ""), ("WHOLE_PART", "Whole Part", "")],
        default="ONE_SURFACE",
    )
    fit_mode: EnumProperty(
        name="Fit",
        items=[("AUTO", "Auto", ""), ("FILL", "Fill", ""), ("REPEAT", "Repeat", ""), ("MODEL_UV", "Model UV", "")],
        default="AUTO",
    )
    repeats: FloatProperty(name="Repeats", default=1.0, min=0.05, max=64.0)
    turn_degrees: IntProperty(name="Turn", default=0, min=0, max=270)
    world_scale: FloatProperty(name="World Scale", default=1.0, min=0.05, max=100.0)
    crease_degrees: FloatProperty(name="Crease", default=25.0, min=1.0, max=179.0)

    def _get_seg(self, obj):
        key = (obj.name, len(obj.data.polygons), round(float(self.crease_degrees), 2), _matrix_key(obj))
        cached = self._seg_cache.get(key)
        if cached is not None:
            return cached
        verts_w, faces = peel_ops._extract_world_mesh_data(obj)
        seg = surf_mod.segment_mesh_surfaces(verts_w, faces, crease_degrees=float(self.crease_degrees))
        self._seg_cache.clear()
        self._seg_cache[key] = (verts_w, faces, seg)
        return verts_w, faces, seg

    def _update_hover(self, context, event):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return
        coord = (event.mouse_region_x, event.mouse_region_y)
        if coord[0] < 0 or coord[1] < 0 or coord[0] > region.width or coord[1] > region.height:
            self._clear_hover()
            return
        vec = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        orig = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        hit, obj, face_idx = _raycast_base_meshes(context, orig, vec, self._bvh_cache)
        if not hit or obj is None or face_idx < 0:
            self._clear_hover()
            return

        verts_w, faces, seg = self._get_seg(obj)
        sid = seg["face_to_surface"][face_idx]
        pid = seg["face_to_part"][face_idx]
        hover_key = (obj.name, sid if self.paint_scope == "ONE_SURFACE" else pid, self.paint_scope)
        if hover_key == self._last_hover_key:
            self._hover_obj = obj
            self._hover_face = face_idx
            return

        self._last_hover_key = hover_key
        self._hover_obj = obj
        self._hover_face = face_idx
        f_list = seg["surfaces"][sid]["face_indices"] if self.paint_scope == "ONE_SURFACE" else seg["parts"][pid]["face_indices"]
        self._hover_truncated = len(f_list) > _MAX_HOVER_FACES

        # Build world-space triangulated hover overlay with subtle normal push to prevent Z-fighting
        mesh = obj.data
        m3 = np.array(obj.matrix_world.to_3x3(), dtype=np.float64)
        tris = []
        for fi in f_list[:_MAX_HOVER_FACES]:
            poly = faces[fi]
            if len(poly) < 3:
                continue
            p0 = verts_w[poly[0]]
            n_loc = np.array(mesh.polygons[fi].normal, dtype=np.float64)
            n_w = m3 @ n_loc
            n_len = float(np.linalg.norm(n_w))
            if n_len > 1e-9:
                n_w /= n_len
            else:
                n_w = np.array([0.0, 0.0, 1.0], dtype=np.float64)
            dist = max(0.05, float(np.linalg.norm(p0 - np.array(orig, dtype=np.float64))))
            push = n_w * max(0.0005, dist * 0.0012)
            v0 = tuple((p0 + push).tolist())
            for k in range(1, len(poly) - 1):
                tris.append(v0)
                tris.append(tuple((verts_w[poly[k]] + push).tolist()))
                tris.append(tuple((verts_w[poly[k + 1]] + push).tolist()))
        self._hover_tris = tris

    def _clear_hover(self):
        self._hover_obj = None
        self._hover_face = -1
        self._hover_tris = []
        self._hover_truncated = False
        self._last_hover_key = None

    def _draw_3d_hover(self):
        if not self._hover_tris:
            return
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        try:
            sh = gpu.shader.from_builtin("UNIFORM_COLOR")
            sh.bind()
            sh.uniform_float("color", (0.28, 0.78, 1.0, 0.30))
            batch_for_shader(sh, "TRIS", {"pos": self._hover_tris}).draw(sh)
        finally:
            gpu.state.depth_mask_set(True)
            gpu.state.depth_test_set("NONE")
            gpu.state.blend_set("NONE")

    def _refresh_header(self, context):
        if context.area:
            trunc = " [preview clipped]" if getattr(self, "_hover_truncated", False) else ""
            context.area.header_text_set(iface_(n_(
                "Photo Peel Paint [{swatch}] | Scope: {scope} (Tab) | Fit: {fit} (F) | Turn: {turn}° (R) | "
                "Rep: {rep:.2f} ([ ]) | LMB: Paint | X/Alt+LMB: Clear | Shift+LMB: Pick | 1-9/,/.: Swatch | Esc: Done{trunc}"
            )).format(
                swatch=self.swatch_name or "-",
                scope=self.paint_scope,
                fit=self.fit_mode,
                turn=self.turn_degrees,
                rep=self.repeats,
                trunc=trunc,
            ))

    def _cycle_swatch(self, context, delta=0, index_1based=None):
        pal = peel_ops.load_palette(context.scene)
        names = list(pal.get("swatches", {}).keys())
        if not names:
            return
        if index_1based is not None:
            if 1 <= index_1based <= len(names):
                self.swatch_name = names[index_1based - 1]
        else:
            cur_i = names.index(self.swatch_name) if self.swatch_name in names else 0
            self.swatch_name = names[(cur_i + delta) % len(names)]
        pal["active_swatch"] = self.swatch_name
        peel_ops.save_palette(context.scene, pal)
        card = _get_active_pbr_card()
        if card is not None:
            card.active_swatch = self.swatch_name
            card_host.refresh(card.kind)
        self._refresh_header(context)

    def _stop(self, context):
        if getattr(self, "_draw_handle", None) is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._draw_handle, "WINDOW")
            except Exception:  # noqa: BLE001
                pass
            self._draw_handle = None
        area = getattr(self, "_area", None) or getattr(context, "area", None)
        if area is not None:
            try:
                area.header_text_set(None)
                area.tag_redraw()
            except Exception:  # noqa: BLE001
                pass
        if hasattr(self, "_seg_cache"):
            self._seg_cache.clear()
        if hasattr(self, "_bvh_cache"):
            self._bvh_cache.clear()
        self._clear_hover()

    def cancel(self, context):
        self._stop(context)

    def invoke(self, context, _event):
        pal = peel_ops.load_palette(context.scene)
        if not self.swatch_name:
            self.swatch_name = pal.get("active_swatch") or next(iter(pal.get("swatches", {})), "")
        if not self.swatch_name:
            self.report({"WARNING"}, iface_(n_("Extract at least one swatch in the Photo Peel tab first.")))
            return {"CANCELLED"}
        self._seg_cache = {}
        self._bvh_cache = {}
        self._clear_hover()
        try:
            from ... import connect_hero
            connect_hero._dismissed = True
            connect_hero.fade_out()
        except Exception:  # noqa: BLE001
            pass
        self._area = context.area
        self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_3d_hover, (), "WINDOW", "POST_VIEW")
        self._refresh_header(context)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _apply_click_paint(self, context, *, clear=False):
        if self._hover_obj is None or self._hover_face < 0:
            return
        try:
            verts_w, faces, seg = self._get_seg(self._hover_obj)
            res = peel_ops._op_paint_surface(
                context,
                {
                    "target_object": self._hover_obj.name,
                    "face_index": self._hover_face,
                    "swatch_name": self.swatch_name,
                    "paint_scope": self.paint_scope,
                    "fit_mode": self.fit_mode,
                    "repeats": float(self.repeats),
                    "turn_degrees": int(self.turn_degrees),
                    "world_scale": float(self.world_scale),
                    "crease_degrees": float(self.crease_degrees),
                    "clear": clear,
                },
                precomputed_seg=seg,
                precomputed_verts_faces=(verts_w, faces),
            )
            try:
                bpy.ops.ed.undo_push(message=f"Photo Peel {'Clear' if clear else 'Paint'} ({self.swatch_name})")
            except Exception:  # noqa: BLE001
                pass
            card = _get_active_pbr_card()
            if card is not None and not clear:
                card.last_painted_surface = (self._hover_obj.name, int(res.get("surface_id", -1)))
                card_host.refresh(card.kind)
            if context.area:
                context.area.tag_redraw()
        except (RefusalError, RuntimeError, ValueError) as exc:
            self.report({"WARNING"}, str(exc))

    def modal(self, context, event):
        try:
            # Allow viewport navigation, Undo/Redo, shading pie, Numpad views, and clicks outside the 3D region!
            if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"}:
                return {"PASS_THROUGH"}
            if event.type == "Z" and (event.ctrl or event.oskey):
                self._seg_cache.clear()
                self._bvh_cache.clear()
                self._clear_hover()
                return {"PASS_THROUGH"}
            if event.type in {"Z", "NUMPAD_1", "NUMPAD_3", "NUMPAD_7", "NUMPAD_5", "NUMPAD_PERIOD"} and event.value == "PRESS":
                return {"PASS_THROUGH"}

            if event.type == "ESC" and event.value == "PRESS":
                self._stop(context)
                return {"FINISHED"}
            if event.type == "RIGHTMOUSE" and event.value == "PRESS":
                if event.shift:
                    self._apply_click_paint(context, clear=True)
                    return {"RUNNING_MODAL"}
                self._stop(context)
                return {"FINISHED"}

            if event.type == "TAB" and event.value == "PRESS":
                self.paint_scope = "WHOLE_PART" if self.paint_scope == "ONE_SURFACE" else "ONE_SURFACE"
                self._last_hover_key = None
                self._update_hover(context, event)
                self._refresh_header(context)
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            if event.type == "F" and event.value == "PRESS":
                order = ("AUTO", "FILL", "REPEAT", "MODEL_UV")
                self.fit_mode = order[(order.index(self.fit_mode) + 1) % len(order)]
                self._refresh_header(context)
                return {"RUNNING_MODAL"}

            if event.type == "R" and event.value == "PRESS":
                self.turn_degrees = (int(self.turn_degrees) + 90) % 360
                self._refresh_header(context)
                return {"RUNNING_MODAL"}

            if event.type == "LEFT_BRACKET" and event.value == "PRESS":
                self.repeats = max(0.25, round(self.repeats * 0.8, 2))
                self._refresh_header(context)
                return {"RUNNING_MODAL"}

            if event.type == "RIGHT_BRACKET" and event.value == "PRESS":
                self.repeats = min(32.0, round(self.repeats * 1.25, 2))
                self._refresh_header(context)
                return {"RUNNING_MODAL"}

            if event.type == "X" and event.value == "PRESS":
                self._apply_click_paint(context, clear=True)
                return {"RUNNING_MODAL"}

            if event.type == "COMMA" and event.value == "PRESS":
                self._cycle_swatch(context, delta=-1)
                return {"RUNNING_MODAL"}
            if event.type == "PERIOD" and event.value == "PRESS":
                self._cycle_swatch(context, delta=1)
                return {"RUNNING_MODAL"}
            if event.type in {"ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE"} and event.value == "PRESS":
                idx_map = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "SIX": 6, "SEVEN": 7, "EIGHT": 8, "NINE": 9}
                self._cycle_swatch(context, index_1based=idx_map[event.type])
                return {"RUNNING_MODAL"}

            if event.type == "MOUSEMOVE":
                self._update_hover(context, event)
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                region = context.region
                if region is None or not (0 <= event.mouse_region_x <= region.width and 0 <= event.mouse_region_y <= region.height):
                    return {"PASS_THROUGH"}
                # Let clicks on an open overlay card pass through cleanly to card_host!
                if _point_in_active_card(context.area, event.mouse_region_x, event.mouse_region_y):
                    return {"PASS_THROUGH"}
                if self._hover_obj is None or self._hover_face < 0:
                    return {"PASS_THROUGH"}
                if event.shift:
                    fsw = peel_ops.read_face_swatches(self._hover_obj)
                    picked = fsw.get(self._hover_face)
                    if picked:
                        self.swatch_name = picked
                        pal = peel_ops.load_palette(context.scene)
                        if picked in pal.get("swatches", {}):
                            pal["active_swatch"] = picked
                            peel_ops.save_palette(context.scene, pal)
                        card = _get_active_pbr_card()
                        if card is not None:
                            card.active_swatch = picked
                            card_host.refresh(card.kind)
                        self._refresh_header(context)
                        self.report({"INFO"}, iface_(n_("Picked swatch '{swatch}'")).format(swatch=picked))
                    return {"RUNNING_MODAL"}
                self._apply_click_paint(context, clear=bool(event.alt))
                return {"RUNNING_MODAL"}

            return {"PASS_THROUGH"}
        except Exception:
            self._stop(context)
            raise
