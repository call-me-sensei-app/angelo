# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy RAII wrappers around Angelo's native C++20 volumetric hair, beard & Cards v2 solver (zero bpy)."""

import ctypes as C
import json
import numpy as np

from .ctypes_abi import (
    AH_CARDS_ABI_VERSION_2, AH_CARDS_MOTION_VERSION, AH_CARDS_V2_MAX_TRIANGLES, AH_CARDS_V2_MIN_TRIANGLES,
    AH_CARD_MATERIAL_ALPHA_ATLAS, AH_CARD_MATERIAL_OPAQUE_GRADIENT, AH_CARD_STYLE_ANIME_VROID_TUBE,
    AH_CARD_STYLE_REALISTIC_MH_STRIP, AH_CARD_V2_ALBEDO_ALPHA_SRGB, AH_CARD_V2_ATTR_ID_DEPTH_LINEAR,
    AH_CARD_V2_BAKE_ALL, AH_CARD_V2_NORMAL_FLOW_LINEAR, AH_CARD_V2_SKIP_ATLAS, AhCardsMotionRig,
    AhCardsV2Config, AhCardsV2Output, AnyHairError, MTG_ABI_VERSION, MTG_COLOR_CORNER, MTG_COLOR_NONE,
    MTG_COLOR_VERTEX, MTG_ERR_FRONT_AXIS_AMBIGUOUS, MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME,
    MTG_FACIAL_FLAG_FORCE_OPEN_SHELL, MTG_FACIAL_GROOM_V1_VERSION, MTG_OK, MTG_RGB_LINEAR, MTG_RGB_NORMAL_GL,
    MTG_RGB_SRGB, MTG_ROW_V0_FIRST, MTG_SCALP_FLAG_FLIP_NORMALS, MTG_SCALP_INPUT_V1_VERSION, MTG_WRAP_CLAMP,
    MTG_WRAP_REPEAT, MtgFacialGroomConfig, MtgInputMesh, MtgMaterialView, MtgOutputGroom, MtgScalpInputV1,
    MtgSolveConfig, MtgTextureView, PF32, PI32, PU8, load_anyhair_library,
)
from .presets import (
    resolve_facial_axis, resolve_facial_preset, resolve_flow_precision, resolve_front_axis,
    resolve_groom_preset, resolve_hair_style_preset, resolve_parting_mode,
)

_PLANE_KEYS = {
    AH_CARD_V2_ALBEDO_ALPHA_SRGB: "albedo_alpha", AH_CARD_V2_NORMAL_FLOW_LINEAR: "normal_flow",
    AH_CARD_V2_ATTR_ID_DEPTH_LINEAR: "attr_id_depth",
}


def _require_lib():
    lib = load_anyhair_library()
    if lib is None:
        raise AnyHairError("Native volumetric hair library bf_intern_angelo_anyhair is unavailable")
    return lib


def _copy_array(ptr, shape, dtype):
    total = 1
    for dim in shape:
        total *= int(dim)
    if total == 0 or not ptr:
        return np.zeros(shape, dtype=dtype)
    ct = np.ctypeslib.as_ctypes_type(np.dtype(dtype))
    buf = C.cast(ptr, C.POINTER(ct * total)).contents
    return np.frombuffer(buf, dtype=dtype).reshape(shape).copy()


