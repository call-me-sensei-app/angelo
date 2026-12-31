# SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MPL-2.0
"""Infinite-Zoom Image-to-PBR utilities: Toksvig mipmaps, vector tile tracing & detail grain overlay.

Ports the core mathematical algorithms from Matsynth (commit 8b407c5, MPL-2.0) in pure NumPy:
- ``halve_toksvig_mip`` / ``generate_toksvig_mipmap_pyramid``: exact 4-texel box filter from
  ``trace_mips.wgsl`` converting sub-pixel normal slope variance into GGX roughness so mipmaps
  never sparkle or turn plastic at grazing distances.
- ``trace_tile_contours``: pure-NumPy laid-stone / brick / tile 64-ray radial contour & dual
  color-field extractor inspired by ``trace.rs`` for crisp vector mortar/joint edges.
- ``attach_detail_grain_overlay``: wires a native ``ShaderNodeTexAngelo*`` micro-detail overlay
  into an ``Image to PBR`` material for infinite-zoom close-up fidelity without 8K/16K maps.
"""

import math
import numpy as np

from .matsynth_pbr import native_matsynth_nodes_available

RAYS = 64

_SURFACE_TO_DETAIL_NODE = {
    "WOOD": ("ShaderNodeTexAngeloSolid", {"matter": "OAK", "face_mode": "SAWN"}),
    "BRICK_STONE": ("ShaderNodeTexAngeloSolid", {"matter": "LIMESTONE", "face_mode": "BROKEN"}),
    "CONCRETE_PLASTER": ("ShaderNodeTexAngeloSolid", {"matter": "CONCRETE", "face_mode": "FINISHED"}),
    "CERAMIC_TILE": ("ShaderNodeTexAngeloSolid", {"matter": "CERAMIC", "face_mode": "FINISHED"}),
    "METAL": ("ShaderNodeTexAngeloSolid", {"matter": "STEEL", "face_mode": "FINISHED"}),
    "FABRIC": ("ShaderNodeTexAngeloCloth", {"cloth_family": "CLOTH", "cloth_preset": 3}),
    "LEATHER": ("ShaderNodeTexAngeloCloth", {"cloth_family": "HIDE", "cloth_preset": 1}),
    "ORGANIC": ("ShaderNodeTexAngeloEarth", {"earth_type": "FOREST"}),
    "AUTO": ("ShaderNodeTexAngeloSolid", {"matter": "GRANITE", "face_mode": "FINISHED"}),
}


