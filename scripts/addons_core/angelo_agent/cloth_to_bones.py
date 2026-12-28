# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cloth simulation / hanging panel to lightweight phone bone chains (pure-NumPy core + Blender operator)."""

import hashlib
import json
import math
import numpy as np

try:
    import bpy
    from mathutils import Quaternion, Vector
except ImportError:
    bpy = None

SPRING_PREFIX = "angelo_spring_"
_TOPO_MOD_TYPES = frozenset({
    "SUBSURF", "MULTIRES", "SOLIDIFY", "BEVEL", "MIRROR", "ARRAY", "REMESH",
    "DECIMATE", "TRIANGULATE", "WELD", "EDGE_SPLIT", "SKIN", "SCREW", "WIREFRAME", "BOOLEAN", "BUILD", "MASK",
})


def _safe_bone_name(prefix, chain_idx, seg_idx, *, max_bytes=63, extra_suffix=""):
    """Build a deterministic UTF-8 byte-safe Blender bone name strictly <= ``max_bytes`` bytes."""
    raw = str(prefix or "AngeloCloth").strip().replace(" ", "_") or "AngeloCloth"
    suf = f"_c{int(chain_idx):02d}_b{int(seg_idx):02d}{extra_suffix}"
    if len((full := f"{raw}{suf}").encode("utf-8")) <= max_bytes: return full
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
    budget = max(0, max_bytes - 7 - len(suf.encode("utf-8")))
    head = raw.encode("utf-8")[:budget].decode("utf-8", errors="ignore").rstrip("_")
    cand = f"{head}_{digest}{suf}" if head else f"{digest}{suf}"
    return cand if len(cand.encode("utf-8")) <= max_bytes else cand.encode("utf-8")[-max_bytes:].decode("utf-8", errors="ignore")

def _norm(v, fallback=(0.0, 0.0, -1.0)):
    n = float(np.linalg.norm(v))
    return (v / n) if n > 1e-10 else np.asarray(fallback, dtype=np.float64)

def _bone_rest_frame(head, tail):
    y = _norm(np.asarray(tail, np.float64) - np.asarray(head, np.float64))
    z = _norm(np.cross(np.array([1.0, 0.0, 0.0]) if abs(y[0]) < 0.85 else np.array([0.0, 0.0, 1.0]), y), (0.0, 0.0, 1.0))
    return np.column_stack([_norm(np.cross(y, z), (1.0, 0.0, 0.0)), y, z])

def rotmat_to_quat_wxyz(R):
    """Convert proper 3x3 rotation matrix to unit quaternion ``(w, x, y, z)`` (Shepperd's method)."""
    m = np.asarray(R, np.float64)
    d = [m[0, 0] + m[1, 1] + m[2, 2], m[0, 0] - m[1, 1] - m[2, 2], m[1, 1] - m[0, 0] - m[2, 2], m[2, 2] - m[0, 0] - m[1, 1]]
    i = int(np.argmax(d)); s = math.sqrt(max(float(d[i]) + 1.0, 1e-12)) * 2.0
    qs = (
        [0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s],
        [(m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s],
        [(m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s],
        [(m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s],
    )
    return _norm(np.array(qs[i], np.float64), (1.0, 0.0, 0.0, 0.0))

def _swing_rotation(u_from, u_to):
    a, b = _norm(u_from), _norm(u_to); c = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if c > 1.0 - 1e-10: return np.eye(3)
    if c < -1.0 + 1e-10:
        o = _norm(np.cross(a, np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.85 else np.array([0.0, 1.0, 0.0])))
        return 2.0 * np.outer(o, o) - np.eye(3)
    v = np.cross(a, b); vx = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]], np.float64)
    return np.eye(3) + vx + (vx @ vx) / (1.0 + c)

def kabsch_rotation(P0, Pf, weights=None, *, fallback_rest_dir=None, fallback_def_dir=None):
    """Weighted Kabsch / Procrustes SVD rotation ``R in SO(3)`` solving ``R @ p0 ~= pf``."""
    p0, pf = np.asarray(P0, np.float64).reshape(-1, 3), np.asarray(Pf, np.float64).reshape(-1, 3)
    if len(p0) == 0: return np.eye(3)
    w = np.ones(len(p0), np.float64) if weights is None else np.maximum(np.asarray(weights, np.float64).ravel(), 0.0)
    w = (w / float(w.sum())) if float(w.sum()) > 1e-12 else np.full(len(p0), 1.0 / len(p0))
    U, S, Vt = np.linalg.svd((p0 * w[:, None]).T @ pf)
    if S[0] < 1e-10: return np.eye(3)
    if S[1] < 1e-6 * S[0] and fallback_rest_dir is not None and fallback_def_dir is not None:
        return _swing_rotation(fallback_rest_dir, fallback_def_dir)
    R = Vt.T @ U.T
    if float(np.linalg.det(R)) < 0.0: Vt = Vt.copy(); Vt[-1, :] *= -1.0; R = Vt.T @ U.T
    return R

