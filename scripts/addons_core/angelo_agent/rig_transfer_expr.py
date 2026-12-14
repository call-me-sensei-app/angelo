# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python safe AST compiler for scripted driver expressions -> native non-scripted driver recipes.

Zero ``bpy``, zero ``numpy``, and zero ``eval()``. Compiles linear, clamped, multi-variable SUM/AVERAGE,
``min``/``max``, ``abs``, ``radians``/``degrees``, ``not var``, and step ternary expressions deterministically.
"""

import ast
import math
import numbers

_SAFE_FUNCS = frozenset({"min", "max", "clamp", "abs", "radians", "degrees"})
_MAX_AST_NODES = 80


def _num_val(node):
    """Constant-fold numeric expressions (literals, ``pi``, unary/binary arithmetic, ``radians``/``degrees``)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, numbers.Real) and not isinstance(node.value, bool):
        v = float(node.value)
        return v if math.isfinite(v) else None
    if isinstance(node, ast.Name) and node.id == "pi":
        return math.pi
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        inner = _num_val(node.operand)
        if inner is None:
            return None
        return inner if isinstance(node.op, ast.UAdd) else -inner
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        lv, rv = _num_val(node.left), _num_val(node.right)
        if lv is None or rv is None:
            return None
        if isinstance(node.op, ast.Add):
            v = lv + rv
        elif isinstance(node.op, ast.Sub):
            v = lv - rv
        elif isinstance(node.op, ast.Mult):
            v = lv * rv
        else:
            if abs(rv) <= 1e-18:
                return None
            v = lv / rv
        return v if math.isfinite(v) else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords and len(node.args) == 1:
        iv = _num_val(node.args[0])
        if iv is None:
            return None
        if node.func.id == "radians":
            return math.radians(iv)
        if node.func.id == "degrees":
            return math.degrees(iv)
        if node.func.id == "abs":
            return abs(iv)
    return None


def _combine_bounds(lo, hi, n_lo, n_hi):
    if n_lo is not None:
        lo = n_lo if lo is None else max(lo, n_lo)
    if n_hi is not None:
        hi = n_hi if hi is None else min(hi, n_hi)
    return lo, hi


