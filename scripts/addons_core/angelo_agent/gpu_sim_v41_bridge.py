# SPDX-FileCopyrightText: 2026 David Xu (dxu/wobble-fx, MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes bridge + pure-NumPy fallback & Blender GN displacement for Snow Tracks (v4.1.0)."""

import ctypes
import math
import numpy as np

from . import gpu_sim_native_bridge as _base

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)

BACKEND_NAMES = {
    1: "METAL",
    2: "CUDA",
    3: "CPU",
    4: "HIP",
    5: "ONEAPI",
}


class _SnowStampC(ctypes.Structure):
    _fields_ = [
        ("start_xyz", ctypes.c_float * 3),
        ("radius", ctypes.c_float),
        ("end_xyz", ctypes.c_float * 3),
        ("yaw_rad", ctypes.c_float),
        ("pressure", ctypes.c_float),
        ("_pad", ctypes.c_float * 3),
    ]


class _SnowTracksDescC(ctypes.Structure):
    _fields_ = [
        ("res", ctypes.c_int32),
        ("tile_size", ctypes.c_int32),
        ("num_dirty_tiles", ctypes.c_int32),
        ("num_stamps", ctypes.c_int32),
        ("slump_steps", ctypes.c_int32),
        ("area_center_xy", ctypes.c_float * 2),
        ("area_size_m", ctypes.c_float),
        ("wind_xy", ctypes.c_float * 2),
        ("refill_amount", ctypes.c_float),
        ("snow_wetness", ctypes.c_float),
        ("repose_scale", ctypes.c_float),
        ("reserved", ctypes.c_int32 * 3),
    ]


_SNOW_FN_READY = False
_SNOW_FN = None


def _get_snow_tracks_fn():
    global _SNOW_FN_READY, _SNOW_FN
    if _SNOW_FN_READY:
        return _SNOW_FN
    _SNOW_FN_READY = True
    lib = _base._load_library()
    if lib is None:
        return None
    fn = getattr(lib, "angelo_gpu_sim_snow_tracks_run", None)
    if fn is None:
        return None
    fn.argtypes = [
        ctypes.POINTER(_SnowTracksDescC),
        _c_i32_p,
        ctypes.POINTER(_SnowStampC),
        _c_f32_p,
        _c_f32_p,
        ctypes.c_int32,
    ]
    fn.restype = ctypes.c_int32
    _SNOW_FN = fn
    return _SNOW_FN


def snow_tracks_native_available():
    """Return True when the compiled ``angelo_gpu_sim_snow_tracks_run`` C/GPU symbol is present."""
    return _get_snow_tracks_fn() is not None


