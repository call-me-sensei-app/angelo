# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-10 (DIFF-LOOKDEV): Closed-loop lighting mood sweep, Principled BRDF fit, & analytic framing.

Gated behind ``perf_flags.mars_diff_lookdev()`` (``ANGELO_MARS_DIFF_LOOKDEV``).
Zero top-level ``bpy`` import; 100% deterministic and cross-platform across macOS,
Windows, and Linux. Works identically with live Cycles persistent callbacks and
standalone vectorized NumPy/analytic renderers.
"""

import math, os, time  # noqa: E401

try: import numpy as np
except ImportError: np = None  # pragma: no cover - NO_NUMPY_OK host import

from . import mars_aether_preview, perf_flags

_LIGHT_KEYS = ("sun_elevation_deg", "sun_rotation_deg", "exposure", "rim_energy")
_LIGHT_LO = np.asarray([3.0, -180.0, -3.0, 0.0], dtype=np.float64) if np is not None else None
_LIGHT_HI = np.asarray([82.0, 180.0, 3.0, 8.0], dtype=np.float64) if np is not None else None
_LIGHT_SPAN = (_LIGHT_HI - _LIGHT_LO) if np is not None else None
_DEFAULT_LIGHT = {"sun_elevation_deg": 35.0, "sun_rotation_deg": 30.0, "exposure": 0.0, "rim_energy": 1.0}

_MOOD_ROWS = {
    # (mean_luma, contrast_ratio, key_fill_balance, warmth_bias, max_clip, max_crush, weights, anchor)
    "GOLDEN_HOUR": (0.48, 5.5, 3.6, 1.45, 4.0, 12.0, (3.0, 1.3, 1.0, 2.4, 2.0, 1.5), (12.0, 42.0, 0.15, 0.85)),
    "STUDIO":      (0.52, 3.8, 2.2, 1.02, 3.0,  6.0, (3.2, 1.6, 1.4, 1.8, 2.2, 1.8), (46.0, 32.0, 0.05, 2.20)),
    "DRAMATIC":    (0.30, 9.5, 6.2, 0.98, 4.0, 32.0, (3.0, 1.8, 1.6, 1.2, 2.0, 1.4), (24.0, 78.0, -0.55, 0.25)),
    "OVERCAST":    (0.50, 2.4, 1.6, 0.94, 2.0,  4.0, (3.0, 1.8, 1.6, 1.6, 2.2, 1.8), (64.0, 15.0, 0.10, 3.60)),
    "MOONLIT":     (0.22, 6.5, 4.5, 0.72, 2.0, 42.0, (3.0, 1.5, 1.3, 2.6, 2.2, 1.2), (28.0, -55.0, -1.25, 0.60)),
}
MOOD_TARGETS = {
    k: {"mean_luma": r[0], "contrast_ratio": r[1], "key_fill_balance": r[2], "warmth_bias": r[3],
        "max_clipped_white_pct": r[4], "max_crushed_black_pct": r[5], "weights": r[6], "anchor": r[7]}
    for k, r in _MOOD_ROWS.items()
}

DEFAULT_PRINCIPLED_PARAMS = {
    "Base Color": [0.5, 0.5, 0.5, 1.0], "Roughness": 0.45, "Metallic": 0.0,
    "IOR": 1.45, "Specular IOR Level": 0.5, "Coat Weight": 0.0, "Noise Scale": 12.0,
}
_HINT_PRIORS = (
    (("gold", "brass", "copper", "bronze", "chrome", "silver", "steel", "iron", "aluminum", "titanium", "brushed_metal", "metal"), (0.95, 0.22, 1.50, 0.50, 0.0)),
    (("car_paint", "lacquer", "enamel", "clearcoat", "piano"), (0.15, 0.25, 1.50, 0.55, 0.85)),
    (("glass", "crystal", "water", "ice"), (0.0, 0.06, 1.52, 0.50, 0.10)),
    (("ceramic", "porcelain", "gloss", "plastic", "acrylic", "pvc"), (0.0, 0.18, 1.49, 0.50, 0.0)),
    (("wood", "oak", "walnut", "bark", "leather"), (0.0, 0.58, 1.45, 0.40, 0.0)),
    (("rubber", "matte", "clay", "plaster", "chalk", "concrete", "stone", "brick", "terracotta", "fabric", "cloth", "velvet"), (0.0, 0.82, 1.45, 0.35, 0.0)),
)


def _require_np():
    if np is None: raise RuntimeError("NumPy is required for DIFF-LOOKDEV numeric solvers")
def _clamp(v, lo, hi): return lo if v < lo else (hi if v > hi else v)
def _norm_vec(v): return np.clip((v - _LIGHT_LO) / _LIGHT_SPAN, 0.0, 1.0)
def _denorm_vec(u): return _LIGHT_LO + np.clip(u, 0.0, 1.0) * _LIGHT_SPAN


def _vec_to_light_params(vec):
    v = np.clip(vec, _LIGHT_LO, _LIGHT_HI)
    return {k: round(float(v[i]), 4) for i, k in enumerate(_LIGHT_KEYS)}


def _telemetry_residual_vec(tel, mood_norm):
    t = MOOD_TARGETS[mood_norm]
    return np.asarray([
        (float(tel.get("mean_luma", 0.0)) - t["mean_luma"]) / 0.25,
        math.log((max(0.5, float(tel.get("contrast_ratio", 1.0))) + 0.1) / (t["contrast_ratio"] + 0.1)) / 0.65,
        math.log((max(0.5, float(tel.get("key_fill_balance", 1.0))) + 0.1) / (t["key_fill_balance"] + 0.1)) / 0.65,
        math.log((max(0.1, float(tel.get("warmth_bias", 1.0))) + 0.05) / (t["warmth_bias"] + 0.05)) / 0.35,
    ], dtype=np.float64)


def mood_loss(telemetry, mood="GOLDEN_HOUR"):
    """Compute perceptual loss of frame telemetry against target lighting mood."""
    mood_norm = str(mood or "GOLDEN_HOUR").strip().upper()
    if mood_norm not in MOOD_TARGETS:
        raise ValueError(f"Unsupported mood {mood!r}; expected one of {sorted(MOOD_TARGETS)}")
    t = MOOD_TARGETS[mood_norm]
    wl, wc, wk, ww, wclip, wcrush = t["weights"]
    res = _telemetry_residual_vec(telemetry, mood_norm)
    e_clip = (max(0.0, max(0.0, float(telemetry.get("clipped_white_pct", 0.0))) - t["max_clipped_white_pct"]) / 10.0) ** 2
    e_crush = (max(0.0, max(0.0, float(telemetry.get("crushed_black_pct", 0.0))) - t["max_crushed_black_pct"]) / 15.0) ** 2
    blank = 5.0 if "BLANK" in (telemetry.get("warnings") or ()) else 0.0
    return float(wl * res[0] ** 2 + wc * res[1] ** 2 + wk * res[2] ** 2 + ww * res[3] ** 2 + wclip * e_clip + wcrush * e_crush + blank)


def _latin_bracket_vectors(mood_norm, init_vec, total_coarse):
    if total_coarse <= 1: return [init_vec]
    anchor = np.asarray(MOOD_TARGETS[mood_norm]["anchor"], dtype=np.float64)
    offsets = ((0.0, 0.0, 0.0, 0.0), (-0.14, 0.22, -0.18, 0.18), (0.22, -0.24, 0.18, -0.14))
    vecs = [init_vec]
    for off in offsets[:total_coarse - 1]:
        cand = np.clip(anchor + np.asarray(off) * _LIGHT_SPAN, _LIGHT_LO, _LIGHT_HI)
        if np.linalg.norm(_norm_vec(cand) - _norm_vec(init_vec)) < 0.08:
            cand = np.clip(anchor + np.asarray((0.12, -0.18, -0.15, 0.12)) * _LIGHT_SPAN, _LIGHT_LO, _LIGHT_HI)
        vecs.append(cand)
    return vecs


def _gauss_newton_step(records, mood_norm, trust_radius=0.28):
    best, others = records[0], records[1:min(len(records), 6)]
    if len(others) < 3: return None
    u0, r0 = _norm_vec(best["vec"]), _telemetry_residual_vec(best["telemetry"], mood_norm)
    du = np.asarray([_norm_vec(r["vec"]) - u0 for r in others], dtype=np.float64)
    dr = np.asarray([_telemetry_residual_vec(r["telemetry"], mood_norm) - r0 for r in others], dtype=np.float64)
    jac = np.linalg.solve(du.T @ du + 1e-2 * np.eye(4), du.T @ dr).T
    w = np.diag(MOOD_TARGETS[mood_norm]["weights"][:4])
    try: step = np.linalg.solve(jac.T @ w @ jac + 0.18 * np.eye(4), -(jac.T @ w @ r0))
    except np.linalg.LinAlgError: return None
    norm = float(np.linalg.norm(step))
    if not math.isfinite(norm) or norm < 1e-4: return None
    return _denorm_vec(np.clip(u0 + (step * (trust_radius / norm) if norm > trust_radius else step), 0.0, 1.0))


def _photometric_nudge(best_vec, tel, mood_norm, scale=0.75):
    t = MOOD_TARGETS[mood_norm]
    u, v = _norm_vec(best_vec), best_vec.copy()
    ev_delta = _clamp(math.log2(t["mean_luma"] / max(0.02, float(tel.get("mean_luma", 0.2)))) * 1.15 * scale, -1.6, 1.6)
    if float(tel.get("clipped_white_pct", 0.0)) > t["max_clipped_white_pct"] * 2.0:
        ev_delta = min(ev_delta, -0.35 * scale)
    v[2] = _clamp(v[2] + ev_delta, float(_LIGHT_LO[2]), float(_LIGHT_HI[2]))
    con_ratio = math.log((max(0.5, float(tel.get("contrast_ratio", 1.0))) + 0.1) / (t["contrast_ratio"] + 0.1))
    v[3] = _clamp(v[3] + _clamp(con_ratio * 1.4 * scale, -1.8, 1.8), float(_LIGHT_LO[3]), float(_LIGHT_HI[3]))
    if np.linalg.norm(_norm_vec(v) - u) < 0.015:
        v[0] = _clamp(v[0] + (t["anchor"][0] - v[0]) * 0.35 * scale, float(_LIGHT_LO[0]), float(_LIGHT_HI[0]))
    return v


def optimize_lighting_mood(render_eval_fn, *, mood="GOLDEN_HOUR", initial_params=None, budget_evals=8, environ=None):
    """Optimize ``(sun_elevation_deg, sun_rotation_deg, exposure, rim_energy)`` in ``<= budget_evals`` evals."""
    _require_np(); t0 = time.perf_counter()
    mood_norm = str(mood or "GOLDEN_HOUR").strip().upper()
    if mood_norm not in MOOD_TARGETS:
        raise ValueError(f"Unsupported mood {mood!r}; expected one of {sorted(MOOD_TARGETS)}")
    budget = max(1, int(budget_evals))
    src = dict(_DEFAULT_LIGHT, **(initial_params if isinstance(initial_params, dict) else {}))
    init_vec = np.clip(np.asarray([float(src[k]) for k in _LIGHT_KEYS], dtype=np.float64), _LIGHT_LO, _LIGHT_HI)
    if not perf_flags.mars_diff_lookdev(environ):
        return {"disabled": True, "mood": mood_norm, "best_params": _vec_to_light_params(init_vec),
                "initial_loss": None, "best_loss": None, "improved_pct": 0.0, "evals": 0, "telemetry": None, "elapsed_ms": 0.0}

    records = []

    def _record(vec):
        params = _vec_to_light_params(vec)
        raw = render_eval_fn(params)
        tel = dict(raw) if (isinstance(raw, dict) and "mean_luma" in raw) else mars_aether_preview.analyze_frame_telemetry(raw)
        records.append({"vec": np.clip(vec, _LIGHT_LO, _LIGHT_HI), "params": params, "telemetry": tel, "loss": mood_loss(tel, mood_norm)})

    coarse_n = min(4, budget) if budget >= 5 else (max(1, budget - 1) if budget > 1 else 1)
    for vec in _latin_bracket_vectors(mood_norm, init_vec, coarse_n):
        if len(records) < budget: _record(vec)
    initial_loss, step_idx = records[0]["loss"], 0

    while len(records) < budget:
        ranked = sorted(records, key=lambda r: r["loss"])
        best = ranked[0]
        if step_idx == 0:
            k = min(len(ranked) - 1, 3)
            v_phys = _photometric_nudge(best["vec"], best["telemetry"], mood_norm, scale=0.85)
            if k >= 2:
                c = np.mean([_norm_vec(r["vec"]) for r in ranked[:k]], axis=0)
                cand = 0.55 * v_phys + 0.45 * _denorm_vec(np.clip(c + 0.85 * (c - _norm_vec(ranked[k]["vec"])), 0.0, 1.0))
            else: cand = v_phys
        elif step_idx in (1, 3):
            gn = _gauss_newton_step(ranked, mood_norm, trust_radius=0.30 if step_idx == 1 else 0.18)
            cand = gn if gn is not None else _photometric_nudge(best["vec"], best["telemetry"], mood_norm, scale=0.55)
        else:
            simp = ranked[:min(5, len(ranked))]
            c, wv = np.mean([_norm_vec(r["vec"]) for r in simp[:-1]], axis=0), _norm_vec(simp[-1]["vec"])
            u_cand = np.clip(c + (c - wv), 0.0, 1.0)
            if min(float(np.linalg.norm(u_cand - _norm_vec(r["vec"]))) for r in records) < 0.03:
                u_cand = np.clip(c + 0.5 * (wv - c), 0.0, 1.0)
            cand = _denorm_vec(u_cand)
        if min(float(np.linalg.norm(_norm_vec(cand) - _norm_vec(r["vec"]))) for r in records) < 0.012:
            cand = _photometric_nudge(best["vec"], best["telemetry"], mood_norm, scale=0.45 / (1.0 + 0.3 * step_idx))
        _record(cand)
        step_idx += 1

    best_rec = min(records, key=lambda r: r["loss"])
    best_loss = best_rec["loss"]
    improved_pct = ((initial_loss - best_loss) / initial_loss * 100.0) if initial_loss > 1e-12 else 0.0
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_diff_lookdev", ms, extra={"op": "optimize_lighting_mood", "mood": mood_norm, "evals": len(records), "improved_pct": round(improved_pct, 2)}, environ=environ)
    return {"disabled": False, "mood": mood_norm, "best_params": dict(best_rec["params"]),
            "initial_loss": round(initial_loss, 6), "best_loss": round(best_loss, 6),
            "improved_pct": round(improved_pct, 2), "evals": len(records), "telemetry": dict(best_rec["telemetry"]), "elapsed_ms": ms}


def _build_dome_geometry(size=24):
    lin = np.linspace(-0.92, 0.92, size, dtype=np.float32)
    xx, yy = np.meshgrid(lin, lin)
    mask = (xx * xx + yy * yy) <= 0.96
    nx, ny = xx[mask], -yy[mask]
    nz = np.sqrt(np.maximum(1.0 - nx * nx - ny * ny, 1e-5))
    n = np.stack((nx, ny, nz), axis=-1)
    l_dir = np.asarray([0.42, 0.56, 0.714], dtype=np.float32)
    l_dir /= np.linalg.norm(l_dir)
    v_dir = np.asarray([0.0, 0.0, 1.0], dtype=np.float32)
    h_dir = (l_dir + v_dir) / np.linalg.norm(l_dir + v_dir)
    ndotl, ndotv, ndoth = np.clip(n @ l_dir, 0.0, 1.0), np.clip(n @ v_dir, 1e-4, 1.0), np.clip(n @ h_dir, 0.0, 1.0)
    vdoth = np.full_like(ndotl, float(np.clip(np.dot(v_dir, h_dir), 0.0, 1.0)))
    ry = np.clip(2.0 * nz * ny, -1.0, 1.0)
    return (ndotl, ndotv, ndoth, vdoth,
            (0.06 + 0.88 / (1.0 + np.exp(-6.5 * (ry - 0.12)))).astype(np.float32),
            (0.20 + 0.34 * (ry * 0.5 + 0.5)).astype(np.float32), mask)


_DOME_GEOM = _build_dome_geometry(24) if np is not None else None
_QUANTILES = np.asarray([0.05, 0.15, 0.28, 0.42, 0.56, 0.70, 0.82, 0.90, 0.95, 0.975, 0.990, 0.997], dtype=np.float32) if np is not None else None
_Q_WEIGHTS = np.asarray([1.1, 1.1, 1.0, 1.0, 1.0, 1.0, 1.2, 1.4, 1.6, 2.0, 2.4, 2.6], dtype=np.float32)[:, None] if np is not None else None
_Q_WEIGHT_SUM = float(np.sum(_Q_WEIGHTS) * 3.0) if np is not None else 0.0


def _shade_principled(geom, base_rgb, roughness, metallic, ior, spec_level, coat_weight):
    ndotl, ndotv, ndoth, vdoth, env_sharp, env_soft = geom[:6]
    bc = np.clip(np.asarray(base_rgb, dtype=np.float32), 0.01, 1.0)
    r, m = float(_clamp(roughness, 0.03, 1.0)), float(_clamp(metallic, 0.0, 1.0))
    ior_c, spec_c, coat_c = float(_clamp(ior, 1.01, 2.5)), float(_clamp(spec_level, 0.0, 1.0)), float(_clamp(coat_weight, 0.0, 1.0))
    f0 = (1.0 - m) * ((((ior_c - 1.0) / (ior_c + 1.0)) ** 2) * (2.0 * spec_c)) + m * bc[None, :]
    fres = f0 + (1.0 - f0) * ((1.0 - vdoth[:, None]) ** 5)
    a2, k = max(r * r, 0.0025) ** 2, ((r + 1.0) ** 2) / 8.0
    denom = (ndoth * ndoth) * (a2 - 1.0) + 1.0
    sb = ((a2 / (math.pi * denom * denom + 1e-6)) * (ndotv / (ndotv * (1.0 - k) + k)) * (ndotl / (ndotl * (1.0 - k) + k))) / (4.0 * ndotv * np.maximum(ndotl, 0.05) + 1e-4)
    lin_rgb = (1.0 - m) * bc[None, :] * (ndotl[:, None] * 0.85 + 0.14) + fres * ((sb * ndotl * 1.45 + ((1.0 - r) * env_sharp + r * env_soft) * 0.72)[:, None])
    if coat_c > 1e-4:
        cd = (ndoth * ndoth) * (6.25e-6 - 1.0) + 1.0
        lin_rgb = lin_rgb + (coat_c * (0.04 + 0.96 * ((1.0 - vdoth) ** 5)) * ((6.25e-6 / (math.pi * cd * cd + 1e-6)) * ndotl * 0.30 + env_sharp * 0.25))[:, None]
    return np.clip(lin_rgb / (1.0 + 0.25 * lin_rgb), 0.0, 1.0)


def render_principled_swatch(params, *, size=32):
    """Render a synthetic studio-lit Principled BSDF sphere swatch ``(size, size, 3)`` float32."""
    _require_np(); geom = _build_dome_geometry(int(size))
    img = np.zeros((int(size), int(size), 3), dtype=np.float32)
    img[geom[6]] = _shade_principled(
        geom, params.get("Base Color", (0.5, 0.5, 0.5, 1.0))[:3], params.get("Roughness", 0.45),
        params.get("Metallic", 0.0), params.get("IOR", 1.45), params.get("Specular IOR Level", 0.5), params.get("Coat Weight", 0.0),
    )
    return img


def _patch_brdf_signature(pixels):
    luma = 0.2126 * pixels[:, 0] + 0.7152 * pixels[:, 1] + 0.0722 * pixels[:, 2]
    order = np.argsort(luma)
    idx = np.clip((_QUANTILES * (len(order) - 1)).astype(np.int32), 0, len(order) - 1)
    q_rgb, q_luma = pixels[order[idx]], luma[order[idx]]
    cmax, cmin = np.max(q_rgb, axis=1), np.min(q_rgb, axis=1)
    q_sat = np.where(cmax > 1e-4, (cmax - cmin) / np.maximum(cmax, 1e-4), 0.0)
    return q_rgb, q_luma, float(np.mean(q_sat[9:])), float(np.mean(q_sat[3:7]))


def _match_hint_prior(material_hint):
    if not material_hint: return None
    low = str(material_hint).strip().lower().replace("-", "_").replace(" ", "_")
    for keys, vals in _HINT_PRIORS:
        if any(k in low for k in keys):
            return {"Metallic": vals[0], "Roughness": vals[1], "IOR": vals[2], "Specular IOR Level": vals[3], "Coat Weight": vals[4]}
    return None


def _estimate_noise_scale(rgb_patch):
    if rgb_patch.shape[0] < 4 or rgb_patch.shape[1] < 4: return 12.0, 0.0
    blur = (rgb_patch[:-2, :-2] + rgb_patch[:-2, 1:-1] + rgb_patch[:-2, 2:] + rgb_patch[1:-1, :-2] + rgb_patch[1:-1, 1:-1]
            + rgb_patch[1:-1, 2:] + rgb_patch[2:, :-2] + rgb_patch[2:, 1:-1] + rgb_patch[2:, 2:]) / 9.0
    micro_var = float(np.std(rgb_patch[1:-1, 1:-1] - blur))
    return round(float(_clamp(6.0 + micro_var * 380.0, 4.0, 120.0)), 3), round(micro_var, 6)


def _nelder_mead_bounded(eval_fn, x0, lo, hi, steps, max_iter=70):
    """Compact bounded Nelder-Mead simplex optimizer for coupled BRDF valleys."""
    n = len(x0)
    simp = [np.clip(x0.copy(), lo, hi)]
    for i in range(n):
        v = simp[0].copy()
        v[i] = _clamp(v[i] + (steps[i] if v[i] + steps[i] <= hi[i] else -steps[i]), float(lo[i]), float(hi[i]))
        simp.append(v)
    vals = [eval_fn(v) for v in simp]
    for _ in range(max_iter):
        order = sorted(range(n + 1), key=lambda k: vals[k][0])
        simp, vals = [simp[k] for k in order], [vals[k] for k in order]
        if vals[-1][0] - vals[0][0] < 1e-5: break
        c = np.mean(simp[:-1], axis=0)
        xr = np.clip(c + (c - simp[-1]), lo, hi)
        vr = eval_fn(xr)
        if vals[0][0] <= vr[0] < vals[-2][0]: simp[-1], vals[-1] = xr, vr
        elif vr[0] < vals[0][0]:
            xe = np.clip(c + 2.0 * (xr - c), lo, hi); ve = eval_fn(xe)
            simp[-1], vals[-1] = (xe, ve) if ve[0] < vr[0] else (xr, vr)
        else:
            xc = np.clip(c + 0.5 * (simp[-1] - c), lo, hi); vc = eval_fn(xc)
            if vc[0] < vals[-1][0]: simp[-1], vals[-1] = xc, vc
            else:
                for k in range(1, n + 1):
                    simp[k] = np.clip(simp[0] + 0.5 * (simp[k] - simp[0]), lo, hi); vals[k] = eval_fn(simp[k])
    bi = min(range(n + 1), key=lambda k: vals[k][0])
    return simp[bi], vals[bi][0], vals[bi][1]


def fit_principled_material(target_rgb_or_image, *, material_hint=None, gbuffer=None, environ=None):
    """Fit Principled BSDF parameters to an RGB swatch or cropped image patch in < 50 ms."""
    _require_np(); t0 = time.perf_counter()
    if not perf_flags.mars_diff_lookdev(environ):
        return {"disabled": True, "rmse": None, "material_hint": material_hint, "elapsed_ms": 0.0,
                "params": {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_PRINCIPLED_PARAMS.items()}}
    if gbuffer is not None:
        from . import jupiter_auto_wiring as _jaw
        if (jres := _jaw.try_adjoint_material_fit(target_rgb_or_image, gbuffer, material_hint=material_hint, environ=environ)) is not None: return jres

    if isinstance(target_rgb_or_image, (str, os.PathLike)): rgb = mars_aether_preview.load_rgb_array(target_rgb_or_image)
    else:
        arr = np.asarray(target_rgb_or_image)
        if arr.ndim == 1 and arr.size in (3, 4):
            vec = arr[:3].astype(np.float32)
            rgb = np.clip(vec / 255.0 if 1.5 < float(np.max(vec)) <= 255.0 else vec, 0.0, 1.0).reshape(1, 1, 3)
        else: rgb = mars_aether_preview.load_rgb_array(arr)
    rgb = np.clip(rgb, 0.0, 1.0)
    h, w = rgb.shape[:2]
    noise_scale, micro_var = _estimate_noise_scale(rgb[::max(1, h // 64), ::max(1, w // 64)])
    small = rgb[::max(1, h // 32), ::max(1, w // 32)].reshape(-1, 3)
    luma_all = 0.2126 * small[:, 0] + 0.7152 * small[:, 1] + 0.0722 * small[:, 2]
    active = small[luma_all > 0.008]
    pixels = active if len(active) >= max(8, int(0.15 * len(small))) else small
    prior = _match_hint_prior(material_hint)
    std_luma = float(np.std(0.2126 * pixels[:, 0] + 0.7152 * pixels[:, 1] + 0.0722 * pixels[:, 2]))

    if len(pixels) < 8 or std_luma < 0.015:
        mean_rgb = np.clip(np.mean(pixels, axis=0), 0.0, 1.0)
        rmse = float(np.sqrt(np.mean((pixels - mean_rgb[None, :]) ** 2)))
        params = dict(DEFAULT_PRINCIPLED_PARAMS, **(prior or {}))
        params["Base Color"] = [round(float(mean_rgb[c]), 4) for c in range(3)] + [1.0]
        params["Noise Scale"] = noise_scale
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace("mars_diff_lookdev", ms, extra={"op": "fit_material_swatch", "rmse": round(rmse, 5)}, environ=environ)
        return {"disabled": False, "params": params, "rmse": round(rmse, 6), "material_hint": material_hint,
                "analysis": {"mean_luma": round(float(np.mean(luma_all)), 5), "micro_variance": micro_var, "mode": "swatch"}, "elapsed_ms": ms}

    t_qrgb, t_qluma, t_hisat, t_midsat = _patch_brdf_signature(pixels)
    peak_ratio = float(t_qluma[-1] / max(float(t_qluma[4]), 0.02))
    sat_ratio = float(t_hisat / max(t_midsat, 0.02)) if t_midsat > 0.08 else 1.0
    ior_val, spec_val = (float(prior["IOR"]), float(prior["Specular IOR Level"])) if prior else (1.48, 0.5)
    mid_rgb, hi_rgb = np.clip(np.mean(t_qrgb[4:8], axis=0) * 1.55, 0.04, 0.98), np.clip(np.mean(t_qrgb[7:10], axis=0) * 1.65, 0.04, 0.98)

    def _eval5(x, coat=0.0):
        sh = _shade_principled(_DOME_GEOM, x[:3], x[3], x[4], ior_val, spec_val, coat)
        s_qrgb, _sl, s_hisat, s_midsat = _patch_brdf_signature(sh)
        d2 = (s_qrgb - t_qrgb) ** 2
        obj = math.sqrt(float(np.sum(_Q_WEIGHTS * d2)) / _Q_WEIGHT_SUM + 0.08 * ((s_hisat - t_hisat) ** 2 + (s_midsat - t_midsat) ** 2))
        return obj + 0.008 * float(x[4] * (1.0 - x[4])), math.sqrt(float(np.mean(d2)))

    lo5, hi5 = np.asarray([0.02, 0.02, 0.02, 0.04, 0.0]), np.asarray([1.0, 1.0, 1.0, 0.98, 1.0])
    seeds = [np.asarray([*mid_rgb, 0.18, 0.0]), np.asarray([*mid_rgb, 0.78, 0.0]),
             np.asarray([*hi_rgb, 0.20, 0.95]), np.asarray([*hi_rgb, 0.45, 0.90])]
    if prior:
        seeds.append(np.asarray([*(hi_rgb if prior["Metallic"] > 0.5 else mid_rgb), prior["Roughness"], prior["Metallic"]]))
    best_x, best_obj, best_rmse = min(
        (_nelder_mead_bounded(_eval5, s, lo5, hi5, np.asarray([0.14, 0.14, 0.14, 0.16, 0.20]), max_iter=70)
         for s in sorted(seeds, key=lambda z: _eval5(z)[0])[:2]),
        key=lambda r: r[1],
    )
    coat_val = float(prior["Coat Weight"]) if (prior and prior["Coat Weight"] > 0.0) else 0.0
    for c_cand in (0.25, 0.55, 0.85):
        cobj, crmse = _eval5(best_x, coat=c_cand)
        if cobj + 0.005 < best_obj: coat_val, best_obj, best_rmse = c_cand, cobj, crmse

    params = {"Base Color": [round(float(best_x[c]), 4) for c in range(3)] + [1.0],
              "Roughness": round(float(best_x[3]), 4), "Metallic": round(float(best_x[4]), 4),
              "IOR": round(ior_val, 4), "Specular IOR Level": round(spec_val, 4),
              "Coat Weight": round(coat_val, 4), "Noise Scale": noise_scale}
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_diff_lookdev", ms, extra={"op": "fit_principled_material", "rmse": round(best_rmse, 5), "metallic": params["Metallic"], "roughness": params["Roughness"]}, environ=environ)
    return {"disabled": False, "params": params, "rmse": round(float(best_rmse), 6), "material_hint": material_hint,
            "analysis": {"mean_luma": round(float(np.mean(luma_all)), 5), "specular_peak_ratio": round(peak_ratio, 4),
                         "highlight_sat_ratio": round(sat_ratio, 4), "micro_variance": micro_var, "mode": "brdf_fit"}, "elapsed_ms": ms}


def _box_corners(lo, hi):
    return np.asarray([(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])], dtype=np.float64)

def _bbox_corners(subject_bbox):
    if isinstance(subject_bbox, dict):
        if "corners" in subject_bbox: pts = np.asarray(subject_bbox["corners"], dtype=np.float64)
        elif "min" in subject_bbox and "max" in subject_bbox:
            pts = _box_corners(np.asarray(subject_bbox["min"], dtype=np.float64), np.asarray(subject_bbox["max"], dtype=np.float64))
        elif "center" in subject_bbox and "size" in subject_bbox:
            c, h = np.asarray(subject_bbox["center"], dtype=np.float64), np.asarray(subject_bbox["size"], dtype=np.float64) * 0.5
            pts = _box_corners(c - h, c + h)
        else: raise ValueError("subject_bbox dict must contain 'min'/'max', 'center'/'size', or 'corners'")
    else:
        arr = np.asarray(subject_bbox, dtype=np.float64)
        if arr.shape == (2, 3): pts = _box_corners(np.minimum(arr[0], arr[1]), np.maximum(arr[0], arr[1]))
        elif arr.ndim == 2 and arr.shape[1] == 3 and arr.shape[0] >= 2: pts = arr
        else: raise ValueError(f"Unsupported subject_bbox shape {arr.shape}")
    if not np.isfinite(pts).all(): raise ValueError("subject_bbox contains non-finite coordinates")
    return pts

def _basis_from_forward(fwd):
    fwd = fwd / max(float(np.linalg.norm(fwd)), 1e-12)
    hint = np.asarray([0.0, 1.0 if fwd[2] > 0 else -1.0, 0.0]) if abs(fwd[2]) > 0.999999 else np.asarray([0.0, 0.0, 1.0])
    right = np.cross(hint, fwd); right /= np.linalg.norm(right)
    up = np.cross(fwd, right)
    return right, up / np.linalg.norm(up), fwd

def _fov_tangents(aspect, lens_mm, sensor_width_mm=36.0):
    asp, lens, sw = float(aspect), float(lens_mm), float(sensor_width_mm)
    if asp <= 0.0 or lens <= 0.0 or sw <= 0.0: raise ValueError("aspect, lens_mm, and sensor_width_mm must be positive")
    return ((0.5 * sw) / lens, ((0.5 * sw) / lens) / asp) if asp >= 1.0 else (((0.5 * sw) / lens) * asp, (0.5 * sw) / lens)

def project_points_screen(points, camera_solution):
    """Project world ``(N, 3)`` points through ``camera_solution`` to ``(u, v)`` in ``[0, 1]^2``."""
    _require_np(); pts = np.asarray(points, dtype=np.float64)
    if pts.ndim == 1: pts = pts[None, :]
    loc, look = np.asarray(camera_solution["location"], dtype=np.float64), np.asarray(camera_solution["look_at"], dtype=np.float64)
    right, up, fwd = _basis_from_forward(loc - look)
    tx, ty = _fov_tangents(camera_solution["aspect"], camera_solution["lens"], camera_solution.get("sensor_width_mm", 36.0))
    rel = pts - loc[None, :]; depth = -(rel @ fwd)
    return np.stack((((rel @ right) / (depth * tx) + 1.0) * 0.5, ((rel @ up) / (depth * ty) + 1.0) * 0.5), axis=-1), depth

def _min_axis_distance(coords, pz, n_min, n_max, tan_half):
    return float(np.max(((coords[:, None] - coords[None, :]) + tan_half * (n_max * pz[:, None] - n_min * pz[None, :])) / (tan_half * (n_max - n_min))))

def _solve_centered_offset(coords, depth, tan_half, target_ndc, lo, hi):
    if hi - lo <= 1e-11: return 0.5 * (lo + hi)
    for _ in range(36):
        mid = 0.5 * (lo + hi); ndc = (coords - mid) / (depth * tan_half)
        if 0.5 * (float(np.min(ndc)) + float(np.max(ndc))) > target_ndc: lo = mid
        else: hi = mid
    return 0.5 * (lo + hi)

def solve_camera_composition(
    subject_bbox, *, rule="THIRDS", aspect=1.0, lens_mm=50.0, headroom=0.12,
    fill=0.62, azimuth_deg=20.0, elevation_deg=12.0, sensor_width_mm=36.0, environ=None,
):
    """Exact analytic pin-hole solver placing ``subject_bbox`` cleanly on rule-of-thirds or center."""
    _require_np(); t0 = time.perf_counter()
    rule_norm = str(rule or "THIRDS").strip().upper()
    if rule_norm not in ("THIRDS", "CENTER"): raise ValueError(f"Unsupported composition rule {rule!r}; expected 'THIRDS' or 'CENTER'")
    pts = _bbox_corners(subject_bbox)
    headroom_f, fill_f = float(_clamp(headroom, 0.01, 0.45)), float(_clamp(fill, 0.10, 0.94))
    tx, ty = _fov_tangents(aspect, lens_mm, sensor_width_mm)
    az, el = math.radians(float(azimuth_deg)), math.radians(float(elevation_deg))
    right, up, fwd = _basis_from_forward(np.asarray([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)], dtype=np.float64))
    mid = 0.5 * (np.min(pts, axis=0) + np.max(pts, axis=0))
    if not perf_flags.mars_diff_lookdev(environ):
        dist = max(float(np.max(np.linalg.norm(pts - mid[None, :], axis=1))), 0.05) / max(min(tx, ty) * 0.5, 1e-4)
        return {"disabled": True, "location": [round(float(v), 6) for v in (mid + dist * fwd)], "look_at": [round(float(v), 6) for v in mid],
                "lens": float(lens_mm), "dof_distance": round(float(dist), 6), "fstop": 5.6, "rule": rule_norm,
                "aspect": float(aspect), "sensor_width_mm": float(sensor_width_mm)}

    rel = pts - mid[None, :]; px, py, pz = rel @ right, rel @ up, rel @ fwd
    min_near, v_max_t = max(0.05, float(np.max(pz) - np.min(pz)) * 0.15), 1.0 - headroom_f
    ny_min, ny_max = 2.0 * max(0.02, v_max_t - fill_f) - 1.0, 2.0 * v_max_t - 1.0
    u_target = ((1.0 / 3.0) if float(azimuth_deg) >= 0.0 else (2.0 / 3.0)) if rule_norm == "THIRDS" else 0.5
    u_half = min(0.5 * fill_f, (min(u_target, 1.0 - u_target) - 0.02) if rule_norm == "THIRDS" else 0.46)
    nx_min, nx_max = 2.0 * (u_target - u_half) - 1.0, 2.0 * (u_target + u_half) - 1.0

    d_star = max(_min_axis_distance(px, pz, nx_min, nx_max, tx), _min_axis_distance(py, pz, ny_min, ny_max, ty), float(np.max(pz)) + min_near)
    depth = d_star - pz
    cx = _solve_centered_offset(px, depth, tx, 2.0 * u_target - 1.0, float(np.max(px - nx_max * tx * depth)), float(np.min(px - nx_min * tx * depth)))
    cy_lo, cy_hi = float(np.max(py - ny_max * ty * depth)), float(np.min(py - ny_min * ty * depth))
    cy = cy_lo if cy_hi >= cy_lo else 0.5 * (cy_lo + cy_hi)

    look_at, f_m, coc_m = mid + cx * right + cy * up, float(lens_mm) * 1e-3, (float(sensor_width_mm) / 1500.0) * 1e-3
    location, bbox_depth = look_at + d_star * fwd, max(float(np.max(pz) - np.min(pz)), 1e-4)
    fstop = round(float(_clamp((1.15 * bbox_depth * (f_m ** 2)) / max(2.0 * coc_m * (d_star ** 2), 1e-12), 2.0, 16.0)), 2)

    sol = {"disabled": False, "location": [round(float(v), 6) for v in location], "look_at": [round(float(v), 6) for v in look_at],
           "lens": float(lens_mm), "dof_distance": round(float(d_star), 6), "fstop": fstop, "rule": rule_norm,
           "aspect": float(aspect), "sensor_width_mm": float(sensor_width_mm), "azimuth_deg": float(azimuth_deg), "elevation_deg": float(elevation_deg)}
    uv, depths = project_points_screen(pts, sol)
    u_min, u_max, v_min, v_max = float(np.min(uv[:, 0])), float(np.max(uv[:, 0])), float(np.min(uv[:, 1])), float(np.max(uv[:, 1]))
    sol["projected_bounds"] = {
        "u_min": round(u_min, 5), "u_max": round(u_max, 5), "v_min": round(v_min, 5), "v_max": round(v_max, 5),
        "u_center": round(0.5 * (u_min + u_max), 5), "v_center": round(0.5 * (v_min + v_max), 5),
        "width_frac": round(u_max - u_min, 5), "height_frac": round(v_max - v_min, 5), "headroom": round(1.0 - v_max, 5),
        "in_frame": bool(np.all(depths > 0.0) and u_min >= -1e-4 and u_max <= 1.0 + 1e-4 and v_min >= -1e-4 and v_max <= 1.0 + 1e-4),
    }
    perf_flags.record_trace("mars_diff_lookdev", round((time.perf_counter() - t0) * 1000.0, 3), extra={"op": "camera_composition", "rule": rule_norm}, environ=environ)
    return sol
