# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-skinning weight fallback and hygiene for Rig from Markers (``rig_auto_skin``).

* ``capsule_weights``: vectorized point-to-bone-segment fallback weights (top 4 deform bones, normalized) for any
  vertices left unweighted by Blender's heat solver on multi-part or thin-digit meshes.
* ``clean_weights``: cleans ONLY deform-bone groups (never user vertex groups) — removes finger-to-palm leakage
  beyond 1.5 finger radii behind the knuckles, suppresses cross-finger bleed between separated digits, smooths abrupt
  single-edge crease cuts (>0.45 jump), blends across elbows and knees and normalizes to at most 4 deform weights.
"""

import numpy as np

from . import rig_auto_transitions, rig_auto_twist_ramp, mesh_buffers
from .rig_auto_foot import blend_forefoot


def deform_names(rig):
    return {b.name for b in rig.data.bones if b.use_deform}


def _geometry(obj, rig):
    """Measure in world units about the mesh origin. The mesh and rig can have different unapplied scales."""
    co = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
    mesh_buffers.read_positions(obj.data, co.ravel())
    world = np.array(obj.matrix_world, dtype=np.float64)
    into = np.array(rig.matrix_world, dtype=np.float64)
    into[:3, 3] -= world[:3, 3]
    return co @ world[:3, :3].T, into


def unweighted_indices(obj, rig):
    deform = deform_names(rig)
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    if not groups:
        return np.arange(len(obj.data.vertices), dtype=np.int64)
    return np.array([v.index for v in obj.data.vertices
                     if not any(g.group in groups and g.weight > 0.0 for g in v.groups)], dtype=np.int64)


def capsule_weights(obj, rig, only_verts=None):
    """Distance-to-bone-segment fallback weights (top 4 deform bones, normalized) for unweighted vertices."""
    mesh = obj.data
    n = len(mesh.vertices)
    if not n:
        return
    verts_idx = np.arange(n, dtype=np.int64) if only_verts is None else np.asarray(only_verts, dtype=np.int64)
    if not len(verts_idx):
        return
    points, into = _geometry(obj, rig)
    pts = points[verts_idx]
    deform = [b for b in rig.data.bones if b.use_deform]
    if not deform:
        return
    heads = np.array([(into @ np.append(np.array(b.head_local), 1.0))[:3] for b in deform])
    tails = np.array([(into @ np.append(np.array(b.tail_local), 1.0))[:3] for b in deform])
    segs = tails - heads
    seg_len2 = np.maximum(np.sum(segs * segs, axis=1), 1e-12)
    groups = [obj.vertex_groups.get(b.name) or obj.vertex_groups.new(name=b.name) for b in deform]
    eps2 = float(np.median(seg_len2)) * 0.04
    batch = 4096
    k = min(4, len(deform))
    for start in range(0, len(verts_idx), batch):
        sub_idx = verts_idx[start:start + batch]
        p = pts[start:start + batch]
        rel = p[:, None, :] - heads[None, :, :]
        t = np.clip(np.sum(rel * segs[None, :, :], axis=2) / seg_len2[None, :], 0.0, 1.0)
        closest = heads[None, :, :] + t[:, :, None] * segs[None, :, :]
        d2 = np.sum((p[:, None, :] - closest) ** 2, axis=2)
        top = np.argpartition(d2, max(0, k - 1), axis=1)[:, :k] if k < len(deform) else np.broadcast_to(
            np.arange(len(deform)), (len(sub_idx), len(deform)))
        rows = np.arange(len(sub_idx))[:, None]
        w = 1.0 / ((d2[rows, top] + eps2) ** 2)
        w /= w.sum(axis=1, keepdims=True)
        for row_i, v_i in enumerate(sub_idx.tolist()):
            for b_i, wv in zip(top[row_i].tolist(), w[row_i].tolist()):
                if wv > 1e-4:
                    groups[b_i].add([v_i], float(wv), 'REPLACE')


def _finger_chain_key(name):
    """Return ('L'|'R', 'f_index'|'f_middle'|'f_ring'|'f_pinky'|'thumb') for Rigify deform finger bones, else None."""
    if not name.startswith("DEF-"):
        return None
    stem = name[4:]
    for base in ("f_index", "f_middle", "f_ring", "f_pinky", "thumb"):
        if stem.startswith(base + "."):
            side = stem.rsplit(".", 1)[-1]
            if side in ("L", "R"):
                return (side, base)
    return None


def _spatial_average(points, values):
    """Splat onto a small grid and sample it back. Continuous across cell boundaries,
    with eight contributions per vertex regardless of mesh density."""
    base = np.floor(points).astype(np.int32)
    t = points - base
    base -= base.min(axis=0)
    shape = base.max(axis=0) + 2
    size = int(np.prod(shape))
    sums = np.zeros((size, values.shape[1]))

    def corners():
        for corner in np.ndindex(2, 2, 2):
            weight = np.prod(np.where(corner, t, 1. - t), axis=1)
            yield np.ravel_multi_index((base + corner).T, shape), weight

    for indices, weight in corners():
        for j, column in enumerate(values.T):
            sums[:, j] += np.bincount(indices, weight * column, minlength=size)
    mass = sums.sum(axis=1, keepdims=True)
    grid = np.divide(sums, mass, out=np.zeros_like(sums), where=mass > 0)
    return sum(grid[indices] * weight[:, None] for indices, weight in corners())


def _blend_underarms(pts, into, bones, groups, vw, dirty):
    """Smooth the handoff from the clavicle and chest to the upper arm.

    The two sides of the armpit may be very close in space but many edges apart.
    A purely topological filter leaves a sharp shear across that fold. Share only
    the existing shoulder, chest and upper-arm weight. Leave unrelated influences alone.
    """
    def point(co):
        return into[:3, :3] @ np.asarray(co) + into[:3, 3]

    for side in ("L", "R"):
        stem = "DEF-upper_arm." + side
        arm = {n for n in groups if n == stem or n.startswith(stem + ".")}
        chest = {"DEF-shoulder." + side, "DEF-breast." + side, "DEF-spine.003", "DEF-spine.002"} & groups.keys()
        if stem not in arm or not chest:
            continue
        origin = point(bones[stem].head_local)
        length = max(np.linalg.norm(point(bones[n].tail_local) - origin) for n in arm)
        if length < 1e-9:
            continue
        rel = pts - origin
        near = np.flatnonzero(np.einsum("ij,ij->i", rel, rel) < (0.85 * length) ** 2)
        names = sorted(arm) + sorted(chest)
        if not len(near):
            continue
        values = np.array([[vw[i].get(n, 0.) for n in names] for i in near])
        group_sum = values.sum(axis=1)
        arms = values[:, :len(arm)].sum(axis=1)
        if not ((arms > 0.) & (arms < group_sum)).any():
            continue
        # Work in the rig's axes so the grid turns with the character.
        axes = into[:3, :3] @ np.array(bones[stem].matrix_local)[:3, :3]
        axes /= np.maximum(np.linalg.norm(axes, axis=0), 1e-12)
        avg = _spatial_average(rel[near] @ axes / (0.18 * length), values)
        # Below the shoulder, prefer the rib cage when both sides contribute.
        # Leave a pure arm or pure chest unchanged. Taper into the deltoid.
        down = -into[:3, 2] / np.linalg.norm(into[:3, 2])
        depth = np.clip((rel[near] @ down / length - 0.15) / 0.50, 0., 1.)
        fraction = avg[:, :len(arm)].sum(axis=1)
        scale = np.power(fraction, 2. * depth)
        avg[:, :len(arm)] *= scale[:, None]
        avg[:, len(arm):] *= (1. + fraction * (1. - scale) / np.maximum(1. - fraction, 1e-9))[:, None]
        # Fade over the outer quarter of the region and where other bones take over.
        fade = np.clip((0.85 - np.linalg.norm(rel[near], axis=1) / length) * 4., 0., 1.)
        fade *= np.clip(4. * (group_sum - 0.5), 0., 1.)
        change = fade[:, None] * (avg * group_sum[:, None] - values)
        for row in np.flatnonzero(np.max(np.abs(change), axis=1) > 1e-5):
            i = int(near[row])
            for name, weight in zip(names, values[row] + change[row]):
                if weight > 1e-5:
                    vw[i][name] = float(weight)
            dirty.add(i)


def _blend_hinges(pts, into, bones, groups, vw, dirty):
    """Spread a sharp handoff over the joint's own thickness, without assigning skin from a nearby limb."""
    def point(co):
        return into[:3, :3] @ np.asarray(co) + into[:3, 3]

    for side in ("L", "R"):
        for upper, lower in (("upper_arm", "forearm"), ("thigh", "shin")):
            start, end = "DEF-" + upper + "." + side, "DEF-" + lower + "." + side
            if end not in groups:
                continue
            pivot = point(bones[end].head_local)
            # Rigify can divide the upper limb among several twist segments. Only blend the one
            # ending at this joint into the first lower segment. Do not replace either twist chain.
            candidates = [g for g in groups if g == start or g.startswith(start + ".")]
            if not candidates:
                continue
            prev = min(candidates, key=lambda g: np.linalg.norm(point(bones[g].tail_local) - pivot))
            a = pivot - point(bones[prev].head_local)
            b = point(bones[end].tail_local) - pivot
            la, lb = np.linalg.norm(a), np.linalg.norm(b)
            length = min(la, lb)
            if length < 1e-9 or np.linalg.norm(point(bones[prev].tail_local) - pivot) > 0.02 * length:
                continue
            axis = a / la + b / lb
            if np.linalg.norm(axis) < 1.0:
                continue
            axis /= np.linalg.norm(axis)
            rel = pts - pivot
            distance_sq = np.einsum("ij,ij->i", rel, rel)
            near = np.flatnonzero(distance_sq < 2.0 * length ** 2)
            ids = np.array([i for i in near if vw[i].get(prev, 0.) + vw[i].get(end, 0.) >= 0.5], dtype=int)
            sample = distance_sq[ids] < (0.8 * length) ** 2
            if np.count_nonzero(sample) < 8:
                continue
            along = rel[ids] @ axis
            radial = np.linalg.norm(rel[ids[sample]] - along[sample, None] * axis, axis=1)
            # On the inside of a bend the arc lost to compression grows with the skin's
            # distance from the pivot. Size the band for the fleshy side of the joint.
            # At a right angle the peak slope of smoothstep (0.75 / width) needs room
            # for roughly 1.6 radii of travel. Keep extra room for deeper bends, without
            # ever blending beyond the next twist segment.
            width = min(2.4 * np.percentile(radial, 90), length)
            if width < 1e-9:
                continue
            t = np.clip(0.5 + 0.5 * along / width, 0., 1.)
            target = t * t * (3.0 - 2.0 * t)
            for row in np.flatnonzero(np.abs(along) < width):
                i = int(ids[row])
                d = vw[i]
                old = d.get(end, 0.)
                pair = old + d.get(prev, 0.)
                # Taper where a third bone takes over. Mixing the sharp heat seam back
                # into the middle of this ramp can fold the inner skin over itself.
                blend = min(1., 4. * (pair - 0.5))
                new = old + blend * (pair * target[row] - old)
                if abs(new - old) > 1e-5:
                    d[prev], d[end] = pair - new, new
                    dirty.add(i)