def _parse_bounded_affine(node, allowed_vars):
    """Parse ``node`` into ``(coeffs_dict, bias, lo, hi)`` pushing linear ops through inner clamp/min/max."""
    nv = _num_val(node)
    if nv is not None:
        return {}, nv, None, None
    if isinstance(node, ast.Name):
        return ({node.id: 1.0}, 0.0, None, None) if node.id in allowed_vars else None
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            sub = _parse_bounded_affine(node.operand, allowed_vars)
            return ({}, (0.0 if sub[1] else 1.0), None, None) if (sub is not None and not sub[0]) else None
        if isinstance(node.op, (ast.UAdd, ast.USub)):
            sub = _parse_bounded_affine(node.operand, allowed_vars)
            if sub is None:
                return None
            c, b, lo, hi = sub
            if isinstance(node.op, ast.UAdd):
                return c, b, lo, hi
            return {k: -v for k, v in c.items()}, -b, (-hi if hi is not None else None), (-lo if lo is not None else None)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        fn = node.func.id
        if fn == "clamp" and len(node.args) in (1, 3):
            v_lo = 0.0 if len(node.args) == 1 else _num_val(node.args[1])
            v_hi = 1.0 if len(node.args) == 1 else _num_val(node.args[2])
            if v_lo is None or v_hi is None or v_lo > v_hi:
                return None
            sub = _parse_bounded_affine(node.args[0], allowed_vars)
            if sub is None:
                return None
            lo, hi = _combine_bounds(sub[2], sub[3], v_lo, v_hi)
            return sub[0], sub[1], lo, hi
        if fn in ("min", "max") and len(node.args) == 2:
            a0, a1 = _num_val(node.args[0]), _num_val(node.args[1])
            if a0 is not None and a1 is None:
                bound, expr_arg = a0, node.args[1]
            elif a1 is not None and a0 is None:
                bound, expr_arg = a1, node.args[0]
            else:
                return None
            sub = _parse_bounded_affine(expr_arg, allowed_vars)
            if sub is None:
                return None
            lo, hi = _combine_bounds(sub[2], sub[3], bound if fn == "max" else None, bound if fn == "min" else None)
            return sub[0], sub[1], lo, hi
        if fn in ("radians", "degrees") and len(node.args) == 1:
            sub = _parse_bounded_affine(node.args[0], allowed_vars)
            if sub is None:
                return None
            k = math.pi / 180.0 if fn == "radians" else 180.0 / math.pi
            return ({v: s * k for v, s in sub[0].items()}, sub[1] * k,
                    (sub[2] * k if sub[2] is not None else None), (sub[3] * k if sub[3] is not None else None))
        return None
    if isinstance(node, ast.BinOp):
        left = _parse_bounded_affine(node.left, allowed_vars)
        right = _parse_bounded_affine(node.right, allowed_vars)
        if left is None or right is None:
            return None
        lc, lb, llo, lhi = left
        rc, rb, rlo, rhi = right
        if isinstance(node.op, (ast.Add, ast.Sub)):
            sign = 1.0 if isinstance(node.op, ast.Add) else -1.0
            if (llo is not None or lhi is not None) and (rlo is not None or rhi is not None or rc):
                return None
            if (rlo is not None or rhi is not None) and lc:
                return None
            out = dict(lc)
            for k, v in rc.items():
                nv = out.get(k, 0.0) + sign * v
                if not math.isfinite(nv):
                    return None
                out[k] = nv
            out = {k: v for k, v in out.items() if abs(v) > 1e-18}
            bias = lb + sign * rb
            if not math.isfinite(bias):
                return None
            if llo is not None or lhi is not None:
                nlo = (llo + sign * rb) if llo is not None else None
                nhi = (lhi + sign * rb) if lhi is not None else None
                if (nlo is not None and not math.isfinite(nlo)) or (nhi is not None and not math.isfinite(nhi)):
                    return None
                return out, bias, nlo, nhi
            if rlo is not None or rhi is not None:
                n_lo = lb + (rlo if sign > 0 else -rhi) if (rlo is not None if sign > 0 else rhi is not None) else None
                n_hi = lb + (rhi if sign > 0 else -rlo) if (rhi is not None if sign > 0 else rlo is not None) else None
                if (n_lo is not None and not math.isfinite(n_lo)) or (n_hi is not None and not math.isfinite(n_hi)):
                    return None
                return out, bias, n_lo, n_hi
            return out, bias, None, None
        if isinstance(node.op, ast.Mult):
            if not lc and llo is None and lhi is None:
                k, c, b, lo, hi = lb, rc, rb, rlo, rhi
            elif not rc and rlo is None and rhi is None:
                k, c, b, lo, hi = rb, lc, lb, llo, lhi
            else:
                return None
            if not math.isfinite(k):
                return None
            raw_nc = {vn: k * sv for vn, sv in c.items()}
            if any(not math.isfinite(v) for v in raw_nc.values()):
                return None
            nc = {vn: v for vn, v in raw_nc.items() if abs(v) > 1e-18}
            nb = k * b
            nlo = (lo * k if k >= 0.0 else hi * k) if (lo if k >= 0.0 else hi) is not None else None
            nhi = (hi * k if k >= 0.0 else lo * k) if (hi if k >= 0.0 else lo) is not None else None
            if not math.isfinite(nb) or (nlo is not None and not math.isfinite(nlo)) or (nhi is not None and not math.isfinite(nhi)):
                return None
            return nc, nb, nlo, nhi
        if isinstance(node.op, ast.Div):
            if rc or rlo is not None or rhi is not None or abs(rb) <= 1e-18:
                return None
            inv = 1.0 / rb
            if not math.isfinite(inv):
                return None
            raw_nc = {vn: sv * inv for vn, sv in lc.items()}
            if any(not math.isfinite(v) for v in raw_nc.values()):
                return None
            nc = {vn: v for vn, v in raw_nc.items() if abs(v) > 1e-18}
            nb = lb * inv
            nlo = (llo * inv if inv >= 0.0 else lhi * inv) if (llo if inv >= 0.0 else lhi) is not None else None
            nhi = (lhi * inv if inv >= 0.0 else llo * inv) if (lhi if inv >= 0.0 else llo) is not None else None
            if not math.isfinite(nb) or (nlo is not None and not math.isfinite(nlo)) or (nhi is not None and not math.isfinite(nhi)):
                return None
            return nc, nb, nlo, nhi
    return None


