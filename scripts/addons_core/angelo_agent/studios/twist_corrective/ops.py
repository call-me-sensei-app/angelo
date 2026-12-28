# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3.1 dispatcher for ``twist_corrective_ops`` (Limb Twist Ramp & Game-Ready Corrective Bones)."""

from __future__ import annotations

import math
import time

import bpy

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .correctives import ALL_ANATOMICAL_PRESETS, build_corrective_bones, remove_twist_and_correctives, snapshot_mesh_weights
from .drivers import audit_native_drivers, bake_twist_and_correctives, install_twist_drivers, probe_twist_chain
from .hierarchy import (
    TAG_ROLE,
    build_twist_bones,
    compute_body_frame,
    detect_stale_and_donor_warnings,
    discover_limbs,
    find_skinned_meshes,
    read_bone_meta,
    resolve_armature_and_meshes,
    resolve_twist_mode,
    safe_role_map,
)
from .metrics import audit_game_rig_hierarchy, audit_mesh_influences, run_deform_validation
from .ramp_math import (
    chain_aware_cap_weights,
    eval_partition_basis,
    node_positions,
    predicted_radius_retention,
    recommended_twist_count,
    solve_anisotropic_harmonic_u,
    v_dot,
    v_len,
    v_scale,
    v_sub,
)
from .spec import TWIST_CORRECTIVE_SCHEMA

_ALLOWED_KEYS = frozenset(TWIST_CORRECTIVE_SCHEMA["properties"].keys())


