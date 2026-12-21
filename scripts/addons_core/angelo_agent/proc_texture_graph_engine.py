# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Composable Multi-Node Procedural Texture Graph Evaluator (Noise/Voronoi/Warp/SlopeBlur/Levels/Blend/AO/Normal)."""

import math

import numpy as np

from .gpu_sim_native_bridge import proc_texture_numpy, run_proc_texture_native
from .gpu_sim_v31_bridge import run_proc_dag_op_native


def _bilinear_wrap(img_hw, xs, ys):
    h, w = img_hw.shape[:2]
    fx = np.mod(xs, float(w))
    fy = np.mod(ys, float(h))
    x0 = np.floor(fx).astype(np.int32) % w
    y0 = np.floor(fy).astype(np.int32) % h
    x1 = (x0 + 1) % w
    y1 = (y0 + 1) % h
    tx = (fx - np.floor(fx)).astype(np.float32)
    ty = (fy - np.floor(fy)).astype(np.float32)
    if img_hw.ndim == 3:
        tx, ty = tx[..., None], ty[..., None]
    top = img_hw[y0, x0] * (1.0 - tx) + img_hw[y0, x1] * tx
    bot = img_hw[y1, x0] * (1.0 - tx) + img_hw[y1, x1] * tx
    return top * (1.0 - ty) + bot * ty


def _torus_noise(res, scale, seed, octaves=4):
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32),
                         np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32), indexing="ij")
    rng = np.random.default_rng(int(seed))
    out = np.zeros((res, res), dtype=np.float32)
    amp, freq = 0.55, max(1.0, float(scale))
    for _ in range(max(1, min(6, int(octaves)))):
        p1, p2 = float(rng.uniform(0, 6.283)), float(rng.uniform(0, 6.283))
        tx = np.cos(2.0 * math.pi * xx * freq + p1) + np.sin(2.0 * math.pi * yy * freq + p2)
        ty = np.sin(2.0 * math.pi * xx * freq - p2) + np.cos(2.0 * math.pi * yy * freq + p1)
        out += amp * (0.5 + 0.25 * tx * ty)
        amp *= 0.5
        freq = round(freq * 2.0)
    mn, mx = float(out.min()), float(out.max())
    return np.clip((out - mn) / max(1e-5, mx - mn), 0.0, 1.0)


def _torus_voronoi(res, scale, seed):
    n_cells = max(2, min(64, int(round(scale))))
    rng = np.random.default_rng(int(seed))
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32),
                         np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32), indexing="ij")
    # Tileable wrapped distance via periodic grid cells
    gx, gy = xx * n_cells, yy * n_cells
    fx, fy = np.floor(gx).astype(np.int32), np.floor(gy).astype(np.int32)
    jit = rng.uniform(0.12, 0.88, size=(n_cells, n_cells, 2)).astype(np.float32)
    min_d = np.full((res, res), 4.0, dtype=np.float32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            cx_i = (fx + dx) % n_cells
            cy_i = (fy + dy) % n_cells
            px = fx + dx + jit[cy_i, cx_i, 0]
            py = fy + dy + jit[cy_i, cx_i, 1]
            d = np.sqrt((gx - px) ** 2 + (gy - py) ** 2)
            min_d = np.minimum(min_d, d)
    return np.clip(min_d, 0.0, 1.0)


def height_to_normal(h_hw, strength=3.0, backend="AUTO"):
    nat = run_proc_dag_op_native("HEIGHT_TO_NORMAL", int(h_hw.shape[0]), in_a=h_hw, param0=float(strength), backend=backend)
    if nat is not None:
        return nat[0]
    gx = (np.roll(h_hw, -1, axis=1) - np.roll(h_hw, 1, axis=1)) * float(strength)
    gy = (np.roll(h_hw, -1, axis=0) - np.roll(h_hw, 1, axis=0)) * float(strength)
    nx, ny, nz = -gx, -gy, np.ones_like(gx)
    inv_l = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    return np.stack([0.5 * (nx * inv_l) + 0.5, 0.5 * (ny * inv_l) + 0.5, 0.5 * (nz * inv_l) + 0.5], axis=-1).astype(np.float32)


def height_to_ao(h_hw, radius_px=6, strength=1.2, backend="AUTO"):
    """8-direction periodic horizon-based ambient occlusion from seamless heightfield (GPU/C++ first)."""
    nat = run_proc_dag_op_native(
        "HEIGHT_TO_AO", int(h_hw.shape[0]), in_a=h_hw,
        param0=float(strength), param1=float(radius_px), backend=backend,
    )
    if nat is not None:
        return nat[0]
    occ = np.zeros_like(h_hw, dtype=np.float32)
    dirs = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1))
    steps = max(2, min(8, int(radius_px)))
    for dx, dy in dirs:
        max_slope = np.zeros_like(h_hw, dtype=np.float32)
        for s in range(1, steps + 1):
            hs = np.roll(np.roll(h_hw, -dy * s, axis=0), -dx * s, axis=1)
            dist = math.hypot(dx * s, dy * s)
            slope = np.maximum(0.0, (hs - h_hw) / (dist * 0.04))
            max_slope = np.maximum(max_slope, slope)
        occ += np.arctan(max_slope) / (0.5 * math.pi)
    return np.clip(1.0 - (occ / 8.0) * float(strength), 0.0, 1.0)