def _compile_special_expr(body, allowed):
    """Compile safe non-affine native patterns: ``min/max(v1,v2)``, ``abs(k*v+b)``, ``not v``, step ternary."""
    if isinstance(body, ast.Call) and isinstance(body.func, ast.Name) and body.func.id in ("min", "max") and not body.keywords:
        if len(body.args) >= 2 and all(isinstance(a, ast.Name) and a.id in allowed for a in body.args):
            return {"driver_type": "MIN" if body.func.id == "min" else "MAX", "vars": [a.id for a in body.args],
                    "keyframes": [(0.0, 0.0), (1.0, 1.0)], "clamp_min": None, "clamp_max": None, "extrapolation": "LINEAR"}
    if isinstance(body, ast.UnaryOp) and isinstance(body.op, ast.Not) and isinstance(body.operand, ast.Name) and body.operand.id in allowed:
        return {"driver_type": "AVERAGE", "vars": [body.operand.id], "keyframes": [(0.0, 1.0), (0.5, 0.0)],
                "interpolation": "CONSTANT", "clamp_min": 0.0, "clamp_max": 1.0, "extrapolation": "CONSTANT"}
    if isinstance(body, ast.IfExp) and isinstance(body.test, ast.Compare) and len(body.test.ops) == 1 and len(body.test.comparators) == 1:
        va, vb = _num_val(body.body), _num_val(body.orelse)
        lhs, rhs, op = body.test.left, body.test.comparators[0], body.test.ops[0]
        if va is not None and vb is not None and isinstance(lhs, ast.Name) and lhs.id in allowed:
            thr = _num_val(rhs)
            if thr is not None and isinstance(op, (ast.Gt, ast.GtE, ast.Lt, ast.LtE)):
                lo_y, hi_y = (vb, va) if isinstance(op, (ast.Gt, ast.GtE)) else (va, vb)
                return {"driver_type": "AVERAGE", "vars": [lhs.id], "keyframes": [(thr - 1e-4, lo_y), (thr, hi_y)],
                        "interpolation": "CONSTANT", "clamp_min": None, "clamp_max": None, "extrapolation": "CONSTANT"}
    if isinstance(body, ast.Call) and isinstance(body.func, ast.Name) and body.func.id == "abs" and len(body.args) == 1:
        sub = _parse_bounded_affine(body.args[0], allowed)
        if sub is not None and len(sub[0]) == 1 and sub[2] is None and sub[3] is None:
            vname, slope = next(iter(sub[0].items()))
            if abs(slope) > 1e-18:
                xz = -sub[1] / slope
                if math.isfinite(xz):
                    return {"driver_type": "AVERAGE", "vars": [vname],
                            "keyframes": [(xz - 1.0, abs(slope)), (xz, 0.0), (xz + 1.0, abs(slope))],
                            "clamp_min": 0.0, "clamp_max": None, "extrapolation": "LINEAR"}
    return None


def _build_linear_recipe(dtype, vnames, slope, bias, lo, hi):
    if not (math.isfinite(slope) and math.isfinite(bias)) or abs(slope) <= 1e-18:
        return None
    if lo is not None and hi is not None:
        if lo > hi:
            return None
        if abs(hi - lo) <= 1e-15:
            return {"driver_type": "AVERAGE", "vars": [], "constant": float(lo)}
        x0, x1 = (lo - bias) / slope, (hi - bias) / slope
        if not (math.isfinite(x0) and math.isfinite(x1)) or abs(x1 - x0) <= 1e-15:
            return None
        return {"driver_type": dtype, "vars": list(vnames), "keyframes": sorted([(x0, float(lo)), (x1, float(hi))], key=lambda p: p[0]),
                "clamp_min": float(lo), "clamp_max": float(hi), "extrapolation": "CONSTANT"}
    y1 = slope + bias
    if not math.isfinite(y1):
        return None
    return {"driver_type": dtype, "vars": list(vnames), "keyframes": [(0.0, float(bias)), (1.0, float(y1))],
            "clamp_min": float(lo) if lo is not None else None,
            "clamp_max": float(hi) if hi is not None else None, "extrapolation": "LINEAR"}


def compile_linear_scripted_expr(expression, var_names):
    """Safely compile linear/clamped/abs/min/max/step scripted driver expression to a native non-scripted recipe."""
    expr = str(expression or "").strip()
    if not expr or len(expr) > 256:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    nodes = list(ast.walk(tree))
    if len(nodes) > _MAX_AST_NODES:
        return None
    allowed = {str(v) for v in (var_names or ()) if v}
    for n in nodes:
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name) or n.func.id not in _SAFE_FUNCS or n.keywords:
                return None
        elif isinstance(n, (ast.Attribute, ast.Subscript, ast.Lambda, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
            return None

    spec = _compile_special_expr(tree.body, allowed)
    if spec is not None:
        return spec
    parsed = _parse_bounded_affine(tree.body, allowed)
    if parsed is None:
        return None
    coeffs, bias, lo, hi = parsed
    if lo is not None and hi is not None and lo > hi:
        return None
    if not coeffs:
        val = max(lo, bias) if lo is not None else bias
        val = min(hi, val) if hi is not None else val
        return {"driver_type": "AVERAGE", "vars": [], "constant": float(val)} if math.isfinite(val) else None
    if len(coeffs) == 1:
        vname, slope = next(iter(coeffs.items()))
        return _build_linear_recipe("AVERAGE", [vname], slope, bias, lo, hi)
    vals = list(coeffs.values())
    first = vals[0]
    if all(abs(v - first) <= 1e-6 * max(1.0, abs(first)) for v in vals):
        is_avg = abs(first - (1.0 / len(vals))) <= 1e-6
        return _build_linear_recipe("AVERAGE" if is_avg else "SUM", list(coeffs.keys()),
                                    1.0 if is_avg else first, bias, lo, hi)
    return None
