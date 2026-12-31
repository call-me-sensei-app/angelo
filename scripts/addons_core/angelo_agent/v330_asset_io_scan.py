# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python referenced-URI, glTF/GLB, and OBJ/MTL confinement scanner (NO_NUMPY_OK)."""

import json, os, re, struct  # noqa: E401
from pathlib import Path
from urllib.parse import unquote

from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_STRICT_DATA_URI_RE = re.compile(
    r"^data:[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+"
    r"(?:;[A-Za-z0-9._-]+=[A-Za-z0-9._-]+)*;base64,[A-Za-z0-9+/= \t\r\n]*$"
)
_LINE_CONT_RE = re.compile(r"\\[ \t\r]*\n")
_GLB_MAGIC, _GLB_CHUNK_JSON = b"glTF", 0x4E4F534A
_ACCESSOR_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
_COMPONENT_BYTES = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
_MESHOPT_EXTS = frozenset({"EXT_meshopt_compression", "KHR_meshopt_compression"})
_MTL_MAP_DIRECTIVES = frozenset({
    "map_kd", "map_ks", "map_ka", "map_bump", "map_ns", "map_d", "bump", "disp",
    "decal", "refl", "map_pr", "map_pm", "map_ps", "map_ke", "norm", "map_aat", "map_refl",
})
_MTL_OPT_UNCOND = {"-blendu": 1, "-blendv": 1, "-boost": 1, "-cc": 1, "-clamp": 1, "-imfchan": 1, "-texres": 1, "-type": 1, "-mm": 2, "-t": 3}
_MTL_OPT_FLOAT_VEC = frozenset({"-o", "-s"})


def _has_forbidden_ctrl(text):
    return any((ord(c) < 0x20 and c not in ("\t", "\r", "\n")) or ord(c) == 0x7F or c in ("\x85", "\u2028", "\u2029") for c in text)


def _is_float_token(tok):
    if "_" in tok: return False
    try: float(tok); return True
    except ValueError: return False


def _extract_mtl_texture_path(rest):
    """Strip MTL texture option flags matching Blender's obj_import_file_reader.cc exactly."""
    tokens, idx = rest.split(), 0
    n = len(tokens)
    while idx < n:
        low = tokens[idx].lower()
        if low == "-bm":
            idx += 1
            if idx < n and _is_float_token(tokens[idx]):
                idx += 1
        elif low in _MTL_OPT_UNCOND:
            idx += 1 + _MTL_OPT_UNCOND[low]
        elif low in _MTL_OPT_FLOAT_VEC:
            idx, consumed = idx + 1, 0
            while idx < n and consumed < 3 and _is_float_token(tokens[idx]):
                idx, consumed = idx + 1, consumed + 1
        else:
            break
    return " ".join(tokens[idx:]).strip() if idx < n else ""


def _iter_obj_mtl_lines(raw_text, kind):
    if _has_forbidden_ctrl(raw_text):
        raise RefusalError(f"Control character rejected in {kind}", code="READ_ONLY")
    for raw_line in _LINE_CONT_RE.sub(" ", raw_text).split("\n"):
        if raw_line.endswith("\r"):
            raw_line = raw_line[:-1]
        if "\r" in raw_line:
            raise RefusalError(f"Bare carriage return rejected in {kind}", code="READ_ONLY")
        yield raw_line


def _walk_and_check_segments(resolve_dir, confine_root, norm_rel, kind, raw_uri):
    cur = resolve_dir
    for part in Path(norm_rel).parts:
        if part in ("", "."):
            continue
        if part == "..":
            cur = cur.parent
            try: cur.relative_to(confine_root)
            except ValueError as exc:
                raise RefusalError(f"Referenced path in {kind} escapes asset directory: {raw_uri!r}", code="READ_ONLY") from exc
            continue
        cur = cur / part
        if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
            raise RefusalError(f"Referenced asset path traverses or targets a symlink: {raw_uri!r}", code="READ_ONLY")
    return cur


