# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-08 (GRAMMAR-LOCKED-RLVR): XGrammar/Outlines CFG bitmask + GRPO RLVR engine (NO_NUMPY_OK).

Cross-platform (macOS, Windows, Linux) pure-Python + optional NumPy + native Silicon bridge
(zero top-level ``bpy``): ``AngeloGrammarCompiler``, ``VocabBitmaskIndex``, ``mask_logits``,
``verify_constrained_call``, ``score_scene_trajectory``, ``compute_grpo_advantages``, and
``export_rlvr_jsonl``.
"""

import json, math, os, re, tempfile, time

from . import headless_mcp_contract, jupiter_silicon_bridge, perf_flags

MASK_NEG_INF = -1.0e30
_NUM_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$")
_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_APVM_BUILTINS = tuple("box cyl cone sphere ico torus plane grid mesh profile surface terrain mat checker_mat shader_patch tree anime_hero anime_eyes anime_garment anime_hair weather generate repeat op camera light sky cycles set_scene measure assert_check shot deliver gear lathe arch tube loft stair radial_tile heightfield parametric solid grove vine auto_camera fit_mat vault_use adjoint_match nrc_cache surfel_proxy nanite_lod jit_surface retopo_quad diff_drape world_compile".split())
_APVM_REF_METHODS = tuple("at rot scale bevel subsurf shade mat parent duplicate join".split())
_JSON_STRUCT_TOKENS = frozenset({"{", "}", "[", "]", ":", ","})
_JSON_BOOL_TOKENS = frozenset({"true", "false", "null"})
_EOS_TOKENS = frozenset({"<eos>", "</s>", "<|endoftext|>", "<|eot_id|>"})
_SCOPED_PREFIXES = ("COMMA_ARGS", "KEY_ARGS", "COLON_ARGS", "ARGS_OPEN", "ARG_COLON", "ARG_COMMA_OR_CLOSE")


class GrammarRlvrError(ValueError):
    """Raised when JUPITER-08 grammar compilation, masking, or RLVR scoring fails."""


class GrammarRlvrDisabledError(GrammarRlvrError):
    """Raised when JUPITER-08 GRAMMAR-LOCKED-RLVR is disabled via ``ANGELO_JUPITER_GRAMMAR_RLVR=0``."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_grammar_rlvr(environ):
        raise GrammarRlvrDisabledError("JUPITER-08 GRAMMAR-LOCKED-RLVR is disabled via ANGELO_JUPITER_GRAMMAR_RLVR=0")


def _try_numpy():
    try:
        import numpy as np
        return np
    except ImportError:
        return None


def _gbnf_str(lit): return '"' + str(lit).replace("\\", "\\\\").replace('"', '\\"') + '"'
def _gbnf_id(name): return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-") or "rule"


def _load_headless_tool_map():
    manifest = headless_mcp_contract.build_headless_manifest_standalone()
    return {t["name"]: t.get("inputSchema") or {"type": "object"} for t in manifest.get("tools") or ()}


def _prop_gbnf_rhs(prop):
    if not isinstance(prop, dict): return "json-value"
    if isinstance(prop.get("enum"), list) and prop["enum"]:
        return "(" + " | ".join(_gbnf_str(json.dumps(v)) for v in prop["enum"]) + ")"
    pt = prop.get("type")
    if pt == "array":
        irhs = _prop_gbnf_rhs(prop.get("items")) if isinstance(prop.get("items"), dict) else "json-value"
        return f'"[" ws ({irhs} (ws "," ws {irhs})*)? ws "]"'
    return {"string": "json-string", "integer": "json-int", "number": "json-number", "boolean": "json-bool", "object": "json-object"}.get(pt, "json-value")


