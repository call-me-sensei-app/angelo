# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""APVM-Lite: Safe restricted-AST procedural 3D compiler for ``angelo_scene_program`` (NO_NUMPY_OK; zero bpy/eval/exec)."""
import ast, copy, math, operator, re, time
from . import (action_boolean_spec, action_schemas, apvm_optimizer, material_rules, perf_flags, program_spec, safe_math_ast as _sma, safe_math_noise as _smn, scene_binding, world_sky)
MAX_SCRIPT_CHARS, MAX_AST_NODES, MAX_AST_DEPTH, MAX_VM_STEPS = 32768, 12000, 96, 400000
MAX_OPS, MAX_CHUNKED_OPS, MAX_COLLECTION_ITEMS, MAX_CALL_DEPTH, MAX_COMPILE_SECONDS = program_spec.MAX_OPERATIONS, program_spec.MAX_OPERATIONS * 6, 65536, 16, 6.0
_MAX_POW_EXP, _MAX_STR_LEN, _UNSET, _FMT_W_RE = 64.0, 4096, object(), re.compile(r"\d+")
class ApvmError(ValueError):
    def __init__(self, message, *, lineno=None): self.lineno = lineno; super().__init__(f"Line {lineno}: {message}" if lineno else str(message))
class ApvmDisabledError(ApvmError): pass
class _BreakSig(Exception): pass
class _ContSig(Exception): pass
class _RetSig(Exception):
    def __init__(self, value): self.value = value
_FORBIDDEN = frozenset("eval exec open compile __import__ getattr setattr delattr hasattr globals locals vars type object dir input breakpoint memoryview super classmethod staticmethod property format".split())
_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: None, ast.BitAnd: operator.and_, ast.BitOr: operator.or_}
_AUGOPS, _UNARYOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.BitAnd), (ast.UAdd, ast.USub, ast.Not)
_CMPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not}
_ALLOWED_NODES = (ast.Module, ast.Import, ast.ImportFrom, ast.alias, ast.Assign, ast.AugAssign, ast.Expr, ast.If, ast.For, ast.Return, ast.Pass, ast.Break, ast.Continue, ast.FunctionDef, ast.Constant, ast.Name, ast.Tuple, ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp, ast.comprehension, ast.Subscript, ast.Slice, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Attribute, ast.JoinedStr, ast.FormattedValue, ast.keyword, ast.arguments, ast.arg, ast.Load, ast.Store, ast.And, ast.Or, *tuple(_BINOPS), *_UNARYOPS, *tuple(_CMPS))
_SAFE_MATH_MAP = {"pi": math.pi, "tau": math.tau, "e": math.e, "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": _sma._safe_asin, "acos": _sma._safe_acos, "atan": math.atan, "atan2": math.atan2, "sqrt": _sma._safe_sqrt, "fabs": math.fabs, "floor": math.floor, "ceil": math.ceil, "pow": None, "exp": math.exp, "log": math.log, "log10": math.log10, "radians": math.radians, "degrees": math.degrees, "hypot": math.hypot, "isfinite": math.isfinite, "copysign": math.copysign, "fmod": math.fmod}
class _SafeMathNS:
    def __init__(self, members): self._m = dict(members)
    def __getattr__(self, k):
        if k in self._m: return self._m[k]
        raise ApvmError(f"math.{k} is not available in APVM-Lite")
_STR_ATTRS, _LIST_ATTRS, _DICT_ATTRS = frozenset("lower upper strip lstrip rstrip replace split join startswith endswith".split()), frozenset("append extend copy index count reverse".split()), frozenset("get keys values items copy update".split())
_REF_ATTRS, _MAT_ATTRS, _ITER_TYPES = frozenset("at rot scale bevel subsurf shade mat parent duplicate join alias name ref".split()), frozenset(("name", "patch")), (list, tuple, set, dict, str, type({}.keys()), type({}.values()), type({}.items()))
def _chk_str(s, ln):
    if len(s) > _MAX_STR_LEN: raise ApvmError("String exceeds limit", lineno=ln)
    return s
def _chk_list_add(obj, add, ln):
    if len(obj) + len(add) > MAX_COLLECTION_ITEMS: raise ApvmError("List limit", lineno=ln)
    return add
def _chk_dict_add(obj, d, ln):
    if not isinstance(d, dict) or len(obj) + len(d) > MAX_COLLECTION_ITEMS: raise ApvmError("Dict limit", lineno=ln)
    return d
def _sfmt(val, spec, ln):
    if any(int(m) > _MAX_STR_LEN for m in _FMT_W_RE.findall(str(spec))): raise ApvmError("Formatted string exceeds limit", lineno=ln)
    return format(val, str(spec))
def _validate_ast(tree):
    stack, count = [(tree, 0)], 0
    while stack:
        node, depth = stack.pop(); count += 1; ln = getattr(node, "lineno", None)
        if count > MAX_AST_NODES: raise ApvmError(f"Script exceeds {MAX_AST_NODES} AST nodes", lineno=ln)
        if depth > MAX_AST_DEPTH: raise ApvmError(f"Expression nesting exceeds {MAX_AST_DEPTH} AST nodes/depth limit", lineno=ln)
        if not isinstance(node, _ALLOWED_NODES): raise ApvmError(f"Disallowed construct: {type(node).__name__}", lineno=ln)
        if isinstance(node, ast.Import) and any(al.name != "math" or (al.asname and (al.asname.startswith("_") or al.asname in _FORBIDDEN)) for al in node.names): raise ApvmError("Disallowed construct: Import (only 'import math' allowed)", lineno=ln)
        elif isinstance(node, ast.ImportFrom) and (node.level != 0 or node.module != "math" or any(al.name == "*" or al.name.startswith("_") or (al.asname and (al.asname.startswith("_") or al.asname in _FORBIDDEN)) for al in node.names)): raise ApvmError("Disallowed construct: ImportFrom (only 'from math import ...' allowed)", lineno=ln)
        if isinstance(node, ast.Name) and (node.id.startswith("_") or node.id in _FORBIDDEN): raise ApvmError(f"Forbidden identifier: {node.id!r}", lineno=ln)
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"): raise ApvmError(f"Private attribute forbidden: {node.attr!r}", lineno=ln)
        if isinstance(node, ast.FunctionDef):
            a = node.args
            if node.name.startswith("_") or node.name in _FORBIDDEN: raise ApvmError(f"Forbidden function name: {node.name!r}", lineno=ln)
            if node.decorator_list or a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs: raise ApvmError("Only plain functions without decorators/*args/**kwargs allowed", lineno=ln)
            if any(arg.arg.startswith("_") or arg.arg in _FORBIDDEN for arg in a.args): raise ApvmError("Forbidden parameter name", lineno=ln)
        elif isinstance(node, ast.AugAssign) and not isinstance(node.op, _AUGOPS): raise ApvmError(f"Disallowed augmented op: {type(node.op).__name__}", lineno=ln)
        elif isinstance(node, ast.keyword) and node.arg is not None and node.arg.startswith("_"): raise ApvmError(f"Private keyword forbidden: {node.arg!r}", lineno=ln)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (bytes, complex)): raise ApvmError(f"Unsupported constant: {type(node.value).__name__}", lineno=ln)
        stack.extend((ch, depth + 1) for ch in ast.iter_child_nodes(node))
def _fin(val, label="value"):
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)): raise ApvmError(f"Expected finite numeric {label}")
    return float(val)
def _v3(val, label="vector"):
    if isinstance(val, (list, tuple)) and len(val) == 3: return [_fin(val[0], label), _fin(val[1], label), _fin(val[2], label)]
    raise ApvmError(f"{label} must be a 3-number sequence")
