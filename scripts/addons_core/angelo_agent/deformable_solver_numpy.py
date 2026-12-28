# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy incremental-potential cloth & soft-body step kernel extracted from ``deformable_solver_core``."""

import math
import numpy as np

from .deformable_ortho_cloth import numpy_ortho_cloth_grad, numpy_stitch_grad
from .deformable_solver_helpers import apply_dat_truncation
from .deformable_solver_motion import limit_learned_step
from .deformable_solver_utils import add_body_friction, cloth_prediction, neural_step_forward


def compute_numpy_gradient(sess, x, x_tilde, dt):
    """Compute analytical incremental-potential gradient and diagonal Hessian preconditioner in NumPy."""
    inv_dt2 = 1.0 / max(dt * dt, 1e-8)
    grad = (sess.mass[:, None] * inv_dt2) * (x - x_tilde)
    diag_h = sess.mass * inv_dt2 + 1e-4

    if sess.tet_cage is not None:
        p0, p1, p2, p3 = x[sess.tets[:, 0]], x[sess.tets[:, 1]], x[sess.tets[:, 2]], x[sess.tets[:, 3]]
        ds = np.stack([p1 - p0, p2 - p0, p3 - p0], axis=-1)
        F = ds @ sess.dm_inv
        J = np.linalg.det(F)
        cof = np.empty_like(F)
        cof[:, :, 0] = np.cross(F[:, :, 1], F[:, :, 2])
        cof[:, :, 1] = np.cross(F[:, :, 2], F[:, :, 0])
        cof[:, :, 2] = np.cross(F[:, :, 0], F[:, :, 1])
        alpha_nh = 1.0 + sess.mu / max(sess.lam, 1e-6)
        P = sess.mu * F + (sess.lam * (J - alpha_nh))[:, None, None] * cof
        H = sess.tet_vols[:, None, None] * (P @ np.swapaxes(sess.dm_inv, 1, 2))
        g1, g2, g3 = H[:, :, 0], H[:, :, 1], H[:, :, 2]
        g0 = -(g1 + g2 + g3)
        for col, gcol in enumerate((g0, g1, g2, g3)):
            np.add.at(grad, sess.tets[:, col], gcol)
        k_eff = (sess.mu + sess.lam) * sess.tet_vols / np.maximum(np.cbrt(sess.tet_vols) ** 2, 1e-5)
        for col in range(4):
            np.add.at(diag_h, sess.tets[:, col], k_eff)
    else:
        if sess.tri_ortho is not None and sess._tri_dm_inv is not None and len(sess.tris):
            numpy_ortho_cloth_grad(
                x, sess.tris, sess._tri_dm_inv, sess._tri_area, sess.stiff_scale,
                sess.tri_ortho, sess.torn_faces, grad, diag_h,
            )
        elif len(sess.edges):
            a, b = sess.edges[:, 0], sess.edges[:, 1]
            d = x[b] - x[a]
            dist = np.linalg.norm(d, axis=1)
            ok = (dist > 1e-7) & (~sess._edge_dead)
            if np.any(ok):
                va, vb = a[ok], b[ok]
                ks = sess.cloth_k * 0.5 * (sess.stiff_scale[va] + sess.stiff_scale[vb])
                g_e = d[ok] * (ks * (dist[ok] - sess.rest_lens[ok]) / dist[ok])[:, None]
                np.add.at(grad, va, -g_e)
                np.add.at(grad, vb, g_e)
                np.add.at(diag_h, va, ks)
                np.add.at(diag_h, vb, ks)
        # Signed dihedral bending (honors bend_nonlinear & hinge_rest puckering) when hinges exist.
        if sess._native_hinges is not None and len(sess._native_hinges) > 0:
            _numpy_dihedral_bend_grad(sess, x, grad, diag_h)
        elif len(sess.bends):
            a, b = sess.bends[:, 2], sess.bends[:, 3]
            d = x[b] - x[a]
            dist = np.linalg.norm(d, axis=1)
            ok = (dist > 1e-7) & (~sess._bend_dead)
            if np.any(ok):
                va, vb = a[ok], b[ok]
                kb = sess.bend_k * 0.5 * (sess.bend_scale[va] + sess.bend_scale[vb])
                g_b = d[ok] * (kb * (dist[ok] - sess.bend_rest_dist[ok]) / dist[ok])[:, None]
                np.add.at(grad, va, -g_b)
                np.add.at(grad, vb, g_b)
                np.add.at(diag_h, va, kb)
                np.add.at(diag_h, vb, kb)
        if len(sess.stitches):
            numpy_stitch_grad(x, sess.stitches, sess.stitch_k, sess.stitch_rest, sess.stitch_scale, grad, diag_h)
        if np.any(sess.wind_vec != 0.0) and len(sess.tris):
            live_t = sess.tris[~sess.torn_faces]
            if len(live_t):
                fn = np.cross(x[live_t[:, 1]] - x[live_t[:, 0]], x[live_t[:, 2]] - x[live_t[:, 0]])
                area = 0.5 * np.linalg.norm(fn, axis=1, keepdims=True)
                nrm = fn / np.maximum(2.0 * area, 1e-8)
                f_w = -(area * np.einsum("ij,j->i", nrm, sess.wind_vec)[:, None] * nrm) / 3.0
                for col in range(3):
                    np.add.at(grad, live_t[:, col], f_w)

    if sess.soft_attach and np.any(sess.pin_mask):
        diff = x[sess.pin_mask] - sess.pin_targets[sess.pin_mask]
        if sess.attach_max_force > 0.0:
            dists = np.linalg.norm(diff, axis=1)
            k_eff = np.full(len(dists), sess.attach_k, dtype=np.float64)
            over = (dists * sess.attach_k > sess.attach_max_force) & (dists > 1e-8)
            k_eff[over] = sess.attach_max_force / dists[over]
            grad[sess.pin_mask] += diff * k_eff[:, None]
            diag_h[sess.pin_mask] += k_eff
        else:
            grad[sess.pin_mask] += sess.attach_k * diff
            diag_h[sess.pin_mask] += sess.attach_k
    aw = getattr(sess, "anchor_weights", None)
    if aw is not None and sess.attach_k > 0.0:
        a_mask = (~sess.pin_mask) & (aw > 0.0)
        if np.any(a_mask):
            at = getattr(sess, "anchor_targets", None)
            tgt = sess.pin_targets if at is None else at
            diff_a = x[a_mask] - tgt[a_mask]
            k_anc = sess.attach_k * aw[a_mask]
            if sess.attach_max_force > 0.0:
                dists_a = np.linalg.norm(diff_a, axis=1)
                over_a = (dists_a * k_anc > sess.attach_max_force) & (dists_a > 1e-8)
                k_anc = np.where(over_a, sess.attach_max_force / np.maximum(dists_a, 1e-8), k_anc)
            grad[a_mask] += diff_a * k_anc[:, None]
            diag_h[a_mask] += k_anc
    if len(sess._grab_verts) > 0 and sess._grab_k > 0.0:
        gv = sess._grab_verts
        active = np.ones(len(gv), dtype=bool) if sess.soft_attach else (~sess.pin_mask[gv])
        if np.any(active):
            va, wa, oa = gv[active], sess._grab_weights[active], sess._grab_offsets[active]
            d = x[va] - (sess._grab_target[None, :] + oa)
            f_raw = d * (wa * sess._grab_k)[:, None]
            f_sum = float(np.sum(np.linalg.norm(f_raw, axis=1)))
            scale = (sess._grab_max_f / f_sum) if (sess._grab_max_f > 0.0 and f_sum > sess._grab_max_f) else 1.0
            np.add.at(grad, va, f_raw * scale)
            np.add.at(diag_h, va, (wa * sess._grab_k) * scale)
    return grad, diag_h


