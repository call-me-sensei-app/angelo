# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real-time 3D multi-channel PBR painterly viewport brush operator (HUD, hotkeys, Undo & batch re-exports)."""

import json
import math
import time

import bpy
from mathutils import Vector

from . import input_policy
from .pbr_bake_maps import ensure_uv_map, load_image_hw4, load_pbr_stack, save_image_data, save_pbr_stack
from .pbr_udim_stream import udim_tile_for_uv
from .studios.pbr_paint_v2 import stroke_exec as _exec
from .studios.pbr_paint_v2.brush_dynamics import generate_stroke_dabs
from .studios.pbr_paint_v2.brush_library import load_scene_brush_library, load_tip_mip_set
from .studios.pbr_paint_v2.brush_spec import resolve_brush_config
from .studios.pbr_paint_v2.stroke_session import PbrStrokeSession, _GLOBAL_GEO_TILE_CACHE
from .studios.pbr_paint_v2.viewport_hud import PbrBrushViewportHUD, PulledStringSmoother, format_brush_header
from .ui_text import iface_

project_world_points_to_uvs = _exec.project_world_points_to_uvs
project_world_points_surface = _exec.project_world_points_surface
paint_painterly_stroke = _exec.paint_painterly_stroke
dab_multichannel_uvs = _exec.dab_multichannel_uvs

_DIGIT_KEYS = {
    "ONE": 0.1, "TWO": 0.2, "THREE": 0.3, "FOUR": 0.4, "FIVE": 0.5,
    "SIX": 0.6, "SEVEN": 0.7, "EIGHT": 0.8, "NINE": 0.9, "ZERO": 1.0,
}


def _in_viewport_region(context, event):
    area, region = getattr(context, "area", None), getattr(context, "region", None)
    if region is None:
        return False
    if (area is not None and hasattr(area, "regions") and hasattr(region, "x")
            and hasattr(region, "session_uid") and hasattr(event, "mouse_x")):
        return bool(input_policy.over_region(event, area, region))
    return (0 <= getattr(event, "mouse_region_x", -1) <= region.width) and (0 <= getattr(event, "mouse_region_y", -1) <= region.height)