def _wrap_rad(a): fa = _fin(a, "rotation"); return (((fa + math.pi) % math.tau) - math.pi) if abs(fa) > (math.tau - 1e-6) else fa
def _v3_rot(val, label="rotation"): return [_wrap_rad(a) for a in _v3(val, label)]
def _v3s(val): return ([_fin(val, "scale")] * 3) if (isinstance(val, (int, float)) and not isinstance(val, bool)) else _v3(val, "scale")
def _rgba(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool): g = _fin(val, "color"); return [g, g, g, 1.0]
    if isinstance(val, str):
        s = val.strip().lstrip("#")
        if len(s) in (3, 6, 8) and all(c in "0123456789abcdefABCDEF" for c in s):
            if len(s) == 3: s = "".join(c * 2 for c in s)
            ch = [int(s[i:i + 2], 16) / 255.0 for i in range(0, len(s), 2)]; return ch if len(ch) == 4 else ch + [1.0]
    if isinstance(val, (list, tuple)) and len(val) in (3, 4): out = [_fin(v, "color") for v in val]; return out if len(out) == 4 else out + [1.0]
    raise ApvmError("Color must be an RGB (3), RGBA (4), grey float, or #RRGGBB hex string")
def _srange(*args):
    try: r = range(*args)
    except (TypeError, ValueError) as exc: raise ApvmError(f"Invalid range(): {exc}") from None
    if len(r) > MAX_COLLECTION_ITEMS: raise ApvmError(f"range() size {len(r)} exceeds limit {MAX_COLLECTION_ITEMS}")
    return list(r)
def _angles(n, start=0.0, span=math.tau):
    c, s, sp = int(n), _fin(start, "start"), _fin(span, "span")
    if not (0 <= c <= MAX_COLLECTION_ITEMS): raise ApvmError(f"angles() count out of bounds: {c}")
    return [s + sp * (i / c) for i in range(c)] if c else []
def _linspace(a, b, n):
    c, fa, fb = int(n), _fin(a, "a"), _fin(b, "b")
    if not (0 <= c <= MAX_COLLECTION_ITEMS): raise ApvmError(f"linspace() count out of bounds: {c}")
    return [fa] if c == 1 else ([fa + (fb - fa) * (i / (c - 1)) for i in range(c)] if c > 1 else [])
def _senum(it, start=0):
    if not isinstance(it, _ITER_TYPES) or len(it) > MAX_COLLECTION_ITEMS: raise ApvmError("enumerate() iterable invalid/large")
    return list(enumerate(it, int(start)))
def _szip(*its):
    if any(not isinstance(it, _ITER_TYPES) or len(it) > MAX_COLLECTION_ITEMS for it in its): raise ApvmError("zip() iterable invalid/large")
    return list(zip(*its))
def _spow(a, b):
    fa, fb = _fin(a, "base"), _fin(b, "exponent")
    if fb > _MAX_POW_EXP or abs(fb) > 1000.0: raise ApvmError(f"Exponent {fb} exceeds limit +{_MAX_POW_EXP}")
    if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool) and not isinstance(b, bool) and b >= 0:
        if abs(a) > 1 and b * math.log10(abs(a)) > 18.0: raise ApvmError("pow() result exceeds safe integer bounds")
        return a ** b
    if fb < 0.0 and abs(fa) > 1.0 and fb * math.log10(abs(fa)) < -300.0: return 0.0
    try: return _fin(math.pow(fa, fb), "pow result")
    except (OverflowError, ValueError) as exc: raise ApvmError(f"pow() failed: {exc}") from None
def _sbinop(op, a, b, ln):
    if isinstance(op, ast.Pow): return _spow(a, b)
    if isinstance(op, ast.Mult) and any(isinstance(s, (str, list, tuple)) and isinstance(c, int) and c > 0 and len(s) * c > (_MAX_STR_LEN if isinstance(s, str) else MAX_COLLECTION_ITEMS) for s, c in ((a, b), (b, a))): raise ApvmError("Sequence repetition exceeds limit", lineno=ln)
    if isinstance(op, ast.Add) and ((isinstance(a, str) and isinstance(b, str) and len(a) + len(b) > _MAX_STR_LEN) or (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) + len(b) > MAX_COLLECTION_ITEMS)): raise ApvmError("Sequence concatenation exceeds limit", lineno=ln)
    try: return _BINOPS[type(op)](a, b)
    except ApvmError: raise
    except Exception as exc: raise ApvmError(f"Operator {type(op).__name__} failed: {exc}", lineno=ln) from None
class _UserFunc:
    __slots__ = ("name", "params", "defaults", "body")
    def __init__(self, name, params, defaults, body): self.name, self.params, self.defaults, self.body = name, params, defaults, body