def classify_cloth_free_mask(verts, *, pin_weights=None, spring_weights=None):
    """Return ``(free_factor [0..1], free_mask, pin_mask)`` (0=pinned root, 1=free hem)."""
    v = np.asarray(verts, np.float64).reshape(-1, 3); n = len(v)
    if n == 0: return np.zeros(0), np.zeros(0, bool), np.zeros(0, bool)
    if spring_weights is not None and len(spring_weights) == n and np.any(np.asarray(spring_weights) > 0.05):
        ff = np.clip(np.asarray(spring_weights, np.float64), 0.0, 1.0)
    elif pin_weights is not None and len(pin_weights) == n and np.any(np.asarray(pin_weights) > 0.05):
        ff = np.clip(1.0 - np.asarray(pin_weights, np.float64), 0.0, 1.0)
    else:
        z = v[:, 2]; t = np.clip((np.clip((float(z.max()) - z) / max(float(z.max() - z.min()), 1e-4), 0.0, 1.0) - 0.12) / 0.88, 0.0, 1.0)
        ff = t * t * (3.0 - 2.0 * t)
    fm = ff > 0.08
    if not np.any(fm): fm, ff = np.ones(n, bool), np.clip(np.linspace(0.0, 1.0, n), 0.0, 1.0)
    pm = ~fm
    if not np.any(pm):
        pm = v[:, 2] >= float(np.percentile(v[:, 2], 90.0))
        if np.all(pm): pm[int(np.argmin(v[:, 2]))] = False
        fm, ff = ~pm, np.where(pm, np.minimum(ff, 0.05), np.maximum(ff, 0.25))
    if np.any(pm) and np.any(fm) and float(np.ptp(ff[fm])) < 0.20:
        p_idx = np.flatnonzero(pm); p_sub = v[p_idx[::max(1, len(p_idx) // 256)]]
        d_pin = np.min(np.linalg.norm(v[fm, None, :] - p_sub[None, :, :], axis=2), axis=1)
        ff = ff.copy(); ff[fm] = 0.10 + 0.90 * np.clip(d_pin / max(float(d_pin.max()), 1e-4), 0.0, 1.0)
    return ff, fm, pm

def infer_anchor_bone(bone_names, bone_weights, pin_mask, verts, *, bone_heads=None):
    """Auto-infer parent anchor bone from highest weight on pinned/root vertices."""
    if not bone_names: return None
    pm = np.asarray(pin_mask, bool)
    if bone_weights is not None and len(bone_weights) == len(verts):
        w = np.asarray(bone_weights, np.float64)
        if w.ndim == 2 and w.shape[1] == len(bone_names):
            for sub in (w[pm] if np.any(pm) else w, w):
                if float((tot := sub.sum(axis=0)).max()) > 1e-5: return str(bone_names[int(np.argmax(tot))])
    if bone_heads is not None and len(bone_heads) == len(bone_names) and len(verts) > 0:
        c_root = np.asarray(verts, np.float64)[pm if np.any(pm) else slice(None)].mean(axis=0)
        return str(bone_names[int(np.argmin(np.linalg.norm(np.asarray(bone_heads, np.float64) - c_root[None, :], axis=1)))])
    return next((str(bn) for p in ("pelvis", "hips", "spine", "chest", "root") for bn in bone_names if p in bn.lower()), str(bone_names[0]))

def _connected_components(n_verts, edges, mask):
    adj = [[] for _ in range(n_verts)]
    if edges is not None and len(edges) > 0:
        e = np.asarray(edges, np.int32).reshape(-1, 2)
        ok = (e[:, 0] >= 0) & (e[:, 0] < n_verts) & (e[:, 1] >= 0) & (e[:, 1] < n_verts) & mask[e[:, 0]] & mask[e[:, 1]] & (e[:, 0] != e[:, 1])
        for a, b in e[ok].tolist(): adj[a].append(b); adj[b].append(a)
    vis, comps = np.zeros(n_verts, bool), []
    for seed in np.flatnonzero(mask).tolist():
        if vis[seed]: continue
        stack, comp, vis[seed] = [seed], [], True
        while stack:
            u = stack.pop(); comp.append(u)
            for nb in adj[u]:
                if not vis[nb]: vis[nb] = True; stack.append(nb)
        comps.append(np.asarray(comp, np.int32))
    return sorted(comps, key=lambda c: -len(c))

def _wrap_span(angles):
    sa = np.sort(angles)
    return 2.0 * math.pi - float(np.max(np.diff(np.concatenate([sa, [sa[0] + 2.0 * math.pi]]))))

def _panel_axis(pts, pff):
    lo, hi = float(np.percentile(pff, 15.0)), float(np.percentile(pff, 85.0))
    p_root = pts[pff <= lo].mean(axis=0) if np.any(pff <= lo) else pts[int(np.argmin(pff))]
    p_hem = pts[pff >= hi].mean(axis=0) if np.any(pff >= hi) else pts[int(np.argmax(pff))]
    axis = p_hem - p_root
    if float(np.linalg.norm(axis)) < 1e-4:
        vt = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)[2]
        axis = vt[0] if vt[0, 2] <= 0.0 else -vt[0]
    return p_root, _norm(axis)

def _partition_component(verts, comp_idx, free_factor, n_splits):
    if n_splits <= 1 or len(comp_idx) < n_splits * 2: return [comp_idx]
    pts = verts[comp_idx]; _, axis = _panel_axis(pts, free_factor[comp_idx])
    u_vec = _norm(np.cross(axis, np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.85 else np.array([0.0, 1.0, 0.0])))
    w_vec = _norm(np.cross(axis, u_vec)); rel = pts - pts.mean(axis=0)[None, :]
    pu, pw = rel @ u_vec, rel @ w_vec; angles = np.arctan2(pw, pu)
    if _wrap_span(angles) > math.radians(200.0):
        bins = np.clip((np.mod(angles + math.pi / n_splits + 2.0 * math.pi, 2.0 * math.pi) / (2.0 * math.pi) * n_splits).astype(np.int32), 0, n_splits - 1)
    else:
        lat_2d = np.column_stack([pu, pw]); lat = lat_2d @ np.linalg.svd(lat_2d, full_matrices=False)[2][0]
        bins = np.clip(np.searchsorted(np.quantile(lat, np.linspace(0.0, 1.0, n_splits + 1))[1:-1], lat, side="right"), 0, n_splits - 1)
    return [comp_idx[bins == b] for b in range(n_splits) if np.count_nonzero(bins == b) >= 2] or [comp_idx]

def segment_cloth_panels(verts, edges, free_factor, *, num_chains=0, min_verts_per_chain=4):
    """Segment free-hanging cloth vertices into ``num_chains`` (auto 1-6 when 0) logical panels."""
    v, ff = np.asarray(verts, np.float64).reshape(-1, 3), np.asarray(free_factor, np.float64).ravel()
    fm = ff > 0.08 if np.any(ff > 0.08) else np.ones(len(v), bool)
    tot = max(1, int(np.count_nonzero(fm)))
    comps = [c for c in _connected_components(len(v), edges, fm) if len(c) >= min_verts_per_chain and len(c) >= 0.03 * tot] or [np.flatnonzero(fm).astype(np.int32)]
    k = int(num_chains)
    if k <= 0:
        if len(comps) >= 2: k = min(6, len(comps))
        else:
            pts = v[comps[0]]; span = np.ptp(pts, axis=0)
            wrap = _wrap_span(np.arctan2(pts[:, 1] - pts[:, 1].mean(), pts[:, 0] - pts[:, 0].mean()))
            k = 4 if wrap > math.radians(210.0) else (3 if float(max(span[0], span[1])) / max(float(span[2]), 1e-4) > 0.7 else 1)
    k = max(1, min(12, k))
    if len(comps) > k: comps, alloc = comps[:k], [1] * k
    else:
        alloc, sizes = [1] * len(comps), np.array([len(c) for c in comps], np.float64)
        for _ in range(k - len(comps)): alloc[int(np.argmax(sizes / np.asarray(alloc, np.float64)))] += 1
    return sorted([p for c, ks in zip(comps, alloc) for p in _partition_component(v, c, ff, ks)],
                  key=lambda p: (round(float(v[p, 0].mean()), 3), round(float(v[p, 1].mean()), 3)))


def fit_cloth_bone_chains(verts, panels, free_factor, *, anchor_bone=None, bones_per_chain=3, prefix="AngeloCloth"):
    """Fit bone rest head/tail positions directly along each panel's root-to-hem spine centroids."""
    v, ff = np.asarray(verts, np.float64).reshape(-1, 3), np.asarray(free_factor, np.float64).ravel()
    b_cnt, chains, spring_meta = max(2, min(5, int(bones_per_chain))), [], []
    for ci, p_idx in enumerate(panels):
        pts = v[p_idx]; p_root, axis = _panel_axis(pts, ff[p_idx])
        s = (pts - p_root[None, :]) @ axis; s_min, span = float(s.min()), max(float(s.max() - s.min()), 0.02)
        sigma = max(0.35 * span / b_cnt, 1e-4)
        joints = [(pts * (w := np.exp(-0.5 * ((s - sk) / sigma) ** 2) + 1e-9)[:, None]).sum(axis=0) / float(w.sum())
                  for sk in np.linspace(s_min, s_min + span, b_cnt + 1)]
        for k in range(b_cnt):
            if float(np.linalg.norm(joints[k + 1] - joints[k])) < max(1e-3, 0.05 * span / b_cnt):
                joints[k + 1] = joints[k] + axis * (span / b_cnt)
        chain = []
        for k in range(b_cnt):
            frac = k / max(b_cnt - 1, 1)
            chain.append({
                "name": _safe_bone_name(prefix, ci, k), "prefix": prefix, "head": joints[k].copy(), "tail": joints[k + 1].copy(),
                "parent": anchor_bone if k == 0 else chain[k - 1]["name"], "chain_index": ci, "bone_index": k, "panel_verts": p_idx,
                "stiffness": round(0.85 - 0.50 * frac, 3), "drag": round(0.30 + 0.15 * frac, 3),
                "gravity_power": round(0.40 + 0.35 * frac, 3), "hit_radius": round(max(0.015, min(0.06, 0.25 * span / b_cnt)), 4),
            })
        chains.append(chain)
        spring_meta.append({"chain_id": f"{prefix}_c{ci:02d}", "anchor_bone": anchor_bone, "bones": [b["name"] for b in chain],
                            **{k: [b[k] for b in chain] for k in ("stiffness", "drag", "gravity_power", "hit_radius")}})
    return chains, spring_meta

def compute_cloth_bone_weights(verts, chains, free_factor, *, anchor_bone=None, existing_bone_names=None, existing_weights=None, max_influences=4):
    """Smooth capsule-distance weights blended with anchor weights, strictly ``<= max_influences`` and normalized."""
    v, ff = np.asarray(verts, np.float64).reshape(-1, 3), np.clip(np.asarray(free_factor, np.float64).ravel(), 0.0, 1.0)
    flat = [b for ch in chains for b in ch]; n, m, max_inf = len(v), len(flat), max(1, min(4, int(max_influences)))
    if n == 0 or m == 0: return [], np.zeros((n, 0), np.float64), {"max_influences": 0, "weight_sum_err": 0.0}
    heads = np.array([b["head"] for b in flat], np.float64); segs = np.array([b["tail"] for b in flat], np.float64) - heads
    seg_l2 = np.maximum(np.sum(segs ** 2, axis=1), 1e-12); sigma = max(0.65 * max(float(np.mean(np.sqrt(seg_l2))), 0.02), 0.025)
    t = np.clip(np.sum((v[:, None, :] - heads[None, :, :]) * segs[None, :, :], axis=2) / seg_l2[None, :], 0.0, 1.0)
    dist2 = np.sum((v[:, None, :] - (heads[None, :, :] + t[:, :, None] * segs[None, :, :])) ** 2, axis=2)
    w_cloth = np.exp(-0.5 * dist2 / (sigma * sigma)) + 1e-7 / (dist2 + 1e-6)
    w_cloth /= np.maximum(w_cloth.sum(axis=1, keepdims=True), 1e-12)
    cloth_names = [b["name"] for b in flat]; cloth_set, body_names, body_w = set(cloth_names), [], None
    if existing_bone_names and existing_weights is not None and len(existing_weights) == n:
        if keep_c := [i for i, bn in enumerate(existing_bone_names) if bn not in cloth_set]:
            body_names = [existing_bone_names[i] for i in keep_c]
            body_w = np.maximum(np.asarray(existing_weights, np.float64)[:, keep_c], 0.0)
            body_w = np.where((rs := body_w.sum(axis=1, keepdims=True)) > 1e-6, body_w / np.maximum(rs, 1e-12), 0.0)
    if body_w is None and anchor_bone: body_names, body_w = [anchor_bone], np.ones((n, 1), np.float64)
    elif anchor_bone and anchor_bone not in body_names: body_names.append(anchor_bone); body_w = np.column_stack([body_w, np.zeros(n, np.float64)])
    if body_w is not None:
        if np.any(zb := body_w.sum(axis=1) <= 1e-6) and anchor_bone in body_names: body_w[zb, body_names.index(anchor_bone)] = 1.0
        all_names, comb = body_names + cloth_names, np.hstack([(1.0 - ff[:, None]) * body_w, ff[:, None] * w_cloth])
    else: all_names, comb = cloth_names, w_cloth.copy()
    pruned = np.where(comb > 1e-5, comb, 0.0) if comb.shape[1] <= max_inf else np.zeros_like(comb)
    if comb.shape[1] > max_inf:
        top, rows = np.argpartition(comb, comb.shape[1] - max_inf, axis=1)[:, -max_inf:], np.arange(n)[:, None]
        pruned[rows, top] = np.where(comb[rows, top] > 1e-5, comb[rows, top], 0.0)
    if np.any(empty := (rs := pruned.sum(axis=1)) <= 1e-9):
        pruned[empty, np.argmax(comb[empty], axis=1)] = 1.0; rs = pruned.sum(axis=1)
    pruned /= rs[:, None]
    return all_names, pruned, {"max_influences": int(np.count_nonzero(pruned > 1e-6, axis=1).max()),
                               "weight_sum_err": float(np.max(np.abs(pruned.sum(axis=1) - 1.0)))}


def fit_bone_rotations_procrustes(
    rest_verts, frame_verts, chains, cloth_weights, *, rest_bone_mats=None, anchor_transforms=None,
):
    """Fit per-frame PoseBone local basis quaternions ``(F, M, 4)`` via hierarchical Kabsch SVD."""
    v0, vf = np.asarray(rest_verts, np.float64).reshape(-1, 3), np.asarray(frame_verts, np.float64)
    vf = vf[None, :, :] if vf.ndim == 2 else vf
    F, V, _ = vf.shape; flat = [b for ch in chains for b in ch]; M = len(flat)
    w_mat = np.asarray(cloth_weights, np.float64).reshape(V, M)
    quats = np.zeros((F, M, 4), np.float64); quats[..., 0] = 1.0
    if F == 0 or M == 0: return quats, {"frames": F, "bones": M, "rms_fit_err_m": 0.0}
    anc_t = None
    if anchor_transforms is not None:
        anc_t = np.asarray(anchor_transforms, np.float64)
        anc_t = anc_t[None, :, :] if anc_t.ndim == 2 else anc_t
        if anc_t.shape != (F, 4, 4): raise ValueError(f"anchor_transforms shape {anc_t.shape} != ({F}, 4, 4)")
    b_idx = {b["name"]: i for i, b in enumerate(flat)}
    B_mats = [np.asarray(rest_bone_mats[b["name"]], np.float64) if (rest_bone_mats and b["name"] in rest_bone_mats)
              else _bone_rest_frame(b["head"], b["tail"]) for b in flat]
    b_verts = []
    for mi, b in enumerate(flat):
        idx = np.flatnonzero(w_mat[:, mi] > 0.05)
        if len(idx) < 3:
            idx = np.argpartition(np.sum((v0 - 0.5 * (b["head"] + b["tail"])[None, :]) ** 2, axis=1), min(8, V) - 1)[:min(8, V)]
            b_verts.append((idx, np.ones(len(idx), np.float64)))
        else: b_verts.append((idx, w_mat[idx, mi]))
    sq_sum, cnt = 0.0, 0
    for fi in range(F):
        cur_v, R_world, H_pos = vf[fi], {}, {}
        Af = anc_t[fi] if anc_t is not None else None
        R_anc = Af[:3, :3] if Af is not None else np.eye(3); t_anc = Af[:3, 3] if Af is not None else np.zeros(3)
        R_anc_rot = R_anc
        if Af is not None and abs(float(np.linalg.det(R_anc)) - 1.0) > 1e-4:
            ua, _, vta = np.linalg.svd(R_anc); R_anc_rot = ua @ vta
            if float(np.linalg.det(R_anc_rot)) < 0.0: ua[:, -1] *= -1.0; R_anc_rot = ua @ vta
        for ch in chains:
            for k, b in enumerate(ch):
                mi, h0, t0 = b_idx[b["name"]], b["head"], b["tail"]; idx, bw = b_verts[mi]
                R_par = R_anc_rot if k == 0 else R_world[ch[k - 1]["name"]]
                hf = (R_anc @ h0 + t_anc) if k == 0 else H_pos[ch[k - 1]["name"]] + R_par @ (h0 - ch[k - 1]["head"])
                H_pos[b["name"]] = hf; P0, Pf = v0[idx] - h0[None, :], cur_v[idx] - hf[None, :]
                wsum = max(float(bw.sum()), 1e-12)
                Rw = kabsch_rotation(P0, Pf, weights=bw, fallback_rest_dir=(t0 - h0), fallback_def_dir=(Pf * bw[:, None]).sum(axis=0) / wsum)
                R_world[b["name"]] = Rw
                sq_sum += float(np.sum(((P0 @ Rw.T - Pf) ** 2) * (bw[:, None] / wsum))); cnt += 1
                q = rotmat_to_quat_wxyz(B_mats[mi].T @ R_par.T @ Rw @ B_mats[mi])
                quats[fi, mi] = -q if (fi > 0 and float(np.dot(q, quats[fi - 1, mi])) < 0.0) else q
    return quats, {"frames": F, "bones": M, "rms_fit_err_m": round(math.sqrt(sq_sum / max(cnt, 1)), 6)}

def detect_cloth_mesh(obj):
    """Return True if Blender mesh ``obj`` has cloth/cache simulation or ``angelo_spring_*`` vertex groups."""
    return obj is not None and getattr(obj, "type", None) == "MESH" and (
        any(m.type in ("CLOTH", "MESH_CACHE", "MESH_SEQUENCE_CACHE") for m in obj.modifiers)
        or any(vg.name.lower().startswith(SPRING_PREFIX) for vg in obj.vertex_groups)
    )

def _sample_cloth_frames_blender(src_obj, eval_arm, arm_inv, scene, view_layer, frame_start, frame_end, vids=None, anchor_bone=None):
    saved_f, saved_sub = scene.frame_current, float(getattr(scene, "frame_subframe", 0.0))
    expected_nv = len(src_obj.data.vertices)
    if vids is not None and len(vids) > 0 and (int(np.min(vids)) < 0 or int(np.max(vids)) >= expected_nv):
        raise ValueError(f"convert_cloth_to_bones: anim_source_vids out of bounds for '{src_obj.name}' ({expected_nv} verts)")
    cloth_baked = any(m.type == "CLOTH" and getattr(getattr(m, "point_cache", None), "is_baked", False) for m in src_obj.modifiers)
    seen_cloth, muted = False, []
    for m in src_obj.modifiers:
        if m.type in ("CLOTH", "MESH_CACHE", "MESH_SEQUENCE_CACHE"): seen_cloth = True
        elif m.type in _TOPO_MOD_TYPES and m.show_viewport and (seen_cloth or not cloth_baked):
            muted.append((m, m.show_viewport)); m.show_viewport = False
    frames, mats, anc_mats = [], [], []
    try:
        for fr in range(int(frame_start), int(frame_end) + 1):
            scene.frame_set(fr); view_layer.update()
            dg = view_layer.depsgraph; ev = src_obj.evaluated_get(dg)
            ev_arm = eval_arm.evaluated_get(dg) if eval_arm is not None else None
            mw = np.asarray((ev_arm.matrix_world.inverted() if ev_arm is not None else arm_inv) @ ev.matrix_world, np.float64)
            me = ev.to_mesh()
            try:
                if len(me.vertices) != expected_nv:
                    raise ValueError(f"convert_cloth_to_bones: evaluated vertex count ({len(me.vertices)}) != base mesh ({expected_nv}) on '{src_obj.name}'")
                co = np.empty(expected_nv * 3, np.float32); me.vertices.foreach_get("co", co)
                pts = co.reshape(expected_nv, 3).astype(np.float64)
                pts = pts[vids] if vids is not None else pts
                mats.append(pts @ mw[:3, :3].T + mw[:3, 3]); frames.append(fr)
            finally: ev.to_mesh_clear()
            if ev_arm is not None and anchor_bone and anchor_bone in ev_arm.pose.bones and anchor_bone in ev_arm.data.bones:
                anc_mats.append(np.asarray(ev_arm.pose.bones[anchor_bone].matrix @ ev_arm.data.bones[anchor_bone].matrix_local.inverted(), np.float64))
            else: anc_mats.append(np.eye(4, dtype=np.float64))
    finally:
        for m, prev in muted: m.show_viewport = prev
        scene.frame_set(saved_f, subframe=saved_sub); view_layer.update()
    if len(mats) < 2: return frames, None, None, 0.0
    arr = np.stack(mats, axis=0)
    return frames, arr, np.stack(anc_mats, axis=0), float(np.max(np.linalg.norm(arr - arr[0:1], axis=2)))

def _add_chain_bones(arm, chains, view_layer):
    prev_act = view_layer.objects.active
    prev_mode = getattr(prev_act, "mode", "OBJECT") if prev_act else "OBJECT"
    if prev_act and prev_mode != "OBJECT": bpy.ops.object.mode_set(mode="OBJECT")
    view_layer.objects.active = arm; arm.select_set(True); bpy.ops.object.mode_set(mode="EDIT")
    created = []
    try:
        eb = arm.data.edit_bones
        for ch in chains:
            for k, b in enumerate(ch):
                bn, dup = b["name"], 1
                while bn in eb:
                    bn = _safe_bone_name(b.get("prefix", bn), b["chain_index"], b["bone_index"], extra_suffix=f"_p{dup}"); dup += 1
                nb = eb.new(bn); bn = nb.name; b["name"] = bn
                if k + 1 < len(ch): ch[k + 1]["parent"] = bn
                nb.head, nb.tail, nb.use_deform = Vector(b["head"].tolist()), Vector(b["tail"].tolist()), True
                if b["parent"] and b["parent"] in eb: nb.parent, nb.use_connect = eb[b["parent"]], (k > 0)
                created.append(bn)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
        if prev_act and prev_act.name in bpy.data.objects:
            view_layer.objects.active = prev_act
            if prev_mode != "OBJECT":
                try: bpy.ops.object.mode_set(mode=prev_mode)
                except Exception: pass
    return created


def convert_cloth_to_bones(
    cloth_obj, armature_obj=None, *, anchor_bone=None, num_chains=0, bones_per_chain=3, max_influences=4,
    bake_animation=True, frame_start=None, frame_end=None, remove_cloth_modifier=True, prefix=None,
    anim_source_obj=None, anim_source_vids=None, max_bones_to_add=None, scene=None, view_layer=None,
):
    """Convert simulated/tagged cloth into lightweight phone bones, <=4 skinning, spring metadata & baked Action."""
    if bpy is None: raise RuntimeError("convert_cloth_to_bones requires Blender (bpy)")
    from .cloth_refit_weights import find_body_armature
    scn, vlay = scene or bpy.context.scene, view_layer or bpy.context.view_layer
    arm = armature_obj or find_body_armature(cloth_obj)
    arm_inv = (arm.matrix_world if arm is not None else cloth_obj.matrix_world).inverted()
    to_arm = np.asarray(arm_inv @ cloth_obj.matrix_world, np.float64)
    me, nv = cloth_obj.data, len(cloth_obj.data.vertices)
    raw_co = np.empty(nv * 3, np.float32); me.vertices.foreach_get("co", raw_co)
    verts = raw_co.reshape(nv, 3).astype(np.float64) @ to_arm[:3, :3].T + to_arm[:3, 3]
    edges = np.empty(len(me.edges) * 2, np.int32)
    if len(me.edges) > 0: me.edges.foreach_get("vertices", edges)
    edges = edges.reshape(-1, 2)
    cmod = next((m for m in cloth_obj.modifiers if m.type == "CLOTH"), None) or (next((m for m in anim_source_obj.modifiers if m.type == "CLOTH"), None) if anim_source_obj else None)
    pin_vg = getattr(getattr(cmod, "settings", None), "vertex_group_mass", "") if cmod else ""
    spr_vg = next((vg.name for vg in cloth_obj.vertex_groups if vg.name.lower().startswith(SPRING_PREFIX)), "")
    deform_names = [b.name for b in arm.data.bones if b.use_deform] if arm is not None else []
    vg_col = {cloth_obj.vertex_groups[bn].index: i for i, bn in enumerate(deform_names) if bn in cloth_obj.vertex_groups}
    pin_i = cloth_obj.vertex_groups[pin_vg].index if (pin_vg and pin_vg in cloth_obj.vertex_groups) else -1
    spr_i = cloth_obj.vertex_groups[spr_vg].index if (spr_vg and spr_vg in cloth_obj.vertex_groups) else -1
    pin_w, spr_w = (np.zeros(nv, np.float64) if pin_i >= 0 else None), (np.zeros(nv, np.float64) if spr_i >= 0 else None)
    ex_w = np.zeros((nv, len(deform_names)), np.float64) if deform_names else None
    for vi, v in enumerate(me.vertices):
        for g in v.groups:
            if g.group == pin_i: pin_w[vi] = float(g.weight)
            if g.group == spr_i: spr_w[vi] = float(g.weight)
            if ex_w is not None and g.group in vg_col: ex_w[vi, vg_col[g.group]] = float(g.weight)
    ff, _fm, pin_m = classify_cloth_free_mask(verts, pin_weights=pin_w, spring_weights=spr_w)
    b_heads = np.array([tuple(arm.data.bones[bn].head_local) for bn in deform_names], np.float64) if (arm is not None and deform_names) else None
    anc = anchor_bone if (arm is not None and anchor_bone and anchor_bone in arm.data.bones) else infer_anchor_bone(deform_names, ex_w, pin_m, verts, bone_heads=b_heads)
    bpc, req_c = max(2, min(5, int(bones_per_chain))), int(num_chains)
    if max_bones_to_add is not None:
        if (max_b := max(0, int(max_bones_to_add))) < 2:
            return {"cloth_object": cloth_obj.name, "armature": arm.name if arm else None, "anchor_bone": anc, "chains_created": 0, "bones_created": 0, "bone_names": [], "skipped_budget": True}
        bpc = min(bpc, max_b); max_c = max(1, max_b // bpc); req_c = min(req_c, max_c) if req_c > 0 else max_c
    anim_src, frames, frame_verts, anchor_mats, max_disp = (anim_source_obj or cloth_obj), [], None, None, 0.0
    if bake_animation and any(m.type in ("CLOTH", "MESH_CACHE", "MESH_SEQUENCE_CACHE") for m in anim_src.modifiers):
        fs = int(scn.frame_start if frame_start is None else frame_start)
        fe = int(min(scn.frame_end, fs + 240) if frame_end is None else frame_end)
        if fe > fs:
            src_arm = find_body_armature(anim_src) if anim_source_obj is not None else arm
            eval_arm = src_arm if (src_arm is not None and (not anc or anc in src_arm.data.bones)) else arm
            frames, frame_verts, anchor_mats, max_disp = _sample_cloth_frames_blender(anim_src, eval_arm, arm_inv, scn, vlay, fs, fe, vids=anim_source_vids, anchor_bone=anc)
            if frame_verts is not None and frame_verts.shape[1] != nv:
                raise ValueError(f"convert_cloth_to_bones: sampled cloth vertices ({frame_verts.shape[1]}) != cloth mesh ({nv})")
    if arm is None:
        ad = bpy.data.armatures.new(f"{cloth_obj.name[:44]}_ClothRig")
        arm = bpy.data.objects.new(ad.name, ad); arm.matrix_world = cloth_obj.matrix_world.copy(); scn.collection.objects.link(arm)
    panels = segment_cloth_panels(verts, edges, ff, num_chains=req_c)
    if max_bones_to_add is not None and len(panels) * bpc > int(max_bones_to_add):
        panels = panels[:max(1, int(max_bones_to_add) // bpc)]
    chains, spring_meta = fit_cloth_bone_chains(verts, panels, ff, anchor_bone=anc, bones_per_chain=bpc, prefix=(prefix or cloth_obj.name).replace(" ", "_"))
    created_names = _add_chain_bones(arm, chains, vlay)
    for sm, ch in zip(spring_meta, chains):
        sm["bones"] = [b["name"] for b in ch]
        for b in ch:
            prop = json.dumps({k: b[k] for k in ("chain_index", "bone_index", "stiffness", "drag", "gravity_power", "hit_radius")})
            for col_b in (arm.data.bones, arm.pose.bones if arm.pose else ()):
                if b["name"] in col_b: col_b[b["name"]]["angelo_spring_chain"] = prop
    try: prev_meta = json.loads(str(arm["angelo_spring_chains"])) if "angelo_spring_chains" in arm else []
    except Exception: prev_meta = []
    arm["angelo_spring_chains"] = json.dumps(prev_meta + spring_meta)
    all_names, w_mat, w_stats = compute_cloth_bone_weights(verts, chains, ff, anchor_bone=anc, existing_bone_names=deform_names, existing_weights=ex_w, max_influences=max_influences)
    for bn in set(deform_names) | set(all_names):
        if bn in cloth_obj.vertex_groups and nv > 0: cloth_obj.vertex_groups[bn].remove(list(range(nv)))
    for ci, bn in enumerate(all_names):
        vg, buckets = cloth_obj.vertex_groups.get(bn) or cloth_obj.vertex_groups.new(name=bn), {}
        for vi in np.flatnonzero(w_mat[:, ci] > 1e-5).tolist(): buckets.setdefault(round(float(w_mat[vi, ci]), 5), []).append(vi)
        for wv, vlist in buckets.items(): vg.add(vlist, wv, "REPLACE")
    (next((m for m in cloth_obj.modifiers if m.type == "ARMATURE"), None) or cloth_obj.modifiers.new(name="Armature", type="ARMATURE")).object = arm
    action_name, baked_frames, fit_rms = None, 0, 0.0
    if frame_verts is not None and max_disp > 1e-4:
        cloth_cols = [all_names.index(bn) for bn in created_names]
        rest_mats = {bn: np.asarray(arm.data.bones[bn].matrix_local.to_3x3(), np.float64) for bn in created_names}
        quats, fit_st = fit_bone_rotations_procrustes(verts, frame_verts, chains, w_mat[:, cloth_cols], rest_bone_mats=rest_mats, anchor_transforms=anchor_mats)
        fit_rms = float(fit_st["rms_fit_err_m"])
        if arm.animation_data is None: arm.animation_data_create()
        arm.animation_data.action = arm.animation_data.action or bpy.data.actions.new(f"{arm.name[:42]}_ClothBake")
        action_name, baked_frames = arm.animation_data.action.name, len(frames)
        for mi, bn in enumerate(created_names):
            pb = arm.pose.bones[bn]; pb.rotation_mode = "QUATERNION"
            for fi, fr in enumerate(frames):
                pb.rotation_quaternion = Quaternion(quats[fi, mi].tolist()); pb.keyframe_insert(data_path="rotation_quaternion", frame=int(fr))
    removed_mods = []
    for m in list(cloth_obj.modifiers):
        if m.type in ("CLOTH", "MESH_CACHE", "MESH_SEQUENCE_CACHE"):
            removed_mods.append(m.name)
            cloth_obj.modifiers.remove(m) if remove_cloth_modifier else (setattr(m, "show_viewport", False), setattr(m, "show_render", False))
    return {
        "cloth_object": cloth_obj.name, "armature": arm.name, "anchor_bone": anc, "chains_created": len(chains),
        "bones_created": len(created_names), "bone_names": created_names, "max_influences": w_stats["max_influences"],
        "weight_sum_err": round(w_stats["weight_sum_err"], 6), "baked_frames": baked_frames, "action_name": action_name,
        "procrustes_rms_m": fit_rms, "cloth_modifiers_removed": removed_mods, "spring_metadata": spring_meta,
    }


if bpy is not None:
    class ANGELO_OT_cloth_to_bones(bpy.types.Operator):
        bl_idname = "angelo.cloth_to_bones"
        bl_label = "Cloth Simulation to Phone Bones"
        bl_description = "Convert simulated or tagged hanging cloth panels into lightweight bone chains"
        bl_options = {"REGISTER", "UNDO"}
        anchor_bone: bpy.props.StringProperty(name="Anchor Bone", default="")
        num_chains: bpy.props.IntProperty(name="Chains (0=Auto)", default=0, min=0, max=12)
        bones_per_chain: bpy.props.IntProperty(name="Bones per Chain", default=3, min=2, max=5)
        max_influences: bpy.props.IntProperty(name="Max Influences", default=4, min=1, max=4)
        bake_animation: bpy.props.BoolProperty(name="Bake Cloth Animation", default=True)
        remove_cloth_modifier: bpy.props.BoolProperty(name="Remove Cloth Modifier", default=True)

        @classmethod
        def poll(cls, context): return getattr(context, "active_object", None) is not None and context.active_object.type == "MESH"

        def execute(self, context):
            res = convert_cloth_to_bones(
                context.active_object, anchor_bone=self.anchor_bone.strip() or None, num_chains=self.num_chains,
                bones_per_chain=self.bones_per_chain, max_influences=self.max_influences, bake_animation=self.bake_animation,
                remove_cloth_modifier=self.remove_cloth_modifier, scene=context.scene, view_layer=context.view_layer,
            )
            from .ui_text import rpt_
            self.report({"INFO"}, rpt_("Cloth->Bones: {chains} chains, {bones} bones on {armature}", chains=res["chains_created"], bones=res["bones_created"], armature=res["armature"]))
            return {"FINISHED"}

    def register(): bpy.utils.register_class(ANGELO_OT_cloth_to_bones)
    def unregister(): bpy.utils.unregister_class(ANGELO_OT_cloth_to_bones)
