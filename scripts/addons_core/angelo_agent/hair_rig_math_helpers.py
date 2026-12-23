# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python hair skinning weight and body collider helpers for ``hair_rig_math`` (NO_NUMPY_OK)."""

from collections import defaultdict
import math

from .hair_strand_math import (
    v_add,
    v_dot,
    v_scale,
    v_sub,
)


def _project_point_to_chain_t(pt, chain_bones):
    """Project 3D point onto a bone chain, returning continuous ``s in [0, len(chain_bones)]``."""
    best_d2 = 1e30
    best_s = 0.0
    for bi, b in enumerate(chain_bones):
        h = b["head"]
        t = b["tail"]
        ab = v_sub(t, h)
        ab2 = v_dot(ab, ab)
        u = max(0.0, min(1.0, v_dot(v_sub(pt, h), ab) / ab2)) if ab2 > 1e-12 else 0.0
        proj = v_add(h, v_scale(ab, u))
        d = v_sub(pt, proj)
        d2 = v_dot(d, d)
        if d2 < best_d2:
            best_d2 = d2
            best_s = bi + u
    return best_s


def compute_smooth_hair_weights(
    verts,
    faces,
    analysis,
    rig_plan,
    *,
    head_bone="Head",
    root_pin_v=0.14,
    smooth_iters=2,
    max_influences=4,
):
    """Compute root-pinned, strand-isolated smooth normalized vertex weights (max 4 influences).

    * Root attachments (``v <= root_pin_v``) are pinned strictly to ``head_bone = 1.0``.
    * Interior/tip vertices blend smoothly along their assigned chain bones via Gaussian/linear falloff.
    * Topological Laplacian smoothing runs strictly inside each strand's face connectivity.
    * Re-pins roots, prunes to ``<= max_influences``, and renormalizes every vertex to ``sum == 1.0``.
    """
    n_v = len(verts)
    chains = rig_plan["chains"]
    strand_to_chain = rig_plan["strand_to_chain"]
    max_inf = max(1, int(max_influences))
    pin_v = max(0.0, min(0.5, float(root_pin_v)))

    # Default every vertex to Head = 1.0 (covers scalp caps, accessories, unresolved pieces safely!)
    weights = [{head_bone: 1.0} for _ in range(n_v)]
    pinned_roots = set()

    # Build strand-isolated vertex adjacency for clean non-bleeding weight smoothing
    strand_adj = {}
    for si, strand in enumerate(analysis.strands):
        ci = strand_to_chain.get(si)
        if ci is None or ci >= len(chains):
            continue
        chain = chains[ci]
        bones = chain["bones"]
        n_b = len(bones)
        if n_b == 0:
            continue

        # Build vertex -> normalized V along strand
        vert_v = {}
        tot_arc = max(1e-5, strand.length)
        for ri, ring in enumerate(strand.rings):
            vf = (strand.arc_lengths[ri] / tot_arc) if ri < len(strand.arc_lengths) else (ri / max(1, len(strand.rings) - 1))
            for vi in ring:
                vert_v[vi] = vf
        if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
            vert_v[strand.tip_vertex] = 1.0

        # Adjacency restricted strictly to faces of this strand
        adj = defaultdict(set)
        for fi in strand.face_indices:
            f = faces[fi]
            k = len(f)
            for i in range(k):
                a, b = f[i], f[(i + 1) % k]
                adj[a].add(b)
                adj[b].add(a)
        strand_adj[si] = adj

        for vi in strand.vertex_indices:
            vf = vert_v.get(vi, 0.5)
            if vf <= pin_v or (strand.rings and vi in strand.rings[0]):
                weights[vi] = {head_bone: 1.0}
                pinned_roots.add(vi)
                continue

            # Smooth blend from Head into dynamic hair bones over [pin_v, pin_v + 0.22]
            dyn_blend = min(1.0, (vf - pin_v) / max(0.06, 0.22))
            dyn_blend = dyn_blend * dyn_blend * (3.0 - 2.0 * dyn_blend)
            s_param = _project_point_to_chain_t(verts[vi], bones)

            # Smooth Gaussian kernel across bone centers (bi + 0.5) along chain
            sigma = 0.72
            bone_raw = {}
            for bi, b in enumerate(bones):
                d = s_param - (bi + 0.5)
                val = math.exp(-0.5 * (d / sigma) ** 2)
                if val > 1e-4:
                    bone_raw[b["name"]] = val
            b_sum = sum(bone_raw.values())
            if b_sum <= 1e-9:
                bone_raw = {bones[min(n_b - 1, max(0, int(s_param)))]["name"]: 1.0}
                b_sum = 1.0

            vw = {}
            head_w = 1.0 - dyn_blend
            if head_w > 1e-4:
                vw[head_bone] = head_w
            for bname, val in bone_raw.items():
                vw[bname] = dyn_blend * (val / b_sum)
            weights[vi] = vw

    # Strand-isolated Laplacian weight smoothing (matches Ameli3's Smooth Vertex Weights Factor=1.0, Iters=2)
    for _ in range(max(0, int(smooth_iters))):
        next_w = [dict(w) for w in weights]
        for si, adj in strand_adj.items():
            for vi, nbs in adj.items():
                if vi in pinned_roots or not nbs:
                    continue
                accum = defaultdict(float)
                # Blend 50% self + 50% mean neighbor weights
                for bname, val in weights[vi].items():
                    accum[bname] += 0.5 * val
                inv_n = 0.5 / len(nbs)
                for nb in nbs:
                    for bname, val in weights[nb].items():
                        accum[bname] += inv_n * val
                next_w[vi] = dict(accum)
        weights = next_w

    # Re-pin root attachments, prune to <= max_influences, and strictly normalize every vertex to 1.0
    max_sum_err = 0.0
    max_inf_used = 0
    root_err_max = 0.0
    for vi in range(n_v):
        if vi in pinned_roots:
            weights[vi] = {head_bone: 1.0}
        items = sorted(((k, v) for k, v in weights[vi].items() if v > 1e-6), key=lambda x: x[1], reverse=True)
        items = items[:max_inf]
        if not items:
            items = [(head_bone, 1.0)]
        tot = sum(v for _, v in items)
        normed = {k: v / tot for k, v in items}
        weights[vi] = normed

        err = abs(sum(normed.values()) - 1.0)
        if err > max_sum_err:
            max_sum_err = err
        if len(normed) > max_inf_used:
            max_inf_used = len(normed)
        if vi in pinned_roots:
            re = abs(normed.get(head_bone, 0.0) - 1.0)
            if re > root_err_max:
                root_err_max = re

    return {
        "weights": weights,
        "pinned_root_count": len(pinned_roots),
        "metrics": {
            "max_weight_sum_err": round(max_sum_err, 9),
            "max_influences_used": max_inf_used,
            "root_head_err_max": round(root_err_max, 9),
            "pinned_root_verts": len(pinned_roots),
        },
    }


