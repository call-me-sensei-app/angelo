# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare material, rest geometry, tearing, mass and sewing inputs for one solve."""

import numpy as np
from dataclasses import dataclass
from .cloth_fabric_settings import motion_fabric, resolve_garment_fabric
from .ipc_physics_bridge import ipc_detect_solid_interior
from .ipc_physics_materials import MEASURED_IPC_FABRICS, resolve_ipc_fabric, resolve_ipc_solid
from .ipc_geometry import _extract_sharp_tear_seams, _extract_uv_grain
from .ipc_garment import (
    _detect_crease_triangle_mask, _extract_unwelded_pattern_seams, _scale_ipc_fabric_stiffness,
)


@dataclass(slots=True)
class ClothInputs:
    any_separate_start: bool
    crease_triangles_locked: int
    cross_seam_hinges_all: list
    edge_arr: np.ndarray
    eff_fold_mem_req: float
    eff_stiff_scale: float
    fabric_of: np.ndarray
    fabrics_list: list
    grain_arr: np.ndarray | None
    mass_arr: np.ndarray | None
    orig_vert_map: np.ndarray | None
    pin_ids: list
    pin_targets: np.ndarray
    rest_edge_lens: np.ndarray
    rest_verts: np.ndarray
    seam_break: np.ndarray | None
    seam_edges: np.ndarray
    shrink_arr: np.ndarray | None
    solid_fallback_to_sheet: bool
    solid_interior_faces: int
    solid_of: np.ndarray
    solids_list: list
    strut_break: np.ndarray | None
    strut_damping: np.ndarray | None
    strut_edges: np.ndarray | None
    strut_length: np.ndarray | None
    strut_pull: np.ndarray | None
    strut_push: np.ndarray | None
    tailor_summary: dict | None
    tear_edge_keys: list
    times_arr: np.ndarray | None
    tris: np.ndarray
    verts: np.ndarray