class _Vm:
    def __init__(self, env): self.scopes, self.steps, self.depth, self.deadline = [env], 0, 0, time.monotonic() + MAX_COMPILE_SECONDS
    def _tick(self, node):
        self.steps += 1
        if self.steps > MAX_VM_STEPS or ((self.steps & 255) == 0 and time.monotonic() > self.deadline): raise ApvmError(f"Execution exceeded VM steps ({MAX_VM_STEPS}) or time ({MAX_COMPILE_SECONDS}s) limit", lineno=getattr(node, "lineno", None))
    def _assign(self, tgt, val, ln):
        if isinstance(tgt, ast.Name): self.scopes[-1][tgt.id] = val
        elif isinstance(tgt, (ast.Tuple, ast.List)):
            seq = list(val)
            if len(seq) != len(tgt.elts): raise ApvmError("Unpack length mismatch", lineno=ln)
            for e, item in zip(tgt.elts, seq): self._assign(e, item, ln)
        elif isinstance(tgt, ast.Subscript):
            obj, key = self.eval(tgt.value), self.eval(tgt.slice)
            if isinstance(obj, dict) and len(obj) >= MAX_COLLECTION_ITEMS and key not in obj: raise ApvmError("Dict limit", lineno=ln)
            if isinstance(obj, list) and isinstance(key, slice): val = _chk_list_add(obj, list(val), ln)
            obj[key] = val
        else: raise ApvmError(f"Unsupported assignment target: {type(tgt).__name__}", lineno=ln)
    def run_stmts(self, stmts):
        for st in stmts:
            self._tick(st); ln = getattr(st, "lineno", None)
            if isinstance(st, ast.Expr): self.eval(st.value)
            elif isinstance(st, ast.Assign): val = self.eval(st.value); [self._assign(t, val, ln) for t in st.targets]
            elif isinstance(st, ast.AugAssign): self._assign(st.target, _sbinop(st.op, self.eval(st.target), self.eval(st.value), ln), ln)
            elif isinstance(st, ast.If): self.run_stmts(st.body if self.eval(st.test) else st.orelse)
            elif isinstance(st, ast.For):
                it, broke = self.eval(st.iter), False
                if not isinstance(it, _ITER_TYPES) or len(it) > MAX_COLLECTION_ITEMS: raise ApvmError("Loop iterable invalid/large", lineno=ln)
                for item in it:
                    self._tick(st); self._assign(st.target, item, ln)
                    try: self.run_stmts(st.body)
                    except _ContSig: continue
                    except _BreakSig: broke = True; break
                if not broke and st.orelse: self.run_stmts(st.orelse)
            elif isinstance(st, ast.FunctionDef): self.scopes[-1][st.name] = _UserFunc(st.name, [a.arg for a in st.args.args], [self.eval(d) for d in st.args.defaults], st.body)
            elif isinstance(st, ast.Import): self.scopes[-1].update({al.asname or al.name: _SAFE_MATH_NS for al in st.names})
            elif isinstance(st, ast.ImportFrom):
                for al in st.names:
                    if al.name not in _SAFE_MATH_MAP: raise ApvmError(f"Cannot import {al.name!r} from math", lineno=ln)
                    self.scopes[-1][al.asname or al.name] = _SAFE_MATH_MAP[al.name]
            elif isinstance(st, ast.Return):
                if len(self.scopes) <= 1: raise ApvmError("return outside function", lineno=ln)
                raise _RetSig(self.eval(st.value) if st.value is not None else None)
            elif isinstance(st, ast.Break): raise _BreakSig()
            elif isinstance(st, ast.Continue): raise _ContSig()
            elif not isinstance(st, ast.Pass): raise ApvmError(f"Unsupported statement: {type(st).__name__}", lineno=ln)
    def _call_user(self, fn, args, kw, ln):
        if self.depth >= MAX_CALL_DEPTH: raise ApvmError(f"Call depth exceeded {MAX_CALL_DEPTH}", lineno=ln)
        loc, n_req = {}, len(fn.params) - len(fn.defaults)
        for i, p in enumerate(fn.params):
            if i < len(args): loc[p] = args[i]
            elif p in kw: loc[p] = kw.pop(p)
            elif i >= n_req: loc[p] = fn.defaults[i - n_req]
            else: raise ApvmError(f"{fn.name}() missing argument {p!r}", lineno=ln)
        if len(args) > len(fn.params) or kw: raise ApvmError(f"{fn.name}() unexpected arguments", lineno=ln)
        self.depth += 1; self.scopes.append(loc)
        try: self.run_stmts(fn.body); return None
        except _RetSig as r: return r.value
        finally: self.scopes.pop(); self.depth -= 1
    def _attr(self, obj, attr, ln):
        if isinstance(obj, _SafeMathNS) or (isinstance(obj, Ref) and attr in _REF_ATTRS) or (isinstance(obj, MatSpec) and attr in _MAT_ATTRS): return getattr(obj, attr)
        if isinstance(obj, str) and attr in _STR_ATTRS: fn = getattr(obj, attr); return fn if attr not in ("join", "replace") else (lambda *a: _chk_str(fn(*a), ln))
        if isinstance(obj, list) and attr in _LIST_ATTRS:
            return getattr(obj, attr) if attr not in ("append", "extend") else (lambda x: obj.extend(_chk_list_add(obj, [x] if attr == "append" else list(x), ln)))
        if isinstance(obj, dict) and attr in _DICT_ATTRS:
            return getattr(obj, attr) if attr != "update" else (lambda d: obj.update(_chk_dict_add(obj, d, ln)))
        raise ApvmError(f"Attribute {attr!r} not allowed on {type(obj).__name__}", lineno=ln)
    def _comp(self, gens, idx, emit_fn, ln):
        if idx >= len(gens): emit_fn(); return
        g = gens[idx]; it = self.eval(g.iter)
        if not isinstance(it, _ITER_TYPES) or len(it) > MAX_COLLECTION_ITEMS: raise ApvmError("Comprehension iterable invalid/large", lineno=ln)
        for item in it:
            self._tick(g); self._assign(g.target, item, ln)
            if all(self.eval(c) for c in g.ifs): self._comp(gens, idx + 1, emit_fn, ln)
    def _eval_comp(self, node, ln):
        res = {} if isinstance(node, ast.DictComp) else ([] if isinstance(node, ast.ListComp) else set()); self.scopes.append({})
        try:
            def _emit():
                if len(res) >= MAX_COLLECTION_ITEMS: raise ApvmError("Comprehension limit", lineno=ln)
                if isinstance(node, ast.DictComp): res[self.eval(node.key)] = self.eval(node.value)
                else: (res.append if isinstance(node, ast.ListComp) else res.add)(self.eval(node.elt))
            self._comp(node.generators, 0, _emit, ln); return res
        finally: self.scopes.pop()
    def _eval_call(self, node, ln):
        fn, args, kw = self.eval(node.func), [self.eval(a) for a in node.args], {}
        for k in node.keywords:
            if k.arg is None:
                d = self.eval(k.value)
                if not isinstance(d, dict) or any(not isinstance(kk, str) or kk.startswith("_") for kk in d): raise ApvmError("Invalid **kwargs", lineno=ln)
                kw.update(d)
            else: kw[k.arg] = self.eval(k.value)
        if isinstance(fn, _UserFunc): return self._call_user(fn, args, kw, ln)
        if not callable(fn): raise ApvmError(f"{type(fn).__name__} is not callable", lineno=ln)
        try: return fn(*args, **kw)
        except ApvmError: raise
        except Exception as exc: raise ApvmError(str(exc), lineno=ln) from None
    def eval(self, node):
        ln = getattr(node, "lineno", None)
        if isinstance(node, ast.Constant): return node.value
        if isinstance(node, ast.Name):
            for sc in reversed(self.scopes):
                if node.id in sc: return sc[node.id]
            raise ApvmError(f"Undefined name: {node.id!r}", lineno=ln)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            if len(node.elts) > MAX_COLLECTION_ITEMS: raise ApvmError("Collection exceeds limit", lineno=ln)
            vals = [self.eval(e) for e in node.elts]; return tuple(vals) if isinstance(node, ast.Tuple) else (set(vals) if isinstance(node, ast.Set) else vals)
        if isinstance(node, ast.Dict):
            if len(node.keys) > MAX_COLLECTION_ITEMS: raise ApvmError("Dict exceeds limit", lineno=ln)
            out = {}
            for k, v in zip(node.keys, node.values):
                if k is None:
                    d = self.eval(v)
                    if not isinstance(d, dict) or len(out) + len(d) > MAX_COLLECTION_ITEMS: raise ApvmError("Invalid dict unpack", lineno=ln)
                    out.update(d)
                else: out[self.eval(k)] = self.eval(v)
            return out
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)): return self._eval_comp(node, ln)
        if isinstance(node, ast.BinOp): return _sbinop(node.op, self.eval(node.left), self.eval(node.right), ln)
        if isinstance(node, ast.UnaryOp): v = self.eval(node.operand); return +v if isinstance(node.op, ast.UAdd) else (-v if isinstance(node.op, ast.USub) else not v)
        if isinstance(node, ast.BoolOp):
            is_and = isinstance(node.op, ast.And); val = is_and
            for e in node.values:
                val = self.eval(e)
                if (not val) if is_and else bool(val): return val
            return val
        if isinstance(node, ast.Compare):
            left = self.eval(node.left)
            for op, cn in zip(node.ops, node.comparators):
                right = self.eval(cn)
                if not _CMPS[type(op)](left, right): return False
                left = right
            return True
        if isinstance(node, ast.IfExp): return self.eval(node.body if self.eval(node.test) else node.orelse)
        if isinstance(node, ast.Subscript): return self.eval(node.value)[self.eval(node.slice)]
        if isinstance(node, ast.Slice): return slice(self.eval(node.lower) if node.lower else None, self.eval(node.upper) if node.upper else None, self.eval(node.step) if node.step else None)
        if isinstance(node, ast.Attribute): return self._attr(self.eval(node.value), node.attr, ln)
        if isinstance(node, ast.JoinedStr):
            s = "".join(str(v.value) if isinstance(v, ast.Constant) else (_sfmt(self.eval(v.value), self.eval(v.format_spec), ln) if v.format_spec else str(self.eval(v.value))) for v in node.values)
            if len(s) > _MAX_STR_LEN: raise ApvmError("Formatted string exceeds limit", lineno=ln)
            return s
        if isinstance(node, ast.Call): self._tick(node); return self._eval_call(node, ln)
        raise ApvmError(f"Unsupported expression: {type(node).__name__}", lineno=ln)
def _as_ref(val):
    if isinstance(val, (Ref, str)): return val.ref if isinstance(val, Ref) else val
    raise ApvmError(f"Expected Ref or handle string, got {type(val).__name__}")
def _unwrap(val): return val.ref if isinstance(val, Ref) else (val.name if isinstance(val, MatSpec) else ([_unwrap(x) for x in val] if isinstance(val, (list, tuple)) else ({k: _unwrap(v) for k, v in val.items()} if isinstance(val, dict) else val)))
def _rot_dict(rot, rot_deg, *, keep_deg=False):
    if rot_deg is not None: return {("rotation_deg" if keep_deg else "rotation"): (_v3(rot_deg, "rot_deg") if keep_deg else [_wrap_rad(math.radians(a)) for a in _v3(rot_deg, "rot_deg")])}
    return {"rotation": _v3_rot(rot, "rot")} if rot is not None else {}