def _validate_ref_uri(raw_uri, resolve_dir, confine_root, *, allow_data_uri, kind, max_data_uri_bytes=32 * 1024 * 1024):
    """Validate a referenced URI/path against schemes, traversal, symlinks, and ``require_read_path``."""
    if not isinstance(raw_uri, str):
        raise RefusalError(f"Invalid non-string URI in {kind}", code="VALIDATION")
    if "\0" in raw_uri:
        raise RefusalError(f"NUL byte rejected in {kind}", code="READ_ONLY")
    stripped = raw_uri.strip()
    if not stripped:
        return None, False
    if stripped.lower().startswith("data:"):
        if not allow_data_uri:
            raise RefusalError(f"Embedded data: URI is not allowed in {kind}", code="READ_ONLY")
        if not (raw_uri.startswith("data:") and _STRICT_DATA_URI_RE.fullmatch(raw_uri)):
            raise RefusalError(f"Malformed or unsafe data: URI rejected in {kind}: {raw_uri!r}", code="READ_ONLY")
        prefix = raw_uri.split(";base64,", 1)[0]
        if ".." in prefix or prefix.count("/") != 1:
            raise RefusalError(f"Unsafe data: URI header rejected in {kind}: {raw_uri!r}", code="READ_ONLY")
        if len(raw_uri) > max_data_uri_bytes:
            raise RefusalError(f"Embedded data: URI in {kind} exceeds size limit", code="LIMIT_EXCEEDED")
        return None, True
    unquoted = unquote(stripped) if allow_data_uri else stripped
    if "\0" in unquoted or any(ord(c) < 32 or ord(c) == 127 or c in ("\x85", "\u2028", "\u2029") for c in unquoted):
        raise RefusalError(f"Control or NUL character rejected in {kind}: {raw_uri!r}", code="READ_ONLY")
    for cand in (stripped, unquoted):
        if "://" in cand or cand.startswith("//") or cand.startswith("\\\\") or _SCHEME_RE.match(cand):
            raise RefusalError(f"External URI scheme or drive prefix rejected in {kind}: {raw_uri!r}", code="READ_ONLY")
    norm_rel = unquoted.replace("\\", "/")
    if norm_rel.startswith("/") or os.path.isabs(unquoted) or Path(norm_rel).is_absolute():
        raise RefusalError(f"Absolute path rejected in {kind}: {raw_uri!r}", code="READ_ONLY")
    lexical = Path(os.path.abspath(str(_walk_and_check_segments(resolve_dir, confine_root, norm_rel, kind, raw_uri))))
    try: lexical.relative_to(confine_root)
    except ValueError as exc: raise RefusalError(f"Referenced path in {kind} escapes asset directory: {raw_uri!r}", code="READ_ONLY") from exc
    resolved_ref = require_read_path(lexical, forbid_symlinks=True)
    try: resolved_ref.relative_to(confine_root)
    except ValueError as exc: raise RefusalError(f"Resolved reference in {kind} escapes asset directory: {raw_uri!r}", code="READ_ONLY") from exc
    return resolved_ref, False