def _numpy_dihedral_bend_grad(sess, x, grad, diag_h):
    """Vectorized signed dihedral bending matching C++/Metal/CUDA (honors bend_nonlinear & hinge_rest)."""
    h = sess._native_hinges
    hw = np.asarray(sess._native_hinge_weight, dtype=np.float64)
    ok = hw > 0.0
    if not np.any(ok):
        return
    h, hw = h[ok], hw[ok]
    h_rest = np.asarray(sess._native_hinge_rest, dtype=np.float64)[ok]
    i0, i1, i2, i3 = h[:, 0], h[:, 1], h[:, 2], h[:, 3]
    a, b, c, d = x[i2] - x[i0], x[i3] - x[i0], x[i3] - x[i1], x[i2] - x[i1]
    f1, f2, e = np.cross(a, b), np.cross(c, d), x[i3] - x[i2]
    al, bl, el = np.linalg.norm(f1, axis=1), np.linalg.norm(f2, axis=1), np.linalg.norm(e, axis=1)
    valid = (al >= 1e-6) & (bl >= 1e-6) & (el >= 1e-6)
    if not np.any(valid):
        return
    i0, i1, i2, i3 = i0[valid], i1[valid], i2[valid], i3[valid]
    a, b, c, d = a[valid], b[valid], c[valid], d[valid]
    al, bl, el, hw, h_rest = al[valid], bl[valid], el[valid], hw[valid], h_rest[valid]
    n1, n2, tang = f1[valid] / al[:, None], f2[valid] / bl[:, None], e[valid] / el[:, None]
    cr = np.cross(n1, n2)
    cs = np.einsum("ij,ij->i", n1, n2)
    sn = np.einsum("ij,ij->i", tang, cr)
    ang = np.arctan2(sn, cs) - h_rest
    ang -= math.tau * np.round(ang / math.tau)
    abs_a = np.minimum(np.abs(ang), 1.5)
    bn = float(sess.bend_nonlinear)
    nl_b = (1.0 + bn * abs_a) if bn > 0.0 else np.ones_like(abs_a)
    nl_h = (1.0 + 2.0 * bn * abs_a) if bn > 0.0 else np.ones_like(abs_a)
    bend_k = float(getattr(sess, "bend_k", 18.0)) * 1e-4
    b_base = bend_k * hw * 0.5 * (sess.bend_scale[i2] + sess.bend_scale[i3])
    sc = (b_base * nl_b * ang) / np.maximum(cs * cs + sn * sn, 1e-8)
    dc, ds = -sn * sc, cs * sc
    g1r = n2 * dc[:, None] + np.cross(n2, tang) * ds[:, None]
    g2r = n1 * dc[:, None] + np.cross(tang, n1) * ds[:, None]
    ger = cr * ds[:, None]
    g1 = (g1r - n1 * np.einsum("ij,ij->i", n1, g1r)[:, None]) / al[:, None]
    g2 = (g2r - n2 * np.einsum("ij,ij->i", n2, g2r)[:, None]) / bl[:, None]
    ge = (ger - tang * np.einsum("ij,ij->i", tang, ger)[:, None]) / el[:, None]
    ga, gb, gc, gd = np.cross(b, g1), np.cross(g1, a), np.cross(d, g2), np.cross(g2, c)
    np.add.at(grad, i0, -(ga + gb))
    np.add.at(grad, i1, -(gc + gd))
    np.add.at(grad, i2, ga + gd - ge)
    np.add.at(grad, i3, gb + gc + ge)
    h1 = np.minimum(el / al, 1e4)
    h2 = np.minimum(el / bl, 1e4)
    s_inv = 2.0 * (h1 + h2)
    b_h = b_base * nl_h
    np.add.at(diag_h, i0, b_h * s_inv * h1)
    np.add.at(diag_h, i1, b_h * s_inv * h2)
    kh23 = b_h * s_inv * 0.5 * (h1 + h2)
    np.add.at(diag_h, i2, kh23)
    np.add.at(diag_h, i3, kh23)


