# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-01 CHRONOS Live: Token-level JSON tool-arg tap, speculative pre-exec, & mid-stream abort (NO_NUMPY_OK).

Cross-platform pure stdlib + Angelo APVM modules (zero ``bpy``, zero NumPy). Monitors raw LLM
streaming tool-call JSON argument deltas char-by-char, extracts ``"script"`` across arbitrary
1-byte chunk & escape boundaries, triggers immediate mid-stream early-abort with ``cancel_fn()``
and surgical repair hints, and speculatively executes pure independent statements on a background
``ThreadPoolExecutor`` while tokens arrive — preserving bit-identical output parity with
single-shot ``apvm_lite.compile_script_to_program``.
"""

import ast, concurrent.futures, copy, os, time
from . import apvm_bytecode, apvm_lite, apvm_optimizer, apvm_stream, perf_flags

_SIMPLE_ESC = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_HEX = frozenset("0123456789abcdefABCDEF")
_ORDER_SENSITIVE_CALLS = frozenset(
    "mat checker_mat fit_mat shader_patch weather deliver measure assert_check cycles sky "
    "set_scene repeat op anime_hero anime_eyes anime_hair anime_garment".split()
)
_ORDER_SENSITIVE_METHODS = frozenset("duplicate join patch mat".split())
_MAT_CREATORS = frozenset(("mat", "checker_mat", "fit_mat"))
_SAFE_TYPES = (int, float, str, bool, type(None), tuple, apvm_lite.MatSpec)


def _is_safe_snapshot_val(val):
    if isinstance(val, _SAFE_TYPES):
        if isinstance(val, tuple): return all(_is_safe_snapshot_val(x) for x in val)
        return (not val._emitted) if isinstance(val, apvm_lite.MatSpec) else True
    return type(val).__name__ == "SolidNode"


def _suggest_surgical_fix(error_msg, source=""):
    low = f"{error_msg or ''} {source or ''}".lower()
    if "import" in low:
        return "Remove disallowed import; only 'import math' and 'from math import ...' are allowed in APVM-Lite."
    if "while" in low:
        return "Replace 'while' loop with a bounded 'for i in range(N):' loop."
    if any(k in low for k in ("private attribute", "forbidden identifier", "forbidden function")):
        return "Remove private/dunder attribute or forbidden builtin access; use public APVM builders only."
    if "control character" in low:
        return "Strip non-printable control characters (keep only printable text, \\n, \\r, \\t)."
    if any(k in low for k in ("unmatched closing bracket", "unterminated string", "unclosed")):
        return "Balance brackets/quotes on this statement before continuing generation."
    if "syntax error" in low:
        return "Fix Python syntax on this line and resume clean APVM-Lite generation."
    return "Fix the APVM validation error on this line and regenerate."


class JsonToolArgScriptTap:
    """Incremental stateful JSON string unescaper for streaming LLM ``tool_call.arguments`` deltas."""

    def __init__(self, target_key="script", *, on_delta=None):
        self.target_key, self._on_delta = str(target_key), on_delta
        self._stack, self._in_str, self._str_role, self._esc = [], False, None, False
        self._u_buf, self._high_surr, self._key_chars = None, None, []
        self._pending_match, self._in_prim, self._out = False, False, []
        self.chars_consumed = self.script_chars = 0
        self.started = self.completed = False
        self.error = None

    @property
    def script(self): return "".join(self._out)

    def _emit_ch(self, ch, buf):
        if self._str_role == "target": buf.append(ch)
        elif self._str_role == "key": self._key_chars.append(ch)

    def _flush_surr(self, buf):
        if self._high_surr is not None:
            self._emit_ch(chr(self._high_surr), buf); self._high_surr = None

    def _finish_u(self, hex4, buf):
        code = int(hex4, 16)
        if self._high_surr is not None:
            if 0xDC00 <= code <= 0xDFFF:
                cp = 0x10000 + ((self._high_surr - 0xD800) << 10) + (code - 0xDC00)
                self._high_surr = None; self._emit_ch(chr(cp), buf); return
            self._flush_surr(buf)
        if 0xD800 <= code <= 0xDBFF: self._high_surr = code
        else: self._emit_ch(chr(code), buf)

    def feed(self, json_delta):
        """Consume one raw JSON delta chunk and return newly decoded ``target_key`` script text."""
        if not json_delta: return ""
        if not isinstance(json_delta, str): raise TypeError("json_delta must be a string")
        self.chars_consumed += len(json_delta)
        buf = []
        for ch in json_delta:
            if self._in_str:
                if self._u_buf is not None:
                    if ch in _HEX:
                        self._u_buf += ch
                        if len(self._u_buf) == 4:
                            h4, self._u_buf = self._u_buf, None; self._finish_u(h4, buf)
                        continue
                    self._flush_surr(buf); self.error, self._u_buf = f"Invalid \\u escape char {ch!r}", None
                if self._esc:
                    self._esc = False
                    if ch == "u": self._u_buf = ""
                    else: self._flush_surr(buf); self._emit_ch(_SIMPLE_ESC.get(ch, ch), buf)
                    continue
                if ch == "\\": self._esc = True; continue
                if ch == '"':
                    self._flush_surr(buf)
                    if self._str_role == "key":
                        self._pending_match = "".join(self._key_chars) == self.target_key
                        self._key_chars.clear()
                        if self._stack: self._stack[-1][1] = "colon"
                    else:
                        if self._str_role == "target": self.completed = True
                        if self._stack: self._stack[-1][1] = "comma_or_end"
                    self._in_str, self._str_role = False, None; continue
                self._flush_surr(buf); self._emit_ch(ch, buf); continue

            if self._in_prim:
                if ch in " \t\r\n,}]": self._in_prim = False
                else: continue
            if ch in " \t\r\n": continue
            if ch in ("{", "["):
                if self._stack and self._stack[-1][0] == "{" and self._stack[-1][1] == "value": self._pending_match = False
                self._stack.append([ch, "key_or_end" if ch == "{" else "val_or_end"])
            elif ch in ("}", "]"):
                if self._stack: self._stack.pop()
                if self._stack: self._stack[-1][1] = "comma_or_end"
            elif ch == ":":
                if self._stack and self._stack[-1][0] == "{": self._stack[-1][1] = "value"
            elif ch == ",":
                if self._stack: self._stack[-1][1] = "key_or_end" if self._stack[-1][0] == "{" else "val_or_end"
                if len(self._stack) == 1: self._pending_match = False
            elif ch == '"':
                self._in_str = True
                if len(self._stack) == 1 and self._stack[0][0] == "{":
                    st = self._stack[0][1]
                    if st == "key_or_end": self._str_role = "key"; self._key_chars.clear()
                    elif st == "value" and self._pending_match and not self.completed:
                        self._str_role, self.started, self._pending_match = "target", True, False
                    else: self._str_role = "skip"
                else: self._str_role = "skip"
            else:
                self._in_prim = True
                if self._stack: self._stack[-1][1] = "comma_or_end"
                if len(self._stack) == 1: self._pending_match = False

        if not buf: return ""
        text = "".join(buf)
        self._out.append(text); self.script_chars += len(text)
        if callable(self._on_delta): self._on_delta(text)
        return text


def _stmt_flags(stmt):
    if isinstance(stmt, (ast.FunctionDef, ast.Import, ast.ImportFrom)): return True, False, False
    order_sens = def_mat = str_mat = False
    for node in ast.walk(stmt):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in _ORDER_SENSITIVE_CALLS: order_sens = True
                if node.func.id in _MAT_CREATORS: def_mat = True
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _ORDER_SENSITIVE_METHODS:
                order_sens = True
            if any(k.arg == "mat" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str) for k in node.keywords):
                str_mat = True
    return order_sens, def_mat, str_mat


def _rewrite_refs_full(obj, alias_map, name_map):
    if isinstance(obj, str): return ("$" + alias_map[obj[1:]]) if (obj.startswith("$") and obj[1:] in alias_map) else obj
    if isinstance(obj, list): return [_rewrite_refs_full(x, alias_map, name_map) for x in obj]
    if isinstance(obj, dict):
        return {k: (alias_map[v] if k == "alias" and isinstance(v, str) and v in alias_map
                    else (name_map[v] if k in ("name", "object_name") and isinstance(v, str) and v in name_map
                          else _rewrite_refs_full(v, alias_map, name_map))) for k, v in obj.items()}
    return obj


def _commit_spec_branch(master, branch, env, written_names, branch_env):
    alias_map, name_map = {}, {}
    for al in list(branch._used):
        if al in master._used: alias_map[al] = master._alloc_alias(al)
        else: master._used.add(al)
    for nm in list(branch._used_names):
        if nm in master._used_names: name_map[nm] = master._alloc_name(nm, nm)
        else: master._used_names.add(nm)
    for op in branch.ops:
        rm = _rewrite_refs_full(op, alias_map, name_map) if (alias_map or name_map) else op
        master.emit(rm["kind"], rm["target"], rm["parameters"])
    for mname, bms in branch._mats.items():
        if not bms._pending and mname in master._mats: continue
        tms = master._mats.get(mname)
        if tms is None:
            tms = apvm_lite.MatSpec(master, bms.name, bms.inputs, patch_steps=bms._patch_steps); master._mats[mname] = tms
        elif bms.inputs and tms.inputs != bms.inputs:
            raise apvm_lite.ApvmError(f"Material {mname!r} already defined with different inputs")
        for r in bms._pending:
            tms.bind(("$" + alias_map[r[1:]]) if (r.startswith("$") and r[1:] in alias_map) else r)
    for pk, pv in branch.post.items():
        rpv = _rewrite_refs_full(pv, alias_map, name_map) if (alias_map or name_map) else pv
        if pk in ("measure", "assert") and isinstance(rpv, list): master.post.setdefault(pk, []).extend(rpv)
        else: master.post[pk] = rpv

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


def _exec_speculative_worker(stmt, snap_vars, snap_mats, scene_handle, use_bytecode, environ):
    t0 = time.perf_counter()
    branch = apvm_lite._Builder(scene_target=scene_handle)
    b_env = apvm_lite._build_env(branch, environ=environ)
    mat_clones = {}
    for mname, (minputs, mpatch) in snap_mats.items():
        clone = apvm_lite.MatSpec(branch, mname, minputs, patch_steps=mpatch)
        branch._mats[mname] = mat_clones[mname] = clone
    for k, v in snap_vars.items():
        b_env[k] = mat_clones[v[1]] if (isinstance(v, tuple) and len(v) == 2 and v[0] == "__MAT_REF__") else v
    mod = ast.Module(body=[copy.deepcopy(stmt)], type_ignores=[])
    if use_bytecode and perf_flags.mars_forge_jit(environ):
        steps = apvm_bytecode.run_bytecode_vm(mod, b_env, validate=False, environ=environ)["vm_steps"]
    else:
        vm = apvm_lite._Vm(b_env); vm.run_stmts(mod.body); steps = vm.steps
    t1 = time.perf_counter()
    return {"branch": branch, "b_env": b_env, "steps": steps, "start_t": t0, "end_t": t1, "exec_ms": (t1 - t0) * 1000.0}


class ChronosLiveExecutor:
    """Live token-streaming CHRONOS executor with speculative pre-execution and mid-stream early abort."""

    def __init__(self, *, max_workers=4, base_args=None, optimize=None, environ=None,
                 scene_handle=None, target_key="script", use_bytecode=True, cancel_fn=None, extra_env=None):
        self._environ = dict(os.environ) if environ is None else dict(environ)
        self._enabled = perf_flags.mars_chronos(self._environ)
        self._base_args = copy.deepcopy(base_args) if isinstance(base_args, dict) else {}
        self._optimize = optimize
        self._scene_handle = apvm_lite._infer_scene_handle(self._base_args, scene_handle)
        self._use_bytecode, self._cancel_fn, self._cancel_called = bool(use_bytecode), cancel_fn, False
        self._workers = max(1, min(int(max_workers or 4), 8))
        self.tap = JsonToolArgScriptTap(target_key=target_key)
        self.session = apvm_stream.ChronosStreamSession(environ=self._environ)
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=self._workers)
        self._master = apvm_lite._Builder(scene_target=self._scene_handle)
        self._env = apvm_lite._build_env(self._master, environ=self._environ)
        if isinstance(extra_env, dict): self._env.update(extra_env)
        self._builtin_names = frozenset(self._env.keys())
        self._entries, self._committed, self._known_writes, self._in_flight_writes = [], 0, set(), set()
        self._uncommitted_defines_mat = self.aborted = self._closed = False
        self._speculative_submitted = self._vm_steps = 0
        self._serial_ms, self.abort_info = 0.0, None

    def __enter__(self): return self
    def __exit__(self, _et, _e, _tb): self.close(); return False

    def close(self):
        if not self._closed:
            self._closed = True
            self._pool.shutdown(wait=False, cancel_futures=True)

    def _trigger_abort(self, lineno, error_msg, source=""):
        self.aborted = True
        for ent in self._entries:
            if ent["future"] is not None: ent["future"].cancel()
        if callable(self._cancel_fn) and not self._cancel_called:
            self._cancel_called = True; self._cancel_fn()
        self.abort_info = {
            "abort": True, "line": int(lineno or 1), "error": str(error_msg),
            "chars_consumed": self.tap.chars_consumed, "script_chars": self.tap.script_chars,
            "surgical_fix": _suggest_surgical_fix(error_msg, source), "submitted": self._speculative_submitted,
        }
        return dict(self.abort_info)

    def _run_inline_stmt(self, stmt):
        t0 = time.perf_counter()
        mod = ast.Module(body=[stmt], type_ignores=[])
        if self._use_bytecode and perf_flags.mars_forge_jit(self._environ):
            self._vm_steps += apvm_bytecode.run_bytecode_vm(mod, self._env, validate=False, environ=self._environ)["vm_steps"]
        else:
            vm = apvm_lite._Vm(self._env); vm.run_stmts(mod.body); self._vm_steps += vm.steps
        self._serial_ms += (time.perf_counter() - t0) * 1000.0

    def _recompute_in_flight(self):
        in_fl, def_mat = set(), False
        for ent in self._entries[self._committed:]:
            in_fl.update(ent["writes"]); def_mat = def_mat or ent["defines_mat"]
        self._in_flight_writes, self._uncommitted_defines_mat = in_fl, def_mat

    def _drain_ready_prefix(self):
        while self._committed < len(self._entries):
            ent = self._entries[self._committed]
            if ent["kind"] == "committed": self._committed += 1; continue
            if ent["kind"] == "speculative" and ent["future"].done():
                res = ent["future"].result(); ent["result"] = res
                _commit_spec_branch(self._master, res["branch"], self._env, ent["writes"], res["b_env"])
                self._vm_steps += res["steps"]; self._serial_ms += res["exec_ms"]
                ent["kind"] = "committed"; self._committed += 1; continue
            break
        self._recompute_in_flight()

    def _can_speculate(self, reads, writes, mutates, is_serial, order_sens, str_mat):
        if not self._enabled or mutates or is_serial or order_sens: return False
        if (str_mat and self._uncommitted_defines_mat) or (writes & self._in_flight_writes): return False
        for r in reads:
            if r in self._in_flight_writes: return False
            if r in self._known_writes:
                if r not in self._env or not _is_safe_snapshot_val(self._env[r]): return False
            elif r not in self._builtin_names: return False
        return True

    def _dispatch_statement(self, stmt):
        self._drain_ready_prefix()
        reads, writes, mutates, is_serial = apvm_stream._analyze_stmt_io(stmt)
        order_sens, def_mat, str_mat = _stmt_flags(stmt)
        idx = len(self._entries)
        if self._can_speculate(reads, writes, mutates, is_serial, order_sens, str_mat):
            snap_mats = {mn: (copy.deepcopy(ms.inputs), copy.deepcopy(ms._patch_steps)) for mn, ms in self._master._mats.items()}
            snap_vars = {
                r: (("__MAT_REF__", self._env[r].name) if isinstance(self._env[r], apvm_lite.MatSpec) else copy.deepcopy(self._env[r]))
                for r in reads if r in self._known_writes and r in self._env
            }
            fut = self._pool.submit(_exec_speculative_worker, stmt, snap_vars, snap_mats, self._scene_handle, self._use_bytecode, self._environ)
            self._speculative_submitted += 1
            self._entries.append({"index": idx, "stmt": stmt, "kind": "speculative", "future": fut, "result": None, "writes": sorted(writes), "defines_mat": def_mat, "speculative": True})
        elif self._committed == idx and not self._closed:
            self._run_inline_stmt(stmt)
            self._entries.append({"index": idx, "stmt": stmt, "kind": "committed", "future": None, "result": None, "writes": sorted(writes), "defines_mat": False, "speculative": False})
            self._committed += 1
        else:
            self._entries.append({"index": idx, "stmt": stmt, "kind": "deferred", "future": None, "result": None, "writes": sorted(writes), "defines_mat": def_mat, "speculative": False})
        self._known_writes.update(writes); self._recompute_in_flight()

    def _consume_events(self, events, script_delta=""):
        for ev in events:
            if ev.kind == "early_reject":
                ln = ev.lineno
                if "control character" in (ev.error or "").lower():
                    ln = self.session.full_source.count("\n") + 1
                return self._trigger_abort(ln, ev.error, ev.source)
        for ev in events:
            if ev.kind == "statement_valid" and ev.ast_node is not None:
                try: self._dispatch_statement(ev.ast_node)
                except apvm_lite.ApvmError as exc: return self._trigger_abort(exc.lineno or ev.lineno, str(exc), ev.source)
        return {
            "abort": False, "script_delta": script_delta, "events": [e.to_dict() for e in events],
            "chars_consumed": self.tap.chars_consumed, "script_chars": self.tap.script_chars,
            "submitted": self._speculative_submitted,
            "completed_speculative": sum(1 for e in self._entries if e["speculative"] and (e["kind"] == "committed" or (e["future"] and e["future"].done()))),
        }

    def feed_json_delta(self, json_delta):
        """Feed one raw streaming tool-call JSON delta; immediately aborts on security/syntax violations."""
        if self.aborted: return dict(self.abort_info)
        delta = self.tap.feed(json_delta)
        return self._consume_events(self.session.feed(delta) if delta else [], delta)

    def feed_script_delta(self, script_delta):
        """Feed raw APVM script text directly without JSON unescaping."""
        if self.aborted: return dict(self.abort_info)
        return self._consume_events(self.session.feed(script_delta) if script_delta else [], script_delta or "")

    def finalize(self, *, strict=False):
        """Join all speculative futures in deterministic order and return bit-identical compiled program."""
        fin_t0 = time.perf_counter()
        try:
            if not perf_flags.p1_apvm(self._environ):
                raise apvm_lite.ApvmDisabledError("APVM-Lite is disabled via ANGELO_P1_APVM=0")
            if self.aborted:
                if strict: raise apvm_lite.ApvmError(self.abort_info["error"], lineno=self.abort_info["line"])
                return {"ok": False, "aborted": True, "program": None, **self.abort_info}
            end_res = self._consume_events(self.session.finish())
            if end_res.get("abort"):
                if strict: raise apvm_lite.ApvmError(end_res["error"], lineno=end_res["line"])
                return {"ok": False, "aborted": True, "program": None, **end_res}

            overlapped_ms = sum(
                max(0.0, min(e["result"]["end_t"], fin_t0) - e["result"]["start_t"]) * 1000.0
                for e in self._entries if e["speculative"] and e["result"] is not None
            )
            try:
                while self._committed < len(self._entries):
                    ent = self._entries[self._committed]
                    if ent["kind"] == "speculative":
                        r = ent["future"].result(); ent["result"] = r
                        overlapped_ms += max(0.0, min(r["end_t"], fin_t0) - r["start_t"]) * 1000.0
                        _commit_spec_branch(self._master, r["branch"], self._env, ent["writes"], r["b_env"])
                        self._vm_steps += r["steps"]; self._serial_ms += r["exec_ms"]
                    elif ent["kind"] == "deferred":
                        self._run_inline_stmt(ent["stmt"])
                    ent["kind"] = "committed"; self._committed += 1
            except apvm_lite.ApvmError as exc:
                ab = self._trigger_abort(exc.lineno or 1, str(exc))
                if strict: raise
                return {"ok": False, "aborted": True, "program": None, **ab}

            self._master._flush_mats_for(None)
            ops, post = self._master.ops, self._master.post
            vm_mode = "chronos_live" if self._speculative_submitted > 0 else ("bytecode" if (self._use_bytecode and perf_flags.mars_forge_jit(self._environ)) else "ast")
            meta = {"vm_steps": self._vm_steps, "vm_mode": vm_mode, "raw_ops": len(ops)}
            run_opt = perf_flags.p2_cpp_cad_bridge(self._environ) if self._optimize is None else bool(self._optimize)
            if run_opt and ops:
                ops, post, meta = apvm_optimizer.optimize_program(ops, post, meta, max_ops=apvm_lite.MAX_CHUNKED_OPS, environ=self._environ)
            if not (1 <= len(ops) <= apvm_lite.MAX_CHUNKED_OPS):
                raise apvm_lite.ApvmError(f"Compiled program must emit 1-{apvm_lite.MAX_CHUNKED_OPS} operations (got {len(ops)})")

            base = self._base_args
            if len(ops) <= apvm_lite.MAX_OPS:
                carry = ("on_error", "detail", "max_bytes", "rollback", "read_set", "write_set", "expected_checks", "post_views", "restore_checkpoint")
                prog = {"mode": base.get("mode", "APPLY"), "operations": ops, **{k: copy.deepcopy(base[k]) for k in carry if k in base and base[k] is not None}}
            else:
                chunks = [{"operations": ops[i:i + apvm_lite.MAX_OPS]} for i in range(0, len(ops), apvm_lite.MAX_OPS)]
                for ck in ("expected_checks", "post_views"):
                    if base.get(ck) is not None: chunks[-1][ck] = copy.deepcopy(base[ck])
                carry = ("on_error", "detail", "max_bytes", "rollback", "restore_checkpoint")
                prog = {"mode": base.get("mode", "APPLY"), "programs": chunks, **{k: copy.deepcopy(base[k]) for k in carry if k in base and base[k] is not None}}
                meta["chunked_programs"] = len(chunks)
            merged_post = copy.deepcopy(base["post"]) if isinstance(base.get("post"), dict) else {}
            for pk, pv in post.items():
                merged_post[pk] = (merged_post[pk] + pv) if (pk in ("measure", "assert") and isinstance(merged_post.get(pk), list)) else pv
            if merged_post: prog["post"] = merged_post

            finalize_ms = (time.perf_counter() - fin_t0) * 1000.0
            meta.update(compile_ms=round(finalize_ms, 3), serial_ms=round(self._serial_ms, 3), overlapped_ms=round(overlapped_ms, 3), speculative_count=self._speculative_submitted)
            perf_flags.record_trace("mars_chronos_live", finalize_ms, tool="angelo_scene_program",
                                    extra={"ops": len(ops), "speculative": self._speculative_submitted, "serial_ms": round(self._serial_ms, 3), "overlapped_ms": round(overlapped_ms, 3)},
                                    environ=self._environ)
            return {
                "ok": True, "aborted": False, "program": prog, "meta": meta,
                "serial_ms": round(self._serial_ms, 3), "overlapped_ms": round(overlapped_ms, 3),
                "finalize_ms": round(finalize_ms, 3), "overlap_ratio": round(min(1.0, overlapped_ms / max(self._serial_ms, 1e-6)), 4),
                "speculative_count": self._speculative_submitted, "statement_count": len(self._entries),
                "chars_consumed": self.tap.chars_consumed, "script": self.session.full_source,
            }
        finally:
            self._pool.shutdown(wait=True); self._closed = True