def _read_gltf_json(resolved, file_size, max_scan_bytes, max_binary_bytes):
    with open(resolved, "rb") as fh:
        head = fh.read(12)
        if head[:4] == _GLB_MAGIC:
            if len(head) < 12:
                raise RefusalError("Truncated GLB header", code="VALIDATION")
            _m, _v, total_len = struct.unpack("<4sII", head)
            if total_len > max_binary_bytes:
                raise RefusalError(f"GLB declared length exceeds {max_binary_bytes} bytes", code="LIMIT_EXCEEDED")
            chunk_hdr = fh.read(8)
            if len(chunk_hdr) < 8:
                raise RefusalError("Truncated GLB chunk header", code="VALIDATION")
            chunk_len, chunk_type = struct.unpack("<II", chunk_hdr)
            if chunk_type != _GLB_CHUNK_JSON:
                raise RefusalError("GLB missing leading JSON chunk", code="VALIDATION")
            if chunk_len > max_scan_bytes or 20 + chunk_len > file_size:
                raise RefusalError("GLB JSON chunk exceeds scan size bounds", code="LIMIT_EXCEEDED")
            raw_json = fh.read(chunk_len)
        else:
            if file_size > max_scan_bytes:
                raise RefusalError(f"glTF JSON file exceeds {max_scan_bytes} byte scan cap", code="LIMIT_EXCEEDED")
            raw_json = head + fh.read(max_scan_bytes - len(head) + 1)
            if len(raw_json) > max_scan_bytes:
                raise RefusalError(f"glTF JSON file exceeds {max_scan_bytes} byte scan cap", code="LIMIT_EXCEEDED")
    try:
        doc = json.loads(raw_json.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RefusalError(f"Invalid glTF JSON payload: {exc}", code="VALIDATION") from exc
    if not isinstance(doc, dict):
        raise RefusalError("glTF root JSON value must be an object", code="VALIDATION")
    return doc


def _check_gltf_budgets(doc, max_binary_bytes, max_vertices):
    buf_bytes, acc_counts, decoded_bytes = 0, [], 0
    if (buffers := doc.get("buffers")) is not None:
        if not isinstance(buffers, list):
            raise RefusalError("glTF 'buffers' must be a JSON array", code="VALIDATION")
        for entry in buffers:
            bl = entry.get("byteLength", 0) if isinstance(entry, dict) else -1
            if isinstance(bl, bool) or not isinstance(bl, int) or bl < 0:
                raise RefusalError(f"Invalid glTF buffer byteLength: {bl!r}", code="VALIDATION")
            buf_bytes += bl
            if buf_bytes > max_binary_bytes:
                raise RefusalError(f"glTF declared buffer bytes ({buf_bytes}) exceed {max_binary_bytes}", code="LIMIT_EXCEEDED")
    if (accessors := doc.get("accessors")) is not None:
        if not isinstance(accessors, list):
            raise RefusalError("glTF 'accessors' must be a JSON array", code="VALIDATION")
        for acc in accessors:
            cnt = acc.get("count", 0) if isinstance(acc, dict) else -1
            if isinstance(cnt, bool) or not isinstance(cnt, int) or cnt < 0:
                raise RefusalError(f"Invalid glTF accessor count: {cnt!r}", code="VALIDATION")
            if cnt > max_vertices * 12:
                raise RefusalError(f"glTF accessor count ({cnt}) exceeds vertex/index budget", code="LIMIT_EXCEEDED")
            acc_counts.append(cnt)
            decoded_bytes += cnt * _ACCESSOR_WIDTH.get(acc.get("type"), 0) * _COMPONENT_BYTES.get(acc.get("componentType"), 0)
            if decoded_bytes > max_binary_bytes * 4:
                raise RefusalError("glTF decoded accessor bytes exceed limit", code="LIMIT_EXCEEDED")
    for view in (doc.get("bufferViews") or ()) if isinstance(doc.get("bufferViews"), list) else ():
        for name, val in (view.get("extensions") or {}).items() if isinstance(view, dict) and isinstance(view.get("extensions"), dict) else ():
            if name in _MESHOPT_EXTS and isinstance(val, dict):
                mc, ms = val.get("count", 0), val.get("byteStride", 0)
                if isinstance(mc, int) and isinstance(ms, int) and mc >= 0 and ms >= 0:
                    decoded_bytes += mc * ms
                    if decoded_bytes > max_binary_bytes * 4:
                        raise RefusalError("glTF meshopt decoded bytes exceed limit", code="LIMIT_EXCEEDED")
    if isinstance(doc.get("meshes"), list) and acc_counts:
        pos_verts = 0
        for mesh in doc["meshes"]:
            for prim in (mesh.get("primitives") or ()) if isinstance(mesh, dict) else ():
                pidx = (prim.get("attributes") or {}).get("POSITION") if isinstance(prim, dict) and isinstance(prim.get("attributes"), dict) else None
                if isinstance(pidx, int) and not isinstance(pidx, bool) and 0 <= pidx < len(acc_counts):
                    pos_verts += acc_counts[pidx]
                    if pos_verts > max_vertices:
                        raise RefusalError(f"glTF declared mesh vertices ({pos_verts}) exceed max_vertices ({max_vertices})", code="LIMIT_EXCEEDED")


def _charge_ref_size(ref_path, state, max_binary_bytes):
    if ref_path not in state["sized"] and ref_path.is_file():
        state["sized"].add(ref_path)
        state["bytes"] += int(ref_path.stat().st_size)
        if state["bytes"] > max_binary_bytes:
            raise RefusalError(f"Referenced asset files exceed {max_binary_bytes} byte total limit", code="LIMIT_EXCEEDED")


def _scan_gltf(resolved, file_size, limits):
    doc = _read_gltf_json(resolved, file_size, limits["scan"], limits["binary"])
    _check_gltf_budgets(doc, limits["binary"], limits["max_vertices"])
    base_dir, refs, data_uris, size_state = resolved.parent, [], 0, {"sized": {resolved}, "bytes": file_size}
    for section in ("buffers", "images"):
        if (entries := doc.get(section)) is None: continue
        if not isinstance(entries, list):
            raise RefusalError(f"glTF '{section}' must be a JSON array", code="VALIDATION")
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("uri") is None: continue
            ref_path, is_data = _validate_ref_uri(entry["uri"], base_dir, base_dir, allow_data_uri=True, kind=f"glTF {section}", max_data_uri_bytes=limits["data_uri"])
            if is_data:
                data_uris += 1; size_state["bytes"] += len(entry["uri"])
                if size_state["bytes"] > limits["binary"]: raise RefusalError(f"Referenced asset data exceeds {limits['binary']} byte limit", code="LIMIT_EXCEEDED")
            elif ref_path is not None:
                _charge_ref_size(ref_path, size_state, limits["binary"]); refs.append(ref_path)
            if len(refs) + data_uris > limits["uris"]:
                raise RefusalError(f"glTF exceeds {limits['uris']} referenced URIs", code="LIMIT_EXCEEDED")
    return refs, data_uris


def _scan_mtl(mtl_path, confine_root, refs, size_state, limits):
    if not mtl_path.is_file():
        raise RefusalError(f"Referenced MTL file not found: {mtl_path.name!r}", code="READ_ONLY")
    if mtl_path.stat().st_size > limits["scan"]:
        raise RefusalError(f"Referenced MTL file exceeds {limits['scan']} byte scan cap", code="LIMIT_EXCEEDED")
    _charge_ref_size(mtl_path, size_state, limits["binary"])
    for raw_line in _iter_obj_mtl_lines(mtl_path.read_text(encoding="utf-8-sig", errors="replace"), f"MTL {mtl_path.name}"):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) < 2 or not (parts[0].lower() in _MTL_MAP_DIRECTIVES or parts[0].lower().startswith("map_")):
            continue
        tex_rel = _extract_mtl_texture_path(parts[1])
        cleaned = tex_rel.replace('"', "").strip()
        if not cleaned:
            continue
        if cleaned.startswith("-") and (len(cleaned.split()) > 1 or any(ch in cleaned for ch in ("/", "\\", "..", ":"))):
            raise RefusalError(f"Suspicious MTL option/path in {parts[0]}: {tex_rel!r}", code="READ_ONLY")
        ref_path, _ = _validate_ref_uri(cleaned, mtl_path.parent, confine_root, allow_data_uri=False, kind=f"MTL {parts[0]}", max_data_uri_bytes=limits["data_uri"])
        for alt in (cleaned.replace("_", " ") if "_" in cleaned else "", Path(cleaned.replace("\\", "/")).name):
            if alt and alt != cleaned:
                _validate_ref_uri(alt, mtl_path.parent, confine_root, allow_data_uri=False, kind=f"MTL {parts[0]}", max_data_uri_bytes=limits["data_uri"])
        if ref_path is not None:
            _charge_ref_size(ref_path, size_state, limits["binary"])
            refs.append(ref_path)
            if len(refs) > limits["uris"]:
                raise RefusalError(f"OBJ/MTL exceeds {limits['uris']} referenced files", code="LIMIT_EXCEEDED")


