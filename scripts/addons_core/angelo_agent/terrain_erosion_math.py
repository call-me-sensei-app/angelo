# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Heightfield sampling, FBM generation, semi-Lagrangian advection & NumPy hydraulic/thermal erosion."""

import math

import numpy as np


def _fbm_heightfield(n, seed):
    rng = np.random.default_rng(int(seed))
    yy, xx = np.meshgrid(np.linspace(0, 1, n, dtype=np.float32), np.linspace(0, 1, n, dtype=np.float32), indexing="ij")
    h = np.zeros((n, n), dtype=np.float32)
    amp = 0.55
    freq = 2.0
    for _ in range(5):
        phx, phy = float(rng.uniform(0, 6.28)), float(rng.uniform(0, 6.28))
        ang = float(rng.uniform(0, 3.14))
        u = xx * math.cos(ang) - yy * math.sin(ang)
        v = xx * math.sin(ang) + yy * math.cos(ang)
        h += amp * (0.5 + 0.5 * np.sin(u * freq * math.pi + phx) * np.cos(v * freq * math.pi + phy))
        amp *= 0.5
        freq *= 2.05
    dist_c = np.sqrt((xx - 0.5) ** 2 + (yy - 0.5) ** 2)
    h = h * np.clip(1.15 - dist_c * 0.9, 0.15, 1.0)
    return (h - h.min()) / max(1e-5, float(h.max() - h.min()))


def _advect_2d(field, vx, vy, dt, cell_m):
    """Semi-Lagrangian bilinear 2D advection (transports suspended sediment downstream without periodic wrap)."""
    n = field.shape[0]
    g = np.arange(n, dtype=np.float32)
    gy, gx = np.meshgrid(g, g, indexing="ij")
    inv_c = np.float32(dt / max(1e-3, cell_m))
    sx = np.clip(gx - inv_c * vx, 0.0, float(n - 1))
    sy = np.clip(gy - inv_c * vy, 0.0, float(n - 1))
    x0, y0 = np.minimum(sx.astype(np.int32), max(0, n - 2)), np.minimum(sy.astype(np.int32), max(0, n - 2))
    x1, y1 = np.minimum(x0 + 1, n - 1), np.minimum(y0 + 1, n - 1)
    tx, ty = sx - x0, sy - y0
    top = field[y0, x0] * (1.0 - tx) + field[y0, x1] * tx
    bot = field[y1, x0] * (1.0 - tx) + field[y1, x1] * tx
    return top * (1.0 - ty) + bot * ty


def _sample_mesh_heightfield(co_n3, n):
    """Sample a 2D (n, n) heightfield grid directly from local-space mesh vertex positions."""
    xs = co_n3[:, 0].astype(np.float32)
    ys = co_n3[:, 1].astype(np.float32)
    zs = co_n3[:, 2].astype(np.float32)
    xmin, xmax = float(xs.min()), float(xs.max())
    ymin, ymax = float(ys.min()), float(ys.max())
    dx = max(1e-5, xmax - xmin)
    dy = max(1e-5, ymax - ymin)
    u = np.clip((xs - xmin) / dx * float(n - 1), 0.0, float(n - 1))
    v = np.clip((ys - ymin) / dy * float(n - 1), 0.0, float(n - 1))

    x0 = np.minimum(np.floor(u).astype(np.int32), max(0, n - 2))
    y0 = np.minimum(np.floor(v).astype(np.int32), max(0, n - 2))
    x1 = np.minimum(x0 + 1, n - 1)
    y1 = np.minimum(y0 + 1, n - 1)
    fx = u - x0
    fy = v - y0

    h_acc = np.zeros((n, n), dtype=np.float64)
    w_acc = np.zeros((n, n), dtype=np.float64)
    for gy, gx, wt in (
        (y0, x0, (1.0 - fx) * (1.0 - fy)),
        (y0, x1, fx * (1.0 - fy)),
        (y1, x0, (1.0 - fx) * fy),
        (y1, x1, fx * fy),
    ):
        np.add.at(h_acc, (gy, gx), zs * wt)
        np.add.at(w_acc, (gy, gx), wt)

    valid = w_acc > 1e-6
    h_grid = np.zeros((n, n), dtype=np.float32)
    if np.any(valid):
        h_grid[valid] = (h_acc[valid] / w_acc[valid]).astype(np.float32)
    else:
        h_grid.fill(float(zs.mean()) if len(zs) else 0.0)
        return h_grid, xmin, xmax, ymin, ymax, u, v

    known = valid.copy()
    if not np.all(known):
        max_passes = max(4, n * 2)
        for _ in range(max_passes):
            if np.all(known):
                break
            nb_sum = np.zeros((n, n), dtype=np.float32)
            nb_cnt = np.zeros((n, n), dtype=np.float32)
            for s_src, s_dst in (
                ((slice(1, None), slice(None)), (slice(None, -1), slice(None))),
                ((slice(None, -1), slice(None)), (slice(1, None), slice(None))),
                ((slice(None), slice(1, None)), (slice(None), slice(None, -1))),
                ((slice(None), slice(None, -1)), (slice(None), slice(1, None))),
            ):
                m = known[s_src]
                nb_sum[s_dst] += np.where(m, h_grid[s_src], 0.0)
                nb_cnt[s_dst] += m.astype(np.float32)
            grow = (~known) & (nb_cnt > 0.0)
            if not np.any(grow):
                break
            h_grid[grow] = nb_sum[grow] / nb_cnt[grow]
            known |= grow
        if not np.all(known):
            h_grid[~known] = float(zs.mean())
    return h_grid, xmin, xmax, ymin, ymax, u, v


