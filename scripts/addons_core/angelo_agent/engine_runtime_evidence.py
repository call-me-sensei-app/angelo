# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Engine output verification: calibration pose checks, CEL + frame-counter review passes, and device evidence."""

import datetime
import hashlib
import hmac
import json
import math
import numpy as np

EVIDENCE_FORMAT = "angelo.runtime_evidence@1"
VALID_PLATFORMS = ("WebGL", "Unity", "Unreal", "Godot", "iOS", "Android", "macOS", "Windows", "Linux")

# Compact 5x7 uppercase/digit bitmap font for pure-NumPy frame counter & digest burn-in.
_FONT_5X7 = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "F": ("11111", "10000", "11110", "10000", "10000", "10000", "10000"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "/": ("00001", "00010", "00100", "00100", "01000", "10000", "00000"),
    "#": ("01010", "11111", "01010", "01010", "11111", "01010", "00000"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
}


_GLYPH_MASKS = {
    ch: np.array([[bit == "1" for bit in row] for row in pat], dtype=bool)
    for ch, pat in _FONT_5X7.items()
}


def stamp_frame_counter_rgb(rgb, frame_index, *, total_frames=None, digest_tag=None, scale=2, in_place=False):
    """Burn a crisp top-left frame counter (+ optional short artifact hash) onto an ``(H, W, 3)`` float32 buffer."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("stamp_frame_counter_rgb expects an (H, W, 3+) image buffer")
    out = arr if (in_place and arr is rgb and arr.flags.writeable) else arr[..., :3].copy()
    h, w = out.shape[:2]
    text = f"F{int(frame_index):04d}"
    if total_frames is not None:
        text += f"/{int(total_frames):04d}"
    if digest_tag:
        text += f" #{str(digest_tag).upper()[:8]}"
    sc = max(1, int(scale))
    pad = 4 * sc
    glyph_w = 6 * sc
    glyph_h = 7 * sc
    box_w = min(w - 2, pad * 2 + len(text) * glyph_w)
    box_h = min(h - 2, pad * 2 + glyph_h)
    if box_w <= 4 or box_h <= 4:
        return out
    # Semi-opaque dark slate badge so counter is legible on both bright and dark renders.
    out[2:2 + box_h, 2:2 + box_w] = out[2:2 + box_h, 2:2 + box_w] * 0.25 + 0.04
    cursor_x, cursor_y = 2 + pad, 2 + pad
    for ch in text:
        mask = _GLYPH_MASKS.get(ch.upper(), _GLYPH_MASKS[" "])
        if sc > 1:
            mask = np.repeat(np.repeat(mask, sc, axis=0), sc, axis=1)
        mh, mw = mask.shape
        y1, x1 = min(cursor_y + mh, h), min(cursor_x + mw, w)
        if y1 > cursor_y and x1 > cursor_x:
            sub = out[cursor_y:y1, cursor_x:x1]
            sub[mask[:y1 - cursor_y, :x1 - cursor_x]] = (0.98, 0.98, 0.96)
        cursor_x += glyph_w
        if cursor_x + 5 * sc >= w:
            break
    return out


def synthesize_cel_pass(
    base_rgb,
    cam_normal_hw3,
    edge_hw3=None,
    *,
    light_dir=(0.35, 0.55, 0.75),
    edges_are_bright=False,
    chunk_rows=256,
):
    """Synthesize a crisp 3-band toon/cel shading pass from base/clay RGB, camera normals, and edge map.

    When ``edges_are_bright=True`` (white edges on black background, e.g. ``edge_invert=True``), bright edge
    pixels darken ink lines; when ``False`` (dark edges on white background), dark pixels darken ink lines.
    Processes in row chunks so 4K buffers stay under ~20 MB peak scratch memory.
    """
    base = np.asarray(base_rgb, dtype=np.float32)[..., :3]
    cn = np.asarray(cam_normal_hw3, dtype=np.float32)[..., :3]
    edge = np.asarray(edge_hw3, dtype=np.float32)[..., :3] if edge_hw3 is not None else None
    ld = np.asarray(light_dir, dtype=np.float32)
    ld = ld / max(float(np.linalg.norm(ld)), 1e-6)
    h = base.shape[0]
    out = np.empty_like(base, dtype=np.float32)
    step = max(16, int(chunk_rows))
    for y0 in range(0, h, step):
        y1 = min(h, y0 + step)
        b_s = base[y0:y1]
        n = cn[y0:y1] * 2.0 - 1.0
        n_mag2 = n[..., 0] * n[..., 0] + n[..., 1] * n[..., 1] + n[..., 2] * n[..., 2]
        n_mag = np.sqrt(n_mag2)
        fg = n_mag > 0.15
        inv_mag = np.where(n_mag > 1e-5, 1.0 / np.maximum(n_mag, 1e-5), 0.0)
        ndotl = (n[..., 0] * ld[0] + n[..., 1] * ld[1] + n[..., 2] * ld[2]) * inv_mag
        # 3-step quantized anime cel ramp: shadow (0.62), mid (0.92), highlight (1.06).
        shade = np.where(ndotl >= 0.58, 1.06, np.where(ndotl >= 0.12, 0.92, 0.62)).astype(np.float32)
        cel = np.clip(b_s * shade[..., None], 0.0, 1.0)
        if edge is not None:
            e_luma = np.clip(edge[y0:y1].mean(axis=-1), 0.0, 1.0)
            ink = (1.0 - e_luma) if edges_are_bright else e_luma
            cel *= (0.20 + 0.80 * ink)[..., None]
        out[y0:y1] = np.where(fg[..., None], cel, b_s)
    return out


def verify_calibration_pose_and_controls(source_state, imported_state, *, pos_tol_mm=1.0, control_tol=1e-3):
    """Compare a known calibration pose (bone world positions + control names/order + morph values) across export/import.

    ``source_state`` / ``imported_state``: ``{bones: {name: [x,y,z]}, controls: [name, ...],
    control_values: {name: float}, mesh_sample_verts: [[x,y,z], ...]}``.
    """
    mismatches = []
    src_bones = source_state.get("bones") or {}
    got_bones = imported_state.get("bones") or {}
    max_bone_mm = 0.0
    worst_bone = None
    for bname, s_pt in sorted(src_bones.items()):
        if bname not in got_bones:
            mismatches.append({"code": "MISSING_BONE", "bone": bname})
            continue
        sp_a, gp_a = np.asarray(s_pt, dtype=np.float64), np.asarray(got_bones[bname], dtype=np.float64)
        if not (np.all(np.isfinite(sp_a)) and np.all(np.isfinite(gp_a))):
            mismatches.append({"code": "NON_FINITE_BONE_POSE", "bone": bname})
            continue
        err_mm = float(np.linalg.norm(sp_a - gp_a)) * 1000.0
        if err_mm > max_bone_mm:
            max_bone_mm, worst_bone = err_mm, bname
        if err_mm > float(pos_tol_mm):
            mismatches.append({"code": "BONE_POSE_DRIFT", "bone": bname, "error_mm": round(err_mm, 3)})

    src_ctrls = list(source_state.get("controls") or ())
    got_ctrls = list(imported_state.get("controls") or ())
    src_set, got_set = set(src_ctrls), set(got_ctrls)
    ctrl_order_ok = src_ctrls == got_ctrls
    if not ctrl_order_ok:
        mismatches.append({
            "code": "CONTROL_ORDER_OR_SET_MISMATCH",
            "missing": [c for c in src_ctrls if c not in got_set],
            "added": [c for c in got_ctrls if c not in src_set],
            "reordered": src_set == got_set and src_ctrls != got_ctrls,
        })
    src_vals = source_state.get("control_values") or {}
    got_vals = imported_state.get("control_values") or {}
    for cname, sv in sorted(src_vals.items()):
        if cname not in got_vals:
            mismatches.append({"code": "MISSING_CONTROL_VALUE", "control": cname})
            continue
        sv_f, gv_f = float(sv), float(got_vals[cname])
        if not (math.isfinite(sv_f) and math.isfinite(gv_f)):
            mismatches.append({"code": "NON_FINITE_CONTROL_VALUE", "control": cname})
        elif abs(sv_f - gv_f) > float(control_tol):
            mismatches.append({
                "code": "CONTROL_VALUE_MISMATCH", "control": cname,
                "expected": sv_f, "actual": gv_f,
            })

    max_mesh_mm = 0.0
    sm = source_state.get("mesh_sample_verts")
    gm = imported_state.get("mesh_sample_verts")
    if sm is not None and gm is not None:
        sa, ga = np.asarray(sm, dtype=np.float64), np.asarray(gm, dtype=np.float64)
        if sa.shape != ga.shape:
            mismatches.append({"code": "MESH_SAMPLE_SHAPE_MISMATCH", "expected": list(sa.shape), "actual": list(ga.shape)})
        elif not (np.all(np.isfinite(sa)) and np.all(np.isfinite(ga))):
            mismatches.append({"code": "NON_FINITE_MESH_SAMPLE"})
        elif sa.size:
            max_mesh_mm = float(np.max(np.linalg.norm(sa - ga, axis=-1))) * 1000.0
            if max_mesh_mm > float(pos_tol_mm):
                mismatches.append({"code": "MESH_POSE_DRIFT", "max_error_mm": round(max_mesh_mm, 3)})

    return {
        "ok": len(mismatches) == 0,
        "max_bone_err_mm": round(max_bone_mm, 3),
        "worst_bone": worst_bone,
        "max_mesh_err_mm": round(max_mesh_mm, 3),
        "control_order_match": ctrl_order_ok,
        "mismatches": mismatches,
    }


def build_runtime_evidence(
    *,
    artifact_name,
    artifact_sha256,
    compile_status,
    platform=None,
    device_model=None,
    rendered_frames=0,
    frame_counter_verified=False,
    peak_rss_mib=None,
    peak_gpu_mib=None,
    decoded_anim_mib=None,
    decoded_tex_mib=None,
    fps_p50=None,
    fps_p95=None,
    garment_swaps_verified=(),
    capture_digests=None,
    recorded_at=None,
):
    """Build a structured runtime evidence record keeping compile status strictly separate from device measurements."""
    if not isinstance(artifact_sha256, str) or len(artifact_sha256) < 16:
        raise ValueError("artifact_sha256 must be a valid hex digest tied to the exported artifact")
    if platform is not None and platform not in VALID_PLATFORMS:
        raise ValueError("platform must be one of " + ", ".join(VALID_PLATFORMS))
    ts = recorded_at or datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
    compile_block = {
        "ok": bool(compile_status.get("ok", False)) if isinstance(compile_status, dict) else bool(compile_status),
        "target": compile_status.get("target") if isinstance(compile_status, dict) else platform,
        "warnings": list(compile_status.get("warnings") or ()) if isinstance(compile_status, dict) else [],
    }
    def _opt_nonneg(val, name, digits):
        if val is None:
            return None
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) < 0.0:
            raise ValueError(f"{name} must be a finite non-negative number")
        return round(float(val), digits)

    if isinstance(rendered_frames, bool) or int(rendered_frames) < 0:
        raise ValueError("rendered_frames must be a non-negative integer")
    rss_val = _opt_nonneg(peak_rss_mib, "peak_rss_mib", 2)
    device_measured = (
        platform is not None
        and int(rendered_frames) > 0
        and bool(frame_counter_verified)
        and rss_val is not None
    )
    device_block = {
        "measured": device_measured,
        "platform": platform,
        "device_model": device_model,
        "rendered_frames": int(rendered_frames),
        "frame_counter_verified": bool(frame_counter_verified),
        "peak_rss_mib": rss_val,
        "peak_gpu_mib": _opt_nonneg(peak_gpu_mib, "peak_gpu_mib", 2),
        "decoded_anim_mib": _opt_nonneg(decoded_anim_mib, "decoded_anim_mib", 3),
        "decoded_tex_mib": _opt_nonneg(decoded_tex_mib, "decoded_tex_mib", 3),
        "fps_p50": _opt_nonneg(fps_p50, "fps_p50", 2),
        "fps_p95": _opt_nonneg(fps_p95, "fps_p95", 2),
        "garment_swaps_verified": list(garment_swaps_verified or ()),
        "capture_digests": dict(sorted((str(k), str(v)) for k, v in (capture_digests or {}).items())),
    }
    record = {
        "format": EVIDENCE_FORMAT,
        "recorded_at": ts,
        "artifact": {"name": str(artifact_name), "sha256": str(artifact_sha256)},
        "compile_status": compile_block,
        "device_measurements": device_block,
    }
    record["evidence_digest"] = hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    return record


def verify_runtime_evidence(record, *, expected_artifact_sha256=None, require_device_measurement=True,
                            max_peak_rss_mib=None):
    """Validate that a runtime evidence record is tamper-free, pinned to the artifact, and drew real frames."""
    issues = []
    if not isinstance(record, dict) or record.get("format") != EVIDENCE_FORMAT:
        return {"ok": False, "issues": ["Invalid runtime evidence format"]}
    stored_dig = record.get("evidence_digest")
    if not isinstance(stored_dig, str) or len(stored_dig) < 32:
        issues.append("Missing or malformed evidence_digest")
    else:
        body = {k: v for k, v in record.items() if k != "evidence_digest"}
        try:
            expected_dig = hashlib.sha256(
                json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
            ).hexdigest()
            if not hmac.compare_digest(stored_dig, expected_dig):
                issues.append("Runtime evidence digest mismatch (record modified after capture)")
        except (TypeError, ValueError):
            issues.append("Runtime evidence contains non-serializable or non-finite values")
    art_sha = (record.get("artifact") or {}).get("sha256")
    if expected_artifact_sha256 and art_sha != expected_artifact_sha256:
        issues.append(f"Artifact digest mismatch: evidence {art_sha} != expected {expected_artifact_sha256}")
    if not (record.get("compile_status") or {}).get("ok"):
        issues.append("Compile/export status is not passing")
    dev = record.get("device_measurements") or {}
    rss = dev.get("peak_rss_mib")
    rss_valid = (
        rss is not None and not isinstance(rss, bool)
        and isinstance(rss, (int, float)) and math.isfinite(float(rss)) and float(rss) >= 0.0
    )
    if rss is not None and not rss_valid:
        issues.append("peak_rss_mib must be a finite non-negative number")
    if require_device_measurement:
        rf = dev.get("rendered_frames", 0)
        if isinstance(rf, bool) or not isinstance(rf, (int, float)) or int(rf) <= 0:
            issues.append("No rendered frames recorded (background launch without drawn frames cannot qualify)")
        if not dev.get("frame_counter_verified"):
            issues.append("Frame counter was not verified on rendered output")
        if not rss_valid:
            issues.append("Missing or invalid peak memory footprint measurement")
    if max_peak_rss_mib is not None and rss_valid:
        if float(rss) > float(max_peak_rss_mib):
            issues.append(f"Peak RSS {rss} MiB exceeds budget {max_peak_rss_mib} MiB")
    return {"ok": len(issues) == 0, "issues": issues}
