# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lazy offline loader & catalog query engine for Angelo's distilled MIT Handcraft bank.

Catalog search and metadata inspection stay pure Python (``NO_NUMPY_OK``). Decoding binary
quaternion tracks from ``assets/handcraft_motion_bank.npz`` loads NumPy lazily, enforces
``allow_pickle=False``, validates SHA-256 + array shapes/dtypes, and resamples with SLERP
preserving inclusive ``(N - 1) / 60`` Handcraft source timing and loop continuity.
"""

import hashlib
import json
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
BANK_PATH = ASSETS_DIR / "handcraft_motion_bank.npz"
CATALOG_PATH = ASSETS_DIR / "handcraft_catalog.json"
LICENSE_PATH = ASSETS_DIR / "handcraft_LICENSE.txt"
NOTICE_PATH = ASSETS_DIR / "handcraft_NOTICE.txt"

MAX_BANK_BYTES = 16 * 1024 * 1024  # Bounded decompressed safety cap.
FINGER_ROLES = ("index", "middle", "ring", "pinky", "thumb")
JOINT_SLOTS = tuple(f"{role}_{seg:02d}" for role in FINGER_ROLES for seg in (1, 2, 3))
ROLE_MAP_TO_ANGELO = {"index": "index", "middle": "middle", "ring": "ring", "pinky": "little", "thumb": "thumb"}

_CATALOG_CACHE = None
_BANK_CACHE = None


def _load_catalog():
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        if not CATALOG_PATH.is_file():
            raise FileNotFoundError(f"Missing Handcraft catalog asset: {CATALOG_PATH}")
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        if data.get("schema") != "angelo-handcraft-bank/1" or not isinstance(data.get("takes"), list):
            raise ValueError("Malformed Handcraft catalog asset")
        by_id = {}
        by_lower = {}
        for t in data["takes"]:
            tid = str(t["id"])
            by_id[tid] = t
            by_lower[tid.lower()] = t
        data["_by_id"] = by_id
        data["_by_lower"] = by_lower
        _CATALOG_CACHE = data
    return _CATALOG_CACHE


def catalog_metadata():
    """Return top-level catalog provenance and group list (``NO_NUMPY_OK``)."""
    c = _load_catalog()
    return {
        "schema": c["schema"],
        "rate": int(c["rate"]),
        "groups": list(c["groups"]),
        "take_count": len(c["takes"]),
        "source_license": c.get("source_license", "MIT"),
        "source_revision": c.get("source_revision", ""),
        "max_quantization_error_deg": float(c.get("max_quantization_error_deg", 0.0)),
    }


def resolve_take(clip_id):
    """Look up a take record by exact or case-insensitive ``clip_id`` (``NO_NUMPY_OK``)."""
    c = _load_catalog()
    key = str(clip_id or "").strip()
    take = c["_by_id"].get(key) or c["_by_lower"].get(key.lower())
    if take is None:
        # Also match by label substring when unambiguous.
        low = key.lower()
        matches = [t for t in c["takes"] if t["label"].lower() == low]
        if len(matches) == 1:
            take = matches[0]
    if take is None:
        raise KeyError(f"Unknown Handcraft clip_id {clip_id!r}")
    return take


def search_catalog(*, query="", group="ALL", clip_id=None, loop_only=False,
                   with_contacts_only=False, limit=16, offset=0):
    """Search, filter, or inspect the 64 MIT Handcraft clips (``NO_NUMPY_OK``)."""
    c = _load_catalog()
    if clip_id:
        t = resolve_take(clip_id)
        return {
            "total": 1,
            "returned": 1,
            "rate": int(c["rate"]),
            "groups": list(c["groups"]),
            "takes": [_public_take(t, detailed=True)],
        }
    q = str(query or "").strip().lower()
    grp = str(group or "ALL").strip().lower()
    hits = []
    for t in c["takes"]:
        if grp != "all" and str(t["group"]).lower() != grp:
            continue
        if loop_only and not t.get("loop"):
            continue
        if with_contacts_only and not t.get("contacts"):
            continue
        if q:
            hay = " ".join((t["id"], t["label"], t["group"], t.get("description", ""), str(t.get("prop") or ""))).lower()
            if q not in hay:
                continue
        hits.append(t)
    off = max(0, int(offset))
    lim = max(1, min(64, int(limit)))
    page = hits[off:off + lim]
    return {
        "total": len(hits),
        "returned": len(page),
        "offset": off,
        "rate": int(c["rate"]),
        "groups": list(c["groups"]),
        "takes": [_public_take(t, detailed=False) for t in page],
    }


def _public_take(t, *, detailed=False):
    out = {
        "id": t["id"],
        "label": t["label"],
        "group": t["group"],
        "description": t.get("description", ""),
        "loop": bool(t.get("loop", False)),
        "frames": int(t["frames"]),
        "duration_s": round(float(t["duration"]), 4),
        "contact_count": len(t.get("contacts", ())),
        "partner": t.get("partner"),
        "prop": t.get("prop"),
    }
    if detailed:
        out["entry"] = t.get("entry", "rest")
        out["exit"] = t.get("exit", "rest")
        out["events"] = list(t.get("events", ()))
        out["contacts"] = list(t.get("contacts", ()))
        if t.get("synchronization"):
            out["synchronization"] = dict(t["synchronization"])
        if t.get("interaction"):
            out["interaction"] = dict(t["interaction"])
    return out


def _load_bank(verify_hash=True):
    global _BANK_CACHE
    if _BANK_CACHE is not None:
        return _BANK_CACHE
    import numpy as np

    cat = _load_catalog()
    if not BANK_PATH.is_file():
        raise FileNotFoundError(f"Missing Handcraft motion bank: {BANK_PATH}")
    raw_bytes = BANK_PATH.read_bytes()
    if len(raw_bytes) > MAX_BANK_BYTES:
        raise ValueError("Handcraft motion bank exceeds bounded size limit")
    expected_sha = cat.get("bank_sha256")
    if verify_hash and expected_sha:
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError(f"Handcraft motion bank SHA-256 mismatch: {actual_sha} != {expected_sha}")

    with np.load(BANK_PATH, allow_pickle=False) as z:
        required = (
            "finger_q_xyz_delta", "wrist_q_xyz_delta", "finger_offsets", "wrist_offsets",
            "bind_rot_l", "bind_rot_r", "bind_trans_l", "bind_trans_r", "distal_lengths_m",
        )
        for k in required:
            if k not in z:
                raise ValueError(f"Handcraft bank missing array {k!r}")
        bank = {k: np.array(z[k], copy=True) for k in required}

    n_takes = len(cat["takes"])
    if bank["finger_offsets"].shape != (n_takes * 2, 2) or bank["wrist_offsets"].shape != (n_takes * 2, 2):
        raise ValueError("Handcraft bank offset table shape mismatch")
    if bank["finger_q_xyz_delta"].dtype != np.int16 or bank["wrist_q_xyz_delta"].dtype != np.int16:
        raise ValueError("Handcraft bank quaternion arrays must be int16")
    if bank["finger_q_xyz_delta"].ndim != 3 or bank["finger_q_xyz_delta"].shape[1:] != (15, 3):
        raise ValueError("Handcraft bank finger tensor shape mismatch")
    total_bytes = sum(a.nbytes for a in bank.values())
    if total_bytes > MAX_BANK_BYTES:
        raise ValueError("Decompressed Handcraft bank exceeds allocation cap")
    _BANK_CACHE = bank
    return bank


def _decode_delta_quats(delta_i16):
    """Reconstruct unit ``xyzw`` float64 quaternions from first-order delta-encoded ``int16`` ``xyz``."""
    import numpy as np

    q_i16 = np.cumsum(delta_i16.astype(np.int32), axis=0)
    # Re-wrap int16 wrap-around differences cleanly.
    q_i16 = ((q_i16 + 32768) % 65536 - 32768).astype(np.int16)
    xyz = np.clip(q_i16.astype(np.float64) / 32767.0, -1.0, 1.0)
    sq = np.sum(xyz * xyz, axis=-1, keepdims=True)
    w = np.sqrt(np.maximum(0.0, 1.0 - sq))
    q = np.concatenate([xyz, w], axis=-1)
    q /= np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    return q


def decode_take_side(clip_id, side):
    """Decode raw 60 fps ``xyzw`` local rotations for one take and side (``'l'`` or ``'r'``).

    Returns ``{"take", "side", "rate", "frames", "finger_quats_xyzw" (N, 15, 4),
    "wrist_quats_xyzw" (N, 4), "bind_rot" (16, 4), "bind_trans" (16, 3), "distal_lengths_m" (5, 3)}``.
    """
    side_l = str(side).lower()[:1]
    if side_l not in ("l", "r"):
        raise ValueError(f"Expected side 'l' or 'r', got {side!r}")
    cat = _load_catalog()
    take = resolve_take(clip_id)
    bank = _load_bank()
    slot_idx = int(take["index"]) * 2 + (0 if side_l == "l" else 1)

    f_start, f_cnt = int(bank["finger_offsets"][slot_idx, 0]), int(bank["finger_offsets"][slot_idx, 1])
    w_start, w_cnt = int(bank["wrist_offsets"][slot_idx, 0]), int(bank["wrist_offsets"][slot_idx, 1])
    if f_cnt != w_cnt or f_cnt < 1:
        raise ValueError(f"Corrupt frame count for {take['id']}_{side_l}")
    f_quats = _decode_delta_quats(bank["finger_q_xyz_delta"][f_start:f_start + f_cnt])
    w_quats = _decode_delta_quats(bank["wrist_q_xyz_delta"][w_start:w_start + w_cnt])
    return {
        "take": take,
        "side": side_l,
        "rate": int(cat["rate"]),
        "frames": f_cnt,
        "finger_quats_xyzw": f_quats,
        "wrist_quats_xyzw": w_quats,
        "bind_rot": bank[f"bind_rot_{side_l}"].astype("float64"),
        "bind_trans": bank[f"bind_trans_{side_l}"].astype("float64"),
        "distal_lengths_m": bank["distal_lengths_m"].astype("float64"),
    }


def slerp_quats_xyzw(q0, q1, alpha):
    """Vectorized shortest-arc SLERP between ``xyzw`` quaternion arrays with scalar/array ``alpha``."""
    import numpy as np

    a = np.asarray(q0, dtype=np.float64)
    b = np.asarray(q1, dtype=np.float64).copy()
    t = np.asarray(alpha, dtype=np.float64)
    dot = np.sum(a * b, axis=-1, keepdims=True)
    flip = dot < 0.0
    b = np.where(flip, -b, b)
    dot = np.clip(np.abs(dot), 0.0, 1.0)

    while t.ndim < dot.ndim:
        t = t[..., None]

    linear = (1.0 - t) * a + t * b
    linear /= np.maximum(np.linalg.norm(linear, axis=-1, keepdims=True), 1e-12)

    theta = np.arccos(np.minimum(dot, 0.999999))
    sin_t = np.maximum(np.sin(theta), 1e-8)
    s0 = np.sin((1.0 - t) * theta) / sin_t
    s1 = np.sin(t * theta) / sin_t
    slerp = s0 * a + s1 * b
    slerp /= np.maximum(np.linalg.norm(slerp, axis=-1, keepdims=True), 1e-12)
    return np.where(dot > 0.9995, linear, slerp)


def sample_clip_at_scene_frames(clip_data, *, scene_fps=30.0, start_frame=1, speed=1.0,
                                loops=1.0, trim_start_s=0.0, trim_end_s=None):
    """Resample 60 fps inclusive Handcraft track onto integer Blender scene frames via SLERP.

    Preserves inclusive source duration ``(N - 1) / 60`` and avoids duplicate loop boundary frames.
    Returns ``(scene_frames, source_times_s, finger_quats_xyzw, wrist_quats_xyzw)``.
    """
    import numpy as np

    rate = float(clip_data["rate"])
    n_src = int(clip_data["frames"])
    full_dur = max(0.0, (n_src - 1) / rate)
    t0 = max(0.0, min(full_dur, float(trim_start_s)))
    t1 = full_dur if trim_end_s is None else max(t0 + 1.0 / rate, min(full_dur, float(trim_end_s)))
    seg_dur = max(1.0 / rate, t1 - t0)
    spd = max(0.1, float(speed))
    lps = max(0.1, float(loops))
    fps = max(1.0, float(scene_fps))

    out_dur_s = (seg_dur * lps) / spd
    n_out = max(2, int(round(out_dur_s * fps)) + 1)
    scene_frames = np.arange(int(start_frame), int(start_frame) + n_out, dtype=np.int64)
    elapsed_src = (np.arange(n_out, dtype=np.float64) / fps) * spd

    if lps > 1.0 and seg_dur > 1e-6:
        # Modular phase avoids duplicating the wrap boundary frame on multi-loop cycles.
        phase = np.where(elapsed_src >= seg_dur * lps - 1e-9, seg_dur, np.mod(elapsed_src, seg_dur))
    else:
        phase = np.minimum(elapsed_src, seg_dur)
    src_times = np.clip(t0 + phase, 0.0, full_dur)
    src_f = src_times * rate
    i0 = np.clip(np.floor(src_f).astype(np.int64), 0, n_src - 1)
    i1 = np.clip(i0 + 1, 0, n_src - 1)
    frac = src_f - i0

    fq = clip_data["finger_quats_xyzw"]
    wq = clip_data["wrist_quats_xyzw"]
    out_f = slerp_quats_xyzw(fq[i0], fq[i1], frac[:, None])
    out_w = slerp_quats_xyzw(wq[i0], wq[i1], frac)
    return scene_frames, src_times, out_f, out_w
