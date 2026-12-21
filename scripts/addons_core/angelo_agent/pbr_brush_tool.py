# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real-time 3D multi-channel PBR viewport brush painting (raycast -> barycentric UV -> Color/Rough/Metal/Height/Mask)."""

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform
import numpy as np

from . import input_policy
from .pbr_bake_maps import ensure_uv_map, load_image_hw4, load_pbr_stack, save_image_data, save_pbr_stack


def _tri_uv_at_point(p, v0, v1, v2, uv0, uv1, uv2):
    """Exact barycentric UV lookup for point ``p`` on triangle (v0, v1, v2)."""
    e0 = v1 - v0
    e1 = v2 - v0
    ep = p - v0
    d00 = e0.dot(e0)
    d01 = e0.dot(e1)
    d11 = e1.dot(e1)
    d20 = ep.dot(e0)
    d21 = ep.dot(e1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (0.5 * (uv0[0] + uv1[0]), 0.5 * (uv0[1] + uv1[1]))
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    u = max(0.0, min(1.0, u))
    v = max(0.0, min(1.0, v))
    w = max(0.0, min(1.0, w))
    s = max(1e-8, u + v + w)
    u, v, w = u / s, v / s, w / s
    return (u * uv0[0] + v * uv1[0] + w * uv2[0], u * uv0[1] + v * uv1[1] + w * uv2[1])


def project_world_points_to_uvs(obj, world_points, mirror_x=False):
    """Project 3D world-space stroke points onto ``obj`` mesh surface and return UV hits."""
    ensure_uv_map(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        uv_lay = bm.loops.layers.uv.active
        if uv_lay is None:
            return []
        bm.faces.ensure_lookup_table()
        bvh = BVHTree.FromBMesh(bm)
        inv_mw = obj.matrix_world.inverted() if abs(obj.matrix_world.determinant()) > 1e-12 else obj.matrix_world
        query_pts = []
        for pt in world_points:
            v_loc = inv_mw @ Vector((float(pt[0]), float(pt[1]), float(pt[2])))
            query_pts.append(v_loc)
            if mirror_x:
                query_pts.append(Vector((-v_loc.x, v_loc.y, v_loc.z)))
        uvs = []
        for qp in query_pts:
            loc, _nrm, fidx, _dist = bvh.find_nearest(qp)
            if loc is None or fidx is None or fidx >= len(bm.faces):
                continue
            f = bm.faces[fidx]
            if len(f.loops) < 3:
                continue
            l0, l1, l2 = f.loops[0], f.loops[1], f.loops[2]
            uv = _tri_uv_at_point(loc, l0.vert.co, l1.vert.co, l2.vert.co, l0[uv_lay].uv, l1[uv_lay].uv, l2[uv_lay].uv)
            uvs.append((max(0.0, min(1.0, float(uv[0]))), max(0.0, min(1.0, float(uv[1])))))
        return uvs
    finally:
        bm.free()


def dab_multichannel_uvs(obj, lay, res, uv_points, base_color, roughness, metallic, height_offset,
                         brush_radius, brush_hardness, brush_flow, opacity, paint_target="CHANNELS", context=None,
                         *, aspect=1.0, angle_rad=0.0, pack=True):
    """Apply smooth antialiased multi-channel dabs (Color + Rough/Metal/Height OR Mask) onto ``lay``.

    v3.1.0: Supports elliptical tilt shaping (``aspect``, ``angle_rad``), 4K/8K UDIM tile routing
    via ``UdimTileStreamCache``, and deferred image packing (``pack=False`` during live drags).
    """
    from .pbr_udim_stream import _GLOBAL_UDIM_CACHE, dab_elliptical_tile, udim_tile_for_uv

    if not uv_points:
        return 0
    rad_px = max(1.0, float(brush_radius) * res)
    hard = max(0.0, min(0.99, float(brush_hardness)))
    flow = max(0.01, min(1.0, float(brush_flow))) * max(0.0, min(1.0, float(opacity)))
    asp = max(1.0, min(4.0, float(aspect)))

    # Interpolate dense sub-dabs along multi-point strokes so fast mouse drags never skip gaps
    dabs = [uv_points[0]]
    step_uv = max(0.002, float(brush_radius) * 0.35)
    for p0, p1 in zip(uv_points[:-1], uv_points[1:]):
        dist = ((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2) ** 0.5
        n_sub = max(1, min(64, int(dist / step_uv)))
        for k in range(1, n_sub + 1):
            t = k / float(n_sub)
            dabs.append((p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))

    # Group dabs by UDIM tile so UVs >= 1.0 stream into dedicated LRU-cached tiles without clamping!
    by_tile = {}
    for u, v in dabs:
        tile, ul, vl = udim_tile_for_uv(u, v)
        by_tile.setdefault(tile, []).append((ul, vl))

    touched_tiles = []
    for tile, tile_dabs in by_tile.items():
        suffix = "" if tile == 1001 else f".{tile}"
        if paint_target == "MASK":
            existing_m = lay.get("mask_image") if tile == 1001 else (lay.get("udim_mask_images") or {}).get(str(tile))
            mname = existing_m or f"{obj.name[:16]}_Mask_{lay['name'][:16]}{suffix}"
            mbuf = _GLOBAL_UDIM_CACHE.get(mname, tile, res)
            if mbuf is None:
                mbuf = load_image_hw4(mname, res, res) if (existing_m or bpy.data.images.get(mname) is not None) else np.ones((res, res, 4), dtype=np.float32)
            target_val = float(base_color[0])
            col_m = (target_val, target_val, target_val, 1.0)
            for ul, vl in tile_dabs:
                dab_elliptical_tile(mbuf, ul, vl, col_m, radius=brush_radius, hardness=hard, flow=flow, aspect=asp, angle_rad=angle_rad)
            _GLOBAL_UDIM_CACHE.put(mname, tile, mbuf)
            saved_m = save_image_data(mname, mbuf, non_color=True, context=context, pack=pack)
            if hasattr(saved_m, "update"):
                saved_m.update()
            if tile == 1001:
                lay["mask_image"] = saved_m.name
            else:
                lay.setdefault("udim_mask_images", {})[str(tile)] = saved_m.name
            touched_tiles.append(tile)
            continue

        existing_c = lay.get("paint_image") if tile == 1001 else (lay.get("udim_paint_images") or {}).get(str(tile))
        existing_r = lay.get("paint_rmh_image") if tile == 1001 else (lay.get("udim_rmh_images") or {}).get(str(tile))
        cname = existing_c or f"{obj.name[:16]}_Paint_{lay['name'][:16]}{suffix}"
        rmh_name = existing_r or f"{obj.name[:16]}_RMH_{lay['name'][:16]}{suffix}"
        cbuf = _GLOBAL_UDIM_CACHE.get(cname, tile, res)
        if cbuf is None:
            cbuf = load_image_hw4(cname, res, res) if (existing_c or bpy.data.images.get(cname) is not None) else np.zeros((res, res, 4), dtype=np.float32)
        rbuf = _GLOBAL_UDIM_CACHE.get(rmh_name, tile, res)
        if rbuf is None:
            if existing_r or bpy.data.images.get(rmh_name) is not None:
                rbuf = load_image_hw4(rmh_name, res, res)
            else:
                rbuf = np.zeros((res, res, 4), dtype=np.float32)
                rbuf[..., 0] = float(roughness)
                rbuf[..., 1] = float(metallic)
                rbuf[..., 2] = 0.5 + 0.5 * float(height_offset)

        col_rgba = (float(base_color[0]), float(base_color[1]), float(base_color[2]), 1.0)
        rmh_rgba = (float(roughness), float(metallic), 0.5 + 0.5 * float(height_offset), 1.0)
        eff_flow = flow * float(base_color[3])
        for ul, vl in tile_dabs:
            dab_elliptical_tile(cbuf, ul, vl, col_rgba, radius=brush_radius, hardness=hard, flow=eff_flow, aspect=asp, angle_rad=angle_rad)
            dab_elliptical_tile(rbuf, ul, vl, rmh_rgba, radius=brush_radius, hardness=hard, flow=eff_flow, aspect=asp, angle_rad=angle_rad)
        _GLOBAL_UDIM_CACHE.put(cname, tile, cbuf)
        _GLOBAL_UDIM_CACHE.put(rmh_name, tile, rbuf)
        saved_c = save_image_data(cname, cbuf, non_color=False, context=context, pack=pack)
        saved_r = save_image_data(rmh_name, rbuf, non_color=True, context=context, pack=pack)
        if hasattr(saved_c, "update"):
            saved_c.update()
        if hasattr(saved_r, "update"):
            saved_r.update()
        if tile == 1001:
            lay["paint_image"] = saved_c.name
            lay["paint_rmh_image"] = saved_r.name
        else:
            lay.setdefault("udim_paint_images", {})[str(tile)] = saved_c.name
            lay.setdefault("udim_rmh_images", {})[str(tile)] = saved_r.name
        touched_tiles.append(tile)
    return len(dabs)


def _in_viewport_region(context, event):
    """Return True only when the pointer event lies inside the active 3D viewport region bounds."""
    region = getattr(context, "region", None)
    if region is None:
        return False
    mx = getattr(event, "mouse_region_x", -1)
    my = getattr(event, "mouse_region_y", -1)
    return (0 <= mx <= region.width) and (0 <= my <= region.height)


def _snapshot_image_pixels(img_name):
    """Snapshot an existing Blender image's flat float32 pixel buffer, or return None if absent."""
    if not img_name:
        return None
    img = bpy.data.images.get(img_name)
    if img is None or not getattr(img, "size", None) or img.size[0] <= 0 or img.size[1] <= 0:
        return None
    w, h = int(img.size[0]), int(img.size[1])
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    return buf.copy()


def _restore_image_pixels(img_name, buf):
    """Restore a previously snapshotted image buffer or remove an image created during a cancelled stroke."""
    img = bpy.data.images.get(img_name)
    if buf is None:
        if img is not None:
            bpy.data.images.remove(img)
        return
    if img is None:
        return
    img.pixels.foreach_set(buf)
    if hasattr(img, "update"):
        img.update()
    if hasattr(img, "pack"):
        try:
            img.pack()
        except Exception:
            pass


class ANGELO_OT_pbr_brush_paint(bpy.types.Operator):
    """Interactive 3D viewport multi-channel PBR brush paint tool (LMB drag to paint, RMB to finish, ESC to cancel)."""
    bl_idname = "angelo.pbr_brush_paint"
    bl_label = "Angelo 3D PBR Brush Paint"
    bl_options = {"REGISTER", "UNDO"}

    layer_name: bpy.props.StringProperty(default="Paint_01")
    brush_radius: bpy.props.FloatProperty(default=0.06, min=0.005, max=0.5)
    brush_hardness: bpy.props.FloatProperty(default=0.55, min=0.0, max=0.99)
    brush_flow: bpy.props.FloatProperty(default=0.75, min=0.05, max=1.0)
    roughness: bpy.props.FloatProperty(default=0.35, min=0.0, max=1.0)
    metallic: bpy.props.FloatProperty(default=0.0, min=0.0, max=1.0)
    height_offset: bpy.props.FloatProperty(default=0.15, min=-1.0, max=1.0)
    mirror_x: bpy.props.BoolProperty(default=False)
    paint_target: bpy.props.StringProperty(default="CHANNELS")

    def _expected_image_names(self, obj, lay=None):
        names = set()
        if lay is not None:
            for k in ("paint_image", "paint_rmh_image", "mask_image"):
                if lay.get(k):
                    names.add(lay[k])
        lname = (lay["name"] if lay is not None else self.layer_name)[:16]
        oname = obj.name[:16]
        if self.paint_target == "MASK":
            names.add(f"{oname}_Mask_{lname}")
        else:
            names.add(f"{oname}_Paint_{lname}")
            names.add(f"{oname}_RMH_{lname}")
        return names

    def _capture_snapshot(self, obj, target_dict, record_stack=False):
        if obj is None or obj.type != "MESH":
            return
        stack = load_pbr_stack(obj)
        lay = next((l for l in stack["layers"] if l["name"] == self.layer_name), None)
        if record_stack and "_stack_snapshot" not in target_dict:
            target_dict["_stack_snapshot"] = {
                "obj_name": obj.name,
                "stack": {**stack, "layers": [dict(l) for l in stack["layers"]]},
            }
        imgs = target_dict.setdefault("images", {})
        for iname in self._expected_image_names(obj, lay):
            if iname not in imgs:
                imgs[iname] = _snapshot_image_pixels(iname)

    def _restore_snapshots(self, context):
        from .pbr_paint_ops import compile_pbr_stack
        from .pbr_udim_stream import _GLOBAL_UDIM_CACHE
        modal_snap = getattr(self, "_modal_snapshots", {}) or {}
        stroke_snap = getattr(self, "_stroke_snapshots", {}) or {}
        merged_imgs = dict(stroke_snap.get("images") or {})
        merged_imgs.update(modal_snap.get("images") or {})
        for iname, buf in merged_imgs.items():
            _GLOBAL_UDIM_CACHE.invalidate(iname)
            _restore_image_pixels(iname, buf)
        stack_rec = modal_snap.get("_stack_snapshot") or stroke_snap.get("_stack_snapshot")
        if stack_rec is not None:
            obj = bpy.data.objects.get(stack_rec["obj_name"]) or getattr(context, "active_object", None)
            if obj is not None and obj.type == "MESH":
                save_pbr_stack(obj, stack_rec["stack"])
                if getattr(self, "_compiled_key", None) is not None:
                    compile_pbr_stack(obj, context=None, pack=True, rebuild_nodes=True)

    def _raycast_dab(self, context, event):
        from bpy_extras import view3d_utils
        from .pbr_paint_ops import compile_pbr_stack
        from .pbr_udim_stream import _GLOBAL_STROKE_PROJ, apply_tablet_dynamics
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            return
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return
        coord = (event.mouse_region_x, event.mouse_region_y)
        ray_orig = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        ray_dir = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        inv_mw = obj.matrix_world.inverted()
        ok, hit_loc, _nrm, _fi = obj.ray_cast(inv_mw @ ray_orig, (inv_mw.to_3x3() @ ray_dir).normalized())
        if not ok:
            return
        world_hit = obj.matrix_world @ hit_loc
        # v3.1.0: Cached stroke BVH/UV projection (zero per-MOUSEMOVE BMesh rebuild!).
        uvs = _GLOBAL_STROKE_PROJ.project(obj, [tuple(world_hit)], mirror_x=self.mirror_x)
        if not uvs:
            return
        # v3.1.0: Real stylus pressure & tilt curve shaping!
        is_tab = bool(getattr(event, "is_tablet", False))
        dyn = apply_tablet_dynamics(
            self.brush_radius, self.brush_flow, self.brush_hardness,
            pressure=float(getattr(event, "pressure", 1.0)) if is_tab else 1.0,
            tilt=tuple(getattr(event, "tilt", (0.0, 0.0))) if is_tab else (0.0, 0.0),
            is_tablet=is_tab,
        )
        stack = load_pbr_stack(obj)
        res = int(stack.get("resolution") or 256)
        lay = next((l for l in stack["layers"] if l["name"] == self.layer_name), None)
        created_layer = False
        if lay is None:
            lay = {
                "name": self.layer_name, "layer_type": "PAINT", "blend_mode": "MIX",
                "opacity": 1.0, "visible": True, "mask_source": "NONE",
                "base_color": [0.85, 0.35, 0.25, 1.0], "roughness": self.roughness,
                "metallic": self.metallic, "height_offset": self.height_offset,
            }
            stack["layers"].append(lay)
            created_layer = True
        self._capture_snapshot(obj, self._stroke_snapshots, record_stack=True)
        prev_img_tuple = (lay.get("paint_image"), lay.get("paint_rmh_image"), lay.get("mask_image"))
        dab_multichannel_uvs(
            obj, lay, res, uvs, lay.get("base_color", [0.85, 0.35, 0.25, 1.0]),
            self.roughness, self.metallic, self.height_offset,
            dyn["radius"], dyn["hardness"], dyn["flow"], 1.0,
            paint_target=self.paint_target, context=None,
            aspect=dyn["aspect"], angle_rad=dyn["angle_rad"], pack=False,
        )
        new_img_tuple = (lay.get("paint_image"), lay.get("paint_rmh_image"), lay.get("mask_image"))
        for iname in new_img_tuple:
            if iname:
                self._dirty_pack_names.add(iname)
                img = bpy.data.images.get(iname)
                if img is not None and hasattr(img, "update"):
                    img.update()
        for udict in (lay.get("udim_paint_images"), lay.get("udim_rmh_images"), lay.get("udim_mask_images")):
            if isinstance(udict, dict):
                self._dirty_pack_names.update(udict.values())
        compile_key = (obj.name, self.layer_name, self.paint_target, new_img_tuple)
        need_rebuild = (
            created_layer or new_img_tuple != prev_img_tuple or getattr(self, "_compiled_key", None) != compile_key
        )
        if need_rebuild:
            save_pbr_stack(obj, stack)
            self._compiled_key = compile_key
        summary = compile_pbr_stack(obj, context=None, pack=False, rebuild_nodes=need_rebuild)
        self._dirty_pack_names.update((summary.get("channels") or {}).values())

    def _pack_dirty_images(self):
        for iname in list(getattr(self, "_dirty_pack_names", ())):
            img = bpy.data.images.get(iname)
            if img is not None and hasattr(img, "pack"):
                try:
                    img.pack()
                except Exception:
                    pass
        if hasattr(self, "_dirty_pack_names"):
            self._dirty_pack_names.clear()

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D" or context.active_object is None:
            return {"CANCELLED"}
        self._painting = False
        self._compiled_key = None
        self._modal_snapshots = {}
        self._stroke_snapshots = {}
        self._dirty_pack_names = set()
        self._capture_snapshot(context.active_object, self._modal_snapshots, record_stack=True)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if event.type == "ESC":
            self._painting = False
            self._dirty_pack_names.clear()
            self._restore_snapshots(context)
            return {"CANCELLED"}
        if event.type == "RIGHTMOUSE":
            self._painting = False
            self._pack_dirty_images()
            return {"FINISHED"}
        if event.type == "LEFTMOUSE":
            if event.value == "PRESS":
                if not _in_viewport_region(context, event):
                    return {"PASS_THROUGH"}
                self._stroke_snapshots = {}
                self._capture_snapshot(context.active_object, self._stroke_snapshots, record_stack=True)
                self._painting = True
                self._raycast_dab(context, event)
                return {"RUNNING_MODAL"}
            if self._painting:
                self._painting = False
                self._pack_dirty_images()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}
        if event.type == "MOUSEMOVE" and self._painting:
            if _in_viewport_region(context, event):
                self._raycast_dab(context, event)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}