def prepare_cloth_inputs(
    *,
    air_damping, bend_m, dens_m, enable_tearing, fabric_overrides, fabric_preset, fold_memory, loose_edges, obj,
    pin_ids, pin_targets, preserve_rest_shape, role_u, shrink_factor, slices, soft_body_preset,
    solid_cell_size_m, solid_overrides, stiff_m, stiffness_scale, tear_strength_nm, tris, verts,
):
    # Build per-object fabric or volumetric Finite-Cell solid specs.
    fabrics_list = []
    solids_list = []
    fabric_of = np.zeros(len(tris), dtype=np.int32)
    solid_of = np.full(len(tris), -1, dtype=np.int32)
    solid_interior_faces = 0
    solid_fallback_to_sheet = False
    crease_triangles_locked = 0
    eff_fold_mem_req = max(0.0, min(1.0, float(fold_memory or 0.0)))
    eff_stiff_scale = max(0.05, min(20.0, float(stiffness_scale if stiffness_scale is not None else 1.0)))

    if role_u == "SOFT_BODY":
        for idx, (t_obj, _v0, _v1, t0_i, t1_i) in enumerate(slices):
            sl_tris = tris[t0_i:t1_i]
            full_mask, _vol, n_full = ipc_detect_solid_interior(verts, sl_tris)
            solid_interior_faces += int(n_full)
            if n_full > 0:
                sol_spec = resolve_ipc_solid(
                    soft_body_preset, cell_size_m=solid_cell_size_m, overrides=solid_overrides,
                )
                sol_idx = len(solids_list)
                solids_list.append(sol_spec)
                # Assign solid index to interior faces; if mesh has mixed open sheet faces alongside
                # a closed solid component, give the open sheet faces a rubber sheet fabric rather than
                # forcing invalid open faces into the solid cell grid.
                if n_full < len(sl_tris):
                    fab_idx = len(fabrics_list)
                    fabrics_list.append(resolve_ipc_fabric("MEASURED_RUBBER", preserve_rest_shape=True, air_damping=air_damping))
                    solid_of[t0_i:t1_i] = np.where(full_mask > 0, sol_idx, -1)
                    fabric_of[t0_i:t1_i] = np.where(full_mask > 0, -1, fab_idx)
                else:
                    solid_of[t0_i:t1_i] = sol_idx
                    fabric_of[t0_i:t1_i] = -1
            else:
                solid_fallback_to_sheet = True
                fab_idx = len(fabrics_list)
                fabrics_list.append(resolve_ipc_fabric("MEASURED_RUBBER", preserve_rest_shape=True, air_damping=air_damping))
                fabric_of[t0_i:t1_i] = fab_idx
        if not fabrics_list and solids_list:
            fabrics_list = []
    else:
        req_fab_u = str(fabric_preset or "").strip().upper()
        for idx, (t_obj, v0_i, v1_i, t0_i, t1_i) in enumerate(slices):
            if req_fab_u in MEASURED_IPC_FABRICS:
                fkey, tuning = req_fab_u, {}
            elif idx == 0:
                fkey, tuning = motion_fabric(t_obj, fabric_preset)
            else:
                fkey, tuning = resolve_garment_fabric(t_obj, fabric_preset, fallback="COTTON_POPLIN")
            if fabric_overrides:
                tuning = dict(tuning)
                tuning.update(fabric_overrides)
            sl_tris_local = tris[t0_i:t1_i] - v0_i
            crease_tri_mask = _detect_crease_triangle_mask(t_obj, sl_tris_local, v1_i - v0_i)
            has_crease_tris = bool(crease_tri_mask is not None and np.any(crease_tri_mask))

            base_fab = resolve_ipc_fabric(
                fkey,
                preserve_rest_shape=bool(preserve_rest_shape or (eff_fold_mem_req > 0.0 and not has_crease_tris)),
                air_damping=air_damping if air_damping is not None else tuning.get("damping"),
                overrides=tuning,
            )
            # Strictly monotonic fold_memory semantics: explicit 0.0 NEVER substitutes 0.55!
            if has_crease_tris and eff_fold_mem_req > 0.0:
                fm = eff_fold_mem_req
                panel_fab = _scale_ipc_fabric_stiffness(
                    base_fab, stiffness_scale=eff_stiff_scale, fold_boost=1.0, keep_rest_folds=bool(preserve_rest_shape),
                )
                crease_fab = _scale_ipc_fabric_stiffness(
                    base_fab, stiffness_scale=eff_stiff_scale, fold_boost=1.0 + 18.0 * fm, keep_rest_folds=True,
                )
                panel_idx = len(fabrics_list)
                fabrics_list.append(panel_fab)
                crease_idx = len(fabrics_list)
                fabrics_list.append(crease_fab)
                fabric_of[t0_i:t1_i] = np.where(crease_tri_mask, crease_idx, panel_idx)
                crease_triangles_locked += int(np.sum(crease_tri_mask))
            else:
                fold_boost = (1.0 + 8.0 * eff_fold_mem_req) if eff_fold_mem_req > 0.0 else 1.0
                fab_spec = _scale_ipc_fabric_stiffness(
                    base_fab,
                    stiffness_scale=eff_stiff_scale,
                    fold_boost=fold_boost,
                    keep_rest_folds=bool(preserve_rest_shape or eff_fold_mem_req > 0.0),
                )
                fab_idx = len(fabrics_list)
                fabrics_list.append(fab_spec)
                fabric_of[t0_i:t1_i] = fab_idx

    # Per-triangle UV grain directions (preserves warp/weft orientation on rotated garments).
    grain_arr = None
    if role_u == "CLOTH" and len(tris) > 0:
        grain_chunks = []
        any_grain = False
        for t_obj, v0_i, v1_i, t0_i, t1_i in slices:
            g_sl = _extract_uv_grain(t_obj, tris[t0_i:t1_i] - v0_i, v1_i - v0_i)
            if g_sl is not None and len(g_sl) == (t1_i - t0_i):
                grain_chunks.append(g_sl)
                any_grain = True
            else:
                grain_chunks.append(np.zeros((t1_i - t0_i, 3), dtype=np.float64))
        if any_grain:
            grain_arr = np.vstack(grain_chunks)

    # Separate immutable flat-pattern rest geometry from deformed starting pose (layered dressing & refinement).
    rest_chunks = []
    any_separate_start = False
    try:
        from .studios.tailor.dressing import resolve_flat_rest_world
        for t_obj, v0_i, v1_i, _t0_i, _t1_i in slices:
            fr = resolve_flat_rest_world(t_obj)
            cur_sl = verts[v0_i:v1_i]
            if fr is not None and len(fr) == len(cur_sl) and float(np.max(np.abs(fr - cur_sl))) > 1e-5:
                rest_chunks.append(fr)
                any_separate_start = True
            else:
                rest_chunks.append(cur_sl)
    except Exception:
        rest_chunks = [verts]
        any_separate_start = False
    rest_verts = np.vstack(rest_chunks) if (any_separate_start and len(rest_chunks) > 0) else verts

    # Map vertex groups (stiffness/bending/density), garment interlining & Tailor allowances/struts -> Physika.
    times_arr = None
    mass_arr = None
    strut_edges = np.zeros((0, 2), dtype=np.int32)
    strut_length = None
    strut_pull = None
    strut_push = None
    strut_damping = None
    strut_break = None
    tailor_summary = {}
    if role_u == "CLOTH" and len(tris) > 0:
        tri_stretch = np.ones(len(tris), dtype=np.float64)
        tri_shear = np.ones(len(tris), dtype=np.float64)
        tri_bend = np.ones(len(tris), dtype=np.float64)
        extra_mass_v = np.zeros(len(verts), dtype=np.float64)
        used_times = False
        used_extra_mass = False
        if stiff_m is not None:
            s_tri = np.mean(stiff_m[tris], axis=1)
            tri_stretch *= s_tri
            tri_shear *= s_tri
            used_times = True
        if bend_m is not None:
            tri_bend *= np.mean(bend_m[tris], axis=1)
            used_times = True
        # Inherit garment interlining reinforcement maps (collars, cuffs, plackets; honor both stiff_mult & stretch_mult).
        try:
            from .garment_interlining import extract_mesh_structure_maps
            for t_obj, v0_i, v1_i, t0_i, t1_i in slices:
                smap = extract_mesh_structure_maps(t_obj, v1_i - v0_i)
                if smap is not None:
                    sl_t = tris[t0_i:t1_i] - v0_i
                    s_mult = smap.get("stretch_mult")
                    if s_mult is None:
                        s_mult = smap.get("stiff_mult")
                    if s_mult is not None and len(s_mult) == (v1_i - v0_i) and bool(np.any(s_mult != 1.0)):
                        tri_stretch[t0_i:t1_i] *= np.mean(s_mult[sl_t], axis=1)
                        tri_shear[t0_i:t1_i] *= np.mean(s_mult[sl_t], axis=1)
                        used_times = True
                    if smap.get("bend_mult") is not None and len(smap["bend_mult"]) == (v1_i - v0_i) and bool(np.any(smap["bend_mult"] != 1.0)):
                        tri_bend[t0_i:t1_i] *= np.mean(smap["bend_mult"][sl_t], axis=1)
                        used_times = True
        except Exception:
            pass
        # Merge Garment Studio Tailor Craft: seam allowances (2/3/4-ply), folded seam ridges, topstitch struts & trim tacks.
        cross_seam_hinges_all = []
        from .studios.tailor.allowance import compile_tailor_ipc_maps
        from .studios.tailor.spec import TAILOR_META_PROP
        st_e_list, st_l_list, st_p_list, st_pu_list, st_d_list, st_b_list = [], [], [], [], [], []
        for t_obj, v0_i, v1_i, t0_i, t1_i in slices:
            has_tailor = bool(t_obj is not None and t_obj.data is not None and TAILOR_META_PROP in t_obj.data)
            sl_t = tris[t0_i:t1_i] - v0_i
            base_rho = float(fabrics_list[max(0, int(fabric_of[t0_i]))]["density"]) if fabrics_list else 0.22
            try:
                tmap = compile_tailor_ipc_maps(t_obj, rest_verts[v0_i:v1_i], sl_t, base_areal_density=base_rho)
            except Exception as exc:
                if has_tailor:
                    raise ValueError(f"Failed to compile Tailor physics maps on {t_obj.name!r}: {exc}") from exc
                continue
            for ua, va, w1, ub, vb, w2, ta_v, tb_v, s_rad, fw in (tmap.get("cross_seam_hinges") or ()):
                cross_seam_hinges_all.append((
                    ua + v0_i, va + v0_i, w1 + v0_i, ub + v0_i, vb + v0_i, w2 + v0_i,
                    tuple(x + v0_i for x in ta_v), tuple(x + v0_i for x in tb_v), s_rad, fw,
                ))
            if tmap.get("signed_rest_verts") is not None and len(tmap["signed_rest_verts"]) == (v1_i - v0_i):
                if rest_verts is verts:
                    rest_verts = verts.copy()
                rest_verts[v0_i:v1_i] = tmap["signed_rest_verts"]
                any_separate_start = True
                scm = tmap.get("signed_crease_mask")
                if scm is not None and len(scm) == (t1_i - t0_i) and np.any(scm) and fabrics_list:
                    fold_fab_cache = {}
                    for lti in np.where(scm)[0]:
                        gti = t0_i + int(lti)
                        old_fi = int(fabric_of[gti])
                        if 0 <= old_fi < len(fabrics_list) and float(fabrics_list[old_fi].get("flat", 1.0)) != 0.0:
                            if old_fi not in fold_fab_cache:
                                nf = dict(fabrics_list[old_fi])
                                nf["flat"] = 0.0
                                fold_fab_cache[old_fi] = len(fabrics_list)
                                fabrics_list.append(nf)
                            fabric_of[gti] = fold_fab_cache[old_fi]
            if tmap.get("stretch_mult") is not None:
                tri_stretch[t0_i:t1_i] *= tmap["stretch_mult"]
                used_times = True
            if tmap.get("shear_mult") is not None:
                tri_shear[t0_i:t1_i] *= tmap["shear_mult"]
                used_times = True
            if tmap.get("bend_mult") is not None:
                tri_bend[t0_i:t1_i] *= tmap["bend_mult"]
                used_times = True
            if tmap.get("extra_mass_kg") is not None:
                extra_mass_v[v0_i:v1_i] += tmap["extra_mass_kg"]
                used_extra_mass = True
            if tmap.get("struts") is not None and len(tmap["struts"]) > 0:
                st_e_list.append(tmap["struts"] + v0_i)
                st_l_list.append(tmap["strut_length"])
                st_p_list.append(tmap["strut_pull"])
                st_pu_list.append(tmap["strut_push"])
                st_d_list.append(tmap["strut_damping"])
                sb_chunk = tmap.get("strut_break")
                if sb_chunk is None:
                    sb_chunk = np.zeros(len(tmap["struts"]), dtype=np.float64)
                st_b_list.append(sb_chunk)
            ts = tmap.get("summary") or {}
            if any(int(ts.get(k, 0)) > 0 for k in ("allowance_rules", "fold_hinge_struts", "topstitch_struts", "trim_tacks")):
                tailor_summary[t_obj.name] = ts
        if st_e_list:
            strut_edges = np.vstack(st_e_list).astype(np.int32)
            strut_length = np.concatenate(st_l_list).astype(np.float64)
            strut_pull = np.concatenate(st_p_list).astype(np.float64)
            strut_push = np.concatenate(st_pu_list).astype(np.float64)
            strut_damping = np.concatenate(st_d_list).astype(np.float64)
            sb_all = np.concatenate(st_b_list).astype(np.float64)
            strut_break = sb_all if np.any(sb_all > 0.0) else None
        if used_times:
            times_arr = np.column_stack((tri_stretch, tri_shear, tri_bend)).astype(np.float64)

        if (dens_m is not None or used_extra_mass) and fabrics_list:
            # Physika solver.cpp:631,678 ALWAYS computes base fabric mass v_mass and ADDS s.mass on top!
            # Therefore pass ONLY the non-negative delta/extra mass (trim tacks, allowance plies, density_group delta)
            # so IPC total vertex mass == v_mass + extra_mass_v (never double-counted 2*v_mass + extra!).
            p0, p1, p2 = rest_verts[tris[:, 0]], rest_verts[tris[:, 1]], rest_verts[tris[:, 2]]
            tri_area = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
            fab_dens = np.array([float(fabrics_list[max(0, int(fi))]["density"]) for fi in fabric_of], dtype=np.float64)
            tri_mass = tri_area * fab_dens
            v_mass = np.zeros(len(verts), dtype=np.float64)
            np.add.at(v_mass, tris[:, 0], tri_mass / 3.0)
            np.add.at(v_mass, tris[:, 1], tri_mass / 3.0)
            np.add.at(v_mass, tris[:, 2], tri_mass / 3.0)
            delta_dens = (v_mass * (dens_m - 1.0)) if dens_m is not None else 0.0
            extra_total = np.maximum(0.0, delta_dens + extra_mass_v)
            if np.any(extra_total > 0.0):
                mass_arr = extra_total

    shrink_arr = None
    if role_u == "CLOTH" and abs(float(shrink_factor or 0.0)) > 1e-6:
        # Blender shrink_min in [-1, 1] -> Physika rest length scale (1.0 - shrink_factor).
        s_val = max(0.25, min(2.0, 1.0 - float(shrink_factor)))
        shrink_arr = np.full(len(tris), s_val, dtype=np.float64)

    # Optional sharp-edge tearing on single-object cloth + per-object deduplicated sewing constraints.
    eff_loose = _extract_unwelded_pattern_seams(slices, loose_edges) if role_u == "CLOTH" else list(loose_edges)
    seam_edges = np.asarray(eff_loose, dtype=np.int32).reshape(-1, 2) if len(eff_loose) else np.zeros((0, 2), dtype=np.int32)
    seam_break = None
    orig_vert_map = None
    tear_edge_keys = []
    if role_u == "CLOTH" and enable_tearing and len(slices) == 1:
        eff_tear = float(tear_strength_nm) if float(tear_strength_nm or 0.0) > 0.0 else 40.0
        t_v, t_t, tear_seams, tear_breaks, orig_vert_map, tear_edge_keys = _extract_sharp_tear_seams(
            obj, verts, tris, eff_tear,
        )
        if orig_vert_map is not None and len(tear_seams) > 0:
            # Remap per-triangle fabric_of, grain_arr, times_arr & shrink_arr cleanly onto split triangles!
            orig_tri_lut = {}
            for old_ti, ot in enumerate(tris):
                key = tuple(sorted((int(ot[0]), int(ot[1]), int(ot[2]))))
                orig_tri_lut[key] = old_ti
            new_fab_of = np.zeros(len(t_t), dtype=np.int32)
            new_grain = np.zeros((len(t_t), 3), dtype=np.float64) if grain_arr is not None else None
            new_times = np.ones((len(t_t), 3), dtype=np.float64) if times_arr is not None else None
            new_shrink = np.ones(len(t_t), dtype=np.float64) if shrink_arr is not None else None
            for new_ti, nt in enumerate(t_t):
                key = tuple(sorted((int(orig_vert_map[nt[0]]), int(orig_vert_map[nt[1]]), int(orig_vert_map[nt[2]]))))
                src_ti = orig_tri_lut.get(key, 0)
                new_fab_of[new_ti] = fabric_of[src_ti]
                if new_grain is not None:
                    new_grain[new_ti] = grain_arr[src_ti]
                if new_times is not None:
                    new_times[new_ti] = times_arr[src_ti]
                if new_shrink is not None:
                    new_shrink[new_ti] = shrink_arr[src_ti]
            verts, tris = t_v, t_t
            fabric_of = new_fab_of
            solid_of = np.full(len(tris), -1, dtype=np.int32)
            grain_arr = new_grain
            times_arr = new_times
            mass_arr = None
            shrink_arr = new_shrink
            pin_set = set(int(i) for i in pin_ids)
            pin_ids = [ni for ni, oi in enumerate(orig_vert_map) if int(oi) in pin_set]
            pin_targets = verts.copy()
            # Preserve existing loose sewing edges remapped into split indices alongside sharp tear seams.
            if len(seam_edges) > 0:
                first_of = {}
                for ni, oi in enumerate(orig_vert_map):
                    first_of.setdefault(int(oi), int(ni))
                remapped = np.array([[first_of[int(a)], first_of[int(b)]] for a, b in seam_edges if int(a) in first_of and int(b) in first_of], dtype=np.int32).reshape(-1, 2)
                if len(remapped) > 0:
                    seam_edges = np.vstack([tear_seams, remapped])
                    seam_break = np.concatenate([tear_breaks, np.zeros(len(remapped), dtype=np.float64)])
                else:
                    seam_edges = tear_seams
                    seam_break = tear_breaks
            else:
                seam_edges = tear_seams
                seam_break = tear_breaks
        elif len(seam_edges) > 0 and float(tear_strength_nm or 0.0) > 0.0:
            seam_break = np.full(len(seam_edges), float(tear_strength_nm), dtype=np.float64)
    elif len(seam_edges) > 0 and enable_tearing and float(tear_strength_nm or 0.0) > 0.0:
        seam_break = np.full(len(seam_edges), float(tear_strength_nm), dtype=np.float64)

    # Build rest edge lengths for real stretch telemetry.
    e_pairs = set()
    for a, b, c in tris:
        a, b, c = int(a), int(b), int(c)
        e_pairs.add((a, b) if a < b else (b, a))
        e_pairs.add((b, c) if b < c else (c, b))
        e_pairs.add((a, c) if a < c else (c, a))
    edge_arr = np.asarray(sorted(e_pairs), dtype=np.int32).reshape(-1, 2) if e_pairs else np.zeros((0, 2), dtype=np.int32)
    rest_edge_lens = (
        np.linalg.norm(verts[edge_arr[:, 0]] - verts[edge_arr[:, 1]], axis=1)
        if len(edge_arr) > 0 else np.zeros(0, dtype=np.float64)
    )
    return ClothInputs(
        any_separate_start=any_separate_start, crease_triangles_locked=crease_triangles_locked,
        cross_seam_hinges_all=cross_seam_hinges_all, edge_arr=edge_arr, eff_fold_mem_req=eff_fold_mem_req,
        eff_stiff_scale=eff_stiff_scale, fabric_of=fabric_of, fabrics_list=fabrics_list, grain_arr=grain_arr,
        mass_arr=mass_arr, orig_vert_map=orig_vert_map, pin_ids=pin_ids, pin_targets=pin_targets,
        rest_edge_lens=rest_edge_lens, rest_verts=rest_verts, seam_break=seam_break, seam_edges=seam_edges,
        shrink_arr=shrink_arr, solid_fallback_to_sheet=solid_fallback_to_sheet,
        solid_interior_faces=solid_interior_faces, solid_of=solid_of, solids_list=solids_list,
        strut_break=strut_break, strut_damping=strut_damping, strut_edges=strut_edges,
        strut_length=strut_length, strut_pull=strut_pull, strut_push=strut_push, tailor_summary=tailor_summary,
        tear_edge_keys=tear_edge_keys, times_arr=times_arr, tris=tris, verts=verts,
    )