def _pack_mesh(verts, tris, *, tri_uv=None, normal_uv=None, colors_rgba=None,
               color_domain="NONE", materials=None, tri_mat_slot=None):
    """Build borrowed ``MtgInputMesh`` plus ``keepalive`` list owning all backing numpy/ctypes buffers."""
    keep = []
    v = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
    t = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
    keep.extend([v, t])

    inp = MtgInputMesh()
    inp.struct_size, inp.abi_version = C.sizeof(MtgInputMesh), MTG_ABI_VERSION
    inp.vertex_count, inp.triangle_count = int(len(v)), int(len(t))
    inp.positions_xyz, inp.triangle_indices = v.ctypes.data_as(PF32), t.ctypes.data_as(PI32)

    if tri_uv is not None and len(tri_uv) == len(t):
        uv = np.ascontiguousarray(tri_uv, dtype=np.float32).reshape(len(t), 6)
        keep.append(uv)
        inp.triangle_uv = uv.ctypes.data_as(PF32)
    if normal_uv is not None and len(normal_uv) == len(t):
        nuv = np.ascontiguousarray(normal_uv, dtype=np.float32).reshape(len(t), 6)
        keep.append(nuv)
        inp.normal_triangle_uv = nuv.ctypes.data_as(PF32)

    dom_map = {"NONE": MTG_COLOR_NONE, "VERTEX": MTG_COLOR_VERTEX, "CORNER": MTG_COLOR_CORNER}
    dom = dom_map.get(str(color_domain or "NONE").upper(), MTG_COLOR_NONE)
    if colors_rgba is not None and dom != MTG_COLOR_NONE:
        cols = np.ascontiguousarray(colors_rgba, dtype=np.float32)
        expected = len(v) * 4 if dom == MTG_COLOR_VERTEX else len(t) * 12
        if cols.size == expected:
            keep.append(cols)
            inp.colors_rgba = cols.ctypes.data_as(PF32)
            inp.color_domain = dom

    if materials:
        m_arr = (MtgMaterialView * len(materials))()
        keep.append(m_arr)
        for idx, mat in enumerate(materials):
            mv = m_arr[idx]
            rgb = mat.get("base_color_linear_rgb", (0.18, 0.11, 0.07))
            mv.base_color_linear_rgb[0], mv.base_color_linear_rgb[1], mv.base_color_linear_rgb[2] = float(rgb[0]), float(rgb[1]), float(rgb[2])
            for key, field, default_enc in (
                ("base_color", "base_color", MTG_RGB_SRGB),
                ("normal_gl", "normal_gl", MTG_RGB_NORMAL_GL),
            ):
                tex = mat.get(key)
                if tex is None:
                    continue
                px = np.ascontiguousarray(tex["pixels_rgba"], dtype=np.float32)
                h, w = int(tex["height"]), int(tex["width"])
                if px.size != w * h * 4 or w <= 0 or h <= 0:
                    continue
                tv = MtgTextureView()
                tv.struct_size = C.sizeof(MtgTextureView)
                tv.width = w
                tv.height = h
                tv.row_order = MTG_ROW_V0_FIRST
                tv.row_stride_bytes = w * 16
                tv.byte_count = w * h * 16
                tv.pixels_rgba = px.ctypes.data_as(PF32)
                enc = str(tex.get("encoding", "")).upper()
                tv.encoding = MTG_RGB_LINEAR if enc == "LINEAR" else (MTG_RGB_NORMAL_GL if enc == "NORMAL_GL" else default_enc)
                wrap = MTG_WRAP_CLAMP if str(tex.get("wrap", "REPEAT")).upper() == "CLAMP" else MTG_WRAP_REPEAT
                tv.wrap_u = wrap
                tv.wrap_v = wrap
                keep.extend([px, tv])
                setattr(mv, field, C.pointer(tv))
        inp.materials = m_arr
        inp.material_count = len(materials)
        if tri_mat_slot is not None and len(tri_mat_slot) == len(t):
            slots = np.ascontiguousarray(tri_mat_slot, dtype=np.int32).reshape(len(t))
            keep.append(slots)
            inp.triangle_material_slot = slots.ctypes.data_as(PI32)
    return inp, keep


def _pack_scalp(scalp_verts, scalp_tris, *, scalp_tri_uv=None, face_mask=None, flip_normals=False):
    if scalp_verts is None or scalp_tris is None or len(scalp_tris) == 0:
        return None, []
    smesh, keep = _pack_mesh(scalp_verts, scalp_tris, tri_uv=scalp_tri_uv)
    sc = MtgScalpInputV1()
    sc.struct_size = C.sizeof(MtgScalpInputV1)
    sc.version = MTG_SCALP_INPUT_V1_VERSION
    sc.mesh = C.pointer(smesh)
    sc.flags = MTG_SCALP_FLAG_FLIP_NORMALS if flip_normals else 0
    if face_mask is not None and len(face_mask) == len(scalp_tris):
        fm = np.ascontiguousarray(face_mask, dtype=np.uint8).reshape(len(scalp_tris))
        keep.append(fm)
        sc.face_mask_count = int(len(fm))
        sc.face_mask = fm.ctypes.data_as(PU8)
    keep.extend([smesh, sc])
    return sc, keep


