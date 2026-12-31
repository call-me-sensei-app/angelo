# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lazy offline loader & catalog query engine for Angelo's distilled MIT Ajian Motion bank & weights.

Catalog metadata & search queries are ``NO_NUMPY_OK``. Decoding binary tracks or loading PhaseNetwork
weights imports NumPy lazily, enforces ``allow_pickle=False``, and verifies SHA-256 checksums.
"""

import hashlib
import json
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
BANK_PATH = ASSETS_DIR / "ajian_motion_bank.npz"
WEIGHTS_PATH = ASSETS_DIR / "ajian_motion_weights.npz"
CATALOG_PATH = ASSETS_DIR / "ajian_motion_catalog.json"
LICENSE_PATH = ASSETS_DIR / "ajian_motion_LICENSE.txt"
NOTICE_PATH = ASSETS_DIR / "ajian_motion_NOTICE.txt"

MAX_BANK_BYTES = 16 * 1024 * 1024
MAX_WEIGHTS_BYTES = 16 * 1024 * 1024

_CATALOG_CACHE = None
_BANK_CACHE = None
_WEIGHTS_CACHE = None


def _sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_catalog():
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        if not CATALOG_PATH.is_file():
            raise FileNotFoundError(f"Missing Ajian Motion catalog asset: {CATALOG_PATH}")
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        if data.get("schema") != "angelo-ajian-motion-bank/1" or not isinstance(data.get("clips"), list):
            raise ValueError("Malformed Ajian Motion catalog asset")
        by_id = {}
        by_lower = {}
        for clip in data["clips"]:
            cid = str(clip["id"])
            by_id[cid] = clip
            by_lower[cid.lower()] = clip
        data["_by_id"] = by_id
        data["_by_lower"] = by_lower
        _CATALOG_CACHE = data
    return _CATALOG_CACHE


def catalog_metadata():
    """Return top-level provenance and bank summary (``NO_NUMPY_OK``)."""
    c = _load_catalog()
    return {
        "schema": c["schema"],
        "source_repo": c.get("source_repo", ""),
        "source_author": c.get("source_author", ""),
        "source_license": c.get("source_license", "MIT"),
        "source_revision": c.get("source_revision", ""),
        "clip_count": len(c["clips"]),
        "groups": list(c.get("groups", [])),
        "gait_controllers": list(c.get("gait_controllers", [])),
        "weights_dtype": c.get("weights_dtype", "float32"),
        "weights_param_count": int(c.get("weights_param_count", 0)),
        "max_quantization_error_deg": float(c.get("max_quantization_error_deg", 0.0)),
    }


def resolve_clip(clip_id):
    """Look up a curated MIT clip by id or exact title (``NO_NUMPY_OK``)."""
    c = _load_catalog()
    key = str(clip_id or "").strip()
    found = c["_by_id"].get(key) or c["_by_lower"].get(key.lower())
    if found is None:
        low = key.lower()
        matches = [item for item in c["clips"] if item["title"].lower() == low]
        if len(matches) == 1:
            found = matches[0]
    if found is None:
        available = ", ".join(item["id"] for item in c["clips"])
        raise KeyError(f"Unknown Ajian Motion clip_id {clip_id!r} (available: {available})")
    return found


def search_bank(*, query="", group="ALL", clip_id=None, with_props_only=False, limit=20, offset=0):
    """Search/filter the 15 MIT full-body motion clips (``NO_NUMPY_OK``)."""
    c = _load_catalog()
    if clip_id:
        item = resolve_clip(clip_id)
        return {"total": 1, "returned": 1, "groups": list(c["groups"]), "clips": [dict(item)]}
    q = str(query or "").strip().lower()
    grp = str(group or "ALL").strip().lower()
    hits = []
    for item in c["clips"]:
        if grp != "all" and str(item["group"]).lower() != grp:
            continue
        if with_props_only and not item.get("props"):
            continue
        if q:
            prop_names = " ".join(p["name"] for p in item.get("props", []))
            hay = f"{item['id']} {item['title']} {item['group']} {item.get('source', '')} {prop_names}".lower()
            if q not in hay:
                continue
        hits.append(dict(item))
    off = max(0, int(offset))
    lim = max(1, min(64, int(limit)))
    page = hits[off : off + lim]
    return {"total": len(hits), "returned": len(page), "offset": off, "groups": list(c["groups"]), "clips": page}


def _load_verified_bank():
    global _BANK_CACHE
    if _BANK_CACHE is None:
        import numpy as np

        c = _load_catalog()
        if not BANK_PATH.is_file():
            raise FileNotFoundError(f"Missing Ajian Motion bank archive: {BANK_PATH}")
        if BANK_PATH.stat().st_size > MAX_BANK_BYTES:
            raise ValueError("Ajian Motion bank exceeds safety size cap")
        expected = c.get("bank_sha256", "")
        actual = _sha256_file(BANK_PATH)
        if expected and actual != expected:
            raise ValueError(f"Ajian Motion bank SHA-256 mismatch: expected {expected}, got {actual}")
        with np.load(BANK_PATH, allow_pickle=False) as zf:
            _BANK_CACHE = {k: zf[k].copy() for k in zf.files}
    return _BANK_CACHE


def load_verified_weights():
    """Load SHA-256-verified fp32 PhaseNetwork weight dict (lazy NumPy import)."""
    global _WEIGHTS_CACHE
    if _WEIGHTS_CACHE is None:
        import numpy as np

        c = _load_catalog()
        if not WEIGHTS_PATH.is_file():
            raise FileNotFoundError(f"Missing Ajian Motion weights archive: {WEIGHTS_PATH}")
        if WEIGHTS_PATH.stat().st_size > MAX_WEIGHTS_BYTES:
            raise ValueError("Ajian Motion weights exceed safety size cap")
        expected = c.get("weights_sha256", "")
        actual = _sha256_file(WEIGHTS_PATH)
        if expected and actual != expected:
            raise ValueError(f"Ajian Motion weights SHA-256 mismatch: expected {expected}, got {actual}")
        with np.load(WEIGHTS_PATH, allow_pickle=False) as zf:
            _WEIGHTS_CACHE = {k: np.asarray(zf[k], dtype=np.float32) for k in zf.files}
    return _WEIGHTS_CACHE


def decode_bank_clip(clip_id):
    """Decode a verified MIT clip into LH neutral-rig ``poses`` [T, 207], ``duration``, ``fps``, ``props``."""
    import numpy as np

    meta = resolve_clip(clip_id)
    bank = _load_verified_bank()
    key = meta["key"]
    roots = bank[f"clip__{key}__root"].astype(np.float64)
    q_i16 = bank[f"clip__{key}__qxyzw"].astype(np.float64) / 32767.0
    norms = np.linalg.norm(q_i16, axis=-1, keepdims=True)
    quats = q_i16 / np.maximum(norms, 1e-12)
    # Restore temporal sign continuity across frames
    if len(quats) > 1:
        dots = np.sum(quats[1:] * quats[:-1], axis=-1)
        flips = np.where(dots < 0.0, -1.0, 1.0).cumprod(axis=0)
        quats[1:] *= flips[:, :, None]
    poses = np.column_stack([roots, quats.reshape(len(roots), -1)])
    props = {}
    for pmeta in meta.get("props", ()):
        pname = pmeta["name"]
        arr_key = f"prop__{key}__{pname}"
        if arr_key in bank:
            props[pname] = {
                "shape": pmeta.get("shape", "box"),
                "parameter": float(pmeta.get("parameter", 0.0)),
                "xyz_xyzw": bank[arr_key].astype(np.float64),
            }
    return {
        "id": meta["id"],
        "title": meta["title"],
        "group": meta["group"],
        "duration": float(meta["duration"]),
        "fps": float(meta["fps"]),
        "poses": poses,
        "props": props,
    }