def clean_weights(obj, rig, height, max_influences=4, smooth_twist_chains=True):
    """Post-skinning hygiene on deform groups only: stop finger palm-leakage & cross-finger bleed, smooth sharp
    single-edge crease cuts, smooth limb twist seams, and normalize to max ``max_influences`` per vertex without
    touching user vertex groups."""
    mesh = obj.data
    n = len(mesh.vertices)
    if not n:
        return
    deform = deform_names(rig)
    dg = {g.index: g.name for g in obj.vertex_groups if g.name in deform}
    if not dg:
        return
    name_to_g = {name: obj.vertex_groups[name] for name in dg.values()}
    pts, into = _geometry(obj, rig)
    knuckles = {}
    for side in ("L", "R"):
        for base in ("f_index", "f_middle", "f_ring", "f_pinky"):
            b1 = rig.data.bones.get("DEF-%s.01.%s" % (base, side))
            b3 = rig.data.bones.get("DEF-%s.03.%s" % (base, side))
            if b1 is None or b3 is None:
                continue
            k = (into @ np.append(np.array(b1.head_local), 1.0))[:3]
            tip = (into @ np.append(np.array(b3.tail_local), 1.0))[:3]
            axis = tip - k
            alen = float(np.linalg.norm(axis))
            if alen > 1e-6:
                knuckles[(side, base)] = (k, axis / alen, max(0.004 * height, 0.14 * alen))
    vw = [{dg[g.group]: g.weight for g in v.groups if g.group in dg and g.weight > 0.0} for v in mesh.vertices]
    dirty = {i for i, d in enumerate(vw) if d and (len(d) > max_influences or abs(sum(d.values()) - 1.0) > 1e-6)}
    # 1. Remove finger-to-palm leakage (>1.5 finger radii behind knuckle) and cross-finger bleed.
    for vi, d in enumerate(vw):
        if not d:
            continue
        p = pts[vi]
        changed = False
        f_totals = {}
        for bname, w in list(d.items()):
            ck = _finger_chain_key(bname)
            if ck is None:
                continue
            if ck in knuckles:
                k_pt, f_dir, fr = knuckles[ck]
                if float(np.dot(p - k_pt, f_dir)) < -1.5 * fr:
                    hand_b = "DEF-hand." + ck[0]
                    if hand_b in name_to_g:
                        d[hand_b] = d.get(hand_b, 0.0) + w
                        del d[bname]
                        changed = True
                    continue
            f_totals[ck] = f_totals.get(ck, 0.0) + w
        non_thumb = {ck: tot for ck, tot in f_totals.items() if ck[1] != "thumb"}
        if len(non_thumb) > 1:
            best_ck = max(non_thumb, key=non_thumb.get)
            if non_thumb[best_ck] >= 0.45:
                for bname in list(d):
                    ck = _finger_chain_key(bname)
                    if ck in non_thumb and ck != best_ck:
                        del d[bname]
                        changed = True
        if changed:
            dirty.add(vi)
    # 2. One targeted crease-smoothing pass on vertices with sharp edge weight jumps (>0.45), never across fingers.
    adj = [[] for _ in range(n)]
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
    mesh.edges.foreach_get("vertices", edges)
    for a, b in edges.reshape(-1, 2).tolist():
        adj[a].append(b)
        adj[b].append(a)
    dom_chain = [_finger_chain_key(max(d, key=d.get)) if d else None for d in vw]
    smoothed = {}
    for vi, d in enumerate(vw):
        if not d or not adj[vi]:
            continue
        my_ck = dom_chain[vi]
        nbrs = [nb for nb in adj[vi] if vw[nb] and (my_ck is None or dom_chain[nb] in (my_ck, None))]
        if not nbrs:
            continue
        max_jump = max((abs(w - vw[nb].get(bname, 0.0)) for nb in nbrs for bname, w in d.items()), default=0.0)
        if max_jump > 0.45:
            acc = {bname: 0.68 * w for bname, w in d.items()}
            inv = 0.32 / len(nbrs)
            for nb in nbrs:
                for bname, w in vw[nb].items():
                    b_ck = _finger_chain_key(bname)
                    if b_ck is not None and b_ck != my_ck and bname not in d:
                        continue   # Never reintroduce a cleaned finger onto the palm or a different finger.
                    acc[bname] = acc.get(bname, 0.0) + inv * w
            smoothed[vi] = acc
    for vi, acc in smoothed.items():
        vw[vi] = acc
        dirty.add(vi)
    _blend_underarms(pts, into, rig.data.bones, name_to_g, vw, dirty)
    rig_auto_transitions.blend(pts, edges, into, rig.data.bones, name_to_g, vw, dirty, _spatial_average)
    blend_forefoot(pts, into, rig.data.bones, name_to_g, vw, dirty)
    _blend_hinges(pts, into, rig.data.bones, name_to_g, vw, dirty)
    twist_report = []
    twist_chains = (
        rig_auto_twist_ramp.apply(pts, edges, into, rig.data.bones, name_to_g, vw, dirty, report=twist_report)
        if smooth_twist_chains else []
    )
    for vi in dirty:
        d = vw[vi]
        keep = rig_auto_twist_ramp.cap_vertex_weights(d, twist_chains, max_influences=max_influences)
        if not keep:
            continue
        for gid in [g.group for g in mesh.vertices[vi].groups]:
            bname = dg.get(gid)
            if bname is not None and bname not in keep:
                name_to_g[bname].remove([vi])
        for bname, w in keep.items():
            name_to_g[bname].add([vi], float(w), 'REPLACE')
    return twist_report
