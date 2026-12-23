# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe mechanical Khronos glTF 2.0 sanitizer & scene-program verb handler (NO_NUMPY_OK).

Performs ONLY deterministic, spec-safe mechanical repairs and writes atomically to a NEW file
(never mutating the input file in place):
- Recomputes exact float32 ``min`` / ``max`` on ``POSITION`` and animation input accessors;
- Normalizes finite non-zero node and animation rotation quaternions (skipping ``CUBICSPLINE``
  in/out tangents; refusing zero/NaN quaternions instead of fabricating orientations);
- Normalizes finite positive ``WEIGHTS_0`` float sums to 1.0 or uint8/uint16 sums to 255/65535
  via largest-remainder rounding;
- Re-emits a 4-byte-aligned GLB (0x20 JSON padding, 0x00 BIN padding) and verifies via
  ``validate_gltf_file``.
"""

import math
import os
import struct
import tempfile

from .gltf_conformance import load_gltf_or_glb, read_accessor_values, validate_gltf_file
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path
from .vrm_glb_io import TYPE_COMPONENTS, append_buffer_view, build_glb

_COMP_FMT = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_COMP_SZ = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}


def _largest_remainder_int_weights(raw_tuple, target_sum):
    s = sum(max(0.0, float(x)) for x in raw_tuple)
    if s <= 0.0:
        return None
    scaled = [(max(0.0, float(x)) / s) * float(target_sum) for x in raw_tuple]
    floors = [int(math.floor(v)) for v in scaled]
    rem = int(target_sum) - sum(floors)
    order = sorted(range(len(scaled)), key=lambda i: (scaled[i] - floors[i]), reverse=True)
    for k in range(max(0, rem)):
        floors[order[k % len(order)]] += 1
    return tuple(floors)


def _write_accessor_values(doc, bin_buf, acc_idx, values):
    acc = doc["accessors"][acc_idx]
    ctype = acc["componentType"]
    width = TYPE_COMPONENTS[acc["type"]]
    csz = _COMP_SZ[ctype]
    elem_bytes = width * csz
    fmt = "<" + (_COMP_FMT[ctype] * width)
    # If accessor is sparse or viewless, materialize cleanly into a fresh dense bufferView and drop sparse.
    if acc.get("sparse") or "bufferView" not in acc:
        payload = bytearray(len(values) * elem_bytes)
        for i, tup in enumerate(values):
            struct.pack_into(fmt, payload, i * elem_bytes, *tup)
        bv_idx = append_buffer_view(doc, bin_buf, bytes(payload))
        acc["bufferView"] = bv_idx
        acc["byteOffset"] = 0
        acc.pop("sparse", None)
        return
    bv = doc["bufferViews"][acc["bufferView"]]
    stride = int(bv.get("byteStride") or elem_bytes)
    base = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    for i, tup in enumerate(values):
        struct.pack_into(fmt, bin_buf, base + i * stride, *tup)


def sanitize_glb_file(input_path, output_path, *, profile="GAME_STANDARD", enforce_path_guard=True):
    """Apply safe mechanical glTF 2.0 repairs to ``input_path`` and write atomically to ``output_path``."""
    if enforce_path_guard:
        src = str(require_read_path(input_path, forbid_symlinks=True))
        dst = str(require_write_path(output_path, forbid_symlinks=True))
    else:
        src = os.path.abspath(os.path.expanduser(str(input_path)))
        dst = os.path.abspath(os.path.expanduser(str(output_path)))
    if not dst.lower().endswith(".glb"):
        raise ValueError("sanitize_glb_file requires output_path ending with '.glb'")
    if os.path.realpath(src) == os.path.realpath(dst) or (os.path.exists(dst) and os.path.samefile(src, dst)):
        raise ValueError("sanitize_glb_file refuses to overwrite input file in place; pass a new output_path")
    doc, buffers, is_glb, c_errs = load_gltf_or_glb(src, enforce_path_guard=enforce_path_guard)
    if doc is None or not is_glb or len(buffers) != 1:
        raise ValueError(f"Mechanical sanitizer requires a single-buffer GLB 2.0 input (errors={c_errs})")

    bin_buf = bytearray(buffers[0])
    repairs = {"minmax_fixed": 0, "node_quats_normalized": 0, "anim_quats_normalized": 0, "weights_normalized": 0}
    accs = doc.get("accessors") or ()

    # 1. Normalize finite nonzero node rotation quaternions.
    for ni, node in enumerate(doc.get("nodes") or ()):
        rot = node.get("rotation")
        if isinstance(rot, list) and len(rot) == 4:
            if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in rot):
                raise ValueError(f"Cannot mechanically sanitize non-finite quaternion at /nodes/{ni}/rotation")
            n = math.sqrt(sum(float(x) * float(x) for x in rot))
            if n < 1e-8:
                raise ValueError(f"Cannot mechanically sanitize zero quaternion at /nodes/{ni}/rotation")
            if abs(n - 1.0) > 1e-6:
                node["rotation"] = [float(x) / n for x in rot]
                repairs["node_quats_normalized"] += 1

    # 2. Recompute exact float32 min/max on POSITION and normalize WEIGHTS_0.
    pos_accs = set()
    for mesh in doc.get("meshes") or ():
        for prim in mesh.get("primitives") or ():
            attrs = prim.get("attributes") or {}
            if isinstance(attrs.get("POSITION"), int):
                pos_accs.add(attrs["POSITION"])
            w_sets = [k for k in attrs if k.startswith("WEIGHTS_")]
            if len(w_sets) == 1 and "WEIGHTS_0" in attrs:
                w_ai = attrs["WEIGHTS_0"]
                w_acc = accs[w_ai]
                if "bufferView" in w_acc and not w_acc.get("sparse"):
                    vals = read_accessor_values(doc, [bytes(bin_buf)], w_ai)
                    if vals:
                        ct = w_acc["componentType"]
                        new_vals = []
                        changed = False
                        for tup in vals:
                            if ct == 5126:
                                if not all(math.isfinite(x) for x in tup):
                                    raise ValueError(f"Non-finite skin weight in accessor {w_ai}")
                                s = sum(max(0.0, float(x)) for x in tup)
                                if s <= 1e-8:
                                    new_vals.append(tup)
                                else:
                                    nt = tuple(max(0.0, float(x)) / s for x in tup)
                                    if abs(s - 1.0) > 1e-5:
                                        changed = True
                                    new_vals.append(nt)
                            elif ct in (5121, 5123):
                                tsum = 255 if ct == 5121 else 65535
                                if sum(tup) != tsum and sum(tup) > 0:
                                    nt = _largest_remainder_int_weights(tup, tsum)
                                    if nt is not None:
                                        changed = True
                                        new_vals.append(nt)
                                        continue
                                new_vals.append(tup)
                            else:
                                new_vals.append(tup)
                        if changed:
                            _write_accessor_values(doc, bin_buf, w_ai, new_vals)
                            repairs["weights_normalized"] += 1

    for ai in sorted(pos_accs):
        vals = read_accessor_values(doc, [bytes(bin_buf)], ai)
        if vals and accs[ai].get("componentType") == 5126:
            if any(not math.isfinite(x) for v in vals for x in v):
                raise ValueError(f"Cannot sanitize non-finite POSITION coordinates in accessor {ai}")
            mn = [float(min(v[c] for v in vals)) for c in range(3)]
            mx = [float(max(v[c] for v in vals)) for c in range(3)]
            if accs[ai].get("min") != mn or accs[ai].get("max") != mx:
                accs[ai]["min"] = mn
                accs[ai]["max"] = mx
                repairs["minmax_fixed"] += 1

    # 3. Animation inputs min/max + rotation unit quaternions (skipping CUBICSPLINE tangents).
    for anim in doc.get("animations") or ():
        samplers = anim.get("samplers") or ()
        for samp in samplers:
            in_ai = samp.get("input")
            if isinstance(in_ai, int) and 0 <= in_ai < len(accs):
                vals = read_accessor_values(doc, [bytes(bin_buf)], in_ai)
                if vals:
                    if any(not math.isfinite(v[0]) for v in vals):
                        raise ValueError(f"Cannot sanitize non-finite animation timestamps in accessor {in_ai}")
                    mn = [float(min(v[0] for v in vals))]
                    mx = [float(max(v[0] for v in vals))]
                    if accs[in_ai].get("min") != mn or accs[in_ai].get("max") != mx:
                        accs[in_ai]["min"] = mn
                        accs[in_ai]["max"] = mx
                        repairs["minmax_fixed"] += 1
        for ch in anim.get("channels") or ():
            if (ch.get("target") or {}).get("path") == "rotation":
                si = ch.get("sampler", -1)
                if 0 <= si < len(samplers):
                    samp = samplers[si]
                    interp = str(samp.get("interpolation") or "LINEAR").upper()
                    out_ai = samp.get("output")
                    if isinstance(out_ai, int) and 0 <= out_ai < len(accs) and ("bufferView" in accs[out_ai] or accs[out_ai].get("sparse")):
                        vals = read_accessor_values(doc, [bytes(bin_buf)], out_ai)
                        if vals and accs[out_ai].get("componentType") == 5126:
                            step = 3 if interp == "CUBICSPLINE" else 1
                            start = 1 if interp == "CUBICSPLINE" else 0
                            changed = False
                            for k in range(start, len(vals), step):
                                q = vals[k]
                                if not all(math.isfinite(x) for x in q):
                                    raise ValueError(f"Non-finite animation quaternion in accessor {out_ai}")
                                n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
                                if n < 1e-8:
                                    raise ValueError(f"Zero animation quaternion in accessor {out_ai}")
                                if abs(n - 1.0) > 1e-5:
                                    vals[k] = (q[0] / n, q[1] / n, q[2] / n, q[3] / n)
                                    changed = True
                            if changed:
                                _write_accessor_values(doc, bin_buf, out_ai, vals)
                                repairs["anim_quats_normalized"] += 1

    out_bytes = build_glb(doc, bin_buf)
    parent = os.path.dirname(dst)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".angelo_glb_", suffix=".glb", dir=parent or None)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(out_bytes)
            f.flush()
            os.fsync(f.fileno())
        # Validate BEFORE publishing so an invalid output NEVER replaces destination!
        post_check = validate_gltf_file(tmp, profile=profile, enforce_path_guard=False)
        if not post_check["valid_spec"]:
            raise ValueError(f"Sanitized GLB still failed Khronos spec: {post_check['spec_errors'][:3]}")
        from . import shared_replace
        shared_replace.replace(tmp, dst)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    post_check["filepath"] = dst
    return {
        "input_path": src,
        "output_path": dst,
        "bytes_written": len(out_bytes),
        "repairs": repairs,
        "post_validation": post_check,
    }


def apply_gltf_conformance_check(context, operation):
    """Scene-program kernel for ``gltf_conformance_check`` (defers disk write when staged)."""
    p = operation["parameters"]
    fp = p["filepath"]
    prof = str(p.get("profile") or "GAME_STANDARD").upper()
    try:
        src_canonical = str(require_read_path(fp, forbid_symlinks=True))
        report = validate_gltf_file(src_canonical, profile=prof, enforce_path_guard=True)
        if p.get("sanitize"):
            dst_canonical = str(require_write_path(p["output_path"], forbid_symlinks=True))
            if not dst_canonical.lower().endswith(".glb"):
                raise ValueError("gltf_conformance_check sanitize output_path must end with '.glb'")
            if os.path.realpath(src_canonical) == os.path.realpath(dst_canonical) or (os.path.exists(dst_canonical) and os.path.samefile(src_canonical, dst_canonical)):
                raise ValueError("gltf_conformance_check refuses in-place overwrite")
            if hasattr(context, "track_id") and hasattr(context, "extras"):
                context.extras.setdefault("v330_pending_gltf_sanitizes", []).append({
                    "input_path": src_canonical,
                    "output_path": dst_canonical,
                    "profile": prof,
                })
                report["sanitized"] = {"deferred_to_publish": True, "output_path": dst_canonical}
            else:
                san = sanitize_glb_file(src_canonical, dst_canonical, profile=prof, enforce_path_guard=True)
                report["sanitized"] = san
    except (FileNotFoundError, ValueError, OSError, RefusalError) as exc:
        if isinstance(exc, RefusalError):
            raise
        raise RefusalError(f"gltf_conformance_check: {exc}", code="VALIDATION") from exc
    return {"kind": "gltf_conformance_check", "ok": True, "gltf_conformance": report}