class ANGELO_OT_pbr_brush_paint(bpy.types.Operator):
    """Interactive 3D viewport painterly PBR brush with live cursor HUD, radial size/flow, erase/mask & Undo."""
    bl_idname = "angelo.pbr_brush_paint"
    bl_label = "Angelo 3D PBR Brush Paint"
    bl_description = "Interactive 3D viewport painterly PBR brush with live cursor HUD, radial size and flow, erase and mask, and Undo"
    bl_options = {"REGISTER"}

    layer_name: bpy.props.StringProperty(default="Paint_01")
    brush_radius: bpy.props.FloatProperty(default=0.06, min=0.005, max=0.5)
    brush_hardness: bpy.props.FloatProperty(default=0.55, min=0.0, max=0.99)
    brush_flow: bpy.props.FloatProperty(default=0.75, min=0.01, max=1.0)
    brush_opacity: bpy.props.FloatProperty(default=1.0, min=0.01, max=1.0)
    roughness: bpy.props.FloatProperty(default=0.35, min=0.0, max=1.0)
    metallic: bpy.props.FloatProperty(default=0.0, min=0.0, max=1.0)
    height_offset: bpy.props.FloatProperty(default=0.15, min=-1.0, max=1.0)
    mirror_x: bpy.props.BoolProperty(default=False)
    paint_target: bpy.props.EnumProperty(
        items=(("CHANNELS", "Paint", ""), ("ERASE", "Erase", ""), ("MASK", "Mask", "")), default="CHANNELS",
    )
    channels: bpy.props.EnumProperty(
        items=(("ALL", "All PBR", ""), ("COLOR", "Color Only", ""), ("RMH", "RMH Only", "")), default="ALL",
    )
    radius_space: bpy.props.EnumProperty(
        items=(("UV", "UV", ""), ("SCENE", "Scene", "")), default="UV",
    )
    stencil: bpy.props.StringProperty(default="ROUND_SOFT")
    brush_preset: bpy.props.StringProperty(default="")
    brush_json: bpy.props.StringProperty(default="")
    smoothing_px: bpy.props.FloatProperty(default=0.0, min=0.0, max=64.0)
    fg_color: bpy.props.FloatVectorProperty(size=4, default=(0.85, 0.35, 0.25, 1.0), min=0.0, max=1.0)
    bg_color: bpy.props.FloatVectorProperty(size=4, default=(0.12, 0.35, 0.42, 1.0), min=0.0, max=1.0)

    def _p(self, name, default):
        v = getattr(self, name, default)
        return default if v is None else v

    def _to_world_tuple(self, obj, pt):
        try:
            wpt = obj.matrix_world @ Vector(pt)
            return (float(wpt.x), float(wpt.y), float(wpt.z))
        except Exception:
            return pt

    def _raycast_screen_pt(self, context, obj, sx, sy):
        from bpy_extras import view3d_utils
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return None
        ray_orig = view3d_utils.region_2d_to_origin_3d(region, rv3d, (sx, sy))
        ray_dir = view3d_utils.region_2d_to_vector_3d(region, rv3d, (sx, sy))
        inv_mw = obj.matrix_world.inverted()
        o_loc = inv_mw @ ray_orig
        d_loc = (inv_mw.to_3x3() @ ray_dir).normalized()
        ok, hit_loc, hit_nrm, _fi = obj.ray_cast(o_loc, d_loc)
        if not ok:
            return None
        n = hit_nrm.normalized() if hit_nrm.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        return (float(hit_loc.x), float(hit_loc.y), float(hit_loc.z)), (float(n.x), float(n.y), float(n.z)), tuple(float(v) for v in d_loc)

    def _sync_card_and_hud(self, context, xy=None, hit=None, tether=None, radial_label="", radial_xy=None, radial_px=None):
        try:
            from . import card_host
            active = card_host.active_card()
            if active is not None and getattr(active, "kind", "") == "pbr_paint":
                for dst, src, dft in (
                    ("brush_radius", "brush_radius", 0.06), ("brush_hardness", "brush_hardness", 0.55),
                    ("brush_flow", "brush_flow", 0.75), ("stroke_opacity", "brush_opacity", 1.0),
                ):
                    setattr(active, dst, float(self._p(src, dft)))
                active.mirror_x = bool(self._p("mirror_x", False))
                active.paint_target = str(self._p("paint_target", "CHANNELS"))
                active.fg_color = list(self._p("fg_color", (0.85, 0.35, 0.25, 1.0)))
                active.bg_color = list(self._p("bg_color", (0.12, 0.35, 0.42, 1.0)))
                card_host.refresh("pbr_paint")
        except Exception:
            pass
        if getattr(self, "_hud", None) is not None:
            tip = (self._brush_cfg.get("tip") or {})
            hdr = format_brush_header(
                target=str(self._p("paint_target", "CHANNELS")), preset=str(self._p("brush_preset", "")),
                radius=float(self.brush_radius), flow=float(self._p("brush_flow", 0.75)),
                opacity=float(self._p("brush_opacity", 1.0)), mirror_x=bool(self._p("mirror_x", False)),
                channels=str(self._p("channels", "ALL")),
            )
            self._hud.update(
                context, xy=xy, obj=getattr(context, "active_object", None),
                hit_loc=(hit[0] if hit else None), hit_nrm=(hit[1] if hit else None),
                rad_3d=getattr(self, "_rad_3d", float(self.brush_radius)), brush_radius=float(self.brush_radius),
                roundness=float(tip.get("roundness", 1.0)), angle_deg=float(tip.get("angle", 0.0)),
                target=str(self._p("paint_target", "CHANNELS")), fg=self._p("fg_color", (0.85, 0.35, 0.25, 1.0)),
                mirror_x=bool(self._p("mirror_x", False)), tether=tether,
                radial_label=radial_label, radial_xy=radial_xy, radial_px=radial_px, header_text=hdr,
            )

    def _sample_color_at_cursor(self, context, event):
        obj = getattr(context, "active_object", None)
        if obj is None or obj.type != "MESH":
            return
        hit = self._raycast_screen_pt(context, obj, float(event.mouse_region_x), float(event.mouse_region_y))
        if hit is None:
            return
        uvs = project_world_points_to_uvs(obj, [self._to_world_tuple(obj, hit[0])], mirror_x=False)
        if not uvs:
            return
        stack = load_pbr_stack(obj)
        res = int(stack.get("resolution") or 256)
        cname = f"{obj.name[:24]}_PBR_BaseColor"
        img = bpy.data.images.get(cname)
        if img is not None and img.size[0] == res and img.size[1] == res:
            buf = load_image_hw4(cname, res, res)
            _ud, lu, lv = udim_tile_for_uv(*uvs[0])
            col = buf[max(0, min(res - 1, int(lv * res))), max(0, min(res - 1, int(lu * res)))]
            self.fg_color = (float(col[0]), float(col[1]), float(col[2]), 1.0)
            self._sync_card_and_hud(context, xy=(event.mouse_region_x, event.mouse_region_y), hit=hit)

    def _begin_stroke(self, context, event):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            return False
        has_real_mesh = (
            hasattr(getattr(obj.data, "uv_layers", None), "active")
            and len(getattr(obj.data, "polygons", ())) > 0
        )
        if has_real_mesh:
            ensure_uv_map(obj)
        stack = load_pbr_stack(obj)
        res = int(stack.get("resolution") or 256)
        lname = str(self._p("layer_name", "Paint_01"))
        lay = next((l for l in stack["layers"] if l["name"] == lname), None)
        self._created_layer = False
        if lay is None:
            lay = {
                "name": lname, "layer_type": "PAINT", "blend_mode": "MIX", "opacity": 1.0,
                "visible": True, "mask_source": "NONE", "base_color": list(self._p("fg_color", (0.85, 0.35, 0.25, 1.0))),
                "roughness": float(self.roughness), "metallic": float(self.metallic), "height_offset": float(self.height_offset),
            }
            stack["layers"].append(lay)
            save_pbr_stack(obj, stack)
            self._created_layer = True
        geo = _GLOBAL_GEO_TILE_CACHE.prepare_for_object(obj, res) if has_real_mesh else None
        self._geo_has_tris = bool(geo and geo.get("tile_keys"))
        tpu = geo["texels_per_unit"] if self._geo_has_tris else float(res)
        r_space = str(self._p("radius_space", "UV")).upper()
        self._rad_3d = max(1e-4, float(self.brush_radius)) if r_space == "SCENE" else max(1e-4, float(self.brush_radius) * float(res) / max(1.0, tpu))
        dual_cfg = self._brush_cfg.get("dual")
        trn_op = (self._brush_cfg.get("transfer") or {}).get("opacity") or {}
        need_op = float(trn_op.get("jitter", 0.0)) > 0.0 or str(trn_op.get("control") or "OFF").upper() != "OFF"
        self._stroke_seed = (getattr(self, "_stroke_seed", 17) + 97) & 0x7FFFFFFF
        ptarget = str(self._p("paint_target", "CHANNELS")).upper()
        ch_bits = _exec.CHANNEL_BITS.get(str(self._p("channels", "ALL")).upper(), 3)
        fp = "SURFACE" if self._geo_has_tris else "TEXEL"
        fg = self._p("fg_color", (0.85, 0.35, 0.25, 1.0))
        self._session = PbrStrokeSession(
            res, footprint=fp, target=ptarget, channels=ch_bits,
            has_opacity_plane=need_op, has_dual_plane=(self._dual_tip is not None),
            dual_mode=(dual_cfg or {}).get("mode", "MULTIPLY"), wet_cfg=self._brush_cfg.get("wet_edges"),
            base_diam_px=max(2.0, 2.0 * (self._rad_3d * tpu if self._geo_has_tris else float(self.brush_radius) * res)),
            constant_opacity=float(self._p("brush_opacity", 1.0)), mask_value=float(fg[0]),
            noise_amount=float(self._brush_cfg.get("noise", 0.0)), noise_seed=self._stroke_seed,
            geo_entry=(geo if self._geo_has_tris else None),
        )
        self._pre_c, self._pre_r = {}, ({} if ptarget != "MASK" else None)
        self._out_c, self._out_r = {}, ({} if ptarget != "MASK" else None)
        self._resolved_all = set()
        self._seq, self._m_carry, self._d_carry, self._init_dir = 0, 0.0, 0.0, None
        self._last_screen = getattr(self, "_prev_commit_screen", None) if getattr(event, "shift", False) else None
        self._last_hit, self._last_pressure = None, 1.0
        self._smoother = PulledStringSmoother(float(self._p("smoothing_px", 0.0)))
        vm = getattr(context.region_data, "view_matrix", None)
        self._view_mat_key = tuple(round(float(v), 4) for row in vm for v in row) if vm is not None else None
        self._stroke_lay, self._stroke_res, self._stroke_tpu = lay, res, tpu
        self._painting = True
        self._step_pointer(context, event)
        return True

    def _step_pointer(self, context, event, override_xy=None):
        from .pbr_paint_ops import compile_pbr_stack
        obj = context.active_object
        if obj is None or self._session is None:
            return
        vm = getattr(context.region_data, "view_matrix", None)
        if vm is not None:
            vk = tuple(round(float(v), 4) for row in vm for v in row)
            if vk != self._view_mat_key:
                self._view_mat_key = vk
                self._smoother.reset()
                self._last_screen = self._last_hit = None
        rx, ry = override_xy if override_xy is not None else (float(event.mouse_region_x), float(event.mouse_region_y))
        sx, sy = self._smoother.update(rx, ry)
        if self._last_screen is None:
            seg_pts = [(sx, sy)]
        else:
            dx, dy = sx - self._last_screen[0], sy - self._last_screen[1]
            n_rc = max(1, min(256, int(math.ceil(math.hypot(dx, dy) / 4.0))))
            seg_pts = [(self._last_screen[0] + dx * (k / float(n_rc)), self._last_screen[1] + dy * (k / float(n_rc))) for k in range(1, n_rc + 1)]
        self._last_screen = (sx, sy)

        is_tab = bool(getattr(event, "is_tablet", False))
        p_end = float(getattr(event, "pressure", 1.0)) if is_tab else 1.0
        p_start = self._last_pressure if self._last_hit is not None else p_end
        self._last_pressure = p_end
        tilt = tuple(getattr(event, "tilt", (0.0, 0.0))) if is_tab else (0.0, 0.0)
        samples, last_hit_raw = [], None
        if self._geo_has_tris and self._last_hit is not None:
            samples.append(self._last_hit)
        n_seg = max(1, len(seg_pts))
        for si, (px, py) in enumerate(seg_pts):
            hit = self._raycast_screen_pt(context, obj, px, py)
            if hit is None:
                self._last_hit = None
                continue
            last_hit_raw = hit
            pos, nrm, vdir = hit
            p_interp = p_start + (p_end - p_start) * ((si + 1) / float(n_seg))
            if self._geo_has_tris:
                near_sil = abs(nrm[0] * vdir[0] + nrm[1] * vdir[1] + nrm[2] * vdir[2]) < 0.15
                samp = {"pos": pos, "normal": nrm, "pressure": p_interp, "tilt": tilt, "has_tablet": is_tab}
                if near_sil:
                    samp["dir_frozen"] = True
                    if self._init_dir is not None:
                        samp["dir"] = self._init_dir
            else:
                uvs = project_world_points_to_uvs(obj, [self._to_world_tuple(obj, pos)], mirror_x=False)
                if not uvs:
                    continue
                udim, lu, lv = udim_tile_for_uv(*uvs[0])
                samp = {"pos": (lu * self._stroke_res, lv * self._stroke_res, 0.0), "normal": (0.0, 0.0, 1.0),
                        "udim": udim, "pressure": p_interp, "tilt": tilt, "has_tablet": is_tab}
                self._m_carry = 0.0
            samples.append(samp)
            self._last_hit = samp
        tether = ((sx, sy), (rx, ry)) if (float(self._p("smoothing_px", 0.0)) > 0.0 and math.hypot(rx - sx, ry - sy) > 2.0) else None
        self._sync_card_and_hud(context, xy=(sx, sy), hit=last_hit_raw, tether=tether)
        if not samples:
            return
        fp = "SURFACE" if self._geo_has_tris else "TEXEL"
        rad = self._rad_3d if self._geo_has_tris else max(1.0, float(self.brush_radius) * float(self._stroke_res))
        fg = self._p("fg_color", (0.85, 0.35, 0.25, 1.0))
        dabs, self._seq, self._m_carry, self._d_carry, self._init_dir = generate_stroke_dabs(
            samples, self._brush_cfg, base_radius=rad, base_hardness=float(self._p("brush_hardness", 0.55)),
            base_flow=float(self._p("brush_flow", 0.75)), base_opacity=float(self._p("brush_opacity", 1.0)),
            fg_rgb=tuple(fg[:3]), rmh_base=(float(self.roughness), float(self.metallic), 0.5 + 0.5 * float(self.height_offset)),
            seed=self._stroke_seed, main_tip_set=self._main_tip, dual_tip_set=self._dual_tip,
            footprint=fp, resolution=self._stroke_res, texels_per_unit=self._stroke_tpu,
            mirror_x=bool(self._p("mirror_x", False)), seq_start=self._seq, main_carry=self._m_carry,
            dual_carry=self._d_carry, initial_dir=self._init_dir,
        )
        if not dabs:
            return
        touched, _ = self._session.add_dabs(dabs, self._tips)
        if not touched:
            return
        ptarget = str(self._p("paint_target", "CHANNELS")).upper()
        new_udims = [u for u in {k[0] for k in touched} if u not in self._pre_c]
        if new_udims:
            pc, pr = _exec.load_layer_buffers_for_udims(
                obj, self._stroke_lay, self._stroke_res, new_udims, paint_target=ptarget,
                roughness=self.roughness, metallic=self.metallic, height_offset=self.height_offset, load_fn=load_image_hw4,
            )
            self._pre_c.update(pc)
            self._out_c.update({u: b.copy() for u, b in pc.items()})
            if pr is not None and self._pre_r is not None:
                self._pre_r.update(pr)
                self._out_r.update({u: b.copy() for u, b in pr.items()})
        resolved, _ = self._session.resolve_into_buffers(self._pre_c, self._pre_r, self._out_c, self._out_r, keys=touched, dither_8bit=False)
        self._resolved_all.update(resolved)
        _exec.save_layer_buffers_for_udims(
            obj, self._stroke_lay, self._stroke_res, self._out_c, self._out_r,
            paint_target=ptarget, pack=False, save_fn=save_image_data,
        )
        now = time.monotonic()
        if (not self._nodes_ready) or (getattr(self, "_dirty_compile_ok", False) and now - self._last_compile_t >= 0.08):
            dirty_1001 = sorted({(tx, ty) for (ud, tx, ty) in resolved if ud == 1001})
            _, self._dirty_compile_ok = _exec.call_compile_stack(
                compile_pbr_stack, obj, None, pack=False, rebuild_nodes=(not self._nodes_ready), dirty_tiles=(dirty_1001 or None),
            )
            self._nodes_ready = True
            self._last_compile_t = now

    def _finish_stroke(self, context, *, commit=True):
        from .pbr_paint_ops import compile_pbr_stack
        obj = getattr(context, "active_object", None)
        if self._session is None or obj is None:
            self._painting = False
            return
        ptarget = str(self._p("paint_target", "CHANNELS")).upper()
        if commit and self._session.touched_keys:
            resolved, _ = self._session.resolve_into_buffers(
                self._pre_c, self._pre_r, self._out_c, self._out_r, dither_8bit=True, dither_seed=self._stroke_seed,
            )
            _exec.save_layer_buffers_for_udims(
                obj, self._stroke_lay, self._stroke_res, self._out_c, self._out_r,
                paint_target=ptarget, pack=True, save_fn=save_image_data,
            )
            dirty_1001 = sorted({(tx, ty) for (ud, tx, ty) in resolved if ud == 1001})
            _exec.call_compile_stack(compile_pbr_stack, obj, None, pack=True, rebuild_nodes=False, dirty_tiles=(dirty_1001 or None))
            self._prev_commit_screen = self._last_screen
            try:
                bpy.ops.ed.undo_push(message=iface_("PBR Brush Stroke"))
            except Exception:
                pass
        elif not commit and self._pre_c:
            _exec.save_layer_buffers_for_udims(
                obj, self._stroke_lay, self._stroke_res, self._pre_c, self._pre_r,
                paint_target=ptarget, pack=False, save_fn=save_image_data,
            )
            if getattr(self, "_created_layer", False):
                st = load_pbr_stack(obj)
                st["layers"] = [l for l in st["layers"] if l["name"] != self._stroke_lay["name"]]
                save_pbr_stack(obj, st)
            all_keys = self._resolved_all | self._session.touched_keys
            dirty_1001 = sorted({(tx, ty) for (ud, tx, ty) in all_keys if ud == 1001})
            _exec.call_compile_stack(compile_pbr_stack, obj, None, pack=False, rebuild_nodes=False, dirty_tiles=(dirty_1001 or None))
        self._session.cancel()
        self._session = None
        self._painting = False

    def _cleanup(self, context):
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        if getattr(self, "_hud", None) is not None:
            self._hud.uninstall(context)
            self._hud = None

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D" or context.active_object is None:
            return {"CANCELLED"}
        ov = None
        if str(self._p("brush_json", "")):
            try:
                ov = json.loads(str(self._p("brush_json", "")))
            except ValueError:
                ov = None
        scene = getattr(context, "scene", None)
        scene_lib = load_scene_brush_library(scene)
        bpreset, is_set = str(self._p("brush_preset", "")), getattr(getattr(self, "properties", None), "is_property_set", None)
        flat = {"stencil": str(self._p("stencil", "ROUND_SOFT"))}
        for attr, fkey in (("brush_hardness", "brush_hardness"), ("brush_flow", "brush_flow"), ("brush_opacity", "opacity")):
            if ((not bpreset) or (callable(is_set) and is_set(attr))) and hasattr(self, attr):
                flat[fkey] = float(getattr(self, attr))
        cfg, hrd, flw, opc = resolve_brush_config(bpreset or None, ov, flat, scene_presets=scene_lib["presets"])
        cfg["color"]["background"] = list(self._p("bg_color", (0.12, 0.35, 0.42, 1.0)))
        self._brush_cfg, self.brush_hardness, self.brush_flow, self.brush_opacity = cfg, hrd, flw, opc
        self._main_tip = load_tip_mip_set(cfg["tip"]["id"], scene=scene)
        dual_cfg = cfg.get("dual")
        self._dual_tip = load_tip_mip_set(dual_cfg["tip"], scene=scene) if isinstance(dual_cfg, dict) else None
        self._tips = [self._main_tip, self._dual_tip] if self._dual_tip is not None else [self._main_tip]
        self._session = self._radial_mode = self._prev_commit_screen = self._timer = None
        self._painting, self._nodes_ready, self._last_compile_t = False, False, 0.0
        if float(cfg.get("buildup", 0.0)) > 0.0 and hasattr(context.window_manager, "event_timer_add"):
            self._timer = context.window_manager.event_timer_add(0.05, window=getattr(context, "window", None))
        self._hud = PbrBrushViewportHUD()
        self._hud.install(context)
        self._sync_card_and_hud(context)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "WINDOW_DEACTIVATE":
            if self._painting:
                self._finish_stroke(context, commit=True)
            return {"PASS_THROUGH"}
        if event.type == "TIMER":
            if self._painting and float(self._brush_cfg.get("buildup", 0.0)) > 0.0 and self._last_screen is not None:
                self._m_carry = self._d_carry = 0.0
                self._step_pointer(context, event, override_xy=self._last_screen)
            return {"PASS_THROUGH"}
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if self._radial_mode is not None:
            return self._handle_radial_event(context, event)
        if event.type in ("ESC", "RIGHTMOUSE") and event.value == "PRESS":
            was_p = self._painting
            if was_p:
                self._finish_stroke(context, commit=(event.type == "RIGHTMOUSE"))
            self._cleanup(context)
            return {"CANCELLED"} if (event.type == "ESC" and was_p) else {"FINISHED"}
        if event.value == "PRESS" and self._handle_hotkey(context, event):
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE":
            if event.value == "PRESS":
                if not _in_viewport_region(context, event):
                    return {"PASS_THROUGH"}
                if getattr(event, "alt", False):
                    self._sample_color_at_cursor(context, event)
                    return {"RUNNING_MODAL"}
                self._begin_stroke(context, event)
                return {"RUNNING_MODAL"}
            if self._painting:
                if getattr(self, "_smoother", None) is not None:
                    for cx, cy in self._smoother.catch_up(event.mouse_region_x, event.mouse_region_y):
                        self._step_pointer(context, event, override_xy=(cx, cy))
                self._finish_stroke(context, commit=True)
                self._sync_card_and_hud(context, xy=(event.mouse_region_x, event.mouse_region_y))
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}
        if event.type in ("MOUSEMOVE", "INBETWEEN_MOUSEMOVE"):
            if self._painting:
                if _in_viewport_region(context, event):
                    self._step_pointer(context, event)
                return {"RUNNING_MODAL"}
            if _in_viewport_region(context, event) and not input_policy.refresh_move(event):
                obj = getattr(context, "active_object", None)
                hit = self._raycast_screen_pt(context, obj, float(event.mouse_region_x), float(event.mouse_region_y)) if (obj and obj.type == "MESH") else None
                self._sync_card_and_hud(context, xy=(float(event.mouse_region_x), float(event.mouse_region_y)), hit=hit)
            return {"PASS_THROUGH"}
        return {"PASS_THROUGH"}

    def _handle_hotkey(self, context, event):
        et, sh = event.type, bool(getattr(event, "shift", False))
        xy = (float(getattr(event, "mouse_region_x", 0)), float(getattr(event, "mouse_region_y", 0)))
        if et == "X":
            fg, bg = tuple(self._p("fg_color", (0.85, 0.35, 0.25, 1.0))), tuple(self._p("bg_color", (0.12, 0.35, 0.42, 1.0)))
            self.fg_color, self.bg_color = bg, fg
            self._brush_cfg["color"]["background"] = list(self.bg_color)
        elif et in ("LEFT_BRACKET", "RIGHT_BRACKET"):
            inc = et == "RIGHT_BRACKET"
            if sh:
                self.brush_hardness = max(0.0, min(0.99, float(self._p("brush_hardness", 0.55)) + (0.08 if inc else -0.08)))
            else:
                self.brush_radius = max(0.005, min(0.5, float(self.brush_radius) * (1.18 if inc else 0.85)))
        elif et == "F" and not self._painting:
            self._radial_mode, self._radial_origin = ("FLOW" if sh else "SIZE"), xy
            self._radial_orig_val = float(self._p("brush_flow", 0.75) if sh else self.brush_radius)
        elif et in ("E", "M") and not self._painting:
            tgt = "ERASE" if et == "E" else "MASK"
            self.paint_target = "CHANNELS" if str(self._p("paint_target", "CHANNELS")) == tgt else tgt
        elif et == "S":
            self.mirror_x = not bool(self._p("mirror_x", False))
        elif et in _DIGIT_KEYS:
            setattr(self, "brush_flow" if sh else "brush_opacity", _DIGIT_KEYS[et])
        else:
            return False
        self._sync_card_and_hud(context, xy=xy)
        return True

    def _handle_radial_event(self, context, event):
        ox, oy = self._radial_origin
        if event.type in ("MOUSEMOVE", "INBETWEEN_MOUSEMOVE"):
            dx = float(event.mouse_region_x) - ox
            if self._radial_mode == "SIZE":
                self.brush_radius = max(0.005, min(0.5, self._radial_orig_val * (2.0 ** (dx / 140.0))))
                lbl, rpx = f"{iface_('Radius')}: {self.brush_radius:.3f}", max(8.0, min(200.0, self.brush_radius * 420.0))
            else:
                self.brush_flow = max(0.01, min(1.0, self._radial_orig_val + dx / 220.0))
                lbl, rpx = f"{iface_('Flow')}: {int(round(self.brush_flow * 100))}%", max(12.0, min(120.0, self.brush_flow * 90.0))
            self._sync_card_and_hud(context, radial_label=lbl, radial_xy=(ox, oy), radial_px=rpx)
        elif event.type in ("LEFTMOUSE", "F", "RET", "ESC", "RIGHTMOUSE") and event.value == "PRESS":
            if event.type in ("ESC", "RIGHTMOUSE"):
                setattr(self, "brush_radius" if self._radial_mode == "SIZE" else "brush_flow", self._radial_orig_val)
            self._radial_mode = None
            self._sync_card_and_hud(context, xy=(float(event.mouse_region_x), float(event.mouse_region_y)))
        return {"RUNNING_MODAL"}