def _copy_groom_output(out, *, origin_offset=None):
    n_c = int(out.curve_count)
    n_p = int(out.point_count)
    off = np.zeros(3, dtype=np.float64) if origin_offset is None else np.asarray(origin_offset, dtype=np.float64).reshape(3)

    positions = _copy_array(out.points.positions_xyz, (n_p, 3), np.float32)
    if np.any(off != 0.0):
        positions = (positions.astype(np.float64) + off[None, :]).astype(np.float32)

    s_nv, s_nt = int(out.scalp.vertex_count), int(out.scalp.triangle_count)
    scalp_verts = _copy_array(out.scalp.positions_xyz, (s_nv, 3), np.float32)
    if s_nv > 0 and np.any(off != 0.0):
        scalp_verts = (scalp_verts.astype(np.float64) + off[None, :]).astype(np.float32)

    stats_json = {}
    if out.stats_json and int(out.stats_json_byte_count) > 0:
        try:
            raw = C.string_at(out.stats_json, int(out.stats_json_byte_count))
            stats_json = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            stats_json = {}

    st = out.stats
    return {
        "curve_count": n_c,
        "point_count": n_p,
        "guide_curve_count": int(st.guide_curve_count),
        "render_curve_count": int(st.render_curve_count),
        "macro_lock_count": int(st.macro_lock_count),
        "offsets": _copy_array(out.curves.offsets, (n_c + 1,), np.int32),
        "root_uv": _copy_array(out.curves.root_uv, (n_c, 2), np.float32),
        "root_triangle": _copy_array(out.curves.root_triangle, (n_c,), np.int32),
        "root_barycentric": _copy_array(out.curves.root_barycentric, (n_c, 3), np.float32),
        "groom_guide": _copy_array(out.curves.groom_guide, (n_c,), np.int32),
        "lock_id": _copy_array(out.curves.lock_id, (n_c,), np.int32),
        "guide_curve_index": _copy_array(out.curves.guide_curve_index, (n_c,), np.int32),
        "volume_layer": _copy_array(out.curves.volume_layer, (n_c,), np.int32),
        "density_key": _copy_array(out.curves.density_key, (n_c,), np.float32),
        "flyaway_key": _copy_array(out.curves.flyaway_key, (n_c,), np.float32),
        "scalp_gather_end": _copy_array(out.curves.scalp_gather_end, (n_c,), np.int32),
        "positions": positions,
        "radius": _copy_array(out.points.radius, (n_p,), np.float32),
        "source_color_rgba": _copy_array(out.points.source_color_rgba, (n_p, 4), np.float32),
        "clump_offset_xyz": _copy_array(out.points.clump_offset_xyz, (n_p, 3), np.float32),
        "finish_allowance": _copy_array(out.points.finish_allowance, (n_p,), np.float32),
        "outward_allowance": _copy_array(out.points.outward_allowance, (n_p,), np.float32),
        "inner_ao": _copy_array(out.points.inner_ao, (n_p,), np.float32),
        "xpbd_bind_u": _copy_array(out.points.xpbd_bind_u, (n_p,), np.float32),
        "scalp_verts": scalp_verts,
        "scalp_tris": _copy_array(out.scalp.triangle_indices, (s_nt, 3), np.int32),
        "scalp_uv": _copy_array(out.scalp.vertex_uv, (s_nv, 2), np.float32),
        "frame": {
            "origin_world": [float(out.frame.origin_world[i]) + float(off[i]) for i in range(3)],
            "world_units_per_canonical_unit": float(out.frame.world_units_per_canonical_unit),
            "front_axis": int(out.frame.front_axis),
            "front_confidence": float(out.frame.front_confidence),
        },
        "stats": {
            "input_vertex_count": int(st.input_vertex_count),
            "input_triangle_count": int(st.input_triangle_count),
            "active_triangle_count": int(st.active_triangle_count),
            "macro_lock_count": int(st.macro_lock_count),
            "guide_curve_count": int(st.guide_curve_count),
            "render_curve_count": int(st.render_curve_count),
            "elapsed_ms": float(st.elapsed_ms),
            "surface_support_p50_mm": float(st.surface_support_p50_mm),
            "surface_support_p90_mm": float(st.surface_support_p90_mm),
        },
        "stats_json": stats_json,
    }