class AngeloGrammarCompiler:
    """Derives exact llama.cpp GBNF grammars and JSON Schemas from live Angelo contracts."""

    def __init__(self, *, environ=None):
        _require_enabled(environ)
        self._environ, self._tool_schemas = environ, _load_headless_tool_map()

    @property
    def tool_names(self): return headless_mcp_contract.HEADLESS_TOOL_NAMES

    def tool_schemas(self): return {k: dict(v) for k, v in self._tool_schemas.items()}

    def export_gbnf(self, mode="HEADLESS_MCP"):
        """Export an exact llama.cpp GBNF grammar string for ``HEADLESS_MCP`` or ``APVM_LITE``."""
        _require_enabled(self._environ)
        t0, mode_u = time.perf_counter(), str(mode or "HEADLESS_MCP").upper()
        if mode_u == "HEADLESS_MCP": gbnf = self._compile_headless_gbnf()
        elif mode_u == "APVM_LITE": gbnf = self._compile_apvm_gbnf()
        else: raise GrammarRlvrError(f"Unsupported grammar mode: {mode!r} (expected HEADLESS_MCP or APVM_LITE)")
        perf_flags.record_since("jupiter_grammar_export_gbnf", t0, tool="jupiter_grammar_rlvr", extra={"mode": mode_u, "bytes": len(gbnf.encode("utf-8"))}, environ=self._environ)
        return gbnf

    def _compile_headless_gbnf(self):
        q = '"'
        lines = [
            "# Angelo v4.0.0 JUPITER-08 Headless MCP Grammar (llama.cpp GBNF)",
            "root ::= tool-call",
            "tool-name ::= " + " | ".join(_gbnf_str(f"{q}{n}{q}") for n in headless_mcp_contract.HEADLESS_TOOL_NAMES),
        ]
        branches, arg_rules = [], []
        for tname in headless_mcp_contract.HEADLESS_TOOL_NAMES:
            rid = _gbnf_id(tname)
            branches.append(f'("{{" ws "\\"tool\\"" ws ":" ws {_gbnf_str(q + tname + q)} ws "," ws "\\"arguments\\"" ws ":" ws args-{rid} ws "}}")')
            props = (self._tool_schemas.get(tname) or {}).get("properties") or {}
            if props:
                kvs = [f'({_gbnf_str(q + pk + q)} ws ":" ws {_prop_gbnf_rhs(props[pk])})' for pk in sorted(props)]
                arg_rules.extend((f"kv-{rid} ::= " + " | ".join(kvs), f'args-{rid} ::= "{{" ws (kv-{rid} (ws "," ws kv-{rid})*)? ws "}}"'))
            else:
                arg_rules.append(f"args-{rid} ::= json-object")
        lines.append("tool-call ::= " + " | ".join(branches))
        lines.extend(arg_rules)
        lines.extend((
            'json-value ::= json-object | json-array | json-string | json-number | json-bool | json-null',
            'json-object ::= "{" ws (json-pair (ws "," ws json-pair)*)? ws "}"',
            'json-pair ::= json-string ws ":" ws json-value',
            'json-array ::= "[" ws (json-value (ws "," ws json-value)*)? ws "]"',
            'json-string ::= "\\"" ([^"\\\\\\x00-\\x1F] | "\\\\" (["\\\\/bfnrt] | "u" [0-9a-fA-F]{4}))* "\\""',
            'json-int ::= "-"? ("0" | [1-9] [0-9]*)',
            'json-number ::= json-int ("." [0-9]+)? ([eE] [+-]? [0-9]+)?',
            'json-bool ::= "true" | "false"',
            'json-null ::= "null"',
            'ws ::= [ \\t\\n\\r]*',
        ))
        return "\n".join(lines) + "\n"

    def _compile_apvm_gbnf(self):
        return "\n".join((
            "# Angelo v4.0.0 JUPITER-08 APVM-Lite Procedural DSL Grammar (llama.cpp GBNF)",
            'root ::= (stmt "\\n")+ ',
            'stmt ::= assign-stmt | expr-stmt | for-stmt',
            'assign-stmt ::= ident ws "=" ws expr',
            'expr-stmt ::= call-expr chain*',
            'for-stmt ::= "for" ws1 ident ws1 "in" ws1 "range(" ws int-lit ws ")" ":" "\\n" ("    " stmt "\\n")+',
            'expr ::= call-expr chain* (ws ("+" | "-" | "&") ws call-expr chain*)* | vec3 | py-str | number | ident',
            'call-expr ::= builtin "(" ws (arg-list)? ws ")"',
            'chain ::= "." ref-method "(" ws (arg-list)? ws ")"',
            'arg-list ::= arg (ws "," ws arg)*',
            'arg ::= (ident ws "=" ws)? expr',
            "builtin ::= " + " | ".join(_gbnf_str(b) for b in _APVM_BUILTINS),
            "ref-method ::= " + " | ".join(_gbnf_str(m) for m in _APVM_REF_METHODS),
            'vec3 ::= "(" ws number ws "," ws number ws "," ws number ws ")"',
            'ident ::= [a-zA-Z] [a-zA-Z0-9_]*',
            'py-str ::= "\\"" [^"\\\\\\n]* "\\""',
            'int-lit ::= "-"? [0-9]+',
            'number ::= "-"? [0-9]+ ("." [0-9]+)?',
            'ws ::= [ \\t]*', 'ws1 ::= [ \\t]+',
        )) + "\n"

    def export_json_schema(self, mode="HEADLESS_MCP"):
        """Export strict JSON Schema derived directly from live Angelo contracts."""
        _require_enabled(self._environ)
        mode_u = str(mode or "HEADLESS_MCP").upper()
        if mode_u == "HEADLESS_MCP":
            return {
                "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "AngeloHeadlessMcpCall",
                "oneOf": [{"type": "object", "required": ["tool", "arguments"], "additionalProperties": False, "properties": {"tool": {"const": t}, "arguments": self._tool_schemas.get(t) or {"type": "object"}}} for t in headless_mcp_contract.HEADLESS_TOOL_NAMES],
            }
        if mode_u == "APVM_LITE":
            return {
                "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "AngeloApvmLiteProgram",
                "type": "object", "required": ["script"], "additionalProperties": False,
                "properties": {"script": {"type": "string", "minLength": 1, "maxLength": 32768}, "allowed_builtins": {"type": "array", "items": {"enum": list(_APVM_BUILTINS)}}, "allowed_methods": {"type": "array", "items": {"enum": list(_APVM_REF_METHODS)}}},
            }
        raise GrammarRlvrError(f"Unsupported schema mode: {mode!r}")


