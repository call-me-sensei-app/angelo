# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified pure-Python bounded math expression AST evaluator (NO_NUMPY_OK).

Evaluates ``=expr`` strings safely without ``eval()``, ``exec()``, attribute
access, subscripts, imports, lambdas, comprehensions, or loops. Shared across
``mesh_heightfield``, ``mesh_parametric``, ``repeat``, ``scene_assemble``,
``attribute_fill``, ``keyframes_set``, and procedural sculpt expressions.
"""

import ast
import math

from . import safe_math_noise as _noise

MAX_EXPR_CHARS = 512
MAX_AST_NODES = 128
MAX_AST_DEPTH = 24
MAX_EXPONENT = 16.0
MAX_ABS_VALUE = 1e9
MAX_TOTAL_EVALS = 5_000_000

CONSTANTS = {
    "pi": math.pi,
    "tau": math.tau,
    "e": math.e,
}


def _clamp(val, lo, hi):
    v = float(val)
    a, b = float(lo), float(hi)
    if a > b:
        a, b = b, a
    return a if v < a else (b if v > b else v)


def _lerp(a, b, t):
    return float(a) + (float(b) - float(a)) * float(t)


def _smoothstep(edge0, edge1, x):
    e0, e1 = float(edge0), float(edge1)
    if abs(e1 - e0) < 1e-12:
        return 0.0 if float(x) < e0 else 1.0
    t = _clamp((float(x) - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _step(edge, x):
    return 0.0 if float(x) < float(edge) else 1.0


def _sign(x):
    v = float(x)
    return -1.0 if v < 0.0 else (1.0 if v > 0.0 else 0.0)


def _fract(x):
    v = float(x)
    return v - math.floor(v)


def _safe_sqrt(x):
    return math.sqrt(max(0.0, float(x)))


def _safe_log(x, base=None):
    v = max(1e-12, float(x))
    if base is None:
        return math.log(v)
    b = max(1e-12, float(base))
    if abs(b - 1.0) < 1e-12:
        return 0.0
    return math.log(v, b)


def _safe_exp(x):
    return math.exp(_clamp(float(x), -40.0, 20.0))


def _safe_pow(a, b):
    base = float(a)
    exp = float(b)
    if abs(exp) > MAX_EXPONENT:
        raise ValueError(f"Exponent {exp} exceeds safe limit +/-{MAX_EXPONENT}")
    if base < 0.0 and not float(exp).is_integer():
        raise ValueError("Negative base with fractional exponent is not finite")
    if base == 0.0 and exp < 0.0:
        raise ValueError("Zero raised to negative power")
    res = math.pow(base, exp)
    if not math.isfinite(res) or abs(res) > MAX_ABS_VALUE:
        raise ValueError("Power result exceeded safe finite bounds")
    return res


def _safe_asin(x):
    return math.asin(_clamp(x, -1.0, 1.0))


def _safe_acos(x):
    return math.acos(_clamp(x, -1.0, 1.0))


FUNCTIONS = {
    "sin": (math.sin, 1, 1),
    "cos": (math.cos, 1, 1),
    "tan": (math.tan, 1, 1),
    "asin": (_safe_asin, 1, 1),
    "acos": (_safe_acos, 1, 1),
    "atan": (math.atan, 1, 1),
    "atan2": (math.atan2, 2, 2),
    "sinh": (lambda x: math.sinh(_clamp(x, -20.0, 20.0)), 1, 1),
    "cosh": (lambda x: math.cosh(_clamp(x, -20.0, 20.0)), 1, 1),
    "tanh": (math.tanh, 1, 1),
    "sqrt": (_safe_sqrt, 1, 1),
    "abs": (abs, 1, 1),
    "fabs": (math.fabs, 1, 1),
    "floor": (lambda x: float(math.floor(float(x))), 1, 1),
    "ceil": (lambda x: float(math.ceil(float(x))), 1, 1),
    "trunc": (lambda x: float(math.trunc(float(x))), 1, 1),
    "int": (lambda x: float(int(float(x))), 1, 1),
    "round": (lambda x: float(round(float(x))), 1, 1),
    "fmod": (lambda a, b: 0.0 if abs(float(b)) < 1e-12 else math.fmod(float(a), float(b)), 2, 2),
    "min": (min, 2, 8),
    "max": (max, 2, 8),
    "clamp": (_clamp, 3, 3),
    "lerp": (_lerp, 3, 3),
    "mix": (_lerp, 3, 3),
    "smoothstep": (_smoothstep, 3, 3),
    "step": (_step, 2, 2),
    "sign": (_sign, 1, 1),
    "fract": (_fract, 1, 1),
    "pow": (_safe_pow, 2, 2),
    "exp": (_safe_exp, 1, 1),
    "log": (_safe_log, 1, 2),
    "rad": (math.radians, 1, 1),
    "radians": (math.radians, 1, 1),
    "deg": (math.degrees, 1, 1),
    "degrees": (math.degrees, 1, 1),
    "hypot": (math.hypot, 2, 3),
    "hash": (_noise.hash1, 1, 2),
    "hash1": (_noise.hash1, 1, 2),
    "hash2": (_noise.hash2, 2, 3),
    "hash3": (_noise.hash3, 3, 4),
    "rand": (_noise.hash1, 1, 2),
    "noise": (_noise.noise, 2, 4),
    "noise2": (_noise.noise2, 2, 3),
    "noise3": (_noise.noise3, 3, 4),
    "fbm": (_noise.fbm, 2, 6),
    "ridged": (_noise.ridged, 2, 6),
    "voronoi": (_noise.voronoi, 2, 4),
}

_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub, ast.Not)
_ALLOWED_CMPS = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)


class SafeMathError(ValueError):
    """Raised when an expression violates safety, syntax, or numeric bounds."""


def _checked(val):
    try:
        out = float(val)
    except (OverflowError, ValueError, TypeError) as exc:
        raise SafeMathError(f"Non-numeric or overflowing math value: {exc}") from None
    if not math.isfinite(out) or abs(out) > MAX_ABS_VALUE:
        raise SafeMathError("Math expression exceeded safe finite bounds")
    return out


def strip_expr_prefix(source):
    """Return ``(is_expr, raw_expr)`` for a ``=expr`` prefixed string or plain string."""
    if not isinstance(source, str):
        return False, ""
    trimmed = source.strip()
    if trimmed.startswith("="):
        return True, trimmed[1:].strip()
    return False, trimmed


def is_expr_string(value):
    return isinstance(value, str) and value.strip().startswith("=")


class CompiledMathExpr:
    """Validated immutable AST ready for fast repeated evaluation."""

    __slots__ = ("source", "tree", "variables", "node_count", "_evals", "_max_evals")

    def __init__(self, source, tree, variables, node_count, max_evals=MAX_TOTAL_EVALS):
        self.source, self.tree = source, tree
        self.variables, self.node_count = frozenset(variables), node_count
        self._evals, self._max_evals = 0, int(max_evals)

    def _run(self, env):
        self._evals += 1
        if self._evals > self._max_evals:
            raise SafeMathError(f"Expression exceeded evaluation budget ({self._max_evals})")
        try:
            return _checked(_eval_node(self.tree.body, env or {}))
        except SafeMathError:
            raise
        except (OverflowError, ValueError, ZeroDivisionError) as exc:
            raise SafeMathError(f"Expression '{self.source[:64]}' failed: {exc}") from None

    def eval(self, env=None):
        """Evaluate expression against ``env`` dict, returning a finite float."""
        return self._run(env)

    def eval_bool(self, env=None):
        return bool(self._run(env))


def compile_expr(source, allowed_vars=(), *, require_prefix=False, max_evals=MAX_TOTAL_EVALS):
    """Parse and strictly validate a pure math expression string."""
    if not isinstance(source, str):
        raise SafeMathError("Expression must be a string")
    raw = source.strip()
    if raw.startswith("="):
        raw = raw[1:].strip()
    elif require_prefix:
        raise SafeMathError("Expression string must begin with '='")
    if not raw:
        raise SafeMathError("Expression cannot be empty")
    if len(raw) > MAX_EXPR_CHARS:
        raise SafeMathError(f"Expression exceeds {MAX_EXPR_CHARS} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise SafeMathError("Expression contains non-printable control characters")
    try:
        tree = ast.parse(raw, filename="<angelo-math>", mode="eval")
    except SyntaxError as exc:
        raise SafeMathError(f"Invalid math expression syntax: {exc.msg}") from None

    allowed_set = frozenset(allowed_vars or ()) | frozenset(CONSTANTS)
    used_vars = set()
    node_count = [0]

    def _walk(node, depth):
        node_count[0] += 1
        if node_count[0] > MAX_AST_NODES:
            raise SafeMathError(f"Expression exceeds {MAX_AST_NODES} AST nodes")
        if depth > MAX_AST_DEPTH:
            raise SafeMathError(f"Expression exceeds nesting depth {MAX_AST_DEPTH}")

        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise SafeMathError("Only finite numeric constants are allowed")
            if not math.isfinite(float(node.value)) or abs(float(node.value)) > MAX_ABS_VALUE:
                raise SafeMathError("Numeric constant out of finite bounds")
            return
        if isinstance(node, ast.Name):
            if node.id.startswith("_"):
                raise SafeMathError(f"Identifier '{node.id}' is not permitted")
            if allowed_vars is not None and node.id not in allowed_set:
                raise SafeMathError(f"Unknown variable '{node.id}'; allowed: {sorted(allowed_set)}")
            if node.id not in CONSTANTS:
                used_vars.add(node.id)
            return
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, _ALLOWED_UNARYOPS):
                raise SafeMathError(f"Unsupported unary operator {type(node.op).__name__}")
            _walk(node.operand, depth + 1)
            return
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, _ALLOWED_BINOPS):
                raise SafeMathError(f"Unsupported binary operator {type(node.op).__name__}")
            _walk(node.left, depth + 1)
            _walk(node.right, depth + 1)
            return
        if isinstance(node, ast.BoolOp):
            if not isinstance(node.op, (ast.And, ast.Or)):
                raise SafeMathError("Unsupported boolean operator")
            for v in node.values:
                _walk(v, depth + 1)
            return
        if isinstance(node, ast.Compare):
            if len(node.ops) != 1 or len(node.comparators) != 1:
                raise SafeMathError("Chained comparisons are not supported; use 'and'")
            if not isinstance(node.ops[0], _ALLOWED_CMPS):
                raise SafeMathError(f"Unsupported comparison {type(node.ops[0]).__name__}")
            _walk(node.left, depth + 1)
            _walk(node.comparators[0], depth + 1)
            return
        if isinstance(node, ast.IfExp):
            _walk(node.test, depth + 1)
            _walk(node.body, depth + 1)
            _walk(node.orelse, depth + 1)
            return
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise SafeMathError("Only positional calls to allowlisted math functions are permitted")
            fname = node.func.id
            spec = FUNCTIONS.get(fname)
            if spec is None:
                raise SafeMathError(f"Function '{fname}' is not in the safe math allowlist")
            _, min_a, max_a = spec
            if not (min_a <= len(node.args) <= max_a):
                raise SafeMathError(f"Function '{fname}' expects {min_a}..{max_a} arguments, got {len(node.args)}")
            for arg in node.args:
                _walk(arg, depth + 1)
            return
        raise SafeMathError(f"Disallowed expression construct: {type(node).__name__}")

    _walk(tree.body, 1)
    return CompiledMathExpr(raw, tree, used_vars, node_count[0], max_evals=max_evals)


def _eval_node(node, env):
    if isinstance(node, ast.Constant):
        return _checked(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            val = env[node.id]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise SafeMathError(f"Variable '{node.id}' must be numeric")
            return _checked(val)
        if node.id in CONSTANTS:
            return CONSTANTS[node.id]
        raise SafeMathError(f"Missing runtime variable '{node.id}'")
    if isinstance(node, ast.UnaryOp):
        v = _eval_node(node.operand, env)
        if isinstance(node.op, ast.UAdd): return _checked(+v)
        if isinstance(node.op, ast.USub): return _checked(-v)
        return 0.0 if v else 1.0
    if isinstance(node, ast.BinOp):
        left, right, op = _eval_node(node.left, env), _eval_node(node.right, env), node.op
        try:
            if isinstance(op, ast.Add): return _checked(left + right)
            if isinstance(op, ast.Sub): return _checked(left - right)
            if isinstance(op, ast.Mult): return _checked(left * right)
            if isinstance(op, ast.Div):
                if abs(right) < 1e-12: raise SafeMathError("Division by zero in math expression")
                return _checked(left / right)
            if isinstance(op, ast.FloorDiv):
                if abs(right) < 1e-12: raise SafeMathError("Floor division by zero in math expression")
                return _checked(math.floor(left / right))
            if isinstance(op, ast.Mod):
                if abs(right) < 1e-12: raise SafeMathError("Modulo by zero in math expression")
                return _checked(left % right)
            if isinstance(op, ast.Pow): return _checked(_safe_pow(left, right))
        except SafeMathError:
            raise
        except (OverflowError, ValueError, ZeroDivisionError) as exc:
            raise SafeMathError(f"Math operation failed: {exc}") from None
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for v in node.values:
                if not _eval_node(v, env): return 0.0
            return 1.0
        for v in node.values:
            if _eval_node(v, env): return 1.0
        return 0.0
    if isinstance(node, ast.Compare):
        left, right, op = _eval_node(node.left, env), _eval_node(node.comparators[0], env), node.ops[0]
        if isinstance(op, ast.Lt): return 1.0 if left < right else 0.0
        if isinstance(op, ast.LtE): return 1.0 if left <= right else 0.0
        if isinstance(op, ast.Gt): return 1.0 if left > right else 0.0
        if isinstance(op, ast.GtE): return 1.0 if left >= right else 0.0
        if isinstance(op, ast.Eq): return 1.0 if abs(left - right) <= 1e-9 else 0.0
        return 1.0 if abs(left - right) > 1e-9 else 0.0
    if isinstance(node, ast.IfExp):
        return _eval_node(node.body if _eval_node(node.test, env) else node.orelse, env)
    if isinstance(node, ast.Call):
        fn, args = FUNCTIONS[node.func.id][0], [_eval_node(arg, env) for arg in node.args]
        try:
            return _checked(fn(*args))
        except SafeMathError:
            raise
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise SafeMathError(f"Math function '{node.func.id}' failed: {exc}") from None
    raise SafeMathError(f"Unexpected AST node: {type(node).__name__}")


def resolve_number_or_expr(value, env=None, allowed_vars=None):
    """Return float for a literal number or ``=expr`` string."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        out = float(value)
        if not math.isfinite(out):
            raise SafeMathError("Numeric value must be finite")
        return out
    if is_expr_string(value):
        compiled = compile_expr(value, allowed_vars=allowed_vars, require_prefix=True)
        return compiled.eval(env)
    raise SafeMathError(f"Expected number or '=expr' string, got {type(value).__name__}")