def solve_volumetric_head_groom(
    verts, tris, *, tri_uv=None, normal_uv=None, colors_rgba=None, color_domain="NONE",
    materials=None, tri_mat_slot=None, head_verts=None, head_tris=None,
    scalp_verts=None, scalp_tris=None, scalp_tri_uv=None, scalp_mask=None, scalp_flip_normals=False,
    groom_preset=None, hair_style_preset="DEFAULT", strand_count=None, points_per_curve=None,
    max_macro_locks=0, front_axis="AUTO", parting_mode="AUTO", flow_precision="AUTO",
    seed=519201, root_radius_mm=None, tip_radius_mm=None, volume_loft=1.0,
    scalp_inset_ratio=0.022, head_clearance_mm=1.5, depth_step_mm=2.5,
    meters_per_world_unit=1.0, fallback_color=(0.18, 0.11, 0.07), origin_offset=None,
):
    """Run native C++20 volumetric head-hair groom solver (ABI 101)."""
    lib = _require_lib()
    src, keep = _pack_mesh(
        verts, tris, tri_uv=tri_uv, normal_uv=normal_uv, colors_rgba=colors_rgba,
        color_domain=color_domain, materials=materials, tri_mat_slot=tri_mat_slot,
    )
    style_key, style = resolve_hair_style_preset(hair_style_preset)
    gp_pair = resolve_groom_preset(groom_preset)
    gp_key, gp = gp_pair if gp_pair is not None else (None, None)

    cfg = MtgSolveConfig()
    cfg.struct_size, cfg.abi_version = C.sizeof(MtgSolveConfig), MTG_ABI_VERSION
    cfg.front_axis = resolve_front_axis(front_axis)
    cfg.parting_mode = resolve_parting_mode(parting_mode)
    cfg.seed = int(seed)
    eff_strands = int(strand_count if strand_count is not None else (gp["strand_count"] if gp else 20000))
    eff_pts = int(points_per_curve if points_per_curve is not None else (gp["points_per_curve"] if gp else 24))
    cfg.strand_count, cfg.points_per_curve = eff_strands, eff_pts
    cfg.max_macro_locks = max(0, int(max_macro_locks or 0))
    cfg.thread_count = 0
    cfg.flow_precision = resolve_flow_precision(flow_precision)
    cfg.meters_per_world_unit = max(1e-6, float(meters_per_world_unit))
    r_root = float(root_radius_mm if root_radius_mm is not None else style["root_radius_mm"])
    r_tip = float(tip_radius_mm if tip_radius_mm is not None else style["tip_radius_mm"])
    cfg.root_radius_mm = max(1e-4, r_root)
    cfg.tip_radius_mm = max(1e-4, min(r_tip, cfg.root_radius_mm))
    cfg.volume_loft = float(np.clip(style.get("volume_loft", 1.0) if volume_loft is None else volume_loft, 0.3, 2.0))
    cfg.scalp_inset_ratio = float(np.clip(scalp_inset_ratio, 0.0, 0.95))
    cfg.head_clearance_mm = max(0.0, float(head_clearance_mm))
    cfg.depth_step_mm = max(0.2, float(depth_step_mm))
    for i in range(3):
        cfg.fallback_color_linear_rgb[i] = float(np.clip(fallback_color[i], 0.0, 1.0))

    if head_verts is not None and head_tris is not None and len(head_tris) > 0:
        hmesh, hkeep = _pack_mesh(head_verts, head_tris)
        keep.extend(hkeep)
        keep.append(hmesh)
        cfg.head_mesh = C.pointer(hmesh)

    sc, skeep = _pack_scalp(
        scalp_verts, scalp_tris, scalp_tri_uv=scalp_tri_uv,
        face_mask=scalp_mask, flip_normals=scalp_flip_normals,
    )
    keep.extend(skeep)

    out = MtgOutputGroom()
    out.struct_size = C.sizeof(MtgOutputGroom)
    out.abi_version = MTG_ABI_VERSION
    used_fallback = False
    try:
        rc = int(lib.mtg_solve_groom_ex(C.byref(src), C.byref(cfg), C.byref(sc) if sc is not None else None, C.byref(out)))
        if rc == MTG_ERR_FRONT_AXIS_AMBIGUOUS and str(front_axis or "AUTO").upper() == "AUTO":
            lib.mtg_free_groom(C.byref(out))
            out = MtgOutputGroom()
            out.struct_size, out.abi_version = C.sizeof(MtgOutputGroom), MTG_ABI_VERSION
            cfg.front_axis = resolve_front_axis("-Y")
            rc = int(lib.mtg_solve_groom_ex(C.byref(src), C.byref(cfg), C.byref(sc) if sc is not None else None, C.byref(out)))
            used_fallback = True
        if rc != MTG_OK:
            err = (lib.mtg_last_error() or b"").decode("utf-8", errors="replace")
            raise AnyHairError(f"Volumetric hair solve failed (status {rc}): {err}", status=rc)
        res = _copy_groom_output(out, origin_offset=origin_offset)
        res["groom_mode"] = "HEAD_HAIR"
        res["frame"]["front_axis_fallback_used"] = used_fallback
        res["effective"] = {
            "groom_preset": gp_key, "hair_style_preset": style_key, "strand_count": eff_strands,
            "points_per_curve": eff_pts, "max_macro_locks": int(cfg.max_macro_locks),
            "parting_mode": str(parting_mode or "AUTO").upper(),
            "flow_precision": str(flow_precision or "AUTO").upper(),
            "front_axis_fallback_used": used_fallback,
        }
        return res
    finally:
        lib.mtg_free_groom(C.byref(out))