def _is_json_str(tok):
    if len(tok) < 2 or tok[0] != '"' or tok[-1] != '"': return False
    try: return isinstance(json.loads(tok), str)
    except (ValueError, TypeError): return False


def _unquote(tok): return json.loads(tok) if _is_json_str(tok) else tok


def _pack_bitset(allowed_ids, vocab_size):
    words = [0] * max(1, (vocab_size + 63) // 64)
    for tid in allowed_ids:
        if 0 <= tid < vocab_size: words[tid >> 6] |= 1 << (tid & 63)
    return words


def _apply_bitmask_core(logits, bitset_words):
    np = _try_numpy()
    if np is not None:
        arr = np.array(logits, dtype=np.float32, copy=True).reshape(-1)
        bs = np.asarray(bitset_words, dtype=np.uint64).reshape(-1)
        if (native := jupiter_silicon_bridge.apply_grammar_bitmask_native(arr, bs)) is not None:
            m_arr, allowed = native
            if isinstance(logits, np.ndarray):
                return m_arr, allowed, "NATIVE_BITMASK"
            m_list = m_arr.tolist() if hasattr(m_arr, "tolist") else list(m_arr)
            return [float(x) for x in m_list], allowed, "NATIVE_BITMASK"
        idx = np.arange(arr.size, dtype=np.int64)
        w_i, b_i = idx >> 6, (idx & 63).astype(np.uint64)
        in_r = w_i < bs.size
        keep = in_r & (((bs[np.where(in_r, w_i, 0)] >> b_i) & np.uint64(1)) != np.uint64(0))
        arr = np.where(keep, arr, np.float32(MASK_NEG_INF))
        return (arr if isinstance(logits, np.ndarray) else [float(x) for x in arr.tolist()]), int(np.count_nonzero(keep)), "NUMPY_BITMASK"
    if (native := jupiter_silicon_bridge.apply_grammar_bitmask_native(list(logits), list(bitset_words))) is not None:
        m_arr, allowed = native
        m_list = m_arr.tolist() if hasattr(m_arr, "tolist") else list(m_arr)
        return [float(x) for x in m_list], int(allowed), "NATIVE_BITMASK"
    n_w, out, allowed = len(bitset_words), [], 0
    for i, val in enumerate(logits):
        wi = i >> 6
        if wi < n_w and ((int(bitset_words[wi]) >> (i & 63)) & 1): out.append(float(val)); allowed += 1
        else: out.append(MASK_NEG_INF)
    return out, allowed, "PYTHON_BITMASK"


class VocabBitmaskIndex:
    """Precomputed XGrammar uint64 token bitmasks + Outlines deterministic fast-forward FSM."""

    def __init__(self, vocab, *, mode="HEADLESS_MCP", environ=None):
        _require_enabled(environ)
        if not vocab: raise GrammarRlvrError("vocab must be a non-empty sequence of token strings")
        self._environ, self.mode = environ, str(mode or "HEADLESS_MCP").upper()
        self.vocab = tuple(str(t) for t in vocab)
        self.vocab_size, self.last_backend = len(self.vocab), "NONE"
        self._tool_schemas, self._bitsets, self._allowed = _load_headless_tool_map(), {}, {}
        self._build_index()

    def _reg(self, state, ids):
        uniq = tuple(sorted({int(i) for i in ids if 0 <= int(i) < self.vocab_size}))
        self._allowed[state], self._bitsets[state] = uniq, _pack_bitset(uniq, self.vocab_size)

    def _ids(self, targets):
        tset = set(targets)
        return [i for i, tok in enumerate(self.vocab) if tok in tset]

    def _build_index(self):
        v = self.vocab
        for st, toks in (("START", ["{"]), ("COLON_TOOL", [":"]), ("COMMA_ARGS", [","]), ("COLON_ARGS", [":"]), ("ARGS_OPEN", ["{"]), ("ARG_COLON", [":"]), ("ARG_COMMA_OR_CLOSE", [",", "}"]), ("CLOSE_OBJ", ["}"]), ("EOS", _EOS_TOKENS), ("JSON_STRUCT", _JSON_STRUCT_TOKENS), ("JSON_BOOL", _JSON_BOOL_TOKENS), ("APVM_BUILTIN", _APVM_BUILTINS), ("APVM_METHOD", _APVM_REF_METHODS)):
            self._reg(st, self._ids(toks))
        self._reg("KEY_TOOL", self._ids(['"tool"']) or self._ids(["tool"]))
        self._reg("KEY_ARGS", self._ids(['"arguments"']) or self._ids(["arguments"]))
        self._reg("JSON_NUMBER", [i for i, t in enumerate(v) if _NUM_RE.match(t)])
        self._reg("JSON_STRING", [i for i, t in enumerate(v) if _is_json_str(t)])
        val_ids = set(self._allowed["JSON_NUMBER"]) | set(self._allowed["JSON_STRING"]) | set(self._allowed["JSON_BOOL"]) | set(self._ids(["[]", "{}"]))
        self._reg("JSON_VALUE", val_ids); self._reg("ARG_VALUE", val_ids)
        tool_quoted = {f'"{n}"' for n in headless_mcp_contract.HEADLESS_TOOL_NAMES}
        self._reg("TOOL_NAME", self._ids(tool_quoted) or self._ids(headless_mcp_contract.HEADLESS_TOOL_NAMES))
        all_keys, close_ids = set(), set(self._ids(["}"]))
        tmap = {"string": "JSON_STRING", "integer": "JSON_NUMBER", "number": "JSON_NUMBER", "boolean": "JSON_BOOL"}
        for tname, schema in self._tool_schemas.items():
            props, tkeys = schema.get("properties") or {}, set()
            for pk, pspec in props.items():
                qk = f'"{pk}"'; all_keys.add(qk); tkeys.add(qk)
                if isinstance(pspec, dict) and isinstance(pspec.get("enum"), list):
                    if (eids := self._ids({json.dumps(ev) for ev in pspec["enum"]})): self._reg(f"ARG_VAL:{tname}:{pk}", eids)
                elif isinstance(pspec, dict) and pspec.get("type") in tmap and self._allowed[tmap[pspec["type"]]]:
                    self._reg(f"ARG_VAL:{tname}:{pk}", self._allowed[tmap[pspec["type"]]])
            kids = set(self._ids(tkeys))
            self._reg(f"ARG_KEY:{tname}", kids | close_ids); self._reg(f"ARG_KEY_NEXT:{tname}", kids)
        self._reg("ARG_KEY", set(self._ids(all_keys)) | close_ids)
        self._reg("APVM_STMT", set(self._allowed["APVM_BUILTIN"]) | {i for i, t in enumerate(v) if _IDENT_RE.match(t)})

    def _resolve_key(self, state):
        st = str(state)
        if st in self._bitsets: return st
        for pfx in _SCOPED_PREFIXES:
            if st.startswith(pfx + ":"): return pfx
        if st.startswith("ARG_VAL:"): return "ARG_VALUE"
        if st.startswith("ARG_KEY"): return "ARG_KEY"
        raise GrammarRlvrError(f"Unknown grammar FSM state: {state!r}")

    def bitmask_for_state(self, state): return list(self._bitsets[self._resolve_key(state)])
    def allowed_tokens(self, state): return self._allowed[self._resolve_key(state)]

    def step(self, state, token_id):
        """Advance constrained tool-call FSM by one emitted ``token_id``."""
        tid = int(token_id)
        if not (0 <= tid < self.vocab_size) or tid not in self.allowed_tokens(state):
            raise GrammarRlvrError(f"Token {tid} disallowed in state {state!r}")
        tok, st = self.vocab[tid], str(state)
        base, suffix = (st.split(":", 1)[0], st.split(":", 1)[1]) if ":" in st else (st, "")
        nxt = {"START": "KEY_TOOL", "KEY_TOOL": "COLON_TOOL", "COLON_TOOL": "TOOL_NAME", "CLOSE_OBJ": "EOS"}
        if st in nxt: return nxt[st]
        if st == "TOOL_NAME": return f"COMMA_ARGS:{_unquote(tok)}"
        chain = {"COMMA_ARGS": "KEY_ARGS", "KEY_ARGS": "COLON_ARGS", "COLON_ARGS": "ARGS_OPEN", "ARGS_OPEN": "ARG_KEY"}
        if base in chain: return f"{chain[base]}:{suffix}" if suffix else chain[base]
        if base in ("ARG_KEY", "ARG_KEY_NEXT"): return "CLOSE_OBJ" if tok == "}" else (f"ARG_COLON:{suffix}:{_unquote(tok)}" if suffix else "ARG_COLON")
        if base == "ARG_COLON": return f"ARG_VAL:{suffix}" if suffix else "ARG_VALUE"
        if base in ("ARG_VAL", "ARG_VALUE"):
            tname = suffix.split(":", 1)[0] if suffix else ""
            return f"ARG_COMMA_OR_CLOSE:{tname}" if tname else "ARG_COMMA_OR_CLOSE"
        if base == "ARG_COMMA_OR_CLOSE":
            if tok == "}": return "CLOSE_OBJ"
            return (f"ARG_KEY_NEXT:{suffix}" if self._allowed.get(f"ARG_KEY_NEXT:{suffix}") else f"ARG_KEY:{suffix}") if suffix else "ARG_KEY"
        return "EOS"

    def fast_forward(self, state, *, max_steps=16):
        """Outlines-style deterministic fast-forward: skip sampling whenever out-degree == 1."""
        _require_enabled(self._environ)
        emitted, cur = [], str(state)
        for _ in range(max_steps):
            if cur == "EOS": break
            allowed = self.allowed_tokens(cur)
            if len(allowed) != 1: break
            emitted.append(allowed[0]); cur = self.step(cur, allowed[0])
        return emitted, cur

    def mask_logits(self, logits, state):
        """Apply packed uint64 grammar bitmask for ``state`` onto vocabulary ``logits``."""
        _require_enabled(self._environ)
        if len(logits) != self.vocab_size: raise GrammarRlvrError(f"Logits length {len(logits)} != vocab_size {self.vocab_size}")
        masked, _allowed, backend = _apply_bitmask_core(logits, self.bitmask_for_state(state))
        self.last_backend = backend
        return masked


def mask_logits(logits, state, *, index=None, environ=None):
    """Apply grammar bitmask onto ``logits`` via native C++ SIMD or exact Python/NumPy fallback."""
    _require_enabled(environ)
    if index is not None: return index.mask_logits(logits, state)
    if isinstance(state, (list, tuple)) or hasattr(state, "__array__"): return _apply_bitmask_core(logits, state)[0]
    raise GrammarRlvrError("mask_logits requires a VocabBitmaskIndex (`index=...`) or packed uint64 bitset")


def _check_type(val, exp):
    if exp == "string": return isinstance(val, str)
    if exp == "boolean": return isinstance(val, bool)
    if exp == "integer": return isinstance(val, int) and not isinstance(val, bool)
    if exp == "number": return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
    if exp == "array": return isinstance(val, list)
    if exp == "object": return isinstance(val, dict)
    return True


def _validate_field(val, spec, path, errors):
    if not isinstance(spec, dict): return
    if "type" in spec and not _check_type(val, spec["type"]): errors.append(f"Field {path} expected {spec['type']}, got {type(val).__name__}")
    if "enum" in spec and val not in spec["enum"]: errors.append(f"Field {path}={val!r} not in enum {spec['enum']}")
    if spec.get("type") == "array" and isinstance(val, list) and isinstance(spec.get("items"), dict):
        for i, item in enumerate(val): _validate_field(item, spec["items"], f"{path}[{i}]", errors)
    elif spec.get("type") == "object" and isinstance(val, dict):
        props = spec.get("properties") or {}
        for req in spec.get("required") or ():
            if req not in val: errors.append(f"Field {path} missing required {req!r}")
        for k, iv in val.items():
            if k in props: _validate_field(iv, props[k], f"{path}.{k}", errors)


def _no_dup_pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError(f"Duplicate JSON key {k!r}")
        out[k] = v
    return out


def verify_constrained_call(tool_name, args_json, *, max_bytes=262144, environ=None):
    """Sub-millisecond deterministic CFG/schema verifier rejecting hallucinated tools/fields."""
    _require_enabled(environ)
    t0, errors, parsed, tname, tool_map = time.perf_counter(), [], None, str(tool_name or ""), _load_headless_tool_map()
    if tname not in headless_mcp_contract.HEADLESS_TOOL_SET: errors.append(f"Unknown or non-headless tool {tname!r}")
    if isinstance(args_json, str):
        if len(args_json.encode("utf-8", errors="ignore")) > int(max_bytes):
            errors.append(f"Arguments payload exceeds {int(max_bytes)} byte limit")
        else:
            try:
                decoded = json.loads(args_json, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"Non-JSON {c}")), object_pairs_hook=_no_dup_pairs)
                if not isinstance(decoded, dict):
                    errors.append(f"Tool arguments must decode to a JSON object, got {type(decoded).__name__}")
                else:
                    parsed = decoded
            except (ValueError, TypeError) as exc: errors.append(f"Invalid JSON arguments: {exc}")
    elif isinstance(args_json, dict):
        if len(json.dumps(args_json, separators=(",", ":")).encode("utf-8", errors="ignore")) > int(max_bytes):
            errors.append(f"Arguments payload exceeds {int(max_bytes)} byte limit")
        else: parsed = args_json
    else: errors.append(f"Arguments must be JSON string or dict, got {type(args_json).__name__}")
    if parsed is not None and tname in tool_map:
        schema = tool_map[tname]; props = schema.get("properties") or {}
        for req in schema.get("required") or ():
            if req not in parsed: errors.append(f"Missing required field {req!r} for {tname}")
        if schema.get("additionalProperties") is False:
            for k in sorted(parsed):
                if k not in props: errors.append(f"Unknown field {k!r} disallowed for {tname}")
        for k, v in parsed.items():
            if k in props: _validate_field(v, props[k], repr(k), errors)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("jupiter_grammar_verify", elapsed_ms, tool="jupiter_grammar_rlvr", extra={"tool_name": tname, "valid": not errors, "error_count": len(errors)}, environ=environ)
    return {"valid": not errors, "tool": tname, "errors": errors, "parsed_args": parsed if not errors else None, "elapsed_ms": round(elapsed_ms, 4)}


