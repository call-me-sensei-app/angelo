# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transfer open sleeves in arm-local coordinates, preserving the cut of the cuff."""

from collections import defaultdict
import math


def _openings(cloth, tris):
    """Yield closed non-branching boundary components. Ignore tears and nonmanifold joins."""
    import numpy as np

    count = len(cloth)
    tri = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    a, b = tri.ravel(), tri[:, [1, 2, 0]].ravel()
    edges, degree = np.unique(np.minimum(a, b) * count + np.maximum(a, b), return_counts=True)
    # An exported UV seam can split a cuff. Join coincident boundary vertices
    # for loop detection only, keeping all copies as distance seeds.
    boundary = edges[degree == 1]
    if not len(boundary):
        return
    ids, pairs = np.unique(np.stack(divmod(boundary, count), axis=1), return_inverse=True)
    tolerance = max(1e-10, np.ptp(cloth, axis=0).max() * 1e-7)
    _, first, inverse = np.unique(
        np.rint(cloth[ids] / tolerance), axis=0, return_index=True, return_inverse=True,
    )
    inverse = inverse.ravel()
    pairs = np.sort(inverse[pairs].reshape(-1, 2), axis=1)
    pairs, degree = np.unique(pairs, axis=0, return_counts=True)
    copies = defaultdict(list)
    for i, index in zip(inverse, ids):
        copies[i].append(index)
    adj = defaultdict(list)
    for u, v in pairs[degree == 1]:
        if u == v:
            continue
        adj[u].append(v)
        adj[v].append(u)
    while adj:
        stack = [next(iter(adj))]
        loop = []
        closed = True
        while stack:
            i = stack.pop()
            if i in adj:
                neighbors = adj.pop(i)
                stack.extend(neighbors)
                closed &= len(neighbors) == 2
                loop.append(i)
        if closed and len(loop) >= 5:
            yield ids[first[loop]], np.asarray([index for i in loop for index in copies[i]])


def _cuffs(cloth, openings, info):
    """Find the outermost tubular opening on each side, separate from neck and hem."""
    import numpy as np

    cuffs = {}
    width = info["trunk_rx"]
    for ring, loop in openings:
        points = cloth[ring]
        center = points.mean(axis=0)
        dx = center[0] - info["gcx"]
        if abs(dx) < 1.15 * width or np.ptp(points[:, 2]) > 0.45 * info["gh"]:
            continue
        # Pocket slits and multi-panel perimeters are not tubular openings.
        size = np.linalg.svd(points - center, compute_uv=False) / math.sqrt(len(points))
        if size[1] < max(0.08 * width, size[0] * 0.28) or size[2] > size[1] * 0.65:
            continue
        side = "l" if dx > 0 else "r"
        if side not in cuffs or abs(dx) > cuffs[side][0]:
            cuffs[side] = (abs(dx), center, loop)
    return cuffs


def _detached_cap(cloth, openings, distance, info, cuff):
    """A separate sleeve tube has a second rim at the shoulder. Use it
    directly instead of blending its vertices into a distant bodice.
    """
    import numpy as np

    component = np.isfinite(distance)
    x = cloth[component, 0] - info["gcx"]
    if x.min() <= 0.0 <= x.max():
        return None
    others = [ring for ring, _ in openings if component[ring[0]] and distance[ring[0]] > 0.0]
    if len(others) != 1:
        return None
    cap = cloth[others[0]].mean(axis=0)
    if abs(cap[0] - info["gcx"]) >= abs(cuff[0] - info["gcx"]):
        return None
    return cap


def _section_frame(path, t):
    """Centerline and two perpendicular vectors at normalized distances along a bent sleeve."""
    import numpy as np

    segments = np.diff(path, axis=0)
    lengths = np.linalg.norm(segments, axis=1)
    joint = lengths[0] / lengths.sum()
    u = t[:, None]
    centers = path[0] + np.minimum(u / joint, 1.0) * segments[0]
    centers += np.maximum((u - joint) / (1.0 - joint), 0.0) * segments[1]
    mix = np.clip(0.5 + (u - joint) / 0.25, 0.0, 1.0)
    axes = (1.0 - mix) * segments[0] / lengths[0] + mix * segments[1] / lengths[1]
    axes /= np.maximum(np.linalg.norm(axes, axis=1, keepdims=True), 1e-8)
    # Transport the section around the bend by the shortest rotation. Using
    # a fixed back vector at every station collapses forward-pointing cuffs.
    upper = segments[0] / lengths[0]
    ref = np.cross(upper, [0.0, 1.0, 0.0])
    if np.linalg.norm(ref) < 1e-6:
        ref = np.cross(upper, [0.0, 0.0, 1.0])
    ref /= np.linalg.norm(ref)
    rotation = np.cross(upper, axes)
    delta = np.cross(rotation, ref)
    up = ref + delta + np.cross(rotation, delta) / np.maximum(1.0 + axes @ upper, 1e-8)[:, None]
    return centers, up, np.cross(up, axes)


def _yoke_top(cloth, info):
    """Use the upper edge at the sides of the bodice, below any hood."""
    import numpy as np

    width = info["trunk_rx"]
    dx = np.abs(cloth[:, 0] - info["gcx"])
    band = cloth[(dx > 0.8 * width) & (dx < 1.3 * width), 2]
    return np.percentile(band, 98) if len(band) >= 8 else info["gz_max"]