def solve_volumetric_facial_groom(
    verts, tris, *, tri_uv=None, normal_uv=None, colors_rgba=None, color_domain="NONE",
    materials=None, tri_mat_slot=None, base_verts=None, base_tris=None, base_tri_uv=None,
    base_mask=None, base_flip_normals=False, collider_verts=None, collider_tris=None,
    facial_preset="SHORT_BEARD", topology_mode="AUTO", forward_axis="AUTO", up_axis="+Z",
    strand_count=0, guide_count=0, points_per_curve=0, seed=519201,
    auto_scale_normalize=True, length_scale=1.0, density_scale=1.0, width_scale=1.0,
    launch_angle_deg=0.0, clump_strength=None, frizz_strength=None, curl_strength=None,
    edge_feather=None, mouth_setback_mm=0.0, manual_scale_mult=1.0, origin_offset=None,
):
    """Run native C++20 sculpted facial-hair / beard mesh-to-groom solver."""
    lib = _require_lib()
    src, keep = _pack_mesh(
        verts, tris, tri_uv=tri_uv, normal_uv=normal_uv, colors_rgba=colors_rgba,
        color_domain=color_domain, materials=materials, tri_mat_slot=tri_mat_slot,
    )
    pkey, pspec = resolve_facial_preset(facial_preset)
    ls_mul, ds_mul, ws_mul = pspec["scales"]
    topo = str(topology_mode or "AUTO").upper()
    if topo not in ("AUTO", "OPEN_SHELL", "CLOSED_VOLUME"):
        raise ValueError(f"Unsupported facial_topology_mode: {topology_mode!r}")

    cfg = MtgFacialGroomConfig()
    cfg.struct_size, cfg.version, cfg.preset = C.sizeof(MtgFacialGroomConfig), MTG_FACIAL_GROOM_V1_VERSION, int(pspec["native"])
    cfg.flags = (MTG_FACIAL_FLAG_FORCE_OPEN_SHELL if topo == "OPEN_SHELL" else (MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME if topo == "CLOSED_VOLUME" else 0))
    cfg.guide_count, cfg.render_count, cfg.points_per_curve = max(0, int(guide_count or 0)), max(0, int(strand_count or 0)), max(0, int(points_per_curve or 0))
    cfg.seed = int(seed)
    cfg.forward_axis, cfg.up_axis = resolve_facial_axis(forward_axis, 0), resolve_facial_axis(up_axis, 5)
    cfg.auto_scale_normalize, cfg.thread_count = (1 if auto_scale_normalize else 0), 0
    cfg.length_scale, cfg.density_scale, cfg.width_scale = max(0.05, float(length_scale) * ls_mul), max(0.01, float(density_scale) * ds_mul), max(0.05, min(16.0, float(width_scale) * ws_mul))
    cfg.launch_angle_deg = float(np.clip(float(launch_angle_deg) if float(launch_angle_deg) > 0.0 else float(pspec.get("launch_deg", 0.0)), 0.0, 85.0))
    cfg.clump_strength = float(np.clip(pspec["clump"] if clump_strength is None else clump_strength, 0.0, 1.0))
    cfg.frizz_strength = float(np.clip(pspec["frizz"] if frizz_strength is None else frizz_strength, 0.0, 1.0))
    cfg.curl_strength = float(np.clip(pspec["curl"] if curl_strength is None else curl_strength, 0.0, 1.0))
    cfg.edge_feather = float(np.clip(pspec["feather"] if edge_feather is None else edge_feather, 0.0, 1.0))
    cfg.mouth_setback = float(np.clip(mouth_setback_mm, 0.0, 25.0))
    cfg.manual_scale_mult = max(1e-3, float(manual_scale_mult))

    base_sc, bkeep = _pack_scalp(
        base_verts, base_tris, scalp_tri_uv=base_tri_uv, face_mask=base_mask, flip_normals=base_flip_normals,
    )
    keep.extend(bkeep)
    if base_sc is not None:
        cfg.base_mesh = C.pointer(base_sc)
    if collider_verts is not None and collider_tris is not None and len(collider_tris) > 0:
        cmesh, ckeep = _pack_mesh(collider_verts, collider_tris)
        keep.extend(ckeep)
        keep.append(cmesh)
        cfg.collider_mesh = C.pointer(cmesh)

    out = MtgOutputGroom()
    out.struct_size = C.sizeof(MtgOutputGroom)
    out.abi_version = MTG_ABI_VERSION
    try:
        rc = int(lib.mtg_solve_facial_groom_v1(C.byref(src), C.byref(cfg), C.byref(out)))
        if rc != MTG_OK:
            err = (lib.mtg_last_error() or b"").decode("utf-8", errors="replace")
            raise AnyHairError(f"Facial beard groom solve failed (status {rc}): {err}", status=rc)
        res = _copy_groom_output(out, origin_offset=origin_offset)
        res["groom_mode"], res["facial_preset"] = "FACIAL_HAIR", pkey
        n_c = int(res["curve_count"])
        avg_pts = int(round(res["point_count"] / n_c)) if n_c > 0 else 0
        res["effective"] = {
            "facial_preset": pkey, "native_preset_id": int(pspec["native"]), "topology_mode": topo,
            "curve_count": n_c, "guide_curve_count": int(res["guide_curve_count"]), "points_per_curve": avg_pts,
        }
        return res
    finally:
        lib.mtg_free_groom(C.byref(out))


