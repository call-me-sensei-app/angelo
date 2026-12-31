# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live pose-coupled collider refresh, wind, macro stiffness/creases, unbuttoning & fold snapshots for LiveDrapeSession.

Kept separate from ``garment_live_drape_sim.py`` so every module stays strictly under the 500-line ceiling.
"""

import numpy as np

from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query
from .ref_mannequin_math import compute_active_button_pairs, map_fabric_macros, wind_vector_for_dir


def xpbd_project(pos, pairs, rest, pin_mask, factor):
    if not len(pairs):
        return
    a, b = pairs[:, 0], pairs[:, 1]
    diff = pos[b] - pos[a]
    cur_len = np.linalg.norm(diff, axis=1)
    if not np.any(valid := cur_len > 1e-7):
        return
    va, vb = a[valid], b[valid]
    corr = diff[valid] * (((cur_len[valid] - rest[valid]) / cur_len[valid]) * factor)[:, None]
    wa, wb = (~pin_mask[va]).astype(np.float64)[:, None], (~pin_mask[vb]).astype(np.float64)[:, None]
    wsum = np.maximum(wa + wb, 1.0)
    da, db, nv = corr * (2.0 * wa / wsum), -corr * (2.0 * wb / wsum), len(pos)
    for c in range(3):
        pos[:, c] += np.bincount(va, weights=da[:, c], minlength=nv) + np.bincount(vb, weights=db[:, c], minlength=nv)


def format_live_engine_label(sim):
    """Build a concise cross-platform HUD label showing active backend and GPU device name."""
    backend = str(getattr(sim, "active_backend", "CPU") or "CPU")
    dev = str(getattr(sim, "device_name", "") or "").strip()
    if backend in ("METAL", "CUDA", "HIP", "ONEAPI") and dev and dev.upper() != backend:
        return f"{backend} · {dev}"
    return backend


def wake_live_idle(session):
    """Immediately wake Live Drape interactive preview idle state after any artist/scene input."""
    session._idle_quiet_frames = 0
    session.is_settled_idle = False


def update_live_idle_state(session, prev_pos, *, brush_hit=False):
    """Track interactive viewport preview settle hysteresis (distinct from exact native sleep).

    Keeps native ``angelo_def_set_local_sleep`` strictly byte-exact while letting visually frozen
    draped garments in the 3D viewport transition to ``Settled · Idle`` and skip 60 Hz redraws.
    """
    if (
        brush_hit or session.grab_active or session.pass_through
        or getattr(session, "_sew_ramp", None) is not None
        or (session.recording and int(getattr(session, "recorded_frames", 0)) < 120)
        or (session._gpu_sim is not None and session._native_dirty)
        or bool(np.any(session.wind_vec != 0.0))
    ):
        wake_live_idle(session)
        return False
    if session._gpu_sim is not None and session._gpu_sim.is_sleeping:
        session.is_settled_idle = True
        return True
    if len(session.pos) == 0 or len(prev_pos) != len(session.pos):
        return False
    disp = session.pos - prev_pos
    max_disp2 = float(np.max(np.einsum("ij,ij->i", disp, disp)))
    max_spd2 = float(np.max(np.einsum("ij,ij->i", session.vel, session.vel)))
    if max_disp2 < (2.0e-5 ** 2) and max_spd2 < (4.0e-4 ** 2):
        session._idle_quiet_frames = int(getattr(session, "_idle_quiet_frames", 0)) + 1
        if session._idle_quiet_frames >= 18:
            session.is_settled_idle = True
            return True
    else:
        session._idle_quiet_frames = 0
        session.is_settled_idle = False
    return False


def refresh_live_colliders(session, depsgraph=None):
    """Re-extract evaluated collider surfaces (e.g. after live armature posing) and push to GPU/CPU solver."""
    surfaces = ([session.body] if session.body is not None else []) + list(getattr(session, "obstacles", ()) or ())
    prev_cv = getattr(session, "_last_col_verts", None)
    prev_ct = getattr(session, "_last_col_tris", None)
    cv, ct = _extract_evaluated_colliders(surfaces, depsgraph) if surfaces else (None, None)
    if cv is None or ct is None or not len(cv):
        if prev_cv is None:
            return False
        wake_live_idle(session)
        session.body_query = None
        if session._gpu_sim is not None:
            session._gpu_sim.set_collider_mesh(None, None)
        session._last_col_verts, session._last_col_tris = None, None
        return True
    if (
        prev_cv is not None and prev_ct is not None
        and prev_cv.shape == cv.shape and prev_ct.shape == ct.shape
        and np.array_equal(prev_cv, cv) and np.array_equal(prev_ct, ct)
    ):
        return False
    wake_live_idle(session)
    new_q = _make_evaluated_collider_query(cv, ct)
    if session._gpu_sim is not None:
        session._gpu_sim.set_collider_mesh(cv, ct)
    session.body_query = new_q
    session._last_col_verts = cv.copy()
    session._last_col_tris = ct.copy()
    return True


def set_live_wind(session, wind_speed=0.0, wind_dir="FRONT"):
    """Update live wind vector on both native GPU/C++ and NumPy XPBD paths."""
    wake_live_idle(session)
    vec = wind_vector_for_dir(wind_dir, wind_speed)
    session.wind_vec = np.asarray(vec, dtype=np.float64)
    session.wind_speed = max(0.0, min(1.0, float(wind_speed)))
    session.wind_dir = str(wind_dir or "FRONT").upper()
    if session._gpu_sim is not None:
        session._gpu_sim.wind_vec = session.wind_vec.copy()
    return vec


def set_live_macro_fabric(session, stiffness=0.5, creases=0.5):
    """Apply plain-English Stiffness (Soft..Crisp) and Creases (Round..Sharp) sliders live."""
    wake_live_idle(session)
    m = map_fabric_macros(stiffness, creases)
    session.macro_stiffness = max(0.0, min(1.0, float(stiffness)))
    session.macro_creases = max(0.0, min(1.0, float(creases)))
    session.macro_stretch_mult = m["stretch_mult"]
    session.macro_bend_mult = m["bend_mult"]
    session.macro_damping = m["damping"]
    if session._gpu_sim is not None:
        session._gpu_sim.air_damping = m["damping"]
        session._gpu_sim.set_cloth_aniso(bend_nonlinear=m["bend_nonlinear"])
    return m


def set_live_unbutton_count(session, unbutton_top=0):
    """Toggle top-to-bottom placket button pairs open/closed during live cloth simulation."""
    from .garment_sewing_helpers import init_live_sew_ramp

    wake_live_idle(session)
    all_pairs = list(getattr(session, "_all_button_pairs", session.button_pairs) or ())
    session._all_button_pairs = all_pairs
    active = compute_active_button_pairs(all_pairs, unbutton_top=unbutton_top)
    seam_pairs = list(getattr(session, "_seam_pairs", ()) or ())
    session.button_pairs = list(active) + seam_pairs
    session.unbutton_top = max(0, int(unbutton_top))
    seam_r = list(getattr(session, "_seam_stitch_rest", ()) or ())
    seam_s = list(getattr(session, "_seam_stitch_scale", ()) or ())
    if len(seam_r) == len(seam_pairs):
        session._stitch_rest = np.asarray([0.002] * len(active) + seam_r, dtype=np.float32)
    if len(seam_s) == len(seam_pairs):
        session._stitch_scale = np.asarray([1.0] * len(active) + seam_s, dtype=np.float32)
    if session._gpu_sim is not None and len(session._gpu_sim.stitches):
        n_st = len(session._gpu_sim.stitches)
        base_sc = list(getattr(session, "_gpu_base_stitch_scale", ()) or ())
        scales = np.asarray(base_sc[:n_st], dtype=np.float64) if len(base_sc) >= n_st else np.ones(n_st, dtype=np.float64)
        n_btn = min(len(all_pairs), n_st)
        n_open = min(max(0, len(all_pairs) - len(active)), n_btn)
        if n_open > 0:
            scales[:n_open] = 0.0
        session._gpu_sim.set_cloth_aniso(stitch_scale=scales)
    if getattr(session, "_sew_ramp", None) is not None:
        init_live_sew_ramp(session)
    return len(active)


def snapshot_bone_world_mats(arm_obj):
    """Snapshot current posed world 4x4 matrices for every pose bone on ``arm_obj``."""
    if arm_obj is None or arm_obj.pose is None:
        return {}
    mw = arm_obj.matrix_world
    return {pb.name: np.asarray(mw @ pb.matrix, dtype=np.float64) for pb in arm_obj.pose.bones}


def extract_garment_skin_table(garment_obj, arm_obj):
    """Build compact per-vertex bone index + weight arrays for incremental pose-coupled advection."""
    if garment_obj is None or arm_obj is None or arm_obj.pose is None:
        return [], None, None
    bnames = [pb.name for pb in arm_obj.pose.bones]
    bidx_map = {bn: i for i, bn in enumerate(bnames)}
    vg_to_b = {vg.index: bidx_map[vg.name] for vg in garment_obj.vertex_groups if vg.name in bidx_map}
    if not vg_to_b:
        return bnames, None, None
    nv = len(garment_obj.data.vertices)
    ids = np.zeros((nv, 4), dtype=np.int32)
    wts = np.zeros((nv, 4), dtype=np.float64)
    for v in garment_obj.data.vertices:
        items = sorted(
            ((vg_to_b[g.group], float(g.weight)) for g in v.groups if g.group in vg_to_b and g.weight > 1e-4),
            key=lambda kv: -kv[1],
        )[:4]
        if not items:
            continue
        tot = sum(w for _, w in items) or 1.0
        for k, (bi, w) in enumerate(items):
            ids[v.index, k] = bi
            wts[v.index, k] = w / tot
    return bnames, ids, wts


def advect_cloth_by_bones(pos, bnames, ids, wts, m_prev, m_curr, pin_mask, *, free_follow=0.88):
    """Apply exact incremental LBS displacement from ``m_prev -> m_curr`` to pinned and moving-limb cloth."""
    if ids is None or wts is None or not bnames:
        return
    deltas = np.empty((len(bnames), 4, 4), dtype=np.float64)
    for bi, bn in enumerate(bnames):
        mp, mc = m_prev.get(bn), m_curr.get(bn)
        deltas[bi] = (mc @ np.linalg.inv(mp)) if (mp is not None and mc is not None) else np.eye(4, dtype=np.float64)
    nv = len(pos)
    p_h = np.concatenate([pos, np.ones((nv, 1), dtype=np.float64)], axis=1)
    p_new = np.zeros((nv, 3), dtype=np.float64)
    valid = np.sum(wts, axis=1) > 1e-4
    if not np.any(valid):
        return
    for k in range(4):
        wk = wts[:, k]
        mk = wk > 1e-5
        if np.any(mk):
            p_new[mk] += np.einsum("mij,mj->mi", deltas[ids[mk, k], :3, :], p_h[mk]) * wk[mk, None]
    blend = np.where(pin_mask, 1.0, float(free_follow))[:, None]
    pos[valid] = pos[valid] * (1.0 - blend[valid]) + p_new[valid] * blend[valid]


def ground_body_to_floor(arm_obj, body_obj, vl):
    """Shift ``arm_obj.location.z`` so lowest evaluated vertex of ``body_obj`` sits flush on Z = 0."""
    if arm_obj is None or body_obj is None or vl is None:
        return
    ev = body_obj.evaluated_get(vl.depsgraph)
    me = ev.to_mesh()
    try:
        if not len(me.vertices):
            return
        raw = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", raw)
        mw = np.asarray(ev.matrix_world, dtype=np.float64)
        min_z = float((raw.reshape(-1, 3).astype(np.float64) @ mw[2, :3] + mw[2, 3]).min())
    finally:
        ev.to_mesh_clear()
    if abs(min_z) > 1e-4:
        arm_obj.location.z -= min_z
        vl.update()


def load_pin_group_into_session(session, group_name="angelo_pin", threshold=0.35):
    """Load vertices from ``garment_obj``'s ``angelo_pin`` vertex group into ``session.pinned``."""
    garment = getattr(session, "garment", None)
    if garment is None or garment.type != "MESH":
        return 0
    vg = garment.vertex_groups.get(group_name)
    if vg is None:
        return 0
    gidx = vg.index
    nv = len(session.pos)
    added = 0
    for v in garment.data.vertices:
        if v.index >= nv:
            continue
        for gr in v.groups:
            if gr.group == gidx and gr.weight >= threshold:
                session.pinned.add(int(v.index))
                added += 1
                break
    if added:
        session._last_synced_pins = None
        sync_session_positions_and_pins(session)
    return added


