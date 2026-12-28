# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Simultaneous coupled multi-layer XPBD cloth drape solver with real textile physics & self-collision.

Simulates touching garment layers (``L0 Underwear`` .. ``L4 Straps & Trim``) together under real gravity
(9.80665 m/s^2), resolution-invariant GSM areal density (kg/m^2), physical XPBD stretch/bending/seam
compliances, body BVH/SDF contact with Coulomb friction, spatial-hash self-collision, monotonic
body-signed-distance layer separation (no inner-thigh flip, no depth blind spot), and deterministic
seeded settled variants. Lazy-imports ``numpy`` inside execution functions.
"""

from dataclasses import dataclass

from .cloth_aniso_cage import (
    PROXY_CAGE_AUTO_THRESHOLD, compute_anisotropic_edge_alphas,
    measure_anisotropic_grain_strain, solve_multilayer_via_proxy_cage,
)
from .cloth_contact_hash import MeshSurfaceIndex, build_exclusion_sets
from .cloth_fabric_library import GRAVITY_M_S2, LAYER_ORDER_MAX, LAYER_ORDER_MIN, resolve_fabric_physics, validate_physical_parameters
from .cloth_fit_metrics import (
    measure_edge_strain, measure_inter_layer_penetration_bsd,
    project_layer_separation_bsd, push_outer_over_inner_bsd, run_python_multilayer_substeps,
)
from .cloth_pin_projection import align_pinned_seam_targets, regularize_pin_offsets
from .cloth_refit_align import apply_rigid_islands
from .cloth_refit_query import TemporalBodyQueryCache, detect_double_walled_lining
from .cloth_refit_sim import (
    _apply_alterations, _build_cloth_adjacency, _enforce_rigid_island_clearance,
    _finish_body_clearance, _laplacian_step, _project_body_collision, _project_distance_jacobi,
    _restore_lining_shell_offset, extract_bend_pairs,
)
from .deformable_multilayer_bridge import BACKEND_AUTO, solve_multilayer_native


@dataclass
class ClothLayerInput:
    """Single garment layer participating in simultaneous multi-layer drape."""

    name: str
    verts: object
    edges: object
    tris: object
    layer_order: int = 1
    fabric_preset: str = "COTTON_POPLIN"
    fabric_overrides: dict = None
    cloth_mask: object = None
    rigid_islands: tuple = ()
    rigid_bindings: tuple = ()
    pin_weights: object = None
    seam_pairs: object = None
    seam_rest_len: float = 0.0
    seam_stiffness: float = 0.96
    clearance_mm: float = None
    ease_mm: float = 0.0
    hem_offset_mm: float = 0.0
    garment_region: str = None
    pattern_verts: object = None
    uv_coords: object = None
    drape_mode: str = "STANDARD"
    anisotropic_grain: bool = True
    init_vel: object = None
    stiffness_map: object = None
    bending_map: object = None


def compute_vertex_masses(verts, tris, area_density_kg_m2, cloth_mask, pin_weights):
    """Compute physical vertex masses (kg) & resolution-invariant areal inverse masses (m^2/kg)."""
    import numpy as np

    n = len(verts)
    if n == 0:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    area = np.zeros(n, dtype=np.float64)
    if len(tris):
        v0, v1, v2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
        third = (0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)) / 3.0
        for col in range(3):
            np.add.at(area, tris[:, col], third)
    nz_a = area[area > 1e-10]
    med_a = float(np.median(nz_a)) if len(nz_a) else 1e-4
    rho = max(0.005, float(area_density_kg_m2))
    mass = np.maximum(area, med_a * 0.15) * rho
    # Scale by med_a so inverse mass stays invariant to mesh tessellation while preserving true GSM ratios!
    inv_m = np.where(cloth_mask, (med_a / np.maximum(mass, 1e-12)) * np.maximum(0.04, 1.0 - 0.96 * pin_weights), 0.0)
    return mass, inv_m


def _seeded_micro_perturbation(n_verts, seed, scale_m):
    """Deterministic seeded micro-variation for distinct settled cloth variants (zero global RNG mutation)."""
    import numpy as np

    if int(seed) == 0 or n_verts == 0:
        return np.zeros((n_verts, 3), dtype=np.float64)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    noise = rng.normal(0.0, scale_m, size=(n_verts, 3))
    return np.clip(noise, -2.5 * scale_m, 2.5 * scale_m)


def _prepare_layer_state(orig_idx, layer, safe_body, variant_seed, self_collision):
    import numpy as np

    lo = int(layer.layer_order)
    if lo < LAYER_ORDER_MIN or lo > LAYER_ORDER_MAX:
        raise ValueError("layer_order %d out of range [%d, %d]" % (lo, LAYER_ORDER_MIN, LAYER_ORDER_MAX))
    phys = resolve_fabric_physics(layer.fabric_preset, overrides=layer.fabric_overrides)
    x = np.asarray(layer.verts, dtype=np.float64).copy()
    n = len(x)
    if n == 0:
        raise ValueError("Garment layer '%s' has no vertices" % layer.name)
    if x.ndim != 2 or x.shape[1] != 3 or not np.all(np.isfinite(x)):
        raise ValueError("Garment layer '%s' contains non-finite coordinates" % layer.name)

    cmask = np.ones(n, dtype=bool) if layer.cloth_mask is None else np.asarray(layer.cloth_mask, dtype=bool)
    cloth_idx = np.flatnonzero(cmask)
    e_arr = np.asarray(layer.edges, dtype=np.int32).reshape(-1, 2) if len(layer.edges) else np.zeros((0, 2), dtype=np.int32)
    t_arr = np.asarray(layer.tris, dtype=np.int32).reshape(-1, 3) if len(layer.tris) else np.zeros((0, 3), dtype=np.int32)
    cloth_edges = _build_cloth_adjacency(n, e_arr, cmask)
    cloth_tris = t_arr[cmask[t_arr[:, 0]] & cmask[t_arr[:, 1]] & cmask[t_arr[:, 2]]] if len(t_arr) else t_arr

    # Measure initial body penetration symmetrically across ALL garment vertices.
    _n0, _nm0, sd0 = safe_body(x)
    pre_clip = int(np.count_nonzero(sd0 < -1e-4)) if len(sd0) else 0
    pre_pen = round(float(max(0.0, -float(np.min(sd0)))) * 1000.0, 3) if len(sd0) else 0.0
    med_sd0 = float(np.median(sd0[cloth_idx])) if len(cloth_idx) else 0.0

    lining_mask, lining_partner, lining_thick = detect_double_walled_lining(x, t_arr, safe_body, cloth_mask=cmask)
    _apply_alterations(x, cmask, t_arr, safe_body, layer.ease_mm, layer.hem_offset_mm, garment_region=layer.garment_region)

    rest_lens = np.linalg.norm(x[cloth_edges[:, 1]] - x[cloth_edges[:, 0]], axis=1) if len(cloth_edges) else np.zeros(0)
    pattern_lens = rest_lens
    if layer.pattern_verts is not None and len(layer.pattern_verts) == n and len(cloth_edges):
        pv = np.asarray(layer.pattern_verts, dtype=np.float64)
        pattern_lens = np.linalg.norm(pv[cloth_edges[:, 1]] - pv[cloth_edges[:, 0]], axis=1)
        if str(layer.drape_mode or "STANDARD").upper() == "PATTERN_PRESERVING":
            rest_lens = pattern_lens.copy()
    dt2_ref = (1.0 / 180.0) ** 2
    base_a_s = (phys["stretch_compliance"] * 0.012) / dt2_ref
    edge_alpha = (
        compute_anisotropic_edge_alphas(
            x, cloth_edges, base_a_s, fabric_preset=phys["fabric_preset"], uv_coords=layer.uv_coords,
        ) if (layer.anisotropic_grain and len(cloth_edges)) else np.full(len(cloth_edges), base_a_s, dtype=np.float64)
    )
    if layer.stiffness_map is not None and len(layer.stiffness_map) == n and len(cloth_edges):
        sm = np.maximum(0.1, np.asarray(layer.stiffness_map, dtype=np.float64))
        edge_alpha = edge_alpha / (0.5 * (sm[cloth_edges[:, 0]] + sm[cloth_edges[:, 1]]))
    bend_pairs = extract_bend_pairs(t_arr, cmask)
    bend_lens = np.linalg.norm(x[bend_pairs[:, 1]] - x[bend_pairs[:, 0]], axis=1) if len(bend_pairs) else np.zeros(0)
    bend_alpha = None
    if layer.bending_map is not None and len(layer.bending_map) == n and len(bend_pairs):
        bm = np.maximum(0.1, np.asarray(layer.bending_map, dtype=np.float64))
        base_a_b = float((phys["bend_compliance"] * 0.003) / dt2_ref)
        bend_alpha = base_a_b / (0.5 * (bm[bend_pairs[:, 0]] + bm[bend_pairs[:, 1]]))
    seam_pairs = (
        np.asarray(layer.seam_pairs, dtype=np.int32).reshape(-1, 2)
        if (layer.seam_pairs is not None and len(layer.seam_pairs)) else np.zeros((0, 2), dtype=np.int32)
    )
    seam_lens = np.full(len(seam_pairs), max(0.0, float(layer.seam_rest_len)), dtype=np.float64)
    tri_max_edge = None
    if len(cloth_tris):
        e01 = np.linalg.norm(x[cloth_tris[:, 1]] - x[cloth_tris[:, 0]], axis=1)
        e02 = np.linalg.norm(x[cloth_tris[:, 2]] - x[cloth_tris[:, 0]], axis=1)
        e12 = np.linalg.norm(x[cloth_tris[:, 2]] - x[cloth_tris[:, 1]], axis=1)
        tri_max_edge = np.maximum(np.maximum(e01, e02), e12) * 1.25

    pin_w = np.zeros(n) if layer.pin_weights is None else np.asarray(layer.pin_weights, dtype=np.float64)
    if pin_w.shape != (n,) or not np.all(np.isfinite(pin_w)):
        raise ValueError("Garment layer '%s' needs one finite pin weight per vertex" % layer.name)
    pin_w = np.clip(pin_w, 0.0, 1.0)
    # Only infer support for unpinned, unseamed cloth. Authored anchors can sit
    # clear of the body, for example at a waistband over an inner layer.
    if len(cloth_idx) and not len(seam_pairs) and not np.any(pin_w[cloth_idx]):
        cz = x[cloth_idx, 2]
        z_hi, span = float(cz.max()), max(float(cz.max() - cz.min()), 1e-4)
        pin_w[cloth_idx] = 0.65 * np.clip((cz - (z_hi - 0.10 * span)) / (0.10 * span), 0.0, 1.0)
        if layer.garment_region in ("SLEEVED_UPPER", "SLEEVED_DRESS", "TORSO_TOP", "DRESS"):
            # Fade inferred shoulder support across 14–36 mm to release floating deltoid peaks.
            pin_w[cloth_idx] *= np.clip((0.036 - sd0[cloth_idx]) / 0.022, 0.0, 1.0)

    mass, inv_mass = compute_vertex_masses(x, t_arr, phys["area_density_kg_m2"], cmask, pin_w)
    clearance_mm = float(layer.clearance_mm) if layer.clearance_mm is not None else phys["clearance_mm"]
    clearance_m = max(0.0005, clearance_mm * 0.001)
    if variant_seed != 0 and len(cloth_idx):
        seed_layer = (int(variant_seed) * 1009) ^ (orig_idx * 9176 + lo * 31)
        pert = _seeded_micro_perturbation(len(cloth_idx), seed_layer, max(0.0006, phys["thickness_m"] * 0.65))
        x[cloth_idx] += pert * (1.0 - pin_w[cloth_idx])[:, None]

    return {
        "orig_idx": orig_idx, "layer": layer, "phys": phys, "x": x,
        "vel": np.zeros_like(x), "init_vel_mps": (
            np.asarray(layer.init_vel, dtype=np.float64).reshape(n, 3).copy() if layer.init_vel is not None else None
        ),
        "pin_targets": x.copy(), "pin_w": pin_w, "cmask": cmask, "cloth_idx": cloth_idx,
        "cloth_edges": cloth_edges, "cloth_tris": cloth_tris, "rest_lens": rest_lens,
        "pattern_lens": pattern_lens, "edge_alpha": edge_alpha, "bend_pairs": bend_pairs, "bend_lens": bend_lens,
        "bend_alpha": bend_alpha, "seam_pairs": seam_pairs, "seam_lens": seam_lens, "mass": mass, "inv_mass": inv_mass,
        "clearance_m": clearance_m, "pre_clip": pre_clip, "pre_pen": pre_pen, "med_sd0": med_sd0,
        "pre_l_clip": 0, "pre_l_pen": 0.0,
        "lining_mask": lining_mask, "lining_partner": lining_partner, "lining_thick": lining_thick,
        "tri_max_edge": tri_max_edge,
        "q_cache": TemporalBodyQueryCache(safe_body, n),
        "excl_adj": None,
    }


def _close_indices(idx_map):
    for idx in idx_map.values():
        if idx is not None: idx.close()
    idx_map.clear()


def _measure_all_inter_layer(states, safe_body):
    """Measure exact BSD inter-layer penetration across ALL ordered pairs ``prev_i < idx_s``."""
    per_clip, per_pen, idx_map = [0] * len(states), [0.0] * len(states), {}
    try:
        for i in range(len(states) - 1):
            if len(states[i]["cloth_tris"]): idx_map[i] = MeshSurfaceIndex(states[i]["x"], states[i]["cloth_tris"])
        for idx_s in range(1, len(states)):
            for prev_i in range(idx_s):
                if (inner_idx := idx_map.get(prev_i)) is None: continue
                cl, mp_mm, _pd = measure_inter_layer_penetration_bsd(states[idx_s]["x"], inner_idx, safe_body)
                per_clip[idx_s], per_pen[idx_s] = per_clip[idx_s] + cl, max(per_pen[idx_s], mp_mm)
    finally:
        _close_indices(idx_map)
    return per_clip, per_pen


def solve_multilayer_cloth(
    layers, body_query, *, substeps=24, variant_seed=0, layer_gap_mm=1.8, self_collision=True,
    convergence_eps_mm=0.05, dt=1.0 / 60.0, use_native_solver=True, backend_pref=BACKEND_AUTO,
    proxy_cage_threshold=PROXY_CAGE_AUTO_THRESHOLD, return_velocities=False,
):
    """Simultaneously simulate 1..N touching garment layers under C++/Metal XPBD+DAT or NumPy fallback."""
    import numpy as np

    if not layers:
        return [], {
            "layers": [], "substeps_run": 0, "converged": True, "variant_seed": int(variant_seed),
            "post_body_clipped_verts": 0, "post_body_penetration_mm": 0.0,
            "pre_inter_layer_clipped_verts": 0, "pre_inter_layer_penetration_mm": 0.0,
            "post_inter_layer_clipped_verts": 0, "post_inter_layer_penetration_mm": 0.0,
            "self_collision_pairs_resolved": 0, "self_pairs_truncated": False,
            "vt_pairs_resolved": 0, "ee_pairs_resolved": 0, "dat_truncations": 0,
            "proxy_cage_used": False, "out_of_physical_range": False, "physical_warnings": [],
            "solver_backend": getattr(body_query, "backend", "CALLBACK"),
        }

    if proxy_cage_threshold and int(proxy_cage_threshold) > 0 and any(len(lyr.verts) > int(proxy_cage_threshold) for lyr in layers):
        return solve_multilayer_via_proxy_cage(
            solve_multilayer_cloth, layers, body_query,
            proxy_cage_threshold=int(proxy_cage_threshold),
            substeps=substeps, variant_seed=variant_seed, layer_gap_mm=layer_gap_mm,
            self_collision=self_collision, convergence_eps_mm=convergence_eps_mm, dt=dt,
            use_native_solver=use_native_solver, backend_pref=backend_pref,
            return_velocities=return_velocities,
        )

    gap_ok, gap_warns = validate_physical_parameters({"layer_gap_mm": float(layer_gap_mm)})
    all_warnings, any_oob = list(gap_warns), (not gap_ok)

    def _safe_body(pts):
        nq, nmq, sdq = body_query(pts)
        na, nma, sda = np.asarray(nq, dtype=np.float64), np.asarray(nmq, dtype=np.float64), np.asarray(sdq, dtype=np.float64)
        if not (np.all(np.isfinite(na)) and np.all(np.isfinite(nma)) and np.all(np.isfinite(sda))):
            raise ValueError("Body collision query returned non-finite values")
        return na, nma, sda
    _safe_body.backend = getattr(body_query, "backend", "CALLBACK")

    raw_states = []
    for orig_idx, layer in enumerate(layers):
        st = _prepare_layer_state(orig_idx, layer, _safe_body, variant_seed, self_collision)
        if st["phys"]["out_of_physical_range"]:
            any_oob = True
            all_warnings.extend("%s: %s" % (layer.name, w) for w in st["phys"]["warnings"])
        raw_states.append(st)

    # Order deterministically by (layer_order, initial median body distance, orig_idx) so equal-order layers also separate cleanly.
    states = sorted(raw_states, key=lambda st: (int(st["layer"].layer_order), st["med_sd0"], st["orig_idx"]))

    # Record honest pre-solve inter-layer penetration before initial separation.
    pre_l_clips, pre_l_pens = _measure_all_inter_layer(states, _safe_body)
    for i, st in enumerate(states):
        st["pre_l_clip"], st["pre_l_pen"] = pre_l_clips[i], pre_l_pens[i]
    pre_layer_clip_total = sum(pre_l_clips)
    pre_layer_pen_max = round(max(pre_l_pens, default=0.0), 3)

    layer_gap_m = max(0.0003, float(layer_gap_mm) * 0.001)
    has_init_vel = any(st["init_vel_mps"] is not None for st in states)
    if not has_init_vel:
        init_idx = {}
        try:
            for idx_s, st in enumerate(states):
                _project_body_collision(
                    st["x"], st["cloth_idx"], st["cloth_tris"], _safe_body, st["clearance_m"],
                    friction=0.0, lining_mask=st["lining_mask"], inv_mass=st["inv_mass"], tri_max_edge=st["tri_max_edge"],
                )
                for prev_i in range(idx_s):
                    inner = states[prev_i]
                    if prev_i not in init_idx and len(inner["cloth_tris"]):
                        init_idx[prev_i] = MeshSurfaceIndex(inner["x"], inner["cloth_tris"])
                    if prev_i in init_idx:
                        sep = 0.5 * (inner["phys"]["thickness_m"] + st["phys"]["thickness_m"]) + layer_gap_m
                        project_layer_separation_bsd(
                            st["x"], st["cloth_idx"], st["cloth_tris"], inner["x"], init_idx[prev_i], sep, _safe_body, friction=0.0,
                        )
                regularize_pin_offsets(st["pin_targets"], st["x"], st["cloth_edges"], st["pin_w"])
                st["pin_targets"] = st["x"].copy()
                align_pinned_seam_targets(st["pin_targets"], st["seam_pairs"], st["pin_w"])
        finally:
            _close_indices(init_idx)

    steps = max(0, int(substeps))
    dt_sub = min(float(dt), 1.0 / 180.0) if steps > 0 else float(dt)
    eps_m = max(1e-6, float(convergence_eps_mm) * 0.001)
    vt_pairs = ee_pairs = dat_truncs = 0
    self_pairs_total = 0
    self_pairs_truncated = False
    solver_backend, native_out, native_fallback_reason, prism_stats = "NUMPY_XPBD", None, "", None
    native_bvh = getattr(body_query, "native_bvh", None) if use_native_solver else None
    init_vels = [st["init_vel_mps"] for st in states] if has_init_vel else None
    backend_requested = ({0: "AUTO", 1: "METAL", 2: "ACCELERATE", 3: "CPU", 4: "CUDA", 5: "HIP", 6: "ONEAPI"}.get(int(backend_pref), "AUTO") if use_native_solver else "NUMPY")
    if native_bvh is not None and steps > 0:
        try:
            native_out = solve_multilayer_native(
                states, native_bvh, substeps=steps, xpbd_iters=5, dt_sub=dt_sub, gravity_z=GRAVITY_M_S2,
                layer_gap_m=layer_gap_m, convergence_eps_m=eps_m, enable_self_vt_ee=bool(self_collision),
                enable_dat=True, backend_pref=backend_pref, init_velocities=init_vels,
                return_velocities=bool(return_velocities), use_explicit_pin_targets=True,
            )
            if native_out is None: native_fallback_reason = "native_multilayer_solver_unavailable"
        except (RuntimeError, OSError) as err:
            native_out, native_fallback_reason = None, str(err)
    elif use_native_solver and steps > 0 and native_bvh is None:
        native_fallback_reason = "body_query_lacks_native_bvh_using_numpy_xpbd"
    if native_out is not None:
        pos_slices, nstats = native_out
        for idx_l, (st, pos_new) in enumerate(zip(states, pos_slices)):
            st["x"] = pos_new
            if return_velocities and "velocities" in nstats: st["vel_mps"] = nstats["velocities"][idx_l]
        substeps_run, converged = nstats["substeps_run"], nstats["converged"]
        vt_pairs, ee_pairs, dat_truncs = nstats["vt_pairs_resolved"], nstats["ee_pairs_resolved"], nstats["dat_truncations"]
        self_pairs_total, solver_backend = vt_pairs + ee_pairs, nstats["backend"]
        backend_requested, prism_stats = nstats.get("backend_requested", backend_requested), nstats.get("prism")
        if nstats.get("fallback_reason"): native_fallback_reason = nstats["fallback_reason"]
    else:
        for st in states:
            if self_collision and st["excl_adj"] is None:
                st["excl_adj"] = build_exclusion_sets(len(st["x"]), st["cloth_edges"], st["cloth_tris"], seam_pairs=st["seam_pairs"])
            if st["init_vel_mps"] is not None: st["vel"] = st["init_vel_mps"] * dt_sub
        substeps_run, converged, self_pairs_total, self_pairs_truncated = run_python_multilayer_substeps(
            states, _safe_body, steps=steps, dt_sub=dt_sub, gravity_m_s2=GRAVITY_M_S2,
            layer_gap_m=layer_gap_m, self_collision=self_collision, eps_m=eps_m,
            proj_dist_fn=_project_distance_jacobi, proj_body_fn=_project_body_collision, close_indices_fn=_close_indices,
        )
        if return_velocities:
            inv_dt = 1.0 / max(dt_sub, 1e-6)
            for st in states: st["vel_mps"] = st["vel"] * inv_dt

    # Presentation polish (skipped on stateful velocity continuation so returned positions and
    # velocities remain strictly coherent across handoffs; when native C++/Metal solver ran, it
    # already ran Phase-1 BSD/Taubin + Phase-2 ordered joint prism polish, so preserve it untouched).
    final_idx = {}
    try:
        for idx_s, st in enumerate(states):
            if not return_velocities:
                if native_out is None:
                    hard = st["cmask"] & (st["pin_w"] >= 0.9999)
                    st["x"][hard] = st["pin_targets"][hard]
                    if len(st["cloth_edges"]):
                        free_m = st["cmask"] & (st["pin_w"] < 0.72)
                        for _tp in range(3):
                            _laplacian_step(st["x"], st["cloth_edges"], st["inv_mass"], factor=0.28, mask=free_m)
                            _laplacian_step(st["x"], st["cloth_edges"], st["inv_mass"], factor=-0.27, mask=free_m)
                    for pass_i in range(5):
                        pushed, _cc, _mp = _project_body_collision(
                            st["x"], st["cloth_idx"], st["cloth_tris"], _safe_body, st["clearance_m"], friction=0.0,
                            lining_mask=st["lining_mask"], inv_mass=st["inv_mass"], tri_max_edge=st["tri_max_edge"],
                        )
                        if pass_i == 0 and np.any(pushed):
                            _laplacian_step(st["x"], st["cloth_edges"], st["inv_mass"], factor=0.14, mask=pushed)
                        elif not np.any(pushed):
                            break
                    _finish_body_clearance(
                        st["x"], st["cloth_idx"], st["cloth_edges"], st["inv_mass"], _safe_body, st["clearance_m"],
                    )
                    if idx_s > 0:
                        for sweep_i in range(14):
                            use_cent = sweep_i < 4
                            any_moved = False
                            for prev_i in range(idx_s):
                                inner = states[prev_i]
                                if not len(inner["cloth_tris"]):
                                    continue
                                if prev_i not in final_idx:
                                    final_idx[prev_i] = MeshSurfaceIndex(inner["x"], inner["cloth_tris"])
                                sep = 0.5 * (inner["phys"]["thickness_m"] + st["phys"]["thickness_m"]) + layer_gap_m
                                cl_l, mp_l = project_layer_separation_bsd(st["x"], st["cloth_idx"], st["cloth_tris"], inner["x"], final_idx[prev_i], sep, _safe_body, friction=0.0, include_centroids=use_cent)
                                rec_l = push_outer_over_inner_bsd(st["x"], st["cmask"], st["cloth_tris"], inner["x"], inner["cloth_idx"], sep, _safe_body) if sweep_i < 4 else 0
                                if cl_l > 0 or mp_l > 1e-5 or rec_l > 0:
                                    any_moved = True
                            vn, vnorm, vsd = _safe_body(st["x"][st["cloth_idx"]])
                            vhit = vsd < st["clearance_m"]
                            if np.any(vhit):
                                st["x"][st["cloth_idx"][vhit]] = vn[vhit] + vnorm[vhit] * st["clearance_m"]
                                any_moved = True
                            if (not use_cent) and (not any_moved):
                                break
                if np.any(st["lining_mask"]):
                    _restore_lining_shell_offset(st["x"], st["lining_mask"], st["lining_partner"], st["lining_thick"], _safe_body)
                    ln_idx = np.flatnonzero(st["lining_mask"])
                    ln_n, ln_nm, ln_sd = _safe_body(st["x"][ln_idx])
                    if np.any(ln_hit := ln_sd < 0.0005):
                        st["x"][ln_idx[ln_hit]] = ln_n[ln_hit] + ln_nm[ln_hit] * 0.0010
                    if prism_stats is not None: prism_stats["post_adjusted"] = True
                if st["layer"].rigid_bindings:
                    apply_rigid_islands(st["x"], st["layer"].rigid_bindings)
                    if prism_stats is not None: prism_stats["post_adjusted"] = True
                if st["layer"].rigid_islands:
                    if prism_stats is not None: prism_stats["post_adjusted"] = True
                    _enforce_rigid_island_clearance(st["x"], st["layer"].rigid_islands, _safe_body, st["clearance_m"])
                    for prev_i in range(idx_s):
                        inner = states[prev_i]
                        if prev_i not in final_idx and len(inner["cloth_tris"]):
                            final_idx[prev_i] = MeshSurfaceIndex(inner["x"], inner["cloth_tris"])
                        if prev_i not in final_idx:
                            continue
                        sep_r = 0.5 * (inner["phys"]["thickness_m"] + st["phys"]["thickness_m"]) + layer_gap_m
                        for comp in st["layer"].rigid_islands:
                            if not comp:
                                continue
                            r_idx = np.asarray(comp, dtype=np.int32)
                            for _rpass in range(3):
                                _cl_r, _mp_r, pd_r = measure_inter_layer_penetration_bsd(st["x"][r_idx], final_idx[prev_i], _safe_body)
                                max_pd = float(np.max(pd_r)) if len(pd_r) else 0.0
                                if max_pd <= 1e-4:
                                    break
                                deep = int(np.argmax(pd_r))
                                _rn, r_bn, _rsd = _safe_body(st["x"][r_idx[deep : deep + 1]])
                                st["x"][r_idx] += r_bn[0] * (max_pd + sep_r)
            if not np.all(np.isfinite(st["x"])) or not np.all(np.isfinite(st["x"].astype(np.float32))):
                raise ValueError("Multi-layer cloth simulation produced non-finite coordinates on '%s'" % st["layer"].name)
    finally:
        _close_indices(final_idx)

    post_l_clips, post_l_pens = _measure_all_inter_layer(states, _safe_body)
    total_body_clip = total_layer_clip = 0
    max_body_pen_mm = max_layer_pen_mm = 0.0
    per_layer_receipt, solved_out = [], [None] * len(layers)
    vels_out = ([None] * len(layers)) if return_velocities else None

    for idx_s, st in enumerate(states):
        _nf, _nmf, sdf = _safe_body(st["x"])
        b_clip = int(np.count_nonzero(sdf < -1e-4))
        b_pen_mm = round(float(max(0.0, -float(np.min(sdf)))) * 1000.0, 3) if len(sdf) else 0.0
        total_body_clip, max_body_pen_mm = total_body_clip + b_clip, max(max_body_pen_mm, b_pen_mm)
        l_clip, l_pen_mm = post_l_clips[idx_s], post_l_pens[idx_s]
        total_layer_clip, max_layer_pen_mm = total_layer_clip + l_clip, max(max_layer_pen_mm, l_pen_mm)
        edge_mean, _ = measure_edge_strain(st["x"], st["cloth_edges"], st["rest_lens"])
        pat_mean, pat_max = measure_edge_strain(st["x"], st["cloth_edges"], st["pattern_lens"])
        grain_rec = measure_anisotropic_grain_strain(st["x"], st["cloth_edges"], st["pattern_lens"], uv_coords=st["layer"].uv_coords)
        solved_out[st["orig_idx"]] = st["x"]
        if vels_out is not None:
            vels_out[st["orig_idx"]] = st.get("vel_mps", np.zeros_like(st["x"]))
        per_layer_receipt.append({
            "name": st["layer"].name, "layer_order": int(st["layer"].layer_order), "fabric_preset": st["phys"]["fabric_preset"],
            "gsm": st["phys"]["gsm"], "fabric_overrides": dict(st["layer"].fabric_overrides or {}), "thickness_mm": st["phys"]["thickness_mm"],
            "flexural_rigidity_unm": st["phys"]["flexural_rigidity_unm"], "warp_stiffness_nm": st["phys"]["warp_stiffness_nm"],
            "weft_stiffness_nm": st["phys"]["weft_stiffness_nm"], "damping": st["phys"]["damping"],
            "friction_skin": st["phys"]["friction_skin"], "friction_cloth": st["phys"]["friction_cloth"],
            "pre_body_clipped_verts": st["pre_clip"], "pre_body_penetration_mm": st["pre_pen"],
            "post_body_clipped_verts": b_clip, "post_body_penetration_mm": b_pen_mm,
            "pre_inter_layer_clipped_verts": st["pre_l_clip"], "pre_inter_layer_penetration_mm": st["pre_l_pen"],
            "post_inter_layer_clipped_verts": l_clip, "post_inter_layer_penetration_mm": l_pen_mm,
            "edge_strain_mean": edge_mean, "pattern_strain_mean": pat_mean, "pattern_strain_max": pat_max,
            **grain_rec, "out_of_physical_range": st["phys"]["out_of_physical_range"],
        })
    if not return_velocities and (
        prism_stats is None or prism_stats.get("post_adjusted")
        or any(len(s["layer"].tris) != len(s["cloth_tris"]) or (len(s["x"]) > 0 and len(s["layer"].tris) == 0) for s in states)
    ):
        from .deformable_prism_bridge import verify_multilayer_clearance_native
        dv = verify_multilayer_clearance_native(
            [s["x"] for s in states], [s["layer"].tris for s in states], [int(s["layer"].layer_order) for s in states],
            [s["phys"]["thickness_m"] for s in states], [s["clearance_m"] for s in states], native_bvh, layer_gap_m=layer_gap_m,
        )
        prism_stats = {**(prism_stats or {}), **dv} if dv["ran"] else (dv if prism_stats is None else {**prism_stats, "clearance_verified": False, "status": "UNAVAILABLE"})
    clearance_verified = bool(prism_stats is not None and prism_stats.get("clearance_verified", prism_stats.get("ran", False) and int(prism_stats.get("failed_layers", 0)) == 0))
    receipt = {
        "layers": per_layer_receipt, "substeps_run": substeps_run, "converged": converged, "variant_seed": int(variant_seed),
        "post_body_clipped_verts": total_body_clip, "post_body_penetration_mm": round(max_body_pen_mm, 3),
        "pre_inter_layer_clipped_verts": pre_layer_clip_total, "pre_inter_layer_penetration_mm": pre_layer_pen_max,
        "post_inter_layer_clipped_verts": total_layer_clip, "post_inter_layer_penetration_mm": round(max_layer_pen_mm, 3),
        "self_collision_pairs_resolved": int(self_pairs_total), "self_pairs_truncated": self_pairs_truncated,
        "vt_pairs_resolved": int(vt_pairs), "ee_pairs_resolved": int(ee_pairs), "dat_truncations": int(dat_truncs),
        "proxy_cage_used": False, "out_of_physical_range": any_oob, "physical_warnings": all_warnings,
        "solver_backend": solver_backend, "backend_requested": backend_requested, "clearance_verified": clearance_verified,
    }
    if prism_stats is not None: receipt["prism"] = prism_stats
    if native_fallback_reason: receipt["native_fallback_reason"] = native_fallback_reason
    if vels_out is not None: receipt["layer_velocities"] = vels_out
    return solved_out, receipt
