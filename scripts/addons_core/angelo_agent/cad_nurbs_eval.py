# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 3D vector stand-in, STEP tokenizers, rational NURBS evaluators & IGES 128 parser."""

import math
import re

try:
    from mathutils import Vector as _Vec3
except ImportError:
    class _Vec3:
        """Pure-Python 3D vector stand-in when mathutils is unavailable (host unit tests)."""

        __slots__ = ("x", "y", "z")

        def __init__(self, coords=(0.0, 0.0, 0.0)):
            if isinstance(coords, _Vec3):
                self.x, self.y, self.z = coords.x, coords.y, coords.z
            else:
                self.x, self.y, self.z = float(coords[0]), float(coords[1]), float(coords[2])

        def __iter__(self):
            yield self.x
            yield self.y
            yield self.z

        def __getitem__(self, idx):
            return (self.x, self.y, self.z)[idx]

        def __add__(self, other):
            return _Vec3((self.x + other.x, self.y + other.y, self.z + other.z))

        def __sub__(self, other):
            return _Vec3((self.x - other.x, self.y - other.y, self.z - other.z))

        def __neg__(self):
            return _Vec3((-self.x, -self.y, -self.z))

        def __mul__(self, scalar):
            s = float(scalar)
            return _Vec3((self.x * s, self.y * s, self.z * s))

        __rmul__ = __mul__

        @property
        def length(self):
            return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

        def dot(self, other):
            return self.x * other.x + self.y * other.y + self.z * other.z

        def cross(self, other):
            return _Vec3((
                self.y * other.z - self.z * other.y,
                self.z * other.x - self.x * other.z,
                self.x * other.y - self.y * other.x,
            ))

        def normalized(self):
            ln = self.length
            if ln <= 1e-12:
                return _Vec3((0.0, 0.0, 0.0))
            inv = 1.0 / ln
            return _Vec3((self.x * inv, self.y * inv, self.z * inv))

        def orthogonal(self):
            ref = _Vec3((1.0, 0.0, 0.0)) if abs(self.x) < 0.9 else _Vec3((0.0, 1.0, 0.0))
            return self.cross(ref)


_REF_ID = re.compile(r"#(\d+)")
_STEP_STR = re.compile(r"'[^']*'")
_FLOAT_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?")


def _fvals(body):
    clean = _REF_ID.sub(" ", _STEP_STR.sub(" ", body))
    out = []
    for x in _FLOAT_RE.findall(clean):
        v = float(x.replace("D", "E").replace("d", "e"))
        if math.isfinite(v):
            out.append(v)
    return out


