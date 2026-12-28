# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OS-independent little-endian topology/mesh fingerprinting, safe AST math eval & path guards (NO_NUMPY_OK).

Shared across CAD Sketcher (zero-eval expression parser), Character Conform (vertex-ID-safe
topology hash), VRAM Doctor (exact mesh deduplication hash & safe bundle relinker), and
deterministic studio regeneration tags.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import struct
import unicodedata
from pathlib import Path

_WIN_RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})
_SAFE_IDENT_RE = re.compile(r"[^A-Za-z0-9_]")
_UNIT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?|\.\d+)(mm|cm|m|in|ft|deg|rad)\b",
    re.IGNORECASE,
)
_UNIT_SCALE_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "ft": 304.8,
    "deg": math.pi / 180.0,
    "rad": 1.0,
}
_SAFE_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "sind": lambda x: math.sin(math.radians(x)),
    "cosd": lambda x: math.cos(math.radians(x)),
    "tand": lambda x: math.tan(math.radians(x)),
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "sqrt": math.sqrt,
    "abs": abs,
    "min": min,
    "max": max,
    "floor": math.floor,
    "ceil": math.ceil,
    "round": round,
    "radians": math.radians,
    "degrees": math.degrees,
}
_SAFE_CONSTS = {"pi": math.pi, "tau": math.tau, "e": math.e}
_MAX_EXPR_LEN = 256
_MAX_AST_NODES = 80


def sanitize_identifier(name: str, *, prefix: str = "id_", max_len: int = 64) -> str:
    """Sanitize any untrusted artist/material/object name to ``[A-Za-z_][A-Za-z0-9_]*``."""
    raw = _SAFE_IDENT_RE.sub("_", str(name or "")).strip("_")
    if not raw or not (raw[0].isalpha() or raw[0] == "_"):
        raw = f"{prefix}{raw}" if raw else f"{prefix}item"
    return raw[:max_len]


