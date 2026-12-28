# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tailored garment interlining, per-vertex soft anchors, fold creases, and settled-drape helpers.

Bridges ``SET_INTERLINING``, ``SET_FOLD_LINE``, vertex groups (``angelo_interlining``,
``angelo_shoulder_pad``, ``angelo_anchor``, ``angelo_lapel``, ``angelo_collar``), and Pattern Graph
panel structure into every cloth solver (``DeformableSimSession``, ``solve_multilayer_cloth``,
``LiveDrapeSession``, and ``run_deformable_simulation``). Pure-Python constants are ``NO_NUMPY_OK``.
"""

import json
import math

from .garment_pattern_spec import PIECE_PHYSICS_PROP
from .garment_studio_spec import ATTR_PANEL_ID, PATTERN_META_PROP

FOLD_LINES_PROP = "angelo_fold_lines"
VGROUP_INTERLINING = "angelo_interlining"
VGROUP_SHOULDER_PAD = "angelo_shoulder_pad"
VGROUP_ANCHOR = "angelo_anchor"
VGROUP_LAPEL = "angelo_lapel"
VGROUP_COLLAR = "angelo_collar"

# Realistic tailoring interlining multipliers (keep gsm_add exact for existing tests).
INTERLINING_PROFILES = {
    "NONE": {"gsm_add": 0.0, "bend_mult": 1.0, "stiff_mult": 1.0, "anchor_weight": 0.0},
    "LIGHT_FUSIBLE": {"gsm_add": 35.0, "bend_mult": 2.4, "stiff_mult": 1.25, "anchor_weight": 0.06},
    "MEDIUM_WOVEN": {"gsm_add": 85.0, "bend_mult": 5.5, "stiff_mult": 1.60, "anchor_weight": 0.14},
    "HEAVY_CANVAS_COLLAR": {"gsm_add": 175.0, "bend_mult": 14.0, "stiff_mult": 2.25, "anchor_weight": 0.30},
    "TAILORED_CANVAS": {"gsm_add": 150.0, "bend_mult": 12.0, "stiff_mult": 2.10, "anchor_weight": 0.25},
    "SHOULDER_PAD": {"gsm_add": 220.0, "bend_mult": 22.0, "stiff_mult": 2.80, "anchor_weight": 0.45},
}


def resolve_interlining_profile(preset_or_dict):
    """Return ``{gsm_add, bend_mult, stiff_mult, anchor_weight}`` for a preset name or override dict."""
    if isinstance(preset_or_dict, dict):
        key = str(preset_or_dict.get("interlining") or "NONE").upper()
        base = dict(INTERLINING_PROFILES.get(key, INTERLINING_PROFILES["NONE"]))
        for k in ("gsm_add", "bend_mult", "stiff_mult", "anchor_weight"):
            if k in preset_or_dict and preset_or_dict[k] is not None:
                base[k] = float(preset_or_dict[k])
        return base
    key = str(preset_or_dict or "NONE").upper()
    return dict(INTERLINING_PROFILES.get(key, INTERLINING_PROFILES["NONE"]))


def _read_vgroup_weights(obj, name, n_verts):
    import numpy as np

    out = np.zeros(n_verts, dtype=np.float64)
    if obj is None or not hasattr(obj, "vertex_groups") or name not in obj.vertex_groups:
        return out
    g_idx = obj.vertex_groups[name].index
    for v in obj.data.vertices:
        vi = v.index
        if vi >= n_verts:
            continue
        for g in v.groups:
            if g.group == g_idx:
                out[vi] = max(0.0, min(1.0, float(g.weight)))
                break
    return out


def _read_vert_panel_ids(mesh, n_verts):
    import numpy as np

    if mesh is None or ATTR_PANEL_ID not in mesh.attributes:
        return None
    attr = mesh.attributes[ATTR_PANEL_ID]
    if len(attr.data) != len(mesh.polygons):
        return None
    p_ids = np.empty(len(mesh.polygons), dtype=np.int32)
    attr.data.foreach_get("value", p_ids)
    v_pids = np.full(n_verts, -1, dtype=np.int32)
    for pi, poly in enumerate(mesh.polygons):
        pid = int(p_ids[pi])
        for vi in poly.vertices:
            if 0 <= vi < n_verts and v_pids[vi] < 0:
                v_pids[vi] = pid
    return v_pids


def extract_mesh_structure_maps(obj, num_verts=None, *, panel_names=(), vert_offset=0):
    """Extract per-vertex stiffening, mass, soft-anchor, and fold-crease maps from a Blender mesh.

    Combines ``angelo_piece_physics`` (``SET_INTERLINING`` / ``SET_PIECE_PHYSICS``), tailored
    vertex groups (``angelo_interlining``, ``angelo_shoulder_pad``, ``angelo_anchor``,
    ``angelo_lapel``, ``angelo_collar``), ``angelo_fold_lines`` (``SET_FOLD_LINE``), and
    ``angelo_garment_pattern`` metadata.
    """
    import numpy as np

    mesh = getattr(obj, "data", None)
    n_v = int(num_verts) if num_verts is not None else (len(mesh.vertices) if mesh is not None else 0)
    stiff_mult = np.ones(n_v, dtype=np.float64)
    bend_mult = np.ones(n_v, dtype=np.float64)
    gsm_add = np.zeros(n_v, dtype=np.float64)
    anchor_w = np.zeros(n_v, dtype=np.float64)
    fold_angles = {}
    fold_weights = {}
    if mesh is None or n_v == 0:
        return {"stiff_mult": stiff_mult, "bend_mult": bend_mult, "gsm_add": gsm_add, "anchor_weights": anchor_w,
                "fold_edge_angles": fold_angles, "fold_edge_weights": fold_weights, "has_structure": False}

    # 1. Whole-piece / per-panel physics & interlining from angelo_piece_physics.
    piece_cfg = {}
    if PIECE_PHYSICS_PROP in mesh:
        try:
            piece_cfg = json.loads(str(mesh[PIECE_PHYSICS_PROP]))
        except (ValueError, TypeError):
            piece_cfg = {}
    vg_inter = _read_vgroup_weights(obj, VGROUP_INTERLINING, n_v)
    has_vg_inter = bool(np.any(vg_inter > 1e-4))
    piece_il_applied = False
    if isinstance(piece_cfg, dict) and piece_cfg:
        str_f = max(1.0, min(20.0, float(piece_cfg.get("strengthen_factor", 1.0))))
        if str_f > 1.001:
            stiff_mult *= str_f
            bend_mult *= str_f
        prof = resolve_interlining_profile(piece_cfg)
        has_piece_il = (
            str(piece_cfg.get("interlining", "NONE")).upper() != "NONE"
            or prof["bend_mult"] > 1.001 or prof["stiff_mult"] > 1.001
            or prof["gsm_add"] > 0.0 or prof["anchor_weight"] > 0.0
        )
        if has_piece_il:
            piece_il_applied = True
            if has_vg_inter:
                stiff_mult *= 1.0 + vg_inter * max(0.0, prof["stiff_mult"] - 1.0)
                bend_mult *= 1.0 + vg_inter * max(0.0, prof["bend_mult"] - 1.0)
                gsm_add += vg_inter * max(0.0, prof["gsm_add"])
                anchor_w = np.maximum(anchor_w, vg_inter * max(0.0, prof["anchor_weight"]))
            else:
                stiff_mult *= max(1.0, prof["stiff_mult"])
                bend_mult *= max(1.0, prof["bend_mult"])
                gsm_add += max(0.0, prof["gsm_add"])
                anchor_w = np.maximum(anchor_w, max(0.0, prof["anchor_weight"]))

        per_panel = piece_cfg.get("per_panel")
        if isinstance(per_panel, dict) and per_panel:
            v_pids = _read_vert_panel_ids(mesh, n_v)
            if v_pids is not None:
                p_names = list(panel_names)
                if not p_names and PATTERN_META_PROP in mesh:
                    try:
                        p_names = list(json.loads(str(mesh[PATTERN_META_PROP])).get("panel_names") or ())
                    except (ValueError, TypeError):
                        p_names = []
                for pid, pname in enumerate(p_names):
                    entry = per_panel.get(pname) or per_panel.get(str(pid))
                    if entry is None:
                        continue
                    mask = (v_pids == pid)
                    if not np.any(mask):
                        continue
                    pp = resolve_interlining_profile(entry)
                    stiff_mult[mask] = np.maximum(stiff_mult[mask], pp["stiff_mult"])
                    bend_mult[mask] = np.maximum(bend_mult[mask], pp["bend_mult"])
                    gsm_add[mask] = np.maximum(gsm_add[mask], pp["gsm_add"])
                    anchor_w[mask] = np.maximum(anchor_w[mask], pp["anchor_weight"])

    # 2. Dedicated tailoring vertex groups (always compose hand-painted interlining, pads, lapels & anchors).
    for vg_name, prof_key in ((VGROUP_SHOULDER_PAD, "SHOULDER_PAD"), (VGROUP_LAPEL, "MEDIUM_WOVEN")):
        vg_w = _read_vgroup_weights(obj, vg_name, n_v)
        if np.any(vg_w > 1e-4):
            pr = INTERLINING_PROFILES[prof_key]
            stiff_mult = np.maximum(stiff_mult, 1.0 + vg_w * (pr["stiff_mult"] - 1.0))
            bend_mult = np.maximum(bend_mult, 1.0 + vg_w * (pr["bend_mult"] - 1.0))
            gsm_add = np.maximum(gsm_add, vg_w * pr["gsm_add"])
            anchor_w = np.maximum(anchor_w, vg_w * pr["anchor_weight"])

    vg_anc = _read_vgroup_weights(obj, VGROUP_ANCHOR, n_v)
    if np.any(vg_anc > 1e-4):
        anchor_w = np.maximum(anchor_w, vg_anc)

    if has_vg_inter and not piece_il_applied:
        tc = INTERLINING_PROFILES["TAILORED_CANVAS"]
        stiff_mult = np.maximum(stiff_mult, 1.0 + vg_inter * (tc["stiff_mult"] - 1.0))
        bend_mult = np.maximum(bend_mult, 1.0 + vg_inter * (tc["bend_mult"] - 1.0))
        gsm_add = np.maximum(gsm_add, vg_inter * tc["gsm_add"])
        anchor_w = np.maximum(anchor_w, vg_inter * tc["anchor_weight"])

    # 3. Pattern metadata & SET_FOLD_LINE crease edges (explicit angles + stiff hinge weights).
    if PATTERN_META_PROP in mesh:
        try:
            meta = json.loads(str(mesh[PATTERN_META_PROP]))
        except (ValueError, TypeError):
            meta = {}
        for k, v in (meta.get("fold_edge_angles") or {}).items():
            parts = str(k).split(",")
            if len(parts) == 2:
                ea, eb = int(parts[0]) + vert_offset, int(parts[1]) + vert_offset
                ek = (ea, eb) if ea < eb else (eb, ea)
                fold_angles[ek] = float(v)
                fold_weights[ek] = max(fold_weights.get(ek, 1.0), 10.0)
        for k, v in (meta.get("fold_edge_weights") or {}).items():
            parts = str(k).split(",")
            if len(parts) == 2:
                ea, eb = int(parts[0]) + vert_offset, int(parts[1]) + vert_offset
                ek = (ea, eb) if ea < eb else (eb, ea)
                fold_weights[ek] = max(fold_weights.get(ek, 1.0), float(v))

    if FOLD_LINES_PROP in mesh:
        try:
            lines = json.loads(str(mesh[FOLD_LINES_PROP]))
        except (ValueError, TypeError):
            lines = []
        if isinstance(lines, list):
            for entry in lines:
                if not isinstance(entry, dict):
                    continue
                deg = float(entry.get("fold_angle_deg", 90.0))
                sign = 1.0 if str(entry.get("direction", "MOUNTAIN")).upper() == "VALLEY" else -1.0
                rad = sign * math.radians(max(0.0, min(180.0, deg)))
                w_mult = max(2.0, float(entry.get("stiffness_mult", 10.0)))
                for pair in (entry.get("edges") or ()):
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        ea, eb = int(pair[0]) + vert_offset, int(pair[1]) + vert_offset
                        if 0 <= ea - vert_offset < n_v and 0 <= eb - vert_offset < n_v and ea != eb:
                            ek = (ea, eb) if ea < eb else (eb, ea)
                            fold_angles[ek] = rad
                            fold_weights[ek] = max(fold_weights.get(ek, 1.0), w_mult)

    has_struct = bool(
        np.any(stiff_mult > 1.001) or np.any(bend_mult > 1.001)
        or np.any(gsm_add > 1e-4) or np.any(anchor_w > 1e-4) or fold_angles
    )
    return {
        "stiff_mult": stiff_mult, "bend_mult": bend_mult, "gsm_add": gsm_add,
        "anchor_weights": anchor_w, "fold_edge_angles": fold_angles,
        "fold_edge_weights": fold_weights, "has_structure": has_struct,
    }


def apply_fold_hinge_weights(hinges, hinge_weight, fold_edge_weights, *, default_mult=10.0):
    """Boost geometric dihedral hinge weights along explicit FOLD crease lines so lapels/collars hold."""
    import numpy as np

    out = np.asarray(hinge_weight, dtype=np.float32).copy()
    if len(hinges) == 0 or not fold_edge_weights:
        return out
    for hi in range(len(hinges)):
        v2, v3 = int(hinges[hi, 2]), int(hinges[hi, 3])
        ek = (v2, v3) if v2 < v3 else (v3, v2)
        if ek in fold_edge_weights:
            mult = float(fold_edge_weights[ek]) if isinstance(fold_edge_weights, dict) else float(default_mult)
            out[hi] = np.float32(float(out[hi]) * max(1.0, mult))
    return out


def active_seam_gap_mm(pos, stitches, stitch_scale=None, stitch_rest=None):
    """Return maximum active stitch gap (mm) above rest distance across active sewing pairs."""
    import numpy as np

    if stitches is None or len(stitches) == 0:
        return 0.0
    st = np.asarray(stitches, dtype=np.int32).reshape(-1, 2)
    act = (
        np.asarray(stitch_scale[:len(st)], dtype=np.float64) > 0.0
        if (stitch_scale is not None and len(stitch_scale) >= len(st))
        else np.ones(len(st), dtype=bool)
    )
    if not np.any(act):
        return 0.0
    dists = np.linalg.norm(pos[st[act, 0]] - pos[st[act, 1]], axis=1)
    if stitch_rest is not None and len(stitch_rest) >= len(st):
        rest = np.asarray(stitch_rest[:len(st)], dtype=np.float64)[act]
        dists = np.maximum(0.0, dists - rest)
    return float(dists.max()) * 1000.0 if len(dists) else 0.0


def step_session_until_settled(
    sess, *, max_frames=48, dt=1.0 / 24.0, substeps=6, iterations=8,
    settle_tol_mm=0.5, consec_frames=3, min_gravity_frames=4,
    sew_max_frames=14, stitch_tol_mm=4.0, body_query=None, init_mode="ADAPTIVE",
    settle_damping=0.55, vel_sleep_eps=0.012, repair_crossings=True, min_settle_tail=16,
):
    """Two-phase sew -> overdamped settle driver with progressive seam ramp & truthful convergence stop test."""
    import numpy as np
    from .garment_closure import init_seam_ramp, ramped_stitch_rest

    n_max = max(1, int(max_frames))
    tail_f = max(0, int(min_settle_tail)) if n_max >= 12 else max(0, min(int(min_settle_tail), int(min_gravity_frames)))
    has_stitches = len(getattr(sess, "stitches", ())) > 0
    s_scale = getattr(sess, "stitch_scale", None)
    s_rest = getattr(sess, "stitch_rest", None)
    orig_rest = s_rest.copy() if (s_rest is not None and hasattr(s_rest, "copy")) else s_rest
    orig_grav, orig_sd, orig_eps = float(sess.gravity_z), float(getattr(sess, "settle_damping", 0.0)), float(getattr(sess, "vel_sleep_eps", 0.0))
    orig_fric, orig_sk = float(getattr(sess, "body_friction", 0.3)), float(getattr(sess, "stitch_k", 400.0))
    orig_sl = float(getattr(sess, "strain_limit", 0.0))
    saved_aw = sess.anchor_weights.copy() if getattr(sess, "anchor_weights", None) is not None else None
    saved_at = sess.anchor_targets.copy() if getattr(sess, "anchor_targets", None) is not None else None

    total_dat, last_st, sew_run, grav_run, quiet_streak = 0, {}, 0, 0, 0
    settled = anchors_released = ramp_active = False
    max_disp_mm = rms_disp_mm = 0.0
    gap_mm = active_seam_gap_mm(sess.pos, sess.stitches, s_scale, orig_rest) if has_stitches else 0.0
    sew_cap = max(int(sew_max_frames), min(24, max(6, (n_max * 2) // 3))) if gap_mm > 60.0 else int(sew_max_frames)
    reserve_g = max(int(min_gravity_frames), min(tail_f, max(2, n_max // 2)))
    sew_limit = min(sew_cap, max(3, n_max - reserve_g)) if (has_stitches and gap_mm > stitch_tol_mm) else 0
    ramp = init_seam_ramp(sess.pos, sess.stitches, s_scale, orig_rest, sew_limit=sew_limit) if sew_limit > 0 else None
    if sew_limit > 0 and saved_aw is not None:
        sess.set_anchor_weights(None, None)
        anchors_released = True

    try:
        frame_budget, fi = n_max, 0
        while fi < frame_budget:
            fi += 1
            in_sew = (sew_run < sew_limit) and (gap_mm > stitch_tol_mm)
            if in_sew:
                sess.gravity_z, sess.body_friction = 0.0, min(orig_fric, 0.02)
                sess.settle_damping, sess.vel_sleep_eps = 0.0, 0.0
                sess.stitch_k = max(orig_sk, 9000.0)
                if orig_sl > 1.0:
                    sess.strain_limit = max(orig_sl, 1.35)
                sew_run += 1
                if ramp is not None and hasattr(sess, "set_cloth_aniso"):
                    sess.set_cloth_aniso(stitch_rest=ramped_stitch_rest(ramp, sew_run))
                    ramp_active = True
                frame_budget = max(n_max, sew_run + tail_f)
            else:
                if ramp_active and ramp is not None and hasattr(sess, "set_cloth_aniso"):
                    sess.set_cloth_aniso(stitch_rest=ramp["orig_rest"])
                    ramp_active = False
                if anchors_released and saved_aw is not None:
                    sess.set_anchor_weights(saved_aw, sess.pos.copy())
                    anchors_released = False
                sess.gravity_z, sess.body_friction, sess.strain_limit = orig_grav, orig_fric, orig_sl
                sess.settle_damping, sess.vel_sleep_eps = max(orig_sd, float(settle_damping)), max(orig_eps, float(vel_sleep_eps))
                sess.stitch_k = max(orig_sk, 3600.0) if has_stitches else orig_sk
                grav_run += 1
            prev_p = sess.pos.copy()
            last_st = sess.step_frame(dt=dt, substeps=substeps, iterations=iterations, body_query=body_query, init_mode=init_mode)
            total_dat += int(last_st.get("dat_truncations", 0))
            disp = np.linalg.norm(sess.pos - prev_p, axis=1) * 1000.0
            max_disp_mm = float(disp.max()) if len(disp) else 0.0
            rms_disp_mm = float(np.sqrt(np.mean(disp * disp))) if len(disp) else 0.0
            if has_stitches:
                gap_mm = active_seam_gap_mm(sess.pos, sess.stitches, s_scale, orig_rest)
            if not in_sew and grav_run >= min_gravity_frames:
                if max_disp_mm <= float(settle_tol_mm):
                    quiet_streak += 1
                    if quiet_streak >= int(consec_frames):
                        settled = True
                        break
                else:
                    quiet_streak = 0
        # Restore gravity/friction/stitch-ramp/anchors before any post-loop crossing-repair frames.
        sess.gravity_z, sess.body_friction, sess.strain_limit = orig_grav, orig_fric, orig_sl
        sess.settle_damping, sess.vel_sleep_eps, sess.stitch_k = orig_sd, orig_eps, orig_sk
        if ramp_active and ramp is not None and hasattr(sess, "set_cloth_aniso"):
            sess.set_cloth_aniso(stitch_rest=ramp["orig_rest"])
            ramp_active = False
        if anchors_released and saved_aw is not None:
            sess.set_anchor_weights(saved_aw, saved_at)
            anchors_released = False
        if repair_crossings and sess.native is not None and len(getattr(sess, "tris", ())):
            try:
                cnt_c = sess.count_crossings()
                if isinstance(cnt_c, int) and cnt_c > 0:
                    sess.repair_crossings(max_passes=6)
                    settled, rep_streak = False, 0
                    for _ in range(max(int(consec_frames), 3)):
                        prev_p = sess.pos.copy()
                        last_st = sess.step_frame(dt=dt, substeps=substeps, iterations=iterations, body_query=body_query, init_mode="INERTIAL")
                        total_dat += int(last_st.get("dat_truncations", 0))
                        disp = np.linalg.norm(sess.pos - prev_p, axis=1) * 1000.0
                        max_disp_mm = float(disp.max()) if len(disp) else 0.0
                        rms_disp_mm = float(np.sqrt(np.mean(disp * disp))) if len(disp) else 0.0
                        rep_streak = (rep_streak + 1) if max_disp_mm <= float(settle_tol_mm) else 0
                    rem_c = sess.count_crossings()
                    settled = (rep_streak >= int(consec_frames)) and (isinstance(rem_c, int) and rem_c == 0)
            except Exception:  # noqa: BLE001
                pass
    finally:
        sess.gravity_z, sess.body_friction, sess.strain_limit = orig_grav, orig_fric, orig_sl
        sess.settle_damping, sess.vel_sleep_eps, sess.stitch_k = orig_sd, orig_eps, orig_sk
        if ramp_active and ramp is not None and hasattr(sess, "set_cloth_aniso"):
            sess.set_cloth_aniso(stitch_rest=ramp["orig_rest"])
        if anchors_released and saved_aw is not None:
            sess.set_anchor_weights(saved_aw, saved_at)

    if has_stitches:
        gap_mm = active_seam_gap_mm(sess.pos, sess.stitches, s_scale, orig_rest)
    return {
        "frames_run": sew_run + grav_run, "sew_frames_run": sew_run, "gravity_frames_run": grav_run,
        "settled": bool(settled), "max_frame_disp_mm": round(max_disp_mm, 3),
        "rms_frame_disp_mm": round(rms_disp_mm, 3), "max_seam_gap_mm": round(gap_mm, 2),
        "dat_truncations": int(total_dat), "last_stats": last_st,
    }


def apply_mesh_structure_to_session(sess, obj, *, panel_names=(), vert_offset=0):
    """Apply interlining, shoulder pads, soft anchors, and fold crease lines from ``obj`` to ``sess``."""
    import numpy as np

    mesh = getattr(obj, "data", None)
    if mesh is None or len(sess.pos) == 0:
        return False
    n_obj = len(mesh.vertices)
    if n_obj == 0:
        return False
    smap = extract_mesh_structure_maps(obj, n_obj, panel_names=panel_names, vert_offset=vert_offset)
    if not smap["has_structure"]:
        return False
    end_v = min(len(sess.pos), vert_offset + n_obj)
    span = end_v - vert_offset
    if span <= 0:
        return False
    sl = slice(vert_offset, end_v)
    sess.stiff_scale = np.asarray(sess.stiff_scale, dtype=np.float64).copy()
    sess.bend_scale = np.asarray(sess.bend_scale, dtype=np.float64).copy()
    sess.stiff_scale[sl] *= smap["stiff_mult"][:span]
    sess.bend_scale[sl] *= smap["bend_mult"][:span]
    if bool(np.any(smap["gsm_add"][:span] > 1e-4)) and len(sess.tris) > 0:
        # Add physical areal mass (kg) from interlining GSM on this slice.
        v_area = np.zeros(len(sess.pos), dtype=np.float64)
        p = sess.rest_pos if hasattr(sess, "rest_pos") else sess.pos
        t = sess.tris
        ar = 0.5 * np.linalg.norm(np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]), axis=1) / 3.0
        for col in range(3):
            np.add.at(v_area, t[:, col], ar)
        new_mass = np.asarray(sess.mass, dtype=np.float64).copy()
        new_mass[sl] += np.maximum(v_area[sl], 1e-6) * (smap["gsm_add"][:span] * 0.001)
        sess.set_vertex_mass(new_mass)
    if bool(np.any(smap["anchor_weights"][:span] > 1e-4)):
        cur_aw = np.zeros(len(sess.pos), dtype=np.float64) if sess.anchor_weights is None else sess.anchor_weights.copy()
        cur_aw[sl] = np.maximum(cur_aw[sl], smap["anchor_weights"][:span])
        sess.set_anchor_weights(cur_aw, sess.pos.copy())
    if smap["fold_edge_angles"] and sess._native_hinges is not None and len(sess._native_hinges) > 0:
        h = sess._native_hinges
        hr = np.asarray(sess._native_hinge_rest, dtype=np.float32).copy()
        hw = np.asarray(sess._native_hinge_weight, dtype=np.float32).copy()
        f_ang, f_wt = smap["fold_edge_angles"], smap["fold_edge_weights"]
        changed = False
        for hi in range(len(h)):
            v2, v3 = int(h[hi, 2]), int(h[hi, 3])
            ek = (v2, v3) if v2 < v3 else (v3, v2)
            if ek in f_ang:
                hr[hi] = np.float32(f_ang[ek])
                hw[hi] = np.float32(float(hw[hi]) * max(1.0, float(f_wt.get(ek, 10.0))))
                changed = True
        if changed:
            sess._native_hinge_rest, sess._native_hinge_weight = hr, hw
            if sess.native is not None:
                sess.native.update_rest_state(hinge_rest=hr, hinge_weight=hw)
    return True


def read_piece_physics_cfg(obj, piece_states):
    raw = obj.data.get(PIECE_PHYSICS_PROP) if (obj is not None and obj.data is not None) else None
    default = {
        "elastic_shrink": 1.0, "strengthen_factor": 1.0, "piece_state": "ACTIVE",
        "interlining": "NONE", "gsm_add": 0.0, "bend_mult": 1.0, "stiff_mult": 1.0, "anchor_weight": 0.0,
    }
    if not raw:
        return default
    try:
        data = json.loads(str(raw))
        st = str(data.get("piece_state", "ACTIVE")).upper()
        out = {
            "elastic_shrink": max(0.5, min(1.25, float(data.get("elastic_shrink", 1.0)))),
            "strengthen_factor": max(1.0, min(20.0, float(data.get("strengthen_factor", 1.0)))),
            "piece_state": st if st in piece_states else "ACTIVE",
            "interlining": str(data.get("interlining", "NONE")).upper(),
            "gsm_add": max(0.0, float(data.get("gsm_add", 0.0))),
            "bend_mult": max(1.0, min(50.0, float(data.get("bend_mult", 1.0)))),
            "stiff_mult": max(1.0, min(20.0, float(data.get("stiff_mult", 1.0)))),
            "anchor_weight": max(0.0, min(2.0, float(data.get("anchor_weight", 0.0)))),
        }
        if isinstance(data.get("per_panel"), dict):
            out["per_panel"] = dict(data["per_panel"])
        return out
    except (ValueError, TypeError):
        return default


def write_piece_physics_cfg(obj, piece_states, *, elastic_shrink=1.0, strengthen_factor=1.0, piece_state="ACTIVE"):
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Piece physics requires a MESH target")
    st = str(piece_state or "ACTIVE").upper()
    if st not in piece_states:
        raise ValueError(f"Unknown piece_state {piece_state!r}")
    prev = {}
    if PIECE_PHYSICS_PROP in obj.data:
        try:
            prev = json.loads(str(obj.data[PIECE_PHYSICS_PROP]))
        except (ValueError, TypeError):
            prev = {}
    cfg = dict(prev) if isinstance(prev, dict) else {}
    cfg.update({
        "elastic_shrink": round(max(0.5, min(1.25, float(elastic_shrink))), 4),
        "strengthen_factor": round(max(1.0, min(20.0, float(strengthen_factor))), 3),
        "piece_state": st,
    })
    obj.data[PIECE_PHYSICS_PROP] = json.dumps(cfg)
    return cfg
