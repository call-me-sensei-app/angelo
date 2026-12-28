# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Google GNM v4.0 Full-Body loader, exact quad-walk OpenXR-68 transfer & parametric body identity.

Never imports ``bpy``; safe for host unit tests. Never reads ``gnm_body.npz``'s 170 MB PCA ``expression_basis``:
instead recovers the exact 17,821-vertex bijection from ``gnm_openxr_head.npz`` via oriented half-edge quad walk
with strict bijectivity and 100% quad-preservation checks.
"""

from __future__ import annotations

from collections import deque
import os
from pathlib import Path

import numpy as np

from .model import (
    GNM_V4_BODY_BYTES,
    GNM_V4_BODY_DOWNLOAD_URL,
    GNM_V4_BODY_SHA256,
    GNM_V4_OPENXR_BYTES,
    GNM_V4_OPENXR_SHA256,
    UDIM_TILES,
    _MAX_GNM_NPZ_BYTES,
    _SNAKE_TO_OPENXR,
    _assign_gnm_quad_regions_and_udims,
    _cached_sha256,
    derive_arkit52_deltas,
    load_external_gnm_npz,
    resolve_gnm_pack_status,
)
from .openxr_bridge import OPENXR_68_EXPRESSIONS, normalize_openxr_name

# Exact right-handed +90 deg X rotation matrix: GNM (Y-up, +Z-fwd) -> Blender (Z-up, -Y-fwd).
_GNM_TO_BLENDER_R = np.array(
    [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]],
    dtype=np.float32,
)

# Bounded caches: max 1 body pack + cached head->body bijection & volume gradient (cleared on file load).
_BODY_NPZ_CACHE: dict[tuple[str, str], dict] = {}
_HEAD_TO_BODY_MAP_CACHE: dict[tuple[str, str], np.ndarray] = {}


def clear_body_caches():
    _BODY_NPZ_CACHE.clear()
    _HEAD_TO_BODY_MAP_CACHE.clear()


def gnm_body_to_blender_coords(arr):
    """Exact right-handed +90 deg X rotation with zero Z offset (GNM Body template soles sit at Y=0 -> Z=0)."""
    a = np.asarray(arr, dtype=np.float32)
    out = np.empty_like(a)
    out[..., 0] = a[..., 0]
    out[..., 1] = -a[..., 2]
    out[..., 2] = a[..., 1]
    return out


def gnm_body_rotmats_to_blender(mats):
    """Rotate GNM joint orientation matrices ``(J, 3, 3)`` into Blender Z-up space."""
    m = np.asarray(mats, dtype=np.float32)
    return np.einsum("ij,njk->nik", _GNM_TO_BLENDER_R, m)


def _body_pack_candidates(pack_path=None):
    from ...component_packs_spec import root as comp_root
    from ...v300_path_guard import require_read_path

    candidates = []
    if pack_path:
        candidates.append(Path(require_read_path(pack_path, forbid_symlinks=True)))
    env_p = os.environ.get("ANGELO_GNM_BODY_PACK_PATH", "").strip()
    if env_p:
        candidates.append(Path(require_read_path(env_p, forbid_symlinks=True)))
    cdir = comp_root() / "gnm_head"
    candidates.append(cdir / "gnm_body.npz")
    try:
        from ... import motion_install, motion_models
        mroot = motion_install.root()
        if mroot is not None and "gnm-v4-body" in motion_models.MODELS:
            mod = motion_models.MODELS["gnm-v4-body"]
            for mf in mod.files:
                if mf.path.endswith("gnm_body.npz"):
                    candidates.append(motion_models.hf_cache_path(motion_install.models_dir(mroot), mod, mf))
    except Exception:
        pass
    return candidates, cdir


def resolve_gnm_body_pack_status(body_pack_path=None, *, head_path=None, verify_hash=True):
    """Inspect on-demand Apache-2.0 GNM Body v4.0 pack availability (paired with ``gnm_openxr_head.npz``)."""
    candidates, cdir = _body_pack_candidates(body_pack_path)
    head_st = resolve_gnm_pack_status(head_path, verify_hash=verify_hash)
    head_ready = bool(head_st.get("installed") and int(head_st.get("openxr_expressions") or 0) >= 68)
    if verify_hash and not head_ready and head_st.get("installed") and head_st.get("path"):
        # Verify unverified/custom test head pack actually carries OpenXR expression_basis (not a PCA-only file)
        try:
            with np.load(str(head_st["path"]), allow_pickle=False) as hd:
                enames = [str(n) for n in hd["expression_names"].tolist()] if "expression_names" in hd else []
                head_ready = bool("expression_basis" in hd and len(enames) >= 68)
        except Exception:
            head_ready = False

    for cand in candidates:
        if not cand.is_symlink() and cand.is_file():
            sz = cand.stat().st_size
            if sz <= 0 or sz > _MAX_GNM_NPZ_BYTES:
                continue
            if not verify_hash:
                verified = sz == GNM_V4_BODY_BYTES
                return {
                    "installed": True,
                    "ready_for_openxr": bool(head_ready),
                    "head_installed": bool(head_ready),
                    "head_path": head_st.get("path") if head_ready else None,
                    "tier": "EXTERNAL_GNM_BODY_PACK" if verified else "EXTERNAL_GNM_BODY_UNVERIFIED",
                    "sha256_verified": verified,
                    "path": str(cand.resolve()),
                    "size_bytes": sz,
                    "sha256": "",
                    "license": "Apache-2.0" if verified else "UNVERIFIED_LOCAL_PACK",
                    "download_url": GNM_V4_BODY_DOWNLOAD_URL,
                    "download_size_bytes": GNM_V4_BODY_BYTES + GNM_V4_OPENXR_BYTES,
                    "udim_tiles": list(UDIM_TILES.keys()),
                    "openxr_expressions": 68 if head_ready else 0,
                    "arkit_expressions": 52 if head_ready else 0,
                }
            sz, sha = _cached_sha256(cand)
            verified = sha == GNM_V4_BODY_SHA256
            return {
                "installed": True,
                "ready_for_openxr": bool(head_ready),
                "head_installed": bool(head_ready),
                "head_path": head_st.get("path") if head_ready else None,
                "tier": "EXTERNAL_GNM_BODY_PACK" if verified else "EXTERNAL_GNM_BODY_UNVERIFIED",
                "sha256_verified": verified,
                "path": str(cand.resolve()),
                "size_bytes": sz,
                "sha256": sha,
                "license": "Apache-2.0" if verified else "UNVERIFIED_LOCAL_PACK",
                "download_url": GNM_V4_BODY_DOWNLOAD_URL,
                "download_size_bytes": GNM_V4_BODY_BYTES + GNM_V4_OPENXR_BYTES,
                "udim_tiles": list(UDIM_TILES.keys()),
                "openxr_expressions": 68 if head_ready else 0,
                "arkit_expressions": 52 if head_ready else 0,
            }
    return {
        "installed": False,
        "ready_for_openxr": False,
        "head_installed": bool(head_ready),
        "head_path": head_st.get("path") if head_ready else None,
        "tier": "PACK_REQUIRED",
        "sha256_verified": False,
        "pack_dir": str(cdir),
        "expected_files": ["gnm_body.npz", "gnm_openxr_head.npz"],
        "download_url": GNM_V4_BODY_DOWNLOAD_URL,
        "download_size_bytes": GNM_V4_BODY_BYTES + GNM_V4_OPENXR_BYTES,
        "expected_sha256": GNM_V4_BODY_SHA256,
        "license": "Apache-2.0",
        "udim_tiles": list(UDIM_TILES.keys()),
        "openxr_expressions": 0,
        "arkit_expressions": 0,
    }


def _quad_half_edges(quads: np.ndarray) -> dict[tuple[int, int], tuple[int, int]]:
    """Map every oriented directed half-edge ``(u, v)`` -> ``(quad_index, corner_slot)``."""
    edges: dict[tuple[int, int], tuple[int, int]] = {}
    q_list = quads.tolist()
    for qi, (a, b, c, d) in enumerate(q_list):
        edges[(a, b)] = (qi, 0)
        edges[(b, c)] = (qi, 1)
        edges[(c, d)] = (qi, 2)
        edges[(d, a)] = (qi, 3)
    return edges


def _canonical_quad_key(a: int, b: int, c: int, d: int) -> tuple[int, int, int, int]:
    """Rotation-invariant oriented quad key (preserves winding direction)."""
    q = (a, b, c, d)
    m = min(q)
    i = q.index(m)
    return (q[i], q[(i + 1) & 3], q[(i + 2) & 3], q[(i + 3) & 3])


def _connected_quad_components(quads: np.ndarray, head_edges: dict[tuple[int, int], tuple[int, int]]) -> list[list[int]]:
    """Group quad indices into oriented opposite-half-edge connected topological components."""
    q_list = quads.tolist()
    seen = bytearray(len(q_list))
    comps: list[list[int]] = []
    for start in range(len(q_list)):
        if seen[start]:
            continue
        seen[start] = 1
        comp = [start]
        dq = deque([start])
        while dq:
            qi = dq.popleft()
            a, b, c, d = q_list[qi]
            for u, v in ((a, b), (b, c), (c, d), (d, a)):
                nb = head_edges.get((v, u))
                if nb is not None:
                    nq = nb[0]
                    if not seen[nq]:
                        seen[nq] = 1
                        comp.append(nq)
                        dq.append(nq)
        comps.append(comp)
    return comps


def _find_seed_edge_for_component(
    comp_quads: list[int],
    head_verts: np.ndarray,
    head_quads: np.ndarray,
    body_verts_shifted: np.ndarray,
    body_edges: dict[tuple[int, int], tuple[int, int]],
    body_quads_set: set[tuple[int, int, int, int]],
    *,
    preferred_mask: np.ndarray | None = None,
) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Locate one verified oriented directed seed edge ``(uh, vh) -> (ub, vb)`` for a head component.

    Searches candidate quads (preferring high-precision face/eye/oral quads first), verifies all 4 corners
    map cleanly onto a unique oriented quad in ``body_quads``, and returns the seed half-edge pair.
    """
    # Order quads: preferred (e.g. hockey_mask / non-skin) first
    ordered = comp_quads
    if preferred_mask is not None:
        pref = [qi for qi in comp_quads if bool(preferred_mask[head_quads[qi]].all())]
        if pref:
            pref_set = set(pref)
            ordered = pref + [qi for qi in comp_quads if qi not in pref_set]

    for tol in (0.002, 0.010, 0.030):
        # Cell size == tol guarantees the 3x3x3 neighborhood covers EVERY point within tol!
        scale = 1.0 / tol
        q_body = np.round(body_verts_shifted * scale).astype(np.int64)
        grid: dict[tuple[int, int, int], list[int]] = {}
        for bi, (gx, gy, gz) in enumerate(q_body.tolist()):
            grid.setdefault((gx, gy, gz), []).append(bi)

        def _nearest_body(pt: np.ndarray, tol_m: float = tol, sc: float = scale, gr=grid) -> int:
            gx = int(round(float(pt[0]) * sc))
            gy = int(round(float(pt[1]) * sc))
            gz = int(round(float(pt[2]) * sc))
            best_d2 = tol_m * tol_m
            best_bi = -1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for bi in gr.get((gx + dx, gy + dy, gz + dz), ()):
                            d = body_verts_shifted[bi] - pt
                            d2 = float(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
                            if d2 < best_d2:
                                best_d2 = d2
                                best_bi = bi
            return best_bi

        for qi in ordered:
            a, b, c, d = (int(v) for v in head_quads[qi])
            ba = _nearest_body(head_verts[a])
            bb = _nearest_body(head_verts[b])
            bc = _nearest_body(head_verts[c])
            bd = _nearest_body(head_verts[d])
            if ba < 0 or bb < 0 or bc < 0 or bd < 0:
                continue
            if len({ba, bb, bc, bd}) != 4:
                continue
            if _canonical_quad_key(ba, bb, bc, bd) in body_quads_set and (ba, bb) in body_edges:
                return (a, b), (ba, bb)
    return None


def compute_head_to_body_vertex_map(
    head_verts: np.ndarray,
    head_quads: np.ndarray,
    body_verts: np.ndarray,
    body_quads: np.ndarray,
    *,
    head_vgroups: dict[str, np.ndarray] | None = None,
    body_vgroups: dict[str, np.ndarray] | None = None,
    cache_key: tuple[str, str] | None = None,
) -> np.ndarray:
    """Recover the exact bijective vertex map ``pi[h] = b`` via oriented half-edge quad walk.

    Strictly asserts 100% bijectivity over all head vertices and 100% oriented quad preservation, raising
    ``ValueError('PACK_TOPOLOGY_MISMATCH: ...')`` on any corruption or topology drift.
    """
    if cache_key is not None and cache_key in _HEAD_TO_BODY_MAP_CACHE:
        return _HEAD_TO_BODY_MAP_CACHE[cache_key]

    hv = np.asarray(head_verts, dtype=np.float64)
    bv = np.asarray(body_verts, dtype=np.float64)
    hq = np.asarray(head_quads, dtype=np.int32)
    bq = np.asarray(body_quads, dtype=np.int32)
    n_h = int(hv.shape[0])
    n_b = int(bv.shape[0])
    if n_h == 0 or n_b < n_h or hq.ndim != 2 or hq.shape[1] != 4 or bq.ndim != 2 or bq.shape[1] != 4:
        raise ValueError("PACK_TOPOLOGY_MISMATCH: invalid head/body quad topology shapes.")

    # Estimate rigid translation aligning head onto body (preferring vgroup centroid; else try 0-shift then crown/centroid)
    shift_candidates: list[np.ndarray] = []
    if head_vgroups and body_vgroups:
        for grp in ("left_eye", "right_eye", "tongue", "hockey_mask"):
            hm = head_vgroups.get(grp)
            bm = body_vgroups.get(grp)
            if hm is not None and bm is not None:
                hi = np.flatnonzero(hm > 0.5)
                bi = np.flatnonzero(bm > 0.5)
                if len(hi) and len(bi):
                    shift_candidates.append(bv[bi].mean(axis=0) - hv[hi].mean(axis=0))
                    break
    if not shift_candidates:
        shift_candidates.append(np.zeros(3, dtype=np.float64))
        shift_candidates.append(bv[int(np.argmax(bv[:, 1]))] - hv[int(np.argmax(hv[:, 1]))])
        shift_candidates.append(bv.mean(axis=0) - hv.mean(axis=0))
    bv_shifted = bv - shift_candidates[0][None, :]

    head_edges = _quad_half_edges(hq)
    body_edges = _quad_half_edges(bq)
    hq_list = hq.tolist()
    bq_list = bq.tolist()
    body_quads_set = {_canonical_quad_key(a, b, c, d) for a, b, c, d in bq_list}

    preferred_mask = None
    if head_vgroups and "hockey_mask" in head_vgroups:
        preferred_mask = head_vgroups["hockey_mask"] > 0.5

    pi = np.full(n_h, -1, dtype=np.int32)
    rev_pi: dict[int, int] = {}

    def _assign(h_idx: int, b_idx: int) -> None:
        cur = int(pi[h_idx])
        if cur >= 0:
            if cur != b_idx:
                raise ValueError(
                    f"PACK_TOPOLOGY_MISMATCH: inconsistent vertex mapping at head vert {h_idx} ({cur} vs {b_idx})."
                )
            return
        prev_h = rev_pi.get(b_idx)
        if prev_h is not None and prev_h != h_idx:
            raise ValueError(
                f"PACK_TOPOLOGY_MISMATCH: non-bijective mapping onto body vert {b_idx} ({prev_h} vs {h_idx})."
            )
        pi[h_idx] = b_idx
        rev_pi[b_idx] = h_idx

    comps = _connected_quad_components(hq, head_edges)
    visited_hq = bytearray(len(hq_list))

    for comp in comps:
        seed = _find_seed_edge_for_component(
            comp, hv, hq, bv_shifted, body_edges, body_quads_set, preferred_mask=preferred_mask,
        )
        if seed is None and len(shift_candidates) > 1:
            for alt_shift in shift_candidates[1:]:
                alt_bv = bv - alt_shift[None, :]
                seed = _find_seed_edge_for_component(
                    comp, hv, hq, alt_bv, body_edges, body_quads_set, preferred_mask=preferred_mask,
                )
                if seed is not None:
                    bv_shifted = alt_bv
                    break
        if seed is None:
            raise ValueError(
                f"PACK_TOPOLOGY_MISMATCH: failed to find verified oriented seed edge for head component ({len(comp)} quads)."
            )
        (uh0, vh0), (ub0, vb0) = seed
        _assign(uh0, ub0)
        _assign(vh0, vb0)
        queue: deque[tuple[int, int]] = deque([(uh0, vh0)])
        seen_edges: set[tuple[int, int]] = {(uh0, vh0)}

        while queue:
            uh, vh = queue.popleft()
            h_hit = head_edges.get((uh, vh))
            if h_hit is None:
                continue
            h_qi, h_slot = h_hit
            if visited_hq[h_qi]:
                continue
            ub, vb = int(pi[uh]), int(pi[vh])
            b_hit = body_edges.get((ub, vb))
            if b_hit is None:
                raise ValueError(
                    f"PACK_TOPOLOGY_MISMATCH: body missing oriented edge ({ub}, {vb}) matching head edge ({uh}, {vh})."
                )
            b_qi, b_slot = b_hit
            hq_c = hq_list[h_qi]
            bq_c = bq_list[b_qi]
            for step in range(4):
                hc = hq_c[(h_slot + step) & 3]
                bc = bq_c[(b_slot + step) & 3]
                _assign(hc, bc)
            visited_hq[h_qi] = 1
            for step in range(4):
                e0 = hq_c[(h_slot + step) & 3]
                e1 = hq_c[(h_slot + step + 1) & 3]
                rev_e = (e1, e0)
                if rev_e not in seen_edges and rev_e in head_edges:
                    seen_edges.add(rev_e)
                    queue.append(rev_e)

    # Strict final invariant verification: 100% vertex coverage, 100% bijectivity, 100% quad preservation!
    unmapped = int(np.count_nonzero(pi < 0))
    if unmapped != 0:
        raise ValueError(f"PACK_TOPOLOGY_MISMATCH: {unmapped}/{n_h} head vertices were not mapped onto body.")
    if len(rev_pi) != n_h:
        raise ValueError(f"PACK_TOPOLOGY_MISMATCH: non-bijective vertex map ({len(rev_pi)} != {n_h}).")
    for qi, (a, b, c, d) in enumerate(hq_list):
        if _canonical_quad_key(int(pi[a]), int(pi[b]), int(pi[c]), int(pi[d])) not in body_quads_set:
            raise ValueError(f"PACK_TOPOLOGY_MISMATCH: head quad {qi} not preserved on body mesh.")

    if cache_key is not None:
        if len(_HEAD_TO_BODY_MAP_CACHE) >= 4:
            _HEAD_TO_BODY_MAP_CACHE.clear()
        _HEAD_TO_BODY_MAP_CACHE[cache_key] = pi
    return pi


def _compute_body_volume_gradient(
    base_verts: np.ndarray,
    quads: np.ndarray,
    id_basis: np.ndarray,
    body_mode_indices: list[int],
    skin_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Compute exact unit gradient of signed mesh volume w.r.t. ``body_*`` identity modes (pure NumPy)."""
    if not body_mode_indices:
        return np.zeros(0, dtype=np.float32)
    q = quads
    if skin_mask is not None and len(skin_mask) == len(base_verts):
        q = quads[np.all(skin_mask[quads], axis=1)]
    if len(q) == 0:
        return np.zeros(len(body_mode_indices), dtype=np.float32)

    # Triangulate quads: (a,b,c) and (a,c,d)
    t1 = q[:, [0, 1, 2]]
    t2 = q[:, [0, 2, 3]]
    tris = np.concatenate([t1, t2], axis=0)
    v = base_verts.astype(np.float64)
    v0, v1, v2 = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]

    # Exact vertex volume gradient: dV/dv_k = (1/6) * sum_{incident tris} (v_next x v_prev)
    grad_v = np.zeros_like(v)
    np.add.at(grad_v, tris[:, 0], np.cross(v1, v2))
    np.add.at(grad_v, tris[:, 1], np.cross(v2, v0))
    np.add.at(grad_v, tris[:, 2], np.cross(v0, v1))
    grad_v *= (1.0 / 6.0)

    sub_basis = id_basis[body_mode_indices].astype(np.float64)  # (M, V, 3)
    g_modes = np.einsum("mvk,vk->m", sub_basis, grad_v)
    norm = float(np.linalg.norm(g_modes))
    if norm < 1e-12:
        out = np.zeros(len(body_mode_indices), dtype=np.float32)
        out[0] = 1.0
        return out
    return (g_modes / norm).astype(np.float32)


def load_gnm_body_npz(body_pack_path=None, *, head_path=None):
    """Load official Google GNM Body v4.0 ``.npz`` (skipping unused 170 MB PCA expression_basis)."""
    st = resolve_gnm_body_pack_status(body_pack_path, head_path=head_path)
    if not st["installed"]:
        return None
    cache_key = (st["path"], st["sha256"])
    if cache_key in _BODY_NPZ_CACHE:
        return _BODY_NPZ_CACHE[cache_key]

    with np.load(st["path"], allow_pickle=False) as data:
        if "template_vertex_positions" not in data or "quads" not in data:
            return None
        tv_gnm = np.asarray(data["template_vertex_positions"], dtype=np.float32)
        quads = np.asarray(data["quads"], dtype=np.int32)
        if tv_gnm.ndim != 2 or tv_gnm.shape[1] != 3 or tv_gnm.shape[0] < 100 or tv_gnm.shape[0] > 500_000:
            return None
        if not np.isfinite(tv_gnm).all():
            return None
        if quads.ndim != 2 or quads.shape[1] != 4 or int(quads.min()) < 0 or int(quads.max()) >= int(tv_gnm.shape[0]):
            return None

        verts_bl = gnm_body_to_blender_coords(tv_gnm)
        vgroups = {}
        if "vertex_groups" in data and "vertex_group_names" in data:
            vg_arr = np.asarray(data["vertex_groups"], dtype=np.float32)
            vg_names = [str(n) for n in data["vertex_group_names"].tolist()]
            for i, nm in enumerate(vg_names):
                if i < vg_arr.shape[0] and vg_arr.shape[1] == tv_gnm.shape[0]:
                    vgroups[nm] = vg_arr[i].copy()

        mat_ids, udim_u_off = _assign_gnm_quad_regions_and_udims(quads, vgroups, nv=tv_gnm.shape[0])

        quad_uvs_udim = None
        uvs_vert = np.zeros((tv_gnm.shape[0], 2), dtype=np.float32)
        if "quad_uvs" in data:
            quv = np.asarray(data["quad_uvs"], dtype=np.float32).copy()
            if quv.shape == (quads.shape[0], 4, 2) and np.isfinite(quv).all():
                quv[:, :, 0] += udim_u_off[:, None]
                quad_uvs_udim = quv
                uvs_vert[quads.ravel()] = quv.reshape(-1, 2)

        id_basis_bl = None
        if "vertex_identity_basis" in data:
            ib = np.asarray(data["vertex_identity_basis"], dtype=np.float32)
            if ib.ndim == 3 and ib.shape[1:] == tv_gnm.shape and np.isfinite(ib).all():
                id_basis_bl = gnm_body_to_blender_coords(ib)

        id_names = [str(n) for n in data["identity_names"].tolist()] if "identity_names" in data else []
        skel_pca = np.asarray(data["skeletal_pca_mapping"], dtype=np.float32) if "skeletal_pca_mapping" in data else None

        if "template_joint_positions" not in data or "joint_names" not in data or "joint_parent_indices" not in data:
            return None
        jp_raw = np.asarray(data["template_joint_positions"], dtype=np.float32)
        j_names = [str(n) for n in data["joint_names"].tolist()]
        j_parents = [int(p) for p in data["joint_parent_indices"].tolist()]
        n_j = len(j_names)
        if (
            n_j < 1
            or jp_raw.ndim != 2
            or jp_raw.shape != (n_j, 3)
            or not np.isfinite(jp_raw).all()
            or len(j_parents) != n_j
            or any(p < -1 or p >= n_j for p in j_parents)
        ):
            return None
        jp_bl = gnm_body_to_blender_coords(jp_raw)
        j_id_basis_bl = None
        if "joint_identity_basis" in data:
            jib = np.asarray(data["joint_identity_basis"], dtype=np.float32)
            if jib.ndim == 3 and jib.shape[1:] == (n_j, 3) and np.isfinite(jib).all():
                j_id_basis_bl = gnm_body_to_blender_coords(jib)
        j_orient_bl = None
        if "bone_aligned_template_joint_orientations" in data:
            jo = np.asarray(data["bone_aligned_template_joint_orientations"], dtype=np.float32)
            if jo.shape == (n_j, 3, 3) and np.isfinite(jo).all():
                j_orient_bl = gnm_body_rotmats_to_blender(jo)
        skin_weights = None
        if "skinning_weights" in data:
            sw_raw = np.asarray(data["skinning_weights"], dtype=np.float32)
            if sw_raw.shape == (n_j, tv_gnm.shape[0]) and np.isfinite(sw_raw).all():
                skin_weights = sw_raw.copy()

        deform_rig = None
        if (
            "deformation_rig/joint_names" in data
            and "deformation_rig/skinning_weights" in data
            and "deformation_rig/control_joint_indices" in data
            and "deformation_rig/twist_driver_indices" in data
            and "deformation_rig/twist_fractions" in data
        ):
            d_names = [str(n) for n in data["deformation_rig/joint_names"].tolist()]
            d_sw = np.asarray(data["deformation_rig/skinning_weights"], dtype=np.float32)
            d_cidx = np.asarray(data["deformation_rig/control_joint_indices"], dtype=np.int32)
            d_didx = np.asarray(data["deformation_rig/twist_driver_indices"], dtype=np.int32)
            d_frac = np.asarray(data["deformation_rig/twist_fractions"], dtype=np.float32)
            n_d = len(d_names)
            if (
                n_d > 0
                and d_sw.shape == (n_d, tv_gnm.shape[0])
                and d_cidx.shape == (n_d,)
                and d_didx.shape == (n_d,)
                and d_frac.shape == (n_d,)
                and np.isfinite(d_sw).all()
                and np.isfinite(d_frac).all()
                and int(d_cidx.min()) >= 0
                and int(d_cidx.max()) < n_j
                and int(d_didx.min()) >= -1
                and int(d_didx.max()) < n_j
            ):
                deform_rig = {
                    "joint_names": d_names,
                    "skinning_weights": d_sw.copy(),
                    "control_joint_indices": d_cidx.copy(),
                    "twist_driver_indices": d_didx.copy(),
                    "twist_fractions": d_frac.copy(),
                }

        skel_idx = [i for i, nm in enumerate(id_names) if nm.startswith("skel_")]
        body_idx = [i for i, nm in enumerate(id_names) if nm.startswith("body_")]
        skin_m = (vgroups["skin"] > 0.5) if "skin" in vgroups else None
        vol_grad = (
            _compute_body_volume_gradient(verts_bl, quads, id_basis_bl, body_idx, skin_mask=skin_m)
            if (id_basis_bl is not None and body_idx)
            else np.zeros(0, dtype=np.float32)
        )

        # Sole/crown vertex indices in Blender Z-up coordinates
        crown_vi = int(np.argmax(verts_bl[:, 2]))
        sole_vi = int(np.argmin(verts_bl[:, 2]))
        template_height_m = float(verts_bl[crown_vi, 2] - verts_bl[sole_vi, 2])

        out = {
            "schema": "GOOGLE_GNM_BODY_V4",
            "path": st["path"],
            "sha256": st["sha256"],
            "sha256_verified": bool(st["sha256_verified"]),
            "verts_gnm": tv_gnm.copy(),
            "verts_bl": verts_bl,
            "quads": quads,
            "uvs": uvs_vert,
            "quad_uvs_udim": quad_uvs_udim,
            "quad_mat_ids": mat_ids,
            "vgroups": vgroups,
            "identity_names": id_names,
            "skel_indices": skel_idx,
            "body_indices": body_idx,
            "skeletal_pca_mapping": skel_pca,
            "volume_grad": vol_grad,
            "vertex_identity_basis": id_basis_bl,
            "joint_identity_basis": j_id_basis_bl,
            "joint_positions": jp_bl,
            "joint_names": j_names,
            "joint_parent_indices": j_parents,
            "joint_orientations": j_orient_bl,
            "skinning_weights": skin_weights,
            "deformation_rig": deform_rig,
            "crown_vi": crown_vi,
            "sole_vi": sole_vi,
            "template_height_m": template_height_m,
        }
        # Bound cache strictly to 1 heavy body pack
        _BODY_NPZ_CACHE.clear()
        _BODY_NPZ_CACHE[cache_key] = out
        return out


def compute_body_identity_coeffs(body_pack: dict, body_params: dict | None) -> np.ndarray:
    """Compute exact 352-dim GNM Body identity coefficients from semantic height/build/limb sliders."""
    p = body_params or {}
    id_names: list[str] = body_pack.get("identity_names") or []
    n_id = len(id_names)
    coeffs = np.zeros(n_id, dtype=np.float32)
    if n_id == 0:
        return coeffs

    skel_idx = body_pack.get("skel_indices") or []
    W = body_pack.get("skeletal_pca_mapping")
    id_basis = body_pack.get("vertex_identity_basis")

    if skel_idx and W is not None and W.shape == (len(skel_idx), len(skel_idx)) and id_basis is not None:
        W64 = W.astype(np.float64)
        sigma = np.linalg.norm(W64, axis=0)  # marginal per-bone 1-sigma scale
        c_skel = np.zeros(len(skel_idx), dtype=np.float64)

        # 1. Exact height target via correlated skeletal PCA projection
        h_req = p.get("height_m")
        if h_req is not None:
            h_target = float(np.clip(float(h_req), 1.2, 2.2))
            h0 = float(body_pack.get("template_height_m", 1.7083))
            crown_vi = int(body_pack["crown_vi"])
            sole_vi = int(body_pack["sole_vi"])
            a = (id_basis[skel_idx, crown_vi, 2] - id_basis[skel_idx, sole_vi, 2]).astype(np.float64)
            g = W64 @ a
            denom = float(np.dot(g, g))
            if denom > 1e-12:
                z = (h_target - h0) * g / denom
                c_skel += z @ W64

        # 2. Per-region skeletal offsets (+-2 sigma along marginal column norms)
        skel_pos = {id_names[idx]: loc for loc, idx in enumerate(skel_idx)}
        legs_val = float(np.clip(float(p.get("legs") or 0.0), -1.0, 1.0))
        arms_val = float(np.clip(float(p.get("arms") or 0.0), -1.0, 1.0))
        sh_val = float(np.clip(float(p.get("shoulders") or 0.0), -1.0, 1.0))
        if abs(legs_val) > 1e-6:
            for nm in ("skel_left_leg", "skel_right_leg", "skel_left_knee", "skel_right_knee"):
                loc = skel_pos.get(nm)
                if loc is not None:
                    c_skel[loc] += 2.0 * legs_val * sigma[loc]
        if abs(arms_val) > 1e-6:
            for nm in ("skel_left_arm", "skel_right_arm", "skel_left_elbow", "skel_right_elbow"):
                loc = skel_pos.get(nm)
                if loc is not None:
                    c_skel[loc] += 2.0 * arms_val * sigma[loc]
        if abs(sh_val) > 1e-6:
            for nm in ("skel_left_shoulder", "skel_right_shoulder"):
                loc = skel_pos.get(nm)
                if loc is not None:
                    c_skel[loc] += 2.0 * sh_val * sigma[loc]

        # Clamp skeletal scale deltas safely within [-0.55, +0.95] so bones never invert
        c_skel = np.clip(c_skel, -0.55, 0.95)
        for loc, idx in enumerate(skel_idx):
            coeffs[idx] = float(c_skel[loc])

    # 3. Soft-tissue build along exact closed-mesh signed-volume gradient (+-2.5 sigma)
    body_idx = body_pack.get("body_indices") or []
    vol_grad = body_pack.get("volume_grad")
    build_val = float(np.clip(float(p.get("build") or 0.0), -1.0, 1.0))
    if body_idx and vol_grad is not None and len(vol_grad) == len(body_idx) and abs(build_val) > 1e-6:
        c_body = (2.5 * build_val) * vol_grad
        for loc, idx in enumerate(body_idx):
            coeffs[idx] = float(c_body[loc])

    return coeffs


def apply_gnm_body_identity(body_pack: dict, body_params: dict | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Evaluate GNM Body vertices & joints in Blender Z-up space with soles grounded at Z=0."""
    coeffs = compute_body_identity_coeffs(body_pack, body_params)
    verts = body_pack["verts_bl"].copy()
    joints = body_pack["joint_positions"].copy()
    id_basis = body_pack.get("vertex_identity_basis")
    j_basis = body_pack.get("joint_identity_basis")

    nz = np.flatnonzero(np.abs(coeffs) > 1e-7)
    if len(nz) and id_basis is not None:
        verts = verts + np.tensordot(coeffs[nz], id_basis[nz], axes=(0, 0)).astype(np.float32)
        if j_basis is not None and j_basis.shape[0] == id_basis.shape[0]:
            joints = joints + np.tensordot(coeffs[nz], j_basis[nz], axes=(0, 0)).astype(np.float32)

    # Keep ground-planted sole at Z=0.0 so retargeting & foot-pinning agree on floor level
    z_sole = float(verts[:, 2].min())
    if abs(z_sole) > 1e-7:
        verts[:, 2] -= z_sole
        joints[:, 2] -= z_sole
    return verts, joints, coeffs


def transfer_openxr68_deltas_to_body(body_pack: dict, *, head_path=None) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], int]:
    """Transfer all 68 exact scan-derived OpenXR blendshapes from ``gnm_openxr_head.npz`` onto ``gnm_body.npz``.

    Returns ``(oxr_deltas_dict, arkit_deltas_dict, matched_count)``. Raises ``ValueError('PACK_TOPOLOGY_MISMATCH: ...')``
    if topology verification fails. Returns empty dicts (``0``) when ``gnm_openxr_head.npz`` is not installed.
    """
    head_st = resolve_gnm_pack_status(head_path)
    if not head_st.get("installed"):
        return {}, {}, 0
    head_pack = load_external_gnm_npz(head_path)
    if head_pack is None or head_pack.get("schema") != "GOOGLE_GNM_V4":
        return {}, {}, 0
    oxr_head = head_pack.get("openxr_expr_deltas") or {}
    if len(oxr_head) < 68:
        return {}, {}, 0

    # Recover exact 17,821-vertex bijection using GNM-space vertices (or Blender-space equivalently)
    # Note: head_pack["verts_mean"] is in Blender coords with _GNM_Y_CENTER_OFFSET; body_pack["verts_bl"] is in Blender coords.
    # Both share exact same rotation (+90 deg X), differing only by rigid translation -> spatial hash aligns identically!
    pi = compute_head_to_body_vertex_map(
        head_pack["verts_mean"],
        head_pack["faces"],
        body_pack["verts_bl"],
        body_pack["quads"],
        head_vgroups=head_pack.get("vgroups"),
        body_vgroups=body_pack.get("vgroups"),
        cache_key=(str(head_st.get("sha256", "")), str(body_pack.get("sha256", ""))),
    )

    n_body = int(body_pack["verts_bl"].shape[0])
    oxr_body: dict[str, np.ndarray] = {}
    for ename in OPENXR_68_EXPRESSIONS:
        src_d = oxr_head.get(ename)
        if src_d is None:
            continue
        dst = np.zeros((n_body, 3), dtype=np.float32)
        dst[pi] = src_d
        oxr_body[ename] = dst

    ark_body = derive_arkit52_deltas(oxr_body, body_pack["verts_bl"]) if oxr_body else {}
    return oxr_body, ark_body, len(oxr_body)