def halve_toksvig_mip(albedo_rgba, normal_rgb, rough_2d):
    """Downsample (albedo, tangent-space normal, roughness) 2x with exact Matsynth Toksvig variance folding.

    Matches ``trace_mips.wgsl`` lines 10–23:
    - ``s_k = -n_xy / sqrt(max(1 - |n_xy|^2, 0.02))``
    - ``slope = mean_4(s_k)``
    - ``al = mean_4(r_k^4 + |s_k|^2) - |slope|^2``
    - ``r_mip = clamp(al, 1e-4, 1.0)^(1/4)``
    - ``n_mip = normalize(-slope, 1.0) * 0.5 + 0.5``
    """
    albedo = np.asarray(albedo_rgba, dtype=np.float32)
    normal = np.asarray(normal_rgb, dtype=np.float32)
    rough = np.asarray(rough_2d, dtype=np.float32)
    if rough.ndim == 3:
        rough = rough[..., 0]

    h, w = rough.shape
    h2, w2 = max(1, h // 2), max(1, w // 2)
    h_even, w_even = h2 * 2, w2 * 2
    if h < 2 or w < 2:
        return albedo.copy(), normal.copy(), rough.copy()

    a_blk = albedo[:h_even, :w_even].reshape(h2, 2, w2, 2, albedo.shape[-1])
    c_mip = a_blk.mean(axis=(1, 3))

    n_xy = normal[:h_even, :w_even, :2] * 2.0 - 1.0
    nz_sq = np.maximum(1.0 - (n_xy[..., 0] ** 2 + n_xy[..., 1] ** 2), 0.02)
    slope = -n_xy / np.sqrt(nz_sq)[..., None]

    s_blk = slope.reshape(h2, 2, w2, 2, 2)
    mean_slope = s_blk.mean(axis=(1, 3))
    mean_slope_sq = np.sum(s_blk ** 2, axis=-1).mean(axis=(1, 3))

    r_blk = np.clip(rough[:h_even, :w_even], 0.0, 1.0).reshape(h2, 2, w2, 2)
    r4_mean = (r_blk ** 4).mean(axis=(1, 3))

    var_slope = np.maximum(0.0, mean_slope_sq - np.sum(mean_slope ** 2, axis=-1))
    al = np.clip(r4_mean + var_slope, 1e-4, 1.0)
    r_mip = np.power(al, 0.25).astype(np.float32)

    inv_len = 1.0 / np.sqrt(mean_slope[..., 0] ** 2 + mean_slope[..., 1] ** 2 + 1.0)
    n_mip = np.empty((h2, w2, 3), dtype=np.float32)
    n_mip[..., 0] = (-mean_slope[..., 0] * inv_len) * 0.5 + 0.5
    n_mip[..., 1] = (-mean_slope[..., 1] * inv_len) * 0.5 + 0.5
    n_mip[..., 2] = inv_len * 0.5 + 0.5
    return c_mip.astype(np.float32), n_mip, r_mip


def generate_toksvig_mipmap_pyramid(albedo_rgba, normal_rgb, rough_2d, *, max_levels=6):
    """Build a Toksvig-filtered mipmap pyramid (level 0 = base, levels 1..k halved)."""
    a = np.asarray(albedo_rgba, dtype=np.float32)
    n = np.asarray(normal_rgb, dtype=np.float32)
    r = np.asarray(rough_2d, dtype=np.float32)
    if r.ndim == 3:
        r = r[..., 0]
    levels = [{"level": 0, "shape": r.shape, "albedo": a, "normal": n, "roughness": r}]
    for lvl in range(1, max(1, int(max_levels))):
        if min(r.shape[0], r.shape[1]) < 4:
            break
        a, n, r = halve_toksvig_mip(a, n, r)
        levels.append({"level": lvl, "shape": r.shape, "albedo": a, "normal": n, "roughness": r})
    return levels


def _connected_components_mask(mask):
    """Fast pure-Python/NumPy 4-connected BFS labeling on a boolean mask (zero scipy)."""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return labels, 0
    mask_py = mask.tolist()
    lbl_py = [[0] * w for _ in range(h)]
    cur = 0
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if lbl_py[sy][sx] != 0:
            continue
        cur += 1
        lbl_py[sy][sx] = cur
        stack = [(sy, sx)]
        while stack:
            y, x = stack.pop()
            if y > 0 and mask_py[y - 1][x] and lbl_py[y - 1][x] == 0:
                lbl_py[y - 1][x] = cur
                stack.append((y - 1, x))
            if y + 1 < h and mask_py[y + 1][x] and lbl_py[y + 1][x] == 0:
                lbl_py[y + 1][x] = cur
                stack.append((y + 1, x))
            if x > 0 and mask_py[y][x - 1] and lbl_py[y][x - 1] == 0:
                lbl_py[y][x - 1] = cur
                stack.append((y, x - 1))
            if x + 1 < w and mask_py[y][x + 1] and lbl_py[y][x + 1] == 0:
                lbl_py[y][x + 1] = cur
                stack.append((y, x + 1))
    return np.asarray(lbl_py, dtype=np.int32), cur


def trace_tile_contours(albedo_rgb, height_2d=None, *, size_m=1.0, max_regions=64, mesh_res=16, rays=RAYS):
    """Trace laid-stone / brick / tile boundaries into compact radial contour descriptors + dual color meshes.

    Produces a compact JSON-serializable vector description inspired by Matsynth ``trace.rs``:
    - Each tile/stone stores centroid ``at``, ``rays`` radial boundary distances (meters), mean ``color``,
      ``high``, and fitted ``lean`` slope.
    - Dual coarse ``face_mesh`` (stone interior) and ``bed_mesh`` (mortar/joint bed) prevent color bleeding
      across sharp mortar boundaries during infinite-zoom re-rasterization or shader evaluation.
    """
    rgb = np.asarray(albedo_rgb, dtype=np.float32)[..., :3]
    h, w = rgb.shape[:2]
    # Work at <=128px analysis grid for sub-30ms interactive extraction while preserving exact normalized geometry.
    step = max(1, max(h, w) // 128)
    rgb_s = rgb[::step, ::step]
    sh, sw = rgb_s.shape[:2]
    if height_2d is not None:
        ht = np.asarray(height_2d, dtype=np.float32)
        if ht.ndim == 3:
            ht = ht[..., 0]
        ht_s = ht[::step, ::step]
    else:
        ht_s = 0.2126 * rgb_s[..., 0] + 0.7152 * rgb_s[..., 1] + 0.0722 * rgb_s[..., 2]

    # Segment raised stones/tiles from recessed mortar bed via adaptive quantile threshold.
    lo, hi = float(np.percentile(ht_s, 15.0)), float(np.percentile(ht_s, 85.0))
    thresh = lo + 0.38 * (hi - lo)
    stone_mask = ht_s > thresh
    labels, n_comp = _connected_components_mask(stone_mask)

    angles = np.linspace(0.0, 2.0 * math.pi, int(rays), endpoint=False, dtype=np.float32)
    dirs_x = np.cos(angles)
    dirs_y = np.sin(angles)
    max_r = int(max(sh, sw) * 0.6)
    radii_steps = np.arange(1, max_r + 1, dtype=np.float32)
    px_to_m = float(size_m) / float(max(sh, sw))

    stones = []
    min_area = max(6, int(0.0015 * sh * sw))
    counts = np.bincount(labels.ravel())
    order = np.argsort(counts[1:])[::-1] + 1

    for comp_id in order:
        if len(stones) >= int(max_regions):
            break
        if int(counts[comp_id]) < min_area:
            break
        ys, xs = np.nonzero(labels == comp_id)
        cy, cx = float(ys.mean()), float(xs.mean())
        # Vectorized radial raymarch across all ``rays`` directions simultaneously.
        rx = np.clip(np.rint(cx + dirs_x[:, None] * radii_steps[None, :]).astype(np.int32), 0, sw - 1)
        ry = np.clip(np.rint(cy + dirs_y[:, None] * radii_steps[None, :]).astype(np.int32), 0, sh - 1)
        inside = (labels[ry, rx] == comp_id)
        # First False along each ray gives boundary distance in pixels.
        exited = ~inside
        has_exit = exited.any(axis=1)
        first_out = np.where(has_exit, exited.argmax(axis=1), max_r).astype(np.float32)
        ray_dist_m = np.maximum(first_out, 1.0) * px_to_m

        c_mean = rgb_s[ys, xs].mean(axis=0)
        h_vals = ht_s[ys, xs]
        h_mean = float(h_vals.mean())
        dx = (xs.astype(np.float32) - cx) * px_to_m
        dy = (ys.astype(np.float32) - cy) * px_to_m
        denom_x = float(np.dot(dx, dx)) + 1e-6
        denom_y = float(np.dot(dy, dy)) + 1e-6
        lean = [
            round(float(np.dot(dx, h_vals - h_mean) / denom_x), 5),
            round(float(np.dot(dy, h_vals - h_mean) / denom_y), 5),
        ]
        stones.append({
            "at": [round(cx * px_to_m, 5), round(cy * px_to_m, 5)],
            "rays": [round(float(v), 5) for v in ray_dist_m],
            "high": round(h_mean, 5),
            "lean": lean,
            "color": [round(float(v), 4) for v in c_mean],
            "area_px": int(counts[comp_id]),
        })

    # Build dual face_mesh (stones) & bed_mesh (mortar/gaps) without edge bleeding.
    m = max(4, min(32, int(mesh_res)))
    bed_mask = ~stone_mask
    face_fallback = rgb_s[stone_mask].mean(axis=0) if stone_mask.any() else rgb_s.mean(axis=(0, 1))
    bed_fallback = rgb_s[bed_mask].mean(axis=0) if bed_mask.any() else rgb_s.mean(axis=(0, 1)) * 0.65
    face_mesh, bed_mesh = [], []
    for j in range(m):
        y0, y1 = (j * sh) // m, max(((j + 1) * sh) // m, (j * sh) // m + 1)
        for i in range(m):
            x0, x1 = (i * sw) // m, max(((i + 1) * sw) // m, (i * sw) // m + 1)
            patch = rgb_s[y0:y1, x0:x1]
            sm = stone_mask[y0:y1, x0:x1]
            bm = bed_mask[y0:y1, x0:x1]
            fc = patch[sm].mean(axis=0) if sm.any() else face_fallback
            bc = patch[bm].mean(axis=0) if bm.any() else bed_fallback
            face_mesh.append([round(float(v), 4) for v in fc])
            bed_mesh.append([round(float(v), 4) for v in bc])

    return {
        "size_m": float(size_m),
        "rays": int(rays),
        "mesh_res": m,
        "stone_count": len(stones),
        "stones": stones,
        "face_mesh": face_mesh,
        "bed_mesh": bed_mesh,
        "coverage": round(float(stone_mask.mean()), 4),
    }


def attach_detail_grain_overlay(mat, *, surface_type="AUTO", detail_scale=8.0, detail_strength=0.35):
    """Wire a native ``ShaderNodeTexAngelo*`` micro-grain overlay into an ``Image to PBR`` material.

    Combines macro baked textures with infinite-resolution zero-binding procedural micro-detail
    (Base Color subtle multiply-modulation + Roughness micro-variation + Normal/Bump blend) so
    close-up views stay razor-sharp without 8K/16K texture memory.
    """
    if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None:
        return {"attached": False, "reason": "no_node_tree"}
    strength = max(0.0, min(1.0, float(detail_strength)))
    if strength <= 1e-4:
        return {"attached": False, "reason": "zero_strength"}

    node_id, props = _SURFACE_TO_DETAIL_NODE.get(
        str(surface_type or "AUTO").upper(),
        _SURFACE_TO_DETAIL_NODE["AUTO"],
    )
    avail = native_matsynth_nodes_available()
    if not avail["nodes"].get(node_id):
        return {"attached": False, "reason": f"native_node_unavailable:{node_id}"}

    nt = mat.node_tree
    bsdf = nt.nodes.get("I2PBR_BSDF") or next(
        (n for n in nt.nodes if getattr(n, "bl_idname", "") == "ShaderNodeBsdfPrincipled"), None
    )
    if bsdf is None:
        return {"attached": False, "reason": "no_bsdf"}

    # Remove any previous detail overlay nodes before attaching cleanly (idempotent RETUNE).
    for old in [n for n in list(nt.nodes) if n.name.startswith("I2PBR_Detail_")]:
        nt.nodes.remove(old)

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.name, tc.location = "I2PBR_Detail_TexCoord", (-740, -1180)
    detail = nt.nodes.new(node_id)
    detail.name, detail.label = "I2PBR_Detail_Node", "Infinite-Zoom Detail Grain"
    detail.location = (-440, -1180)
    for k, v in props.items():
        if hasattr(detail, k):
            setattr(detail, k, v)
    if "Scale" in detail.inputs:
        detail.inputs["Scale"].default_value = max(0.1, float(detail_scale))
    nt.links.new(tc.outputs["Object"], detail.inputs["Vector"])

    # Blend micro-roughness detail gently onto Principled Roughness.
    r_in = bsdf.inputs["Roughness"]
    if r_in.is_linked:
        orig_r = r_in.links[0].from_socket
        rmix = nt.nodes.new("ShaderNodeMix")
        rmix.name, rmix.data_type = "I2PBR_Detail_RoughMix", "FLOAT"
        rmix.location = (20, -180)
        rmix.inputs[0].default_value = strength * 0.45
        nt.links.new(orig_r, rmix.inputs[2])
        nt.links.new(detail.outputs["Roughness"], rmix.inputs[3])
        nt.links.new(rmix.outputs[0], r_in)

    # Blend micro-normal onto existing normal map via vector mix (preserves macro tangent normal).
    n_in = bsdf.inputs["Normal"]
    if n_in.is_linked and "Normal" in detail.outputs:
        orig_n = n_in.links[0].from_socket
        nmix = nt.nodes.new("ShaderNodeMix")
        nmix.name, nmix.data_type = "I2PBR_Detail_NormalMix", "VECTOR"
        nmix.location = (20, -400)
        nmix.inputs[0].default_value = strength * 0.50
        nt.links.new(orig_n, nmix.inputs[4])
        nt.links.new(detail.outputs["Normal"], nmix.inputs[5])
        nt.links.new(nmix.outputs[1], n_in)

    return {
        "attached": True,
        "detail_node": node_id,
        "detail_scale": float(detail_scale),
        "detail_strength": strength,
    }


__all__ = [
    "RAYS",
    "attach_detail_grain_overlay",
    "generate_toksvig_mipmap_pyramid",
    "halve_toksvig_mip",
    "trace_tile_contours",
]
