# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Topology-diffused studio skin weights, face-set maps, and procedural fallback for Angelo Studio Donor."""

import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector

HEAD_FSETS = frozenset({44, 29, 37, 27, 28, 46, 49, 45, 47, 48})
TOE_FSETS = frozenset({318, 319, 320, 321, 322})
FINGER_FSETS = {
    "thumb": (359, 285, 284),
    "index": (278, 283, 282),
    "middle": (277, 279, 272),
    "ring": (280, 274, 275),
    "pinky": (281, 286, 276),
}
ALL_FINGER_FSET_IDS = frozenset(fid for seq in FINGER_FSETS.values() for fid in seq)
_FINGER_FALLBACK = (
    ("thumb", (0.018, -0.024, -0.008), 0.055, 0.0085),
    ("index", (0.068, -0.025, 0.002), 0.072, 0.0072),
    ("middle", (0.072, -0.006, 0.003), 0.080, 0.0074),
    ("ring", (0.068, 0.013, 0.002), 0.073, 0.0070),
    ("pinky", (0.062, 0.030, -0.001), 0.058, 0.0062),
)


def add_tube(bm, points, radii, rings=12, cap_start=True, cap_end=True, out_verts=None):
    """Build a smooth closed-ring quad tube along polyline ``points`` with per-ring ``radii``."""
    pts = [Vector(p) for p in points]
    n_p = len(pts)
    if n_p < 2:
        return
    ring_verts = []
    for i, p in enumerate(pts):
        tang = (pts[1] - pts[0]) if i == 0 else ((pts[-1] - pts[-2]) if i == n_p - 1 else (pts[i + 1] - pts[i - 1]))
        tang = tang.normalized() if tang.length >= 1e-6 else Vector((0.0, 0.0, 1.0))
        ref = Vector((0.0, 1.0, 0.0)) if abs(tang.y) < 0.85 else Vector((1.0, 0.0, 0.0))
        u = tang.cross(ref).normalized()
        v = tang.cross(u).normalized()
        rx, ry = (radii[i], radii[i]) if isinstance(radii[i], (int, float)) else radii[i]
        row = []
        for k in range(rings):
            ang = (2.0 * math.pi * k) / rings
            bv = bm.verts.new(p + u * (rx * math.cos(ang)) + v * (ry * math.sin(ang)))
            row.append(bv)
            if out_verts is not None:
                out_verts.append(bv)
        ring_verts.append(row)
    for i in range(n_p - 1):
        r0, r1 = ring_verts[i], ring_verts[i + 1]
        for k in range(rings):
            kn = (k + 1) % rings
            try:
                bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            except ValueError:
                pass
    for do_cap, pt, ring, rev in ((cap_start, pts[0], ring_verts[0], True), (cap_end, pts[-1], ring_verts[-1], False)):
        if not do_cap:
            continue
        cv = bm.verts.new(pt)
        if out_verts is not None:
            out_verts.append(cv)
        for k in range(rings):
            kn = (k + 1) % rings
            try:
                bm.faces.new((cv, ring[kn], ring[k]) if rev else (cv, ring[k], ring[kn]))
            except ValueError:
                pass


def extract_face_set_maps(mesh, poly_fsets):
    """Map face-set ID -> vertex index set, plus per-vertex primary face-set ID."""
    fs_verts = {}
    vert_fs = np.zeros(len(mesh.vertices), dtype=np.int32)
    for pi, poly in enumerate(mesh.polygons):
        fid = int(poly_fsets[pi])
        vset = fs_verts.setdefault(fid, set())
        for vi in poly.vertices:
            vset.add(int(vi))
            if vert_fs[vi] == 0 or fid in ALL_FINGER_FSET_IDS:
                vert_fs[vi] = fid
    return fs_verts, vert_fs


def edge_laplacian_diffuse(weights, edges, mask, steps=16, alpha=0.48):
    """Smooth weights strictly along mesh topology edges inside ``mask`` (zero across-air bleed)."""
    if len(edges) == 0 or not np.any(mask) or steps <= 0:
        return weights
    n = len(weights)
    a, b = edges[:, 0], edges[:, 1]
    both = mask[a] & mask[b]
    a, b = a[both], b[both]
    if not len(a):
        return weights
    deg = np.zeros(n, dtype=np.float64)
    np.add.at(deg, a, 1.0)
    np.add.at(deg, b, 1.0)
    upd = mask & (deg > 0.0)
    inv_deg = np.where(upd, 1.0 / np.maximum(deg, 1.0), 0.0)[:, None]
    out = weights.copy()
    for _ in range(int(steps)):
        acc = np.zeros_like(out)
        np.add.at(acc, a, out[b])
        np.add.at(acc, b, out[a])
        out[upd] = (1.0 - alpha) * out[upd] + alpha * (acc * inv_deg)[upd]
    return out


