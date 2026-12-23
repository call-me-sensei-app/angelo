# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Strict Khronos glTF 2.0 binary/JSON conformance validator (NO_NUMPY_OK, zero bpy).

Separates hard Khronos glTF 2.0 specification errors (``spec_errors``) from game-engine profile
advisories (``profile_warnings``). Builds on ``gltf_checks`` and ``vrm_glb_io`` while strictly:
- Scanning ONLY typed float accessor buffers for NaN/Inf (never scanning raw PNG/JPEG/binary bytes);
- Validating ``POSITION`` and animation input float32 ``min``/``max`` extrema;
- Checking sparse accessor indices and buffer/bufferView bounds;
- Verifying ``JOINTS_n``/``WEIGHTS_n`` pairing and normalized integer weight sums (255 / 65535);
- Checking ``TANGENT`` ``w = +-1`` and unit rotation quaternions while skipping ``CUBICSPLINE``
  in-tangent and out-tangent tuples;
- Detecting node-hierarchy cycles.
"""

import json
import math
import os
from pathlib import Path
import struct

from . import gltf_checks
from .v300_path_guard import require_read_path
from .v330_asset_io_scan import _validate_ref_uri
from .vrm_glb_io import CHUNK_BIN, CHUNK_JSON, GLB_MAGIC, GLB_VERSION, TYPE_COMPONENTS

_COMP_FMT = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_COMP_SZ = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
_NORM_DIV = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


def _err(code, path, message):
    return {"code": code, "path": path, "message": message}


def load_gltf_or_glb(filepath, *, enforce_path_guard=True):
    """Load a ``.glb`` or ``.gltf`` file, returning ``(doc, buffers_list, is_glb, container_errors)``."""
    if enforce_path_guard:
        resolved = require_read_path(filepath, forbid_symlinks=True)
        path = str(resolved)
    else:
        path = os.path.abspath(os.path.expanduser(str(filepath)))
    if not os.path.isfile(path):
        raise FileNotFoundError(f"glTF/GLB file not found: {path}")
    if os.path.getsize(path) > gltf_checks.MAX_DECODED:
        return None, [], False, [_err("FILE_TOO_LARGE", "/", "File exceeds decoded size budget")]
    with open(path, "rb") as f:
        raw = f.read()
    errors = []

    if len(raw) >= 4 and raw[:4] == GLB_MAGIC:
        if len(raw) < 20:
            errors.append(_err("GLB_TRUNCATED", "/", "GLB file shorter than 20 bytes"))
            return None, [], True, errors
        ver, total_len = struct.unpack_from("<II", raw, 4)
        if ver != GLB_VERSION:
            errors.append(_err("GLB_VERSION", "/header", f"GLB version must be 2, got {ver}"))
        if total_len != len(raw):
            errors.append(_err("GLB_LENGTH_MISMATCH", "/header", f"Header length {total_len} != file size {len(raw)}"))
        if (len(raw) % 4) != 0:
            errors.append(_err("GLB_UNALIGNED", "/header", "GLB file length must be a multiple of 4"))

        off, doc, bin_bytes, idx = 12, None, b"", 0
        while off < min(total_len, len(raw)):
            if off + 8 > len(raw):
                errors.append(_err("GLB_CHUNK_TRUNCATED", f"/chunks[{idx}]", "Truncated chunk header"))
                break
            clen, ctype = struct.unpack_from("<I4s", raw, off)
            off += 8
            if (clen % 4) != 0 or off + clen > len(raw):
                errors.append(_err("GLB_CHUNK_BOUNDS", f"/chunks[{idx}]", f"Invalid chunk length {clen}"))
                break
            payload = raw[off:off + clen]
            off += clen
            if idx == 0 and ctype != CHUNK_JSON:
                errors.append(_err("GLB_FIRST_CHUNK", "/chunks[0]", "First GLB chunk must be JSON"))
            if ctype == CHUNK_JSON:
                if doc is not None:
                    errors.append(_err("GLB_DUP_JSON", f"/chunks[{idx}]", "Duplicate JSON chunk"))
                else:
                    # Reject non-space trailing padding inside JSON chunk (spec requires 0x20).
                    stripped = payload.rstrip(b" ")
                    if stripped.endswith(b"\x00"):
                        errors.append(_err("GLB_JSON_PADDING", "/chunks[0]", "JSON chunk must be padded with 0x20 spaces, not NUL"))
                        stripped = stripped.rstrip(b"\x00 ")
                    try:
                        def _bad_const(tok):
                            raise ValueError(f"Non-standard JSON token {tok!r}")
                        doc = json.loads(stripped.decode("utf-8"), parse_constant=_bad_const)
                    except Exception as exc:
                        errors.append(_err("JSON_INVALID", "/chunks[0]", f"Invalid JSON: {exc}"))
            elif ctype == CHUNK_BIN:
                bin_bytes = payload
            idx += 1
        buffers = [bin_bytes] if doc and doc.get("buffers") else []
        if doc and len(doc.get("buffers") or ()) > 1:
            base_dir = os.path.dirname(path)
            for bi in range(1, len(doc["buffers"])):
                buffers.append(_resolve_buffer(doc["buffers"][bi], base_dir, errors, bi, enforce_path_guard=enforce_path_guard))
        return doc, buffers, True, errors

    # Plain .gltf JSON file.
    try:
        def _bad_const(tok):
            raise ValueError(f"Non-standard JSON token {tok!r}")
        doc = json.loads(raw.decode("utf-8"), parse_constant=_bad_const)
    except Exception as exc:
        errors.append(_err("JSON_INVALID", "/", f"Invalid glTF JSON: {exc}"))
        return None, [], False, errors
    base_dir = os.path.dirname(path)
    buffers = [_resolve_buffer(b, base_dir, errors, i, enforce_path_guard=enforce_path_guard) for i, b in enumerate(doc.get("buffers") or ())]
    return doc, buffers, False, errors


def _resolve_buffer(buf_obj, base_dir, errors, idx, *, enforce_path_guard=True):
    uri = buf_obj.get("uri")
    if not uri:
        errors.append(_err("BUFFER_MISSING_URI", f"/buffers/{idx}", "External glTF buffer has no uri"))
        return b""
    root_dir = Path(base_dir).resolve()
    try:
        resolved_ref, is_data = _validate_ref_uri(uri, root_dir, root_dir, allow_data_uri=True, kind=f"glTF buffer[{idx}]")
        if not is_data and enforce_path_guard and resolved_ref is not None:
            resolved_ref = require_read_path(resolved_ref, forbid_symlinks=True)
    except Exception as exc:
        errors.append(_err("BUFFER_URI_REFUSED", f"/buffers/{idx}", str(exc)))
        return b""
    if is_data:
        try:
            payload = gltf_checks.data_payload(uri, f"buffer[{idx}]")
            if len(payload) > gltf_checks.MAX_DECODED:
                errors.append(_err("BUFFER_TOO_LARGE", f"/buffers/{idx}", "Data URI buffer exceeds size budget"))
                return b""
            return payload
        except gltf_checks.Refused as exc:
            errors.append(_err("BUFFER_DATA_URI", f"/buffers/{idx}", str(exc)))
            return b""
    if resolved_ref is None or not resolved_ref.is_file():
        errors.append(_err("BUFFER_URI_NOT_FOUND", f"/buffers/{idx}", f"Referenced buffer missing: {uri}"))
        return b""
    if resolved_ref.stat().st_size > gltf_checks.MAX_DECODED:
        errors.append(_err("BUFFER_TOO_LARGE", f"/buffers/{idx}", "External buffer exceeds size budget"))
        return b""
    with open(resolved_ref, "rb") as f:
        return f.read()


def read_accessor_values(doc, buffers, acc_idx, errors=None):
    """Decode typed accessor values (respecting byteStride & sparse overrides) or return None on bounds error."""
    accs = doc.get("accessors") or ()
    bvs = doc.get("bufferViews") or ()
    if not (0 <= acc_idx < len(accs)):
        return None
    acc = accs[acc_idx]
    ctype = acc.get("componentType")
    atype = acc.get("type")
    count = acc.get("count")
    if ctype not in _COMP_FMT or atype not in TYPE_COMPONENTS or not isinstance(count, int) or count < 0:
        if errors is not None:
            errors.append(_err("ACCESSOR_INVALID", f"/accessors/{acc_idx}", "Malformed componentType/type/count"))
        return None
    width = TYPE_COMPONENTS[atype]
    csz = _COMP_SZ[ctype]
    elem_bytes = width * csz
    fmt = "<" + (_COMP_FMT[ctype] * width)

    if "bufferView" in acc:
        bv_idx = acc["bufferView"]
        if not isinstance(bv_idx, int) or not (0 <= bv_idx < len(bvs)):
            if errors is not None:
                errors.append(_err("ACCESSOR_BV_OOB", f"/accessors/{acc_idx}", "bufferView index out of range"))
            return None
        bv = bvs[bv_idx]
        b_idx = bv.get("buffer", -1)
        if not isinstance(b_idx, int) or not (0 <= b_idx < len(buffers)):
            if errors is not None:
                errors.append(_err("BV_BUFFER_OOB", f"/bufferViews/{bv_idx}", "buffer index out of range"))
            return None
        buf = buffers[b_idx]
        bv_off = int(bv.get("byteOffset", 0))
        bv_len = int(bv.get("byteLength", 0))
        acc_off = int(acc.get("byteOffset", 0))
        stride = int(bv.get("byteStride") or elem_bytes)
        if bv_off < 0 or bv_len < 0 or bv_off + bv_len > len(buf):
            if errors is not None:
                errors.append(_err("BV_OUT_OF_BOUNDS", f"/bufferViews/{bv_idx}", "bufferView exceeds buffer size"))
            return None
        if acc_off < 0 or (acc_off % csz) != 0:
            if errors is not None:
                errors.append(_err("ACCESSOR_ALIGNMENT", f"/accessors/{acc_idx}", "byteOffset not aligned to componentType"))
            return None
        needed = 0 if count == 0 else (acc_off + (count - 1) * stride + elem_bytes)
        if needed > bv_len:
            if errors is not None:
                errors.append(_err("ACCESSOR_OUT_OF_BOUNDS", f"/accessors/{acc_idx}", "Accessor exceeds bufferView byteLength"))
            return None
        base = bv_off + acc_off
        if stride == elem_bytes:
            vals = list(struct.iter_unpack(fmt, memoryview(buf)[base:base + count * elem_bytes]))
        else:
            vals = [struct.unpack_from(fmt, buf, base + i * stride) for i in range(count)]
    else:
        zero = 0.0 if ctype == 5126 else 0
        vals = [(zero,) * width for _ in range(count)]

    sparse = acc.get("sparse")
    if isinstance(sparse, dict):
        sc = int(sparse.get("count", 0))
        if sc < 0 or sc > count:
            if errors is not None:
                errors.append(_err("SPARSE_COUNT_OOB", f"/accessors/{acc_idx}/sparse", f"Sparse count {sc} > accessor count {count}"))
            return vals
        if sc > 0:
            ind, val_d = sparse.get("indices") or {}, sparse.get("values") or {}
            ibv_i, vbv_i = ind.get("bufferView", -1), val_d.get("bufferView", -1)
            ict = ind.get("componentType")
            if ict not in (5121, 5123, 5125) or not (0 <= ibv_i < len(bvs)) or not (0 <= vbv_i < len(bvs)):
                if errors is not None:
                    errors.append(_err("SPARSE_INVALID", f"/accessors/{acc_idx}/sparse", "Invalid sparse indices/values descriptor"))
                return vals
            ibv, vbv = bvs[ibv_i], bvs[vbv_i]
            ib_idx, vb_idx = ibv.get("buffer", -1), vbv.get("buffer", -1)
            if not (0 <= ib_idx < len(buffers)) or not (0 <= vb_idx < len(buffers)):
                if errors is not None:
                    errors.append(_err("SPARSE_OOB", f"/accessors/{acc_idx}/sparse", "Sparse buffer index out of range"))
                return vals
            ibuf, vbuf = buffers[ib_idx], buffers[vb_idx]
            i_acc_off = int(ind.get("byteOffset", 0))
            v_acc_off = int(val_d.get("byteOffset", 0))
            ibv_off, ibv_len = int(ibv.get("byteOffset", 0)), int(ibv.get("byteLength", 0))
            vbv_off, vbv_len = int(vbv.get("byteOffset", 0)), int(vbv.get("byteLength", 0))
            isz = _COMP_SZ[ict]
            ifmt = "<" + _COMP_FMT[ict]
            if (i_acc_off < 0 or v_acc_off < 0 or (i_acc_off % isz) != 0 or (v_acc_off % csz) != 0
                    or i_acc_off + sc * isz > ibv_len or v_acc_off + sc * elem_bytes > vbv_len
                    or ibv_off + ibv_len > len(ibuf) or vbv_off + vbv_len > len(vbuf)):
                if errors is not None:
                    errors.append(_err("SPARSE_OOB", f"/accessors/{acc_idx}/sparse", "Sparse slice exceeds bufferView bounds or alignment"))
                return vals
            ioff, voff = ibv_off + i_acc_off, vbv_off + v_acc_off
            prev_idx = -1
            for k in range(sc):
                idx_v = struct.unpack_from(ifmt, ibuf, ioff + k * isz)[0]
                if idx_v >= count or idx_v <= prev_idx:
                    if errors is not None:
                        errors.append(_err("SPARSE_INDEX_OOB", f"/accessors/{acc_idx}/sparse", f"Sparse index {idx_v} out of range or unsorted"))
                    break
                prev_idx = idx_v
                vals[idx_v] = struct.unpack_from(fmt, vbuf, voff + k * elem_bytes)
    return vals


def _check_node_dag(doc, errors):
    """Iterative 3-color DFS cycle detector (immune to Python recursion limits on deep hierarchies)."""
    nodes = doc.get("nodes") or ()
    n = len(nodes)
    state = [0] * n
    for start in range(n):
        if state[start] != 0:
            continue
        stack = [(start, 0)]
        state[start] = 1
        while stack:
            ni, ci = stack[-1]
            children = nodes[ni].get("children") or ()
            if ci >= len(children):
                state[ni] = 2
                stack.pop()
                continue
            stack[-1] = (ni, ci + 1)
            ch = children[ci]
            if not isinstance(ch, int) or not (0 <= ch < n):
                errors.append(_err("NODE_CHILD_OOB", f"/nodes/{ni}", f"Child node index {ch} out of range"))
            elif state[ch] == 1:
                errors.append(_err("NODE_CYCLE", f"/nodes/{ni}", f"Cycle detected involving node {ch}"))
            elif state[ch] == 0:
                state[ch] = 1
                stack.append((ch, 0))


def _early_fail(filepath, is_glb, profile, spec_errors, profile_warnings):
    return {
        "filepath": os.path.abspath(filepath),
        "format": "GLB" if is_glb else "GLTF",
        "profile": str(profile or "GAME_STANDARD").upper(),
        "valid_spec": False,
        "profile_clean": False,
        "spec_errors": spec_errors,
        "profile_warnings": profile_warnings,
        "stats": {},
    }


def validate_gltf_file(filepath, *, profile="GAME_STANDARD", enforce_path_guard=True):
    """Validate a ``.glb`` or ``.gltf`` file against Khronos glTF 2.0 spec & game-engine profile."""
    doc, buffers, is_glb, spec_errors = load_gltf_or_glb(filepath, enforce_path_guard=enforce_path_guard)
    profile_warnings = []
    if not isinstance(doc, dict):
        return _early_fail(filepath, is_glb, profile, spec_errors, profile_warnings)

    ver = str((doc.get("asset") or {}).get("version") or "")
    if not ver.startswith("2."):
        spec_errors.append(_err("ASSET_VERSION", "/asset/version", f"asset.version must be '2.x', got {ver!r}"))

    try:
        total_decoded = gltf_checks.decoded_size(doc)
    except gltf_checks.Refused as exc:
        spec_errors.append(_err("DECODED_LIMIT", "/", str(exc)))
        return _early_fail(filepath, is_glb, profile, spec_errors, profile_warnings)
    if total_decoded > 256 * 1024 * 1024 or sum(int(a.get("count", 0)) for a in (doc.get("accessors") or ()) if isinstance(a.get("count"), int)) > 8_000_000:
        spec_errors.append(_err("DECODED_LIMIT", "/accessors", "Accessor element count exceeds safe inspection budget"))
        return _early_fail(filepath, is_glb, profile, spec_errors, profile_warnings)

    _check_node_dag(doc, spec_errors)

    # Validate node TRS rotations (unit quaternions).
    for ni, node in enumerate(doc.get("nodes") or ()):
        rot = node.get("rotation")
        if rot is not None:
            if not (isinstance(rot, list) and len(rot) == 4 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in rot)):
                spec_errors.append(_err("NODE_ROTATION_INVALID", f"/nodes/{ni}/rotation", "Invalid quaternion"))
            else:
                norm = math.sqrt(sum(float(x) * float(x) for x in rot))
                if abs(norm - 1.0) > 1e-3:
                    spec_errors.append(_err("NODE_QUAT_NONUNIT", f"/nodes/{ni}/rotation", f"Quaternion norm {norm:.5f} != 1.0"))

    # Decode & verify all accessors (typed-numeric-only NaN/Inf check!).
    accs = doc.get("accessors") or ()
    acc_cache = {}
    for ai, acc in enumerate(accs):
        vals = read_accessor_values(doc, buffers, ai, errors=spec_errors)
        acc_cache[ai] = vals
        if vals is None:
            continue
        if acc.get("componentType") == 5126:
            bad_nan = False
            for tup in vals:
                for x in tup:
                    if not math.isfinite(x):
                        bad_nan = True
                        break
                if bad_nan:
                    break
            if bad_nan:
                spec_errors.append(_err("ACCESSOR_NONFINITE", f"/accessors/{ai}", "Float accessor contains NaN or Inf"))

    # Check mesh primitives: POSITION extrema, JOINTS_n/WEIGHTS_n pairing & sums, TANGENT w=+-1.
    total_tris = 0
    max_joint_sets = 0
    for mi, mesh in enumerate(doc.get("meshes") or ()):
        for pi, prim in enumerate(mesh.get("primitives") or ()):
            attrs = prim.get("attributes") or {}
            is_draco = isinstance((prim.get("extensions") or {}).get("KHR_draco_mesh_compression"), dict)
            if "POSITION" not in attrs:
                spec_errors.append(_err("PRIM_NO_POSITION", f"/meshes/{mi}/primitives/{pi}", "Missing POSITION attribute"))
            else:
                p_ai = attrs["POSITION"]
                p_acc = accs[p_ai] if (isinstance(p_ai, int) and 0 <= p_ai < len(accs)) else None
                p_vals = None if is_draco else acc_cache.get(p_ai)
                if p_acc is None or (not is_draco and p_vals is None):
                    spec_errors.append(_err("PRIM_POS_INVALID", f"/meshes/{mi}/primitives/{pi}", "Invalid POSITION accessor"))
                else:
                    p_min, p_max = p_acc.get("min"), p_acc.get("max")
                    if not (isinstance(p_min, list) and isinstance(p_max, list) and len(p_min) >= 3 and len(p_max) >= 3
                            and all(isinstance(x, (int, float)) and math.isfinite(x) for x in p_min[:3] + p_max[:3])):
                        spec_errors.append(_err("POS_MISSING_MINMAX", f"/accessors/{p_ai}", "POSITION accessor missing valid 3D min/max"))
                    elif p_vals:
                        mn = [min(v[c] for v in p_vals) for c in range(3)]
                        mx = [max(v[c] for v in p_vals) for c in range(3)]
                        if any(abs(mn[c] - float(p_min[c])) > 1e-4 or abs(mx[c] - float(p_max[c])) > 1e-4 for c in range(3)):
                            spec_errors.append(_err("POS_MINMAX_MISMATCH", f"/accessors/{p_ai}", "POSITION min/max does not match buffer extrema"))
                if "indices" in prim and isinstance(prim["indices"], int) and 0 <= prim["indices"] < len(accs):
                    total_tris += int(accs[prim["indices"]].get("count", 0)) // 3
                elif p_acc is not None:
                    total_tris += int(p_acc.get("count", 0)) // 3
            if is_draco:
                continue

            # TANGENT w = +-1 check.
            if "TANGENT" in attrs:
                t_vals = acc_cache.get(attrs["TANGENT"])
                if t_vals and any(abs(abs(v[3]) - 1.0) > 1e-3 for v in t_vals):
                    spec_errors.append(_err("TANGENT_W_INVALID", f"/meshes/{mi}/primitives/{pi}", "TANGENT.w must be +1 or -1"))

            # JOINTS_n / WEIGHTS_n pairing, componentType/normalized checks & exact weight sum across ALL sets.
            j_sets = sorted(int(k.split("_")[1]) for k in attrs if k.startswith("JOINTS_") and k.split("_")[1].isdigit())
            w_sets = sorted(int(k.split("_")[1]) for k in attrs if k.startswith("WEIGHTS_") and k.split("_")[1].isdigit())
            if j_sets != w_sets:
                spec_errors.append(_err("SKIN_PAIR_MISMATCH", f"/meshes/{mi}/primitives/{pi}", f"JOINTS sets {j_sets} != WEIGHTS sets {w_sets}"))
            max_joint_sets = max(max_joint_sets, len(w_sets))
            if w_sets:
                per_set_norm = []
                all_int_same = len(w_sets) == 1
                int_target = None
                for ws in w_sets:
                    w_ai = attrs[f"WEIGHTS_{ws}"]
                    w_acc = accs[w_ai] if (isinstance(w_ai, int) and 0 <= w_ai < len(accs)) else None
                    w_vals = acc_cache.get(w_ai)
                    if not w_acc or not w_vals:
                        continue
                    ct = w_acc["componentType"]
                    if ct not in (5126, 5121, 5123):
                        spec_errors.append(_err("WEIGHTS_TYPE_INVALID", f"/accessors/{w_ai}", f"WEIGHTS_{ws} invalid componentType {ct}"))
                        continue
                    if ct in (5121, 5123) and not bool(w_acc.get("normalized")):
                        spec_errors.append(_err("WEIGHTS_NOT_NORMALIZED", f"/accessors/{w_ai}", f"Integer WEIGHTS_{ws} must set normalized=true"))
                        continue
                    if ct == 5126:
                        per_set_norm.append(([sum(v) for v in w_vals], 5e-3, w_ai))
                        all_int_same = False
                    else:
                        div = _NORM_DIV[ct]
                        per_set_norm.append(([sum(v) / div for v in w_vals], 1e-4, w_ai))
                        if all_int_same:
                            int_target = (int(div), w_vals, w_ai)
                if all_int_same and int_target is not None:
                    tsum, wv, w_ai = int_target
                    bad_w = sum(1 for v in wv if sum(v) != tsum)
                    if bad_w > 0:
                        spec_errors.append(_err("WEIGHTS_SUM_INVALID", f"/accessors/{w_ai}", f"{bad_w} vertices have integer WEIGHTS_0 sum != {tsum}"))
                elif per_set_norm:
                    nv_w = min(len(x[0]) for x in per_set_norm)
                    bad_w = sum(1 for vi in range(nv_w) if abs(sum(x[0][vi] for x in per_set_norm) - 1.0) > 5e-3)
                    if bad_w > 0:
                        spec_errors.append(_err("WEIGHTS_SUM_INVALID", f"/meshes/{mi}/primitives/{pi}", f"{bad_w} vertices have combined WEIGHTS sum != 1.0"))

    # Animation samplers: check input min/max and rotation unit quaternions (skipping CUBICSPLINE tangents!).
    for ani, anim in enumerate(doc.get("animations") or ()):
        samplers = anim.get("samplers") or ()
        for si, samp in enumerate(samplers):
            in_ai = samp.get("input")
            if isinstance(in_ai, int) and 0 <= in_ai < len(accs):
                if "min" not in accs[in_ai] or "max" not in accs[in_ai]:
                    spec_errors.append(_err("ANIM_INPUT_MINMAX", f"/accessors/{in_ai}", "Animation input missing min/max"))
        for ci, ch in enumerate(anim.get("channels") or ()):
            tgt = ch.get("target") or {}
            if tgt.get("path") == "rotation":
                si = ch.get("sampler", -1)
                if 0 <= si < len(samplers):
                    samp = samplers[si]
                    interp = str(samp.get("interpolation") or "LINEAR").upper()
                    out_ai = samp.get("output")
                    vals = acc_cache.get(out_ai)
                    out_acc = accs[out_ai] if (isinstance(out_ai, int) and 0 <= out_ai < len(accs)) else None
                    if vals and out_acc is not None:
                        ct = out_acc.get("componentType")
                        div = _NORM_DIV.get(ct) if (ct in _NORM_DIV and out_acc.get("normalized")) else None
                        # For CUBICSPLINE, triplets are (inTangent, value, outTangent): ONLY validate value (index 1 mod 3)!
                        step = 3 if interp == "CUBICSPLINE" else 1
                        start = 1 if interp == "CUBICSPLINE" else 0
                        bad_q = 0
                        for k in range(start, len(vals), step):
                            q = vals[k]
                            if div is not None:
                                q = tuple(max(-1.0, float(c) / div) for c in q)
                            norm = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
                            if abs(norm - 1.0) > 2e-2 if div is not None else abs(norm - 1.0) > 2e-3:
                                bad_q += 1
                        if bad_q > 0:
                            spec_errors.append(_err(
                                "ANIM_QUAT_NONUNIT", f"/animations/{ani}/channels/{ci}",
                                f"{bad_q} rotation keyframes are not unit quaternions",
                            ))

    # Profile warnings (strictly separate from Khronos spec errors!).
    prof = str(profile or "GAME_STANDARD").upper()
    if prof != "SPEC_ONLY":
        if max_joint_sets > 1:
            profile_warnings.append(_err("PROFILE_SKIN_SETS", "/meshes", f"Uses {max_joint_sets * 4} bone influences (>4 game limit)"))
        tri_limit = {"MOBILE_WEB": 50000, "VRCHAT_AVATAR": 70000, "GAME_STANDARD": 250000}.get(prof, 250000)
        if total_tris > tri_limit:
            profile_warnings.append(_err("PROFILE_TRI_BUDGET", "/meshes", f"Triangle count {total_tris} exceeds {prof} budget ({tri_limit})"))
        mat_limit = {"MOBILE_WEB": 8, "VRCHAT_AVATAR": 8, "GAME_STANDARD": 32}.get(prof, 32)
        if len(doc.get("materials") or ()) > mat_limit:
            profile_warnings.append(_err("PROFILE_MAT_BUDGET", "/materials", f"Material count exceeds {prof} budget ({mat_limit})"))

    return {
        "filepath": os.path.abspath(filepath),
        "format": "GLB" if is_glb else "GLTF",
        "profile": prof,
        "valid_spec": len(spec_errors) == 0,
        "profile_clean": len(spec_errors) == 0 and len(profile_warnings) == 0,
        "spec_errors": spec_errors,
        "profile_warnings": profile_warnings,
        "stats": {
            "meshes": len(doc.get("meshes") or ()),
            "triangles": int(total_tris),
            "nodes": len(doc.get("nodes") or ()),
            "accessors": len(accs),
            "animations": len(doc.get("animations") or ()),
            "materials": len(doc.get("materials") or ()),
            "images": len(doc.get("images") or ()),
            "skins": len(doc.get("skins") or ()),
        },
    }