def sync_session_positions_and_pins(session):
    """Push updated ``session.pos`` and ``session.pinned`` cleanly into native GPU/CPU solvers."""
    session.prev_pos[:] = session.pos
    session._native_dirty = True
    if session._gpu_sim is not None:
        session._gpu_sim.pos[:] = session.pos
        session._gpu_sim.vel[:] = session.vel
        if session._gpu_sim.native is not None:
            pin_mask = np.zeros(len(session.pos), dtype=bool)
            if session.pinned:
                pin_mask[list(session.pinned)] = True
            session._gpu_sim.native.set_positions(session.pos, session.vel)
            session._gpu_sim.native.set_pins(pin_mask, session.pos)
            session._gpu_sim._last_native_pos = session.pos.copy()
            session._gpu_sim._last_native_vel = session.vel.copy()
            session._last_synced_pins = frozenset(session.pinned)


def redrape_session(session):
    """Reset cloth vertices to pre-drape initial positions with zero velocity and restart any wide seam ramp."""
    from .garment_sewing_helpers import init_live_sew_ramp

    wake_live_idle(session)
    session.pos[:] = session.initial_pos
    session.prev_pos[:] = session.initial_pos
    session.vel[:] = 0.0
    session._native_dirty = True
    if session._gpu_sim is not None:
        session._gpu_sim.pos[:] = session.initial_pos
        session._gpu_sim.vel[:] = 0.0
        if session._gpu_sim.native is not None:
            session._gpu_sim.native.set_positions(session.pos, session.vel)
            session._gpu_sim._last_native_pos = session.pos.copy()
    init_live_sew_ramp(session)