def step_numpy_frame(sess, sub_dt, *, substeps, iterations, free_mask, body_query, init_mode, has_floor, floor_z, max_ls):
    """Run all NumPy substeps for one frame and return total DAT truncations."""
    total_dat = 0
    settle_d = max(0.0, min(1.0, float(getattr(sess, "settle_damping", 0.0))))
    sleep_eps = max(0.0, float(getattr(sess, "vel_sleep_eps", 0.0)))
    eff_damp = float(sess.air_damping) + settle_d * 3.0
    for _ in range(max(1, int(substeps))):
        pos_prev = sess.pos.copy()
        mode_u = str(init_mode or "ADAPTIVE").upper()
        x, x_tilde = cloth_prediction(
            pos_prev, sess.vel, sess._prev_vz, sess.gravity, eff_damp, sub_dt, mode_u, sess.role,
        )
        if sess.role == "CLOTH" and mode_u == "ADAPTIVE" and sess.weights is not None and sess.optimizer_mode != "ANALYTICAL":
            x[:, 2] = 0.5 * (x[:, 2] + x_tilde[:, 2])
        sess._prev_vz[:] = sess.vel[:, 2]
        contact = body_query(pos_prev) if body_query and sess.role == "CLOTH" and sess.enable_dat else None
        if not sess.soft_attach and np.any(sess.pin_mask):
            x_tilde[sess.pin_mask] = sess.pin_targets[sess.pin_mask]
            x[sess.pin_mask] = sess.pin_targets[sess.pin_mask]
        if has_floor:
            floor_init = (x[:, 2] < float(floor_z)) & free_mask
            if np.any(floor_init):
                x[floor_init, 2] = float(floor_z)

        vt_pairs, ee_pairs = (), ()
        if sess.st_knn is not None and not (len(sess.torn_faces) and np.all(sess.torn_faces)):
            st_res = sess.st_knn.detect(pos_prev, query_radius=sess.body_thickness * 2.5)
            vt_pairs, ee_pairs = st_res["vt_pairs"], st_res["ee_pairs"]
            if len(sess.torn_faces) and np.any(sess.torn_faces):
                vt_pairs = [p for p in vt_pairs if not sess.torn_faces[p[1]]]
                dead_e = {(min(int(a), int(b)), max(int(a), int(b))) for (a, b), d in zip(sess.edges, sess._edge_dead) if d}
                if dead_e:
                    sk_e = sess.st_knn.edges
                    ee_pairs = [
                        p for p in ee_pairs
                        if (min(int(sk_e[p[0], 0]), int(sk_e[p[0], 1])), max(int(sk_e[p[0], 0]), int(sk_e[p[0], 1]))) not in dead_e
                        and (min(int(sk_e[p[1], 0]), int(sk_e[p[1], 1])), max(int(sk_e[p[1], 0]), int(sk_e[p[1], 1]))) not in dead_e
                    ]
        if sess.enable_dat and (body_query is not None or vt_pairs or ee_pairs):
            x, n_tr = apply_dat_truncation(
                pos_prev, x, free_mask, body_query=body_query, body_thickness=sess.body_thickness,
                vt_pairs=vt_pairs, ee_pairs=ee_pairs, faces=sess.tris,
                edges=sess.st_knn.edges if sess.st_knn is not None else sess.edges,
                self_thickness=sess.body_thickness * 0.85, gamma=sess.dat_gamma, body_friction=sess.body_friction,
            )
            total_dat += n_tr

        use_nn = sess.weights is not None and sess.optimizer_mode != "ANALYTICAL"
        cheb_rho = min(0.992, sess.chebyshev_rho) if (not use_nn and sess.chebyshev_rho > 0.0) else 0.0
        x_prev_iter, omega = x.copy(), 1.0
        for it in range(max(2, int(iterations))):
            if cheb_rho > 0.0:
                omega = 1.0 if it == 0 else (2.0 / (2.0 - cheb_rho * cheb_rho) if it == 1 else min(1.94, 4.0 / max(0.5, 4.0 - cheb_rho * cheb_rho * omega)))
            grad, diag_h = compute_numpy_gradient(sess, x, x_tilde, sub_dt)
            if contact is not None:
                add_body_friction(grad, diag_h, x, pos_prev, contact, sess.body_thickness, sess.body_friction)
            if use_nn:
                dx, sess.log_scale = neural_step_forward(
                    grad, sess.grad_prev, sess.prev_dx, sess.log_scale, sess.adj_src, sess.adj_dst,
                    sess.weights, pinned_mask=None if sess.soft_attach else sess.pin_mask, max_log_scale=max_ls,
                )
                dx = limit_learned_step(dx, grad, diag_h) if sess.role == "CLOTH" else np.clip(dx, -0.05, 0.05)
            else:
                dx = np.clip(-0.65 * (grad / np.maximum(diag_h[:, None], 1e-4)), -0.04, 0.04)
            x_cand = x.copy()
            x_cand[free_mask] += dx[free_mask]
            if omega > 1.0:
                xc_ch = x_prev_iter + (x_cand - x_prev_iter) * omega
                step_c = xc_ch - x
                sl = np.linalg.norm(step_c, axis=1)
                too = sl > 0.04
                if np.any(too):
                    xc_ch[too] = x[too] + step_c[too] * (0.04 / sl[too])[:, None]
                x_cand[free_mask] = xc_ch[free_mask]
            projected = np.zeros(len(x_cand), dtype=bool)
            if has_floor:
                floor_pre = (x_cand[:, 2] < float(floor_z)) & free_mask
                if np.any(floor_pre):
                    x_cand[floor_pre, 2] = float(floor_z)
                    projected |= floor_pre
            if sess.strain_limit > 1.0 and len(sess.edges) and sess.tet_cage is None:
                projected |= _project_strain_limit(sess, x_cand, free_mask, has_floor=has_floor, floor_z=floor_z)
            if sess.enable_dat:
                x_next, n_tr, dat_touched = apply_dat_truncation(
                    x, x_cand, free_mask, body_query=body_query, body_thickness=sess.body_thickness,
                    vt_pairs=vt_pairs, ee_pairs=ee_pairs, faces=sess.tris,
                    edges=sess.st_knn.edges if sess.st_knn is not None else sess.edges,
                    self_thickness=sess.body_thickness * 0.85, gamma=sess.dat_gamma,
                    body_friction=sess.body_friction, return_touched=True,
                )
                total_dat += n_tr
                projected |= dat_touched
            else:
                x_next = x_cand
            if has_floor:
                floor_hit = (x_next[:, 2] < float(floor_z)) & free_mask
                if np.any(floor_hit):
                    x_next[floor_hit, 2] = float(floor_z)
                    projected |= floor_hit
            x_prev_iter = np.where(projected[:, None], x_next, x)
            sess.prev_dx, sess.grad_prev, x = x_next - x, grad, x_next

        if not np.all(np.isfinite(x)):
            raise ValueError("NumPy deformable step produced non-finite coordinates")
        sess.vel[free_mask] = (x[free_mask] - pos_prev[free_mask]) / max(sub_dt, 1e-6)
        if settle_d > 0.0 and np.any(projected):
            pm = free_mask & projected
            if np.any(pm):
                sess.vel[pm] *= (1.0 - 0.85 * settle_d)
        speeds = np.linalg.norm(sess.vel, axis=1)
        if sleep_eps > 0.0:
            slow = free_mask & (speeds > 0.0) & (speeds < sleep_eps)
            if np.any(slow):
                sess.vel[slow] *= (speeds[slow] / sleep_eps)[:, None]
                speeds = np.linalg.norm(sess.vel, axis=1)
        fast = speeds > 6.0
        if np.any(fast):
            sess.vel[fast] *= (6.0 / speeds[fast])[:, None]
        sess.pos = x
    return total_dat


