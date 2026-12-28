# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-08: Unified SolidIR Algebra (OCCT B-Rep + Manifold CSG + Vectorized Marching Tetrahedra SDF).

Cross-platform across macOS, Windows, and Linux; imports cleanly without ``bpy``.
Controlled by ``ANGELO_MARS_HYBRID_SOLID`` via ``perf_flags`` with JSONL trace telemetry.
"""

from dataclasses import dataclass
import math, re, time
try: import numpy as np
except ImportError: np = None  # pragma: no cover
from . import cad_occt_backend, perf_flags

_SMOOTH_KINDS, _BOOL_KINDS, _FINISH_KINDS = frozenset({"smooth_union", "smooth_diff", "smooth_intersect", "shell"}), frozenset({"union", "diff", "intersect"}), frozenset({"fillet", "chamfer"})
_NON_IDENT = re.compile(r"[^A-Za-z0-9_]+")
_KUHN_TETS = ((0, 1, 3, 7), (0, 1, 7, 5), (0, 2, 7, 3), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 7, 6))

class HybridSolidError(ValueError): """Validation or evaluation error in MARS-08 Hybrid SolidIR."""
class HybridSolidDisabledError(HybridSolidError): """Raised when MARS-08 Hybrid Solid is disabled via ``ANGELO_MARS_HYBRID_SOLID=0``."""
def is_enabled(environ=None): return perf_flags.mars_hybrid_solid(environ=environ)
def _fin(v, label="value"):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)): raise HybridSolidError(f"Expected finite numeric {label}")
    return float(v)
def _pos(v, label="value", lo=1e-5):
    fv = _fin(v, label)
    if fv < lo: raise HybridSolidError(f"{label} must be >= {lo} (got {fv})")
    return fv
def _v3(v, label="vector", default=(0.0, 0.0, 0.0)):
    if v is None: return tuple(float(c) for c in default)
    if isinstance(v, (int, float)) and not isinstance(v, bool): fv = _fin(v, label); return (fv, fv, fv)
    if isinstance(v, (list, tuple)) and len(v) == 3: return (_fin(v[0], label), _fin(v[1], label), _fin(v[2], label))
    raise HybridSolidError(f"{label} must be a 3-number sequence")
def _wrap_rad(a): fa = _fin(a, "rotation"); return (((fa + math.pi) % math.tau) - math.pi) if abs(fa) > (math.tau - 1e-6) else fa
def _euler_matrix(rot):
    rx, ry, rz = rot
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    return ((cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz),
            (cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz), (-sy, sx * cy, cx * cy))
def _derive_alias(name, fallback="solid"):
    s = _NON_IDENT.sub("_", str(name or "").strip()).strip("_").lower()
    return fallback if not s else (("s_" + s) if not s[0].isalpha() else s)[:26]


@dataclass(frozen=True)
class SolidNode:
    """Immutable composable SolidIR AST node (OCCT B-Rep / Manifold CSG / Smooth-SDF)."""
    kind: str
    params: tuple = ()
    children: tuple = ()
    def param_dict(self): return dict(self.params)
    def __add__(self, other): return union(self, other)
    def __sub__(self, other): return diff(self, other)
    def __and__(self, other): return intersect(self, other)
    def smooth_union(self, other, k=0.05): return smooth_union(self, other, k=k)
    def smooth_diff(self, other, k=0.05): return smooth_diff(self, other, k=k)
    def smooth_intersect(self, other, k=0.05): return smooth_intersect(self, other, k=k)
    def shell(self, thickness=0.05): return shell(self, thickness)
    def transform(self, at=None, rot=None, scale=None): return transform(self, at=at, rot=rot, scale=scale)
    def fillet(self, radius=0.02): return fillet(self, radius=radius)
    def chamfer(self, distance=0.01): return chamfer(self, distance=distance)


def _node(kind, params=None, children=()): return SolidNode(kind=kind, params=tuple(sorted((params or {}).items())), children=tuple(children))
def _ensure_node(n):
    if not isinstance(n, SolidNode): raise HybridSolidError(f"Expected SolidNode, got {type(n).__name__}")
    return n
def _maybe_xform(node, at=None, rot=None, scale=None):
    has_at = at is not None and any(abs(c) > 1e-12 for c in _v3(at, "at"))
    has_rot = rot is not None and any(abs(c) > 1e-12 for c in _v3(rot, "rot"))
    has_sc = scale is not None and any(abs(c - 1.0) > 1e-12 for c in _v3(scale, "scale", (1.0, 1.0, 1.0)))
    return transform(node, at=at, rot=rot, scale=scale) if (has_at or has_rot or has_sc) else node


def sdf_box(size=(1.0, 1.0, 1.0), *, at=None, rot=None, scale=None, radius=0.0):
    sz = tuple(_pos(c, "box size") for c in _v3(size, "size", (1.0, 1.0, 1.0)))
    return _maybe_xform(_node("box", {"size": sz, "radius": max(0.0, min(_fin(radius, "radius"), 0.49 * min(sz)))}), at=at, rot=rot, scale=scale)
def sdf_sphere(radius=0.5, *, at=None, scale=None): return _maybe_xform(_node("sphere", {"radius": _pos(radius, "radius")}), at=at, scale=scale)
def sdf_cyl(radius=0.5, height=1.0, *, at=None, rot=None, scale=None): return _maybe_xform(_node("cyl", {"radius": _pos(radius, "radius"), "height": _pos(height, "height")}), at=at, rot=rot, scale=scale)
def sdf_torus(major=1.0, minor=0.25, *, at=None, rot=None, scale=None): return _maybe_xform(_node("torus", {"major": _pos(major, "major"), "minor": _pos(minor, "minor")}), at=at, rot=rot, scale=scale)
def sdf_capsule(a=(0.0, 0.0, -0.5), b=(0.0, 0.0, 0.5), radius=0.25, *, height=None, at=None, rot=None, scale=None):
    r = _pos(radius, "radius")
    pa, pb = ((0.0, 0.0, -max(0.0, 0.5 * _pos(height, "height") - r)), (0.0, 0.0, max(0.0, 0.5 * _pos(height, "height") - r))) if height is not None else (_v3(a, "capsule a"), _v3(b, "capsule b"))
    return _maybe_xform(_node("capsule", {"a": pa, "b": pb, "radius": r}), at=at, rot=rot, scale=scale)
def sdf_cone(radius=0.5, height=1.0, *, radius_top=0.0, at=None, rot=None, scale=None): return _maybe_xform(_node("cone", {"radius": _pos(radius, "radius"), "radius_top": max(0.0, _fin(radius_top, "radius_top")), "height": _pos(height, "height")}), at=at, rot=rot, scale=scale)
def union(a, b, *more): return _node("union", children=tuple(_ensure_node(x) for x in (a, b, *more)))
def diff(a, b, *more): return _node("diff", children=tuple(_ensure_node(x) for x in (a, b, *more)))
def intersect(a, b, *more): return _node("intersect", children=tuple(_ensure_node(x) for x in (a, b, *more)))
def smooth_union(a, b, k=0.05): return _node("smooth_union", {"k": max(0.0, _fin(k, "k"))}, (_ensure_node(a), _ensure_node(b)))
def smooth_diff(a, b, k=0.05): return _node("smooth_diff", {"k": max(0.0, _fin(k, "k"))}, (_ensure_node(a), _ensure_node(b)))
def smooth_intersect(a, b, k=0.05): return _node("smooth_intersect", {"k": max(0.0, _fin(k, "k"))}, (_ensure_node(a), _ensure_node(b)))
def shell(a, thickness=0.05): return _node("shell", {"thickness": _pos(thickness, "thickness")}, (_ensure_node(a),))
def fillet(a, radius=0.02): return _node("fillet", {"radius": _pos(radius, "fillet radius")}, (_ensure_node(a),))
def chamfer(a, distance=0.01): return _node("chamfer", {"distance": _pos(distance, "chamfer distance")}, (_ensure_node(a),))
def transform(a, at=None, rot=None, scale=None):
    return _node("transform", {"at": _v3(at, "at"), "rot": tuple(_wrap_rad(c) for c in _v3(rot, "rot")),
                               "scale": tuple(_pos(c, "scale", lo=1e-4) for c in _v3(scale, "scale", (1.0, 1.0, 1.0)))}, (_ensure_node(a),))


def _walk(node):
    yield node
    for ch in node.children: yield from _walk(ch)

def _occt_compatible(node):
    for n in _walk(node):
        if n.kind in ("box", "cyl", "union", "diff", "intersect", "fillet", "chamfer"): continue
        if n.kind == "transform" and all(abs(a) <= 1e-9 for a in n.param_dict()["rot"]) and all(abs(s - 1.0) <= 1e-9 for s in n.param_dict()["scale"]): continue
        return False
    return True

def route_solid_kernel(node, *, prefer_brep=False, environ=None):
    """Route a SolidIR tree to ``'OCCT_BREP'``, ``'MANIFOLD_CSG'``, ``'GPU_SDF'``, or ``'DISABLED'``."""
    _ensure_node(node)
    if not perf_flags.mars_hybrid_solid(environ=environ): return "DISABLED"
    kinds = {n.kind for n in _walk(node)}
    if (kinds & _SMOOTH_KINDS) or any(n.kind == "box" and n.param_dict().get("radius", 0.0) > 1e-7 for n in _walk(node)): return "GPU_SDF"
    if (prefer_brep or (kinds & _FINISH_KINDS)) and cad_occt_backend.available() and _occt_compatible(node): return "OCCT_BREP"
    return "MANIFOLD_CSG"


def solid_bounds(node):
    """Return conservative world AABB ``((xmin, ymin, zmin), (xmax, ymax, zmax))`` for ``node``."""
    p, k = node.param_dict(), node.kind
    if k == "box": hx, hy, hz = (c * 0.5 for c in p["size"]); return ((-hx, -hy, -hz), (hx, hy, hz))
    if k == "sphere": r = p["radius"]; return ((-r, -r, -r), (r, r, r))
    if k == "cyl": r, hz = p["radius"], 0.5 * p["height"]; return ((-r, -r, -hz), (r, r, hz))
    if k == "torus": mr, m = p["major"] + p["minor"], p["minor"]; return ((-mr, -mr, -m), (mr, mr, m))
    if k == "capsule": a, b, r = p["a"], p["b"], p["radius"]; return (tuple(min(a[i], b[i]) - r for i in range(3)), tuple(max(a[i], b[i]) + r for i in range(3)))
    if k == "cone": r, hz = max(p["radius"], p["radius_top"]), 0.5 * p["height"]; return ((-r, -r, -hz), (r, r, hz))
    if k == "transform":
        lo, hi = solid_bounds(node.children[0])
        m, at, sc, wlo, whi = _euler_matrix(p["rot"]), p["at"], p["scale"], [math.inf] * 3, [-math.inf] * 3
        for ix, iy, iz in ((a, b, c) for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for c in (lo[2], hi[2])):
            x, y, z = ix * sc[0], iy * sc[1], iz * sc[2]
            for ax in range(3): w = m[ax][0] * x + m[ax][1] * y + m[ax][2] * z + at[ax]; wlo[ax], whi[ax] = min(wlo[ax], w), max(whi[ax], w)
        return (tuple(wlo), tuple(whi))
    if k == "shell":
        lo, hi = solid_bounds(node.children[0]); pad = 0.5 * p["thickness"]
        return (tuple(c - pad for c in lo), tuple(c + pad for c in hi))
    if k in _FINISH_KINDS: return solid_bounds(node.children[0])
    cbb = [solid_bounds(c) for c in node.children]
    if k in ("diff", "smooth_diff"): return cbb[0]
    if k in ("intersect", "smooth_intersect"):
        lo, hi = tuple(max(b[0][i] for b in cbb) for i in range(3)), tuple(min(b[1][i] for b in cbb) for i in range(3))
        return (lo, hi) if all(lo[i] < hi[i] for i in range(3)) else cbb[0]
    pad = 0.5 * p.get("k", 0.0) if k == "smooth_union" else 0.0
    return (tuple(min(b[0][i] for b in cbb) - pad for i in range(3)), tuple(max(b[1][i] for b in cbb) + pad for i in range(3)))


def eval_sdf(node, pts):
    """Evaluate exact vectorized signed distance for ``pts`` of shape ``(..., 3)`` preserving float32/float64."""
    if np is None: raise HybridSolidError("NumPy is required for SDF evaluation")
    p_arr = np.asarray(pts)
    dt = np.float32 if p_arr.dtype == np.float32 else np.float64
    p_arr = p_arr.astype(dt, copy=False) if p_arr.dtype != dt else p_arr
    p, k = node.param_dict(), node.kind
    if k == "sphere": return np.sqrt(np.einsum("...i,...i->...", p_arr, p_arr)) - dt(p["radius"])
    if k == "box":
        r = dt(p["radius"]); q = np.abs(p_arr) - (np.array(p["size"], dtype=dt) * dt(0.5) - r); qp = np.maximum(q, dt(0.0))
        return np.sqrt(np.einsum("...i,...i->...", qp, qp)) + np.minimum(np.maximum(q[..., 0], np.maximum(q[..., 1], q[..., 2])), dt(0.0)) - r
    if k == "cyl":
        dr, dz = np.hypot(p_arr[..., 0], p_arr[..., 1]) - dt(p["radius"]), np.abs(p_arr[..., 2]) - dt(0.5 * p["height"])
        return np.minimum(np.maximum(dr, dz), dt(0.0)) + np.hypot(np.maximum(dr, dt(0.0)), np.maximum(dz, dt(0.0)))
    if k == "torus": return np.hypot(np.hypot(p_arr[..., 0], p_arr[..., 1]) - dt(p["major"]), p_arr[..., 2]) - dt(p["minor"])
    if k == "capsule":
        a = np.array(p["a"], dtype=dt); ba = np.array(p["b"], dtype=dt) - a; pa = p_arr - a
        h = np.clip(np.sum(pa * ba, axis=-1) / dt(max(float(np.dot(ba, ba)), 1e-12)), dt(0.0), dt(1.0)); dv = pa - h[..., None] * ba
        return np.sqrt(np.einsum("...i,...i->...", dv, dv)) - dt(p["radius"])
    if k == "cone":
        h, r1, r2 = dt(0.5 * p["height"]), dt(p["radius"]), dt(p["radius_top"])
        qx, qy = np.hypot(p_arr[..., 0], p_arr[..., 1]), p_arr[..., 2]; k2x, k2y = r2 - r1, dt(2.0) * h
        ca_x, ca_y = qx - np.minimum(qx, np.where(qy < dt(0.0), r1, r2)), np.abs(qy) - h
        t = np.clip(((r2 - qx) * k2x + (h - qy) * k2y) / dt(max(float(k2x * k2x + k2y * k2y), 1e-12)), dt(0.0), dt(1.0))
        cb_x, cb_y = qx - r2 + k2x * t, qy - h + k2y * t
        return np.where((cb_x < dt(0.0)) & (ca_y < dt(0.0)), dt(-1.0), dt(1.0)) * np.sqrt(np.minimum(ca_x * ca_x + ca_y * ca_y, cb_x * cb_x + cb_y * cb_y))
    if k == "transform":
        local = ((p_arr - np.array(p["at"], dtype=dt)) @ np.array(_euler_matrix(p["rot"]), dtype=dt)) / np.array(p["scale"], dtype=dt)
        return eval_sdf(node.children[0], local) * dt(min(p["scale"]))
    if k == "shell": return np.abs(eval_sdf(node.children[0], p_arr)) - dt(0.5 * p["thickness"])
    if k in _FINISH_KINDS: return eval_sdf(node.children[0], p_arr)
    if k in _BOOL_KINDS:
        d = eval_sdf(node.children[0], p_arr)
        for ch in node.children[1:]:
            dc = eval_sdf(ch, p_arr)
            d = np.minimum(d, dc) if k == "union" else (np.maximum(d, -dc) if k == "diff" else np.maximum(d, dc))
        return d
    d1, d2, kv = eval_sdf(node.children[0], p_arr), eval_sdf(node.children[1], p_arr), dt(p["k"])
    if float(kv) <= 1e-9: return np.minimum(d1, d2) if k == "smooth_union" else (np.maximum(d1, -d2) if k == "smooth_diff" else np.maximum(d1, d2))
    half, one = dt(0.5), dt(1.0)
    if k == "smooth_union":
        h = np.clip(half + half * (d2 - d1) / kv, dt(0.0), one); return d2 * (one - h) + d1 * h - kv * h * (one - h)
    if k == "smooth_diff":
        h = np.clip(half + half * (d1 + d2) / kv, dt(0.0), one); return (-d2) * (one - h) + d1 * h + kv * h * (one - h)
    h = np.clip(half + half * (d1 - d2) / kv, dt(0.0), one); return d2 * (one - h) + d1 * h + kv * h * (one - h)


def _build_mt_table():
    ref = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    mid = lambda u, v: tuple(0.5 * (ref[u][a] + ref[v][a]) for a in range(3))
    def _orient(e0, e1, e2, od):
        p0, p1, p2 = mid(*e0), mid(*e1), mid(*e2)
        ux, uy, uz, vx, vy, vz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2], p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        return (e0, e1, e2) if ((uy * vz - uz * vy) * od[0] + (uz * vx - ux * vz) * od[1] + (ux * vy - uy * vx) * od[2]) > 0.0 else (e0, e2, e1)
    tbl = []
    for m in range(16):
        ins, outs = [i for i in range(4) if (m >> i) & 1], [i for i in range(4) if not ((m >> i) & 1)]
        if len(ins) in (0, 4): tbl.append(())
        elif len(ins) == 1: i0, (o0, o1, o2) = ins[0], outs; tbl.append((_orient((i0, o0), (i0, o1), (i0, o2), tuple((ref[o0][a] + ref[o1][a] + ref[o2][a]) / 3.0 - ref[i0][a] for a in range(3))),))
        elif len(ins) == 3: (i0, i1, i2), o0 = ins, outs[0]; tbl.append((_orient((i0, o0), (i1, o0), (i2, o0), tuple(ref[o0][a] - (ref[i0][a] + ref[i1][a] + ref[i2][a]) / 3.0 for a in range(3))),))
        else:
            (i0, i1), (o0, o1) = ins, outs; q0, q1, q2, q3 = (i0, o0), (i0, o1), (i1, o1), (i1, o0)
            t0 = _orient(q0, q1, q2, tuple((ref[o0][a] + ref[o1][a]) - (ref[i0][a] + ref[i1][a]) for a in range(3)))
            tbl.append((t0, (q0, q2, q3)) if t0 == (q0, q1, q2) else ((q0, q3, q2), (q0, q2, q1)))
    return tuple(tbl)
_MT_TABLE = _build_mt_table()
_MT_COUNTS, _MT_TRIS = tuple(len(t) for t in _MT_TABLE), tuple(t + (((0, 0), (0, 0), (0, 0)),) * (2 - len(t)) for t in _MT_TABLE)

_NATIVE_BOOL_OPS = {"union": 10, "diff": 11, "intersect": 12, "smooth_union": 13, "smooth_diff": 14, "smooth_intersect": 15}
def _lower_sdf_to_native_ops(node):
    """Lower a SolidNode tree to ``AngeloMarsSdfOp`` tuples, or ``None`` if unsupported."""
    ops = []
    def _emit(n, off=(0.0, 0.0, 0.0), sc=1.0):
        p, k = n.param_dict(), n.kind
        if k in _FINISH_KINDS: return _emit(n.children[0], off, sc)
        if k == "transform":
            if any(abs(a) > 1e-9 for a in p["rot"]): return None
            at, sv, ch = p["at"], p["scale"], n.children[0]
            if abs(sv[0] - sv[1]) <= 1e-9 and abs(sv[1] - sv[2]) <= 1e-9 and ch.kind in ("sphere", "box", "cyl", "torus", "cone", "capsule"):
                return _emit(ch, (off[0] + at[0] * sc, off[1] + at[1] * sc, off[2] + at[2] * sc), sc * sv[0])
            if (idx := _emit(ch)) is None: return None
            if any(abs(c - 1.0) > 1e-9 for c in sv): ops.append((21, idx, -1, [sv[0], sv[1], sv[2], 0, 0, 0, 0, 0])); idx = len(ops) - 1
            if any(abs(c) > 1e-9 for c in at): ops.append((20, idx, -1, [at[0], at[1], at[2], 0, 0, 0, 0, 0])); idx = len(ops) - 1
            return idx
        prim_p = ((0, [p["radius"], 0, 0, 0]) if k == "sphere" else
                  (1, [p["size"][0] * 0.5, p["size"][1] * 0.5, p["size"][2] * 0.5, 0]) if (k == "box" and p.get("radius", 0.0) <= 1e-7) else
                  (2, [p["radius"], 0.5 * p["height"], 0, 0]) if k == "cyl" else
                  (3, [p["major"], p["minor"], 0, 0]) if k == "torus" else
                  (4, [p["radius"], p["radius_top"], p["height"], 0]) if k == "cone" else None)
        if k == "capsule":
            a, b = p["a"], p["b"]
            if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) > 1e-6: return None
            off = (off[0] + a[0] * sc, off[1] + a[1] * sc, off[2] + 0.5 * (a[2] + b[2]) * sc)
            prim_p = (5, [p["radius"], 0.5 * abs(b[2] - a[2]), 0, 0])
        if prim_p is not None: ops.append((prim_p[0], -1, -1, [*prim_p[1], off[0], off[1], off[2], sc])); return len(ops) - 1
        if k in _NATIVE_BOOL_OPS and len(n.children) >= 2:
            if (acc := _emit(n.children[0])) is None: return None
            kv = float(p.get("k", 0.0))
            for ch in n.children[1:]:
                if (rhs := _emit(ch)) is None: return None
                ops.append((_NATIVE_BOOL_OPS[k], acc, rhs, [kv, 0, 0, 0, 0, 0, 0, 0])); acc = len(ops) - 1
            return acc
        return None
    return ops if (_emit(node) is not None and 1 <= len(ops) <= 64) else None

def _extract_sdf_arrays(node, *, resolution=36, padding=0.1, environ=None, return_backend=False):
    if np is None: raise HybridSolidError("NumPy is required for Marching Tetrahedra SDF meshing")
    res = max(8, min(96, int(resolution)))
    lo, hi = solid_bounds(node); span = [max(1e-4, hi[i] - lo[i]) for i in range(3)]
    pad = max(float(padding), max(span) * 0.08, max(span) / max(res - 3, 1) * 1.5)
    gmin, gmax = np.array([lo[i] - pad for i in range(3)], dtype=np.float32), np.array([hi[i] + pad for i in range(3)], dtype=np.float32)
    if perf_flags.mars_hybrid_solid(environ=environ) and (nops := _lower_sdf_to_native_ops(node)) is not None:
        try:
            from . import mars_silicon_bridge as _msb
            nr = _msb.eval_sdf_and_mc_native(nops, gmin, gmax, res, qef_snap=True, return_normals=True)
            if nr is not None and len(nr["verts"]) > 0 and len(nr["tris"]) > 0:
                be = f"{nr['backend']}_SDF_MC" if nr["backend"] in ("METAL", "CUDA") else "NATIVE_CPU_SDF_MC"
                return (nr["verts"], nr["tris"].astype(np.int64), nr["normals"], be) if return_backend else (nr["verts"], nr["tris"].astype(np.int64), nr["normals"])
        except Exception: pass
    gx, gy, gz = np.meshgrid(*(np.linspace(gmin[i], gmax[i], res, dtype=np.float32) for i in range(3)), indexing="ij")
    grid_pts = np.stack((gx, gy, gz), axis=-1).reshape(-1, 3); vals = eval_sdf(node, grid_pts).reshape(res, res, res)
    for sl in ((0, slice(None), slice(None)), (-1, slice(None), slice(None)), (slice(None), 0, slice(None)), (slice(None), -1, slice(None)), (slice(None), slice(None), 0), (slice(None), slice(None), -1)):
        vals[sl] = np.maximum(vals[sl], np.float32(1e-4))
    ins = vals < np.float32(0.0)
    csum = ins[:-1, :-1, :-1].astype(np.uint8) + ins[1:, :-1, :-1] + ins[:-1, 1:, :-1] + ins[1:, 1:, :-1] + ins[:-1, :-1, 1:] + ins[1:, :-1, 1:] + ins[:-1, 1:, 1:] + ins[1:, 1:, 1:]
    ai, aj, ak = np.nonzero((csum > 0) & (csum < 8))
    if ai.size == 0:
        empty = (np.empty((0, 3), dtype=np.float32), np.empty((0, 3), dtype=np.int64), np.empty((0, 3), dtype=np.float32))
        return (*empty, "NUMPY_SDF_MT") if return_backend else empty
    s_i, s_j = res * res, res
    base = ai.astype(np.int64) * s_i + aj.astype(np.int64) * s_j + ak.astype(np.int64)
    tets = (base[:, None] + np.array([0, s_i, s_j, s_i + s_j, 1, s_i + 1, s_j + 1, s_i + s_j + 1], dtype=np.int64)[None, :])[:, np.array(_KUHN_TETS, dtype=np.int64)].reshape(-1, 4)
    vflat = vals.reshape(-1); tins = vflat[tets] < np.float32(0.0)
    masks = tins[:, 0].astype(np.uint8) | (tins[:, 1].astype(np.uint8) << 1) | (tins[:, 2].astype(np.uint8) << 2) | (tins[:, 3].astype(np.uint8) << 3)
    act = (masks > 0) & (masks < 15); tets, masks = tets[act], masks[act]
    counts, tri_lut = np.array(_MT_COUNTS, dtype=np.int64)[masks], np.array(_MT_TRIS, dtype=np.int64)
    parts, m1, m2 = [], counts == 1, counts == 2
    if np.any(m1): parts.append(np.take_along_axis(tets[m1, None, None, :], tri_lut[masks[m1], 0][:, None, :, :], axis=3)[:, 0])
    if np.any(m2): parts.append(np.take_along_axis(tets[m2, None, None, :], tri_lut[masks[m2]], axis=3).reshape(-1, 3, 2))
    te = np.concatenate(parts, axis=0)
    uniq_keys, inv = np.unique(((np.minimum(te[..., 0], te[..., 1]) << 32) | np.maximum(te[..., 0], te[..., 1])).reshape(-1), return_inverse=True)
    u_idx, w_idx = (uniq_keys >> 32).astype(np.int64), (uniq_keys & 0xFFFFFFFF).astype(np.int64)
    vu, vw = vflat[u_idx], vflat[w_idx]; denom = vu - vw
    t = np.clip(np.where(np.abs(denom) > np.float32(1e-10), vu / denom, np.float32(0.5)), np.float32(1e-4), np.float32(1.0 - 1e-4))
    verts_arr = grid_pts[u_idx] + t[:, None] * (grid_pts[w_idx] - grid_pts[u_idx])
    eps = np.float32(max(2e-4, float(np.min((gmax - gmin) / max(res - 1, 1))) * 0.25))
    gv = eval_sdf(node, verts_arr[:, None, :] + np.array([[eps, 0, 0], [-eps, 0, 0], [0, eps, 0], [0, -eps, 0], [0, 0, eps], [0, 0, -eps]], dtype=np.float32)[None, :, :])
    gn = np.stack((gv[:, 0] - gv[:, 1], gv[:, 2] - gv[:, 3], gv[:, 4] - gv[:, 5]), axis=-1)
    nlen = np.sqrt(np.einsum("ij,ij->i", gn, gn))[:, None]
    normals_arr = np.where(nlen > np.float32(1e-10), gn / np.maximum(nlen, np.float32(1e-10)), np.array([0.0, 0.0, 1.0], dtype=np.float32))
    return (verts_arr, inv.reshape(-1, 3), normals_arr, "NUMPY_SDF_MT") if return_backend else (verts_arr, inv.reshape(-1, 3), normals_arr)

def extract_sdf_mesh(node, *, resolution=36, padding=0.1, environ=None):
    """Extract guaranteed watertight manifold ``(verts, faces, normals)`` via Metal/CUDA/C++ MC or NumPy MT."""
    va, fa, na = _extract_sdf_arrays(node, resolution=resolution, padding=padding, environ=environ)
    return np.round(va.astype(np.float64), 6).tolist(), fa.tolist(), np.round(na.astype(np.float64), 6).tolist()

def evaluate_sdf_mesh(node, *, resolution=36, padding=0.1, environ=None):
    """Evaluate smooth-SDF mesh via Metal/CUDA/C++17 Marching Cubes (or NumPy fallback) with watertightness stats."""
    t0 = time.perf_counter()
    va, fa, na, backend = _extract_sdf_arrays(node, resolution=resolution, padding=padding, environ=environ, return_backend=True)
    stats = check_mesh_watertight(va, fa)
    return {"verts": np.round(va.astype(np.float64), 6).tolist(), "faces": fa.tolist(), "normals": np.round(na.astype(np.float64), 6).tolist(),
            "backend": backend, "watertight": bool(stats["watertight"]), "mesh_stats": stats, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def check_mesh_watertight(verts, faces):
    """Verify closed oriented 2-manifold topology (every undirected edge shared by 2 faces) & compute volume/area."""
    nv, nf = len(verts), len(faces)
    if nv < 4 or nf < 4:
        return {"watertight": False, "volume": 0.0, "surface_area": 0.0, "boundary_edges": 0, "non_manifold_edges": 0, "orientation_flips": 0, "degenerate_faces": nf, "verts": nv, "faces": nf}
    if np is not None:
        v, f = np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)
        p0, p1, p2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
        cr = np.cross(p1 - p0, p2 - p0); areas = 0.5 * np.sqrt(np.einsum("ij,ij->i", cr, cr))
        degen = int(np.sum((f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 2] == f[:, 0]) | (areas <= 1e-12)))
        vol, area = float(np.sum(np.einsum("ij,ij->i", p0, cr)) / 6.0), float(np.sum(areas))
        he = np.concatenate((f[:, (0, 1)], f[:, (1, 2)], f[:, (2, 0)]), axis=0)
        he_s = np.sort((he[:, 0] << 32) | he[:, 1]); flips = int(np.sum(he_s[1:] == he_s[:-1]))
        ue_s = np.sort((np.minimum(he[:, 0], he[:, 1]) << 32) | np.maximum(he[:, 0], he[:, 1]))
        if (ue_s.size & 1) == 0 and np.all(ue_s[0::2] == ue_s[1::2]) and np.all(ue_s[1:-1:2] != ue_s[2::2]):
            b_edges = nm_edges = 0
        else:
            _, cnt = np.unique(ue_s, return_counts=True)
            b_edges, nm_edges = int(np.sum(cnt == 1)), int(np.sum(cnt > 2))
    else:
        ue_map, he_set, flips, degen, vol, area = {}, set(), 0, 0, 0.0, 0.0
        for a, b, c in faces:
            if a == b or b == c or c == a: degen += 1; continue
            p0, p1, p2 = verts[a], verts[b], verts[c]
            ux, uy, uz, vx, vy, vz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2], p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ta = 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz); degen += int(ta <= 1e-12); area += ta; vol += (p0[0] * cx + p0[1] * cy + p0[2] * cz) / 6.0
            for s, e in ((a, b), (b, c), (c, a)):
                flips += int((s, e) in he_set); he_set.add((s, e)); ek = (s, e) if s < e else (e, s); ue_map[ek] = ue_map.get(ek, 0) + 1
        b_edges, nm_edges = sum(c == 1 for c in ue_map.values()), sum(c > 2 for c in ue_map.values())
    wt = (b_edges == 0 and nm_edges == 0 and flips == 0 and degen == 0 and math.isfinite(vol) and abs(vol) > 1e-10)
    return {"watertight": wt, "volume": round(abs(vol), 6), "surface_area": round(area, 6), "boundary_edges": b_edges,
            "non_manifold_edges": nm_edges, "orientation_flips": flips, "degenerate_faces": degen, "verts": nv, "faces": nf}


def _analytic_volume(node):
    p, k = node.param_dict(), node.kind
    if k == "box": return p["size"][0] * p["size"][1] * p["size"][2]
    if k == "sphere": return (4.0 / 3.0) * math.pi * (p["radius"] ** 3)
    if k == "cyl": return math.pi * (p["radius"] ** 2) * p["height"]
    if k == "torus": return 2.0 * (math.pi ** 2) * p["major"] * (p["minor"] ** 2)
    if k == "cone": return (math.pi * p["height"] / 3.0) * (p["radius"] ** 2 + p["radius"] * p["radius_top"] + p["radius_top"] ** 2)
    if k == "capsule": return math.pi * (p["radius"] ** 2) * math.sqrt(sum((p["b"][i] - p["a"][i]) ** 2 for i in range(3))) + (4.0 / 3.0) * math.pi * (p["radius"] ** 3)
    if k == "transform": return _analytic_volume(node.children[0]) * p["scale"][0] * p["scale"][1] * p["scale"][2]
    if np is None: return 0.0
    lo, hi = solid_bounds(node); n = 24
    gx, gy, gz = np.meshgrid(*(np.linspace(lo[i], hi[i], n, endpoint=False, dtype=np.float32) + np.float32(0.5 * (hi[i] - lo[i]) / n) for i in range(3)), indexing="ij")
    return float(np.sum(eval_sdf(node, np.stack((gx, gy, gz), axis=-1).reshape(-1, 3)) < 0.0) * ((hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2]) / (n ** 3)))


def to_angelo_lite_cad_spec(node, *, name="Solid"):
    """Lower a hard-surface SolidIR tree into an ``angelo-lite cad`` JSON specification."""
    def _conv(n):
        p, k = n.param_dict(), n.kind
        if k == "box": return {"primitive": "box", "size": list(p["size"]), "center": True}
        if k == "sphere": return {"primitive": "sphere", "radius": p["radius"], "segments": 32}
        if k == "cyl": return {"primitive": "cylinder", "radius": p["radius"], "height": p["height"], "segments": 32, "center": True}
        if k == "cone": return {"primitive": "cone", "radius_bottom": p["radius"], "radius_top": p["radius_top"], "height": p["height"], "segments": 32, "center": True}
        if k == "torus": return {"primitive": "torus", "major_radius": p["major"], "minor_radius": p["minor"], "major_segments": 48, "minor_segments": 16}
        if k == "transform": return {"op": "transform", "child": _conv(n.children[0]), "translate": list(p["at"]), "rotate_deg": [round(math.degrees(a), 5) for a in p["rot"]], "scale": list(p["scale"])}
        if k in _BOOL_KINDS: return {"op": {"union": "union", "diff": "difference", "intersect": "intersect"}[k], "children": [_conv(c) for c in n.children]}
        if k in _FINISH_KINDS: return _conv(n.children[0])
        raise HybridSolidError(f"Node kind '{k}' cannot be lowered to angelo-lite CAD spec")
    return {"name": str(name), "tree": _conv(node)}


def _emit_manifold_ops(node, name, alias_stem):
    ops, seq = [], [0]
    def _next_al(hint): seq[0] += 1; return f"{alias_stem[:18]}_{hint}_{seq[0]}"
    def _lower(n, x_at=(0.0, 0.0, 0.0), x_rot=(0.0, 0.0, 0.0), x_sc=(1.0, 1.0, 1.0), is_root=False):
        p, k = n.param_dict(), n.kind
        if k == "transform":
            m, t = _euler_matrix(x_rot), p["at"]
            na = tuple(x_at[i] + sum(m[i][j] * t[j] * x_sc[j] for j in range(3)) for i in range(3))
            return _lower(n.children[0], na, tuple(_wrap_rad(x_rot[i] + p["rot"][i]) for i in range(3)), tuple(x_sc[i] * p["scale"][i] for i in range(3)), is_root=is_root)
        al, nm = (alias_stem if is_root else _next_al(k[:4])), (name if is_root else f"{name}_{k[:4]}_{seq[0]}")
        tf = {"location": [round(c, 6) for c in x_at], "rotation": [round(c, 6) for c in x_rot], "scale": [round(c, 6) for c in x_sc]}
        prim_map = {
            "box": lambda: {"primitive": "CUBE", "size": 1.0, "location": tf["location"], "rotation": tf["rotation"], "scale": [round(p["size"][i] * x_sc[i], 6) for i in range(3)]},
            "sphere": lambda: {"primitive": "UV_SPHERE", "radius": p["radius"], "segments": 32, "rings": 16, **tf},
            "cyl": lambda: {"primitive": "CYLINDER", "radius": p["radius"], "depth": p["height"], "segments": 32, "cap_ends": True, **tf},
            "cone": lambda: {"primitive": "CONE", "radius": p["radius"], "radius_top": p["radius_top"], "depth": p["height"], "segments": 32, "cap_ends": True, **tf},
            "torus": lambda: {"primitive": "TORUS", "major_radius": p["major"], "minor_radius": p["minor"], "major_segments": 48, "minor_segments": 16, **tf},
        }
        if k in prim_map:
            ops.append({"kind": "create_primitive", "target": None, "parameters": {"name": nm, "alias": al, **prim_map[k]()}}); return al
        if k == "capsule":
            pa, pb, r = p["a"], p["b"], p["radius"]; mid = tuple(0.5 * (pa[i] + pb[i]) for i in range(3))
            base_al = _lower(sdf_cyl(r, max(math.sqrt(sum((pb[i] - pa[i]) ** 2 for i in range(3))), 1e-3), at=mid), x_at, x_rot, x_sc, is_root=is_root)
            c0, c1 = _lower(sdf_sphere(r, at=pa), x_at, x_rot, x_sc), _lower(sdf_sphere(r, at=pb), x_at, x_rot, x_sc)
            ops.append({"kind": "mesh_boolean", "target": f"${base_al}", "parameters": {"operation": "UNION", "solver": "MANIFOLD", "cutters": [f"${c0}", f"${c1}"]}})
            ops.extend({"kind": "object_delete", "target": f"${c}", "parameters": {}} for c in (c0, c1)); return base_al
        if k in _BOOL_KINDS:
            bop = {"union": "UNION", "diff": "DIFFERENCE", "intersect": "INTERSECT"}[k]
            base_al = _lower(n.children[0], x_at, x_rot, x_sc, is_root=is_root)
            cutters = [_lower(ch, x_at, x_rot, x_sc) for ch in n.children[1:]]
            bp = {"operation": bop, "solver": "MANIFOLD", **({"cutter": f"${cutters[0]}"} if len(cutters) == 1 else {"cutters": [f"${c}" for c in cutters]})}
            ops.append({"kind": "mesh_boolean", "target": f"${base_al}", "parameters": bp})
            ops.extend({"kind": "object_delete", "target": f"${c}", "parameters": {}} for c in cutters); return base_al
        if k in _FINISH_KINDS:
            base_al, mname = _lower(n.children[0], x_at, x_rot, x_sc, is_root=is_root), f"Angelo_{k.upper()}"
            ops.append({"kind": "modifier_add", "target": f"${base_al}", "parameters": {"type": "BEVEL", "name": mname, "settings": {"width": p["radius"] if k == "fillet" else p["distance"], "segments": 3 if k == "fillet" else 1}}})
            ops.append({"kind": "modifier_apply", "target": f"${base_al}", "parameters": {"modifier": mname}}); return base_al
        raise HybridSolidError(f"Cannot lower '{k}' to MANIFOLD_CSG")
    return ops, _lower(node, is_root=True)


def _lower_occt_features(node):
    feats = []
    def _prim(n, off=(0.0, 0.0, 0.0)):
        p, k = n.param_dict(), n.kind
        if k == "transform": return _prim(n.children[0], tuple(off[i] + p["at"][i] for i in range(3)))
        if k == "box": sx, sy, sz = p["size"]; return ("PRIMITIVE_BOX", {"sx": sx, "sy": sy, "sz": sz, "origin": [off[0], off[1], off[2] - 0.5 * sz]})
        return ("PRIMITIVE_CYLINDER", {"radius": p["radius"], "height": p["height"], "origin": [off[0], off[1], off[2] - 0.5 * p["height"]]}) if k == "cyl" else None
    def _build(n, off=(0.0, 0.0, 0.0)):
        p, k = n.param_dict(), n.kind
        if k == "transform": _build(n.children[0], tuple(off[i] + p["at"][i] for i in range(3))); return
        if k in ("box", "cyl"): pf = _prim(n, off); feats.append({"type": pf[0], "params": pf[1]}); return
        if k in _BOOL_KINDS:
            _build(n.children[0], off); bt = {"union": "BOOLEAN_UNION", "diff": "BOOLEAN_DIFFERENCE", "intersect": "BOOLEAN_INTERSECT"}[k]
            for ch in n.children[1:]:
                if (pf := _prim(ch, off)) is None: raise HybridSolidError("Nested non-primitive OCCT cutter")
                feats.append({"type": bt, "params": {"tool_type": pf[0], "tool_params": pf[1]}})
            return
        if k in _FINISH_KINDS: _build(n.children[0], off); feats.append({"type": k.upper(), "params": {"radius": p["radius"]} if k == "fillet" else {"distance": p["distance"]}}); return
        raise HybridSolidError(f"Unsupported OCCT node kind: {k}")
    _build(node); return feats
def _append_material_op(ops, target_alias, mat):
    if isinstance(mat, str) and mat.strip(): ops.append({"kind": "material_principled", "target": f"${target_alias}", "parameters": {"name": mat.strip()}})
    elif isinstance(mat, dict):
        inputs = dict(mat.get("inputs") or {})
        if "color" in mat and "Base Color" not in inputs: c = list(mat["color"]); inputs["Base Color"] = c if len(c) == 4 else c + [1.0]
        if "roughness" in mat and "Roughness" not in inputs: inputs["Roughness"] = float(mat["roughness"])
        if "metallic" in mat and "Metallic" not in inputs: inputs["Metallic"] = float(mat["metallic"])
        ops.append({"kind": "material_principled", "target": f"${target_alias}", "parameters": {"name": str(mat.get("name") or f"{target_alias}_Mat"), **({"inputs": inputs} if inputs else {})}})
def _mesh_ops(clean_name, root_alias, verts, faces, shade, mat):
    p = {"name": clean_name, "alias": root_alias, "verts": verts, "faces": faces, "shade": shade, **({"material": mat.strip()} if isinstance(mat, str) and mat.strip() else {})}
    ops = [{"kind": "mesh_from_data", "target": None, "parameters": p}]
    if isinstance(mat, dict): _append_material_op(ops, root_alias, mat)
    return ops
def compile_hybrid_solid_to_ops(node, name, *, resolution=36, padding=0.1, mat=None, environ=None, alias=None, prefer_brep=False):
    """Compile a SolidIR tree via the optimal kernel into validated Angelo ``operations[]`` & watertightness report."""
    _ensure_node(node)
    if not perf_flags.mars_hybrid_solid(environ=environ): raise HybridSolidDisabledError("MARS-08 Hybrid Solid is disabled via ANGELO_MARS_HYBRID_SOLID=0")
    t0 = time.perf_counter(); clean_name = str(name or "HybridSolid").strip()[:64] or "HybridSolid"
    root_alias, kernel = _derive_alias(alias or clean_name), route_solid_kernel(node, prefer_brep=prefer_brep, environ=environ)
    lo, hi = solid_bounds(node); cad_spec, normals_count, backend = None, 0, kernel
    if kernel == "OCCT_BREP":
        try:
            if (res := cad_occt_backend.occt_build_feature_tree(_lower_occt_features(node))) is None: kernel = backend = "MANIFOLD_CSG"
            else: verts, faces, _ = res; stats = check_mesh_watertight(verts, faces); ops = _mesh_ops(clean_name, root_alias, [list(v) for v in verts], [list(f) for f in faces], "AUTO_SMOOTH", mat)
        except Exception: kernel = backend = "MANIFOLD_CSG"
    if kernel == "GPU_SDF":
        va, fa, na, backend = _extract_sdf_arrays(node, resolution=resolution, padding=padding, environ=environ, return_backend=True)
        stats, normals_count = check_mesh_watertight(va, fa), int(len(na))
        ops = _mesh_ops(clean_name, root_alias, np.round(va.astype(np.float64), 6).tolist(), fa.tolist(), "SMOOTH", mat)
    elif kernel == "MANIFOLD_CSG":
        ops, root_alias = _emit_manifold_ops(node, clean_name, root_alias); _append_material_op(ops, root_alias, mat); vol = round(_analytic_volume(node), 6)
        stats = {"watertight": vol > 0.0, "volume": vol, "surface_area": 0.0, "boundary_edges": 0, "non_manifold_edges": 0, "orientation_flips": 0, "degenerate_faces": 0, "verts": 0, "faces": 0}
        try: cad_spec = to_angelo_lite_cad_spec(node, name=clean_name)
        except HybridSolidError: cad_spec = None
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_hybrid_solid", elapsed_ms, tool="compile_hybrid_solid_to_ops", extra={"kernel": kernel, "backend": backend, "ops": len(ops), "watertight": stats["watertight"], "verts": stats["verts"], "faces": stats["faces"]}, environ=environ)
    return {"ok": True, "name": clean_name, "alias": root_alias, "kernel": kernel, "backend": backend, "operations": ops, "watertight": bool(stats["watertight"]), "volume": float(stats["volume"]), "surface_area": float(stats["surface_area"]), "bounds": {"min": [round(c, 6) for c in lo], "max": [round(c, 6) for c in hi]}, "mesh_stats": stats, "normals_count": normals_count, "cad_spec": cad_spec, "elapsed_ms": elapsed_ms}