def _bilinear_sample_grid(grid, u, v):
    """Bilinearly sample an (n, n) float32 grid at continuous coordinates (u -> axis 1, v -> axis 0)."""
    n = grid.shape[0]
    u_c = np.clip(u, 0.0, float(n - 1))
    v_c = np.clip(v, 0.0, float(n - 1))
    x0 = np.minimum(np.floor(u_c).astype(np.int32), max(0, n - 2))
    y0 = np.minimum(np.floor(v_c).astype(np.int32), max(0, n - 2))
    x1 = np.minimum(x0 + 1, n - 1)
    y1 = np.minimum(y0 + 1, n - 1)
    fx = u_c - x0
    fy = v_c - y0
    top = grid[y0, x0] * (1.0 - fx) + grid[y0, x1] * fx
    bot = grid[y1, x0] * (1.0 - fx) + grid[y1, x1] * fx
    return (top * (1.0 - fy) + bot * fy).astype(np.float32)


def run_erosion_numpy(h, h_steps, t_steps, rain_rate, evap, talus_deg, cell_m):
    """Run non-periodic shallow-water hydraulic erosion + thermal scree relaxation in NumPy."""
    n = int(h.shape[0])
    water = np.zeros((n, n), dtype=np.float32)
    sediment = np.zeros((n, n), dtype=np.float32)
    flow_accum = np.zeros((n, n), dtype=np.float32)
    dep_accum = np.zeros((n, n), dtype=np.float32)

    dt = 0.2
    ks, kd, kc = 0.14, 0.12, 0.45
    pipe_k = np.float32(9.81 * dt / max(1e-3, cell_m))
    f_l = np.zeros((n, n), dtype=np.float32)
    f_r = np.zeros((n, n), dtype=np.float32)
    f_t = np.zeros((n, n), dtype=np.float32)
    f_b = np.zeros((n, n), dtype=np.float32)

    for _ in range(int(h_steps)):
        water += float(rain_rate)
        surf = h + water
        dh_l = np.zeros_like(surf)
        dh_r = np.zeros_like(surf)
        dh_t = np.zeros_like(surf)
        dh_b = np.zeros_like(surf)
        dh_l[:, 1:] = surf[:, 1:] - surf[:, :-1]
        dh_r[:, :-1] = surf[:, :-1] - surf[:, 1:]
        dh_t[1:, :] = surf[1:, :] - surf[:-1, :]
        dh_b[:-1, :] = surf[:-1, :] - surf[1:, :]

        f_l = np.maximum(0.0, f_l + pipe_k * dh_l)
        f_r = np.maximum(0.0, f_r + pipe_k * dh_r)
        f_t = np.maximum(0.0, f_t + pipe_k * dh_t)
        f_b = np.maximum(0.0, f_b + pipe_k * dh_b)
        out_sum = f_l + f_r + f_t + f_b
        scale = np.where(out_sum > 1e-6, np.minimum(1.0, water / (out_sum * dt + 1e-6)), 0.0)
        f_l *= scale
        f_r *= scale
        f_t *= scale
        f_b *= scale

        in_l = np.zeros_like(water)
        in_r = np.zeros_like(water)
        in_t = np.zeros_like(water)
        in_b = np.zeros_like(water)
        in_l[:, 1:] = f_r[:, :-1]
        in_r[:, :-1] = f_l[:, 1:]
        in_t[1:, :] = f_b[:-1, :]
        in_b[:-1, :] = f_t[1:, :]
        inflow = in_l + in_r + in_t + in_b
        water = np.maximum(0.0, water + dt * (inflow - (f_l + f_r + f_t + f_b)))

        vx = 0.5 * (in_l - f_l + f_r - in_r)
        vy = 0.5 * (in_t - f_t + f_b - in_b)
        speed = np.sqrt(vx * vx + vy * vy)
        flow_accum += speed

        gy, gx = np.gradient(h, max(1e-3, cell_m))
        slope = np.clip(np.sqrt(gx * gx + gy * gy), 0.04, 4.0)
        cap = kc * slope * speed
        erode = np.where(cap > sediment, ks * (cap - sediment), 0.0)
        deposit = np.where(cap <= sediment, kd * (sediment - cap), 0.0)
        erode = np.minimum(erode, h * 0.25)
        h = h - erode + deposit
        sediment = _advect_2d(np.maximum(0.0, sediment + erode - deposit), vx, vy, dt, cell_m)
        dep_accum += deposit
        water *= max(0.05, 1.0 - float(evap))

    talus_dz = math.tan(math.radians(float(talus_deg))) * max(1e-3, cell_m)
    for _ in range(int(t_steps)):
        delta = np.zeros_like(h)
        for s_src, s_dst in (
            ((slice(1, None), slice(None)), (slice(None, -1), slice(None))),
            ((slice(None, -1), slice(None)), (slice(1, None), slice(None))),
            ((slice(None), slice(1, None)), (slice(None), slice(None, -1))),
            ((slice(None), slice(None, -1)), (slice(None), slice(1, None))),
        ):
            ex = np.maximum(0.0, (h[s_src] - h[s_dst]) - talus_dz) * 0.12
            delta[s_src] -= ex
            delta[s_dst] += ex
        h += delta

    gy, gx = np.gradient(h, max(1e-3, cell_m))
    cliff = np.clip(np.sqrt(gx * gx + gy * gy) / max(0.2, math.tan(math.radians(float(talus_deg)))), 0.0, 1.0)
    flow_m = np.clip(flow_accum / max(1e-5, float(np.percentile(flow_accum, 98))), 0.0, 1.0)
    sed_m = np.clip(dep_accum / max(1e-5, float(np.percentile(dep_accum, 98))), 0.0, 1.0)
    return h, flow_m, cliff, sed_m