def _project_strain_limit(sess, x_cand, free_mask, *, has_floor=False, floor_z=0.0):
    inv_m = np.where(free_mask, 1.0 / np.maximum(sess.mass, 1e-7), 0.0)
    ea, eb = sess.edges[:, 0], sess.edges[:, 1]
    live_e = ~sess._edge_dead
    touched = np.zeros(len(x_cand), dtype=bool)
    for _ in range(4):
        d_e = x_cand[eb] - x_cand[ea]
        dist_e = np.linalg.norm(d_e, axis=1)
        mlen = sess.rest_lens * sess.strain_limit
        over = live_e & (dist_e > mlen) & (dist_e > 1e-7) & (sess.rest_lens > 1e-6)
        if not np.any(over):
            break
        oa, ob = ea[over], eb[over]
        wa, wb = inv_m[oa], inv_m[ob]
        ws = wa + wb
        ok_w = ws > 1e-12
        if not np.any(ok_w):
            break
        oa, ob, wa, wb, ws = oa[ok_w], ob[ok_w], wa[ok_w], wb[ok_w], ws[ok_w]
        corr = d_e[over][ok_w] * ((dist_e[over][ok_w] - mlen[over][ok_w]) / dist_e[over][ok_w])[:, None]
        acc = np.zeros_like(x_cand)
        deg = np.zeros(len(x_cand), dtype=np.float64)
        np.add.at(acc, oa, corr * (wa / ws)[:, None])
        np.add.at(acc, ob, -corr * (wb / ws)[:, None])
        np.add.at(deg, oa, (wa > 0.0).astype(np.float64))
        np.add.at(deg, ob, (wb > 0.0).astype(np.float64))
        nz = deg > 0.0
        if not np.any(nz):
            break
        x_cand[nz] += acc[nz] * np.minimum(1.0, 1.45 / deg[nz])[:, None]
        if has_floor:
            fh = nz & free_mask & (x_cand[:, 2] < float(floor_z))
            if np.any(fh):
                x_cand[fh, 2] = float(floor_z)
        touched |= nz
    return touched