_BSDF_MAP = {"color": ("Base Color", _rgba), "base_color": ("Base Color", _rgba), "metal": ("Metallic", _fin), "metallic": ("Metallic", _fin), "rough": ("Roughness", _fin), "roughness": ("Roughness", _fin), "ior": ("IOR", _fin), "alpha": ("Alpha", _fin), "transmission": ("Transmission Weight", _fin), "transmission_weight": ("Transmission Weight", _fin), "sss": ("Subsurface Weight", _fin), "subsurface": ("Subsurface Weight", _fin), "subsurface_weight": ("Subsurface Weight", _fin), "sss_radius": ("Subsurface Radius", _v3), "sss_scale": ("Subsurface Scale", _fin), "specular": ("Specular IOR Level", _fin), "specular_ior_level": ("Specular IOR Level", _fin), "anisotropic": ("Anisotropic", _fin), "coat": ("Coat Weight", _fin), "coat_weight": ("Coat Weight", _fin), "coat_rough": ("Coat Roughness", _fin), "coat_roughness": ("Coat Roughness", _fin), "sheen": ("Sheen Weight", _fin), "sheen_weight": ("Sheen Weight", _fin), "emission": ("Emission Color", _rgba), "emission_color": ("Emission Color", _rgba), "emission_strength": ("Emission Strength", _fin)}
def _bsdf_inputs(kw):
    out = {}
    for k, v in kw.items():
        if v is None: continue
        if k not in _BSDF_MAP: raise ApvmError(f"Unknown Principled material argument: {k!r}")
        out[_BSDF_MAP[k][0]] = _BSDF_MAP[k][1](v)
    return out
class MatSpec:
    def __init__(self, builder, name, inputs, patch_steps=None): self._b, self.name, self.inputs, self._patch_steps, self._pending, self._emitted = builder, str(name), dict(inputs), (list(patch_steps) if patch_steps else None), [], False
    def bind(self, ref_str):
        if ref_str not in self._pending: self._pending.append(ref_str)
    def patch(self, steps): self._patch_steps = list(steps); return self
    def flush(self):
        targets = [t for t in self._pending if t not in self._b._deleted]; self._pending.clear()
        for ci in range(0, len(targets), 1 + material_rules.MAX_ALSO):
            ch = targets[ci:ci + 1 + material_rules.MAX_ALSO]; also = {"also": ch[1:]} if len(ch) > 1 else {}
            if not self._emitted:
                self._b.emit("material_principled", ch[0], {"name": self.name, "inputs": copy.deepcopy(self.inputs), **also}); self._emitted = True; self._b._mat_owner[self.name] = ch[0]
                if self._patch_steps: self._b.emit("node_graph_patch", ch[0], {"domain": "MATERIAL", "material": self.name, "steps": self._patch_steps}); self._patch_steps = None
            else: self._b.emit("material_assign", ch[0], {"material": self.name, **also})
class Ref:
    def __init__(self, builder, alias, name): self._b, self.alias, self.name, self.ref, self._mods = builder, alias, name, f"${alias}", set()
    def _mod_name(self, raw):
        base, cand, idx = str(raw), str(raw), 1
        while cand in self._mods: idx += 1; cand = f"{base}_{idx}"
        self._mods.add(cand); return cand
    def _csg(self, other, operation):
        refs = list(dict.fromkeys(_as_ref(x) for x in (other if isinstance(other, (list, tuple)) else [other])))
        if self.ref in refs: raise ApvmError("CSG cutter cannot be the target itself")
        for i in range(0, len(refs), action_boolean_spec.MAX_BOOLEAN_CUTTERS):
            ch = refs[i:i + action_boolean_spec.MAX_BOOLEAN_CUTTERS]
            self._b.emit("mesh_boolean", self.ref, {"operation": operation, "solver": "MANIFOLD", **({"cutter": ch[0]} if len(ch) == 1 else {"cutters": ch})})
        for r in refs: self._b._delete_ref(r)
        return self
    def __sub__(self, other): return self._csg(other, "DIFFERENCE")
    def __add__(self, other): return self._csg(other, "UNION")
    def __and__(self, other): return self._csg(other, "INTERSECT")
    def at(self, x, y=None, z=None): self._b.emit("transform", self.ref, {"mode": "SET", "location": _v3(x if y is None else (x, y, z), "location")}); return self
    def rot(self, rx, ry=None, rz=None, *, deg=False): r = _v3(rx if ry is None else (rx, ry, rz), "rotation"); self._b.emit("transform", self.ref, {"mode": "SET", "rotation": [_wrap_rad(math.radians(a) if deg else a) for a in r]}); return self
    def scale(self, sx, sy=None, sz=None): self._b.emit("transform", self.ref, {"mode": "SET", "scale": _v3s(sx) if sy is None else _v3((sx, sy, sz), "scale")}); return self
    def bevel(self, width=0.02, segments=2, apply=False, *, name=None, limit_method=None, angle_limit=None, clamp_overlap=None): mn = self._mod_name(name or "Angelo BEVEL"); st = {"width": _fin(width, "bevel width"), "segments": int(segments), **({"limit_method": str(limit_method).upper()} if limit_method else {}), **({"angle_limit": _fin(angle_limit, "angle_limit")} if angle_limit is not None else {}), **({"clamp_overlap": bool(clamp_overlap)} if clamp_overlap is not None else {})}; self._b.emit("modifier_add", self.ref, {"type": "BEVEL", "name": mn, "settings": st}); (self._b.emit("modifier_apply", self.ref, {"modifier": mn}) if apply else None); return self
    def subsurf(self, levels=2, render_levels=2, apply=False, *, name=None): mn = self._mod_name(name or "Angelo SUBSURF"); self._b.emit("modifier_add", self.ref, {"type": "SUBSURF", "name": mn, "settings": {"levels": int(levels), "render_levels": int(render_levels)}}); (self._b.emit("modifier_apply", self.ref, {"modifier": mn}) if apply else None); return self
    def shade(self, mode="SMOOTH", *, angle_deg=None): self._b.emit("object_shade", self.ref, {"mode": str(mode).upper(), **({"angle_deg": _fin(angle_deg, "angle_deg")} if angle_deg is not None else {})}); return self
    def mat(self, material_or_name, color=None, rough=None, metal=None, **bsdf_kwargs): self._b._bind_mat(self, material_or_name, {**({"color": color} if color is not None else {}), **({"rough": rough} if rough is not None else {}), **({"metal": metal} if metal is not None else {}), **bsdf_kwargs}); return self
    def parent(self, parent_ref, *, keep_transform=True): self._b.emit("parent_set", self.ref, {"parent": _as_ref(parent_ref), "keep_transform": bool(keep_transform)}); return self
    def duplicate(self, at=None, rot=None, rot_deg=None, scale=None, linked=True, name=None, alias=None):
        if linked: self._b._flush_mats_for({self.ref})
        al, nm = self._b._alloc_alias(alias or f"{self.alias}_dup"), self._b._alloc_name(name, f"{self.name}_dup")
        self._b.emit("object_duplicate", None, {"source": self.ref, "alias": al, "name": nm, "linked": bool(linked), **({"location": _v3(at, "location")} if at is not None else {})}); out = Ref(self._b, al, nm)
        if rot is not None or rot_deg is not None or scale is not None: self._b.emit("transform", out.ref, {"mode": "SET", **_rot_dict(rot, rot_deg), **({"scale": _v3s(scale)} if scale is not None else {})})
        return out
    def join(self, others): srcs = [_as_ref(x) for x in (others if isinstance(others, (list, tuple)) else [others])]; self._b._flush_mats_for({self.ref, *srcs}); self._b.emit("object_join", self.ref, {"sources": srcs}); self._b._deleted.update(srcs); return self