def evaluate_proc_texture_graph(nodes_spec, res=256, default_pattern="BRICK_MORTAR", scale=6.0, detail=0.6, seed=17):
    """Evaluate a composable DAG of procedural texture nodes, returning (albedo, height, roughness, normal, ao, backend)."""
    if not nodes_spec:
        native = run_proc_texture_native(default_pattern, res, scale, detail, seed)
        if native is not None:
            alb, h, rgh, nrm, backend = native
        else:
            alb, h, rgh, nrm = proc_texture_numpy(default_pattern, res, scale, detail, seed)
            backend = "NUMPY"
        return alb, h, rgh, nrm, height_to_ao(h), backend

    buffers = {}
    albedo_out = None
    rough_out = None
    backend = "GPU_GRAPH"
    native_used = False
    last_id = None
    grid_cache = [None]

    def _grid():
        if grid_cache[0] is None:
            grid_cache[0] = np.meshgrid(np.arange(res, dtype=np.float32), np.arange(res, dtype=np.float32), indexing="ij")
        return grid_cache[0]

    # Track last consumer index for every node ID so dead intermediate 4K/8K buffers are freed immediately.
    node_ids = [str(nd.get("id") or f"n{i}") for i, nd in enumerate(nodes_spec)]
    last_use = {nid: i for i, nid in enumerate(node_ids)}
    for i, nd in enumerate(nodes_spec):
        for ref_k in ("input_a", "input_b"):
            ref = nd.get(ref_k)
            if ref and ref in last_use:
                last_use[ref] = max(last_use[ref], i)
        if not nd.get("input_a") and i > 0:
            prev_id = node_ids[i - 1]
            last_use[prev_id] = max(last_use[prev_id], i)
    if node_ids:
        last_use[node_ids[-1]] = len(node_ids)

    def _get(nid, fallback=0.5):
        if nid and nid in buffers:
            return buffers[nid]
        if last_id and last_id in buffers:
            return buffers[last_id]
        return np.full((res, res), float(fallback), dtype=np.float32)

    for idx, nd in enumerate(nodes_spec):
        nid = node_ids[idx]
        op = str(nd.get("op") or "NOISE").upper()
        n_scale = float(nd.get("scale", scale))
        n_seed = int(nd.get("seed", seed + idx * 7))

        if op in {"BRICK_MORTAR", "PERLIN_ROCK", "HEX_SCALES", "FABRIC_WEAVE", "WOOD_GRAIN", "COBBLESTONE"}:
            nat = run_proc_texture_native(op, res, n_scale, float(nd.get("detail", detail)), n_seed)
            if nat is not None:
                alb, h, rgh, _nrm, b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                alb, h, rgh, _nrm = proc_texture_numpy(op, res, n_scale, float(nd.get("detail", detail)), n_seed)
            buffers[nid] = h
            albedo_out = alb
            rough_out = rgh
        elif op == "NOISE":
            nat = run_proc_dag_op_native("NOISE", res, scale=n_scale, seed=n_seed, octaves=int(nd.get("octaves", 4)))
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                buffers[nid] = _torus_noise(res, n_scale, n_seed, octaves=int(nd.get("octaves", 4)))
        elif op == "VORONOI":
            nat = run_proc_dag_op_native("VORONOI", res, scale=n_scale, seed=n_seed)
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                buffers[nid] = _torus_voronoi(res, n_scale, n_seed)
        elif op == "GRADIENT":
            yy, xx = _grid()
            ang = math.radians(float(nd.get("angle_deg", 0.0)))
            buffers[nid] = np.mod((xx / res) * math.cos(ang) + (yy / res) * math.sin(ang), 1.0).astype(np.float32)
        elif op == "WARP":
            src = _get(nd.get("input_a"))
            drv = _get(nd.get("input_b"))
            nat = run_proc_dag_op_native("WARP", res, in_a=src, in_b=drv, param0=float(nd.get("strength", 0.12)) * 10.0)
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                yy, xx = _grid()
                amt = float(nd.get("strength", 0.12)) * res
                gx = np.roll(drv, -1, axis=1) - np.roll(drv, 1, axis=1)
                gy = np.roll(drv, -1, axis=0) - np.roll(drv, 1, axis=0)
                buffers[nid] = _bilinear_wrap(src, xx + gx * amt, yy + gy * amt)
        elif op == "SLOPE_BLUR":
            src = _get(nd.get("input_a"))
            drv = _get(nd.get("input_b"))
            samples = max(2, min(12, int(nd.get("samples", 5))))
            nat = run_proc_dag_op_native("SLOPE_BLUR", res, in_a=src, in_b=drv, param0=float(nd.get("strength", 0.04)) * 25.0, param2=float(samples))
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                yy, xx = _grid()
                amt = float(nd.get("strength", 0.04)) * res / samples
                gx = np.roll(drv, -1, axis=1) - np.roll(drv, 1, axis=1)
                gy = np.roll(drv, -1, axis=0) - np.roll(drv, 1, axis=0)
                acc = src.copy()
                cx, cy = xx.copy(), yy.copy()
                for _ in range(samples):
                    cx += gx * amt
                    cy += gy * amt
                    acc = np.minimum(acc, _bilinear_wrap(src, cx, cy))
                buffers[nid] = acc
        elif op == "LEVELS":
            src = _get(nd.get("input_a"))
            lo = float(nd.get("in_low", 0.0))
            hi = max(lo + 1e-4, float(nd.get("in_high", 1.0)))
            gam = max(0.05, float(nd.get("gamma", 1.0)))
            nat = run_proc_dag_op_native("LEVELS", res, in_a=src, param0=lo, param1=hi, param2=gam, param3=0.0, param4=1.0)
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                buffers[nid] = np.power(np.clip((src - lo) / (hi - lo), 0.0, 1.0), 1.0 / gam)
        elif op == "HISTOGRAM_SCAN":
            src = _get(nd.get("input_a"))
            pos = float(nd.get("position", 0.5))
            cont = float(nd.get("contrast", 0.75))
            nat = run_proc_dag_op_native("HISTOGRAM_SCAN", res, in_a=src, param0=1.0 - pos, param1=cont)
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                c_inv = max(0.01, 1.0 - cont)
                buffers[nid] = np.clip((src - (1.0 - pos) + c_inv * 0.5) / c_inv, 0.0, 1.0)
        elif op == "INVERT":
            buffers[nid] = 1.0 - _get(nd.get("input_a"))
        elif op == "BLEND":
            a = _get(nd.get("input_a"))
            b = _get(nd.get("input_b"))
            fac = float(nd.get("strength", 0.5))
            bm = str(nd.get("blend_mode") or "MIX").upper()
            bm_id = {"MIX": 0, "ADD": 1, "MULTIPLY": 2, "SCREEN": 3, "MAX": 4, "MIN": 5, "OVERLAY": 6}.get(bm, 0)
            nat = run_proc_dag_op_native("BLEND", res, in_a=a, in_b=b, blend_mode=bm_id, param2=fac)
            if nat is not None:
                buffers[nid], b_tag = nat
                backend = f"{b_tag}_GRAPH"
                native_used = True
            else:
                if bm == "MULTIPLY":
                    res_b = a * b
                elif bm == "ADD":
                    res_b = np.clip(a + b, 0.0, 1.0)
                elif bm == "SCREEN":
                    res_b = 1.0 - (1.0 - a) * (1.0 - b)
                elif bm == "MAX":
                    res_b = np.maximum(a, b)
                elif bm == "MIN":
                    res_b = np.minimum(a, b)
                else:
                    res_b = b
                buffers[nid] = np.clip(a * (1.0 - fac) + res_b * fac, 0.0, 1.0)
        else:
            buffers[nid] = _get(nd.get("input_a"))
        last_id = nid
        for dead_k in [k for k in list(buffers) if k != last_id and last_use.get(k, -1) <= idx]:
            del buffers[dead_k]

    h_final = buffers[last_id] if last_id else np.full((res, res), 0.5, dtype=np.float32)
    nrm_final = height_to_normal(h_final, strength=3.0)
    ao_final = height_to_ao(h_final)
    if albedo_out is None:
        c_lo = np.array([0.18, 0.17, 0.16], dtype=np.float32)
        c_hi = np.array([0.82, 0.79, 0.74], dtype=np.float32)
        albedo_out = np.clip(c_lo * (1.0 - h_final[..., None]) + c_hi * h_final[..., None], 0.0, 1.0) * (0.45 + 0.55 * ao_final[..., None])
    if rough_out is None:
        rough_out = np.clip(0.85 - 0.55 * h_final, 0.08, 0.96)
    if not native_used:
        backend = "NUMPY_GRAPH"
    return albedo_out.astype(np.float32), h_final.astype(np.float32), rough_out.astype(np.float32), nrm_final, ao_final, backend