def _scan_obj_mtl_ref(cand_str, kind, base_dir, visited_mtls, refs, size_state, limits):
    mtl_path, _ = _validate_ref_uri(cand_str, base_dir, base_dir, allow_data_uri=False, kind=kind, max_data_uri_bytes=limits["data_uri"])
    if mtl_path is None or not mtl_path.is_file():
        raise RefusalError(f"OBJ MTL file missing or invalid: {cand_str!r}", code="READ_ONLY")
    if mtl_path not in visited_mtls:
        visited_mtls.add(mtl_path); refs.append(mtl_path)
        if len(refs) > limits["uris"]:
            raise RefusalError(f"OBJ exceeds {limits['uris']} referenced files", code="LIMIT_EXCEEDED")
        _scan_mtl(mtl_path, base_dir, refs, size_state, limits)


def _scan_obj(resolved, file_size, limits):
    if file_size > limits["scan"]:
        raise RefusalError(f"OBJ file exceeds {limits['scan']} byte scan cap", code="LIMIT_EXCEEDED")
    base_dir, refs, visited_mtls, size_state = resolved.parent, [], set(), {"sized": {resolved}, "bytes": file_size}
    for raw_line in _iter_obj_mtl_lines(resolved.read_text(encoding="utf-8-sig", errors="replace"), f"OBJ {resolved.name}"):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) < 2 or parts[0].lower() != "mtllib":
            continue
        rest, cleaned_rest = parts[1].strip(), parts[1].replace('"', "").strip()
        if not cleaned_rest:
            raise RefusalError("Empty mtllib reference in OBJ", code="READ_ONLY")
        direct = base_dir / cleaned_rest.replace("\\", "/")
        tokens = [t for t in (tok.replace('"', "").strip() for tok in rest.split()) if t]
        for cand_str in (tokens if (len(tokens) > 1 and not os.path.lexists(str(direct))) else [cleaned_rest]):
            _scan_obj_mtl_ref(cand_str, "OBJ mtllib", base_dir, visited_mtls, refs, size_state, limits)
    if os.path.lexists(str(sibling_mtl := resolved.with_suffix(".mtl"))):
        _scan_obj_mtl_ref(sibling_mtl.name, "OBJ default mtllib", base_dir, visited_mtls, refs, size_state, limits)
    return refs, 0


def scan_asset_file(resolved, canon_fmt, file_size, limits):
    return _scan_gltf(resolved, file_size, limits) if canon_fmt in {"GLTF", "VRM", "VRMA"} else (
        _scan_obj(resolved, file_size, limits) if canon_fmt == "OBJ" else ([], 0)
    )