def _source_line(info, cuff, side, source, target, yoke, cap_center):
    """Infer shoulder and sleeve length. Preserve cropped and intentionally extended sleeves."""
    import numpy as np

    sign = 1.0 if side == "l" else -1.0
    dst = target.arm_paths[side]
    src = (getattr(source, "arm_paths", None) or {}).get(side)
    if source is None:
        # A garment already near the target wrist gives a better scale
        # reference than its silhouette, especially for hoods and wide tees.
        shift = np.array([info["gcx"] - target.center_x, info["gcy"] - target.center_y, 0.0])
        if np.linalg.norm(cuff - dst[2] - shift) <= 0.18 * np.linalg.norm(dst[2] - dst[0]):
            source, src = target, dst
    if src is not None:
        shift = np.array([info["gcx"] - source.center_x, info["gcy"] - source.center_y, 0.0])
        src = src + shift
        shoulder = src[0]
        scale = target.height / source.height
        reference = np.linalg.norm(src[2] - shoulder)
    else:
        # Infer size from the yoke's height above the feet when compatible
        # with the panel width. Otherwise the garment may be off the ground.
        cap = max(0.30 * target.shoulder_half_x, target.z_shoulder - dst[0, 2])
        ratio = (yoke - target.z_min) / max(dst[0, 2] + cap - target.z_min, 1e-6)
        width = target.shoulder_half_x * ratio
        if not info["trunk_rx"] / 1.5 <= width <= 1.5 * info["trunk_rx"]:
            width = np.clip(info["top_rx"], info["trunk_rx"], 1.25 * info["trunk_rx"])
        scale = np.clip(target.shoulder_half_x / width, 0.65, 1.55)
        shoulder = np.array([info["gcx"] + sign * width, info["gcy"], yoke - cap / scale])
        reference = np.linalg.norm(dst[2] - dst[0]) / scale
    if cap_center is not None:
        shoulder = cap_center
    length = np.linalg.norm(cuff - shoulder)
    if length < 0.6 * info["trunk_rx"] or reference < 1e-5:
        return None
    fraction = length / reference
    # Use a smooth transition at wrist-length so small size differences
    # cannot accidentally switch a three-quarter sleeve to a full sleeve.
    proximity = np.clip((abs(fraction - 1.0) - 0.10) / 0.12, 0.0, 1.0)
    fraction = 1.0 + (fraction - 1.0) * proximity * proximity * (3.0 - 2.0 * proximity)
    elbow = 0.5 * (shoulder + cuff)
    if src is not None and fraction > 0.75:
        bend = src[1] - 0.5 * (src[0] + src[2])
        if np.linalg.norm(bend) < 0.5 * length:
            elbow += bend
    return np.array([shoulder, elbow, cuff]), fraction, scale


def fit_open_sleeves(cloth, edges, tris, info, source, target, mapped):
    """Refine the coarse transfer from the original sleeve, blending into the mapped armhole.

    Keep the angle-based alignment for meshes without reliable openings or arm landmarks.
    All coordinates here are canonical and only cloth vertices are passed in.
    """
    import numpy as np

    if not getattr(target, "arm_paths", None) or not len(tris) or edges is None or not len(edges):
        return
    if info["region"] not in ("SLEEVED_UPPER", "SLEEVED_DRESS"):
        return
    from .cloth_geodesic_weights import _build_weighted_graph, multi_source_geodesic

    openings = list(_openings(cloth, tris))
    cuffs = _cuffs(cloth, openings, info)
    if not cuffs:
        return
    graph = _build_weighted_graph(cloth, edges)
    yoke = _yoke_top(cloth, info)
    for side, (_, cuff, loop) in cuffs.items():
        if side not in target.arm_paths:
            continue
        distance = multi_source_geodesic(graph, loop)
        cap = _detached_cap(cloth, openings, distance, info, cuff)
        src_line = _source_line(info, cuff, side, source, target, yoke, cap)
        if src_line is None:
            continue
        src, fraction, scale = src_line
        dst = target.arm_paths[side]
        segments = np.diff(src, axis=0)
        lengths = np.linalg.norm(segments, axis=1)
        length = lengths.sum()
        if lengths.min() < 1e-6:
            continue
        # Follow the sleeve over the fabric. A flared jacket hem may be as
        # far from the midline as the cuff but is only reachable via the shoulder.
        ids = np.flatnonzero(distance < length) if cap is None else np.flatnonzero(np.isfinite(distance))
        if len(ids) <= len(loop):
            continue
        # Project each side of the bend onto its own axis. A single
        # shoulder-to-wrist projection shears the cuff on bent arms.
        along = (cloth[ids] - src[1]) @ (segments / lengths[:, None]).T
        mix = np.clip(0.5 + along.mean(axis=1) / (0.25 * length), 0.0, 1.0)
        t = (lengths[0] + (1 - mix) * along[:, 0] + mix * along[:, 1]) / length
        start, up, back = _section_frame(src, t)
        end, up_new, back_new = _section_frame(dst, t * fraction)
        offset = cloth[ids] - start
        radial = (np.sum(offset * up, axis=1)[:, None] * up_new
                  + np.sum(offset * back, axis=1)[:, None] * back_new)
        # Scale the body contribution separately from the panel's ease.
        sr = (getattr(source, "arm_radii", None) or {}).get(side)
        tr = (getattr(target, "arm_radii", None) or {}).get(side)
        if sr is not None and tr is not None:
            radius = np.linalg.norm(radial, axis=1)
            gain = np.interp(t * fraction, [0.0, 0.5, 1.0], tr - sr * scale)
            scale = np.clip(scale + gain / np.maximum(radius, 1e-6), 0.55, 1.85)[:, None]
        fitted = end + scale * radial
        if cap is not None:
            mapped[ids] = fitted
            continue
        blend = min(0.65 * length, 1.5 * info["trunk_rx"])
        weight = np.clip((length - distance[ids]) / blend, 0.0, 1.0)
        weight = weight * weight * (3.0 - 2.0 * weight)
        mapped[ids] += weight[:, None] * (fitted - mapped[ids])