def _split_step_args(text):
    """Split top-level comma-separated STEP arguments respecting (...) nesting and '...' strings."""
    args, buf = [], []
    depth, in_str, i, n = 0, False, 0, len(text)
    while i < n:
        ch = text[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    in_str = False
        elif ch == "'":
            in_str = True
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf.clear()
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or args:
        args.append(tail)
    return args


def _step_ref(tok):
    m = _REF_ID.search(tok) if tok else None
    return int(m.group(1)) if m else None


def _step_refs(tok):
    return [int(r) for r in _REF_ID.findall(tok)] if tok else []


def _step_bool(tok, default=True):
    up = (tok or "").strip().upper()
    if up == ".F.":
        return False
    if up == ".T.":
        return True
    return default


def _norm_knots(knots, n, p):
    if not knots or len(knots) < n + p + 1:
        return [0.0] * (p + 1) + [i / float(max(1, n - p)) for i in range(1, n - p)] + [1.0] * (p + 1)
    return list(knots)


def _find_span(n, p, u, knots):
    """Piegl & Tiller Algorithm A2.1 O(log n) knot span lookup."""
    if u >= knots[n]:
        return n - 1
    if u <= knots[p]:
        return p
    lo, hi = p, n
    mid = (lo + hi) // 2
    while u < knots[mid] or u >= knots[mid + 1]:
        if u < knots[mid]:
            hi = mid
        else:
            lo = mid
        mid = (lo + hi) // 2
        if hi - lo <= 1:
            break
    return mid


def _basis_funs(span, u, p, knots):
    """Piegl & Tiller Algorithm A2.2 O(p^2) non-vanishing B-spline basis functions."""
    N = [0.0] * (p + 1)
    left = [0.0] * (p + 1)
    right = [0.0] * (p + 1)
    N[0] = 1.0
    for j in range(1, p + 1):
        left[j] = u - knots[span + 1 - j]
        right[j] = knots[span + j] - u
        saved = 0.0
        for r in range(j):
            denom = right[r + 1] + left[j - r]
            temp = (N[r] / denom) if abs(denom) > 1e-12 else 0.0
            N[r] = saved + right[r + 1] * temp
            saved = left[j - r] * temp
        N[j] = saved
    return N


def eval_nurbs_curve(ctrl_pts, weights, knots, degree, n_samples=24):
    """Exact O(p^2) Piegl & Tiller rational B-Spline curve evaluator (STEP, IGES Entity 126 & OpenNURBS)."""
    n = len(ctrl_pts)
    if n < 2:
        return list(ctrl_pts)
    p = max(1, min(int(degree), n - 1))
    w = list(weights) if (weights and len(weights) == n) else [1.0] * n
    U = _norm_knots(knots, n, p)
    u0, u1 = U[p], U[n]
    if u1 <= u0:
        return list(ctrl_pts)

    ns = max(2, int(n_samples))
    out = []
    for s in range(ns):
        u = u0 + (u1 - u0) * (s / float(ns - 1))
        span = _find_span(n, p, u, U)
        bf = _basis_funs(span, u, p, U)
        hx = hy = hz = hw = 0.0
        for j in range(p + 1):
            idx = span - p + j
            bw = bf[j] * w[idx]
            pt = ctrl_pts[idx]
            hx += bw * pt[0]
            hy += bw * pt[1]
            hz += bw * pt[2]
            hw += bw
        out.append((hx / hw, hy / hw, hz / hw) if abs(hw) > 1e-12 else tuple(ctrl_pts[min(n - 1, span)]))
    return out


def _eval_nurbs_surface_pt(grid_pts, w_grid, U, V, nu, nv, pu, pv, u, v):
    sp_u = _find_span(nu, pu, u, U)
    bu = _basis_funs(sp_u, u, pu, U)
    sp_v = _find_span(nv, pv, v, V)
    bv = _basis_funs(sp_v, v, pv, V)
    hx = hy = hz = hw = 0.0
    for a in range(pu + 1):
        ia = sp_u - pu + a
        ba = bu[a]
        for b in range(pv + 1):
            jb = sp_v - pv + b
            bw = ba * bv[b] * w_grid[ia][jb]
            pt = grid_pts[ia][jb]
            hx += bw * pt[0]
            hy += bw * pt[1]
            hz += bw * pt[2]
            hw += bw
    if abs(hw) > 1e-12:
        return (hx / hw, hy / hw, hz / hw)
    return tuple(grid_pts[min(nu - 1, sp_u)][min(nv - 1, sp_v)])


def eval_nurbs_surface(grid_pts, grid_w, knots_u, knots_v, deg_u, deg_v, su=14, sv=14,
                       u_range=None, v_range=None):
    """Exact 4D homogeneous tensor-product NURBS surface tessellator (divides by W(u, v) once)."""
    nu, nv = len(grid_pts), len(grid_pts[0]) if grid_pts else 0
    if nu < 2 or nv < 2:
        return [], []
    pu = max(1, min(int(deg_u), nu - 1))
    pv = max(1, min(int(deg_v), nv - 1))
    U = _norm_knots(knots_u, nu, pu)
    V = _norm_knots(knots_v, nv, pv)
    u0, u1, v0, v1 = U[pu], U[nu], V[pv], V[nv]
    if u1 <= u0 or v1 <= v0:
        return [], []
    if u_range is not None:
        u0 = max(u0, min(u1, float(u_range[0])))
        u1 = max(u0, min(U[nu], float(u_range[1])))
    if v_range is not None:
        v0 = max(v0, min(v1, float(v_range[0])))
        v1 = max(v0, min(V[nv], float(v_range[1])))
    if u1 <= u0 + 1e-12 or v1 <= v0 + 1e-12:
        return [], []
    w_grid = grid_w if (grid_w and len(grid_w) == nu and all(len(r) == nv for r in grid_w)) else [[1.0] * nv for _ in range(nu)]

    ns_u, ns_v = max(2, int(su)), max(2, int(sv))
    u_spans = []
    for iu in range(ns_u):
        u = u0 + (u1 - u0) * (iu / float(ns_u - 1))
        sp_u = _find_span(nu, pu, u, U)
        u_spans.append((sp_u, _basis_funs(sp_u, u, pu, U)))
    v_spans = []
    for iv in range(ns_v):
        v = v0 + (v1 - v0) * (iv / float(ns_v - 1))
        sp_v = _find_span(nv, pv, v, V)
        v_spans.append((sp_v, _basis_funs(sp_v, v, pv, V)))

    verts = []
    for sp_u, bu in u_spans:
        for sp_v, bv in v_spans:
            hx = hy = hz = hw = 0.0
            for a in range(pu + 1):
                ia = sp_u - pu + a
                ba = bu[a]
                for b in range(pv + 1):
                    jb = sp_v - pv + b
                    bw = ba * bv[b] * w_grid[ia][jb]
                    pt = grid_pts[ia][jb]
                    hx += bw * pt[0]
                    hy += bw * pt[1]
                    hz += bw * pt[2]
                    hw += bw
            verts.append((hx / hw, hy / hw, hz / hw) if abs(hw) > 1e-12 else tuple(grid_pts[min(nu - 1, sp_u)][min(nv - 1, sp_v)]))
    faces = []
    for iu in range(ns_u - 1):
        for iv in range(ns_v - 1):
            a = iu * ns_v + iv
            faces.append([a, a + 1, a + ns_v + 1, a + ns_v])
    return verts, faces


def parse_iges_nurbs_surface(toks, scale):
    """Parse IGES Entity 128 (Rational B-Spline Surface) into (verts, quad_faces)."""
    if len(toks) < 16:
        return [], []
    k1, k2 = int(float(toks[1])), int(float(toks[2]))
    m1, m2 = int(float(toks[3])), int(float(toks[4]))
    if not (1 <= k1 <= 200 and 1 <= k2 <= 200 and 1 <= m1 <= 16 and 1 <= m2 <= 16):
        return [], []
    n_ku = k1 + m1 + 2
    n_kv = k2 + m2 + 2
    idx = 10

    def _pf(tok):
        v = float(tok.replace("D", "E").replace("d", "e"))
        if not math.isfinite(v):
            raise ValueError("non-finite IGES value")
        return v

    try:
        knots_u = [_pf(t) for t in toks[idx:idx + n_ku]]
        idx += n_ku
        knots_v = [_pf(t) for t in toks[idx:idx + n_kv]]
        idx += n_kv
        n_ctrl = (k1 + 1) * (k2 + 1)
        weights = [_pf(t) for t in toks[idx:idx + n_ctrl]]
        idx += n_ctrl
        grid_pts, grid_w = [], []
        for i in range(k1 + 1):
            row_p, row_w = [], []
            for j in range(k2 + 1):
                flat = j * (k1 + 1) + i
                p_i = idx + flat * 3
                if p_i + 2 >= len(toks):
                    return [], []
                row_p.append(tuple(_pf(toks[p_i + c]) * scale for c in range(3)))
                row_w.append(weights[flat] if flat < len(weights) else 1.0)
            grid_pts.append(row_p)
            grid_w.append(row_w)
    except ValueError:
        return [], []
    return eval_nurbs_surface(grid_pts, grid_w, knots_u, knots_v, m1, m2)
