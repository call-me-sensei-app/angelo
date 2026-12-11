# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-skinning weight fallback and hygiene for Rig from Markers (``rig_auto_skin``).

* ``capsule_weights``: vectorized point-to-bone-segment fallback weights (top 4 deform bones, normalized) for any
  vertices left unweighted by Blender's heat solver on multi-part or thin-digit meshes.
* ``clean_weights``: cleans ONLY deform-bone groups (never user vertex groups) — removes finger-to-palm leakage
  beyond 1.5 finger radii behind the knuckles, suppresses cross-finger bleed between separated digits, smooths abrupt
  single-edge crease cuts (>0.45 jump), and normalizes to at most 4 deform weights per vertex.
"""

import numpy as np


def deform_names(rig):
    return {b.name for b in rig.data.bones if b.use_deform}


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
    co = np.empty(n * 3)
    mesh.vertices.foreach_get("co", co)
    pts = co.reshape(-1, 3)[verts_idx]
    into = np.array(obj.matrix_world.inverted() @ rig.matrix_world, dtype=np.float64)
    deform = [b for b in rig.data.bones if b.use_deform]
    if not deform:
        return
    heads = np.array([(into @ np.append(np.array(b.head_local), 1.0))[:3] for b in deform])
    tails = np.array([(into @ np.append(np.array(b.tail_local), 1.0))[:3] for b in deform])
    segs = tails - heads
    seg_len2 = np.maximum(np.sum(segs * segs, axis=1), 1e-12)
    groups = [obj.vertex_groups.get(b.name) or obj.vertex_groups.new(name=b.name) for b in deform]
    eps2 = float(np.median(seg_len2)) * 0.04 + 1e-8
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
        w /= np.maximum(w.sum(axis=1, keepdims=True), 1e-12)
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


def clean_weights(obj, rig, height):
    """Post-skinning hygiene on deform groups only: stop finger palm-leakage & cross-finger bleed, smooth sharp
    single-edge crease cuts, and normalize to max 4 influences per vertex without touching user vertex groups."""
    mesh = obj.data
    n = len(mesh.vertices)
    if not n:
        return
    deform = deform_names(rig)
    dg = {g.index: g.name for g in obj.vertex_groups if g.name in deform}
    if not dg:
        return
    name_to_g = {name: obj.vertex_groups[name] for name in dg.values()}
    co = np.empty(n * 3)
    mesh.vertices.foreach_get("co", co)
    pts = co.reshape(-1, 3)
    into = np.array(obj.matrix_world.inverted() @ rig.matrix_world, dtype=np.float64)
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
    vw = [{dg[g.group]: g.weight for g in v.groups if g.group in dg and g.weight > 1e-5} for v in mesh.vertices]
    dirty = set()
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
                    if my_ck is not None:
                        b_ck = _finger_chain_key(bname)
                        if b_ck is not None and b_ck != my_ck:
                            continue
                    acc[bname] = acc.get(bname, 0.0) + inv * w
            smoothed[vi] = acc
    for vi, acc in smoothed.items():
        vw[vi] = acc
        dirty.add(vi)
    for vi in dirty:
        d = vw[vi]
        items = sorted(((b, w) for b, w in d.items() if w > 1e-4), key=lambda kv: -kv[1])[:4]
        tot = sum(w for _, w in items)
        if tot <= 1e-9:
            continue
        keep = {b: w / tot for b, w in items}
        for gid in [g.group for g in mesh.vertices[vi].groups]:
            bname = dg.get(gid)
            if bname is not None and bname not in keep:
                name_to_g[bname].remove([vi])
        for bname, w in keep.items():
            name_to_g[bname].add([vi], float(w), 'REPLACE')
