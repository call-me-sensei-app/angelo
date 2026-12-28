# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rest-Bound Stroke Shell (RBSS) multi-pass 3D brush ribbon layout solver.

Solves all 8 painterly passes (UNDERPAINT + BASE, FILL, LICHEN, MOSS, DABS, FLECKS, FOLIAGE, WATER)
deterministically in rest space using vectorized NumPy + ``mathutils.bvhtree.BVHTree`` (zero BMesh
hot loops, zero UV requirement, robust to non-manifold or degenerate clay meshes).

Key Opus 5.6 XHigh visual & deformation invariants:
- Snaps only the 3-point stroke centerline; builds ribbon width in the bound triangle's tangent
  frame ``(e1, e2, n)`` so deformed/rigged meshes stretch and rotate cleanly without tearing.
- Clustered convex-ridge overhang (30-40% of ridge strokes overhang 0.15-0.35x width) so geometry
  itself produces authentic painterly silhouette breaks.
- Unique per-stroke monotonic lift ``h(pass, rank)`` eliminates Z-fighting without overlap-graph
  coloring overhead.
- Precomputes 16-ray hemisphere cavity/AO, per-stroke ``pa_load`` glaze overlap count, and
  lighting-independent tonal dabs so noon->sunset relighting never bakes stale shadows.
"""

from __future__ import annotations

import math
import time

import numpy as np

from .brush_atlas import tile_uv_bounds
from .math_layout import (
    adaptive_stroke_rows,
    blue_noise_hash_select,
    catmull_rom_3pt,
    compute_lift_budget,
    estimate_stroke_budget,
    linear_to_oklab,
    oklab_to_linear,
    projected_stroke_width_px,
    quantized_layout_hash,
    shift_oklab_lch,
    splitmix64_u01,
    splitmix64_u01_vec,
    srgb_to_linear,
    unique_stroke_lift,
)
from .spec import (
    ATLAS_GRID_SIZE,
    MAX_PROXY_VERTS,
    MAX_SHELL_VERTS,
    MAX_STROKES_LIMIT,
    PASS_TO_ID,
    get_style_preset,
)

# 16 deterministic stratified upper-hemisphere unit directions for cavity/AO rays.
_HEMI_DIRS = np.array(
    [
        (
            math.sin(math.acos(1.0 - (i + 0.5) / 16.0)) * math.cos(2.0 * math.pi * ((i * 0.61803398875) % 1.0)),
            math.sin(math.acos(1.0 - (i + 0.5) / 16.0)) * math.sin(2.0 * math.pi * ((i * 0.61803398875) % 1.0)),
            1.0 - (i + 0.5) / 16.0,
        )
        for i in range(16)
    ],
    dtype=np.float64,
)

# Naturalistic ochre-green lichen & damp-ledge moss palettes (sRGB -> linear).
_LICHEN_PALETTE = (
    srgb_to_linear((0.52, 0.56, 0.30)),
    srgb_to_linear((0.62, 0.60, 0.34)),
    srgb_to_linear((0.44, 0.50, 0.28)),
)
_MOSS_PALETTE = (
    srgb_to_linear((0.20, 0.42, 0.16)),
    srgb_to_linear((0.28, 0.50, 0.20)),
    srgb_to_linear((0.15, 0.33, 0.13)),
)
_FOLIAGE_PALETTE = (
    srgb_to_linear((0.26, 0.48, 0.18)),
    srgb_to_linear((0.36, 0.56, 0.22)),
    srgb_to_linear((0.18, 0.38, 0.15)),
)


def _normalize_rows(arr: np.ndarray, fallback=(0.0, 0.0, 1.0)) -> np.ndarray:
    lens = np.linalg.norm(arr, axis=1, keepdims=True)
    out = np.empty_like(arr, dtype=np.float64)
    good = (lens[:, 0] > 1e-12)
    out[good] = arr[good] / lens[good]
    out[~good] = fallback
    return out


def _tangent_bases_vec(normals: np.ndarray):
    """Vectorized orthonormal tangent bases ``(t0, b0)`` for ``(N, 3)`` unit normals."""
    ref = np.zeros_like(normals)
    high_z = np.abs(normals[:, 2]) > 0.9
    ref[high_z] = (0.0, 1.0, 0.0)
    ref[~high_z] = (0.0, 0.0, 1.0)
    t0 = _normalize_rows(np.cross(ref, normals), fallback=(1.0, 0.0, 0.0))
    b0 = np.cross(normals, t0)
    return t0, b0


def _barycentric_in_tri(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray):
    """Exact clamped barycentric coordinates of point ``p`` in triangle ``(a, b, c)``."""
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-18:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    # Clamp inside triangle to prevent extrapolation spikes on degenerate edges
    u = max(0.0, u)
    v = max(0.0, v)
    w = max(0.0, w)
    s = u + v + w
    if s <= 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return (u / s, v / s, w / s)


def _triangle_frame(v0: np.ndarray, v1: np.ndarray, v2: np.ndarray):
    """Orthonormal triangle basis ``(e1, e2, n)`` matching ``geo_nodes.py`` exact order."""
    edge = v1 - v0
    elen = float(np.linalg.norm(edge))
    if elen > 1e-12:
        e1 = edge / elen
    else:
        e1 = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    raw_n = np.cross(edge, v2 - v0)
    nlen = float(np.linalg.norm(raw_n))
    if nlen > 1e-12:
        n = raw_n / nlen
    else:
        n = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    e2 = np.cross(n, e1)
    return e1, e2, n


def _hash_noise_3d(pts: np.ndarray, scale: float, seed: int) -> np.ndarray:
    """Fast vectorized 3D value noise in [0, 1] for deterministic lichen/moss patches."""
    p = pts * float(scale)
    ip = np.floor(p).astype(np.int64)
    fp = p - ip
    u = fp * fp * (3.0 - 2.0 * fp)

    def _h(ix, iy, iz):
        with np.errstate(over="ignore"):
            h = (
                (ix.astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15))
                ^ (iy.astype(np.uint64) * np.uint64(0xBF58476D1CE4E5B9))
                ^ (iz.astype(np.uint64) * np.uint64(0x94D049BB133111EB))
                ^ np.uint64(int(seed) & ((1 << 64) - 1))
            )
            h = (h ^ (h >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
            h = (h ^ (h >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
            h = h ^ (h >> np.uint64(31))
        return (h >> np.uint64(40)).astype(np.float64) * (1.0 / 16777216.0)

    c000 = _h(ip[:, 0], ip[:, 1], ip[:, 2])
    c100 = _h(ip[:, 0] + 1, ip[:, 1], ip[:, 2])
    c010 = _h(ip[:, 0], ip[:, 1] + 1, ip[:, 2])
    c110 = _h(ip[:, 0] + 1, ip[:, 1] + 1, ip[:, 2])
    c001 = _h(ip[:, 0], ip[:, 1], ip[:, 2] + 1)
    c101 = _h(ip[:, 0] + 1, ip[:, 1], ip[:, 2] + 1)
    c011 = _h(ip[:, 0], ip[:, 1] + 1, ip[:, 2] + 1)
    c111 = _h(ip[:, 0] + 1, ip[:, 1] + 1, ip[:, 2] + 1)

    c00 = c000 + (c100 - c000) * u[:, 0]
    c10 = c010 + (c110 - c010) * u[:, 0]
    c01 = c001 + (c101 - c001) * u[:, 0]
    c11 = c011 + (c111 - c011) * u[:, 0]
    c0 = c00 + (c10 - c00) * u[:, 1]
    c1 = c01 + (c11 - c01) * u[:, 1]
    return c0 + (c1 - c0) * u[:, 2]


_DEFORM_MOD_TYPES = frozenset({
    "ARMATURE", "LATTICE", "CURVE", "CAST", "SIMPLE_DEFORM", "WAVE", "DISPLACE",
    "SHRINKWRAP", "HOOK", "MESH_DEFORM", "SURFACE_DEFORM", "CORRECTIVE_SMOOTH",
    "SMOOTH", "LAPLACIANSMOOTH", "LAPLACIANDEFORM", "WARP", "CLOTH", "SOFT_BODY",
    "COLLISION",
})


def _world_up_in_local(obj) -> np.ndarray:
    """Return unit world +Z direction expressed in ``obj``'s local space (P1-5)."""
    if obj is None or not hasattr(obj, "matrix_world"):
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    from mathutils import Vector

    try:
        inv3 = obj.matrix_world.to_3x3().inverted_safe()
        v = inv3 @ Vector((0.0, 0.0, 1.0))
        arr = np.array([float(v.x), float(v.y), float(v.z)], dtype=np.float64)
        ln = float(np.linalg.norm(arr))
        if ln > 1e-8 and np.all(np.isfinite(arr)):
            return arr / ln
    except Exception:
        pass
    return np.array([0.0, 0.0, 1.0], dtype=np.float64)


def _srgb_to_linear_np(arr: np.ndarray) -> np.ndarray:
    """Vectorized IEC 61966-2-1 sRGB -> scene-linear conversion for byte image pixels (P1-9)."""
    c = np.clip(arr.astype(np.float32, copy=False), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, np.power((c + 0.055) / 1.055, 2.4)).astype(np.float32)