def score_scene_trajectory(receipt, *, spatial_digest=None, lookdev_psnr=None, tool_calls=1, syntax_valid=True, environ=None):
    """Compute deterministic verifiable scalar RLVR reward ``R in [-1.0, 1.0]`` for a 3D trajectory."""
    _require_enabled(environ)
    t0, calls = time.perf_counter(), max(1, int(tool_calls))
    rec = receipt if isinstance(receipt, dict) else {}
    digest = spatial_digest if isinstance(spatial_digest, dict) else (rec.get("spatial_digest") if isinstance(rec.get("spatial_digest"), dict) else {})
    if not syntax_valid:
        return {"reward": -1.0, "components": {"syntax": 0.0, "exec": 0.0, "grounding": 0.0, "clearance": 0.0, "visibility": 0.0, "efficiency": 0.0}, "syntax_valid": False, "tool_calls": calls, "verifiable": True}
    if not rec:
        return {"reward": -0.8, "components": {"syntax": 1.0, "exec": 0.0, "grounding": 0.0, "clearance": 0.0, "visibility": 0.0, "efficiency": 0.0}, "syntax_valid": True, "tool_calls": calls, "verifiable": False}
    ok_exec = bool(rec.get("ok") is True) and not bool(rec.get("errors"))
    exec_s, n_obj = (1.0 if ok_exec else 0.0), max(1, int(digest.get("object_count", rec.get("object_count", 1))))
    gnd_s = max(0.0, 1.0 - int(digest.get("floating_count", len(digest.get("floating_objects") or ()))) / n_obj)
    clr_s = max(0.0, 1.0 - int(digest.get("interpenetration_count", len(digest.get("collisions") or ()))) / n_obj)
    vis_s = max(0.0, min(1.0, float(digest.get("visibility_pct", 100.0 if digest.get("framed_ok", True) else 50.0)) / 100.0)) * (0.7 if digest.get("clipped") else 1.0)
    eff_s = 1.0 / (1.0 + 0.15 * max(0, calls - 1))
    psnr_s = max(0.0, min(1.0, (float(lookdev_psnr) - 12.0) / 24.0)) if lookdev_psnr is not None else None
    w = ((0.20, exec_s), (0.18, gnd_s), (0.18, clr_s), (0.14, vis_s), (0.18, psnr_s), (0.12, eff_s)) if psnr_s is not None else ((0.25, exec_s), (0.22, gnd_s), (0.22, clr_s), (0.16, vis_s), (0.15, eff_s))
    q = sum(wt * sc for wt, sc in w)
    reward = max(-1.0, min(1.0, (2.0 * q - 1.0) if ok_exec else (-0.8 + 0.4 * q)))
    comps = {"syntax": 1.0, "exec": round(exec_s, 4), "grounding": round(gnd_s, 4), "clearance": round(clr_s, 4), "visibility": round(vis_s, 4), "efficiency": round(eff_s, 4), **({"psnr": round(psnr_s, 4)} if psnr_s is not None else {})}
    perf_flags.record_since("jupiter_rlvr_score", t0, tool="jupiter_grammar_rlvr", extra={"reward": round(reward, 4), "calls": calls}, environ=environ)
    return {"reward": round(reward, 6), "components": comps, "syntax_valid": True, "tool_calls": calls, "verifiable": True}


