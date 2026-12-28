# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-01 CHRONOS: Incremental streaming APVM parser, early-reject gate, & parallel DAG executor (NO_NUMPY_OK).

Cross-platform pure stdlib (zero ``bpy``). Detects completed top-level APVM statements mid-stream,
runs incremental syntax/security validation with immediate early-reject, and executes independent
DAG branches concurrently on a ThreadPoolExecutor while preserving exact deterministic op order.
"""

import ast, concurrent.futures, copy, dataclasses, os, time
from . import apvm_bytecode, apvm_lite, apvm_mesh_kernels, perf_flags

_COMPOUND_HEADS = ("def ", "for ", "if ", "elif ", "else:", "else ")
_DISALLOWED_HEADS = ("while ", "while(", "class ", "try:", "try ", "with ", "async ", "match ")
_CONTINUATION_HEADS = ("elif ", "else:", "else ")
_MUTATING_METHODS = frozenset("append extend reverse update at rot scale bevel subsurf shade mat parent join patch".split())
_SERIAL_BARRIER_CALLS = frozenset("deliver cycles sky set_scene measure assert_check weather shader_patch op repeat".split())
_IMPLICIT_HERO_CALLS = frozenset(("anime_eyes", "anime_garment", "anime_hair"))
_BUILDER_METHOD_NAMES = frozenset(
    "box cyl cone sphere ico torus plane grid mesh profile surface terrain mat checker_mat shader_patch "
    "tree anime_hero anime_eyes anime_garment anime_hair weather generate repeat op camera light sky "
    "cycles set_scene measure assert_check shot deliver".split()
)
_OPEN_TO_CLOSE, _CLOSE_BRACKETS = {"(": ")", "[": "]", "{": "}"}, frozenset(")]}")


@dataclasses.dataclass
class StreamEvent:
    kind: str; index: int = None; lineno: int = 1; end_lineno: int = 1
    source: str = ""; error: str = None; ast_node: object = None; elapsed_ms: float = 0.0
    def to_dict(self):
        return {"kind": self.kind, "index": self.index, "lineno": self.lineno,
                "end_lineno": self.end_lineno, "error": self.error, "elapsed_ms": round(self.elapsed_ms, 3)}


def _scan_line_lex(line, quote, bracket_stack):
    """Advance quote & bracket state across one line; return (quote, stack, line_cont, mismatch_err, last_ch)."""
    i, n, in_comment, last_ch = 0, len(line), False, ""
    while i < n:
        ch = line[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n: i += 2; continue
            if len(quote) == 3 and line[i:i + 3] == quote: quote = None; last_ch = ch; i += 3; continue
            if len(quote) == 1 and ch == quote: quote = None; last_ch = ch
            i += 1; continue
        if ch == "#": in_comment = True; break
        if ch in ("'", '"'):
            if line[i:i + 3] == ch * 3: quote = ch * 3; i += 3
            else: quote = ch; i += 1
            continue
        if not ch.isspace(): last_ch = ch
        if ch in _OPEN_TO_CLOSE: bracket_stack.append(_OPEN_TO_CLOSE[ch])
        elif ch in _CLOSE_BRACKETS:
            if not bracket_stack or bracket_stack[-1] != ch:
                return quote, bracket_stack, False, f"Unmatched closing bracket {ch!r}", last_ch
            bracket_stack.pop()
        i += 1
    if quote is not None and len(quote) == 1: return quote, bracket_stack, False, "Unterminated string literal", last_ch
    cont = (quote is None) and (not in_comment) and line.rstrip("\r\n").endswith("\\")
    return quote, bracket_stack, cont, None, last_ch

def _line_indent(line): return len(line) - len(line.lstrip(" \t"))
def _is_blank_or_comment(line): s = line.strip(); return (not s) or s.startswith("#")


class ChronosStreamSession:
    """Incremental APVM stream parser with immediate per-statement security/syntax early-reject."""
    def __init__(self, *, environ=None, max_chars=apvm_lite.MAX_SCRIPT_CHARS):
        self._environ, self._enabled, self._max_chars = environ, perf_flags.mars_chronos(environ), int(max_chars)
        self._chunks, self._total_chars, self._partial, self._line_no = [], 0, "", 0
        self._quote, self._brackets, self._in_cont = None, [], False
        self._stmt_lines, self._stmt_start_ln, self._in_compound, self._compound_head = [], None, False, ""
        self.statements, self.errors, self.aborted, self._ast_nodes, self._finished = [], [], False, 0, False

    @property
    def full_source(self): return "".join(self._chunks)
    @property
    def module(self): return ast.Module(body=list(self.statements), type_ignores=[])

    def _reject(self, msg, lineno, end_lineno=None, source=""):
        self.aborted = True; self.errors.append(msg)
        perf_flags.record_trace("chronos_early_reject", 0.0, extra={"lineno": lineno, "error": msg[:120]}, environ=self._environ)
        return StreamEvent(kind="early_reject", index=len(self.statements), lineno=lineno, end_lineno=end_lineno or lineno, source=source, error=msg)

    def _validate_block(self, src, start_ln, end_ln):
        t0 = time.perf_counter()
        try: tree = ast.parse(src, filename="<chronos>", mode="exec")
        except SyntaxError as exc:
            ln = start_ln + (exc.lineno or 1) - 1
            return self._reject(f"Line {ln}: Syntax error: {exc.msg}", ln, end_ln, src)
        ast.increment_lineno(tree, start_ln - 1)
        try: apvm_lite._validate_ast(tree)
        except apvm_lite.ApvmError as exc: return self._reject(str(exc), exc.lineno or start_ln, end_ln, src)
        self._ast_nodes += sum(1 for _ in ast.walk(tree))
        if self._ast_nodes > apvm_lite.MAX_AST_NODES:
            return self._reject(f"Line {start_ln}: Script exceeds {apvm_lite.MAX_AST_NODES} AST nodes", start_ln, end_ln, src)
        dt_ms, events = (time.perf_counter() - t0) * 1000.0, []
        for stmt in tree.body:
            idx = len(self.statements); self.statements.append(stmt)
            events.append(StreamEvent(kind="statement_valid", index=idx, lineno=getattr(stmt, "lineno", start_ln),
                                      end_lineno=getattr(stmt, "end_lineno", end_ln), source=src, ast_node=stmt, elapsed_ms=dt_ms))
        return events

    def _flush_current_stmt(self):
        if not self._stmt_lines: return []
        src, start_ln = "".join(self._stmt_lines), self._stmt_start_ln or 1
        end_ln = start_ln + len(self._stmt_lines) - 1
        self._stmt_lines, self._stmt_start_ln, self._in_compound, self._compound_head = [], None, False, ""
        if not src.strip(): return []
        res = self._validate_block(src, start_ln, end_ln)
        return [res] if isinstance(res, StreamEvent) else res

    def _probe_compound_header(self, src, start_ln):
        try: tree = ast.parse(src.rstrip("\r\n") + "\n    pass\n", filename="<chronos>", mode="exec")
        except SyntaxError as exc:
            ln = start_ln + (exc.lineno or 1) - 1
            return self._reject(f"Line {ln}: Syntax error: {exc.msg}", ln, start_ln, src)
        ast.increment_lineno(tree, start_ln - 1)
        try: apvm_lite._validate_ast(tree)
        except apvm_lite.ApvmError as exc: return self._reject(str(exc), exc.lineno or start_ln, start_ln, src)
        return None

    def _process_line(self, line):
        events, self._line_no = [], self._line_no + 1; ln = self._line_no
        in_multiline = (self._quote is not None) or bool(self._brackets) or self._in_cont
        if not in_multiline and self._in_compound and not _is_blank_or_comment(line):
            ind, lstr = _line_indent(line), line.lstrip(" \t")
            is_cont_clause = ind == 0 and any(lstr.startswith(h) for h in _CONTINUATION_HEADS) and self._compound_head in ("if", "for")
            if ind == 0 and not is_cont_clause:
                events.extend(self._flush_current_stmt())
                if self.aborted: return events
        if not self._stmt_lines and _is_blank_or_comment(line): return events
        if not self._stmt_lines: self._stmt_start_ln = ln
        self._stmt_lines.append(line)
        self._quote, self._brackets, self._in_cont, mismatch, last_ch = _scan_line_lex(line, self._quote, self._brackets)
        if mismatch is not None:
            return [*events, self._reject(f"Line {ln}: Syntax error: {mismatch}", ln, ln, "".join(self._stmt_lines))]
        if self._quote is not None or self._brackets or self._in_cont: return events
        first_line = self._stmt_lines[0].lstrip(" \t")
        if not self._in_compound:
            if any(first_line.startswith(h) for h in _DISALLOWED_HEADS):
                rej = self._probe_compound_header("".join(self._stmt_lines), self._stmt_start_ln)
                if rej is not None: return [*events, rej]
            if any(first_line.startswith(h) for h in _COMPOUND_HEADS) and last_ch == ":":
                self._in_compound, self._compound_head = True, first_line.split()[0].rstrip(":")
                rej = self._probe_compound_header("".join(self._stmt_lines), self._stmt_start_ln)
                if rej is not None: events.append(rej)
                return events
            events.extend(self._flush_current_stmt())
        return events

    def feed(self, chunk):
        """Consume the next text chunk and return completed-statement or early-reject events."""
        if self.aborted or self._finished or not chunk: return []
        if not isinstance(chunk, str): return [self._reject("Chunk must be a string", max(1, self._line_no))]
        if any(ord(c) < 32 and c not in "\n\r\t" for c in chunk):
            return [self._reject("Script contains non-printable control character", max(1, self._line_no))]
        self._total_chars += len(chunk)
        if self._total_chars > self._max_chars:
            return [self._reject(f"Script exceeds {self._max_chars} characters", max(1, self._line_no))]
        self._chunks.append(chunk)
        if not self._enabled: return []
        lines = (self._partial + chunk).splitlines(keepends=True)
        self._partial = lines.pop() if (lines and not lines[-1].endswith(("\n", "\r"))) else ""
        events = []
        for line in lines:
            events.extend(self._process_line(line))
            if self.aborted: break
        return events

    def finish(self):
        """Flush trailing buffered text and emit final validation & completion events."""
        if self._finished: return []
        self._finished = True
        if self.aborted: return []
        if not self._enabled:
            src = self.full_source
            if not src.strip(): return [self._reject("Script must be a non-empty printable string", 1)]
            res = self._validate_block(src, 1, src.count("\n") + 1)
            if isinstance(res, StreamEvent): return [res]
            return [*res, StreamEvent(kind="complete", index=len(self.statements), lineno=1, end_lineno=src.count("\n") + 1)]
        events = []
        if self._partial:
            rem, self._partial = self._partial, ""
            events.extend(self._process_line(rem))
            if self.aborted: return events
        if self._quote is not None or self._brackets:
            ln = self._stmt_start_ln or max(1, self._line_no)
            return [*events, self._reject(f"Line {ln}: Syntax error: unclosed string or bracket at EOF", ln, self._line_no, "".join(self._stmt_lines))]
        events.extend(self._flush_current_stmt())
        if self.aborted: return events
        events.append(StreamEvent(kind="complete", index=len(self.statements), lineno=1, end_lineno=max(1, self._line_no)))
        return events


def _collect_target_names(node, out):
    if isinstance(node, ast.Name): out.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts: _collect_target_names(elt, out)

def _root_name(expr):
    cur = expr
    while isinstance(cur, (ast.Attribute, ast.Subscript)): cur = cur.value
    return cur.id if isinstance(cur, ast.Name) else None

def _analyze_stmt_io(stmt):
    """Return (reads, writes, mutates, is_serial) for one top-level AST statement."""
    reads, writes, mutates, is_serial = set(), set(), set(), False
    def _walk_expr(node, locals_set):
        nonlocal is_serial
        if node is None: return
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id not in locals_set: reads.add(node.id)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
            inner = set(locals_set)
            for gen in node.generators:
                _walk_expr(gen.iter, inner); _collect_target_names(gen.target, inner)
                for cond in gen.ifs: _walk_expr(cond, inner)
            if isinstance(node, ast.DictComp): _walk_expr(node.key, inner); _walk_expr(node.value, inner)
            else: _walk_expr(node.elt, inner)
            return
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                fn = node.func.id
                if fn in _SERIAL_BARRIER_CALLS or (fn in _IMPLICIT_HERO_CALLS and not node.args and not any(k.arg == "target" for k in node.keywords)):
                    is_serial = True
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _MUTATING_METHODS:
                rn = _root_name(node.func.value)
                if rn and rn not in locals_set: mutates.add(rn)
        for ch in ast.iter_child_nodes(node): _walk_expr(ch, locals_set)
    def _walk_stmts(stmts, locals_set, top):
        for st in stmts:
            if isinstance(st, ast.FunctionDef):
                (writes if top else locals_set).add(st.name)
                for d in st.args.defaults: _walk_expr(d, locals_set)
                fn_loc = set(locals_set) | {a.arg for a in st.args.args} | {s.id for s in ast.walk(st) if isinstance(s, ast.Name) and isinstance(s.ctx, ast.Store)}
                _walk_stmts(st.body, fn_loc, False)
            elif isinstance(st, (ast.Import, ast.ImportFrom)):
                for al in st.names: (writes if top else locals_set).add(al.asname or al.name)
            elif isinstance(st, ast.Assign):
                _walk_expr(st.value, locals_set)
                for tgt in st.targets:
                    if isinstance(tgt, ast.Subscript):
                        rn = _root_name(tgt.value)
                        if rn and rn not in locals_set: mutates.add(rn)
                        _walk_expr(tgt.slice, locals_set)
                    else: tn = set(); _collect_target_names(tgt, tn); (writes if top else locals_set).update(tn)
            elif isinstance(st, ast.AugAssign):
                _walk_expr(st.value, locals_set); rn = _root_name(st.target)
                if rn and rn not in locals_set:
                    reads.add(rn); (writes if isinstance(st.target, ast.Name) and top else mutates).add(rn)
            elif isinstance(st, ast.For):
                _walk_expr(st.iter, locals_set); tn = set(); _collect_target_names(st.target, tn)
                (writes if top else locals_set).update(tn); _walk_stmts(st.body, locals_set, top); _walk_stmts(st.orelse, locals_set, top)
            elif isinstance(st, ast.If):
                _walk_expr(st.test, locals_set); _walk_stmts(st.body, locals_set, top); _walk_stmts(st.orelse, locals_set, top)
            elif isinstance(st, (ast.Expr, ast.Return)): _walk_expr(st.value, locals_set)
    _walk_stmts([stmt], set(), True)
    return reads, writes, mutates, is_serial


def analyze_statement_dag(script_or_tree):
    """Build a top-level statement dependency DAG with parallel execution waves."""
    if isinstance(script_or_tree, str):
        try: tree = ast.parse(script_or_tree, filename="<chronos>", mode="exec")
        except SyntaxError as exc: raise apvm_lite.ApvmError(f"Syntax error: {exc.msg}", lineno=exc.lineno) from None
        apvm_lite._validate_ast(tree); stmts = tree.body
    elif isinstance(script_or_tree, ast.Module): stmts = script_or_tree.body
    else: stmts = list(script_or_tree)

    n, io_info = len(stmts), [_analyze_stmt_io(st) for st in stmts]
    deps, last_barrier = [set() for _ in range(n)], -1
    for i in range(n):
        r_i, w_i, m_i, ser_i = io_info[i]
        if last_barrier >= 0: deps[i].add(last_barrier)
        if ser_i or m_i: deps[i].update(range(i)); last_barrier = i; continue
        for j in range(i):
            r_j, w_j, m_j, _ = io_info[j]
            if ((r_i | m_i) & (w_j | m_j)) or (w_i & w_j) or (w_i & (r_j | m_j)): deps[i].add(j)

    layer_of = [0] * n
    for i in range(n): layer_of[i] = (max(layer_of[d] for d in deps[i]) + 1) if deps[i] else 0
    layers_map = {}
    for i, lay in enumerate(layer_of): layers_map.setdefault(lay, []).append(i)
    layers = [layers_map[k] for k in sorted(layers_map)]
    nodes = [{
        "id": i, "lineno": getattr(st, "lineno", 1), "kind": type(st).__name__,
        "reads": sorted(io_info[i][0]), "writes": sorted(io_info[i][1]), "mutates": sorted(io_info[i][2]),
        "deps": sorted(deps[i]), "parallel_safe": (not io_info[i][3]) and (not io_info[i][2]), "layer": layer_of[i],
    } for i, st in enumerate(stmts)]
    parallel_groups = [g for g in ([idx for idx in lay if nodes[idx]["parallel_safe"]] for lay in layers) if len(g) > 1]
    return {"nodes": nodes, "layers": layers, "parallel_groups": parallel_groups,
            "max_parallelism": max((len(g) for g in parallel_groups), default=1), "edge_count": sum(len(d) for d in deps)}


def _rewrite_refs(obj, alias_map, name_map):
    if isinstance(obj, str): return ("$" + alias_map[obj[1:]]) if (obj.startswith("$") and obj[1:] in alias_map) else obj
    if isinstance(obj, list): return [_rewrite_refs(x, alias_map, name_map) for x in obj]
    if isinstance(obj, dict):
        return {k: (alias_map[v] if k == "alias" and isinstance(v, str) and v in alias_map
                    else (name_map[v] if k == "name" and isinstance(v, str) and v in name_map
                          else _rewrite_refs(v, alias_map, name_map))) for k, v in obj.items()}
    return obj


def _commit_branch(master, branch, env, written_names, branch_env):
    alias_map, name_map = {}, {}
    for al in list(branch._used):
        if al in master._used: alias_map[al] = master._alloc_alias(al)
        else: master._used.add(al)
    for nm in list(branch._used_names):
        if nm in master._used_names: name_map[nm] = master._alloc_name(nm, nm)
        else: master._used_names.add(nm)
    for op in branch.ops:
        rm = _rewrite_refs(op, alias_map, name_map) if (alias_map or name_map) else op
        master.emit(rm["kind"], rm["target"], rm["parameters"])
    for mname, bms in branch._mats.items():
        tms = master._mats.get(mname)
        if tms is None:
            tms = apvm_lite.MatSpec(master, bms.name, bms.inputs, patch_steps=bms._patch_steps); master._mats[mname] = tms
        for r in bms._pending:
            tms.bind(("$" + alias_map[r[1:]]) if (r.startswith("$") and r[1:] in alias_map) else r)
    def _rebind(v):
        if isinstance(v, apvm_lite.Ref):
            v._b = master
            if v.alias in alias_map: v.alias = alias_map[v.alias]; v.ref = "$" + v.alias
            if v.name in name_map: v.name = name_map[v.name]
            return v
        if isinstance(v, apvm_lite.MatSpec): return master._mats.get(v.name, v)
        if isinstance(v, list): return [_rebind(x) for x in v]
        if isinstance(v, tuple): return tuple(_rebind(x) for x in v)
        if isinstance(v, dict): return {k: _rebind(x) for k, x in v.items()}
        return v
    for wn in written_names:
        if wn in branch_env: env[wn] = _rebind(branch_env[wn])


def _run_stmt_branch(stmt, base_env, scene_target, use_bytecode, environ):
    branch, b_env = apvm_lite._Builder(scene_target=scene_target), {}
    for k, v in base_env.items():
        if k in _BUILDER_METHOD_NAMES: b_env[k] = getattr(branch, k)
        elif isinstance(v, apvm_lite.MatSpec):
            clone = apvm_lite.MatSpec(branch, v.name, v.inputs, patch_steps=v._patch_steps)
            branch._mats[v.name] = clone; b_env[k] = clone
        else: b_env[k] = v
    mod = ast.Module(body=[copy.deepcopy(stmt)], type_ignores=[])
    if use_bytecode: steps = apvm_bytecode.run_bytecode_vm(mod, b_env, validate=False, environ=environ)["vm_steps"]
    else: vm = apvm_lite._Vm(b_env); vm.run_stmts(mod.body); steps = vm.steps
    return branch, b_env, steps


def execute_parallel_dag(script_or_tree, *, extra_env=None, max_workers=None, use_bytecode=True, environ=None, scene_handle=None):
    """Execute independent DAG waves concurrently while preserving exact deterministic op order."""
    t0 = time.perf_counter()
    if isinstance(script_or_tree, str):
        try: tree = ast.parse(script_or_tree, filename="<chronos>", mode="exec")
        except SyntaxError as exc: raise apvm_lite.ApvmError(f"Syntax error: {exc.msg}", lineno=exc.lineno) from None
        apvm_lite._validate_ast(tree)
    elif isinstance(script_or_tree, ast.Module): apvm_lite._validate_ast(script_or_tree); tree = script_or_tree
    else: raise apvm_lite.ApvmError("Expected script string or ast.Module")

    dag, master = analyze_statement_dag(tree), apvm_lite._Builder(scene_target=scene_handle)
    env = apvm_lite._build_env(master)
    if perf_flags.mars_forge_jit(environ): env.update(apvm_mesh_kernels.KERNEL_REGISTRY)
    if isinstance(extra_env, dict): env.update(extra_env)

    workers = max(1, min(int(max_workers or min(4, os.cpu_count() or 2)), 8))
    allow_par = perf_flags.mars_chronos(environ) and workers > 1 and bool(dag["parallel_groups"])
    total_steps, parallel_waves, mode = 0, 0, ("parallel_dag" if allow_par else "sequential")
    if not allow_par:
        if use_bytecode: total_steps = apvm_bytecode.run_bytecode_vm(tree, env, validate=False, environ=environ)["vm_steps"]
        else: vm = apvm_lite._Vm(env); vm.run_stmts(tree.body); total_steps = vm.steps
    else:
        stmts, nodes, pending, next_commit = tree.body, dag["nodes"], {}, 0
        def _flush_ready():
            nonlocal next_commit
            while next_commit in pending:
                branch, b_env, writes = pending.pop(next_commit)
                _commit_branch(master, branch, env, writes, b_env); next_commit += 1
        def _stage(idx, branch, b_env, steps):
            nonlocal total_steps
            total_steps += steps; pending[idx] = (branch, b_env, nodes[idx]["writes"])
            for wn in nodes[idx]["writes"]:
                if wn in b_env and not isinstance(b_env[wn], apvm_lite.Ref): env[wn] = b_env[wn]
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for layer in dag["layers"]:
                mut_counts = {}
                for idx in layer:
                    for r in nodes[idx]["reads"]:
                        if isinstance(env.get(r), (list, dict, set)): mut_counts[r] = mut_counts.get(r, 0) + 1
                can_par = len(layer) > 1 and all(
                    nodes[idx]["parallel_safe"] and not any(isinstance(env.get(r), apvm_lite.Ref) or mut_counts.get(r, 0) > 1 for r in nodes[idx]["reads"])
                    for idx in layer
                )
                if not can_par:
                    _flush_ready()
                    if len(layer) == 1 and layer[0] == next_commit:
                        sub = ast.Module(body=[stmts[layer[0]]], type_ignores=[])
                        if use_bytecode: total_steps += apvm_bytecode.run_bytecode_vm(sub, env, validate=False, environ=environ)["vm_steps"]
                        else: vm = apvm_lite._Vm(env); vm.run_stmts(sub.body); total_steps += vm.steps
                        next_commit += 1
                    else:
                        snap_env = dict(env)
                        for idx in layer: _stage(idx, *_run_stmt_branch(stmts[idx], snap_env, scene_handle, use_bytecode, environ))
                        _flush_ready()
                    continue
                parallel_waves += 1; snap_env = dict(env)
                futs = [(idx, pool.submit(_run_stmt_branch, stmts[idx], snap_env, scene_handle, use_bytecode, environ)) for idx in layer]
                for idx, fut in futs: _stage(idx, *fut.result())
                _flush_ready()
        _flush_ready()

    master._flush_mats_for(None)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("chronos_dag_exec", dt_ms, extra={"mode": mode, "ops": len(master.ops), "parallel_waves": parallel_waves, "vm_steps": total_steps}, environ=environ)
    return {"ops": master.ops, "post": master.post, "env": env, "dag": dag,
            "parallel_waves": parallel_waves, "vm_steps": total_steps, "mode": mode, "elapsed_ms": round(dt_ms, 3)}