def fit_avatar_body_colliders(
    head_center=(0.0, 0.0, 0.0),
    head_radii=(0.10, 0.11, 0.12),
    *,
    bone_positions=None,
):
    """Build calibrated Head, Neck, Chest/Torso, and UpperArm/Forearm colliders in meters.

    Uses actual avatar skeleton ``bone_positions`` (dict ``slot -> (head_xyz, tail_xyz)``) when
    provided, or falls back to anatomical humanoid proportions derived from ``(head_center, head_radii)``.
    """
    hc = tuple(float(c) for c in head_center)
    rx, ry, rz = (max(0.03, float(r)) for r in head_radii)
    bp = bone_positions or {}
    colliders = []

    # 1. Head sphere collider
    colliders.append({
        "name": "Collider_Head",
        "group": "head",
        "bone": "Head",
        "shape": "sphere",
        "head": [round(hc[0], 5), round(hc[1], 5), round(hc[2], 5)],
        "tail": [round(hc[0], 5), round(hc[1], 5), round(hc[2], 5)],
        "radius": round(max(rx, ry) * 0.94, 5),
    })

    # 2. Neck capsule
    neck_h = bp.get("Neck", ((hc[0], hc[1] + 0.08 * ry, hc[2] - 1.65 * rz), (hc[0], hc[1] + 0.04 * ry, hc[2] - 0.95 * rz)))
    colliders.append({
        "name": "Collider_Neck",
        "group": "torso",
        "bone": "Neck",
        "shape": "capsule",
        "head": [round(c, 5) for c in neck_h[0]],
        "tail": [round(c, 5) for c in neck_h[1]],
        "radius": round(rx * 0.48, 5),
    })

    # 3. Chest / Torso capsule (prevents long back hair & twintails from clipping torso)
    chest_h = bp.get("Chest", ((hc[0], hc[1] + 0.05 * ry, hc[2] - 3.3 * rz), (hc[0], hc[1] + 0.04 * ry, hc[2] - 1.75 * rz)))
    colliders.append({
        "name": "Collider_Chest",
        "group": "torso",
        "bone": "Chest",
        "shape": "capsule",
        "head": [round(c, 5) for c in chest_h[0]],
        "tail": [round(c, 5) for c in chest_h[1]],
        "radius": round(rx * 1.25, 5),
    })

    # 4. Left & Right UpperArm + Forearm capsules (matches Ameli3's arm collider test!)
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        ua_key = f"UpperArm_{side}"
        fa_key = f"Forearm_{side}"
        ua = bp.get(ua_key, (
            (hc[0] + sgn * 1.45 * rx, hc[1] + 0.05 * ry, hc[2] - 1.75 * rz),
            (hc[0] + sgn * 2.60 * rx, hc[1] + 0.02 * ry, hc[2] - 2.90 * rz),
        ))
        fa = bp.get(fa_key, (
            ua[1],
            (hc[0] + sgn * 3.55 * rx, hc[1] - 0.08 * ry, hc[2] - 4.05 * rz),
        ))
        colliders.append({
            "name": f"Collider_UpperArm_{side}",
            "group": "arms",
            "bone": ua_key,
            "shape": "capsule",
            "head": [round(c, 5) for c in ua[0]],
            "tail": [round(c, 5) for c in ua[1]],
            "radius": round(rx * 0.44, 5),
        })
        colliders.append({
            "name": f"Collider_Forearm_{side}",
            "group": "arms",
            "bone": fa_key,
            "shape": "capsule",
            "head": [round(c, 5) for c in fa[0]],
            "tail": [round(c, 5) for c in fa[1]],
            "radius": round(rx * 0.36, 5),
        })
    return colliders