class _Builder:
    def __init__(self, *, scene_target=None): self.ops, self.post, self.scene_target, self._used, self._used_names, self._seq, self._mats, self._mat_owner, self._deleted, self._last_hero, self._raw_limit = [], {}, scene_target, set(), set(), 0, {}, {}, set(), None, MAX_CHUNKED_OPS * 2
    def _alloc_name(self, name, fallback):
        base = str(name if name is not None and str(name).strip() else fallback); cand, idx = base, 1
        while cand in self._used_names: idx += 1; cand = f"{base}_{idx}"
        self._used_names.add(cand); return cand
    def _alloc_alias(self, hint="obj"):
        base = re.sub(r"[^A-Za-z0-9_]", "_", str(hint or "obj")).strip("_") or "obj"
        base = (("o_" + base) if not base[0].isalpha() else base)[:24].lower(); cand = base
        while cand in self._used: self._seq += 1; cand = f"{base[:20]}_{self._seq}"
        self._used.add(cand); return cand
    def emit(self, kind, target, parameters):
        if len(self.ops) >= self._raw_limit: raise ApvmError(f"Script exceeded maximum operation budget ({MAX_CHUNKED_OPS})")
        self.ops.append({"kind": kind, "target": target, "parameters": parameters})
    def _delete_ref(self, ref_str): self._deleted.add(ref_str); self.emit("object_delete", ref_str, {})
    def _flush_mats_for(self, refs=None): [ms.flush() for ms in self._mats.values() if refs is None or any(r in refs for r in ms._pending)]
    def _bind_mat(self, ref, mat_or_name, kw=None):
        if isinstance(mat_or_name, MatSpec): mat_or_name.bind(ref.ref); return
        name, inputs = str(mat_or_name), _bsdf_inputs(kw or {}); ex = self._mats.get(name)
        if ex is not None:
            if inputs and ex.inputs != inputs: raise ApvmError(f"Material {name!r} already defined with different inputs")
            ex.bind(ref.ref)
        else: ms = MatSpec(self, name, inputs); self._mats[name] = ms; ms.bind(ref.ref)
    def _prim(self, prim, fields, *, name=None, alias=None, at=None, rot=None, rot_deg=None, scale=None, mat=None, bevel=None, shade=None):
        al = self._alloc_alias(alias or name or prim.lower()); nm = self._alloc_name(name, al)
        self.emit("create_primitive", None, {"primitive": prim, "name": nm, "alias": al, **fields, **({"location": _v3(at, "location")} if at is not None else {}), **_rot_dict(rot, rot_deg), **({"scale": _v3s(scale)} if scale is not None else {})})
        ref = Ref(self, al, nm)
        if mat is not None: self._bind_mat(ref, mat)
        if bevel is not None: ref.bevel(**bevel) if isinstance(bevel, dict) else (ref.bevel(width=bevel[0], segments=bevel[1]) if isinstance(bevel, (list, tuple)) else ref.bevel(width=bevel))
        if shade is not None: ref.shade(shade)
        return ref
    def _sized(self, prim, size, ndim, scale, kw):
        sc = _v3s(scale) if scale is not None else None
        if isinstance(size, (list, tuple)) and len(size) == ndim:
            sv = _v3(size, "size") if ndim == 3 else [_fin(size[0], "size"), _fin(size[1], "size"), 1.0]
            return self._prim(prim, {"size": 1.0}, scale=([sv[i] * sc[i] for i in range(3)] if sc else sv), **kw)
        return self._prim(prim, {"size": _fin(size, "size")}, scale=sc, **kw)
    def box(self, name=None, size=1.0, scale=None, *more, **kw):
        if isinstance(name, (int, float)) and not isinstance(name, bool): size, name, scale = ((name, size, more[0]) if more else ((name, size, scale) if isinstance(scale, (int, float)) and not isinstance(scale, bool) else name)), None, (kw.pop("scale", None) if (more or (isinstance(scale, (int, float)) and not isinstance(scale, bool))) else scale)
        elif isinstance(name, (list, tuple)) and len(name) == 3: size, name = name, None
        return self._sized("CUBE", size, 3, scale, {"name": name, **kw})
    def cyl(self, name=None, r=0.5, h=1.0, segs=32, cap_ends=True, **kw):
        if isinstance(name, (int, float)) and not isinstance(name, bool): h, r, name = (r if isinstance(r, (int, float)) else h), name, None
        return self._prim("CYLINDER", {"radius": _fin(kw.pop("radius", r), "r"), "depth": _fin(kw.pop("depth", h), "h"), "segments": int(kw.pop("segments", segs)), "cap_ends": bool(cap_ends)}, name=name, **kw)
    def cone(self, name=None, r1=0.5, r2=0.0, h=1.0, segs=32, cap_ends=True, **kw):
        if isinstance(name, (int, float)) and not isinstance(name, bool): r1, r2, h, name = name, r1, r2, None
        return self._prim("CONE", {"radius": _fin(r1, "r1"), "radius_top": _fin(r2, "r2"), "depth": _fin(h, "h"), "segments": int(segs), "cap_ends": bool(cap_ends)}, name=name, **kw)
    def sphere(self, name=None, r=0.5, segs=32, rings=16, **kw): return self._prim("UV_SPHERE", {"radius": _fin(kw.pop("radius", name if isinstance(name, (int, float)) and not isinstance(name, bool) else r), "r"), "segments": int(kw.pop("segments", segs)), "rings": int(rings)}, name=(None if isinstance(name, (int, float)) and not isinstance(name, bool) else name), **kw)
    def ico(self, name=None, r=0.5, subdiv=2, **kw): return self._prim("ICO_SPHERE", {"radius": _fin(kw.pop("radius", name if isinstance(name, (int, float)) and not isinstance(name, bool) else r), "r"), "subdivisions": int(subdiv)}, name=(None if isinstance(name, (int, float)) and not isinstance(name, bool) else name), **kw)
    def torus(self, name=None, major=1.0, minor=0.25, major_segs=48, minor_segs=12, **kw):
        if isinstance(name, (int, float)) and not isinstance(name, bool): minor, major, name = (major if isinstance(major, (int, float)) else minor), name, None
        return self._prim("TORUS", {"major_radius": _fin(major, "major"), "minor_radius": _fin(minor, "minor"), "major_segments": int(major_segs), "minor_segments": int(minor_segs)}, name=name, **kw)
    def plane(self, name=None, size=2.0, scale=None, **kw):
        if isinstance(name, (int, float)) and not isinstance(name, bool): size, name = ((name, size) if isinstance(size, (int, float)) and size != 2.0 else name), None
        elif isinstance(name, (list, tuple)) and len(name) == 2: size, name = name, None
        return self._sized("PLANE", size, 2, scale, {"name": name, **kw})
    def grid(self, name=None, size=2.0, x_segs=10, y_segs=10, **kw): return self._prim("GRID", {"size": _fin(size, "size"), "x_segments": int(x_segs), "y_segments": int(y_segs)}, name=name, **kw)
    def _proc(self, kind, base_p, *, name=None, alias=None, at=None, rot=None, rot_deg=None, scale=None, mat=None, shade="AUTO_SMOOTH", **extra):
        al = self._alloc_alias(alias or name or kind); nm = self._alloc_name(name, al); self.emit(kind, None, {"name": nm, "alias": al, "shade": str(shade).upper(), **base_p, **_unwrap(extra), **({"location": _v3(at, "location")} if at is not None else {}), **_rot_dict(rot, rot_deg, keep_deg=True), **({"scale": _v3s(scale)} if scale is not None else {})}); ref = Ref(self, al, nm); (self._bind_mat(ref, mat) if mat is not None else None); return ref
    def mesh(self, name=None, verts=None, faces=None, edges=None, uvs=None, **kw):
        nv = [[_fin(c, "vert") for c in v] if isinstance(v, (list, tuple)) else _fin(v, "vert") for v in verts] if isinstance(verts, (list, tuple)) else verts; nf = [[int(i) for i in f] for f in faces] if isinstance(faces, (list, tuple)) else faces; ne = [[int(i) for i in e] for e in edges] if isinstance(edges, (list, tuple)) else edges
        return self._proc("mesh_from_data", {"verts": nv, **({"faces": nf} if nf is not None else {}), **({"edges": ne} if ne is not None else {}), **({"uv": uvs.upper()} if isinstance(uvs, str) else ({"uv": "SMART"} if uvs is True else {}))}, name=name, **kw)
    def profile(self, name=None, shape=None, op="EXTRUDE", depth=1.0, **kw): return self._proc("mesh_profile", {"op": str(op).upper(), "depth": _fin(depth, "depth"), **({"profile": _unwrap(shape)} if shape is not None else {})}, name=name, **kw)
    def surface(self, name=None, x=None, y=None, z=None, shade="SMOOTH", **kw): return self._proc("mesh_parametric", {"x": x, "y": y, "z": z}, name=name, shade=shade, **kw)
    def terrain(self, name=None, size=(10.0, 10.0), res=(32, 32), height=None, heights=None, shade="SMOOTH", **kw): return self._proc("mesh_heightfield", {"size": [_fin(size[0]), _fin(size[1])], "resolution": [int(res[0]), int(res[1])], **({"height": height} if height is not None else {}), **({"heights": _unwrap(heights)} if heights is not None else {})}, name=name, shade=shade, **kw)
    def _mat_reg(self, name, inputs, patch_steps=None, target=None): ms = MatSpec(self, name, inputs, patch_steps=patch_steps); self._mats[ms.name] = ms; (ms.bind(_as_ref(target)) if target is not None else None); return ms
    def mat(self, name, color=(0.8, 0.8, 0.8, 1.0), rough=0.5, metal=0.0, target=None, **extra): return self._mat_reg(name, _bsdf_inputs({"color": color, "rough": rough, "metal": metal, **extra}), target=target)
    def checker_mat(self, name, color1=(0.9, 0.9, 0.9, 1.0), color2=(0.15, 0.15, 0.15, 1.0), scale=8.0, rough=0.5, metal=0.0, target=None): return self._mat_reg(name, _bsdf_inputs({"rough": rough, "metal": metal}), [{"op": "add", "node": "Checker", "type": "ShaderNodeTexChecker"}, {"op": "set", "node": "Checker", "socket": "Scale", "value": _fin(scale, "scale")}, {"op": "set", "node": "Checker", "socket": "Color1", "value": _rgba(color1)}, {"op": "set", "node": "Checker", "socket": "Color2", "value": _rgba(color2)}, {"op": "link", "from_node": "Checker", "from_socket": "Color", "to_node": "Principled BSDF", "to_socket": "Base Color"}], target=target)
    def shader_patch(self, target, material, steps, domain="MATERIAL"):
        dom, mname = str(domain).upper(), (material.name if isinstance(material, MatSpec) else material)
        if mname in self._mats: self._mats[mname].flush()
        tgt = self.scene_target if dom in ("WORLD", "COMPOSITOR") else (_as_ref(target) if target else self._mat_owner.get(str(mname or "")))
        self.emit("node_graph_patch", tgt, {"domain": dom, "steps": _unwrap(list(steps)), **({"material": str(mname)} if mname and dom == "MATERIAL" else {})})
    def tree(self, species="English Oak", height=5.0, detail="SCENE", seed=1, at=None, rot_deg=None, scale=None, name=None, alias=None, kind="tree", **kw):
        props = action_schemas.OPERATION_SCHEMAS["treegen_studio"]["properties"]["parameters"]["properties"]; det = str(detail).upper()
        det = det if det in props.get("detail", {}).get("enum", ("BALANCED", "CLOSEUP")) else ("CLOSEUP" if det == "CLOSEUP" else "BALANCED")
        p = {"operation": "GROW_PLANT", "species": str(species), "kind": str(kind), "height": _fin(height, "height"), "seed": int(seed), "detail": det, **{k: v for k, v in (("object_name", str(name) if name is not None else None), ("location", _v3(at, "location") if at is not None else None), ("rotation_deg", _v3(rot_deg, "rot_deg") if rot_deg is not None else None), ("scale", _v3s(scale) if scale is not None else None)) if v is not None and k in props}, **{k: _unwrap(v) for k, v in kw.items() if k in props}}
        ref = None
        if "alias" in props: al = self._alloc_alias(alias or name or "tree"); p["alias"] = al; ref = Ref(self, al, str(name or species))
        self.emit("treegen_studio", self.scene_target, p); return ref
    def anime_hero(self, style="GENSHIN_TALL", body_type="FEMALE", height_m=1.65, pose="A_POSE", at=None, rot=None, rot_deg=None, scale=None, name=None, alias=None, **kw): al = self._alloc_alias(alias or name or "hero"); nm = self._alloc_name(name, al); self.emit("anime_character_base", None, {"style": str(style).upper(), "body_type": str(body_type).upper(), "height_m": _fin(height_m, "height_m"), "pose": str(pose).upper(), "name": nm, "alias": al, **kw, **({"location": _v3(at, "location")} if at is not None else {}), **_rot_dict(rot, rot_deg), **({"scale": _v3s(scale)} if scale is not None else {})}); self._last_hero = Ref(self, al, nm); return self._last_hero
    def anime_eyes(self, target=None, alias=None, **kw): al = self._alloc_alias(alias or "anime_eyes"); self.emit("anime_eye_kit", _as_ref(target if target is not None else self._last_hero), {"alias": al, **_unwrap(kw)}); return Ref(self, al, al)
    def anime_garment(self, target=None, preset="TUNIC_TOP", alias=None, **kw): al = self._alloc_alias(alias or str(preset).lower()); self.emit("anime_garment_fit", _as_ref(target if target is not None else self._last_hero), {"garment_preset": str(preset).upper(), "alias": al, **_unwrap(kw)}); return Ref(self, al, str(kw.get("name") or al))
    def anime_hair(self, target=None, alias=None, method=None, **kw): al, tgt = self._alloc_alias(alias or "anime_hair"), _as_ref(target if target is not None else self._last_hero); (self.emit("stylized_hair_spec", None, {"head_object": tgt, "alias": al, **_unwrap(kw), **({"construction_method": str(method).upper()} if method else {})}) if (method is not None or "construction_method" in kw or "spec_json" in kw) else self.emit("anime_hair_style", tgt, {"alias": al, **_unwrap(kw)})); return Ref(self, al, str(kw.get("name") or al))
    def weather(self, targets, ground=None, preset="MOSSY_RUIN", apply_shader=True, **kw):
        tl, pr = [_as_ref(x) for x in (targets if isinstance(targets, (list, tuple)) else [targets])], str(preset).upper(); self._flush_mats_for(set(tl))
        self.emit("weathering_ops", self.scene_target, {"operation": "ADD_MASKS", "target_objects": tl, "preset": pr, **({"ground_object": _as_ref(ground)} if ground is not None else {}), **_unwrap(kw)})
        if apply_shader: self.emit("weathering_ops", self.scene_target, {"operation": "APPLY_SHADER", "target_objects": tl, "preset": pr})
    def generate(self, kind, name=None, alias=None, at=None, rot_deg=None, scale=None, mat=None, shade=None, seed=None, **params):
        al = self._alloc_alias(alias or name or str(kind).lower()); nm = str(name or al)
        self.emit("generate", None, {"generator": str(kind).upper(), "name": nm, "alias": al, "params": _unwrap(params), **({"location": _v3(at, "location")} if at is not None else {}), **({"rotation_deg": _v3(rot_deg, "rot_deg")} if rot_deg is not None else {}), **({"scale": _v3s(scale)} if scale is not None else {}), **({"shade": str(shade).upper()} if shade is not None else {}), **({"seed": int(seed)} if seed is not None else {})})
        ref = Ref(self, al, nm); (self._bind_mat(ref, mat) if mat is not None else None); return ref
    def repeat(self, source=None, mode="GRID", count=4, pattern=None, alias=None, **kw):
        p = {"pattern": str(pattern or mode).upper(), "count": int(count), **_unwrap(kw), **({"source": _as_ref(source)} if source is not None else {})}; ref = None
        if alias is not None: al = self._alloc_alias(alias); p["alias"] = al; ref = Ref(self, al, str(kw.get("name") or al))
        self.emit("repeat", None, p); return ref
    def op(self, kind, target=None, **parameters):
        k, params = str(kind), _unwrap(parameters); al = params.get("alias")
        if isinstance(params.get("rotation"), list) and len(params["rotation"]) == 3: params["rotation"] = _v3_rot(params["rotation"], "rotation")
        tgt = _as_ref(target) if (target is not None and target != "") else (self.scene_target if scene_binding.scene_only({"kind": k, "parameters": params}) else (self._mat_owner.get(str(params.get("material") or "")) if k == "node_graph_patch" else None))
        if isinstance(al, str) and al.strip(): al = al.strip().lstrip("$"); params["alias"] = al; self._used.add(al)
        self.emit(k, tgt, params); return Ref(self, al, str(params.get("name") or al)) if al else None
    def camera(self, name="Camera", at=(5, -5, 3), look_at=_UNSET, rot=None, rot_deg=None, lens=50.0, alias=None, **settings):
        s = dict(settings); at = s.pop("location", s.pop("pos", at)); lk = s.pop("target", look_at); lens = s.pop("focal_length", lens)
        if isinstance(name, (list, tuple)) and len(name) == 3: lk, at, name = (at if lk is _UNSET else lk), name, "Camera"
        al = self._alloc_alias(alias or name or "camera")
        if str(s.get("projection", "PERSP")).upper() != "ORTHO" and lens is not None: s.setdefault("lens", _fin(lens, "lens"))
        aim = {"look_at": [0.0, 0.0, 0.0]} if (lk is _UNSET and rot is None and rot_deg is None) else ({"look_at": _v3(lk, "look_at")} if (lk is not _UNSET and lk is not None) else _rot_dict(rot, rot_deg))
        self.emit("camera_create", None, {"name": str(name), "alias": al, "location": _v3(at, "at"), **aim, **({"settings": s} if s else {})}); return Ref(self, al, str(name))
    def light(self, name="Key", kind="AREA", energy=200.0, at=(3, -3, 5), look_at=None, rot=None, rot_deg=None, color=None, size=None, alias=None, **settings):
        s = dict(settings); at = s.pop("location", s.pop("pos", at)); look_at = s.pop("target", look_at); kind = s.pop("type", s.pop("light_type", kind)); energy = s.pop("power", energy)
        if "angle_deg" in s: s["angle"] = math.radians(_fin(s.pop("angle_deg"), "angle_deg"))
        if isinstance(kind, (list, tuple)) and len(kind) == 3: at, kind = kind, "AREA"
        elif isinstance(energy, (list, tuple)) and len(energy) == 3: at, energy = energy, 200.0
        al, lt = self._alloc_alias(alias or name or "light"), str(kind).upper()
        st = {"light_type": lt, "energy": _fin(energy, "energy"), **s, **({"color": [_fin(c, "color") for c in _rgba(color)[:3]]} if color is not None else {}), **({("size" if lt == "AREA" else "radius"): _fin(size, "size")} if size is not None else {})}
        self.emit("light_create", None, {"name": str(name), "alias": al, "location": _v3(at, "at"), "settings": st, **({"look_at": _v3(look_at, "look_at")} if look_at is not None else _rot_dict(rot, rot_deg))}); return Ref(self, al, str(name))
    def sky(self, elevation_deg=None, elevation=None, rotation_deg=None, rotation=None, strength=1.0, sun_disc=True, aerosol_density=1.0, sky_type="MULTIPLE_SCATTERING", color=None, **kw):
        kw = dict(kw); el = kw.pop("sun_elevation", elevation); el_d = kw.pop("sun_elevation_deg", elevation_deg); rt = kw.pop("sun_rotation", rotation); rt_d = kw.pop("sun_rotation_deg", rotation_deg)
        if el_d is None and el is not None and abs(_fin(el, "elevation")) > (math.pi * 0.5 + 1e-4): el_d, el = el, None
        if rt_d is None and rt is not None and abs(_fin(rt, "rotation")) > math.tau: rt_d, rt = rt, None
        sk = {"type": str(sky_type).upper(), "sun_disc": bool(sun_disc), "aerosol_density": _fin(aerosol_density, "aerosol_density"), **({"sun_elevation": math.radians(_fin(el_d, "elevation_deg"))} if el_d is not None else ({"sun_elevation": _fin(el, "elevation")} if el is not None else {})), **({"sun_rotation": math.radians(_fin(rt_d, "rotation_deg"))} if rt_d is not None else ({"sun_rotation": _fin(rt, "rotation")} if rt is not None else {})), **{k: v for k, v in kw.items() if k in world_sky.SKY_SETTINGS}}
        self.emit("world_configure", self.scene_target, {"sky": sk, "strength": _fin(strength, "strength"), **({"color": [_fin(c, "color") for c in _rgba(color)[:3]]} if color is not None else {})})
    def cycles(self, samples=64, device="GPU", denoise=True, resolution=None, transparent=None, **extra):
        ex = dict(extra)
        if isinstance(device, int) and not isinstance(device, bool): resolution, device, denoise = (device, denoise if isinstance(denoise, int) and not isinstance(denoise, bool) else device), "GPU", True
        if "gpu" in ex: device = "GPU" if ex.pop("gpu") else "CPU"
        if "res" in ex and resolution is None: resolution = ex.pop("res")
        if "width" in ex and "height" in ex and resolution is None: resolution = (ex.pop("width"), ex.pop("height"))
        self.emit("property_set", self.scene_target, {"values": {"render.engine": "CYCLES", "cycles.device": str(device).upper(), "cycles.samples": int(samples), "cycles.use_denoising": bool(denoise), **_unwrap(ex), **({"render.resolution_x": int(resolution[0]), "render.resolution_y": int(resolution[1])} if resolution is not None else {}), **({"render.film_transparent": bool(transparent)} if transparent is not None else {})}})
    def set_scene(self, **values): self.emit("property_set", self.scene_target, {"values": _unwrap(values)})
    def measure(self, kind, target=None, target_b=None, **kw): self.post.setdefault("measure", []).append({"kind": str(kind).upper(), **_unwrap(kw), **({"target": _as_ref(target)} if target is not None else {}), **({"target_b": _as_ref(target_b)} if target_b is not None else {})})
    def assert_check(self, kind, **kw): self.post.setdefault("assert", []).append({"kind": str(kind).lower(), **_unwrap(kw)})
    def shot(self, output, camera=None, res=(1024, 768), samples=64, fmt="PNG", overwrite=True, thumb=True): return {"output": str(output), "resolution": [int(res[0]), int(res[1])], "samples": int(samples), "format": str(fmt).upper(), "overwrite": bool(overwrite), "attach_thumbnail": bool(thumb), **({"camera": _as_ref(camera)} if camera is not None else {})}
    def export_glb(self, output, overwrite=True):
        cur, item = self.post.get("export"), {"output": str(output), "format": "GLB", "overwrite": bool(overwrite)}
        self.post["export"] = (cur + [item]) if isinstance(cur, list) else ([cur, item] if isinstance(cur, dict) else item)
    def render_still(self, output, camera=None, res=(1024, 768), samples=64, fmt="PNG", overwrite=True, thumb=True):
        cur, item = self.post.get("render"), self.shot(output, camera=camera, res=res, samples=samples, fmt=fmt, overwrite=overwrite, thumb=thumb)
        self.post["render"] = (cur + [item]) if isinstance(cur, list) else ([cur, item] if isinstance(cur, dict) else item)
    def deliver(self, glb=None, exports=None, renders=None, save=None, checkpoint=None):
        exps = ([{"output": str(glb), "format": "GLB", "overwrite": True}] if glb else []) + [({"output": str(e), "overwrite": True} if isinstance(e, str) else dict(e)) for e in ((exports if isinstance(exports, list) else [exports]) if exports else ())]
        if exps: self.post["export"] = exps[0] if len(exps) == 1 else exps
        if renders: self.post["render"] = (renders[0] if len(renders) == 1 else list(renders)) if isinstance(renders, list) else dict(renders)
        if save is not None: self.post["save"] = save
        if checkpoint is not None: self.post["checkpoint"] = str(checkpoint)