def save_fold_shape_key(garment_obj, name="Fold_01", world_pos=None):
    """Save current (or supplied) garment vertex positions as a named non-destructive Shape Key."""
    mesh = garment_obj.data
    if mesh.shape_keys is None:
        garment_obj.shape_key_add(name="Basis", from_mix=False)
    clean = str(name or "Fold_01").strip()[:48] or "Fold_01"
    kb = mesh.shape_keys.key_blocks.get(clean)
    if kb is None:
        kb = garment_obj.shape_key_add(name=clean, from_mix=False)
    if world_pos is not None:
        mw_inv = np.asarray(garment_obj.matrix_world.inverted(), dtype=np.float64)
        local = (np.asarray(world_pos, dtype=np.float64) @ mw_inv[:3, :3].T + mw_inv[:3, 3]).astype(np.float32).ravel()
        kb.data.foreach_set("co", local)
    else:
        raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", raw)
        kb.data.foreach_set("co", raw)
    kb.value = 0.0
    mesh.update()
    return kb.name


def load_fold_shape_key(garment_obj, name):
    """Restore a saved named fold Shape Key into the garment mesh (and return world positions)."""
    mesh = garment_obj.data
    sks = mesh.shape_keys
    if sks is None:
        raise ValueError("Garment has no saved fold snapshots")
    kb = sks.key_blocks.get(str(name or ""))
    if kb is None:
        raise ValueError(f"Fold snapshot {name!r} not found")
    raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    kb.data.foreach_get("co", raw)
    mesh.vertices.foreach_set("co", raw)
    if len(sks.key_blocks) > 0:
        sks.key_blocks[0].data.foreach_set("co", raw)
    mesh.update()
    mw = np.asarray(garment_obj.matrix_world, dtype=np.float64)
    return raw.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]