def write_weights_quantized(mesh_obj, names, weights):
    """Write normalized bone weight matrix into ``mesh_obj.vertex_groups`` via quantized batching."""
    mesh_obj.vertex_groups.clear()
    for col, bname in enumerate(names):
        vg = mesh_obj.vertex_groups.new(name=bname)
        nz = np.flatnonzero(weights[:, col] > 1e-4)
        if not len(nz):
            continue
        q = np.rint(weights[nz, col] * 10000.0).astype(np.int32)
        for qv in np.unique(q):
            vg.add(nz[q == qv].tolist(), float(qv) / 10000.0, "REPLACE")


def assign_studio_mesh_weights(mesh_obj, arm_obj, verts, vert_fs):
    """Assign studio-grade topology-diffused weights from exact anatomical face sets (0% finger bleed)."""
    n = len(verts)
    h = max(float(verts[:, 2].max()), 0.4)
    bones = [b for b in arm_obj.data.bones if b.use_deform]
    names = [b.name for b in bones]
    bi = {nm: i for i, nm in enumerate(names)}
    bhead = {b.name: np.array(tuple(b.head_local), dtype=np.float64) for b in bones}
    btail = {b.name: np.array(tuple(b.tail_local), dtype=np.float64) for b in bones}
    w = np.zeros((n, len(names)), dtype=np.float64)

    def _side_col(vi, base):
        x = float(verts[vi, 0])
        if abs(x) < 1e-4 * h:
            return [(bi[f"{base}.L"], 0.5), (bi[f"{base}.R"], 0.5)]
        return [(bi[f"{base}.{'L' if x > 0.0 else 'R'}"], 1.0)]

    z_pel, z_sp1, z_sp2, z_ch = bhead["pelvis"][2], bhead["spine_01"][2], bhead["spine_02"][2], bhead["chest"][2]
    z_nk = bhead["neck"][2]
    fset_to_finger = {fid: f"{fn}_0{si + 1}" for fn, seq in FINGER_FSETS.items() for si, fid in enumerate(seq)}
    is_finger = np.zeros(n, dtype=bool)
    is_head = np.zeros(n, dtype=bool)

    for i in range(n):
        fid = int(vert_fs[i])
        x, z = float(verts[i, 0]), float(verts[i, 2])
        tag = "L" if x >= 0.0 else "R"
        if fid in HEAD_FSETS:
            w[i, bi["head"]] = 1.0
            is_head[i] = True
        elif fid == 6:
            t = np.clip((z - z_nk) / max(bhead["head"][2] - z_nk, 1e-4), 0.0, 1.0)
            w[i, bi["neck"]] = 1.0 - 0.35 * t
            w[i, bi["head"]] = 0.35 * t
        elif fid in (258, 259):
            if z <= z_sp1:
                t = np.clip((z - z_pel) / max(z_sp1 - z_pel, 1e-4), 0.0, 1.0)
                w[i, bi["pelvis"]], w[i, bi["spine_01"]] = 1.0 - 0.5 * t, 0.5 * t
            elif z <= z_sp2:
                t = np.clip((z - z_sp1) / max(z_sp2 - z_sp1, 1e-4), 0.0, 1.0)
                w[i, bi["spine_01"]], w[i, bi["spine_02"]] = 1.0 - t, t
            elif z <= z_ch:
                t = np.clip((z - z_sp2) / max(z_ch - z_sp2, 1e-4), 0.0, 1.0)
                w[i, bi["spine_02"]], w[i, bi["chest"]] = 1.0 - t, t
            else:
                w[i, bi["chest"]] = 1.0
            if fid == 259 and z > z_ch + 0.03 * h and abs(x) > 0.04 * h:
                cw = float(np.clip((abs(x) - 0.04 * h) / (0.09 * h), 0.0, 0.55))
                w[i] *= (1.0 - cw)
                w[i, bi[f"clavicle.{tag}"]] += cw
        elif fid == 260:
            w[i, bi[f"upper_arm.{tag}"]] = 0.45
            w[i, bi[f"COR_shoulder.{tag}"]] = 0.35
            w[i, bi[f"clavicle.{tag}"]] = 0.20
        elif fid == 263:
            w[i, bi[f"upper_arm.{tag}"]] = 1.0
        elif fid == 262:
            el_p, wr_p = bhead[f"forearm.{tag}"], btail[f"forearm.{tag}"]
            dv = wr_p - el_p
            t = float(np.clip(np.dot(verts[i] - el_p, dv) / max(float(np.dot(dv, dv)), 1e-8), 0.0, 1.0))
            if t < 0.45:
                w[i, bi[f"forearm.{tag}"]] = 1.0
            elif t < 0.78:
                u = (t - 0.45) / 0.33
                w[i, bi[f"forearm.{tag}"]], w[i, bi[f"COR_forearm_twist.{tag}"]] = 1.0 - 0.45 * u, 0.45 * u
            else:
                u = (t - 0.78) / 0.22
                w[i, bi[f"forearm.{tag}"]] = 0.55 * (1.0 - 0.5 * u)
                w[i, bi[f"COR_forearm_twist.{tag}"]] = 0.45 * (1.0 - u)
                w[i, bi[f"COR_wrist_twist.{tag}"]] = 0.55 * u
        elif fid == 273:
            w[i, bi[f"hand.{tag}"]] = 1.0
        elif fid in fset_to_finger:
            w[i, bi[f"{fset_to_finger[fid]}.{tag}"]] = 1.0
            is_finger[i] = True
        elif fid == 256:
            for ci, wt in _side_col(i, "thigh"):
                w[i, ci] += wt
        elif fid == 257:
            for ci, wt in _side_col(i, "shin"):
                w[i, ci] += wt
        elif fid in (288, 316):
            for ci, wt in _side_col(i, "foot"):
                w[i, ci] += wt
        elif fid == 317 or fid in TOE_FSETS:
            for ci, wt in _side_col(i, "toe"):
                w[i, ci] += wt
        else:
            w[i, bi["chest"]] = 1.0

    # Inject balanced concentric COR helper weights at elbow, hip, and knee loops before diffusion.
    for tag in ("L", "R"):
        for cor_b, r_sig, gain, allowed_fs in (
            (f"COR_elbow.{tag}", 0.040 * h, 0.36, (263, 262)),
            (f"COR_hip.{tag}", 0.062 * h, 0.34, (258, 256)),
            (f"COR_knee.{tag}", 0.048 * h, 0.36, (256, 257)),
        ):
            side_ok = (verts[:, 0] >= -0.005 * h) if tag == "L" else (verts[:, 0] <= 0.005 * h)
            reg_ok = side_ok & np.isin(vert_fs, allowed_fs)
            if not np.any(reg_ok):
                continue
            d = np.linalg.norm(verts[reg_ok] - bhead[cor_b][None, :], axis=1)
            cw = gain * np.exp(-((d / r_sig) ** 2))
            idx = np.flatnonzero(reg_ok)
            w[idx] *= (1.0 - cw[:, None])
            w[idx, bi[cor_b]] += cw

    e_buf = np.empty(len(mesh_obj.data.edges) * 2, dtype=np.int32)
    mesh_obj.data.edges.foreach_get("vertices", e_buf)
    edges = e_buf.reshape(-1, 2)
    # Wide C2-smooth diffusion on major joints along mesh edges only (never across air).
    w = edge_laplacian_diffuse(w, edges, (~is_finger) & (~is_head), steps=18, alpha=0.48)
    for fn, fids in FINGER_FSETS.items():
        for tag, sgn in (("L", 1.0), ("R", -1.0)):
            dm = np.isin(vert_fs, fids) & (verts[:, 0] * sgn > 0.0)
            palm_near = (vert_fs == 273) & (verts[:, 0] * sgn > 0.0) & (
                np.linalg.norm(verts - bhead[f"{fn}_01.{tag}"][None, :], axis=1) < 0.018 * h
            )
            w = edge_laplacian_diffuse(w, edges, dm | palm_near, steps=3, alpha=0.35)
    neck_head = (vert_fs == 6) | (is_head & (verts[:, 2] < bhead["head"][2] + 0.03 * h))
    w = edge_laplacian_diffuse(w, edges, neck_head, steps=5, alpha=0.42)

    w[w < 1e-4] = 0.0
    w /= np.maximum(np.sum(w, axis=1, keepdims=True), 1e-12)
    write_weights_quantized(mesh_obj, names, w)
    return {name: w[:, i] for i, name in enumerate(names)}