def solve_hair_cards_v2(
    verts, tris, *, tri_uv=None, normal_uv=None, colors_rgba=None, color_domain="NONE",
    materials=None, tri_mat_slot=None, head_verts=None, head_tris=None,
    scalp_verts=None, scalp_tris=None, scalp_tri_uv=None, scalp_mask=None, scalp_flip_normals=False,
    card_style="ANIME_BLADES", triangle_budget=16000, atlas_resolution=1024,
    front_axis="AUTO", parting_mode="AUTO", flow_precision="STANDARD", seed=519201,
    skip_atlas=False, fallback_color=(0.18, 0.11, 0.07), origin_offset=None,
):
    """Run native C++20 Hair Cards v2 solver (``ANIME_BLADES`` VRoid tubes or ``REALISTIC_LAYERS`` MH strips)."""
    lib = _require_lib()
    src, keep = _pack_mesh(
        verts, tris, tri_uv=tri_uv, normal_uv=normal_uv, colors_rgba=colors_rgba,
        color_domain=color_domain, materials=materials, tri_mat_slot=tri_mat_slot,
    )
    scfg = MtgSolveConfig()
    scfg.struct_size = C.sizeof(MtgSolveConfig)
    scfg.abi_version = MTG_ABI_VERSION
    scfg.front_axis = resolve_front_axis(front_axis)
    scfg.parting_mode = resolve_parting_mode(parting_mode)
    scfg.seed = int(seed)
    scfg.flow_precision = resolve_flow_precision(flow_precision)
    scfg.meters_per_world_unit = 1.0
    scfg.root_radius_mm = 0.108
    scfg.tip_radius_mm = 0.028
    scfg.volume_loft = 1.0
    scfg.scalp_inset_ratio = 0.022
    scfg.head_clearance_mm = 1.5
    scfg.depth_step_mm = 2.5
    for i in range(3):
        scfg.fallback_color_linear_rgb[i] = float(np.clip(fallback_color[i], 0.0, 1.0))
    if head_verts is not None and head_tris is not None and len(head_tris) > 0:
        hm, hk = _pack_mesh(head_verts, head_tris)
        keep.extend(hk)
        keep.append(hm)
        scfg.head_mesh = C.pointer(hm)

    is_anime = str(card_style or "ANIME_BLADES").upper() in ("ANIME", "ANIME_BLADES", "ANIME_VROID")
    budget = int(np.clip(int(triangle_budget), AH_CARDS_V2_MIN_TRIANGLES, AH_CARDS_V2_MAX_TRIANGLES))
    ares = min((256, 512, 1024, 2048, 4096), key=lambda x: abs(x - int(atlas_resolution)))
    ccfg = AhCardsV2Config()
    ccfg.struct_size = C.sizeof(AhCardsV2Config)
    ccfg.abi_version = AH_CARDS_ABI_VERSION_2
    ccfg.style_mode = AH_CARD_STYLE_ANIME_VROID_TUBE if is_anime else AH_CARD_STYLE_REALISTIC_MH_STRIP
    ccfg.material_mode = AH_CARD_MATERIAL_OPAQUE_GRADIENT if is_anime else AH_CARD_MATERIAL_ALPHA_ATLAS
    ccfg.seed = int(seed)
    ccfg.triangle_budget = budget
    ccfg.atlas_width = min(ares, 1024) if is_anime else ares
    ccfg.atlas_height = (1024 if ares <= 512 else min(max(ares, 1024), 2048)) if is_anime else ares
    ccfg.tile_count = 1 if is_anime else (20 if ares >= 4096 else 16)
    ccfg.atlas_plane_mask = AH_CARD_V2_BAKE_ALL
    ccfg.flags = AH_CARD_V2_SKIP_ATLAS if skip_atlas else 0
    sc, skeep = _pack_scalp(
        scalp_verts, scalp_tris, scalp_tri_uv=scalp_tri_uv, face_mask=scalp_mask, flip_normals=scalp_flip_normals,
    )
    keep.extend(skeep)
    if sc is not None:
        ccfg.scalp = C.pointer(sc)
    out = AhCardsV2Output()
    out.struct_size, out.abi_version = C.sizeof(AhCardsV2Output), AH_CARDS_ABI_VERSION_2
    off = np.zeros(3, dtype=np.float64) if origin_offset is None else np.asarray(origin_offset, dtype=np.float64).reshape(3)
    used_fallback = False
    try:
        rc = int(lib.ah_solve_cards_v2(C.byref(src), C.byref(scfg), C.byref(ccfg), C.byref(out)))
        if rc == MTG_ERR_FRONT_AXIS_AMBIGUOUS and str(front_axis or "AUTO").upper() == "AUTO":
            lib.ah_free_cards_v2(C.byref(out))
            out = AhCardsV2Output(); out.struct_size, out.abi_version = C.sizeof(AhCardsV2Output), AH_CARDS_ABI_VERSION_2
            scfg.front_axis = resolve_front_axis("-Y")
            rc = int(lib.ah_solve_cards_v2(C.byref(src), C.byref(scfg), C.byref(ccfg), C.byref(out)))
            used_fallback = True
        if rc != MTG_OK:
            err = (lib.ah_cards_last_error() or b"").decode("utf-8", errors="replace")
            raise AnyHairError(f"Hair Cards v2 solve failed (status {rc}): {err}", status=rc)
        nv, ni, nq, nc = int(out.vertex_count), int(out.index_count), int(out.quad_index_count), int(out.card_count)
        v_raw = _copy_array(out.vertices, (nv, 10), np.float32) if nv > 0 else np.zeros((0, 10), dtype=np.float32)
        verts_out = (v_raw[:, 0:3].astype(np.float64) + off[None, :]).astype(np.float32) if (nv > 0 and np.any(off != 0.0)) else v_raw[:, 0:3].copy()
        normals_out, colors_out = v_raw[:, 3:6].copy(), v_raw[:, 6:10].copy()
        indices = _copy_array(out.indices, (ni // 3, 3), np.uint32).astype(np.int32) if ni else np.zeros((0, 3), dtype=np.int32)
        quads = _copy_array(out.quad_indices, (nq // 4, 4), np.uint32).astype(np.int32) if nq else np.zeros((0, 4), dtype=np.int32)
        index_uv = _copy_array(out.index_uv, (ni, 2), np.float32) if ni else np.zeros((0, 2), dtype=np.float32)
        quad_uv = _copy_array(out.quad_index_uv, (nq, 2), np.float32) if nq else np.zeros((0, 2), dtype=np.float32)
        ranges = [
            {
                "first_vertex": int(r.first_vertex), "vertex_count": int(r.vertex_count),
                "first_index": int(r.first_index), "index_count": int(r.index_count),
                "first_quad_index": int(r.first_quad_index), "quad_index_count": int(r.quad_index_count),
                "structural_lock_id": int(r.structural_lock_id), "component_id": int(r.component_id),
                "feature_role": int(r.feature_role), "layer_role": int(r.layer_role),
                "tip_archetype": int(r.tip_archetype), "tile_index": int(r.tile_index),
                "is_closed_tube": int(r.is_closed_tube), "flags": int(r.flags),
            }
            for r in (out.cards[idx] for idx in range(nc))
        ]
        planes = {}
        for idx in range(int(out.atlas_plane_count)):
            pl = out.atlas_planes[idx]
            key = _PLANE_KEYS.get(int(pl.semantic), f"plane_{int(pl.semantic)}")
            planes[key] = {"width": int(pl.width), "height": int(pl.height), "pixels": _copy_array(pl.pixels, (int(pl.height), int(pl.width), 4), np.uint8)}
        motion_meta = {"available": False, "guides": 0, "groups": 0}
        rig = AhCardsMotionRig()
        rig.struct_size, rig.version = C.sizeof(AhCardsMotionRig), AH_CARDS_MOTION_VERSION
        if int(lib.ah_cards_motion_rig_v2(C.byref(out), C.byref(rig))) == MTG_OK and int(rig.guide_count) > 0:
            motion_meta = {"available": True, "guides": int(rig.guide_count), "points": int(rig.point_count), "rows": int(rig.row_count), "groups": int(rig.group_count)}
        alb_pl = planes.get("albedo_alpha") or {}
        eff_aw, eff_ah = int(alb_pl.get("width", ccfg.atlas_width)), int(alb_pl.get("height", ccfg.atlas_height))
        warns = [w for w in (
            "front_axis_auto_ambiguous_fallback_neg_y" if used_fallback else "",
            f"triangle_budget_clamped:{int(triangle_budget)}->{budget}" if int(triangle_budget) != budget else "",
            f"atlas_resolution_adjusted:{int(atlas_resolution)}->{eff_aw}x{eff_ah}" if (int(atlas_resolution) != eff_aw or int(atlas_resolution) != eff_ah) else "",
        ) if w]
        return {
            "card_style": "ANIME_BLADES" if is_anime else "REALISTIC_LAYERS",
            "material_mode": "OPAQUE" if int(out.material_mode) == AH_CARD_MATERIAL_OPAQUE_GRADIENT else "ALPHA",
            "has_baked_ao": False, "warnings": warns, "front_axis_fallback_used": used_fallback,
            "vertices": verts_out, "normals": normals_out, "colors": colors_out,
            "indices": indices, "quads": quads, "index_uv": index_uv, "quad_index_uv": quad_uv,
            "card_ranges": ranges, "atlas_planes": planes, "motion_rig": motion_meta,
            "stats": {
                "vertex_count": nv, "triangle_count": ni // 3, "quad_count": nq // 4, "card_count": nc,
                "tile_count": int(out.tile_count), "structural_lock_count": int(out.structural_lock_count),
                "triangle_budget": int(out.triangle_budget), "requested_triangle_budget": int(triangle_budget),
                "atlas_width": eff_aw, "atlas_height": eff_ah,
                "closed_tube_count": sum(1 for r in ranges if r["is_closed_tube"]),
                "stage02_ms": float(out.stage02_ms), "backend_ms": float(out.backend_ms), "atlas_ms": float(out.atlas_ms),
            },
        }
    finally:
        lib.ah_free_cards_v2(C.byref(out))