def list_fold_shape_keys(garment_obj):
    """List saved non-Basis fold Shape Key names on ``garment_obj``."""
    sks = getattr(getattr(garment_obj, "data", None), "shape_keys", None)
    if sks is None:
        return ()
    return tuple(kb.name for kb in sks.key_blocks[1:])


def apply_live_wind_drag(session, free_mask, dt):
    """Apply tangential aerodynamic boundary-layer drag + turbulent gust waves across free cloth vertices."""
    spd = float(getattr(session, "wind_speed", 0.0))
    if spd <= 1e-3 or not np.any(free_mask):
        return False
    wvec = np.asarray(session.wind_vec, dtype=np.float64)
    wlen = float(np.linalg.norm(wvec))
    if wlen <= 1e-5:
        return False
    w_hat = wvec / wlen
    pos = session.pos
    z_hi, z_lo = float(pos[:, 2].max()), float(pos[:, 2].min())
    span = max(z_hi - z_lo, 0.12)
    hang = np.clip((z_hi - pos[:, 2]) / span, 0.0, 1.0) ** 0.80
    phase = float(getattr(session, "_wind_phase", 0.0))
    cross = pos[:, 1] if abs(w_hat[0]) >= abs(w_hat[1]) else pos[:, 0]
    gust = 1.0 + 0.30 * np.sin(cross * 13.5 + phase) + 0.14 * np.cos(pos[:, 2] * 9.0 - phase * 1.4)
    accel_mag = 16.5 * (spd ** 1.22)
    accel = w_hat[None, :] * (accel_mag * hang * gust)[:, None]
    # Add gentle aerodynamic under-hem buoyancy so skirts and coat tails billow outward cleanly.
    accel[:, 2] += 3.6 * (spd ** 1.25) * (hang ** 1.3) * np.maximum(0.4, gust)
    session.vel[free_mask] += accel[free_mask] * float(dt)
    session._wind_phase = phase + float(dt) * 8.0
    session._native_dirty = True
    return True