def build_fallback_donor(name, scale):
    """Procedural fallback humanoid when bundled CC0 base meshes are unavailable."""
    s = float(scale)
    bm = bmesh.new()
    try:
        tz = [0.84, 0.94, 1.08, 1.24, 1.39, 1.48, 1.56, 1.65, 1.70]
        tr = [(0.11, 0.09), (0.15, 0.11), (0.12, 0.09), (0.15, 0.11), (0.15, 0.095), (0.052, 0.052), (0.084, 0.096), (0.076, 0.088), (0.025, 0.025)]
        add_tube(bm, [(0.0, 0.0, z * s) for z in tz], [(rx * s, ry * s) for rx, ry in tr], rings=18)
        for side in (1.0, -1.0):
            ax = [0.14, 0.28, 0.44, 0.58, 0.72, 0.80]
            add_tube(bm, [(side * x * s, 0.0, 1.37 * s) for x in ax], [r * s for r in (0.055, 0.048, 0.041, 0.036, 0.028, 0.024)], rings=12, cap_start=False)
            for fn, (dx, dy, dz), flen, frad in _FINGER_FALLBACK:
                p0 = Vector((side * (0.72 + dx) * s, dy * s, (1.37 + dz) * s))
                fd = Vector((side * (0.72 if fn == "thumb" else 1.0), -0.68 if fn == "thumb" else 0.0, 0.0)).normalized()
                add_tube(bm, [tuple(p0 + fd * (flen * s * t)) for t in (0.0, 0.5, 1.0)], [frad * s, frad * 0.85 * s, frad * 0.55 * s], rings=6, cap_start=False)
            add_tube(bm, [(side * 0.095 * s, 0.0, z * s) for z in (0.90, 0.68, 0.47, 0.26, 0.08)], [r * s for r in (0.082, 0.068, 0.052, 0.048, 0.035)], rings=14, cap_start=False)
            add_tube(bm, [(side * 0.095 * s, y * s, 0.03 * s) for y in (0.03, -0.10, -0.20)], [0.038 * s, 0.035 * s, 0.022 * s], rings=8, cap_start=False)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        mesh.update()
        return mesh, np.array([(v.co.x, v.co.y, v.co.z) for v in mesh.vertices], dtype=np.float64)
    finally:
        bm.free()


