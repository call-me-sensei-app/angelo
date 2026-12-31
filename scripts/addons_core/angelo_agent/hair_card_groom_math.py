# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Composable Hair-Card GuideSet & LockSet Orchestrator (zero bpy)."""

import hashlib
import math

import numpy as np

from .hair_card_flow_math import (
    gen_fall_or_part_guides,
    gen_gather_guides,
    gen_radial_guides,
    gen_tail_guides,
    slide_collision_proxies,
)
from .hair_card_scalp_math import sample_scalp_roots
from .mesh_to_hair_strands import _resample_polyline, _smooth_strands_interior


def _layer_seed(base_seed, layer_id):
    h = hashlib.sha1(f"{int(base_seed)}:{layer_id}".encode("utf-8")).digest()
    return int.from_bytes(h[:4], "little") & 0x7FFFFFFF


def _apply_clump_wave_curl(strands, shape, chart, rng, macros):
    """Apply hierarchical LockSet clumping, clump-correlated S-waves, helical curls & flyaway frizz."""
    n_s, n_p, _ = strands.shape
    if n_s == 0 or n_p < 3:
        return strands, np.zeros(n_s, dtype=np.int32)
    out = strands.copy()
    hu = chart["hu"]
    t_arr = np.linspace(0.0, 1.0, n_p)

    c_cnt = max(1, min(n_s, int(shape.get("clump_count", max(4, n_s // 8)))))
    rep_idx = np.linspace(0, n_s - 1, c_cnt, dtype=np.int32)
    reps = out[rep_idx, 0, :]
    d2 = np.sum((out[:, 0, :][:, None, :] - reps[None, :, :]) ** 2, axis=2)
    clump_ids = np.argmin(d2, axis=1).astype(np.int32)

    c_str = float(np.clip(float(shape.get("clump_strength", 0.50)) * float(macros.get("clump", 1.0)), 0.0, 0.92))
    if c_str > 1e-3 and c_cnt < n_s:
        guide_pts = out[rep_idx].copy()
        for i in range(n_s):
            ci = int(clump_ids[i])
            if i == int(rep_idx[ci]):
                continue
            g = guide_pts[ci]
            root_off = out[i, 0] - g[0]
            w_p = c_str * (t_arr ** 1.45)
            tgt = g + root_off[None, :] * (1.0 - 0.65 * w_p)[:, None]
            out[i] = out[i] * (1.0 - w_p)[:, None] + tgt * w_p[:, None]

    w_amp = float(shape.get("wave_amp", 0.0)) * float(macros.get("wave", 1.0)) * hu
    w_freq = float(shape.get("wave_freq", 2.0))
    w_coh = float(np.clip(shape.get("wave_coherence", 0.78), 0.0, 1.0))
    curl_a = float(shape.get("curl_amp", 0.0)) * float(macros.get("wave", 1.0)) * hu
    curl_t = float(shape.get("curl_turns", 0.0))
    frizz = float(shape.get("frizz", 0.0)) * float(macros.get("frizz", 1.0)) * hu

    clump_phases = rng.uniform(0.0, 2.0 * math.pi, size=c_cnt)
    clump_signs = rng.choice([-1.0, 1.0], size=c_cnt)

    if w_amp > 1e-6 or curl_a > 1e-6 or frizz > 1e-6:
        for i in range(n_s):
            ci = int(clump_ids[i])
            chord = out[i, -1] - out[i, 0]
            cn = float(np.linalg.norm(chord))
            tang = chord / cn if cn > 1e-7 else -chart["up"]
            ref = chart["forward"] if abs(float(np.dot(tang, chart["forward"]))) < 0.85 else chart["right"]
            b1 = np.cross(tang, ref)
            b1 /= max(float(np.linalg.norm(b1)), 1e-8)
            b2 = np.cross(tang, b1)

            ph = float(clump_phases[ci]) + float(rng.uniform(-math.pi, math.pi)) * (1.0 - w_coh)
            if w_amp > 1e-6:
                ang = ph + t_arr * w_freq * 2.0 * math.pi
                env = w_amp * (t_arr ** 1.25)
                out[i, 1:] += b1[None, :] * (np.sin(ang[1:]) * env[1:])[:, None]
                out[i, 1:] += b2[None, :] * (0.42 * np.cos(ang[1:]) * env[1:])[:, None]
            if curl_a > 1e-6 and curl_t > 1e-4:
                sgn = float(clump_signs[ci])
                ang_c = ph + sgn * t_arr * curl_t * 2.0 * math.pi
                safe_r = min(curl_a, max(0.004 * hu, cn * 0.24))
                env_c = safe_r * (t_arr ** 0.72) * (1.0 - 0.18 * (t_arr ** 2.0))
                out[i, 1:] += (
                    b1[None, :] * (np.cos(ang_c[1:]) * env_c[1:])[:, None]
                    + b2[None, :] * (np.sin(ang_c[1:]) * env_c[1:])[:, None]
                )
            if frizz > 1e-6:
                f_noise = rng.normal(0.0, 1.0, size=(n_p - 1, 3)) * (frizz * (t_arr[1:] ** 1.15))[:, None]
                out[i, 1:] += f_noise
        if curl_a > 1e-6 and curl_t > 0.5:
            for i in range(n_s):
                out[i] = _resample_polyline(out[i], n_p)
        else:
            out = _smooth_strands_interior(out, weight=0.22, passes=1)
    return out, clump_ids


def solve_hair_card_layers(chart, recipe, *, external_guides=None, preview_scale=1.0):
    """Execute the full declarative layer stack into a list of solved ``GuideSet`` layer dicts."""
    seed = int(recipe.get("seed", 19))
    asym = float(recipe.get("asymmetry", 0.28))
    macros = dict(recipe.get("macros") or {})
    anchors = dict(recipe.get("anchors") or {})
    hl_soft = float(macros.get("hairline_softness", 1.0))
    pscale = float(np.clip(preview_scale, 0.15, 1.0))
    solved = []

    for lay in recipe.get("layers") or ():
        if not lay.get("visible", True):
            continue
        lid = lay["id"]
        l_seed = _layer_seed(seed, lid)
        rng = np.random.default_rng(l_seed)
        flow = dict(lay.get("flow") or {"type": "fall"})
        shape = dict(lay.get("shape") or {})
        cards = dict(lay.get("cards") or {})
        reg = dict(lay.get("region") or {})
        ftype = flow.get("type", "fall")

        if ftype == "cap":
            solved.append({
                "id": lid, "layer": lay, "kind": "cap", "shell": int(lay.get("shell", 0)),
                "color_hex": lay.get("color_hex", "#72C8F0"),
                "strands": np.zeros((0, 0, 3), dtype=np.float64),
                "clump_ids": np.zeros(0, dtype=np.int32),
                "widths_hu": np.zeros(0, dtype=np.float64),
                "collision_pushes": 0,
            })
            continue

        n_pts = max(3, int(cards.get("segments", 10)) + 1)
        base_cnt = int(cards.get("count", 80))
        dens = float(cards.get("density", 1.0))
        if lay.get("tier") == "hairline":
            dens *= hl_soft
        eff_cnt = max(4, int(round(base_cnt * dens * pscale)))

        tie_info = None
        raw_g = [np.asarray(g, dtype=np.float64) for g in external_guides if len(g) >= 2] if (ftype == "guides" and external_guides is not None and len(external_guides) > 0) else []
        if ftype == "guides" and raw_g:
            pick_n = min(len(raw_g), max(4, eff_cnt))
            pick_idx = np.linspace(0, len(raw_g) - 1, pick_n, dtype=np.int32)
            strands = np.stack([_resample_polyline(raw_g[j], n_pts) for j in pick_idx], axis=0)
            clump_ids = np.arange(len(strands), dtype=np.int32) % max(4, int(shape.get("clump_count", 16)))
            pushes = 0
        elif ftype == "tail":
            strands, tie_info = gen_tail_guides(chart, eff_cnt, flow, shape, anchors, n_pts, rng, macros)
            strands, clump_ids = _apply_clump_wave_curl(strands, shape, chart, rng, macros)
            strands, pushes = slide_collision_proxies(strands, chart, margin_hu=0.006, tuck_ears=False, passes=2)
        else:
            root_info = sample_scalp_roots(
                chart, reg, eff_cnt, l_seed, rows=int(cards.get("rows", 0)), asymmetry=asym,
            )
            if ftype == "gather":
                strands = gen_gather_guides(chart, root_info, flow, shape, anchors, n_pts, rng, macros)
            elif ftype == "radial":
                strands = gen_radial_guides(chart, root_info, flow, shape, n_pts, rng, macros)
            else:
                strands = gen_fall_or_part_guides(chart, root_info, flow, shape, n_pts, rng, macros)
            strands, clump_ids = _apply_clump_wave_curl(strands, shape, chart, rng, macros)
            strands, pushes = slide_collision_proxies(
                strands, chart, margin_hu=0.004, tuck_ears=bool(flow.get("tuck_ears", False)), passes=3,
            )

        # 60/30/10 Big / Medium / Small clump width hierarchy.
        n_s = len(strands)
        base_w = float(cards.get("width_hu", 0.075))
        tier_rolls = rng.random(n_s)
        w_mult = np.where(
            tier_rolls < 0.60, rng.uniform(0.95, 1.24, size=n_s),
            np.where(tier_rolls < 0.90, rng.uniform(0.72, 0.96, size=n_s), rng.uniform(0.48, 0.72, size=n_s)),
        )
        widths_hu = np.clip(base_w * w_mult, 0.008, 0.45)

        solved.append({
            "id": lid,
            "layer": lay,
            "kind": "cards",
            "shell": int(lay.get("shell", 1)),
            "color_hex": lay.get("color_hex", "#F7D982"),
            "strands": strands,
            "clump_ids": clump_ids,
            "widths_hu": widths_hu,
            "tie_info": tie_info,
            "collision_pushes": int(pushes),
        })
    return solved