def apply_unbutton_lapel_bias(session, free_mask, dt):
    """Apply gentle collar/lapel outward roll force on unbuttoned top placket edges for a crisp open V-neck."""
    unb = int(getattr(session, "unbutton_top", 0))
    all_pairs = getattr(session, "_all_button_pairs", None) or ()
    if unb <= 0 or not all_pairs or not np.any(free_mask):
        return False
    active = compute_active_button_pairs(all_pairs, unbutton_top=unb)
    n_open = max(0, len(all_pairs) - len(active))
    if n_open <= 0:
        return False
    pos = session.pos
    # Determine vertical opening window [z_closed .. z_top] along the front placket.
    top_a, top_b = all_pairs[0]
    z_top = 0.5 * (float(pos[top_a, 2]) + float(pos[top_b, 2]))
    if active:
        ca, cb = active[0]
        z_closed = 0.5 * (float(pos[ca, 2]) + float(pos[cb, 2]))
    else:
        la, lb = all_pairs[-1]
        z_closed = 0.5 * (float(pos[la, 2]) + float(pos[lb, 2])) - 0.04
    open_h = max(z_top - z_closed, 0.05)
    # Center-front reference X/Y from closed placket or overall front mean.
    cx = float(np.mean([0.5 * (pos[a, 0] + pos[b, 0]) for a, b in all_pairs]))
    cy_mid = float(pos[:, 1].mean())
    front_mask = free_mask & (pos[:, 1] < cy_mid) & (pos[:, 2] >= z_closed - 0.015)
    dx = pos[:, 0] - cx
    lapel_mask = front_mask & (np.abs(dx) < 0.135)
    if not np.any(lapel_mask):
        return False
    u = np.clip((pos[:, 2] - z_closed) / open_h, 0.0, 1.0)
    # Target opening half-width ramps linearly from 0 at top closed button to ~4.5-6.5 cm at collar tip.
    target_half = (0.036 + 0.007 * min(unb, 7)) * (u ** 0.85)
    cur_abs_x = np.abs(dx)
    deficit = np.clip((target_half - cur_abs_x) / np.maximum(target_half, 0.02), 0.0, 1.0)
    # Include outer lapel fabric smoothly alongside the inner placket edge so lapels roll back naturally.
    lat_w = np.exp(-((cur_abs_x / 0.075) ** 2))
    side_sgn = np.where(dx >= 0.0, 1.0, -1.0)
    # Exact side assignment for explicit placket pairs so left/right edges never cross at center.
    for a, b in all_pairs[:n_open]:
        side_sgn[a] = 1.0 if pos[a, 0] >= pos[b, 0] else -1.0
        side_sgn[b] = -side_sgn[a]
    push_scale = (0.45 + 0.55 * deficit) * (u ** 0.75) * lat_w
    idx = np.flatnonzero(lapel_mask & (push_scale > 0.02))
    if not len(idx):
        return False
    session.vel[idx, 0] += side_sgn[idx] * (13.5 * push_scale[idx]) * float(dt)
    session.vel[idx, 1] -= (2.4 * push_scale[idx]) * float(dt)
    session._native_dirty = True
    return True