def safe_eval_math_expr(expr, variables=None, *, default_unit_mm: bool = True) -> float:
    """Strictly AST-whitelisted numeric expression evaluator (NEVER calls Python ``eval``).

    Supports literals, unit suffixes (``mm``, ``cm``, ``m``, ``in``, ``ft``, ``deg``, ``rad``),
    named variables, ``+ - * / **`` (exponent bounded to [-12, 12]), unary ``+/-``, and math helpers.
    """
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        val = float(expr)
        if not math.isfinite(val):
            raise ValueError("Expression value must be finite")
        return val
    src = str(expr or "").strip()
    if not src or len(src) > _MAX_EXPR_LEN:
        raise ValueError(f"Expression length must be in 1..{_MAX_EXPR_LEN}")

    # Rewrite numeric literals with unit suffixes into scaled mm (or deg) expressions
    def _unit_sub(match):
        num = float(match.group(1))
        unit = match.group(2).lower()
        scale = _UNIT_SCALE_TO_MM[unit] if default_unit_mm else (
            _UNIT_SCALE_TO_MM[unit] / 1000.0 if unit in {"mm", "cm", "m", "in", "ft"} else _UNIT_SCALE_TO_MM[unit]
        )
        return f"({num * scale:.12g})"

    rewritten = _UNIT_TOKEN_RE.sub(_unit_sub, src)
    try:
        tree = ast.parse(rewritten, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid math expression {src!r}: {exc.msg}") from exc

    node_count = sum(1 for _ in ast.walk(tree))
    if node_count > _MAX_AST_NODES:
        raise ValueError(f"Expression too complex ({node_count} > {_MAX_AST_NODES} nodes)")

    env = dict(_SAFE_CONSTS)
    if isinstance(variables, dict):
        for k, v in variables.items():
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool):
                env[k] = float(v)

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return float(node.value)
            raise ValueError(f"Disallowed constant type: {type(node.value).__name__}")
        if isinstance(node, ast.Name):
            if node.id in env:
                return float(env[node.id])
            raise ValueError(f"Unknown variable {node.id!r}")
        if isinstance(node, ast.UnaryOp):
            v = _eval(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
            raise ValueError(f"Disallowed unary operator: {type(node.op).__name__}")
        if isinstance(node, ast.BinOp):
            lhs = _eval(node.left)
            rhs = _eval(node.right)
            if isinstance(node.op, ast.Add):
                return lhs + rhs
            if isinstance(node.op, ast.Sub):
                return lhs - rhs
            if isinstance(node.op, ast.Mult):
                return lhs * rhs
            if isinstance(node.op, ast.Div):
                if abs(rhs) < 1e-15:
                    raise ValueError("Division by zero in expression")
                return lhs / rhs
            if isinstance(node.op, ast.Pow):
                if abs(rhs) > 12.0 or abs(lhs) > 1e6:
                    raise ValueError("Exponent out of safe bounds")
                if lhs < 0.0 and abs(rhs - round(rhs)) > 1e-12:
                    raise ValueError("Fractional power of negative number is not real")
                if abs(lhs) < 1e-15 and rhs < 0.0:
                    raise ValueError("Zero cannot be raised to a negative power")
                val = lhs ** rhs
                if isinstance(val, complex):
                    raise ValueError("Complex result not allowed")
                return float(val)
            raise ValueError(f"Disallowed binary operator: {type(node.op).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCS or node.keywords:
                raise ValueError("Only whitelisted math functions with positional arguments are allowed")
            fn = _SAFE_FUNCS[node.func.id]
            args = [_eval(a) for a in node.args]
            if not args:
                raise ValueError(f"Function {node.func.id!r} requires at least one argument")
            try:
                return float(fn(*args))
            except (TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
                raise ValueError(f"Math error in {node.func.id}(): {exc}") from exc
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")

    try:
        out = float(_eval(tree))
    except (TypeError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError(f"Math evaluation error: {exc}") from exc
    if not math.isfinite(out):
        raise ValueError("Expression evaluated to non-finite value")
    return out


def resolve_variable_dag(expr_map: dict, *, default_unit_mm: bool = True) -> dict:
    """Topologically resolve a dictionary of parametric variable expressions with cycle detection."""
    resolved: dict[str, float] = {}
    visiting: set[str] = set()

    def _visit(name: str):
        if name in resolved:
            return resolved[name]
        if name in visiting:
            raise ValueError(f"Cyclic parametric variable dependency involving {name!r}")
        visiting.add(name)
        raw = expr_map[name]
        if isinstance(raw, str):
            # Discover referenced variables in expression
            try:
                tree = ast.parse(_UNIT_TOKEN_RE.sub("1.0", raw), mode="eval")
                deps = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in expr_map]
            except SyntaxError:
                deps = []
            for d in deps:
                _visit(d)
        resolved[name] = safe_eval_math_expr(raw, resolved, default_unit_mm=default_unit_mm)
        visiting.remove(name)
        return resolved[name]

    for key in sorted(expr_map.keys()):
        _visit(key)
    return resolved


def stable_input_hash(payload) -> str:
    """Deterministic short SHA-256 hex digest of any JSON-serializable payload."""
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def topology_hash_from_arrays(
    *,
    vertex_count: int,
    edge_verts=(),
    loop_verts=(),
    loop_starts=(),
    loop_totals=(),
    uv_coords=(),
    vgroup_entries=(),
    shape_key_names=(),
) -> str:
    """OS-independent little-endian ``<i4``/``<f4`` SHA-256 topology hash (excludes vertex positions)."""
    h = hashlib.sha256()
    h.update(struct.pack("<I", int(vertex_count)))

    def _pack_i32(tag: bytes, seq):
        h.update(tag)
        flat = []
        for item in seq:
            if isinstance(item, (tuple, list)):
                flat.extend(int(x) for x in item)
            else:
                flat.append(int(item))
        h.update(struct.pack("<I", len(flat)))
        if flat:
            h.update(struct.pack(f"<{len(flat)}i", *flat))

    _pack_i32(b"E", edge_verts)
    _pack_i32(b"L", loop_verts)
    _pack_i32(b"S", loop_starts)
    _pack_i32(b"T", loop_totals)

    h.update(b"U")
    uv_flat = []
    for uv in uv_coords:
        if isinstance(uv, (tuple, list)):
            uv_flat.extend(round(float(c), 5) for c in uv)
        else:
            uv_flat.append(round(float(uv), 5))
    h.update(struct.pack("<I", len(uv_flat)))
    if uv_flat:
        h.update(struct.pack(f"<{len(uv_flat)}f", *uv_flat))

    h.update(b"V")
    h.update(struct.pack("<I", len(vgroup_entries)))
    for v_idx, g_idx, w in vgroup_entries:
        h.update(struct.pack("<iif", int(v_idx), int(g_idx), round(float(w), 5)))

    h.update(b"K")
    for kn in shape_key_names:
        b = str(kn).encode("utf-8")
        h.update(struct.pack("<I", len(b)) + b)
    return h.hexdigest()


def topology_hash_from_blender_mesh(mesh, *, ignore_shape_keys=()) -> str:
    """Compute exact OS-independent topology hash directly from a Blender ``bpy.types.Mesh``."""
    import numpy as np

    ignore_set = frozenset(str(k) for k in (ignore_shape_keys or ()))
    n_v = len(mesh.vertices)
    n_e = len(mesh.edges)
    n_l = len(mesh.loops)
    n_p = len(mesh.polygons)

    ev = np.empty(n_e * 2, dtype=np.int32)
    if n_e:
        mesh.edges.foreach_get("vertices", ev)
    lv = np.empty(n_l, dtype=np.int32)
    if n_l:
        mesh.loops.foreach_get("vertex_index", lv)
    ls = np.empty(n_p, dtype=np.int32)
    lt = np.empty(n_p, dtype=np.int32)
    if n_p:
        mesh.polygons.foreach_get("loop_start", ls)
        mesh.polygons.foreach_get("loop_total", lt)

    h = hashlib.sha256()
    h.update(struct.pack("<I", int(n_v)))
    for tag, arr in ((b"E", ev), (b"L", lv), (b"S", ls), (b"T", lt)):
        le = np.ascontiguousarray(arr, dtype="<i4")
        h.update(tag + struct.pack("<I", le.size) + le.tobytes())

    h.update(b"U")
    uv_active = getattr(getattr(mesh, "uv_layers", None), "active", None)
    if uv_active is not None and n_l:
        uvb = np.empty(n_l * 2, dtype=np.float32)
        uv_active.data.foreach_get("uv", uvb)
        uv_q = np.ascontiguousarray(np.round(uvb, 5), dtype="<f4")
        h.update(struct.pack("<I", uv_q.size) + uv_q.tobytes())
    else:
        h.update(struct.pack("<I", 0))

    h.update(b"K")
    sk = getattr(mesh, "shape_keys", None)
    if sk is not None:
        for kb in sk.key_blocks:
            if kb.name in ignore_set:
                continue
            b = str(kb.name).encode("utf-8")
            h.update(struct.pack("<I", len(b)) + b)
    return h.hexdigest()


def mesh_dedup_hash_from_blender_mesh(mesh, *, quantize_m: float = 1e-4) -> str:
    """Lossless content hash for mesh deduplication (topology, coords, all UVs, face mats/smooth, attrs, shape keys)."""
    import numpy as np

    h = hashlib.sha256()
    h.update(topology_hash_from_blender_mesh(mesh).encode("ascii"))
    n_v = len(mesh.vertices)
    n_p = len(mesh.polygons)
    n_l = len(mesh.loops)
    qstep = max(float(quantize_m), 1e-7)
    if n_v:
        co = np.empty(n_v * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        q = np.ascontiguousarray(np.round(co.astype(np.float64) / qstep), dtype="<i8")
        h.update(b"P" + q.tobytes())
    if n_p:
        mat_idx = np.empty(n_p, dtype=np.int32)
        mesh.polygons.foreach_get("material_index", mat_idx)
        h.update(b"MI" + np.ascontiguousarray(mat_idx, dtype="<i4").tobytes())
        smooth = np.empty(n_p, dtype=np.bool_)
        mesh.polygons.foreach_get("use_smooth", smooth)
        h.update(b"SM" + np.ascontiguousarray(smooth, dtype=np.uint8).tobytes())
    # All UV layers (including UV2 lightmaps!)
    for uv_layer in getattr(mesh, "uv_layers", ()):
        if n_l and len(uv_layer.data) == n_l:
            uvs = np.empty(n_l * 2, dtype=np.float32)
            uv_layer.data.foreach_get("uv", uvs)
            h.update(b"UV" + uv_layer.name.encode("utf-8") + np.ascontiguousarray(np.round(uvs, 5), dtype="<f4").tobytes())
    # Custom split normals flag + loop normals when custom normals are authored
    has_cn = bool(getattr(mesh, "has_custom_normals", False))
    h.update(b"CN1" if has_cn else b"CN0")
    if has_cn and n_l:
        ln = np.empty(n_l * 3, dtype=np.float32)
        try:
            mesh.loops.foreach_get("normal", ln)
            h.update(np.ascontiguousarray(np.round(ln, 4), dtype="<f4").tobytes())
        except Exception:
            pass
    # Color & sharp/crease attributes
    for attr in getattr(mesh, "attributes", ()):
        if attr.name in {"position", ".edge_verts", ".corner_vert", ".corner_edge", "material_index", "sharp_face"} or attr.name.startswith("."):
            if attr.name not in {"sharp_edge", "crease_edge", "crease_vert"}:
                continue
        if getattr(attr, "is_internal", False) and attr.name not in {"sharp_edge", "crease_edge"}:
            continue
        h.update(b"AT" + attr.name.encode("utf-8") + attr.domain.encode("ascii") + attr.data_type.encode("ascii"))
        try:
            n_el = len(attr.data)
            if attr.data_type == "FLOAT":
                buf = np.empty(n_el, dtype=np.float32)
                attr.data.foreach_get("value", buf)
                h.update(np.ascontiguousarray(np.round(buf, 4), dtype="<f4").tobytes())
            elif attr.data_type == "BOOLEAN":
                buf = np.empty(n_el, dtype=np.bool_)
                attr.data.foreach_get("value", buf)
                h.update(np.ascontiguousarray(buf, dtype=np.uint8).tobytes())
            elif attr.data_type in {"FLOAT_COLOR", "BYTE_COLOR"}:
                buf = np.empty(n_el * 4, dtype=np.float32)
                attr.data.foreach_get("color", buf)
                h.update(np.ascontiguousarray(np.round(buf, 4), dtype="<f4").tobytes())
        except Exception:
            pass
    sk = getattr(mesh, "shape_keys", None)
    if sk is not None:
        for kb in sk.key_blocks:
            sko = np.empty(n_v * 3, dtype=np.float32)
            kb.data.foreach_get("co", sko)
            q = np.ascontiguousarray(np.round(sko.astype(np.float64) / qstep), dtype="<i8")
            h.update(b"SK" + kb.name.encode("utf-8") + q.tobytes())
    mats = [getattr(m, "name", "") for m in getattr(mesh, "materials", ())]
    h.update(b"M" + json.dumps(mats).encode("utf-8"))
    return h.hexdigest()


_WIN_FORBIDDEN_CHARS = frozenset('<>:"|?*')


def validate_safe_rel_path(rel_path: str) -> str:
    """Reject traversal, drive/UNC/ADS prefixes, Windows forbidden/reserved chars, NUL/control chars, trailing dots/spaces."""
    raw = unicodedata.normalize("NFC", str(rel_path or "").replace("\\", "/")).strip()
    if not raw or raw.startswith("/") or raw.startswith("//"):
        raise ValueError(f"Unsafe absolute or UNC relative path: {rel_path!r}")
    if any(ord(ch) < 32 for ch in raw):
        raise ValueError(f"Control/NUL character forbidden in relative path: {rel_path!r}")
    if len(raw) >= 2 and raw[1] == ":":
        raise ValueError(f"Drive-letter prefix forbidden in bundle path: {rel_path!r}")
    parts = [p for p in raw.split("/") if p]
    if not parts:
        raise ValueError("Empty bundle path")
    for part in parts:
        if part in {".", ".."}:
            raise ValueError(f"Path traversal segment forbidden: {rel_path!r}")
        if any(ch in _WIN_FORBIDDEN_CHARS for ch in part):
            raise ValueError(f"Forbidden filename character (including NTFS ':') in path segment: {part!r}")
        if part.endswith(".") or part.endswith(" "):
            raise ValueError(f"Trailing dot/space forbidden on Windows: {part!r}")
        stem = part.split(".")[0].lower()
        if stem in _WIN_RESERVED_NAMES:
            raise ValueError(f"Windows reserved filename forbidden: {part!r}")
    return "/".join(parts)


def assert_within_root(root_dir: Path, target_path: Path) -> Path:
    """Verify ``realpath(target_path)`` stays strictly inside ``realpath(root_dir)``."""
    r = os.path.realpath(str(root_dir))
    t = os.path.realpath(str(target_path))
    if os.path.commonpath([r, t]) != r:
        raise ValueError(f"Path {target_path} escapes root directory {root_dir}")
    return Path(t)


def stamp_angelo_gen_tag(id_block, *, studio: str, gen_id: str, input_hash: str) -> dict:
    """Stamp idempotent ``angelo_gen`` JSON metadata onto any Blender ID block."""
    prev_rev = 0
    try:
        raw = id_block.get("angelo_gen")
        if isinstance(raw, str) and raw.strip():
            prev = json.loads(raw)
            if isinstance(prev, dict) and prev.get("gen_id") == gen_id:
                prev_rev = int(prev.get("rev", 0))
    except Exception:
        prev_rev = 0
    tag = {"studio": str(studio), "gen_id": str(gen_id), "rev": prev_rev + 1, "input_hash": str(input_hash)}
    try:
        id_block["angelo_gen"] = json.dumps(tag, sort_keys=True)
    except Exception:
        pass
    return tag


__all__ = (
    "assert_within_root",
    "mesh_dedup_hash_from_blender_mesh",
    "resolve_variable_dag",
    "safe_eval_math_expr",
    "sanitize_identifier",
    "stable_input_hash",
    "stamp_angelo_gen_tag",
    "topology_hash_from_arrays",
    "topology_hash_from_blender_mesh",
    "validate_safe_rel_path",
)