def compute_grpo_advantages(group_rewards, eps=1e-6, *, environ=None):
    """Exact DeepSeekMath GRPO group-normalized advantages: ``A_i = (r_i - mu_G) / (sigma_G + eps)``."""
    _require_enabled(environ)
    if not group_rewards: raise GrammarRlvrError("group_rewards must be non-empty")
    eps_f = float(eps)
    if not math.isfinite(eps_f) or eps_f <= 0.0: raise GrammarRlvrError(f"eps must be positive finite, got {eps!r}")
    vals = [float(x["reward"]) if isinstance(x, dict) and "reward" in x else float(x) for x in group_rewards]
    if any(not math.isfinite(v) for v in vals): raise GrammarRlvrError("group_rewards contains non-finite value")
    mu = sum(vals) / len(vals)
    denom = math.sqrt(sum((r - mu) ** 2 for r in vals) / len(vals)) + eps_f
    return [(r - mu) / denom for r in vals]


def export_rlvr_jsonl(trajectories, out_path, *, eps=1e-6, environ=None):
    """Safely export verified GRPO/DPO training episodes to UTF-8 JSONL."""
    _require_enabled(environ)
    t0, path_s = time.perf_counter(), os.fspath(out_path)
    if not path_s or any(ch in path_s for ch in ("\x00", "\r", "\n")): raise GrammarRlvrError(f"Invalid output path: {out_path!r}")
    items = list(trajectories or ())
    if not items: raise GrammarRlvrError("trajectories must be non-empty")
    records, groups = [], {}
    for idx, tr in enumerate(items):
        if not isinstance(tr, dict): raise GrammarRlvrError(f"trajectories[{idx}] must be a dict")
        rec = dict(tr)
        if "reward" not in rec:
            scored = score_scene_trajectory(rec.get("receipt") or {}, spatial_digest=rec.get("spatial_digest"), lookdev_psnr=rec.get("lookdev_psnr"), tool_calls=int(rec.get("tool_calls", 1)), syntax_valid=bool(rec.get("syntax_valid", True)), environ=environ)
            rec["reward"] = scored["reward"]; rec.setdefault("reward_components", scored["components"])
        rec["reward"] = float(rec["reward"]); rec.setdefault("schema_version", "angelo.rlvr.v1")
        records.append(rec)
        groups.setdefault(rec.get("group_id", rec.get("prompt", "_default")), []).append(idx)
    for idxs in groups.values():
        if any("advantage" not in records[i] for i in idxs):
            for i, a in zip(idxs, compute_grpo_advantages([records[i]["reward"] for i in idxs], eps=eps, environ=environ)):
                records[i].setdefault("advantage", round(a, 6))
    parent = os.path.dirname(os.path.abspath(path_s)) or "."
    os.makedirs(parent, exist_ok=True)
    payload = "".join(json.dumps(r, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n" for r in records)
    fd, tmp_path = tempfile.mkstemp(prefix=".rlvr_tmp_", suffix=".jsonl", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp_path, path_s)
    except Exception:
        try: os.unlink(tmp_path)
        except OSError: pass
        raise
    nbytes = len(payload.encode("utf-8"))
    perf_flags.record_since("jupiter_rlvr_export", t0, tool="jupiter_grammar_rlvr", extra={"count": len(records), "bytes": nbytes}, environ=environ)
    return {"path": path_s, "count": len(records), "mean_reward": round(sum(r["reward"] for r in records) / len(records), 6), "bytes": nbytes}