def compute_dirty_tiles_for_stamps(res, tile_size, stamps, area_center_xy=(0.0, 0.0), area_size_m=12.0, pad_tiles=1):
    """Compute minimal (tx, ty) int32 dirty-tile list covering ``stamps`` + slumping halo."""
    ts = max(8, min(128, int(tile_size)))
    grid_tiles = (int(res) + ts - 1) // ts
    cx, cy = float(area_center_xy[0]), float(area_center_xy[1])
    area = max(0.1, float(area_size_m))
    tiles = set()
    for st in stamps or ():
        s = st.get("start_xyz") or st.get("start") or (0.0, 0.0, 0.0)
        e = st.get("end_xyz") or st.get("end") or s
        raw_rad = float(st.get("radius", 0.2))
        reach = 0.38 if raw_rad < 0.0 else max(raw_rad * 4.2 + 0.13, 0.38)
        x_lo = min(float(s[0]), float(e[0])) - reach
        x_hi = max(float(s[0]), float(e[0])) + reach
        y_lo = min(float(s[1]), float(e[1])) - reach
        y_hi = max(float(s[1]), float(e[1])) + reach
        px0 = int(math.floor(((x_lo - cx) / area + 0.5) * res))
        px1 = int(math.ceil(((x_hi - cx) / area + 0.5) * res))
        py0 = int(math.floor(((y_lo - cy) / area + 0.5) * res))
        py1 = int(math.ceil(((y_hi - cy) / area + 0.5) * res))
        tx0 = max(0, px0 // ts - int(pad_tiles))
        tx1 = min(grid_tiles - 1, px1 // ts + int(pad_tiles))
        ty0 = max(0, py0 // ts - int(pad_tiles))
        ty1 = min(grid_tiles - 1, py1 // ts + int(pad_tiles))
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                tiles.add((tx, ty))
    if not tiles:
        return np.empty((0, 2), dtype=np.int32)
    return np.array(sorted(tiles), dtype=np.int32)


def _ss_np(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _boot_sole_np(qx, qy):
    tx = qx - 0.006 * (1.0 - qy * 6.0)
    ty = np.maximum(0.0, np.abs(qy - 0.062) - 0.045)
    toe = np.sqrt(tx * tx + ty * ty) - 0.048
    hy = np.maximum(0.0, np.abs(qy + 0.098) - 0.018)
    heel = np.sqrt(qx * qx + hy * hy) - 0.036
    arch = np.maximum(np.abs(qx) - 0.027, np.abs(qy + 0.03) - 0.06)
    return np.minimum(np.minimum(toe, heel), arch)


def run_snow_tracks_numpy(
    state_rgba,
    stamps=(),
    *,
    base_height=None,
    area_center_xy=(0.0, 0.0),
    area_size_m=12.0,
    wind_xy=(0.93, 0.37),
    slump_steps=2,
    refill_amount=0.0,
    snow_wetness=0.0,
    repose_scale=1.0,
):
    """Pure-NumPy fallback matching the C++/Metal/CUDA/HIP/oneAPI snow tracks equations."""
    st = np.ascontiguousarray(state_rgba, dtype=np.float32).copy()
    res = st.shape[0]
    area = max(0.1, float(area_size_m))
    cell = area / float(res)
    cx, cy = float(area_center_xy[0]), float(area_center_xy[1])
    coords = ((np.arange(res, dtype=np.float32) + 0.5) / float(res) - 0.5) * area
    px = coords[None, :] + cx
    py = coords[:, None] + cy
    base = np.zeros((res, res), dtype=np.float32) if base_height is None else np.asarray(base_height, dtype=np.float32)
    height = base + st[..., 0]
    comp = st[..., 1]
    loose = st[..., 2]
    wet = st[..., 3]
    wet_amb = max(0.0, min(1.0, float(snow_wetness)))

    for s in stamps or ():
        s0 = s.get("start_xyz") or s.get("start") or (0.0, 0.0, 0.0)
        e0 = s.get("end_xyz") or s.get("end") or s0
        rad = float(s.get("radius", 0.22))
        yaw = float(s.get("yaw_rad", 0.0))
        pres = max(0.1, min(4.0, float(s.get("pressure", 1.0))))
        if rad < 0.0:
            cs, sn = math.cos(yaw), math.sin(yaw)
            dx, dy = px - float(s0[0]), py - float(s0[1])
            qx = cs * dx + sn * dy
            qy = -sn * dx + cs * dy
            if rad < -1.5:
                qx = -qx
            edge = _boot_sole_np(qx, qy)
            ahead = _ss_np(0.0, 0.16, qy)
            tread = 0.006 * _ss_np(0.0, 0.5, np.sin(qy * 260.0 + 2.2 * np.abs(qx) * 60.0)) * _ss_np(0.0, -0.010, edge)
            floor1 = float(s0[2]) + tread + 0.05 * qy - 0.015 * (pres - 1.0)
            inside = (edge < 0.0) & (height > floor1)
            if inside.any():
                sink = np.maximum(0.0, height - floor1)
                comp = np.where(inside, np.maximum(comp, _ss_np(0.0, 0.05, sink) * min(1.5, max(0.5, pres))), comp)
                height = np.where(inside, height + (floor1 - height) * _ss_np(0.0, -0.016, edge), height)
                wet = np.where(inside, np.maximum(wet, np.clip(wet_amb + 0.25 * sink * 10.0, 0.0, 1.0)), wet)
            rim = (edge > 0.0) & (edge < 0.13)
            if rim.any():
                outward = edge / (0.026 + 0.022 * ahead)
                ragged = 0.72 * _ss_np(0.13, 0.035, edge)
                add_h = (0.007 + 0.009 * ahead) * outward * np.exp(1.0 - outward) * ragged * pres
                height = np.where(rim, height + add_h, height)
                loose = np.where(rim, np.minimum(1.0, loose + 0.60 * np.exp(-outward * 0.7) * ragged), loose)
        else:
            wx, wy = float(e0[0]) - float(s0[0]), float(e0[1]) - float(s0[1])
            wlen2 = wx * wx + wy * wy
            along = np.clip(((px - float(s0[0])) * wx + (py - float(s0[1])) * wy) / max(wlen2, 1e-9), 0.0, 1.0)
            mx = float(s0[0]) + wx * along
            my = float(s0[1]) + wy * along
            mz = float(s0[2]) + (float(e0[2]) - float(s0[2])) * along
            dist = np.sqrt((px - mx) ** 2 + (py - my) ** 2)
            moved = math.sqrt(wlen2)
            dropped = max(0.0, float(s0[2]) - float(e0[2]))
            deep = np.maximum(0.0, base - (float(e0[2]) - rad)) * pres
            rd = np.maximum(0.0, rad - deep)
            mouth = np.sqrt(np.maximum(1e-6, rad * rad - rd * rd))
            in_b = dist < rad
            if in_b.any():
                under = mz - np.sqrt(np.maximum(0.0, rad * rad - dist * dist))
                dep = in_b & (height > under)
                sink = np.maximum(0.0, height - under)
                comp = np.where(dep, np.maximum(comp, 0.35 * _ss_np(0.0, 0.06, sink) * pres), comp)
                loose = np.where(dep, loose * 0.82, loose)
                height = np.where(dep, under, height)
                wet = np.where(dep, np.maximum(wet, np.clip(wet_amb + 0.18 * sink * 10.0, 0.0, 1.0)), wet)
            outward = (dist - mouth * 0.96) / (0.012 + mouth * 0.54)
            rim_b = (outward > 0.0) & (outward < 6.0) & (deep > 0.002)
            if rim_b.any():
                pile = outward * np.exp(1.0 - outward) * 0.85
                share = deep * moved / (2.0 * mouth) * 0.17 + dropped * 0.26
                height = np.where(rim_b, height + pile * share, height)
                loose = np.where(rim_b, np.minimum(1.0, loose + pile * share * 40.0), loose)

    st[..., 0] = height - base
    st[..., 1] = np.clip(comp, 0.0, 1.0)
    st[..., 2] = np.clip(loose, 0.0, 1.0)
    st[..., 3] = np.clip(wet, 0.0, 1.0)

    # Slump iterations (8-neighbor angle-of-repose transfer).
    repose = max(0.4, min(2.5, float(repose_scale)))
    shifts = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
              (1, 1, 1.41421356), (-1, -1, 1.41421356), (1, -1, 1.41421356), (-1, 1, 1.41421356))
    for _ in range(max(0, min(8, int(slump_steps)))):
        cur_h = base + st[..., 0]
        cur_c = st[..., 1]
        cur_l = st[..., 2]
        gained = np.zeros_like(cur_h)
        for dx, dy, ds in shifts:
            nh = np.roll(np.roll(cur_h, -dy, axis=0), -dx, axis=1)
            nc = np.roll(np.roll(cur_c, -dy, axis=0), -dx, axis=1)
            nl = np.roll(np.roll(cur_l, -dy, axis=0), -dx, axis=1)
            drop = nh - cur_h
            firm = np.maximum(cur_c, nc)
            ls = _ss_np(0.15, 0.7, np.maximum(cur_l, nl)) * (1.0 - firm)
            lim = ((1.05 + 2.2 * firm * firm) * (1.0 - ls) + 0.72 * ls) * repose * cell * ds
            slides = np.maximum(0.0, np.abs(drop) - lim) * 0.12
            gained += np.where(drop >= 0.0, slides, -slides)
        st[..., 0] += gained
        st[..., 2] = np.clip(cur_l + np.abs(gained) * 90.0, 0.0, 1.0)

    # Wind-sheltered refill pass.
    refill = max(0.0, min(1.0, float(refill_amount)))
    if refill > 1e-6:
        tr = st[..., 0].copy()
        around = np.zeros_like(tr)
        for k in range(8):
            a = k * 0.78539816
            around += np.roll(np.roll(tr, -int(round(math.sin(a) * 3.0)), axis=0), -int(round(math.cos(a) * 3.0)), axis=1) * 0.125
        wx, wy = float(wind_xy[0]), float(wind_xy[1])
        wl = math.hypot(wx, wy) or 1.0
        wx, wy = wx / wl, wy / wl
        shelter = np.zeros_like(tr)
        for s_i in range(1, 6):
            dp = (s_i * 0.035) / cell
            up = np.roll(np.roll(tr, int(round(wy * dp)), axis=0), int(round(wx * dp)), axis=1)
            shelter = np.maximum(shelter, up - tr)
        fill = refill * (0.35 + 5.0 * _ss_np(0.0, 0.09, shelter))
        tr = tr + (around - tr) * min(0.6, refill * 2.4)
        tr = np.where(tr < 0.0, tr + np.minimum(-tr, fill * 0.085), tr - np.minimum(tr, refill * tr * 0.55))
        st[..., 0] = tr
        st[..., 1] = np.maximum(0.0, st[..., 1] - refill * 1.4)
        st[..., 2] = np.maximum(0.0, st[..., 2] - refill * 1.5)
        st[..., 3] = np.maximum(wet_amb, st[..., 3] - refill * 0.8)

    return st, "NUMPY"


def run_snow_tracks_native(
    state_rgba,
    stamps=(),
    *,
    base_height=None,
    dirty_tiles=None,
    area_center_xy=(0.0, 0.0),
    area_size_m=12.0,
    wind_xy=(0.93, 0.37),
    slump_steps=2,
    refill_amount=0.0,
    snow_wetness=0.0,
    repose_scale=1.0,
    tile_size=32,
    backend=0,
):
    """Run dirty-tile snow heightfield press/slump/refill on GPU/CPU (fallback to NumPy if absent)."""
    fn = _get_snow_tracks_fn()
    if fn is None:
        return run_snow_tracks_numpy(
            state_rgba, stamps, base_height=base_height, area_center_xy=area_center_xy,
            area_size_m=area_size_m, wind_xy=wind_xy, slump_steps=slump_steps,
            refill_amount=refill_amount, snow_wetness=snow_wetness, repose_scale=repose_scale,
        )
    st = np.ascontiguousarray(state_rgba, dtype=np.float32).copy()
    res = int(st.shape[0])
    ts = max(8, min(128, int(tile_size)))
    if dirty_tiles is None and stamps and refill_amount <= 1e-6:
        dt_arr = compute_dirty_tiles_for_stamps(res, ts, stamps, area_center_xy, area_size_m, pad_tiles=1)
    elif dirty_tiles is not None:
        dt_arr = np.ascontiguousarray(dirty_tiles, dtype=np.int32).reshape(-1, 2)
    else:
        dt_arr = np.empty((0, 2), dtype=np.int32)

    st_list = list(stamps or ())[:256]
    c_stamps = (_SnowStampC * max(1, len(st_list)))()
    for i, s in enumerate(st_list):
        s0 = s.get("start_xyz") or s.get("start") or (0.0, 0.0, 0.0)
        e0 = s.get("end_xyz") or s.get("end") or s0
        c_stamps[i].start_xyz = (ctypes.c_float * 3)(float(s0[0]), float(s0[1]), float(s0[2]))
        c_stamps[i].radius = float(s.get("radius", 0.22))
        c_stamps[i].end_xyz = (ctypes.c_float * 3)(float(e0[0]), float(e0[1]), float(e0[2]))
        c_stamps[i].yaw_rad = float(s.get("yaw_rad", 0.0))
        c_stamps[i].pressure = float(s.get("pressure", 1.0))

    desc = _SnowTracksDescC()
    desc.res = res
    desc.tile_size = ts
    desc.num_dirty_tiles = int(dt_arr.shape[0])
    desc.num_stamps = len(st_list)
    desc.slump_steps = max(0, min(8, int(slump_steps)))
    desc.area_center_xy = (ctypes.c_float * 2)(float(area_center_xy[0]), float(area_center_xy[1]))
    desc.area_size_m = max(0.1, float(area_size_m))
    desc.wind_xy = (ctypes.c_float * 2)(float(wind_xy[0]), float(wind_xy[1]))
    desc.refill_amount = max(0.0, min(1.0, float(refill_amount)))
    desc.snow_wetness = max(0.0, min(1.0, float(snow_wetness)))
    desc.repose_scale = max(0.4, min(2.5, float(repose_scale)))

    bh_arr = np.ascontiguousarray(base_height, dtype=np.float32) if base_height is not None else None
    rc = fn(
        ctypes.byref(desc),
        dt_arr.ctypes.data_as(_c_i32_p) if dt_arr.shape[0] > 0 else ctypes.cast(0, _c_i32_p),
        c_stamps if len(st_list) > 0 else ctypes.cast(0, ctypes.POINTER(_SnowStampC)),
        bh_arr.ctypes.data_as(_c_f32_p) if bh_arr is not None else ctypes.cast(0, _c_f32_p),
        st.ctypes.data_as(_c_f32_p),
        int(backend),
    )
    if rc > 0:
        return st, BACKEND_NAMES.get(int(rc), f"BACKEND_{rc}")
    return run_snow_tracks_numpy(
        state_rgba, stamps, base_height=base_height, area_center_xy=area_center_xy,
        area_size_m=area_size_m, wind_xy=wind_xy, slump_steps=slump_steps,
        refill_amount=refill_amount, snow_wetness=snow_wetness, repose_scale=repose_scale,
    )


def sync_snow_track_image(image_name, state_rgba):
    """Create or update a 32-bit float RGBA Blender image (Non-Color, CHANNEL_PACKED, no half-precision)."""
    import bpy
    st = np.ascontiguousarray(state_rgba, dtype=np.float32)
    h, w = int(st.shape[0]), int(st.shape[1])
    img = bpy.data.images.get(image_name)
    if img is None or img.size[0] != w or img.size[1] != h or not img.is_float:
        if img is not None:
            bpy.data.images.remove(img)
        img = bpy.data.images.new(image_name, width=w, height=h, alpha=True, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    img.alpha_mode = "CHANNEL_PACKED"
    if hasattr(img, "use_half_precision"):
        img.use_half_precision = False
    img.pixels.foreach_set(st.ravel())
    img.update()
    try:
        img.pack()
    except Exception:  # noqa: BLE001
        pass
    return img


def attach_snow_track_gn_displacement(snow_obj, image, *, area_center_xy=(0.0, 0.0), area_size_m=12.0, displace_scale=1.0):
    """Attach non-destructive GN heightfield displacement sampling the 32-bit RGBA track image (zero Dynamic Paint)."""
    import bpy
    mod_name = "Angelo Snow Tracks"
    mod = snow_obj.modifiers.get(mod_name)
    if mod is None or mod.type != "NODES":
        mod = snow_obj.modifiers.new(name=mod_name, type="NODES")
    ng_name = f"Angelo_SnowTracks_GN_{snow_obj.name}"
    ng = bpy.data.node_groups.get(ng_name)
    if ng is None:
        ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    mod.node_group = ng
    nt = ng.nodes
    nt.clear()

    gin = nt.new("NodeGroupInput")
    gout = nt.new("NodeGroupOutput")
    pos = nt.new("GeometryNodeInputPosition")
    sep = nt.new("ShaderNodeSeparateXYZ")
    ng.links.new(pos.outputs["Position"], sep.inputs["Vector"])

    # Map world/local XY to [0..1] UV matching area_center_xy and area_size_m.
    area = max(0.1, float(area_size_m))
    sub_x = nt.new("ShaderNodeMath"); sub_x.operation = "SUBTRACT"
    sub_x.inputs[1].default_value = float(area_center_xy[0]) - 0.5 * area
    div_x = nt.new("ShaderNodeMath"); div_x.operation = "DIVIDE"; div_x.use_clamp = True
    div_x.inputs[1].default_value = area
    ng.links.new(sep.outputs["X"], sub_x.inputs[0]); ng.links.new(sub_x.outputs["Value"], div_x.inputs[0])

    sub_y = nt.new("ShaderNodeMath"); sub_y.operation = "SUBTRACT"
    sub_y.inputs[1].default_value = float(area_center_xy[1]) - 0.5 * area
    div_y = nt.new("ShaderNodeMath"); div_y.operation = "DIVIDE"; div_y.use_clamp = True
    div_y.inputs[1].default_value = area
    ng.links.new(sep.outputs["Y"], sub_y.inputs[0]); ng.links.new(sub_y.outputs["Value"], div_y.inputs[0])

    uv_comb = nt.new("ShaderNodeCombineXYZ")
    ng.links.new(div_x.outputs["Value"], uv_comb.inputs["X"])
    ng.links.new(div_y.outputs["Value"], uv_comb.inputs["Y"])

    tex = nt.new("GeometryNodeImageTexture")
    tex.extension = "EXTEND"
    tex.interpolation = "Linear"
    tex.inputs["Image"].default_value = image
    ng.links.new(uv_comb.outputs["Vector"], tex.inputs["Vector"])

    sep_c = nt.new("FunctionNodeSeparateColor")
    ng.links.new(tex.outputs["Color"], sep_c.inputs["Color"])
    mul_z = nt.new("ShaderNodeMath"); mul_z.operation = "MULTIPLY"
    mul_z.inputs[1].default_value = float(displace_scale)
    ng.links.new(sep_c.outputs["Red"], mul_z.inputs[0])

    off = nt.new("ShaderNodeCombineXYZ")
    ng.links.new(mul_z.outputs["Value"], off.inputs["Z"])

    set_p = nt.new("GeometryNodeSetPosition")
    ng.links.new(gin.outputs["Geometry"], set_p.inputs["Geometry"])
    ng.links.new(off.outputs["Vector"], set_p.inputs["Offset"])
    ng.links.new(set_p.outputs["Geometry"], gout.inputs["Geometry"])
    return mod