def _extract_material_pigments(obj):
    """Extract per-slot linear RGB colors and optional packed/loaded image arrays from ``obj``."""
    slots = []
    for slot in getattr(obj, "material_slots", ()):
        mat = slot.material
        color = (0.52, 0.50, 0.46)
        img_arr = None
        img_w = img_h = 0
        if mat is not None:
            dc = getattr(mat, "diffuse_color", None)
            if dc is not None and len(dc) >= 3:
                color = (float(dc[0]), float(dc[1]), float(dc[2]))
            nt = getattr(mat, "node_tree", None) if getattr(mat, "use_nodes", False) else None
            if nt is not None:
                bsdf = next((n for n in nt.nodes if n.type in {"BSDF_PRINCIPLED", "BSDF_DIFFUSE", "EMISSION"}), None)
                if bsdf is not None:
                    cin = bsdf.inputs.get("Base Color") or bsdf.inputs.get("Color")
                    if cin is not None:
                        dv = getattr(cin, "default_value", None)
                        if dv is not None and len(dv) >= 3:
                            color = (float(dv[0]), float(dv[1]), float(dv[2]))
                        if cin.is_linked:
                            src_n = cin.links[0].from_node
                            if src_n.type == "TEX_IMAGE" and src_n.image is not None:
                                im = src_n.image
                                w, h = int(im.size[0]), int(im.size[1])
                                if w > 0 and h > 0 and w * h <= 4096 * 4096:
                                    try:
                                        buf = np.empty(w * h * 4, dtype=np.float32)
                                        im.pixels.foreach_get(buf)
                                        rgb = buf.reshape((h, w, 4))[:, :, :3]
                                        # Byte textures in Blender expose sRGB-encoded pixels via Image.pixels (P1-9)
                                        is_float = bool(getattr(im, "is_float", False))
                                        cs_name = str(getattr(getattr(im, "colorspace_settings", None), "name", "sRGB") or "sRGB").lower()
                                        if (not is_float) and ("linear" not in cs_name) and ("non-color" not in cs_name) and ("raw" not in cs_name):
                                            rgb = _srgb_to_linear_np(rgb)
                                        img_arr = rgb
                                        img_w, img_h = w, h
                                    except Exception:
                                        img_arr = None
        slots.append({"color": color, "img": img_arr, "w": img_w, "h": img_h})
    if not slots:
        slots.append({"color": (0.52, 0.50, 0.46), "img": None, "w": 0, "h": 0})
    return slots


