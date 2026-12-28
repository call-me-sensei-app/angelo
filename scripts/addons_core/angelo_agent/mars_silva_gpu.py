# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-09: SILVA-GPU Scene-Aware Botanical Obstacles, Instanced Groves & Climbing Vines.

Cross-platform across macOS, Windows, and Linux; imports cleanly without ``bpy``.
Controlled by ``ANGELO_MARS_SILVA_GPU`` via ``perf_flags`` with JSONL trace telemetry.
"""

import math, random, re, time
try: import numpy as np
except ImportError: np = None  # pragma: no cover
from . import perf_flags
from .studios.treegen import spec as tg_spec

_NON_IDENT, _DEFAULT_VINE_COLOR = re.compile(r"[^A-Za-z0-9_]+"), [0.14, 0.34, 0.12, 1.0]
class SilvaGpuError(ValueError): """Validation or planning error in MARS-09 Silva-GPU."""
class SilvaGpuDisabledError(SilvaGpuError): """Raised when MARS-09 Silva-GPU is disabled via ``ANGELO_MARS_SILVA_GPU=0``."""
def is_enabled(environ=None): return perf_flags.mars_silva_gpu(environ=environ)


def _derive_alias(name, fallback="silva"):
    s = _NON_IDENT.sub("_", str(name or "").strip()).strip("_").lower()
    return fallback if not s else (("v_" + s) if not s[0].isalpha() else s)[:26]


def _normalize_bbox(raw, label="bbox"):
    """Normalize dict/pair/flat AABB into ``((x0, y0, z0), (x1, y1, z1), extra_clearance)``."""
    extra = 0.0
    if isinstance(raw, dict):
        lo, hi = raw.get("min"), raw.get("max")
        extra = max(0.0, float(raw.get("clearance", 0.0) or 0.0))
        if not (isinstance(lo, (list, tuple)) and isinstance(hi, (list, tuple)) and len(lo) in (2, 3) and len(hi) == len(lo)):
            raise SilvaGpuError(f"{label} dict must contain 2D or 3D 'min' and 'max'")
        lo3 = (float(lo[0]), float(lo[1]), float(lo[2]) if len(lo) == 3 else 0.0)
        hi3 = (float(hi[0]), float(hi[1]), float(hi[2]) if len(hi) == 3 else 0.0)
    elif isinstance(raw, (list, tuple)) and len(raw) == 2 and isinstance(raw[0], (list, tuple)):
        lo, hi = raw[0], raw[1]
        if len(lo) not in (2, 3) or len(hi) != len(lo):
            raise SilvaGpuError(f"{label} pair must hold 2D or 3D vectors")
        lo3 = (float(lo[0]), float(lo[1]), float(lo[2]) if len(lo) == 3 else 0.0)
        hi3 = (float(hi[0]), float(hi[1]), float(hi[2]) if len(hi) == 3 else 0.0)
    elif isinstance(raw, (list, tuple)) and len(raw) in (4, 6):
        lo3 = (float(raw[0]), float(raw[1]), 0.0 if len(raw) == 4 else float(raw[2]))
        hi3 = (float(raw[2]), float(raw[3]), 0.0) if len(raw) == 4 else (float(raw[3]), float(raw[4]), float(raw[5]))
    else:
        raise SilvaGpuError(f"Unsupported {label} format")
    if any(not math.isfinite(c) for c in (*lo3, *hi3)):
        raise SilvaGpuError(f"{label} contains non-finite coordinates")
    return tuple(min(lo3[i], hi3[i]) for i in range(3)), tuple(max(lo3[i], hi3[i]) for i in range(3)), extra


def _parse_obstacles(obstacles):
    return [_normalize_bbox(ob, label=f"obstacles[{idx}]") for idx, ob in enumerate(obstacles or ())]


def _halton(index, base):
    f, r, i = 1.0, 0.0, int(index)
    while i > 0:
        f /= base; r += f * (i % base); i //= base
    return r


def _aabb_overlap_3d(a_lo, a_hi, b_lo, b_hi, margin=0.0):
    return all(a_lo[i] - margin <= b_hi[i] and b_lo[i] - margin <= a_hi[i] for i in range(3))


def _clears_obstacles(x, y, z0, max_h, rad, obs_list):
    t_lo, t_hi = (x - rad, y - rad, z0), (x + rad, y + rad, z0 + max_h)
    return not any(_aabb_overlap_3d(t_lo, t_hi, o_lo, o_hi, margin=o_clr) for o_lo, o_hi, o_clr in obs_list)


def _sample_grove_points(count, b_lo, b_hi, obs_list, min_spacing, max_h, trunk_rad, seed):
    rng = random.Random(int(seed) * 2654435761 + 17)
    x0, y0, z0 = b_lo[0] + trunk_rad, b_lo[1] + trunk_rad, b_lo[2]
    x1, y1 = b_hi[0] - trunk_rad, b_hi[1] - trunk_rad
    if x1 <= x0 or y1 <= y0:
        raise SilvaGpuError("Grove bounds are too narrow for tree trunk clearance")

    def _run_pass(spacing, existing):
        pts, s2, cell = list(existing), spacing * spacing, max(spacing / math.sqrt(2.0), 1e-4)
        grid = {(int(math.floor((px - x0) / cell)), int(math.floor((py - y0) / cell))): i for i, (px, py) in enumerate(pts)}

        def _ok(cx, cy):
            if not (x0 <= cx <= x1 and y0 <= cy <= y1) or not _clears_obstacles(cx, cy, z0, max_h, trunk_rad, obs_list):
                return False
            gx, gy = int(math.floor((cx - x0) / cell)), int(math.floor((cy - y0) / cell))
            for dx in (-2, -1, 0, 1, 2):
                for dy in (-2, -1, 0, 1, 2):
                    ni = grid.get((gx + dx, gy + dy))
                    if ni is not None and (cx - pts[ni][0]) ** 2 + (cy - pts[ni][1]) ** 2 < s2:
                        return False
            return True

        def _add(cx, cy):
            idx = len(pts); pts.append((cx, cy))
            grid[(int(math.floor((cx - x0) / cell)), int(math.floor((cy - y0) / cell)))] = idx
            return idx

        active, h_idx, span_x, span_y = list(range(len(pts))), 1 + (int(seed) % 97) * 7, x1 - x0, y1 - y0
        for _ in range(max(count * 24, 128)):
            if len(pts) >= count: break
            cx, cy = x0 + _halton(h_idx, 2) * span_x, y0 + _halton(h_idx, 3) * span_y
            h_idx += 1
            if _ok(cx, cy):
                active.append(_add(cx, cy))
                while active and len(pts) < count:
                    ai = rng.randrange(len(active))
                    bx, by = pts[active[ai]]
                    placed = False
                    for _ in range(24):
                        ang, rad = rng.uniform(0.0, math.tau), spacing * (1.0 + rng.random())
                        nx, ny = bx + math.cos(ang) * rad, by + math.sin(ang) * rad
                        if _ok(nx, ny):
                            active.append(_add(nx, ny)); placed = True
                            if len(pts) >= count: break
                    if not placed: active.pop(ai)
        return pts

    eff_spacing = max(0.2, float(min_spacing))
    pts = _run_pass(eff_spacing, [])
    for factor in (0.9, 0.8, 0.7, 0.55):
        if len(pts) >= count: break
        eff_spacing = max(trunk_rad * 2.05, float(min_spacing) * factor)
        pts = _run_pass(eff_spacing, pts)
    return pts[:count], eff_spacing


def plan_scene_aware_grove(species, count, bounds, *, obstacles=None, min_spacing=2.5,
                           height_range=(4.0, 6.5), detail="SCENE", seed=1, max_prototypes=2,
                           environ=None, scene_target=None, kind="tree", collection=None,
                           name_prefix=None, alias_prefix=None, trunk_clearance=0.45):
    """Plan an obstacle-free, prototype-instanced TreeGen grove emitting validated ``treegen_studio`` ops."""
    if not perf_flags.mars_silva_gpu(environ=environ):
        raise SilvaGpuDisabledError("MARS-09 Silva-GPU is disabled via ANGELO_MARS_SILVA_GPU=0")
    t0 = time.perf_counter()
    n_req = int(count)
    if not (1 <= n_req <= 128):
        raise SilvaGpuError(f"Grove count must be in 1..128 (got {n_req})")
    det = str(detail or "SCENE").strip().upper()
    if det not in tg_spec.DETAIL_MODES:
        raise SilvaGpuError(f"Unsupported TreeGen detail tier: {detail!r}")
    h_lo, h_hi = float(height_range[0]), float(height_range[1])
    if not (0.05 <= h_lo <= h_hi <= 120.0):
        raise SilvaGpuError(f"Invalid height_range: {height_range!r}")
    trunk_rad = max(0.1, float(trunk_clearance))
    b_lo, b_hi, _ = _normalize_bbox(bounds, label="bounds")
    obs_list = _parse_obstacles(obstacles)

    pts, eff_spacing = _sample_grove_points(n_req, b_lo, b_hi, obs_list, float(min_spacing), h_hi, trunk_rad, seed)
    rng = random.Random(int(seed) * 11400714819323198485 + 31)
    sp_str = str(species or "English Oak").strip()[:64] or "English Oak"
    n_pref = str(name_prefix or sp_str.replace(" ", "_"))[:40]
    a_pref = _derive_alias(alias_prefix or n_pref, fallback="tree")[:20]

    n_protos = min(max(1, int(max_prototypes)), max(1, len(pts)))
    proto_seeds = [int(seed) + i * 101 for i in range(n_protos)]
    proto_height = round(0.5 * (h_lo + h_hi), 3)
    proto_aliases, instancing_on = {}, perf_flags.p2_treegen_instancing(environ=environ)
    ops, placements, instanced_count = [], [], 0

    for idx, (x, y) in enumerate(pts):
        p_idx, p_seed = idx % n_protos, proto_seeds[idx % n_protos]
        target_h = rng.uniform(h_lo, h_hi)
        s_z = max(0.25, min(4.0, target_h / max(proto_height, 0.05)))
        s_xy = max(0.25, min(4.0, s_z * rng.uniform(0.92, 1.08)))
        loc = [round(x, 4), round(y, 4), round(b_lo[2], 4)]
        rot_deg = [round(rng.uniform(-2.2, 2.2), 2), round(rng.uniform(-2.2, 2.2), 2), round(rng.uniform(0.0, 360.0), 2)]
        scale = [round(s_xy, 4), round(s_xy, 4), round(s_z, 4)]

        is_proto = p_idx not in proto_aliases
        alias = f"{a_pref}_p{p_idx}" if is_proto else f"{a_pref}_{idx:02d}"
        obj_name = f"{n_pref}_{idx + 1:02d}"
        params = {
            "operation": "GROW_PLANT", "species": sp_str, "kind": str(kind), "detail": det,
            "seed": p_seed, "height": proto_height, "object_name": obj_name, "alias": alias,
            "location": loc, "rotation_deg": rot_deg, "scale": scale, "allow_instancing": bool(instancing_on),
        }
        if collection:
            params["collection"] = str(collection)[:64]
        inst_from = None
        if is_proto:
            proto_aliases[p_idx] = alias
        elif instancing_on:
            inst_from = f"${proto_aliases[p_idx]}"
            params["instance_from"] = inst_from
            instanced_count += 1

        ops.append({"kind": "treegen_studio", "target": scene_target, "parameters": params})
        t_lo = [round(x - trunk_rad, 4), round(y - trunk_rad, 4), round(b_lo[2], 4)]
        t_hi = [round(x + trunk_rad, 4), round(y + trunk_rad, 4), round(b_lo[2] + target_h, 4)]
        placements.append({"alias": alias, "name": obj_name, "location": loc, "rotation_deg": rot_deg, "scale": scale,
                           "height": round(target_h, 3), "prototype_index": p_idx, "seed": p_seed,
                           "instance_from": inst_from, "bbox": {"min": t_lo, "max": t_hi}})

    collisions = sum(1 for pl in placements if any(_aabb_overlap_3d(pl["bbox"]["min"], pl["bbox"]["max"], o_lo, o_hi, margin=o_clr) for o_lo, o_hi, o_clr in obs_list))
    min_pair = min((math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1]) for i in range(len(pts)) for j in range(i + 1, len(pts))), default=0.0)
    used_seeds = sorted({pl["seed"] for pl in placements})
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_silva_gpu", elapsed_ms, tool="plan_scene_aware_grove",
                            extra={"placed": len(placements), "prototypes": len(used_seeds), "instanced": instanced_count, "collisions": collisions},
                            environ=environ)
    return {
        "ok": True, "species": sp_str, "detail": det, "requested_count": n_req, "placed_count": len(placements),
        "prototype_count": len(used_seeds), "prototype_seeds": used_seeds, "instanced_count": instanced_count,
        "obstacle_collisions": collisions, "effective_min_spacing": round(eff_spacing, 4),
        "min_pairwise_spacing": round(min_pair, 4), "placements": placements, "operations": ops, "elapsed_ms": elapsed_ms,
    }


def _rounded_box_perimeter_point(s_frac, cx, cy, hx, hy, d_out):
    """Exact Minkowski-offset rounded-box perimeter point & unit outward XY normal at ``s_frac in [0, 1)``."""
    lx, ly, arc = 2.0 * hx, 2.0 * hy, 0.5 * math.pi * d_out
    u = (s_frac % 1.0) * (2.0 * (lx + ly) + 4.0 * arc)
    if u < ly: return cx + hx + d_out, cy - hy + u, 1.0, 0.0
    u -= ly
    if u < arc:
        a = u / max(d_out, 1e-9); return cx + hx + d_out * math.cos(a), cy + hy + d_out * math.sin(a), math.cos(a), math.sin(a)
    u -= arc
    if u < lx: return cx + hx - u, cy + hy + d_out, 0.0, 1.0
    u -= lx
    if u < arc:
        a = 0.5 * math.pi + u / max(d_out, 1e-9); return cx - hx + d_out * math.cos(a), cy + hy + d_out * math.sin(a), math.cos(a), math.sin(a)
    u -= arc
    if u < ly: return cx - hx - d_out, cy + hy - u, -1.0, 0.0
    u -= ly
    if u < arc:
        a = math.pi + u / max(d_out, 1e-9); return cx - hx + d_out * math.cos(a), cy - hy + d_out * math.sin(a), math.cos(a), math.sin(a)
    u -= arc
    if u < lx: return cx - hx + u, cy - hy - d_out, 0.0, -1.0
    u -= lx
    a = 1.5 * math.pi + u / max(d_out, 1e-9)
    return cx + hx + d_out * math.cos(a), cy - hy + d_out * math.sin(a), math.cos(a), math.sin(a)


def _cross3(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm3(v):
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / ln, v[1] / ln, v[2] / ln) if ln > 1e-12 else (0.0, 0.0, 1.0)


def _box_signed_distance(pt, bmin, bmax):
    qx, qy, qz = max(bmin[0] - pt[0], 0.0, pt[0] - bmax[0]), max(bmin[1] - pt[1], 0.0, pt[1] - bmax[1]), max(bmin[2] - pt[2], 0.0, pt[2] - bmax[2])
    if qx > 0.0 or qy > 0.0 or qz > 0.0:
        return math.sqrt(qx * qx + qy * qy + qz * qz)
    return -min(pt[0] - bmin[0], bmax[0] - pt[0], pt[1] - bmin[1], bmax[1] - pt[1], pt[2] - bmin[2], bmax[2] - pt[2])


def prune_foliage_outside_obstacles(verts, faces, obstacles, *, margin=0.0, environ=None):
    """Fast vectorized filter removing any face whose vertices or centroid intrude into an obstacle AABB."""
    if not perf_flags.mars_silva_gpu(environ=environ):
        return [list(v) for v in verts], [list(f) for f in faces]
    obs = _parse_obstacles(obstacles)
    if not obs or not verts or not faces:
        return [list(v) for v in verts], [list(f) for f in faces]
    m_base = max(0.0, float(margin))

    if np is not None:
        v_arr = np.asarray(verts, dtype=np.float64)
        o_lo = np.array([[lo[0] - m_base - clr, lo[1] - m_base - clr, lo[2] - m_base - clr] for lo, _, clr in obs])
        o_hi = np.array([[hi[0] + m_base + clr, hi[1] + m_base + clr, hi[2] + m_base + clr] for _, hi, clr in obs])
        v_in = np.any(np.all((v_arr[:, None, :] >= o_lo[None, :, :]) & (v_arr[:, None, :] <= o_hi[None, :, :]), axis=2), axis=1)
        if len({len(f) for f in faces}) == 1:
            f_arr = np.asarray(faces, dtype=np.int64)
            cents = v_arr[f_arr].mean(axis=1)
            c_in = np.any(np.all((cents[:, None, :] >= o_lo[None, :, :]) & (cents[:, None, :] <= o_hi[None, :, :]), axis=2), axis=1)
            kept_f = f_arr[(~np.any(v_in[f_arr], axis=1)) & (~c_in)]
            if kept_f.size == 0:
                return [], []
            used_v, inv = np.unique(kept_f.reshape(-1), return_inverse=True)
            return np.round(v_arr[used_v], 6).tolist(), inv.reshape(kept_f.shape).astype(int).tolist()
        kept_raw = [f for f in faces if not any(v_in[i] for i in f) and not any(
            o_lo[k, 0] <= sum(v_arr[i, 0] for i in f) / len(f) <= o_hi[k, 0]
            and o_lo[k, 1] <= sum(v_arr[i, 1] for i in f) / len(f) <= o_hi[k, 1]
            and o_lo[k, 2] <= sum(v_arr[i, 2] for i in f) / len(f) <= o_hi[k, 2] for k in range(len(obs)))]
    else:
        pt_in = lambda p: any(lo[0] - m_base - c <= p[0] <= hi[0] + m_base + c and lo[1] - m_base - c <= p[1] <= hi[1] + m_base + c and lo[2] - m_base - c <= p[2] <= hi[2] + m_base + c for lo, hi, c in obs)
        v_in = [pt_in(p) for p in verts]
        kept_raw = [f for f in faces if not any(v_in[i] for i in f) and not pt_in(tuple(sum(verts[i][a] for i in f) / len(f) for a in range(3)))]

    remap, new_v, new_f = {}, [], []
    for f in kept_raw:
        nf = []
        for idx in f:
            ni = remap.get(idx)
            if ni is None:
                ni = len(new_v); remap[idx] = ni; new_v.append([round(float(c), 6) for c in verts[idx]])
            nf.append(ni)
        new_f.append(nf)
    return new_v, new_f


def generate_climbing_vine(target_bbox, *, strands=4, wraps=2.5, radius=0.025, leaf_count=24,
                           seed=1, name="Vine", environ=None, alias=None, mat=None,
                           base_color=None, obstacles=None, clearance=0.015):
    """Generate an exterior-clinging phototropic climbing vine with 0 inward penetration & leaf cards."""
    if not perf_flags.mars_silva_gpu(environ=environ):
        raise SilvaGpuDisabledError("MARS-09 Silva-GPU is disabled via ANGELO_MARS_SILVA_GPU=0")
    t0 = time.perf_counter()
    bmin, bmax, extra_clr = _normalize_bbox(target_bbox, label="target_bbox")
    n_strands, n_wraps = max(1, min(16, int(strands))), max(0.25, min(12.0, float(wraps)))
    base_r, n_leaves = max(0.003, min(0.25, float(radius))), max(0, min(320, int(leaf_count)))
    clr = max(0.004, float(clearance) + extra_clr)
    hx, hy, hz = max(0.02, 0.5 * (bmax[0] - bmin[0])), max(0.02, 0.5 * (bmax[1] - bmin[1])), max(0.1, bmax[2] - bmin[2])
    cx, cy, z0 = 0.5 * (bmin[0] + bmax[0]), 0.5 * (bmin[1] + bmax[1]), bmin[2]

    rng = random.Random(int(seed) * 6364136223846793005 + 1442695040888963407)
    sides = 5
    max_steps = max(8, min(36, int((1850 - n_leaves * 4) // max(n_strands * sides, 1)) - 2))
    steps = max(10, min(max_steps, int(round(n_wraps * 12))))

    verts, faces, leaf_anchors = [], [], []
    for s_idx in range(n_strands):
        phase, direction = (s_idx / n_strands) + rng.uniform(-0.04, 0.04), (1.0 if s_idx % 2 == 0 else -1.0)
        wobble_freq, wobble_ph = rng.uniform(2.5, 4.5), rng.uniform(0.0, math.tau)
        z_start, z_end = z0 + rng.uniform(0.0, 0.06 * hz), z0 + hz * rng.uniform(0.88, 0.99)
        centers, out_ns, radii = [], [], []
        for k in range(steps + 1):
            t = k / steps
            r_k = base_r * (1.0 - 0.62 * t)
            d_out = base_r + clr + 0.5 * base_r * (1.0 + math.sin(t * wobble_freq * math.tau + wobble_ph))
            s_pos = phase + direction * n_wraps * t + 0.025 * math.sin(t * 3.0 * math.tau + s_idx)
            px, py, nx, ny = _rounded_box_perimeter_point(s_pos, cx, cy, hx, hy, d_out)
            centers.append((px, py, z_start + t * (z_end - z_start))); out_ns.append((nx, ny, 0.0)); radii.append(r_k)

        ring_start = len(verts)
        for k in range(steps + 1):
            p_prev, p_next = centers[max(0, k - 1)], centers[min(steps, k + 1)]
            tang = _norm3((p_next[0] - p_prev[0], p_next[1] - p_prev[1], p_next[2] - p_prev[2]))
            n_out = out_ns[k]
            binorm = _norm3(_cross3(tang, n_out))
            frame_n = _norm3(_cross3(binorm, tang))
            if frame_n[0] * n_out[0] + frame_n[1] * n_out[1] < 0.0:
                frame_n = (-frame_n[0], -frame_n[1], -frame_n[2])
            pc, rk = centers[k], radii[k]
            for j in range(sides):
                ang = math.tau * j / sides
                ca, sa = math.cos(ang), math.sin(ang)
                verts.append([round(pc[0] + rk * (ca * frame_n[0] + sa * binorm[0]), 6),
                              round(pc[1] + rk * (ca * frame_n[1] + sa * binorm[1]), 6),
                              round(pc[2] + rk * (ca * frame_n[2] + sa * binorm[2]), 6)])
            if 1 <= k < steps:
                leaf_anchors.append((pc, n_out, rk))

        for k in range(steps):
            r0, r1 = ring_start + k * sides, ring_start + (k + 1) * sides
            for j in range(sides):
                jn = (j + 1) % sides
                faces.append([r0 + j, r0 + jn, r1 + jn])
                faces.append([r0 + j, r1 + jn, r1 + j])

    actual_leaves = 0
    if n_leaves > 0 and leaf_anchors:
        stride = len(leaf_anchors) / n_leaves
        for li in range(n_leaves):
            pc, n_out, rk = leaf_anchors[min(len(leaf_anchors) - 1, int(li * stride))]
            side_v, sign = _norm3(_cross3((0.0, 0.0, 1.0), n_out)), (1.0 if li % 2 == 0 else -1.0)
            fwd = _norm3((0.78 * n_out[0] + 0.35 * sign * side_v[0], 0.78 * n_out[1] + 0.35 * sign * side_v[1], 0.52 + 0.12 * rng.random()))
            lat = _norm3(_cross3(fwd, (0.0, 0.0, 1.0)))
            l_len, l_wid = base_r * rng.uniform(3.2, 5.0), base_r * rng.uniform(1.5, 2.6)
            base_p = (pc[0] + (rk + 0.002) * n_out[0], pc[1] + (rk + 0.002) * n_out[1], pc[2])
            mid_p = tuple(base_p[a] + 0.45 * l_len * fwd[a] for a in range(3))
            tip_p = tuple(base_p[a] + l_len * fwd[a] for a in range(3))
            left_p = tuple(mid_p[a] + l_wid * lat[a] for a in range(3))
            right_p = tuple(mid_p[a] - l_wid * lat[a] for a in range(3))
            v0 = len(verts)
            for pt in (base_p, left_p, tip_p, right_p):
                verts.append([round(pt[0], 6), round(pt[1], 6), round(pt[2], 6)])
            faces.append([v0, v0 + 1, v0 + 2]); faces.append([v0, v0 + 2, v0 + 3])
            actual_leaves += 1

    if obstacles:
        verts, faces = prune_foliage_outside_obstacles(verts, faces, obstacles, environ=environ)

    dists = [_box_signed_distance(v, bmin, bmax) for v in verts] if verts else [0.0]
    inward, min_clr = sum(1 for d in dists if d <= 0.0), (min(dists) if dists else 0.0)
    clean_name = str(name or "Vine").strip()[:64] or "Vine"
    vine_alias = _derive_alias(alias or clean_name, fallback="vine")
    ops = [{"kind": "mesh_from_data", "target": None, "parameters": {
        "name": clean_name, "alias": vine_alias, "verts": verts, "faces": faces, "uv": "SMART", "shade": "SMOOTH",
        "material": str(mat).strip()[:64] if isinstance(mat, str) and mat.strip() else f"{clean_name}_IvyMat",
        "base_color": [float(c) for c in (base_color or _DEFAULT_VINE_COLOR)],
    }}]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_silva_gpu", elapsed_ms, tool="generate_climbing_vine",
                            extra={"strands": n_strands, "leaves": actual_leaves, "verts": len(verts), "faces": len(faces), "inward_penetrations": inward},
                            environ=environ)
    return {
        "ok": True, "name": clean_name, "alias": vine_alias, "strands": n_strands, "wraps": n_wraps,
        "leaf_count": actual_leaves, "verts_count": len(verts), "faces_count": len(faces),
        "inward_penetrations": inward, "min_surface_clearance": round(min_clr, 6),
        "verts": verts, "faces": faces, "operations": ops, "elapsed_ms": elapsed_ms,
    }


def colonize_tree_skeleton(root_pos, target_height=5.0, crown_radius=2.2, obstacles=(), sun_dir=(0.3, 0.2, 0.9),
                           phototropism=0.35, seed=42, max_nodes=250, environ=None):
    """Grow a phototropic, obstacle-avoiding tree skeleton with Murray pipe radii via native C++17 or Python."""
    if not perf_flags.mars_silva_gpu(environ=environ):
        raise SilvaGpuDisabledError("MARS-09 Silva-GPU is disabled via ANGELO_MARS_SILVA_GPU=0")
    t0 = time.perf_counter()
    rp = (float(root_pos[0]), float(root_pos[1]), float(root_pos[2]))
    if any(not math.isfinite(c) for c in rp): raise SilvaGpuError("root_pos must be finite")
    h, cr = max(0.5, min(120.0, float(target_height))), max(0.2, min(60.0, float(crown_radius)))
    sun, photo, cap = _norm3((float(sun_dir[0]), float(sun_dir[1]), float(sun_dir[2]))), max(0.0, min(1.0, float(phototropism))), max(2, min(8192, int(max_nodes)))
    obs_list = _parse_obstacles(obstacles)
    obs_boxes = [[lo[0] - c, lo[1] - c, lo[2] - c, hi[0] + c, hi[1] + c, hi[2] + c] for lo, hi, c in obs_list]
    nodes, parents, radii, backend = None, None, None, "PYTHON_SILVA"
    try:
        from . import mars_silicon_bridge as _msb
        nat = _msb.silva_colonize_native(rp, h, cr, obstacles=obs_boxes or None, sun_dir=sun, phototropism=photo, seed=int(seed), max_nodes=cap)
        if nat is not None and nat["num_nodes"] >= 2:
            nodes = [[round(float(p[0]), 6), round(float(p[1]), 6), round(float(p[2]), 6)] for p in nat["nodes"]]
            parents = [int(i) for i in nat["parents"]]
            radii = [round(float(r), 6) for r in nat["radii"]]
            backend = "NATIVE_SILVA_CPP"
    except Exception: nodes = None
    if nodes is None:
        in_obs = lambda p, m=1e-3: any(b[0] - m <= p[0] <= b[3] + m and b[1] - m <= p[1] <= b[4] + m and b[2] - m <= p[2] <= b[5] + m for b in obs_boxes)
        step = max(0.05, min(0.75, (h / 24.0) * math.sqrt(250.0 / max(32, cap))))
        rng, pts, pars = random.Random(int(seed) * 2654435761 + 19), [rp], [-1]
        for _ in range(min(cap // 5 + 2, max(2, int(math.ceil(0.32 * h / step))))):
            if len(pts) >= cap or pts[-1][2] >= rp[2] + 0.28 * h: break
            nxt = (pts[-1][0] + 0.1 * photo * sun[0] * step, pts[-1][1] + 0.1 * photo * sun[1] * step, pts[-1][2] + step)
            if in_obs(nxt): break
            pars.append(len(pts) - 1); pts.append(nxt)
        atts, cz, rz = [], rp[2] + 0.64 * h, 0.38 * h
        for _ in range(min(cap * 16, 4800)):
            if len(atts) >= min(cap * 3, 900): break
            sx, sy, sz = rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0)
            if sx * sx + sy * sy + sz * sz > 1.0: continue
            pt = (rp[0] + sx * cr, rp[1] + sy * cr, cz + sz * rz)
            if pt[2] >= rp[2] + 0.18 * h and not in_obs(pt, step * 0.45): atts.append(pt)
        inf2, kill2 = max(cr * 2.2, step * 14.0) ** 2, (step * 1.55) ** 2
        for _ in range(cap):
            if len(pts) >= cap or not atts: break
            acc, alive = {}, []
            for a in atts:
                bi, bd2 = -1, inf2
                for ni, p in enumerate(pts):
                    d2 = (a[0] - p[0]) ** 2 + (a[1] - p[1]) ** 2 + (a[2] - p[2]) ** 2
                    if d2 < bd2: bd2, bi = d2, ni
                if bd2 < kill2: continue
                alive.append(a)
                if bi >= 0:
                    inv = 1.0 / max(math.sqrt(bd2), 1e-6); gx, gy, gz = acc.get(bi, (0.0, 0.0, 0.0))
                    acc[bi] = (gx + (a[0] - pts[bi][0]) * inv, gy + (a[1] - pts[bi][1]) * inv, gz + (a[2] - pts[bi][2]) * inv)
            atts, added = alive, 0
            for ni, g in acc.items():
                if len(pts) >= cap: break
                d = _norm3((g[0] + photo * 0.55 * sun[0], g[1] + photo * 0.55 * sun[1], g[2] + photo * 0.55 * sun[2]))
                np_ = (pts[ni][0] + d[0] * step, pts[ni][1] + d[1] * step, pts[ni][2] + d[2] * step)
                mid = (0.5 * (pts[ni][0] + np_[0]), 0.5 * (pts[ni][1] + np_[1]), 0.5 * (pts[ni][2] + np_[2]))
                if not in_obs(np_) and not in_obs(mid): pts.append(np_); pars.append(ni); added += 1
            if not added: break
        r_tip = max(0.006, min(0.035, h * 0.0045)); tip_p, r_pow = r_tip ** 2.3, [0.0] * len(pts)
        for i in range(len(pts) - 1, -1, -1):
            r_pow[i] = tip_p if r_pow[i] <= 0.0 else (r_pow[i] + 0.05 * tip_p)
            if pars[i] >= 0: r_pow[pars[i]] += r_pow[i]
        nodes = [[round(p[0], 6), round(p[1], 6), round(p[2], 6)] for p in pts]
        parents, radii = pars, [round(rp_ ** (1.0 / 2.3), 6) for rp_ in r_pow]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_silva_gpu", elapsed_ms, tool="colonize_tree_skeleton", extra={"nodes": len(nodes), "backend": backend}, environ=environ)
    return {"ok": True, "nodes": nodes, "parents": parents, "radii": radii, "node_count": len(nodes), "backend": backend, "elapsed_ms": elapsed_ms}