_SAFE_MATH_MAP["pow"] = _spow; _SAFE_MATH_NS = _SafeMathNS(_SAFE_MATH_MAP)
def _dsl_help(*_a, **_kw): return "APVM-Lite: box/cyl/cone/sphere/torus/plane/mesh(n,v,f)/profile/surface/terrain, a-b|a+b|a&b, .at/.rot/.scale/.bevel(w,s)/.shade/.mat(n,color,rough,metal), tree/anime_hero/anime_eyes/anime_hair/anime_garment/weather/generate/repeat/op, camera/light/sky/cycles/export_glb(out)/render_still(out)/deliver(glb=,renders=[shot()])."
def _build_env(b, environ=None):
    env = {"math": _SAFE_MATH_NS, "help": _dsl_help, "print": (lambda *_a, **_kw: None), "pi": math.pi, "tau": math.tau, "e": math.e, "True": True, "False": False, "None": None, "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": _sma._safe_asin, "acos": _sma._safe_acos, "atan": math.atan, "atan2": math.atan2, "sqrt": _sma._safe_sqrt, "exp": math.exp, "log": math.log, "log10": math.log10, "fabs": math.fabs, "copysign": math.copysign, "fmod": math.fmod, "isfinite": math.isfinite, "abs": abs, "min": min, "max": max, "round": round, "floor": math.floor, "ceil": math.ceil, "pow": _spow, "radians": math.radians, "rad": math.radians, "degrees": math.degrees, "deg": math.degrees, "hypot": math.hypot, "clamp": _sma._clamp, "lerp": _sma._lerp, "mix": _sma._lerp, "smoothstep": _sma._smoothstep, "noise": _smn.noise, "noise2": _smn.noise2, "noise3": _smn.noise3, "fbm": _smn.fbm, "hash1": _smn.hash1, "range": _srange, "len": len, "enumerate": _senum, "zip": _szip, "sum": sum, "sorted": sorted, "list": list, "dict": dict, "tuple": tuple, "str": str, "int": int, "float": float, "bool": bool, "angles": _angles, "linspace": _linspace, "vec3": lambda x, y, z: _v3((x, y, z), "vec3"), **{k: getattr(b, k) for k in ("box cyl cone sphere ico torus plane grid mesh profile surface terrain mat checker_mat shader_patch tree anime_hero anime_eyes anime_garment anime_hair weather generate repeat op camera light sky cycles set_scene measure assert_check shot export_glb render_still deliver").split()}}
    from . import mars_apvm_builtins as _mab; _mab.attach_mars_builtins(env, b, environ); return env