def project_cloth_outside_body(session, pin_mask, *, margin_scale=1.0, face_pass=True):
    """Push free cloth vertices and chord-cutting triangle centers cleanly outside the body collider."""
    if session.body_query is None or len(session.pos) == 0:
        return 0
    free = ~pin_mask
    clr = float(session.clearance_m) * float(margin_scale)
    pushed = 0
    near_pts, near_nrms, _d = session.body_query(session.pos)
    sd = np.einsum("ij,ij->i", session.pos - near_pts, near_nrms)
    pen = (sd < clr) & free
    if np.any(pen):
        session.pos[pen] += near_nrms[pen] * (clr - sd[pen])[:, None]
        pushed += int(np.sum(pen))
    if face_pass and len(session.tris) > 0:
        tri_c = session.pos[session.tris].mean(axis=1)
        f_pts, f_nrms, _fd = session.body_query(tri_c)
        f_sd = np.einsum("ij,ij->i", tri_c - f_pts, f_nrms)
        f_clr = clr * 0.78
        f_pen = np.flatnonzero(f_sd < f_clr)
        if len(f_pen):
            nv = len(session.pos)
            acc = np.zeros((nv, 3), dtype=np.float64)
            cnt = np.zeros(nv, dtype=np.float64)
            delta = f_nrms[f_pen] * (f_clr - f_sd[f_pen])[:, None]
            t_hit = session.tris[f_pen]
            for k in range(3):
                vi = t_hit[:, k]
                np.add.at(acc, vi, delta)
                np.add.at(cnt, vi, 1.0)
            upd = (cnt > 0.0) & free
            if np.any(upd):
                session.pos[upd] += (acc[upd] / cnt[upd, None]) * 1.15
                pushed += int(np.sum(upd))
    return pushed


def get_or_init_cloth_rest_pos(garment_obj, current_world_pos):
    """Return immutable tailored rest positions (world space) so repeated pose edits never cause plastic creep."""
    mesh = getattr(garment_obj, "data", None)
    nv = len(current_world_pos)
    if mesh is None or nv == 0 or not hasattr(mesh, "attributes"):
        return current_world_pos.copy()
    mw = np.asarray(garment_obj.matrix_world, dtype=np.float64)
    attr = mesh.attributes.get("angelo_cloth_rest")
    if attr is not None and attr.domain == "POINT" and attr.data_type == "FLOAT_VECTOR" and len(attr.data) == nv:
        raw = np.empty(nv * 3, dtype=np.float32)
        attr.data.foreach_get("vector", raw)
        return raw.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
    if attr is not None:
        mesh.attributes.remove(attr)
    mw_inv = np.asarray(garment_obj.matrix_world.inverted(), dtype=np.float64)
    local = (current_world_pos @ mw_inv[:3, :3].T + mw_inv[:3, 3]).astype(np.float32)
    attr = mesh.attributes.new("angelo_cloth_rest", "FLOAT_VECTOR", "POINT")
    attr.data.foreach_set("vector", local.ravel())
    return current_world_pos.copy()