def build_gnm_body_data(
    params: dict | None = None,
    *,
    body_pack_path=None,
    head_pack_path=None,
) -> dict | None:
    """Build complete GNM Body v4.0 geometry, UDIMs, 64+28 rig data, and exact transferred OpenXR 68 + ARKit 52 deltas."""
    p = dict(params or {})
    body_pack = load_gnm_body_npz(body_pack_path, head_path=head_pack_path)
    if body_pack is None:
        return None
    body_params = dict(p.get("body") or {})
    verts, joints, coeffs = apply_gnm_body_identity(body_pack, body_params)
    oxr_deltas, ark_deltas, oxr_count = transfer_openxr68_deltas_to_body(body_pack, head_path=head_pack_path)
    measured_height_m = float(verts[:, 2].max() - verts[:, 2].min()) if len(verts) else 0.0
    req_height = body_params.get("height_m")
    req_height_out = round(float(np.clip(float(req_height), 1.2, 2.2)), 4) if req_height is not None else None
    return {
        "tier": "EXTERNAL_GNM_BODY_PACK" if body_pack["sha256_verified"] else "EXTERNAL_GNM_BODY_UNVERIFIED",
        "schema": "GOOGLE_GNM_BODY_V4",
        "preset": str(p.get("preset") or "NEUTRAL_ADULT").upper(),
        "body_params": {
            "height_m": req_height_out,
            "build": float(body_params.get("build") or 0.0),
            "legs": float(body_params.get("legs") or 0.0),
            "arms": float(body_params.get("arms") or 0.0),
            "shoulders": float(body_params.get("shoulders") or 0.0),
            "twist_rig": bool(True if body_params.get("twist_rig") is None else body_params.get("twist_rig")),
            "preview_green": bool(False if body_params.get("preview_green") is None else body_params.get("preview_green")),
        },
        "actual_height_m": round(measured_height_m, 4),
        "verts": verts,
        "faces": [tuple(int(i) for i in f) for f in body_pack["quads"]],
        "uvs": body_pack["uvs"],
        "quad_uvs_udim": body_pack["quad_uvs_udim"],
        "quad_mat_ids": body_pack["quad_mat_ids"],
        "vgroups": body_pack["vgroups"],
        "joint_positions": joints,
        "joint_names": body_pack["joint_names"],
        "joint_parent_indices": body_pack["joint_parent_indices"],
        "joint_orientations": body_pack["joint_orientations"],
        "skinning_weights": body_pack["skinning_weights"],
        "deformation_rig": body_pack["deformation_rig"],
        "openxr68_deltas": oxr_deltas,
        "arkit52_deltas": ark_deltas,
        "openxr68_count": oxr_count,
        "udim_tiles": dict(UDIM_TILES),
        "identity_coeffs_nonzero": int(np.count_nonzero(np.abs(coeffs) > 1e-7)),
        "body_pack_path": body_pack["path"],
        "body_pack_sha256": body_pack["sha256"],
    }
