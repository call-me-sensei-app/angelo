# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-07 FORGE-JIT: Restricted CPython bytecode compiler & O(1) mesh hash for APVM-Lite (NO_NUMPY_OK).

Cross-platform pure stdlib (zero ``bpy``). Compiles validated APVM-Lite ASTs into native
CPython bytecode while preserving 100% of APVM's security boundary (step/time limits, call-depth
cap, collection/string/exponent caps, attribute allowlist, empty ``__builtins__``).
"""

import ast, copy, hashlib, json, math, operator, re, struct, time
from . import apvm_lite, perf_flags

_HASH_THRESHOLD_VERTS, _HASH_SAMPLE_COUNT, _HASH_EDGE_SAMPLE_COUNT = 512, 64, 32
_MESH_SKIP_KEYS = frozenset({"name", "alias", "location", "rotation", "rotation_deg", "scale", "parent", "collection"})
_MESH_ARRAY_KEYS = frozenset({"verts", "faces", "faces_quads", "faces_tris", "edges"})
_FMT_WIDTH_RE = re.compile(r"\d+")
_AUG_OPS = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div", ast.FloorDiv: "fdiv", ast.Mod: "mod", ast.BitAnd: "and"}
_SIMPLE_AUG_FN = {"sub": operator.sub, "div": operator.truediv, "fdiv": operator.floordiv, "mod": operator.mod, "and": operator.and_}

def _name_load(ident): return ast.Name(id=ident, ctx=ast.Load())
def _const(value): return ast.Constant(value=value)
def _is_num_const(n): return isinstance(n, ast.Constant) and type(n.value) in (int, float)
def _is_float_const(n): return isinstance(n, ast.Constant) and type(n.value) is float
def _call_helper(ident, args, node=None):
    call = ast.Call(func=_name_load(ident), args=list(args), keywords=[])
    return ast.copy_location(call, node) if node is not None else call
def _has_subscript_target(target):
    return isinstance(target, ast.Subscript) or (isinstance(target, (ast.Tuple, ast.List)) and any(_has_subscript_target(e) for e in target.elts))
def _shallow_stmt_weight(stmts):
    w = 0
    for st in stmts:
        w += 1 + (0 if isinstance(st, (ast.For, ast.If, ast.FunctionDef)) else sum(1 for s in ast.walk(st) if isinstance(s, ast.Call)))
    return max(1, w)


class _ForgeAstRewriter(ast.NodeTransformer):
    """Rewrite a validated APVM AST to enforce every runtime guard at bytecode speed."""
    def __init__(self): self._func_depth, self._comp_depth = 0, 0
    def _visit_stmts(self, stmts, *, inject_tick_ln=None, extra_weight=0):
        out = []
        if inject_tick_ln is not None:
            tick = ast.Expr(value=_call_helper("__apvm_tick__", [_const(inject_tick_ln), _const(_shallow_stmt_weight(stmts) + extra_weight)]))
            tick.lineno = tick.end_lineno = inject_tick_ln; tick.col_offset = tick.end_col_offset = 0; out.append(tick)
        for st in stmts:
            res = self.visit(st)
            if isinstance(res, list): out.extend(res)
            elif res is not None: out.append(res)
        return out
    def visit_Module(self, node):
        node.body = self._visit_stmts(node.body, inject_tick_ln=getattr(node.body[0], "lineno", 1) if node.body else 1); return node
    def visit_Import(self, node):
        out = [ast.copy_location(ast.Assign(targets=[ast.Name(id=al.asname or al.name, ctx=ast.Store())], value=_name_load("__apvm_math__")), node) for al in node.names]
        return out or ast.copy_location(ast.Pass(), node)
    def visit_ImportFrom(self, node):
        ln = getattr(node, "lineno", None)
        out = [ast.copy_location(ast.Assign(targets=[ast.Name(id=al.asname or al.name, ctx=ast.Store())], value=_call_helper("__apvm_import_from__", [_const(al.name), _const(ln)], node)), node) for al in node.names]
        return out or ast.copy_location(ast.Pass(), node)
    def visit_FunctionDef(self, node):
        ln = getattr(node, "lineno", 1); node.args.defaults = [self.visit(d) for d in node.args.defaults]; self._func_depth += 1
        try: body = self._visit_stmts(node.body, inject_tick_ln=None)
        finally: self._func_depth -= 1
        enter = ast.copy_location(ast.Expr(value=_call_helper("__apvm_enter__", [_const(ln)], node)), node)
        exit_call = ast.copy_location(ast.Expr(value=_call_helper("__apvm_exit__", [], node)), node)
        node.body = [enter, ast.copy_location(ast.Try(body=body or [ast.copy_location(ast.Pass(), node)], handlers=[], orelse=[], finalbody=[exit_call]), node)]
        return node
    def visit_Return(self, node):
        if self._func_depth <= 0: raise apvm_lite.ApvmError("return outside function", lineno=getattr(node, "lineno", None))
        return self.generic_visit(node)
    def visit_If(self, node):
        ln = getattr(node, "lineno", 1); node.test, node.body = self.visit(node.test), self._visit_stmts(node.body, inject_tick_ln=ln)
        if node.orelse: node.orelse = self._visit_stmts(node.orelse, inject_tick_ln=getattr(node.orelse[0], "lineno", ln))
        return node
    def visit_For(self, node):
        ln = getattr(node, "lineno", 1); node.iter = _call_helper("__apvm_iter__", [self.visit(node.iter), _const(ln)], node)
        if _has_subscript_target(node.target): raise apvm_lite.ApvmError("Unsupported loop target: Subscript", lineno=ln)
        node.target, node.body = self._check_store_target(node.target, ln), self._visit_stmts(node.body, inject_tick_ln=ln, extra_weight=1)
        if node.orelse: node.orelse = self._visit_stmts(node.orelse, inject_tick_ln=getattr(node.orelse[0], "lineno", ln))
        return node
    def _slice_expr(self, sl, node):
        if isinstance(sl, ast.Slice):
            return _call_helper("__apvm_slice__", [self.visit(sl.lower) if sl.lower else _const(None),
                                                   self.visit(sl.upper) if sl.upper else _const(None),
                                                   self.visit(sl.step) if sl.step else _const(None)], node)
        return self.visit(sl)
    def _check_store_target(self, target, ln):
        if isinstance(target, ast.Name): return target
        if isinstance(target, (ast.Tuple, ast.List)): target.elts = [self._check_store_target(e, ln) for e in target.elts]; return target
        if isinstance(target, ast.Subscript): target.value, target.slice = self.visit(target.value), self._slice_expr(target.slice, target); return target
        raise apvm_lite.ApvmError(f"Unsupported assignment target: {type(target).__name__}", lineno=ln)
    def visit_Assign(self, node):
        ln, val = getattr(node, "lineno", None), self.visit(node.value)
        for tgt in node.targets: self._check_store_target(tgt, ln)
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Subscript):
            sub = node.targets[0]
            return ast.copy_location(ast.Expr(value=_call_helper("__apvm_setitem__", [sub.value, sub.slice, val, _const(ln)], node)), node)
        if any(_has_subscript_target(t) for t in node.targets):
            stmts = [ast.copy_location(ast.Assign(targets=[ast.Name(id="__apvm_tmp__", ctx=ast.Store())], value=val), node)]
            for tgt in node.targets: stmts.extend(self._emit_assign_target(tgt, _name_load("__apvm_tmp__"), ln, node))
            return stmts
        node.value = val; return node
    def _emit_assign_target(self, tgt, val_expr, ln, origin):
        if isinstance(tgt, ast.Subscript):
            return [ast.copy_location(ast.Expr(value=_call_helper("__apvm_setitem__", [tgt.value, tgt.slice, val_expr, _const(ln)], origin)), origin)]
        if isinstance(tgt, ast.Name): return [ast.copy_location(ast.Assign(targets=[tgt], value=val_expr), origin)]
        if isinstance(tgt, (ast.Tuple, ast.List)):
            tmp_id = f"__apvm_u{ln or 0}__"
            out = [ast.copy_location(ast.Assign(targets=[ast.Name(id=tmp_id, ctx=ast.Store())], value=_call_helper("__apvm_unpack__", [val_expr, _const(len(tgt.elts)), _const(ln)], origin)), origin)]
            for idx, elt in enumerate(tgt.elts):
                out.extend(self._emit_assign_target(elt, ast.Subscript(value=_name_load(tmp_id), slice=_const(idx), ctx=ast.Load()), ln, origin))
            return out
        raise apvm_lite.ApvmError(f"Unsupported assignment target: {type(tgt).__name__}", lineno=ln)
    def visit_AugAssign(self, node):
        ln, op_code = getattr(node, "lineno", None), _AUG_OPS.get(type(node.op))
        if op_code is None: raise apvm_lite.ApvmError(f"Disallowed augmented op: {type(node.op).__name__}", lineno=ln)
        rhs, tgt = self.visit(node.value), self._check_store_target(node.target, ln)
        if isinstance(tgt, ast.Subscript):
            return ast.copy_location(ast.Expr(value=_call_helper("__apvm_aug_setitem__", [tgt.value, tgt.slice, _const(op_code), rhs, _const(ln)], node)), node)
        if isinstance(tgt, ast.Name):
            if isinstance(node.op, ast.Add) and not _is_num_const(rhs):
                return ast.copy_location(ast.Assign(targets=[tgt], value=_call_helper("__apvm_add__", [_name_load(tgt.id), rhs, _const(ln)], node)), node)
            if isinstance(node.op, ast.Mult) and not _is_float_const(rhs):
                return ast.copy_location(ast.Assign(targets=[tgt], value=_call_helper("__apvm_mul__", [_name_load(tgt.id), rhs, _const(ln)], node)), node)
        node.target, node.value = tgt, rhs; return node
    def visit_BinOp(self, node):
        ln, left, right = getattr(node, "lineno", None), self.visit(node.left), self.visit(node.right)
        if isinstance(node.op, ast.Pow): return _call_helper("__apvm_pow__", [left, right, _const(ln)], node)
        if isinstance(node.op, ast.Mult) and not (_is_float_const(left) or _is_float_const(right)):
            return _call_helper("__apvm_mul__", [left, right, _const(ln)], node)
        if isinstance(node.op, ast.Add) and not (_is_num_const(left) or _is_num_const(right)):
            return _call_helper("__apvm_add__", [left, right, _const(ln)], node)
        node.left, node.right = left, right; return node
    def visit_Attribute(self, node):
        ln = getattr(node, "lineno", None)
        if not isinstance(node.ctx, ast.Load): raise apvm_lite.ApvmError("Unsupported assignment target: Attribute", lineno=ln)
        return _call_helper("__apvm_attr__", [self.visit(node.value), _const(node.attr), _const(ln)], node)
    def visit_Call(self, node):
        ln = getattr(node, "lineno", None)
        if (isinstance(node.func, ast.Attribute) and isinstance(node.func.ctx, ast.Load)
                and node.func.attr in ("append", "extend") and len(node.args) == 1 and not node.keywords):
            return _call_helper("__apvm_append__" if node.func.attr == "append" else "__apvm_extend__",
                                [self.visit(node.func.value), self.visit(node.args[0]), _const(ln)], node)
        node.func, node.args = self.visit(node.func), [self.visit(a) for a in node.args]
        for kw in node.keywords:
            kw.value = self.visit(kw.value)
            if kw.arg is None: kw.value = _call_helper("__apvm_kwargs__", [kw.value, _const(ln)], kw)
        return node
    def _check_seq_lit(self, node):
        if len(node.elts) > apvm_lite.MAX_COLLECTION_ITEMS: raise apvm_lite.ApvmError("Collection exceeds limit", lineno=getattr(node, "lineno", None))
        return self.generic_visit(node)
    visit_List = visit_Tuple = visit_Set = _check_seq_lit
    def visit_Dict(self, node):
        ln = getattr(node, "lineno", None)
        if len(node.keys) > apvm_lite.MAX_COLLECTION_ITEMS: raise apvm_lite.ApvmError("Dict exceeds limit", lineno=ln)
        has_unpack, nk, nv = False, [], []
        for k, v in zip(node.keys, node.values):
            if k is None: has_unpack = True; nk.append(None); nv.append(_call_helper("__apvm_dict_unpack__", [self.visit(v), _const(ln)], node))
            else: nk.append(self.visit(k)); nv.append(self.visit(v))
        node.keys, node.values = nk, nv
        return _call_helper("__apvm_dict_check__", [node, _const(ln)], node) if has_unpack else node
    def _visit_comp(self, node):
        ln, multi, cnt_name = getattr(node, "lineno", 1), len(node.generators) >= 2, f"__apvm_cc{self._comp_depth}__"
        self._comp_depth += 1
        try:
            if isinstance(node, ast.DictComp): node.key, node.value = self.visit(node.key), self.visit(node.value)
            else: node.elt = self.visit(node.elt)
            last_idx = len(node.generators) - 1
            for gi, gen in enumerate(node.generators):
                if _has_subscript_target(gen.target): raise apvm_lite.ApvmError("Unsupported comprehension target: Subscript", lineno=ln)
                gen.target = self._check_store_target(gen.target, ln)
                gen.iter = _call_helper("__apvm_iter__", [self.visit(gen.iter), _const(ln)], node)
                ifs, tick_if = [self.visit(c) for c in gen.ifs], _call_helper("__apvm_tick__", [_const(ln), _const(1)], node)
                gen.ifs = ([tick_if, *ifs, _call_helper("__apvm_comp_lim__", [_name_load(cnt_name), _const(ln)], node)]
                           if (multi and gi == last_idx) else [tick_if, *ifs])
        finally: self._comp_depth -= 1
        if not multi: return node
        lam = ast.Lambda(args=ast.arguments(posonlyargs=[], args=[ast.arg(arg=cnt_name)], kwonlyargs=[], kw_defaults=[], defaults=[]), body=node)
        return _call_helper("__apvm_comp_run__", [ast.copy_location(lam, node)], node)
    visit_ListComp = visit_SetComp = visit_DictComp = _visit_comp
    def visit_FormattedValue(self, node):
        ln, node.value = getattr(node, "lineno", None), self.visit(node.value)
        if node.format_spec is not None: node.format_spec = _call_helper("__apvm_fmt_spec__", [self.visit(node.format_spec), _const(ln)], node)
        return node
    def visit_JoinedStr(self, node):
        node.values = [self.visit(v) for v in node.values]
        return _call_helper("__apvm_fstr__", [node, _const(getattr(node, "lineno", None))], node)


def _make_runtime(max_steps, max_seconds, max_depth):
    """Create closure-bound runtime guards for a single bytecode VM execution."""
    state, checks, deadline = [0, 0], [0], time.monotonic() + float(max_seconds)
    max_col, max_str, iter_types = apvm_lite.MAX_COLLECTION_ITEMS, apvm_lite._MAX_STR_LEN, apvm_lite._ITER_TYPES
    ref_cls, mat_cls, math_ns_cls = apvm_lite.Ref, apvm_lite.MatSpec, apvm_lite._SafeMathNS
    ref_attrs, mat_attrs = apvm_lite._REF_ATTRS, apvm_lite._MAT_ATTRS
    str_attrs, list_attrs, dict_attrs = apvm_lite._STR_ATTRS, apvm_lite._LIST_ATTRS, apvm_lite._DICT_ATTRS
    safe_math_map, apvm_err, spow, monotonic = apvm_lite._SAFE_MATH_MAP, apvm_lite.ApvmError, apvm_lite._spow, time.monotonic

    def _tick(ln, weight=1):
        steps = state[0] + weight; state[0] = steps; checks[0] += 1
        if steps > max_steps or ((checks[0] & 255) == 0 and monotonic() > deadline):
            raise apvm_err(f"Execution exceeded VM steps ({max_steps}) or time ({max_seconds}s) limit", lineno=ln)
        return True
    def _enter(ln):
        if state[1] >= max_depth: raise apvm_err(f"Call depth exceeded {max_depth}", lineno=ln)
        state[1] += 1; _tick(ln, 1)
    def _exit():
        if state[1] > 0: state[1] -= 1
    def _iter(it, ln):
        if not isinstance(it, iter_types) or len(it) > max_col: raise apvm_err("Loop iterable invalid/large", lineno=ln)
        return it
    def _pow(a, b, ln):
        try: return spow(a, b)
        except apvm_err as exc:
            if exc.lineno is None and ln is not None: raise apvm_err(str(exc), lineno=ln) from None
            raise
    def _mul(a, b, ln):
        ta, tb = type(a), type(b)
        if (ta is float or ta is int) and (tb is float or tb is int): return a * b
        if any(isinstance(s, (str, list, tuple)) and isinstance(c, int) and c > 0
               and len(s) * c > (max_str if isinstance(s, str) else max_col) for s, c in ((a, b), (b, a))):
            raise apvm_err("Sequence repetition exceeds limit", lineno=ln)
        try: return a * b
        except apvm_err: raise
        except Exception as exc: raise apvm_err(f"Operator Mult failed: {exc}", lineno=ln) from None
    def _add(a, b, ln):
        ta = type(a)
        if ta is float or ta is int: return a + b
        if ta is str and type(b) is str and len(a) + len(b) > max_str: raise apvm_err("Sequence concatenation exceeds limit", lineno=ln)
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) + len(b) > max_col:
            raise apvm_err("Sequence concatenation exceeds limit", lineno=ln)
        try: return a + b
        except apvm_err: raise
        except Exception as exc: raise apvm_err(f"Operator Add failed: {exc}", lineno=ln) from None
    def _attr(obj, attr, ln):
        if attr.startswith("_"): raise apvm_err(f"Private attribute forbidden: {attr!r}", lineno=ln)
        if isinstance(obj, math_ns_cls) or (isinstance(obj, ref_cls) and attr in ref_attrs) or (isinstance(obj, mat_cls) and attr in mat_attrs):
            return getattr(obj, attr)
        if isinstance(obj, str) and attr in str_attrs:
            raw_fn = getattr(obj, attr)
            if attr not in ("join", "replace"): return raw_fn
            def _safe_str(*a):
                res = raw_fn(*a)
                if len(res) > max_str: raise apvm_err("String exceeds limit", lineno=ln)
                return res
            return _safe_str
        if isinstance(obj, list) and attr in list_attrs:
            if attr not in ("append", "extend"): return getattr(obj, attr)
            def _grow(x):
                add = [x] if attr == "append" else list(x)
                if len(obj) + len(add) > max_col: raise apvm_err("List limit", lineno=ln)
                obj.extend(add)
            return _grow
        if isinstance(obj, dict) and attr in dict_attrs:
            if attr != "update": return getattr(obj, attr)
            def _upd(d):
                if not isinstance(d, dict) or len(obj) + len(d) > max_col: raise apvm_err("Dict limit", lineno=ln)
                obj.update(d)
            return _upd
        raise apvm_err(f"Attribute {attr!r} not allowed on {type(obj).__name__}", lineno=ln)
    def _append(obj, item, ln):
        if type(obj) is list:
            if len(obj) >= max_col: raise apvm_err("List limit", lineno=ln)
            obj.append(item); return None
        return _attr(obj, "append", ln)(item)
    def _extend(obj, items, ln):
        if type(obj) is list:
            add = list(items)
            if len(obj) + len(add) > max_col: raise apvm_err("List limit", lineno=ln)
            obj.extend(add); return None
        return _attr(obj, "extend", ln)(items)
    def _setitem(obj, key, val, ln):
        if isinstance(obj, dict) and len(obj) >= max_col and key not in obj: raise apvm_err("Dict limit", lineno=ln)
        if isinstance(obj, list) and isinstance(key, slice):
            add = list(val)
            if len(obj) + len(add) > max_col: raise apvm_err("List limit", lineno=ln)
            obj[key] = add; return
        obj[key] = val
    def _aug_setitem(obj, key, op_code, rhs, ln):
        cur = obj[key]
        nv = _add(cur, rhs, ln) if op_code == "add" else (_mul(cur, rhs, ln) if op_code == "mul" else _SIMPLE_AUG_FN[op_code](cur, rhs))
        _setitem(obj, key, nv, ln)
    def _unpack(val, n_exp, ln):
        seq = list(val)
        if len(seq) != n_exp: raise apvm_err("Unpack length mismatch", lineno=ln)
        return seq
    def _kwargs(d, ln):
        if not isinstance(d, dict) or any(not isinstance(k, str) or k.startswith("_") for k in d): raise apvm_err("Invalid **kwargs", lineno=ln)
        return d
    def _dict_unpack(d, ln):
        if not isinstance(d, dict) or len(d) > max_col: raise apvm_err("Invalid dict unpack", lineno=ln)
        return d
    def _dict_check(d, ln):
        if len(d) > max_col: raise apvm_err("Dict exceeds limit", lineno=ln)
        return d
    def _import_from(name, ln):
        if name not in safe_math_map: raise apvm_err(f"Cannot import {name!r} from math", lineno=ln)
        return safe_math_map[name]
    def _comp_lim(counter, ln):
        counter[0] += 1
        if counter[0] > max_col: raise apvm_err("Comprehension limit", lineno=ln)
        return True
    def _fmt_spec(spec, ln):
        s = str(spec)
        if any(int(m) > max_str for m in _FMT_WIDTH_RE.findall(s)): raise apvm_err("Formatted string exceeds limit", lineno=ln)
        return s
    def _fstr(val, ln):
        if len(val) > max_str: raise apvm_err("Formatted string exceeds limit", lineno=ln)
        return val
    return {
        "__apvm_tick__": _tick, "__apvm_enter__": _enter, "__apvm_exit__": _exit, "__apvm_iter__": _iter,
        "__apvm_pow__": _pow, "__apvm_mul__": _mul, "__apvm_add__": _add, "__apvm_attr__": _attr,
        "__apvm_append__": _append, "__apvm_extend__": _extend, "__apvm_setitem__": _setitem,
        "__apvm_aug_setitem__": _aug_setitem, "__apvm_slice__": slice, "__apvm_unpack__": _unpack,
        "__apvm_kwargs__": _kwargs, "__apvm_dict_unpack__": _dict_unpack, "__apvm_dict_check__": _dict_check,
        "__apvm_math__": apvm_lite._SAFE_MATH_NS, "__apvm_import_from__": _import_from,
        "__apvm_comp_run__": (lambda fn: fn([0])), "__apvm_comp_lim__": _comp_lim,
        "__apvm_fmt_spec__": _fmt_spec, "__apvm_fstr__": _fstr,
    }, state


def _extract_apvm_lineno(exc):
    tb, last_ln = exc.__traceback__, None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<apvm_jit>": last_ln = tb.tb_lineno
        tb = tb.tb_next
    return last_ln


def compile_bytecode_ast(tree, *, validate=True):
    """Validate (optional) and transform an APVM ``ast.Module`` into compiled CPython code."""
    if not isinstance(tree, ast.Module): raise apvm_lite.ApvmError(f"Expected ast.Module, got {type(tree).__name__}")
    if validate: apvm_lite._validate_ast(tree)
    transformed = _ForgeAstRewriter().visit(copy.deepcopy(tree))
    ast.fix_missing_locations(transformed)
    for node in ast.walk(transformed):
        ln = getattr(node, "lineno", None)
        if ln is not None:
            if getattr(node, "end_lineno", None) is None or node.end_lineno < ln: node.end_lineno = ln
            col = getattr(node, "col_offset", 0)
            if getattr(node, "end_col_offset", None) is None or (node.end_lineno == ln and node.end_col_offset < col): node.end_col_offset = col
    try: return compile(transformed, "<apvm_jit>", "exec")
    except SyntaxError as exc: raise apvm_lite.ApvmError(f"Syntax error: {exc.msg}", lineno=exc.lineno) from None


def run_bytecode_vm(
    tree, env, *, max_steps=apvm_lite.MAX_VM_STEPS, max_seconds=apvm_lite.MAX_COMPILE_SECONDS,
    max_depth=apvm_lite.MAX_CALL_DEPTH, validate=True, environ=None,
):
    """Execute a validated APVM ``ast.Module`` via FORGE-JIT bytecode (or AST fallback if flag OFF)."""
    t0 = time.perf_counter()
    if validate: apvm_lite._validate_ast(tree)
    if not perf_flags.mars_forge_jit(environ):
        vm = apvm_lite._Vm(env); vm.deadline = time.monotonic() + float(max_seconds); vm.run_stmts(tree.body)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        perf_flags.record_trace("forge_jit_run", dt_ms, extra={"mode": "ast_fallback", "vm_steps": vm.steps}, environ=environ)
        return {"vm_steps": vm.steps, "mode": "ast_fallback", "elapsed_ms": round(dt_ms, 3)}
    code = compile_bytecode_ast(tree, validate=False)
    helpers, state = _make_runtime(int(max_steps), float(max_seconds), int(max_depth))
    ns = {"__builtins__": {}, **env, **helpers}
    try: exec(code, ns, ns)
    except apvm_lite.ApvmError as exc:
        if exc.lineno is None:
            ln = _extract_apvm_lineno(exc)
            if ln is not None: raise apvm_lite.ApvmError(str(exc), lineno=ln) from None
        raise
    except RecursionError: raise apvm_lite.ApvmError(f"Call depth exceeded {max_depth}") from None
    except NameError as exc: raise apvm_lite.ApvmError(f"Undefined name: {exc}", lineno=_extract_apvm_lineno(exc)) from None
    except Exception as exc: raise apvm_lite.ApvmError(str(exc), lineno=_extract_apvm_lineno(exc)) from None
    for k, v in ns.items():
        if not k.startswith("__"): env[k] = v
    dt_ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("forge_jit_run", dt_ms, extra={"mode": "bytecode", "vm_steps": state[0]}, environ=environ)
    return {"vm_steps": state[0], "mode": "bytecode", "elapsed_ms": round(dt_ms, 3)}


def _sample_indices(n, count):
    if n <= 0: return ()
    if n <= count: return tuple(range(n))
    step, seen, out = (n - 1) / float(count - 1), set(), []
    for k in range(count):
        idx = int(k * step)
        if idx not in seen: seen.add(idx); out.append(idx)
    if (n - 1) not in seen: out.append(n - 1)
    return tuple(out)


def fast_mesh_geom_hash(op, *, threshold=_HASH_THRESHOLD_VERTS, environ=None):
    """O(1) deterministic sampled/bbox digest for large ``mesh_from_data`` ops (>512 verts)."""
    if not isinstance(op, dict): return None
    k, p = op.get("kind"), op.get("parameters")
    if k != "mesh_from_data" or not isinstance(p, dict) or p.get("parent") is not None or p.get("collection") is not None: return None
    verts = p.get("verts")
    if not isinstance(verts, (list, tuple)) or not verts: return None
    is_flat = isinstance(verts[0], (int, float))
    nv = (len(verts) // 3) if is_flat else len(verts)
    if nv <= int(threshold) or not perf_flags.mars_forge_jit(environ):
        canon = {x: v for x, v in p.items() if x not in _MESH_SKIP_KEYS}
        return hashlib.sha256(json.dumps([k, canon], sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]
    h, pack3, packi = hashlib.sha256(), struct.Struct("<ddd").pack, struct.Struct("<q").pack
    h.update(b"forge_mesh_v1:"); h.update(packi(nv))
    lo_x = lo_y = lo_z = math.inf; hi_x = hi_y = hi_z = -math.inf; sx = sy = sz = 0.0
    for idx in _sample_indices(nv, _HASH_SAMPLE_COUNT):
        x, y, z = (float(verts[idx * 3]), float(verts[idx * 3 + 1]), float(verts[idx * 3 + 2])) if is_flat else (float(verts[idx][0]), float(verts[idx][1]), float(verts[idx][2]))
        lo_x, lo_y, lo_z = min(lo_x, x), min(lo_y, y), min(lo_z, z)
        hi_x, hi_y, hi_z = max(hi_x, x), max(hi_y, y), max(hi_z, z)
        sx += x; sy += y; sz += z; h.update(pack3(round(x, 6), round(y, 6), round(z, 6)))
    h.update(struct.pack("<9d", round(lo_x, 6), round(lo_y, 6), round(lo_z, 6), round(hi_x, 6), round(hi_y, 6), round(hi_z, 6), round(sx, 5), round(sy, 5), round(sz, 5)))
    for key, lim in (("faces", _HASH_SAMPLE_COUNT), ("faces_quads", _HASH_SAMPLE_COUNT),
                     ("faces_tris", _HASH_SAMPLE_COUNT), ("edges", _HASH_EDGE_SAMPLE_COUNT)):
        arr = p.get(key)
        if isinstance(arr, (list, tuple)):
            h.update(key.encode("ascii")); h.update(packi(len(arr)))
            for idx in _sample_indices(len(arr), lim):
                item = arr[idx]
                if isinstance(item, (list, tuple)):
                    h.update(packi(len(item)))
                    for iv in item: h.update(packi(int(iv)))
                else: h.update(packi(int(item)))
    meta = {x: v for x, v in p.items() if x not in _MESH_SKIP_KEYS and x not in _MESH_ARRAY_KEYS}
    if meta: h.update(json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return h.hexdigest()[:24]