def _infer_scene_handle(base_args, scene_handle):
    return str(scene_handle) if scene_handle else next((r["handle"] for k in ("write_set", "read_set") for r in (base_args.get(k) or () if isinstance(base_args, dict) else ()) if isinstance(r, dict) and isinstance(r.get("handle"), str) and r["handle"].startswith("scn:")), None)
def compile_script_with_meta(script, *, base_args=None, optimize=None, environ=None, scene_handle=None):
    if not perf_flags.p1_apvm(environ): raise ApvmDisabledError("APVM-Lite is disabled via ANGELO_P1_APVM=0")
    t0 = time.perf_counter()
    if not isinstance(script, str) or not script.strip() or len(script) > MAX_SCRIPT_CHARS or any(ord(c) < 32 and c not in "\n\r\t" for c in script): raise ApvmError(f"Script must be a non-empty printable string (<= {MAX_SCRIPT_CHARS} characters)")
    try: tree = ast.parse(script, filename="<apvm>", mode="exec")
    except SyntaxError as exc: raise ApvmError(f"Syntax error: {exc.msg}", lineno=exc.lineno) from None
    _validate_ast(tree); builder = _Builder(scene_target=_infer_scene_handle(base_args, scene_handle))
    env = _build_env(builder, environ=environ)
    if perf_flags.mars_forge_jit(environ):
        from . import mars_apvm_builtins as _mab; vm_steps, vm_mode = _mab.run_forge_vm(tree, builder, env, max_steps=MAX_VM_STEPS, max_seconds=MAX_COMPILE_SECONDS, max_depth=MAX_CALL_DEPTH, environ=environ)
    else: vm = _Vm(env); vm.run_stmts(tree.body); vm_steps, vm_mode = vm.steps, "ast"
    builder._flush_mats_for(None); ops, post, meta = builder.ops, builder.post, {"vm_steps": vm_steps, "vm_mode": vm_mode, "raw_ops": len(builder.ops)}
    run_opt = perf_flags.p2_cpp_cad_bridge(environ) if optimize is None else bool(optimize)
    if run_opt and ops: ops, post, meta = apvm_optimizer.optimize_program(ops, post, meta, max_ops=MAX_CHUNKED_OPS, environ=environ)
    if not (1 <= len(ops) <= MAX_CHUNKED_OPS): raise ApvmError(f"Compiled program must emit 1-{MAX_CHUNKED_OPS} operations (got {len(ops)})")
    base = dict(base_args) if isinstance(base_args, dict) else {}
    if len(ops) <= MAX_OPS: prog = {"mode": base.get("mode", "APPLY"), "operations": ops, **{k: copy.deepcopy(base[k]) for k in ("on_error", "detail", "max_bytes", "rollback", "read_set", "write_set", "expected_checks", "post_views", "restore_checkpoint", "export_glb", "export_path") if k in base and base[k] is not None}}
    else:
        chunks = [{"operations": ops[i:i + MAX_OPS]} for i in range(0, len(ops), MAX_OPS)]
        for ck in ("expected_checks", "post_views"):
            if base.get(ck) is not None: chunks[-1][ck] = copy.deepcopy(base[ck])
        prog = {"mode": base.get("mode", "APPLY"), "programs": chunks, **{k: copy.deepcopy(base[k]) for k in ("on_error", "detail", "max_bytes", "rollback", "restore_checkpoint", "export_glb", "export_path") if k in base and base[k] is not None}}; meta["chunked_programs"] = len(chunks)
    merged_post = copy.deepcopy(base["post"]) if isinstance(base.get("post"), dict) else {}
    for pk, pv in post.items(): merged_post[pk] = (merged_post[pk] + pv) if (pk in ("measure", "assert") and isinstance(merged_post.get(pk), list)) else pv
    if merged_post: prog["post"] = merged_post
    dt_ms = (time.perf_counter() - t0) * 1000.0; meta["compile_ms"] = round(dt_ms, 3); perf_flags.record_trace("apvm_compile", dt_ms, tool="angelo_scene_program", extra={"ops": len(ops), "raw_ops": meta["raw_ops"], "vm_steps": vm_steps, "vm_mode": vm_mode, "optimized": run_opt}, environ=environ)
    return prog, meta
def compile_script_to_program(script, *, base_args=None, optimize=None, environ=None, scene_handle=None): return compile_script_with_meta(script, base_args=base_args, optimize=optimize, environ=environ, scene_handle=scene_handle)[0]