def fallback_specs(scale):
    """Build fallback 64-bone specs when bundled CC0 mesh is unavailable."""
    s = float(scale)
    specs = [
        ("pelvis", (0, 0, 0.90 * s), (0, 0, 1.02 * s), None, False, True, (0, -1, 0)),
        ("spine_01", (0, 0, 1.02 * s), (0, 0, 1.15 * s), "pelvis", True, True, (0, -1, 0)),
        ("spine_02", (0, 0, 1.15 * s), (0, 0, 1.28 * s), "spine_01", True, True, (0, -1, 0)),
        ("chest", (0, 0, 1.28 * s), (0, 0, 1.42 * s), "spine_02", True, True, (0, -1, 0)),
        ("neck", (0, 0, 1.42 * s), (0, 0, 1.51 * s), "chest", True, True, (0, -1, 0)),
        ("head", (0, 0, 1.51 * s), (0, 0, 1.70 * s), "neck", True, True, (0, -1, 0)),
    ]
    corr = {}
    for tag, side in (("L", 1.0), ("R", -1.0)):
        specs.extend([
            (f"clavicle.{tag}", (side * 0.04 * s, 0, 1.38 * s), (side * 0.17 * s, 0, 1.37 * s), "chest", False, True, (0, -1, 0)),
            (f"upper_arm.{tag}", (side * 0.17 * s, 0, 1.37 * s), (side * 0.44 * s, 0, 1.37 * s), f"clavicle.{tag}", True, True, (0, -1, 0)),
            (f"forearm.{tag}", (side * 0.44 * s, 0, 1.37 * s), (side * 0.72 * s, 0, 1.37 * s), f"upper_arm.{tag}", True, True, (0, -1, 0)),
            (f"hand.{tag}", (side * 0.72 * s, 0, 1.37 * s), (side * 0.80 * s, 0, 1.37 * s), f"forearm.{tag}", True, True, (0, 0, -1)),
            (f"thigh.{tag}", (side * 0.095 * s, 0, 0.90 * s), (side * 0.095 * s, 0, 0.47 * s), "pelvis", False, True, (0, 1, 0)),
            (f"shin.{tag}", (side * 0.095 * s, 0, 0.47 * s), (side * 0.095 * s, 0, 0.08 * s), f"thigh.{tag}", True, True, (0, 1, 0)),
            (f"foot.{tag}", (side * 0.095 * s, 0, 0.08 * s), (side * 0.095 * s, -0.14 * s, 0.03 * s), f"shin.{tag}", True, True, (0, 0, 1)),
            (f"toe.{tag}", (side * 0.095 * s, -0.14 * s, 0.03 * s), (side * 0.095 * s, -0.21 * s, 0.02 * s), f"foot.{tag}", True, True, (0, 0, 1)),
            (f"COR_shoulder.{tag}", (side * 0.17 * s, 0, 1.37 * s), (side * 0.24 * s, 0, 1.37 * s), f"clavicle.{tag}", False, True, (0, -1, 0)),
            (f"COR_elbow.{tag}", (side * 0.44 * s, 0, 1.37 * s), (side * 0.49 * s, 0, 1.37 * s), f"upper_arm.{tag}", False, True, (0, -1, 0)),
            (f"COR_forearm_twist.{tag}", (side * 0.58 * s, 0, 1.37 * s), (side * 0.66 * s, 0, 1.37 * s), f"forearm.{tag}", False, True, (0, -1, 0)),
            (f"COR_wrist_twist.{tag}", (side * 0.68 * s, 0, 1.37 * s), (side * 0.72 * s, 0, 1.37 * s), f"forearm.{tag}", False, True, (0, -1, 0)),
            (f"COR_hip.{tag}", (side * 0.095 * s, 0, 0.90 * s), (side * 0.095 * s, 0, 0.82 * s), "pelvis", False, True, (0, 1, 0)),
            (f"COR_knee.{tag}", (side * 0.095 * s, 0, 0.47 * s), (side * 0.095 * s, 0, 0.40 * s), f"thigh.{tag}", False, True, (0, 1, 0)),
        ])
        for fn, (dx, dy, dz), flen, _fr in _FINGER_FALLBACK:
            p0 = Vector((side * (0.72 + dx) * s, dy * s, (1.37 + dz) * s))
            fd = Vector((side * (0.72 if fn == "thumb" else 1.0), -0.68 if fn == "thumb" else 0.0, 0.0)).normalized()
            par = f"hand.{tag}"
            for si in range(3):
                bn = f"{fn}_0{si + 1}.{tag}"
                specs.append((bn, tuple(p0 + fd * (flen * s * si / 3.0)), tuple(p0 + fd * (flen * s * (si + 1) / 3.0)), par, si > 0, True, (0, 0, -1)))
                par = bn
        corr[tag] = {
            "knee": np.array([side * 0.095 * s, 0.0, 0.47 * s]), "elbow": np.array([side * 0.44 * s, 0.0, 1.37 * s]),
            "shoulder": np.array([side * 0.17 * s, 0.0, 1.37 * s]), "hip": np.array([side * 0.095 * s, 0.0, 0.90 * s]),
        }
    return specs, corr


def assign_fallback_weights(mesh_obj, arm_obj, verts, scale):
    """Assign clean fallback weights when bundled CC0 mesh is unavailable."""
    bones = [b for b in arm_obj.data.bones if b.use_deform]
    names = [b.name for b in bones]
    s = float(scale)
    w = np.zeros((len(verts), len(bones)), dtype=np.float64)
    for col, b in enumerate(bones):
        a, bb = np.array(tuple(b.head_local)), np.array(tuple(b.tail_local))
        ab = bb - a
        t = np.clip(((verts - a[None, :]) @ ab) / max(float(np.dot(ab, ab)), 1e-12), 0.0, 1.0)
        d = np.linalg.norm(verts - (a[None, :] + t[:, None] * ab[None, :]), axis=1)
        sig = (0.012 if any(b.name.startswith(f + "_") for f in FINGER_FSETS) else 0.065) * s
        w[:, col] = np.exp(-((d / sig) ** 2)) * (0.45 if b.name.startswith("COR_") else 1.0)
    w /= np.maximum(np.sum(w, axis=1, keepdims=True), 1e-12)
    write_weights_quantized(mesh_obj, names, w)
    return {name: w[:, i] for i, name in enumerate(names)}