def extract_surface_data(obj, depsgraph=None, *, base_color_override=None):
    """Extract clean triangle-soup rest surface data, BVHTree, and pigment sampler from mesh ``obj``.

    Honors generative modifiers (Mirror, Array, Solidify, Subsurf, Bevel, Boolean, etc.) via
    ``depsgraph`` (P0-2) while keeping deforming-rig base topology when only Subsurf + Armature/ShapeKey
    is present, and filters degenerate zero-area triangles (``area < 1e-12 * D^2``).
    """
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    raw_mesh = obj.data
    active_mods = [m for m in getattr(obj, "modifiers", ()) if getattr(m, "show_viewport", True) or getattr(m, "show_render", True)]
    gen_mods = [m for m in active_mods if m.type not in _DEFORM_MOD_TYPES]
    has_deform = any(m.type in _DEFORM_MOD_TYPES for m in active_mods) or bool(getattr(raw_mesh, "shape_keys", None))
    non_subsurf_gen = [m for m in gen_mods if m.type != "SUBSURF"]

    use_eval = bool(depsgraph is not None and (non_subsurf_gen or (gen_mods and not has_deform)))
    eval_obj = None
    mesh = raw_mesh
    from_evaluated = False
    if use_eval:
        try:
            eval_obj = obj.evaluated_get(depsgraph)
            eval_mesh = eval_obj.to_mesh()
            if eval_mesh is not None and len(eval_mesh.vertices) > 0 and len(eval_mesh.polygons) > 0:
                mesh = eval_mesh
                from_evaluated = True
        except Exception:
            eval_obj = None
            mesh = raw_mesh
            from_evaluated = False

    try:
        n_verts = len(mesh.vertices)
        if n_verts == 0 or len(mesh.polygons) == 0:
            raise ValueError("EMPTY_TARGET: target mesh has no faces")

        verts = np.empty(n_verts * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", verts)
        verts = verts.reshape((n_verts, 3)).astype(np.float64)

        vnormals = np.empty(n_verts * 3, dtype=np.float32)
        mesh.vertices.foreach_get("normal", vnormals)
        vnormals = _normalize_rows(vnormals.reshape((n_verts, 3)).astype(np.float64))

        mesh.calc_loop_triangles()
        n_lt = len(mesh.loop_triangles)
        if n_lt == 0:
            raise ValueError("EMPTY_TARGET: target mesh has zero triangulated faces")

        tri_verts = np.empty(n_lt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tri_verts)
        tri_verts = tri_verts.reshape((n_lt, 3))

        tri_loops = np.empty(n_lt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", tri_loops)
        tri_loops = tri_loops.reshape((n_lt, 3))

        tri_mats = np.empty(n_lt, dtype=np.int32)
        mesh.loop_triangles.foreach_get("material_index", tri_mats)

        bb_min = verts.min(axis=0)
        bb_max = verts.max(axis=0)
        diag = float(np.linalg.norm(bb_max - bb_min))
        if not math.isfinite(diag) or diag < 1e-6:
            raise ValueError("EMPTY_TARGET: target mesh has degenerate zero bounds")

        v0 = verts[tri_verts[:, 0]]
        v1 = verts[tri_verts[:, 1]]
        v2 = verts[tri_verts[:, 2]]
        cross = np.cross(v1 - v0, v2 - v0)
        areas = 0.5 * np.linalg.norm(cross, axis=1)
        min_area = 1e-12 * diag * diag
        valid_mask = np.isfinite(areas) & (areas >= min_area)
        dropped_tris = int(n_lt - int(np.count_nonzero(valid_mask)))
        if not np.any(valid_mask):
            raise ValueError("EMPTY_TARGET: all triangles on target mesh are zero-area")

        tri_verts_valid = tri_verts[valid_mask]
        tri_loops_valid = tri_loops[valid_mask]
        tri_mats_valid = tri_mats[valid_mask]
        areas_valid = areas[valid_mask]
        tri_normals = _normalize_rows(cross[valid_mask])
        total_area = float(areas_valid.sum())

        # Optional active UV & color attributes for faithful pigment sampling
        uv_data = None
        uv_layer = mesh.uv_layers.active
        if uv_layer is not None and len(uv_layer.data) == len(mesh.loops):
            uv_flat = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_layer.data.foreach_get("uv", uv_flat)
            uv_data = uv_flat.reshape((len(mesh.loops), 2))

        vcol_data = None
        vcol_domain = None
        if base_color_override is None:
            ca = getattr(mesh, "color_attributes", None)
            active_ca = getattr(ca, "active_color", None) if ca is not None else None
            if active_ca is not None and active_ca.domain in {"POINT", "CORNER"}:
                n_c = n_verts if active_ca.domain == "POINT" else len(mesh.loops)
                if len(active_ca.data) == n_c:
                    buf = np.empty(n_c * 4, dtype=np.float32)
                    active_ca.data.foreach_get("color", buf)
                    vcol_data = buf.reshape((n_c, 4))[:, :3].astype(np.float64)
                    vcol_domain = active_ca.domain

        n_faces_out = len(mesh.polygons)
    finally:
        if eval_obj is not None:
            try:
                eval_obj.to_mesh_clear()
            except Exception:
                pass

    mat_slots = _extract_material_pigments(obj)
    if base_color_override is not None and len(base_color_override) == 3:
        ov = tuple(max(0.0, min(1.0, float(c))) for c in base_color_override)
        for s in mat_slots:
            s["color"] = ov
            s["img"] = None
        vcol_data = None  # P1-10: explicit override always supersedes vertex color attributes

    # Build BVHTree over valid triangles (indices match tri_verts_valid!)
    bvh_verts = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in verts]
    bvh_tris = [(int(t[0]), int(t[1]), int(t[2])) for t in tri_verts_valid]
    bvh = BVHTree.FromPolygons(bvh_verts, bvh_tris, epsilon=max(1e-7 * diag, 1e-8))

    return {
        "verts": verts,
        "vnormals": vnormals,
        "n_verts": n_verts,
        "n_faces": n_faces_out,
        "from_evaluated": from_evaluated,
        "has_gen_mods": bool(gen_mods),
        "has_deform": bool(has_deform),
        "tri_verts": tri_verts_valid,
        "tri_loops": tri_loops_valid,
        "tri_mats": tri_mats_valid,
        "tri_normals": tri_normals,
        "tri_areas": areas_valid,
        "total_area": total_area,
        "dropped_tris": dropped_tris,
        "bb_min": bb_min,
        "bb_max": bb_max,
        "diag": diag,
        "uv_data": uv_data,
        "vcol_data": vcol_data,
        "vcol_domain": vcol_domain,
        "mat_slots": mat_slots,
        "bvh": bvh,
    }


def _sample_pigment(surf: dict, tri_idx: int, bary) -> tuple[float, float, float]:
    """Sample scene-linear pigment at ``(tri_idx, bary)`` using Image -> ColorAttr -> Material priority."""
    mat_idx = int(surf["tri_mats"][tri_idx])
    slots = surf["mat_slots"]
    slot = slots[mat_idx] if 0 <= mat_idx < len(slots) else slots[0]

    # 1. Image texture via active UV
    if slot["img"] is not None and surf["uv_data"] is not None:
        l0, l1, l2 = surf["tri_loops"][tri_idx]
        uv = surf["uv_data"]
        u = float(bary[0] * uv[l0, 0] + bary[1] * uv[l1, 0] + bary[2] * uv[l2, 0]) % 1.0
        v = float(bary[0] * uv[l0, 1] + bary[1] * uv[l1, 1] + bary[2] * uv[l2, 1]) % 1.0
        px = min(slot["w"] - 1, max(0, int(u * slot["w"])))
        py = min(slot["h"] - 1, max(0, int(v * slot["h"])))
        rgb = slot["img"][py, px]
        return (float(rgb[0]), float(rgb[1]), float(rgb[2]))

    # 2. Active Color Attribute
    if surf["vcol_data"] is not None:
        vc = surf["vcol_data"]
        if surf["vcol_domain"] == "POINT":
            i0, i1, i2 = surf["tri_verts"][tri_idx]
        else:
            i0, i1, i2 = surf["tri_loops"][tri_idx]
        c = bary[0] * vc[i0] + bary[1] * vc[i1] + bary[2] * vc[i2]
        return (max(0.0, min(1.0, float(c[0]))), max(0.0, min(1.0, float(c[1]))), max(0.0, min(1.0, float(c[2]))))

    # 3. Material Base Color default
    c = slot["color"]
    return (float(c[0]), float(c[1]), float(c[2]))


def _extract_curve_segments(flow_curves, target_obj):
    """Extract polyline segments & unit tangents in ``target_obj`` local space from guide curves."""
    if not flow_curves:
        return None, None
    inv_m = target_obj.matrix_world.inverted()
    mids = []
    tangs = []
    for cobj in flow_curves:
        if cobj is None or cobj.type != "CURVE" or cobj.data is None:
            continue
        mw = inv_m @ cobj.matrix_world
        for sp in cobj.data.splines:
            pts = []
            if sp.type == "BEZIER":
                for bp in sp.bezier_points:
                    v = mw @ bp.co
                    pts.append((float(v.x), float(v.y), float(v.z)))
            else:
                for pt in sp.points:
                    v = mw @ pt.co.xyz
                    pts.append((float(v.x), float(v.y), float(v.z)))
            for i in range(len(pts) - 1):
                a = np.array(pts[i], dtype=np.float64)
                b = np.array(pts[i + 1], dtype=np.float64)
                d = b - a
                ln = float(np.linalg.norm(d))
                if ln > 1e-6:
                    mids.append(0.5 * (a + b))
                    tangs.append(d / ln)
    if not mids:
        return None, None
    return np.asarray(mids, dtype=np.float64), np.asarray(tangs, dtype=np.float64)


def compute_surface_fields(
    surf: dict,
    *,
    flow_mode: str = "AUTO",
    grain_direction=None,
    flow_curves=None,
    target_obj=None,
):
    """Compute per-vertex curvature, Laplacian cavity/convexity, and smoothed 2-RoSy flow directions."""
    verts = surf["verts"]
    vnormals = surf["vnormals"]
    tri_verts = surf["tri_verts"]
    n_verts = surf["n_verts"]
    diag = surf["diag"]

    # Build sparse edge neighbor sums vectorized via np.add.at (handles up to 200k+ verts cleanly)
    e0 = tri_verts[:, [0, 1]]
    e1 = tri_verts[:, [1, 2]]
    e2 = tri_verts[:, [2, 0]]
    edges = np.vstack((e0, e1, e2))
    src = np.concatenate((edges[:, 0], edges[:, 1]))
    dst = np.concatenate((edges[:, 1], edges[:, 0]))

    deg = np.zeros(n_verts, dtype=np.float64)
    np.add.at(deg, src, 1.0)
    deg_safe = np.maximum(deg, 1.0)

    # Uniform Laplacian -> cavity (>0 concave crevice, <0 convex ridge)
    p_sum = np.zeros((n_verts, 3), dtype=np.float64)
    np.add.at(p_sum, src, verts[dst])
    p_avg = p_sum / deg_safe[:, None]
    lap_vec = p_avg - verts
    lap_dot = np.sum(lap_vec * vnormals, axis=1)
    # Normalize cavity roughly to [-1, 1] relative to local edge length
    edge_len_sum = np.zeros(n_verts, dtype=np.float64)
    ediff = verts[dst] - verts[src]
    elens = np.linalg.norm(ediff, axis=1)
    np.add.at(edge_len_sum, src, elens)
    mean_edge = np.maximum(edge_len_sum / deg_safe, 1e-6 * diag)
    cavity_lap = np.clip(lap_dot / (mean_edge * 0.45), -1.0, 1.0)

    # Curvature magnitude & principal direction estimate from normal variation along edges
    dn = vnormals[dst] - vnormals[src]
    elens_safe = np.maximum(elens, 1e-6 * diag)
    dn_rate = np.linalg.norm(dn, axis=1) / elens_safe
    kappa = np.zeros(n_verts, dtype=np.float64)
    np.add.at(kappa, src, dn_rate)
    kappa = kappa / deg_safe

    # Principal max-curvature tangent accumulation via 2-RoSy complex z = (cos 2theta, sin 2theta)
    t0, b0 = _tangent_bases_vec(vnormals)
    fmode = str(flow_mode or "AUTO").upper()
    grain = np.array(grain_direction if grain_direction else (0.7, 0.35, 0.2), dtype=np.float64)
    gln = float(np.linalg.norm(grain))
    grain = grain / gln if gln > 1e-9 else np.array([1.0, 0.0, 0.0], dtype=np.float64)

    world_up_loc = _world_up_in_local(target_obj)
    # Seed initial direction per vertex
    if fmode == "GRAIN":
        init_dir = np.broadcast_to(grain, (n_verts, 3)) - np.sum(grain[None, :] * vnormals, axis=1, keepdims=True) * vnormals
        init_dir = _normalize_rows(init_dir, fallback=(1.0, 0.0, 0.0))
    elif fmode == "DOWNHILL":
        down = -world_up_loc
        init_dir = down[None, :] - np.sum(down[None, :] * vnormals, axis=1, keepdims=True) * vnormals
        init_dir = _normalize_rows(init_dir, fallback=(1.0, 0.0, 0.0))
    else:
        # Min-curvature direction (orthogonal to max normal variation) blended with gentle grain
        # Weight each edge direction perpendicular to dn magnitude
        e_dir = ediff / elens_safe[:, None]
        # Project edge into src tangent plane
        px = np.sum(e_dir * t0[src], axis=1)
        py = np.sum(e_dir * b0[src], axis=1)
        pln = np.maximum(np.hypot(px, py), 1e-9)
        px /= pln
        py /= pln
        # Weight by inverse normal change so strokes follow flat/low-curvature flow along forms
        w_e = 1.0 / (0.15 + dn_rate * diag * 0.25)
        zx = np.zeros(n_verts, dtype=np.float64)
        zy = np.zeros(n_verts, dtype=np.float64)
        wsum = np.zeros(n_verts, dtype=np.float64)
        np.add.at(zx, src, w_e * (px * px - py * py))
        np.add.at(zy, src, w_e * (2.0 * px * py))
        np.add.at(wsum, src, w_e)
        zx /= np.maximum(wsum, 1e-9)
        zy /= np.maximum(wsum, 1e-9)
        ang = 0.5 * np.arctan2(zy, zx)
        curv_dir = np.cos(ang)[:, None] * t0 + np.sin(ang)[:, None] * b0
        g_proj = grain[None, :] - np.sum(grain[None, :] * vnormals, axis=1, keepdims=True) * vnormals
        g_proj = _normalize_rows(g_proj, fallback=(1.0, 0.0, 0.0))
        mag_c = np.clip(np.hypot(zx, zy), 0.0, 1.0)[:, None]
        init_dir = _normalize_rows(curv_dir * (0.25 + 0.75 * mag_c) + g_proj * (0.35 * (1.0 - mag_c)))

    # Pin guide curves if provided (priority #1 in AUTO or CURVES mode)
    field_warnings = []
    pinned = np.zeros(n_verts, dtype=bool)
    c_mids, c_tangs = _extract_curve_segments(flow_curves, target_obj) if (flow_curves and target_obj is not None) else (None, None)
    if c_mids is not None and fmode in {"AUTO", "CURVES"}:
        # Subsample vertices if very large, else exact nearest curve segment
        rho2 = (0.18 * diag) ** 2
        if n_verts <= MAX_PROXY_VERTS:
            # Chunked distance to curve segments
            chunk = 4096
            for s0 in range(0, n_verts, chunk):
                s1 = min(n_verts, s0 + chunk)
                diff = verts[s0:s1, None, :] - c_mids[None, :, :]
                d2 = np.sum(diff * diff, axis=2)
                nearest = np.argmin(d2, axis=1)
                min_d2 = d2[np.arange(s1 - s0), nearest]
                w_c = np.exp(-min_d2 / max(rho2, 1e-8))
                ct = c_tangs[nearest]
                ct_proj = ct - np.sum(ct * vnormals[s0:s1], axis=1, keepdims=True) * vnormals[s0:s1]
                ct_proj = _normalize_rows(ct_proj)
                if fmode == "CURVES":
                    init_dir[s0:s1] = ct_proj
                    pinned[s0:s1] = True
                else:
                    blend = (w_c > 0.15)
                    init_dir[s0:s1] = np.where(
                        blend[:, None],
                        _normalize_rows(init_dir[s0:s1] * (1.0 - w_c[:, None]) + ct_proj * w_c[:, None]),
                        init_dir[s0:s1],
                    )
                    pinned[s0:s1] = w_c > 0.75
        else:
            field_warnings.append(
                f"PS_CURVES_SKIPPED_HIGHPOLY: flow_curves skipped on {n_verts}-vertex mesh (>{MAX_PROXY_VERTS} limit)"
            )

    # Vectorized 2-RoSy Jacobi smoothing (6 iterations; sign-free so opposite directions never cancel)
    x0 = np.sum(init_dir * t0, axis=1)
    y0 = np.sum(init_dir * b0, axis=1)
    ln0 = np.maximum(np.hypot(x0, y0), 1e-9)
    x0 /= ln0
    y0 /= ln0
    zx = x0 * x0 - y0 * y0
    zy = 2.0 * x0 * y0

    for _ in range(6):
        ang = 0.5 * np.arctan2(zy, zx)
        mag = np.clip(np.hypot(zx, zy), 0.0, 1.0)
        d_vec = np.cos(ang)[:, None] * t0 + np.sin(ang)[:, None] * b0
        # Transport neighbor direction d_vec[dst] into receiver src's tangent frame
        px = np.sum(d_vec[dst] * t0[src], axis=1)
        py = np.sum(d_vec[dst] * b0[src], axis=1)
        pln = np.maximum(np.hypot(px, py), 1e-9)
        px /= pln
        py /= pln
        m_dst = mag[dst]
        nzx = zx * 0.6
        nzy = zy * 0.6
        np.add.at(nzx, src, m_dst * (px * px - py * py) / deg_safe[src])
        np.add.at(nzy, src, m_dst * (2.0 * px * py) / deg_safe[src])
        inv_s = 1.0 / 1.6
        zx = np.where(pinned, zx, nzx * inv_s)
        zy = np.where(pinned, zy, nzy * inv_s)

    flow_mag = np.clip(np.hypot(zx, zy), 0.0, 1.0)
    ang_f = 0.5 * np.arctan2(zy, zx)
    flow_dir = _normalize_rows(np.cos(ang_f)[:, None] * t0 + np.sin(ang_f)[:, None] * b0)

    return {
        "kappa": kappa,
        "cavity_lap": cavity_lap,
        "flow_dir": flow_dir,
        "flow_mag": flow_mag,
        "world_up_local": world_up_loc,
        "warnings": field_warnings,
    }


def _sample_candidates(surf: dict, n_candidates: int, seed: int, pass_id: int):
    """Area-weighted deterministic triangle-surface candidate points using SplitMix64."""
    areas = surf["tri_areas"]
    cdf = np.cumsum(areas) / max(surf["total_area"], 1e-12)
    idx_arr = np.arange(n_candidates, dtype=np.uint64)
    u_tri = splitmix64_u01_vec(seed, pass_id, idx_arr, channel=1)
    u1 = splitmix64_u01_vec(seed, pass_id, idx_arr, channel=2)
    u2 = splitmix64_u01_vec(seed, pass_id, idx_arr, channel=3)
    tri_idx = np.clip(np.searchsorted(cdf, u_tri, side="right"), 0, len(areas) - 1)
    sq1 = np.sqrt(u1)
    b0 = 1.0 - sq1
    b1 = sq1 * (1.0 - u2)
    b2 = sq1 * u2

    tv = surf["tri_verts"][tri_idx]
    verts = surf["verts"]
    vnormals = surf["vnormals"]
    pts = b0[:, None] * verts[tv[:, 0]] + b1[:, None] * verts[tv[:, 1]] + b2[:, None] * verts[tv[:, 2]]
    nrm = _normalize_rows(
        b0[:, None] * vnormals[tv[:, 0]] + b1[:, None] * vnormals[tv[:, 1]] + b2[:, None] * vnormals[tv[:, 2]]
    )
    bary = np.stack((b0, b1, b2), axis=1)
    return pts, nrm, tri_idx, bary


def _compute_point_cavity_ao(bvh, point: np.ndarray, normal: np.ndarray, diag: float) -> float:
    """16-ray hemisphere occlusion in [0, 1] (0 = open, 1 = deep concave crack)."""
    from mathutils import Vector

    t0_v = np.array([0.0, 1.0, 0.0], dtype=np.float64) if abs(normal[2]) > 0.9 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    t0 = np.cross(t0_v, normal)
    tlen = float(np.linalg.norm(t0))
    t0 = t0 / tlen if tlen > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    b0 = np.cross(normal, t0)

    origin = Vector((
        float(point[0] + normal[0] * 1.5e-4 * diag),
        float(point[1] + normal[1] * 1.5e-4 * diag),
        float(point[2] + normal[2] * 1.5e-4 * diag),
    ))
    radius = 0.055 * diag
    hits = 0
    for d in _HEMI_DIRS:
        ray = d[0] * t0 + d[1] * b0 + d[2] * normal
        hit_loc, _hn, _hi, hit_dist = bvh.ray_cast(origin, Vector((float(ray[0]), float(ray[1]), float(ray[2]))), radius)
        if hit_loc is not None and hit_dist is not None and hit_dist > 1e-5 * diag:
            hits += 1
    return float(hits) / 16.0


def _trace_3pt_centerline(bvh, surf: dict, fields: dict, p1: np.ndarray, n1: np.ndarray, d1: np.ndarray, half_len: float, mat1: int):
    """Trace forward & backward along the smoothed flow field, snapping centerline points to surface."""
    from mathutils import Vector

    verts = surf["verts"]
    tri_verts = surf["tri_verts"]
    tri_mats = surf["tri_mats"]
    flow_dir = fields["flow_dir"]

    def _march(sign: float):
        p = p1.copy()
        d = d1 * sign
        steps = 3
        step_len = half_len / float(steps)
        overhung = False
        for _ in range(steps):
            cand = p + d * step_len
            loc, hn, tri_i, dist = bvh.find_nearest(Vector((float(cand[0]), float(cand[1]), float(cand[2]))))
            if loc is None or tri_i is None:
                overhung = True
                break
            loc_np = np.array([loc.x, loc.y, loc.z], dtype=np.float64)
            hn_np = np.array([hn.x, hn.y, hn.z], dtype=np.float64)
            if int(tri_mats[tri_i]) != mat1 or float(np.dot(hn_np, n1)) < 0.25 or float(dist) > step_len * 1.35:
                overhung = True
                break
            # Query flow direction at nearest triangle vertex
            tv = tri_verts[tri_i]
            bary = _barycentric_in_tri(loc_np, verts[tv[0]], verts[tv[1]], verts[tv[2]])
            df = bary[0] * flow_dir[tv[0]] + bary[1] * flow_dir[tv[1]] + bary[2] * flow_dir[tv[2]]
            dlen = float(np.linalg.norm(df))
            if dlen > 1e-8:
                df /= dlen
                if float(np.dot(df, d)) < 0.0:
                    df = -df
                # Project onto local tangent plane
                df = df - float(np.dot(df, hn_np)) * hn_np
                dlen2 = float(np.linalg.norm(df))
                if dlen2 > 1e-8:
                    d = df / dlen2
            p = loc_np
        return p, d, overhung

    c0, d_back, ov0 = _march(-1.0)
    c2, d_fwd, ov2 = _march(+1.0)
    return c0, p1.copy(), c2, d_back, d_fwd, (ov0 or ov2)


def solve_painterly_shell(
    obj,
    *,
    depsgraph=None,
    style: str = "GOUACHE",
    passes=("BASE", "FILL", "LICHEN", "MOSS", "DABS", "FLECKS"),
    density: float = 1.0,
    brush_scale: float = 1.0,
    seed: int = 42,
    flow_mode: str = "AUTO",
    grain_direction=None,
    flow_curves=None,
    overhang: float | None = None,
    view_adapt: float = 0.0,
    camera_obj=None,
    water_objs=(),
    base_color_override=None,
    include_underpaint: bool = True,
    max_strokes: int = 18000,
    render_camera_near: float = 0.1,
    render_camera_far: float = 6.0,
) -> dict:
    """Solve the complete multi-pass Rest-Bound Stroke Shell geometry & attribute buffers in NumPy."""
    from mathutils import Vector

    t0 = time.perf_counter()
    preset = get_style_preset(style)
    surf = extract_surface_data(obj, depsgraph=depsgraph, base_color_override=base_color_override)
    fields = compute_surface_fields(
        surf,
        flow_mode=flow_mode,
        grain_direction=grain_direction,
        flow_curves=flow_curves,
        target_obj=obj,
    )
    solver_warnings = list(fields.get("warnings") or ())

    diag = surf["diag"]
    verts = surf["verts"]
    n_verts = surf["n_verts"]
    vnormals = surf["vnormals"]
    tri_verts = surf["tri_verts"]
    tri_mats = surf["tri_mats"]
    bvh = surf["bvh"]
    kappa_v = fields["kappa"]
    cavity_lap_v = fields["cavity_lap"]
    flow_dir_v = fields["flow_dir"]
    flow_mag_v = fields["flow_mag"]
    world_up_loc = fields["world_up_local"]

    pass_list = [str(p).upper() for p in (passes or ()) if str(p).upper() in PASS_TO_ID and str(p).upper() != "WATER"]

    # P1-8: Never let underpaint consume >50% of MAX_SHELL_VERTS and starve strokes
    actual_underpaint = bool(include_underpaint)
    if actual_underpaint and n_verts > MAX_SHELL_VERTS // 2:
        actual_underpaint = False
        solver_warnings.append(
            f"PS_UNDERPAINT_SKIPPED_BUDGET: target has {n_verts} vertices (>{MAX_SHELL_VERTS // 2}); keeping target visible under strokes"
        )

    est = estimate_stroke_budget(
        surf["total_area"], diag, style, pass_list,
        density=density, brush_scale=brush_scale, max_strokes=min(int(max_strokes), MAX_STROKES_LIMIT),
        underpaint_verts=(n_verts if actual_underpaint else 0),
    )

    lift_budget = compute_lift_budget(
        diag,
        near=render_camera_near,
        z_far=max(render_camera_far, diag * 2.5),
        num_passes=max(1, len(pass_list)),
        min_radius=est["dab_radius"],
    )
    overhang_frac = float(preset["overhang_ratio"] if overhang is None else overhang)
    eps_c = lift_budget["eps_c"]
    pass_span = lift_budget["pass_span"]

    # Optional water surface world-Z height for damp-ledge moss boost (Step 19, P1-5 world space!)
    water_world_z = None
    mw_obj = np.array(obj.matrix_world, dtype=np.float64) if hasattr(obj, "matrix_world") else np.eye(4, dtype=np.float64)
    if water_objs:
        zs = []
        for wo in water_objs:
            if wo is not None and wo.type == "MESH":
                zs.append(float(wo.matrix_world.translation.z))
        if zs:
            water_world_z = float(sum(zs) / len(zs))

    # Optional active camera position in target local space for View Adapt sizing
    cam_local = None
    fov_y = 0.69115
    if view_adapt > 1e-4 and camera_obj is not None and camera_obj.type == "CAMERA":
        cam_p = obj.matrix_world.inverted_safe() @ camera_obj.matrix_world.translation
        cam_local = np.array([cam_p.x, cam_p.y, cam_p.z], dtype=np.float64)
        fov_y = float(getattr(camera_obj.data, "angle_y", 0.69115) or 0.69115)

    # Accumulators for final merged shell mesh
    all_pos = []
    all_v0 = []
    all_v1 = []
    all_v2 = []
    all_bary = []
    all_rest = []
    all_offset = []
    all_rest_off = []
    all_lift = []
    all_mat = []
    all_cavity = []
    all_load = []
    all_press = []
    all_n_rest = []

    all_faces = []  # list of (a, b, c, d) or (a, b, c) vertex tuples
    all_corner_uv = []
    all_corner_atlas_uv = []
    all_face_stroke_id = []
    all_face_seed = []
    all_face_pass = []
    all_face_aspect = []
    all_face_color = []
    all_face_under = []
    all_face_gap = []

    vert_cursor = 0
    stroke_cursor = 1  # stroke_id 0 reserved for underpaint pass (-1)

    # Spatial overlap counter grid for watercolor pa_load & BASE coverage tracking
    cov_cell = max(est["base_radius"] * 0.55, 1e-4 * diag)
    inv_cov = 1.0 / cov_cell
    overlap_grid: dict[tuple[int, int, int], int] = {}
    under_color_grid: dict[tuple[int, int, int], tuple[float, float, float]] = {}

    def _cell_of(pt):
        return (int(math.floor(pt[0] * inv_cov)), int(math.floor(pt[1] * inv_cov)), int(math.floor(pt[2] * inv_cov)))

    # ------------------------------------------------------------------
    # Pass -1: Underpaint shell (copies T triangles into S so T can hide
    # from camera while still casting shadows; gaps show rich underpaint!)
    # ------------------------------------------------------------------
    if actual_underpaint:
        n_tv = len(tri_verts)
        all_pos.append(verts.astype(np.float32))
        idx_v = np.arange(n_verts, dtype=np.int32)
        all_v0.append(idx_v)
        all_v1.append(idx_v)
        all_v2.append(idx_v)
        b_id = np.zeros((n_verts, 3), dtype=np.float32)
        b_id[:, 0] = 1.0
        all_bary.append(b_id)
        all_rest.append(verts.astype(np.float32))
        all_offset.append(np.zeros((n_verts, 3), dtype=np.float32))
        all_rest_off.append(np.zeros((n_verts, 3), dtype=np.float32))
        all_lift.append(np.zeros(n_verts, dtype=np.float32))
        # P1-4: Assign ALL 3 triangle corners' material indices so no vertex silently stays 0!
        v_mat = np.zeros(n_verts, dtype=np.int32)
        v_mat[tri_verts.ravel()] = np.repeat(tri_mats, 3)
        all_mat.append(v_mat)
        all_cavity.append(np.clip(cavity_lap_v * 0.5 + 0.25, 0.0, 1.0).astype(np.float32))
        all_load.append(np.zeros(n_verts, dtype=np.float32))
        all_press.append(np.ones(n_verts, dtype=np.float32))
        all_n_rest.append(vnormals.astype(np.float32))

        for ti in range(n_tv):
            a, b, c = int(tri_verts[ti, 0]), int(tri_verts[ti, 1]), int(tri_verts[ti, 2])
            all_faces.append((vert_cursor + a, vert_cursor + b, vert_cursor + c))
            all_corner_uv.extend(((0.5, 0.0), (0.5, 0.0), (0.5, 0.0)))
            all_corner_atlas_uv.extend(((0.125, 0.125), (0.125, 0.125), (0.125, 0.125)))
            pig = _sample_pigment(surf, ti, (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0))
            upig = shift_oklab_lch(pig, delta_l=-0.06, chroma_scale=1.08)
            if preset["glaze_mode"] == "MONOCHROME_MULTIPLY":
                L, _, _ = linear_to_oklab(upig)
                upig = oklab_to_linear((max(0.12, L), 0.0, 0.0))
            all_face_stroke_id.append(0)
            all_face_seed.append(0.0)
            all_face_pass.append(-1)
            all_face_aspect.append(1.0)
            all_face_color.append((upig[0], upig[1], upig[2], 1.0))
            all_face_under.append((upig[0], upig[1], upig[2], 1.0))
            all_face_gap.append(0.0)

        vert_cursor += n_verts

    per_pass_counts = {"UNDERPAINT": 1 if actual_underpaint else 0}
    rejects = {"seam": 0, "fold": 0, "px_cull": 0, "budget": 0, "mask": 0}
    pass_specs = {
        "BASE": (est["base_radius"], preset["aspect_ratio"], preset["gap_base"], 0, 8),
        "FILL": (est["fill_radius"], preset["aspect_ratio"] * 0.72, preset["gap_fill"], 0, 12),
        "LICHEN": (est["fill_radius"] * 0.78, 1.65, preset["gap_fill"] * 0.9, 8, 12),
        "MOSS": (est["fill_radius"] * 0.70, 2.2, preset["gap_fill"] * 0.85, 8, 16),
        "DABS": (est["dab_radius"], 1.35, preset["gap_dab"], 8, 12),
        "FLECKS": (est["dab_radius"] * 0.48, 2.6, preset["gap_dab"] * 0.5, 12, 16),
        "FOLIAGE": (est["fill_radius"] * 0.45, 3.8, preset["gap_fill"] * 0.6, 12, 16),
    }

    max_layer_depth = 1
    vertex_budget_hit = False

    for pass_rank, pname in enumerate(pass_list):
        if pname not in pass_specs:
            continue
        pid = PASS_TO_ID[pname]
        target_count = int(est["per_pass"].get(pname, 0))
        if target_count <= 0 or vertex_budget_hit:
            per_pass_counts[pname] = 0
            continue

        base_r, aspect, pass_gap, tile_lo, tile_hi = pass_specs[pname]
        cand_mult = 5 if pname in {"BASE", "FILL"} else 6
        n_cand = min(target_count * cand_mult, 120000)
        c_pts, c_nrm, c_tris, c_bary = _sample_candidates(surf, n_cand, seed, pid)

        # Pass-specific spatial masks (Steps 14, 15, 16, 18, 19, 20; P1-5 world-up dot products)
        keep_mask = np.ones(n_cand, dtype=bool)
        up_dot = c_nrm @ world_up_loc
        if pname == "LICHEN":
            # Step 18: 3D noise-shaped lichen patches on open rock faces
            n_val = 0.65 * _hash_noise_3d(c_pts, 3.8 / diag, seed + 201) + 0.35 * _hash_noise_3d(c_pts, 9.2 / diag, seed + 209)
            tv_c = tri_verts[c_tris]
            lap_c = c_bary[:, 0] * cavity_lap_v[tv_c[:, 0]] + c_bary[:, 1] * cavity_lap_v[tv_c[:, 1]] + c_bary[:, 2] * cavity_lap_v[tv_c[:, 2]]
            keep_mask = (n_val > 0.56) & (up_dot > -0.25) & (lap_c < 0.35)
        elif pname == "MOSS":
            # Step 19: Damp upward ledges & near-water shelves (measured in world Z!)
            n_val = _hash_noise_3d(c_pts, 4.6 / diag, seed + 307)
            up_ok = up_dot > 0.52
            if water_world_z is not None:
                pts_wz = c_pts @ mw_obj[2, :3] + mw_obj[2, 3]
                world_scale = max(1e-4, float(np.linalg.norm(mw_obj[2, :3])))
                near_w = np.abs(pts_wz - water_world_z) < 0.28 * diag * world_scale
                keep_mask = up_ok & ((n_val > 0.44) | near_w)
            else:
                keep_mask = up_ok & (n_val > 0.46)
        elif pname == "DABS":
            # Step 15: Dark dabs in cavities + light dabs on convex ridges (NEVER light-dependent!)
            tv_c = tri_verts[c_tris]
            lap_c = c_bary[:, 0] * cavity_lap_v[tv_c[:, 0]] + c_bary[:, 1] * cavity_lap_v[tv_c[:, 1]] + c_bary[:, 2] * cavity_lap_v[tv_c[:, 2]]
            keep_mask = np.abs(lap_c) > 0.08
        elif pname == "FOLIAGE":
            # Step 20: Upward grass/foliage surfaces (world up!)
            n_val = _hash_noise_3d(c_pts, 3.0 / diag, seed + 503)
            keep_mask = (up_dot > 0.48) & (n_val > 0.38)

        valid_indices = np.flatnonzero(keep_mask)
        rejects["mask"] += int(n_cand - len(valid_indices))
        if len(valid_indices) == 0:
            per_pass_counts[pname] = 0
            continue

        min_spacing = base_r * (1.05 if pname == "BASE" else (0.95 if pname == "FILL" else 0.85))
        sel_rel = blue_noise_hash_select(c_pts[valid_indices], min_spacing, seed, pid, target_count)
        sel_idx = valid_indices[sel_rel]
        n_sel = len(sel_idx)
        emitted = 0

        for s_rank, ci in enumerate(sel_idx):
            if vert_cursor + 64 >= MAX_SHELL_VERTS or stroke_cursor >= MAX_STROKES_LIMIT:
                rejects["budget"] += 1
                vertex_budget_hit = True
                break

            p1 = c_pts[ci]
            n1 = c_nrm[ci]
            tri1 = int(c_tris[ci])
            bary1 = c_bary[ci]
            mat1 = int(tri_mats[tri1])
            tv1 = tri_verts[tri1]

            s_seed = splitmix64_u01(seed, pid, s_rank, 10)
            r_jit = 0.82 + 0.36 * splitmix64_u01(seed, pid, s_rank, 11)
            stroke_r = base_r * r_jit

            # Optional camera-projected pixel sizing (Opus 5.6 Flaw #3)
            px_gap_fade = 1.0
            if cam_local is not None:
                dist_cam = float(np.linalg.norm(p1 - cam_local))
                px_w = projected_stroke_width_px(2.0 * stroke_r, dist_cam, fov_y, 1080)
                if px_w < 4.0 and pname != "FLECKS":
                    rejects["px_cull"] += 1
                    continue
                if px_w < 12.0:
                    px_gap_fade = max(0.0, (px_w - 4.0) / 8.0)

            # Interpolate local flow direction, singularity magnitude, curvature & cavity
            f_dir = bary1[0] * flow_dir_v[tv1[0]] + bary1[1] * flow_dir_v[tv1[1]] + bary1[2] * flow_dir_v[tv1[2]]
            flen = float(np.linalg.norm(f_dir))
            if flen > 1e-8:
                f_dir = f_dir / flen
            else:
                ref_v = np.array([0.0, 1.0, 0.0]) if abs(n1[2]) > 0.9 else np.array([0.0, 0.0, 1.0])
                f_dir = np.cross(ref_v, n1)
                f_dir /= max(float(np.linalg.norm(f_dir)), 1e-8)

            f_mag = float(bary1[0] * flow_mag_v[tv1[0]] + bary1[1] * flow_mag_v[tv1[1]] + bary1[2] * flow_mag_v[tv1[2]])
            k_loc = float(bary1[0] * kappa_v[tv1[0]] + bary1[1] * kappa_v[tv1[1]] + bary1[2] * kappa_v[tv1[2]])
            lap_loc = float(bary1[0] * cavity_lap_v[tv1[0]] + bary1[1] * cavity_lap_v[tv1[1]] + bary1[2] * cavity_lap_v[tv1[2]])

            # Add +-11 deg organic brush angle jitter (Opus 5.6 refinement #8)
            ang_jit = math.radians((splitmix64_u01(seed, pid, s_rank, 12) - 0.5) * 22.0)
            b_side = np.cross(n1, f_dir)
            d1 = math.cos(ang_jit) * f_dir + math.sin(ang_jit) * b_side
            d1 /= max(float(np.linalg.norm(d1)), 1e-9)

            # Near flow singularities (|z| < 0.2), shorten into dabs to avoid pinwheel artifacts
            eff_aspect = min(aspect, 1.35) if (f_mag < 0.20 and pname not in {"FOLIAGE", "FLECKS"}) else aspect
            stroke_len = 2.0 * stroke_r * eff_aspect * (0.85 + 0.30 * splitmix64_u01(seed, pid, s_rank, 13))

            # Sample base pigment + apply style/pass color craft
            base_pig = _sample_pigment(surf, tri1, bary1)
            cell_key = _cell_of(p1)
            under_pig = under_color_grid.get(cell_key, shift_oklab_lch(base_pig, delta_l=-0.05, chroma_scale=1.06))
            ov_count = overlap_grid.get(cell_key, 0)

            h_jit = (splitmix64_u01(seed, pid, s_rank, 14) - 0.5) * 2.0 * preset["jitter_hue_deg"]
            v_jit = (splitmix64_u01(seed, pid, s_rank, 15) - 0.5) * 2.0 * preset["jitter_val"]

            if pname == "LICHEN":
                p_col = _LICHEN_PALETTE[int(splitmix64_u01(seed, pid, s_rank, 16) * len(_LICHEN_PALETTE)) % len(_LICHEN_PALETTE)]
                pig = shift_oklab_lch(p_col, delta_l=v_jit, delta_hue_deg=h_jit)
            elif pname == "MOSS":
                p_col = _MOSS_PALETTE[int(splitmix64_u01(seed, pid, s_rank, 16) * len(_MOSS_PALETTE)) % len(_MOSS_PALETTE)]
                pig = shift_oklab_lch(p_col, delta_l=v_jit, delta_hue_deg=h_jit)
            elif pname == "DABS":
                # Dark umber/cool dabs in concave crevices, lighter warm dabs on convex ridges
                delta_l = -0.11 if lap_loc > 0.0 else 0.11
                delta_h = -8.0 if lap_loc > 0.0 else 5.0
                pig = shift_oklab_lch(base_pig, delta_l=delta_l + v_jit * 0.5, chroma_scale=1.08, delta_hue_deg=delta_h + h_jit)
            elif pname == "FLECKS":
                # Step 16: Pale flecks along the grain (+0.22 L, -30% chroma)
                pig = shift_oklab_lch(base_pig, delta_l=0.22 + v_jit * 0.4, chroma_scale=0.70, delta_hue_deg=h_jit * 0.5)
            elif pname == "FOLIAGE":
                p_col = _FOLIAGE_PALETTE[int(splitmix64_u01(seed, pid, s_rank, 16) * len(_FOLIAGE_PALETTE)) % len(_FOLIAGE_PALETTE)]
                pig = shift_oklab_lch(p_col, delta_l=v_jit, delta_hue_deg=h_jit)
            else:
                pig = shift_oklab_lch(base_pig, delta_l=v_jit, delta_hue_deg=h_jit)

            if preset["glaze_mode"] == "MONOCHROME_MULTIPLY":
                L, _, _ = linear_to_oklab(pig)
                pig = oklab_to_linear((L, 0.0, 0.0))

            # 16-ray cavity AO on stroke center (paint cracks with deep umber/ultramarine)
            cav_ao = _compute_point_cavity_ao(bvh, p1, n1, diag) if pname in {"BASE", "FILL", "DABS", "MOSS"} else max(0.0, lap_loc)
            cav_val = max(0.0, min(1.0, 0.72 * cav_ao + 0.28 * max(0.0, lap_loc)))

            # Pressure profile along 3 control points (Steps 4 & 9: gentle drop toward trailing tip)
            p_head = 0.78 + 0.22 * splitmix64_u01(seed, pid, s_rank, 17)
            p_mid = 0.88 + 0.12 * splitmix64_u01(seed, pid, s_rank, 18)
            p_tail = 0.42 + 0.38 * splitmix64_u01(seed, pid, s_rank, 19)

            # Atlas tile choice (deterministic per stroke, with random U/V flip to eliminate repetition)
            tile_idx = tile_lo + int(splitmix64_u01(seed, pid, s_rank, 20) * max(1, tile_hi - tile_lo))
            u0_a, v0_a, du_a, dv_a = tile_uv_bounds(tile_idx, ATLAS_GRID_SIZE)
            flip_u = splitmix64_u01(seed, pid, s_rank, 21) > 0.5
            flip_v = splitmix64_u01(seed, pid, s_rank, 22) > 0.5

            # Unique deterministic stratification lift (zero Z-fighting!; P1-1 crown stays below pass_span)
            base_lift = unique_stroke_lift(pass_rank, s_rank, n_sel, lift_budget, crown=0.0)
            crown_h = min(
                0.22 * pass_span,
                0.03 * stroke_r if preset["ridge_relief"] > 0.0 else 0.012 * stroke_r,
            )

            # ------------------------------------------------------------------
            # FOLIAGE PASS: Standing brush cards rooted to surface (Step 20)
            # ------------------------------------------------------------------
            if pname == "FOLIAGE":
                k_rows = 4
                w_cols = 2
                # Root triangle binding
                e1_t, e2_t, n_t = _triangle_frame(verts[tv1[0]], verts[tv1[1]], verts[tv1[2]])
                blade_h = stroke_len * (0.65 + 0.45 * splitmix64_u01(seed, pid, s_rank, 23))
                blade_w = stroke_r * 0.85
                lean = d1 * (0.35 * blade_h)
                up_vec = world_up_loc
                blade_up = _normalize_rows((n1 * 0.45 + up_vec * 0.55)[None, :])[0]
                side_vec = np.cross(blade_up, d1)
                sln = float(np.linalg.norm(side_vec))
                side_vec = side_vec / sln if sln > 1e-8 else e1_t

                s_pos = np.empty((k_rows * w_cols, 3), dtype=np.float32)
                s_v0 = np.full(k_rows * w_cols, tv1[0], dtype=np.int32)
                s_v1 = np.full(k_rows * w_cols, tv1[1], dtype=np.int32)
                s_v2 = np.full(k_rows * w_cols, tv1[2], dtype=np.int32)
                s_bary = np.tile(bary1.astype(np.float32), (k_rows * w_cols, 1))
                s_rest = np.tile(p1.astype(np.float32), (k_rows * w_cols, 1))
                s_off = np.empty((k_rows * w_cols, 3), dtype=np.float32)
                s_roff = np.empty((k_rows * w_cols, 3), dtype=np.float32)
                s_lft = np.full(k_rows * w_cols, base_lift, dtype=np.float32)
                s_mat = np.full(k_rows * w_cols, mat1, dtype=np.int32)
                s_cav = np.full(k_rows * w_cols, cav_val * 0.5, dtype=np.float32)
                s_ld = np.full(k_rows * w_cols, float(ov_count), dtype=np.float32)
                s_pr = np.empty(k_rows * w_cols, dtype=np.float32)
                # Dome-blended upward normal so foliage clumps light like painted bushes
                dome_n = _normalize_rows((n1 * 0.5 + up_vec * 0.5 + d1 * 0.2)[None, :])[0].astype(np.float32)
                s_nr = np.tile(dome_n, (k_rows * w_cols, 1))

                for ri in range(k_rows):
                    u = float(ri) / float(k_rows - 1)
                    taper = 1.0 - 0.65 * (u * u)
                    spine_off = blade_up * (u * blade_h) + lean * (u * u)
                    pr_u = (1.0 - u) * p_mid + u * p_tail
                    for ci_w, v_val in enumerate((-1.0, 1.0)):
                        idx_l = ri * w_cols + ci_w
                        world_off = spine_off + side_vec * (v_val * blade_w * taper)
                        pt = p1 + world_off
                        s_pos[idx_l] = pt.astype(np.float32)
                        s_roff[idx_l] = world_off.astype(np.float32)
                        s_off[idx_l] = (
                            float(np.dot(world_off, e1_t)),
                            float(np.dot(world_off, e2_t)),
                            float(np.dot(world_off, n_t)),
                        )
                        s_pr[idx_l] = pr_u

                for ri in range(k_rows - 1):
                    u0_l = float(ri) / float(k_rows - 1)
                    u1_l = float(ri + 1) / float(k_rows - 1)
                    a = vert_cursor + ri * 2
                    b = vert_cursor + ri * 2 + 1
                    c = vert_cursor + (ri + 1) * 2 + 1
                    d = vert_cursor + (ri + 1) * 2
                    all_faces.append((a, b, c, d))
                    uvs_q = ((u0_l, -1.0), (u0_l, 1.0), (u1_l, 1.0), (u1_l, -1.0))
                    all_corner_uv.extend(uvs_q)
                    for uu_q, vv_q in uvs_q:
                        uu_f = (1.0 - uu_q) if flip_u else uu_q
                        vv_n = 0.5 * (vv_q + 1.0)
                        vv_f = (1.0 - vv_n) if flip_v else vv_n
                        all_corner_atlas_uv.append((u0_a + uu_f * du_a, v0_a + vv_f * dv_a))
                    all_face_stroke_id.append(stroke_cursor)
                    all_face_seed.append(s_seed)
                    all_face_pass.append(pid)
                    all_face_aspect.append(eff_aspect)
                    all_face_color.append((pig[0], pig[1], pig[2], 1.0))
                    all_face_under.append((under_pig[0], under_pig[1], under_pig[2], 1.0))
                    all_face_gap.append(pass_gap * px_gap_fade)

                all_pos.append(s_pos)
                all_v0.append(s_v0)
                all_v1.append(s_v1)
                all_v2.append(s_v2)
                all_bary.append(s_bary)
                all_rest.append(s_rest)
                all_offset.append(s_off)
                all_rest_off.append(s_roff)
                all_lift.append(s_lft)
                all_mat.append(s_mat)
                all_cavity.append(s_cav)
                all_load.append(s_ld)
                all_press.append(s_pr)
                all_n_rest.append(s_nr)
                vert_cursor += k_rows * w_cols
                stroke_cursor += 1
                emitted += 1
                continue

            # ------------------------------------------------------------------
            # SURFACE RIBBON PASSES (Steps 3-16, 18-19): Centerline-Snapped 3pt
            # ------------------------------------------------------------------
            if pname == "FLECKS":
                k_rows, w_cols = 2, 2
            elif pname == "DABS":
                k_rows, w_cols = 3, 3
            else:
                k_rows = adaptive_stroke_rows(stroke_len, k_loc, max(eps_c * 4.0, 2.5e-4 * diag), k_min=3, k_max=9)
                w_cols = 3

            # Trace 3-point centerline (c0, c1, c2) on the surface
            c0, c1, c2, d_back, d_fwd, hit_edge = _trace_3pt_centerline(
                bvh, surf, fields, p1, n1, d1, stroke_len * 0.5, mat1
            )

            # Opus 5.6 Clustered Ridge Overhang: 35% of ridge-adjacent strokes break silhouette cleanly!
            cluster_noise = float(_hash_noise_3d(p1[None, :], 5.0 / diag, seed + 701)[0])
            allow_overhang = (
                overhang_frac > 1e-4
                and pname in {"BASE", "FILL"}
                and (hit_edge or lap_loc < -0.14)
                and cluster_noise > 0.58
            )
            if allow_overhang:
                ext = stroke_r * overhang_frac * (0.65 + 0.70 * splitmix64_u01(seed, pid, s_rank, 24))
                c2 = c2 + d_fwd * ext

            # Sample & snap centerline rows ONLY (Opus 5.6 Flaw #2 fix!)
            row_pts = []
            row_nrms = []
            row_tris = []
            row_barys = []
            row_tang = []
            row_over = []
            bad_stroke = False

            for ri in range(k_rows):
                u = float(ri) / float(k_rows - 1)
                raw_p = np.array(catmull_rom_3pt(c0, c1, c2, u), dtype=np.float64)
                is_tip_overhang = allow_overhang and u >= 0.72
                if is_tip_overhang and row_pts:
                    # Extend freely along last tangent to break silhouette
                    row_pts.append(raw_p)
                    row_nrms.append(row_nrms[-1])
                    row_tris.append(row_tris[-1])
                    row_barys.append(row_barys[-1])
                    row_over.append(True)
                else:
                    loc, hn, tri_i, dist = bvh.find_nearest(Vector((float(raw_p[0]), float(raw_p[1]), float(raw_p[2]))))
                    if loc is None or tri_i is None:
                        bad_stroke = True
                        break
                    if int(tri_mats[tri_i]) != mat1:
                        rejects["seam"] += 1
                        bad_stroke = True
                        break
                    hn_np = np.array([hn.x, hn.y, hn.z], dtype=np.float64)
                    if float(np.dot(hn_np, n1)) < 0.25:
                        rejects["fold"] += 1
                        bad_stroke = True
                        break
                    loc_np = np.array([loc.x, loc.y, loc.z], dtype=np.float64)
                    tv_r = tri_verts[tri_i]
                    bary_r = _barycentric_in_tri(loc_np, verts[tv_r[0]], verts[tv_r[1]], verts[tv_r[2]])
                    n_smooth = bary_r[0] * vnormals[tv_r[0]] + bary_r[1] * vnormals[tv_r[1]] + bary_r[2] * vnormals[tv_r[2]]
                    nlen = float(np.linalg.norm(n_smooth))
                    n_smooth = n_smooth / nlen if nlen > 1e-9 else hn_np
                    row_pts.append(loc_np)
                    row_nrms.append(n_smooth)
                    row_tris.append(int(tri_i))
                    row_barys.append(bary_r)
                    row_over.append(False)

            if bad_stroke or len(row_pts) != k_rows:
                continue

            # Compute row tangents cleanly
            for ri in range(k_rows):
                if ri == 0:
                    tg = row_pts[1] - row_pts[0]
                elif ri == k_rows - 1:
                    tg = row_pts[-1] - row_pts[-2]
                else:
                    tg = row_pts[ri + 1] - row_pts[ri - 1]
                tg = tg - float(np.dot(tg, row_nrms[ri])) * row_nrms[ri]
                tln = float(np.linalg.norm(tg))
                row_tang.append(tg / tln if tln > 1e-9 else d1)

            # Build K x W vertex grid storing offsets in each row's bound triangle basis (e1, e2, n)!
            n_local = k_rows * w_cols
            s_pos = np.empty((n_local, 3), dtype=np.float32)
            s_v0 = np.empty(n_local, dtype=np.int32)
            s_v1 = np.empty(n_local, dtype=np.int32)
            s_v2 = np.empty(n_local, dtype=np.int32)
            s_bary = np.empty((n_local, 3), dtype=np.float32)
            s_rest = np.empty((n_local, 3), dtype=np.float32)
            s_off = np.empty((n_local, 3), dtype=np.float32)
            s_roff = np.empty((n_local, 3), dtype=np.float32)
            s_lft = np.empty(n_local, dtype=np.float32)
            s_mat = np.full(n_local, mat1, dtype=np.int32)
            s_cav = np.full(n_local, cav_val, dtype=np.float32)
            s_ld = np.full(n_local, float(ov_count + 1), dtype=np.float32)
            s_pr = np.empty(n_local, dtype=np.float32)
            s_nr = np.empty((n_local, 3), dtype=np.float32)

            v_coords = (-1.0, 1.0) if w_cols == 2 else (-1.0, 0.0, 1.0)
            # Radii at 3 control points (Step 4: slightly tapered at entry/exit)
            r0_pt = stroke_r * 0.78
            r1_pt = stroke_r
            r2_pt = stroke_r * 0.72

            for ri in range(k_rows):
                u = float(ri) / float(k_rows - 1)
                # Quadratic radius & pressure interpolation through 3 control points
                w0_q = (1.0 - u) * (1.0 - 2.0 * u)
                w1_q = 4.0 * u * (1.0 - u)
                w2_q = u * (2.0 * u - 1.0)
                r_u = max(0.25 * stroke_r, w0_q * r0_pt + w1_q * r1_pt + w2_q * r2_pt)
                p_u = max(0.1, min(1.0, w0_q * p_head + w1_q * p_mid + w2_q * p_tail))

                rp = row_pts[ri]
                rn = row_nrms[ri]
                rt = row_tang[ri]
                rb = np.cross(rn, rt)
                rbln = float(np.linalg.norm(rb))
                rb = rb / rbln if rbln > 1e-9 else b_side

                ti_r = row_tris[ri]
                tv_r = tri_verts[ti_r]
                ba_r = row_barys[ri]
                e1_t, e2_t, n_t = _triangle_frame(verts[tv_r[0]], verts[tv_r[1]], verts[tv_r[2]])
                base_p_tri = ba_r[0] * verts[tv_r[0]] + ba_r[1] * verts[tv_r[1]] + ba_r[2] * verts[tv_r[2]]

                # P1-1: Keep chord_lift + crown strictly below 0.42 * pass_span so passes never cross strata
                chord_lift = 0.0
                if k_loc > 1e-4:
                    seg_l = stroke_len / float(max(1, k_rows - 1))
                    chord_lift = min(0.20 * pass_span, 0.125 * seg_l * seg_l * k_loc)
                row_lap = float(ba_r[0] * cavity_lap_v[tv_r[0]] + ba_r[1] * cavity_lap_v[tv_r[1]] + ba_r[2] * cavity_lap_v[tv_r[2]])
                row_k = float(ba_r[0] * kappa_v[tv_r[0]] + ba_r[1] * kappa_v[tv_r[1]] + ba_r[2] * kappa_v[tv_r[2]])

                for ci_w, v_val in enumerate(v_coords):
                    idx_l = ri * w_cols + ci_w
                    crown = crown_h * (1.0 - 0.5 * v_val * v_val)
                    # P1-1: Transverse curvature wrap (convex edges hug surface so BASE never floats above FILL/DABS;
                    # concave edges lift gently so they never sink below the mesh).
                    if not row_over[ri] and abs(v_val) > 1e-4 and row_k > 1e-4:
                        sag = 0.5 * row_k * (v_val * r_u) * (v_val * r_u)
                        if row_lap < -0.02:
                            curv_n_off = -min(0.45 * r_u, sag)
                        elif row_lap > 0.02:
                            curv_n_off = min(0.25 * pass_span, sag)
                        else:
                            curv_n_off = 0.0
                    else:
                        curv_n_off = 0.0
                    w_off = (rp - base_p_tri) + rb * (v_val * r_u) + rn * curv_n_off
                    lift_v = base_lift + chord_lift + crown
                    pt_final = base_p_tri + w_off + rn * lift_v

                    s_pos[idx_l] = pt_final.astype(np.float32)
                    s_v0[idx_l] = tv_r[0]
                    s_v1[idx_l] = tv_r[1]
                    s_v2[idx_l] = tv_r[2]
                    s_bary[idx_l] = (float(ba_r[0]), float(ba_r[1]), float(ba_r[2]))
                    s_rest[idx_l] = base_p_tri.astype(np.float32)
                    s_roff[idx_l] = w_off.astype(np.float32)
                    s_off[idx_l] = (
                        float(np.dot(w_off, e1_t)),
                        float(np.dot(w_off, e2_t)),
                        float(np.dot(w_off, n_t)),
                    )
                    s_lft[idx_l] = float(lift_v)
                    s_pr[idx_l] = float(p_u)
                    s_nr[idx_l] = rn.astype(np.float32)

            # Emit outward-wound quad faces (P0-1: (d-a)x(b-a) = (+rt)x(+rb) = +rn!)
            for ri in range(k_rows - 1):
                u0_l = float(ri) / float(k_rows - 1)
                u1_l = float(ri + 1) / float(k_rows - 1)
                for ci_w in range(w_cols - 1):
                    v0_l = v_coords[ci_w]
                    v1_l = v_coords[ci_w + 1]
                    a = vert_cursor + ri * w_cols + ci_w
                    b = vert_cursor + ri * w_cols + ci_w + 1
                    c = vert_cursor + (ri + 1) * w_cols + ci_w + 1
                    d = vert_cursor + (ri + 1) * w_cols + ci_w
                    all_faces.append((a, d, c, b))
                    uvs_q = ((u0_l, v0_l), (u1_l, v0_l), (u1_l, v1_l), (u0_l, v1_l))
                    all_corner_uv.extend(uvs_q)
                    for uu_q, vv_q in uvs_q:
                        uu_f = (1.0 - uu_q) if flip_u else uu_q
                        vv_n = 0.5 * (vv_q + 1.0)
                        vv_f = (1.0 - vv_n) if flip_v else vv_n
                        all_corner_atlas_uv.append((u0_a + uu_f * du_a, v0_a + vv_f * dv_a))
                    all_face_stroke_id.append(stroke_cursor)
                    all_face_seed.append(s_seed)
                    all_face_pass.append(pid)
                    all_face_aspect.append(eff_aspect)
                    all_face_color.append((pig[0], pig[1], pig[2], 1.0))
                    all_face_under.append((under_pig[0], under_pig[1], under_pig[2], 1.0))
                    all_face_gap.append(pass_gap * px_gap_fade)

            all_pos.append(s_pos)
            all_v0.append(s_v0)
            all_v1.append(s_v1)
            all_v2.append(s_v2)
            all_bary.append(s_bary)
            all_rest.append(s_rest)
            all_offset.append(s_off)
            all_rest_off.append(s_roff)
            all_lift.append(s_lft)
            all_mat.append(s_mat)
            all_cavity.append(s_cav)
            all_load.append(s_ld)
            all_press.append(s_pr)
            all_n_rest.append(s_nr)

            vert_cursor += n_local
            stroke_cursor += 1
            emitted += 1

            # Update spatial glaze & coverage tracker
            new_ov = ov_count + 1
            overlap_grid[cell_key] = new_ov
            if new_ov > max_layer_depth:
                max_layer_depth = new_ov
            under_color_grid[cell_key] = (
                0.5 * under_pig[0] + 0.5 * pig[0],
                0.5 * under_pig[1] + 0.5 * pig[1],
                0.5 * under_pig[2] + 0.5 * pig[2],
            )

        per_pass_counts[pname] = emitted

    if pass_list and (stroke_cursor - 1) == 0:
        raise ValueError("BUDGET_EXCEEDED: zero strokes emitted within shell vertex budget")

    positions = np.concatenate(all_pos, axis=0) if all_pos else np.zeros((0, 3), dtype=np.float32)
    layout_hash = quantized_layout_hash(positions.ravel(), diag) if len(positions) else "empty"
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Estimate geometric coverage from spatial grid cells occupied vs expected surface cells
    expected_cells = max(1.0, surf["total_area"] / max(cov_cell * cov_cell, 1e-8))
    geom_coverage = min(1.0, float(len(overlap_grid)) / expected_cells)

    return {
        "positions": positions,
        "faces": all_faces,
        "pa_v0": np.concatenate(all_v0) if all_v0 else np.zeros(0, dtype=np.int32),
        "pa_v1": np.concatenate(all_v1) if all_v1 else np.zeros(0, dtype=np.int32),
        "pa_v2": np.concatenate(all_v2) if all_v2 else np.zeros(0, dtype=np.int32),
        "pa_bary": np.concatenate(all_bary, axis=0) if all_bary else np.zeros((0, 3), dtype=np.float32),
        "pa_rest": np.concatenate(all_rest, axis=0) if all_rest else np.zeros((0, 3), dtype=np.float32),
        "pa_offset": np.concatenate(all_offset, axis=0) if all_offset else np.zeros((0, 3), dtype=np.float32),
        "pa_rest_off": np.concatenate(all_rest_off, axis=0) if all_rest_off else np.zeros((0, 3), dtype=np.float32),
        "pa_lift": np.concatenate(all_lift) if all_lift else np.zeros(0, dtype=np.float32),
        "pa_mat": np.concatenate(all_mat) if all_mat else np.zeros(0, dtype=np.int32),
        "pa_cavity": np.concatenate(all_cavity) if all_cavity else np.zeros(0, dtype=np.float32),
        "pa_load": np.concatenate(all_load) if all_load else np.zeros(0, dtype=np.float32),
        "stroke_pressure": np.concatenate(all_press) if all_press else np.zeros(0, dtype=np.float32),
        "stroke_normal_rest": np.concatenate(all_n_rest, axis=0) if all_n_rest else np.zeros((0, 3), dtype=np.float32),
        "corner_uv": np.asarray(all_corner_uv, dtype=np.float32).reshape((-1, 2)) if all_corner_uv else np.zeros((0, 2), dtype=np.float32),
        "corner_atlas_uv": np.asarray(all_corner_atlas_uv, dtype=np.float32).reshape((-1, 2)) if all_corner_atlas_uv else np.zeros((0, 2), dtype=np.float32),
        "face_stroke_id": np.asarray(all_face_stroke_id, dtype=np.int32),
        "face_seed": np.asarray(all_face_seed, dtype=np.float32),
        "face_pass": np.asarray(all_face_pass, dtype=np.int32),
        "face_aspect": np.asarray(all_face_aspect, dtype=np.float32),
        "face_color": np.asarray(all_face_color, dtype=np.float32).reshape((-1, 4)) if all_face_color else np.zeros((0, 4), dtype=np.float32),
        "face_under": np.asarray(all_face_under, dtype=np.float32).reshape((-1, 4)) if all_face_under else np.zeros((0, 4), dtype=np.float32),
        "face_gap": np.asarray(all_face_gap, dtype=np.float32),
        "bind_points": int(surf["n_verts"]),
        "bind_faces": int(surf["n_faces"]),
        "from_evaluated": bool(surf.get("from_evaluated", False)),
        "underpaint_included": bool(actual_underpaint),
        "warnings": solver_warnings,
        "diag": float(diag),
        "total_area": float(surf["total_area"]),
        "dropped_tris": int(surf["dropped_tris"]),
        "per_pass_counts": per_pass_counts,
        "total_strokes": int(stroke_cursor - 1),
        "shell_verts": int(len(positions)),
        "shell_faces": int(len(all_faces)),
        "max_layer_depth": int(max_layer_depth),
        "lift_budget": lift_budget,
        "geom_coverage": float(geom_coverage),
        "rejects": rejects,
        "layout_hash": layout_hash,
        "elapsed_ms": float(elapsed_ms),
    }


def write_shell_mesh_datablock(mesh_name: str, solved: dict):
    """Build a fresh Blender Mesh datablock from ``solved`` using bulk ``foreach_set`` (zero BMesh loops)."""
    import bpy

    mesh = bpy.data.meshes.new(mesh_name)
    pos = solved["positions"]
    faces = solved["faces"]
    n_verts = len(pos)
    n_faces = len(faces)
    if n_verts == 0 or n_faces == 0:
        return mesh

    # Flatten polygon connectivity cleanly (handles mixed tri underpaint + quad stroke faces)
    loop_starts = np.empty(n_faces, dtype=np.int32)
    loop_totals = np.empty(n_faces, dtype=np.int32)
    loops_list = []
    cur = 0
    for fi, f in enumerate(faces):
        fl = len(f)
        loop_starts[fi] = cur
        loop_totals[fi] = fl
        loops_list.extend(f)
        cur += fl
    loop_verts = np.asarray(loops_list, dtype=np.int32)

    mesh.vertices.add(n_verts)
    mesh.vertices.foreach_set("co", pos.ravel())
    mesh.loops.add(len(loop_verts))
    mesh.loops.foreach_set("vertex_index", loop_verts)
    mesh.polygons.add(n_faces)
    mesh.polygons.foreach_set("loop_start", loop_starts)
    mesh.polygons.foreach_set("loop_total", loop_totals)
    mesh.update(calc_edges=True)

    # Corner UV maps: Atlas UV (UVMap for GLB & atlas shader) + raw stroke_uv (u in [0,1], v in [-1,1])
    uv_atlas = mesh.uv_layers.new(name="UVMap")
    uv_atlas.data.foreach_set("uv", solved["corner_atlas_uv"].ravel())
    uv_stroke = mesh.uv_layers.new(name="stroke_uv")
    uv_stroke.data.foreach_set("uv", solved["corner_uv"].ravel())

    def _put_attr(name, domain, data_type, arr, prop="value"):
        attr = mesh.attributes.new(name=name, type=data_type, domain=domain)
        attr.data.foreach_set(prop, np.ascontiguousarray(arr).ravel())
        return attr

    # Point attributes (rest binding & skinning)
    _put_attr("pa_v0", "POINT", "INT", solved["pa_v0"])
    _put_attr("pa_v1", "POINT", "INT", solved["pa_v1"])
    _put_attr("pa_v2", "POINT", "INT", solved["pa_v2"])
    _put_attr("pa_bary", "POINT", "FLOAT_VECTOR", solved["pa_bary"], prop="vector")
    _put_attr("pa_rest", "POINT", "FLOAT_VECTOR", solved["pa_rest"], prop="vector")
    _put_attr("pa_offset", "POINT", "FLOAT_VECTOR", solved["pa_offset"], prop="vector")
    _put_attr("pa_rest_off", "POINT", "FLOAT_VECTOR", solved["pa_rest_off"], prop="vector")
    _put_attr("pa_lift", "POINT", "FLOAT", solved["pa_lift"])
    _put_attr("pa_mat", "POINT", "INT", solved["pa_mat"])
    _put_attr("pa_cavity", "POINT", "FLOAT", solved["pa_cavity"])
    _put_attr("pa_load", "POINT", "FLOAT", solved["pa_load"])
    _put_attr("stroke_pressure", "POINT", "FLOAT", solved["stroke_pressure"])
    _put_attr("stroke_normal", "POINT", "FLOAT_VECTOR", solved["stroke_normal_rest"], prop="vector")

    # Face attributes (per-stroke metadata & pigment)
    _put_attr("stroke_id", "FACE", "INT", solved["face_stroke_id"])
    _put_attr("stroke_seed", "FACE", "FLOAT", solved["face_seed"])
    _put_attr("stroke_pass", "FACE", "INT", solved["face_pass"])
    _put_attr("stroke_aspect", "FACE", "FLOAT", solved["face_aspect"])
    _put_attr("stroke_gap", "FACE", "FLOAT", solved["face_gap"])
    _put_attr("stroke_color", "FACE", "FLOAT_COLOR", solved["face_color"], prop="color")
    _put_attr("under_color", "FACE", "FLOAT_COLOR", solved["face_under"], prop="color")

    mesh.update()
    return mesh