def apply_twist_weight_ramp_to_mesh(
    mesh_obj,
    arm_obj,
    seg_bone_name,
    node_names,
    node_ts,
    *,
    basis="LINEAR",
    ramp_mode="FULL",
    anisotropy=6.0,
    ring_snap=False,
    solver="AUTO",
    max_iterations=400,
    tolerance=1e-6,
    max_influences=4,
    snapshot_for_adopt=False,
):
    """Redistribute skin weights along ``node_names`` using anisotropic harmonic coil-spring scalar ``u``.

    Preserves each vertex's total limb share ``S_F(v)`` so adjacent joint blends (elbow, wrist, shoulder, hip)
    stay 100% untouched, and applies chain-aware ``max_influences`` capping.
    """
    mesh = mesh_obj.data
    n_verts = len(mesh.vertices)
    if n_verts == 0 or len(node_names) < 2:
        return {"mesh": mesh_obj.name, "vertices_updated": 0, "converged": True, "solver_used": "NONE"}

    seg_b = arm_obj.data.bones[seg_bone_name]
    head = tuple(seg_b.head_local)
    tail = tuple(seg_b.tail_local)
    to_arm = arm_obj.matrix_world.inverted_safe() @ mesh_obj.matrix_world
    verts_arm = [tuple(to_arm @ v.co) for v in mesh.vertices]
    edges = [(e.vertices[0], e.vertices[1]) for e in mesh.edges]
    n_polys = len(mesh.polygons)
    quad_ratio = (sum(1 for p in mesh.polygons if p.loop_total == 4) / float(n_polys)) if n_polys > 0 else 0.0

    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    # Ensure all target chain vertex groups exist
    for bn in node_names:
        if mesh_obj.vertex_groups.get(bn) is None:
            mesh_obj.vertex_groups.new(name=bn)
    dg = {g.index: g.name for g in mesh_obj.vertex_groups if g.name in deform}
    name_to_vg = {g.name: g for g in mesh_obj.vertex_groups if g.name in deform}
    # P0 #2: Include seg_bone_name in source_set so BOTH mode (where node_names == twist children only)
    # transfers the segment's weight cleanly onto the twist children and zeroes seg_bone_name inside the span!
    source_set = set(node_names) | {seg_bone_name}

    # Read deform weights per vertex and identify limb patch S_F(v) > 0.02
    vw = []
    region_ids = []
    shares = {}
    for v in mesh.vertices:
        row = {dg[g.group]: float(g.weight) for g in v.groups if g.group in dg and g.weight > 1e-7}
        vw.append(row)
        sf = sum(row.get(bn, 0.0) for bn in source_set)
        if sf > 0.02:
            region_ids.append(v.index)
            shares[v.index] = sf

    if not region_ids:
        return {"mesh": mesh_obj.name, "vertices_updated": 0, "converged": True, "solver_used": "EMPTY_REGION"}

    # P1 #9: Snapshot full pre-op deform weights for every vertex about to be written (BOTH BUILD and ADOPT!)
    snapshot_mesh_weights(mesh_obj, arm_obj, vertex_indices=region_ids)

    sol = solve_anisotropic_harmonic_u(
        verts_arm, edges, head, tail, region_ids,
        anisotropy=anisotropy, solver=solver, max_iterations=max_iterations,
        tolerance=tolerance, ring_snap=ring_snap, quad_ratio=quad_ratio,
    )
    u_map = sol["u_by_vertex"]

    # Determine SEAM half-width if ramp_mode == SEAM (Rigify B-bones: narrow blend across segment boundary)
    seam_hw = None
    if str(ramp_mode or "FULL").upper() == "SEAM":
        # Estimate median axial ring spacing from region edges
        seg_vec = v_sub(tail, head)
        seg_l = max(v_len(seg_vec), 1e-6)
        d_hat = v_scale(seg_vec, 1.0 / seg_l)
        reg_set = set(region_ids)
        axial_steps = []
        for a, b in edges:
            if a in reg_set and b in reg_set:
                da = abs(v_dot(v_sub(verts_arm[b], verts_arm[a]), d_hat)) / seg_l
                if 0.005 < da < 0.35:
                    axial_steps.append(da)
        axial_steps.sort()
        med_step = axial_steps[len(axial_steps) // 2] if axial_steps else 0.05
        seam_hw = max(0.025, min(0.12, 0.65 * med_step))

    end_nodes = (node_names[0], node_names[-1])
    updated = 0
    for vi in region_ids:
        uv = u_map.get(vi)
        if uv is None:
            continue
        sf = shares[vi]
        row = dict(vw[vi])
        for bn in source_set:
            row.pop(bn, None)
        basis_pairs = eval_partition_basis(uv, node_ts, basis=basis, seam_half_width=seam_hw)
        for idx, bw in basis_pairs:
            bn = node_names[idx]
            w_val = sf * bw
            if w_val > 1e-7:
                row[bn] = row.get(bn, 0.0) + w_val
        capped = chain_aware_cap_weights(
            row, chains=(node_names,), max_influences=max_influences, protected=end_nodes,
        )
        # Write back only deform groups for vertex vi (copy integer group IDs BEFORE mutating C MDeformWeight array!)
        cur_gids = [g.group for g in mesh.vertices[vi].groups]
        for gid in cur_gids:
            bn = dg.get(gid)
            if bn is not None and bn not in capped:
                name_to_vg[bn].remove([vi])
        for bn, w in capped.items():
            name_to_vg[bn].add([vi], float(w), "REPLACE")
        updated += 1

    return {
        "mesh": mesh_obj.name,
        "vertices_updated": updated,
        "converged": sol["converged"],
        "iterations": sol["iterations"],
        "residual": round(float(sol["residual"]), 7),
        "solver_used": sol["solver_used"],
        "harmonic_components": sol["harmonic_components"],
        "fallback_components": sol["fallback_components"],
        "welded_pairs": sol["welded_pairs"],
        "ramp_mode": "SEAM" if seam_hw is not None else "FULL",
    }


def _enforce_monotonic_ts(ts, n):
    """Ensure ``node_ts`` is strictly non-decreasing within [0, 1]; fall back to uniform if degenerate."""
    if len(ts) != n or n < 2:
        return [i / float(max(1, n - 1)) for i in range(n)]
    if ts[-1] - ts[0] < 0.05:
        return [i / float(n - 1) for i in range(n)]
    out = [max(0.0, min(1.0, float(ts[0])))]
    for v in ts[1:]:
        vf = max(0.0, min(1.0, float(v)))
        if vf < out[-1]:
            return [i / float(n - 1) for i in range(n)]
        out.append(vf)
    return out


def _resolve_node_ts_for_existing(view_layer, arm_obj, entry, ramp_mode="FULL"):
    """Determine twist node positions ``node_ts`` for an existing twist chain (Rigify SEAM midpoints, probe, or projections)."""
    existing = entry["existing"]
    chain = existing["bones"]
    seg_name = entry["segment_bone"]
    n = len(chain)
    if n < 2:
        return [0.0]

    # Prefer stored metadata `t` for Angelo-tagged chains
    if existing.get("tagged"):
        mode = existing.get("mode", "DISTAL")
        ts = []
        for bn in chain:
            meta = read_bone_meta(arm_obj.data.bones.get(bn))
            if meta is not None and "t" in meta:
                ts.append(float(meta["t"]))
            else:
                ts.append(0.0 if mode == "DISTAL" else 1.0)
        return _enforce_monotonic_ts(ts, n)

    # Rigify DEF chain: SEAM mode uses exact projected segment midpoints (matching rig_auto_twist_ramp);
    # FULL mode measures live twist fractions with bone-head fallback.
    if existing.get("kind") == "RIGIFY_DEF":
        if str(ramp_mode or "FULL").upper() == "SEAM":
            h0 = arm_obj.data.bones[chain[0]].head_local
            t1 = arm_obj.data.bones[chain[-1]].tail_local
            seg_v = t1 - h0
            seg_l2 = float(seg_v.dot(seg_v))
            if seg_l2 > 1e-12:
                mids = []
                for bn in chain:
                    b = arm_obj.data.bones[bn]
                    mid = 0.5 * (b.head_local + b.tail_local)
                    mids.append(max(0.0, min(1.0, float((mid - h0).dot(seg_v) / seg_l2))))
                return _enforce_monotonic_ts(mids, n)
            return [(i + 0.5) / float(n) for i in range(n)]
        src = entry.get("org_child_bone") or entry.get("child_bone") or entry.get("org_segment_bone")
        if entry["limb"] in ("UPPER_ARM", "THIGH"):
            src = entry.get("org_segment_bone") or seg_name
        probe = probe_twist_chain(view_layer, arm_obj, src, chain, probe_deg=60.0) if src else {"ok": False}
        if probe.get("ok"):
            fracs = [float(probe["fractions"].get(bn, i / float(n - 1))) for i, bn in enumerate(chain)]
            if fracs[-1] > fracs[0] + 0.05:
                lo, hi = fracs[0], fracs[-1]
                return _enforce_monotonic_ts([round((f - lo) / (hi - lo), 4) for f in fracs], n)
        return [i / float(n - 1) for i in range(n)]

    # Generic existing children: project head_local along segment axis
    seg_b = arm_obj.data.bones[seg_name]
    axis = seg_b.tail_local - seg_b.head_local
    alen = max(axis.length, 1e-6)
    d_hat = axis / alen
    ts = []
    for bn in chain:
        b = arm_obj.data.bones[bn]
        t_proj = float((b.head_local - seg_b.head_local).dot(d_hat) / alen)
        ts.append(max(0.0, min(1.0, t_proj)))
    return _enforce_monotonic_ts(ts, n)


def apply_twist_corrective_ops(context, operation):
    """Execute ``twist_corrective_ops`` live inside Blender 5.3.1."""
    t0 = time.perf_counter()
    p = dict(operation.get("parameters") or {})
    op = str(p.get("operation") or "INSPECT").upper()
    err = validate_allowed_keys(p, _ALLOWED_KEYS, "twist_corrective_ops", op)
    if err is not None:
        return err

    scene = getattr(context, "scene", None) or bpy.context.scene
    view_layer = getattr(context, "view_layer", None) or bpy.context.view_layer
    arm_obj, meshes = resolve_armature_and_meshes(context, p.get("armature"), p.get("meshes") or ())
    if arm_obj is None:
        return make_error_receipt(
            "twist_corrective_ops", "MISSING_ARMATURE",
            "No armature found; select or specify an armature.", field="armature",
        )

    limbs_req = list(p["limbs"]) if p.get("limbs") else (["ALL"] if op == "INSPECT" else ["FOREARM"])
    sides_req = list(p.get("sides") or ("BOTH",))
    design_twist = float(p.get("design_twist_deg", 80.0))
    rad_ret = float(p.get("radius_retention", 0.97))
    rec_n = recommended_twist_count(design_twist, rad_ret)
    twist_count = int(p["twist_count"]) if p.get("twist_count") is not None else rec_n
    twist_mode_req = str(p.get("twist_mode") or "AUTO").upper()
    basis = str(p.get("basis") or "LINEAR").upper()
    ramp_mode_req = str(p.get("ramp_mode") or "AUTO").upper()
    anisotropy = float(p.get("anisotropy", 6.0))
    ring_snap = bool(p.get("ring_snap", False))
    adopt_existing = bool(p.get("adopt_existing", True))
    overwrite_keyed = bool(p.get("overwrite_keyed_drivers", False))
    solver = str(p.get("solver") or "AUTO").upper()
    max_iter = int(p.get("max_iterations", 400))
    tol = float(p.get("tolerance", 1e-6))
    max_inf = int(p.get("max_influences", 4))
    naming = str(p.get("naming") or "AUTO").upper()
    engine = str(p.get("engine") or "UE5").upper()

    def _elapsed():
        return round((time.perf_counter() - t0) * 1000.0, 2)

    mutated_any = False
    try:
        if op == "INSPECT":
            roles = safe_role_map(arm_obj)
            body_frame = compute_body_frame(arm_obj, roles)
            limbs_info = discover_limbs(arm_obj, limbs=limbs_req or ("ALL",), sides=sides_req)
            warnings, stale, donor_euler, donor_sk = detect_stale_and_donor_warnings(arm_obj, meshes)
            if body_frame.get("swapped_lr"):
                warnings.append("L/R bone labels appear swapped relative to foot/toe facing.")
            inf_audits = [audit_mesh_influences(m, arm_obj, max_influences=max_inf) for m in meshes]
            tagged_correctives = [b.name for b in arm_obj.data.bones if b.get(TAG_ROLE) == "corrective"]
            tagged_twists = [b.name for b in arm_obj.data.bones if b.get(TAG_ROLE) == "twist"]
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={
                    "armature": arm_obj.name,
                    "meshes": [m.name for m in meshes],
                    "roles_detected": len(roles),
                    "limbs": [
                        {
                            "limb": e["limb"], "side": e["side"], "segment": e["segment_bone"],
                            "child": e["child_bone"], "existing_kind": e["existing"]["kind"],
                            "chain_bones": e["existing"]["bones"], "has_bbones": e["existing"]["has_bbones"],
                            "recommended_mode": resolve_twist_mode(arm_obj, e, twist_mode_req),
                        }
                        for e in limbs_info
                    ],
                    "recommended_twist_count": rec_n,
                    "predicted_radius_retention": round(predicted_radius_retention(design_twist, twist_count), 4),
                    "tagged_twist_bones": tagged_twists,
                    "tagged_corrective_bones": tagged_correctives,
                    "donor_euler_helpers": donor_euler,
                    "donor_shape_keys": donor_sk,
                    "stale_bones": stale,
                    "influences": inf_audits,
                },
                warnings=warnings,
                scene_changed=False, undo_steps=0, elapsed_ms=_elapsed(),
            )

        if op == "DIAGNOSE":
            diag = run_deform_validation(
                context, arm_obj, meshes,
                limbs=limbs_req, sides=sides_req, design_twist_deg=design_twist,
                max_influences=max_inf, engine=engine,
            )
            diag["recommended_twist_count"] = rec_n
            diag["predicted_radius_retention"] = round(predicted_radius_retention(design_twist, twist_count), 4)
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured=diag,
                warnings=diag.get("warnings", ()),
                scene_changed=False, undo_steps=0, elapsed_ms=_elapsed(),
            )

        if op == "PLAN":
            limbs_info = discover_limbs(arm_obj, limbs=limbs_req, sides=sides_req)
            planned_limbs = []
            for e in limbs_info:
                mode = resolve_twist_mode(arm_obj, e, twist_mode_req)
                all_ts, child_ts = node_positions(twist_count, mode)
                will_adopt = adopt_existing and e["existing"]["kind"] in ("RIGIFY_DEF", "EXISTING_CHILDREN")
                planned_limbs.append({
                    "limb": e["limb"], "side": e["side"], "segment": e["segment_bone"],
                    "action": "ADOPT" if will_adopt else "BUILD",
                    "mode": mode, "twist_count": len(e["existing"]["bones"]) - 1 if will_adopt else twist_count,
                    "node_ts": list(all_ts), "predicted_radius_retention": round(predicted_radius_retention(design_twist, twist_count), 4),
                })
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={
                    "armature": arm_obj.name, "meshes": [m.name for m in meshes],
                    "planned_limbs": planned_limbs,
                    "planned_presets": list(p.get("presets") or ()),
                    "basis": basis, "anisotropy": anisotropy, "max_influences": max_inf,
                },
                scene_changed=False, undo_steps=0, elapsed_ms=_elapsed(),
            )

        if op in ("BUILD_TWIST", "ADOPT_TWIST"):
            limbs_info = discover_limbs(arm_obj, limbs=limbs_req, sides=sides_req)
            if not limbs_info:
                return make_error_receipt(
                    "twist_corrective_ops", "NO_LIMBS",
                    f"No matching limbs ({limbs_req}) found on armature {arm_obj.name!r}.", field="limbs",
                )
            # P1 #3: All-or-nothing preflight pass BEFORE mutating any bone or weight group
            plan_steps = []
            for entry in limbs_info:
                existing = entry["existing"]
                use_adopt = (op == "ADOPT_TWIST") or (adopt_existing and existing["kind"] in ("RIGIFY_DEF", "EXISTING_CHILDREN"))
                if not (use_adopt and len(existing["bones"]) >= 2):
                    if existing["kind"] == "RIGIFY_DEF":
                        return make_error_receipt(
                            "twist_corrective_ops", "RIGIFY_ADOPT_REQUIRED",
                            f"Rigify DEF chain {existing['bones']} is owned by Rigify constraints; use adopt_existing=True or ADOPT_TWIST.",
                        )
                plan_steps.append((entry, use_adopt))

            all_skinned = list(meshes)
            seen_m = {m.name for m in all_skinned}
            for m in find_skinned_meshes(scene, arm_obj):
                if m.name not in seen_m:
                    all_skinned.append(m)
                    seen_m.add(m.name)

            results = []
            warnings = []
            probes_ok = True
            arm_mutated = False
            for entry, use_adopt in plan_steps:
                existing = entry["existing"]
                if existing.get("donor_euler_helpers"):
                    warnings.append(
                        f"Skipped Euler-driven donor helper(s) on {entry['segment_bone']}: {existing['donor_euler_helpers']}"
                    )
                if use_adopt and len(existing["bones"]) >= 2:
                    node_names = list(existing["bones"])
                    eff_ramp = ("SEAM" if existing.get("has_bbones") else "FULL") if ramp_mode_req == "AUTO" else ramp_mode_req
                    node_ts = _resolve_node_ts_for_existing(view_layer, arm_obj, entry, ramp_mode=eff_ramp)
                    drv_res = {"installed": [], "skipped_keyed": [], "note": "adopted_weights_only"}
                    if meshes:
                        mutated_any = True
                    mesh_res = [
                        apply_twist_weight_ramp_to_mesh(
                            mobj, arm_obj, entry["segment_bone"], node_names, node_ts,
                            basis=basis, ramp_mode=eff_ramp, anisotropy=anisotropy, ring_snap=ring_snap,
                            solver=solver, max_iterations=max_iter, tolerance=tol,
                            max_influences=max_inf, snapshot_for_adopt=True,
                        )
                        for mobj in meshes
                    ]
                    for mr in mesh_res:
                        if not mr.get("converged", True):
                            warnings.append(f"Harmonic solver did not converge on {mr['mesh']}/{entry['segment_bone']} (res={mr.get('residual')})")
                    results.append({
                        "limb": entry["limb"], "side": entry["side"], "segment": entry["segment_bone"],
                        "action": "ADOPTED", "node_names": node_names, "node_ts": node_ts,
                        "drivers": drv_res, "meshes": mesh_res,
                    })
                else:
                    mode = resolve_twist_mode(arm_obj, entry, twist_mode_req)
                    mutated_any = True
                    arm_mutated = True
                    binfo = build_twist_bones(
                        view_layer, arm_obj, entry, twist_count, mode, naming=naming,
                        all_skinned_meshes=all_skinned,
                    )
                    drv_res = install_twist_drivers(arm_obj, binfo, overwrite_keyed=overwrite_keyed)
                    if drv_res.get("skipped_keyed"):
                        warnings.append(
                            f"Skipped keyed driver(s) on {entry['segment_bone']}: {drv_res['skipped_keyed']} "
                            "(pass overwrite_keyed_drivers=True to replace)"
                        )
                    src_probe = entry["child_bone"] if (mode in ("DISTAL", "BOTH") and entry.get("child_bone")) else entry["segment_bone"]
                    probe = (
                        probe_twist_chain(
                            view_layer, arm_obj, src_probe, binfo["node_names"],
                            probe_deg=60.0, segment_bone_name=entry["segment_bone"],
                        )
                        if src_probe else {"ok": True}
                    )
                    if not probe.get("ok", True):
                        probes_ok = False
                        warnings.append(
                            f"Twist driver probe failed on {entry['segment_bone']} (source={src_probe}, fractions={probe.get('fractions')})"
                        )
                    probe_prox = None
                    if mode == "BOTH" and entry.get("child_bone") and entry["segment_bone"] in arm_obj.pose.bones:
                        probe_prox = probe_twist_chain(
                            view_layer, arm_obj, entry["segment_bone"], binfo["node_names"],
                            probe_deg=60.0, segment_bone_name=entry["segment_bone"],
                        )
                        if not probe_prox.get("ok", True):
                            probes_ok = False
                            warnings.append(
                                f"Proximal twist driver probe failed on {entry['segment_bone']} "
                                f"(fractions={probe_prox.get('fractions')})"
                            )
                    eff_ramp = "FULL" if ramp_mode_req == "AUTO" else ramp_mode_req
                    mesh_res = [
                        apply_twist_weight_ramp_to_mesh(
                            mobj, arm_obj, entry["segment_bone"], binfo["node_names"], binfo["node_ts"],
                            basis=basis, ramp_mode=eff_ramp, anisotropy=anisotropy, ring_snap=ring_snap,
                            solver=solver, max_iterations=max_iter, tolerance=tol,
                            max_influences=max_inf, snapshot_for_adopt=False,
                        )
                        for mobj in meshes
                    ]
                    for mr in mesh_res:
                        if not mr.get("converged", True):
                            warnings.append(f"Harmonic solver did not converge on {mr['mesh']}/{entry['segment_bone']} (res={mr.get('residual')})")
                    limb_entry = {
                        "limb": entry["limb"], "side": entry["side"], "segment": entry["segment_bone"],
                        "action": "BUILT", "mode": mode, "node_names": binfo["node_names"],
                        "node_ts": binfo["node_ts"], "reader_bone": binfo["reader_bone"],
                        "stale_bones_cleaned": binfo.get("stale_bones", []),
                        "retargeted_correctives": binfo.get("retargeted_correctives", []),
                        "drivers": drv_res, "probe": probe, "meshes": mesh_res,
                    }
                    if probe_prox is not None:
                        limb_entry["probe_proximal"] = probe_prox
                    results.append(limb_entry)
            changed_objs = ([arm_obj.name] if arm_mutated else []) + [m.name for m in (all_skinned if arm_mutated else meshes)]
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={
                    "armature": arm_obj.name, "limbs": results,
                    "probes_ok": bool(probes_ok),
                    "predicted_radius_retention": round(predicted_radius_retention(design_twist, twist_count), 4),
                    "native_drivers": audit_native_drivers(arm_obj),
                },
                changed=changed_objs, warnings=warnings, elapsed_ms=_elapsed(),
            )

        if op == "SMOOTH_RAMP":
            limbs_info = discover_limbs(arm_obj, limbs=limbs_req, sides=sides_req)
            results = []
            warnings = []
            for entry in limbs_info:
                existing = entry["existing"]
                if len(existing["bones"]) < 2:
                    continue
                node_names = list(existing["bones"])
                eff_ramp = ("SEAM" if existing.get("has_bbones") else "FULL") if ramp_mode_req == "AUTO" else ramp_mode_req
                node_ts = _resolve_node_ts_for_existing(view_layer, arm_obj, entry, ramp_mode=eff_ramp)
                snap = not bool(existing.get("tagged"))
                if meshes:
                    mutated_any = True
                mesh_res = [
                    apply_twist_weight_ramp_to_mesh(
                        mobj, arm_obj, entry["segment_bone"], node_names, node_ts,
                        basis=basis, ramp_mode=eff_ramp, anisotropy=anisotropy, ring_snap=ring_snap,
                        solver=solver, max_iterations=max_iter, tolerance=tol,
                        max_influences=max_inf, snapshot_for_adopt=snap,
                    )
                    for mobj in meshes
                ]
                for mr in mesh_res:
                    if not mr.get("converged", True):
                        warnings.append(f"Harmonic solver did not converge on {mr['mesh']}/{entry['segment_bone']} (res={mr.get('residual')})")
                results.append({
                    "limb": entry["limb"], "side": entry["side"], "segment": entry["segment_bone"],
                    "node_names": node_names, "node_ts": node_ts, "ramp_mode": eff_ramp, "meshes": mesh_res,
                })
            if not results:
                return make_error_receipt(
                    "twist_corrective_ops", "NO_TWIST_CHAINS",
                    "No multi-bone twist chains found to ramp. Run BUILD_TWIST first.",
                )
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={"armature": arm_obj.name, "limbs": results},
                changed=[m.name for m in meshes], warnings=warnings, elapsed_ms=_elapsed(),
            )

        if op == "BUILD_CORRECTIVES":
            presets = list(p.get("presets") or ("FULL_BODY",))
            strength = float(p.get("strength", 1.0))
            mutated_any = True
            built, build_warns = build_corrective_bones(
                view_layer, arm_obj, meshes,
                presets=presets, sides=sides_req, strength=strength,
                max_influences=max_inf, naming=naming, custom=p.get("custom"),
            )
            warnings, _st, _de, _sk = detect_stale_and_donor_warnings(arm_obj, meshes)
            warnings = list(warnings) + list(build_warns)
            if not meshes:
                warnings.append("No bound meshes found; built corrective bones and drivers only (0 vertices carved).")
            probes_ok = True
            for item in built:
                pr = item.get("probe") or {}
                if not pr.get("rest_identity_ok", True):
                    probes_ok = False
                    warnings.append(f"Corrective {item['bone']!r} failed rest-identity probe (rest_loc_y={pr.get('rest_loc_y')})")
                if not pr.get("trigger_fires_ok", True):
                    probes_ok = False
                    warnings.append(f"Corrective {item['bone']!r} trigger did not fire on probe pose (active_loc_y={pr.get('active_loc_y')})")
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={
                    "armature": arm_obj.name,
                    "correctives": built,
                    "count": len(built),
                    "probes_ok": bool(probes_ok),
                    "native_drivers": audit_native_drivers(arm_obj),
                    "game_rig_hierarchy": audit_game_rig_hierarchy(arm_obj, engine=engine),
                },
                changed=[arm_obj.name] + [m.name for m in meshes],
                warnings=warnings, elapsed_ms=_elapsed(),
            )

        if op == "VALIDATE_DEFORM":
            val = run_deform_validation(
                context, arm_obj, meshes,
                limbs=limbs_req, sides=sides_req, design_twist_deg=design_twist,
                max_influences=max_inf, engine=engine,
            )
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured=val,
                warnings=val.get("warnings", ()),
                scene_changed=False, undo_steps=0, elapsed_ms=_elapsed(),
            )

        if op == "BAKE":
            mutated_any = True
            bake_res = bake_twist_and_correctives(
                scene, arm_obj,
                frame_start=p.get("frame_start"),
                frame_end=p.get("frame_end"),
                step=int(p.get("frame_step", 1)),
                action_name=p.get("action_name"),
            )
            bake_warns = list(bake_res.get("warnings") or ())
            if not bake_res.get("fidelity_ok", True):
                bake_warns.append(
                    f"Baked action fidelity drift: trans={bake_res['max_fidelity_error_m']}m, "
                    f"rot={bake_res['max_rotation_error_deg']}deg, scale={bake_res['max_scale_error']}"
                )
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={"armature": arm_obj.name, **bake_res},
                changed=[arm_obj.name], warnings=bake_warns, elapsed_ms=_elapsed(),
            )

        if op == "REMOVE":
            mutated_any = True
            rm_res = remove_twist_and_correctives(
                view_layer, arm_obj, meshes,
                scope=str(p.get("remove_scope") or "ALL"),
                force_merge_back=bool(p.get("force_merge_back", False)),
                scene=scene,
            )
            return make_measured_receipt(
                "twist_corrective_ops", op,
                measured={"armature": arm_obj.name, **rm_res},
                changed=[arm_obj.name] + list(rm_res.get("meshes_cleaned") or [m.name for m in meshes]),
                elapsed_ms=_elapsed(),
            )

        return make_error_receipt(
            "twist_corrective_ops", "UNSUPPORTED_OP",
            f"Unknown twist_corrective_ops operation: {op}", field="operation",
        )
    except Exception as exc:
        err_rec = make_error_receipt("twist_corrective_ops", "EXECUTION_ERROR", str(exc))
        if mutated_any:
            err_rec["scene_changed"] = True
            err_rec["state"] = "partial"
        return err_rec


__all__ = (
    "apply_twist_corrective_ops",
    "apply_twist_weight_ramp_to_mesh",
)
