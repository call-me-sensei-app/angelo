# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact-prefix deterministic simulation checkpoints (NO_NUMPY_OK at import).

Stores full physical cloth/hair state (positions, velocities in m/s, pin targets,
constraint/attachment metadata, solver revision, and exact prefix hash) in
pickle-free ``.npz`` + companion JSON manifests. Resuming from frame ``N`` is only
permitted when the animation/constraint prefix up to frame ``N`` matches exactly.
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from .build_dependency_graph import canonical_digest, content_digest

CHECKPOINT_SCHEMA = "angelo.sim_checkpoint@1"


class StreamingPrefixHasher:
    """Incremental O(1)-per-frame SHA-256 prefix hasher avoiding O(N^2) re-hashing on long takes."""

    def __init__(self, *, solver_revision="v3.0.0", settings=None, constraints_digest="", attachment_state=None):
        self._h = hashlib.sha256()
        self.count = 0
        header = canonical_digest([
            CHECKPOINT_SCHEMA,
            str(solver_revision),
            settings if settings is not None else {},
            str(constraints_digest or ""),
            attachment_state if attachment_state is not None else {},
        ])
        self._h.update(header.encode("ascii"))

    def update(self, frame_input):
        self._h.update(b"\x1e")
        self._h.update(content_digest(self.count, frame_input).encode("ascii"))
        self.count += 1
        return self

    def hexdigest(self):
        clone = self._h.copy()
        clone.update(f":{self.count}".encode("ascii"))
        return clone.hexdigest()


def compute_prefix_hash(
    frame_inputs,
    *,
    solver_revision="v3.0.0",
    settings=None,
    constraints_digest="",
    attachment_state=None,
):
    """Compute a deterministic SHA-256 digest of the exact simulation prefix up to the cut frame.

    ``frame_inputs`` is an ordered sequence of per-frame pose/collider/force records
    (JSON-serializable dicts or numeric arrays) covering every frame in ``[0..frame]``.
    Any edit to an earlier frame, constraint, solver revision, or setting changes the hash.
    """
    h = StreamingPrefixHasher(
        solver_revision=solver_revision,
        settings=settings,
        constraints_digest=constraints_digest,
        attachment_state=attachment_state,
    )
    for item in frame_inputs:
        h.update(item)
    return h.hexdigest()


def _checkpoint_paths(base_path):
    p = Path(base_path)
    if p.name.endswith(".checkpoint.json"):
        meta_path = p
        npz_path = p.with_name(p.name[: -len(".checkpoint.json")] + ".npz")
    elif p.suffix.lower() == ".npz":
        npz_path = p
        meta_path = p.with_name(p.name[:-4] + ".checkpoint.json")
    else:
        # Preserve dotted basenames such as "frame.0001" instead of clobbering ".0001".
        npz_path = p.with_name(p.name + ".npz")
        meta_path = p.with_name(p.name + ".checkpoint.json")
    return npz_path, meta_path


def _atomic_write_bytes(path, payload_bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        tmp = Path(fp.name)
        try:
            fp.write(payload_bytes)
            fp.flush()
            os.fsync(fp.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    from . import shared_replace
    shared_replace.replace(tmp, path)


def save_sim_checkpoint(
    path,
    *,
    frame,
    prefix_hash,
    pos,
    vel,
    pose_digest="",
    pin_targets=None,
    constraints_digest="",
    attachment_state=None,
    solver_revision="v3.0.0",
    settings_digest="",
    layer_names=None,
    layer_splits=None,
):
    """Persist a signed, pickle-free simulation state checkpoint to ``.npz`` + ``.checkpoint.json``."""
    import numpy as np

    pos_a = np.ascontiguousarray(np.asarray(pos, dtype=np.float64)).reshape(-1, 3)
    vel_a = np.ascontiguousarray(np.asarray(vel, dtype=np.float64)).reshape(-1, 3)
    if pos_a.shape != vel_a.shape:
        raise ValueError(f"pos shape {pos_a.shape} != vel shape {vel_a.shape}")
    if not (np.all(np.isfinite(pos_a)) and np.all(np.isfinite(vel_a))):
        raise ValueError("Simulation checkpoint contains non-finite pos or vel values")

    arrays = {"pos": pos_a, "vel": vel_a}
    if pin_targets is not None:
        pt_a = np.ascontiguousarray(np.asarray(pin_targets, dtype=np.float64)).reshape(-1, 3)
        if pt_a.shape != pos_a.shape or not np.all(np.isfinite(pt_a)):
            raise ValueError("Invalid pin_targets shape or non-finite values")
        arrays["pin_targets"] = pt_a

    array_digests = {k: content_digest(k, v) for k, v in sorted(arrays.items())}
    meta = {
        "schema": CHECKPOINT_SCHEMA,
        "frame": int(frame),
        "vertex_count": int(len(pos_a)),
        "prefix_hash": str(prefix_hash),
        "pose_digest": str(pose_digest or ""),
        "constraints_digest": str(constraints_digest or ""),
        "attachment_state": attachment_state if attachment_state is not None else {},
        "solver_revision": str(solver_revision),
        "settings_digest": str(settings_digest or ""),
        "layer_names": list(layer_names) if layer_names is not None else [],
        "layer_splits": [int(v) for v in layer_splits] if layer_splits is not None else [],
        "has_pin_targets": "pin_targets" in arrays,
        "array_digests": array_digests,
    }
    meta["signature"] = canonical_digest(meta)

    npz_path, meta_path = _checkpoint_paths(path)
    npz_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=npz_path.parent, delete=False) as fp:
        tmp_npz = Path(fp.name)
        try:
            np.savez_compressed(fp, **arrays)
            fp.flush()
            os.fsync(fp.fileno())
        except BaseException:
            tmp_npz.unlink(missing_ok=True)
            raise
    from . import shared_replace
    shared_replace.replace(tmp_npz, npz_path)
    _atomic_write_bytes(meta_path, (json.dumps(meta, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return {
        "npz_path": str(npz_path),
        "meta_path": str(meta_path),
        "meta": meta,
    }


def load_sim_checkpoint(path):
    """Load and cryptographically verify a simulation checkpoint (``allow_pickle=False``)."""
    import numpy as np

    npz_path, meta_path = _checkpoint_paths(path)
    if not npz_path.is_file() or not meta_path.is_file():
        raise FileNotFoundError(f"Incomplete simulation checkpoint at {path}")
    from . import shared_replace
    meta = json.loads(shared_replace.read_text(meta_path, encoding="utf-8"))
    if not isinstance(meta, dict) or meta.get("schema") != CHECKPOINT_SCHEMA:
        raise ValueError("Unknown simulation checkpoint schema")
    stored_sig = meta.get("signature")
    unsigned = {k: v for k, v in meta.items() if k != "signature"}
    if stored_sig != canonical_digest(unsigned):
        raise ValueError("Simulation checkpoint metadata signature mismatch")

    expected_digests = meta.get("array_digests") or {}
    loaded = {}
    with np.load(npz_path, allow_pickle=False) as npz:
        for key, exp_hash in sorted(expected_digests.items()):
            if key not in npz.files:
                raise ValueError(f"Checkpoint missing array '{key}'")
            arr = np.asarray(npz[key], dtype=np.float64)
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"Checkpoint array '{key}' contains non-finite values")
            if content_digest(key, arr) != exp_hash:
                raise ValueError(f"Checkpoint array '{key}' digest mismatch (file tampered)")
            loaded[key] = arr

    pos = loaded["pos"]
    vel = loaded["vel"]
    if pos.ndim != 2 or pos.shape[1] != 3 or vel.ndim != 2 or vel.shape[1] != 3:
        raise ValueError("Checkpoint pos/vel arrays must have shape (N, 3)")
    if len(pos) != int(meta["vertex_count"]) or pos.shape != vel.shape:
        raise ValueError("Checkpoint vertex_count mismatch")
    if "pin_targets" in loaded and loaded["pin_targets"].shape != pos.shape:
        raise ValueError("Checkpoint pin_targets shape mismatch")
    return {
        "meta": meta,
        "frame": int(meta["frame"]),
        "prefix_hash": meta["prefix_hash"],
        "pose_digest": meta["pose_digest"],
        "constraints_digest": meta["constraints_digest"],
        "attachment_state": meta["attachment_state"],
        "solver_revision": meta["solver_revision"],
        "settings_digest": meta["settings_digest"],
        "layer_names": list(meta.get("layer_names") or ()),
        "layer_splits": list(meta.get("layer_splits") or ()),
        "pos": pos,
        "vel": vel,
        "pin_targets": loaded.get("pin_targets"),
    }


def verify_prefix_match(
    checkpoint,
    *,
    expected_prefix_hash,
    expected_frame=None,
    expected_solver_revision=None,
    expected_settings_digest=None,
    expected_constraints_digest=None,
):
    """Gate resuming from ``checkpoint`` on exact prefix/solver/settings/constraint identity."""
    meta = checkpoint.get("meta") if isinstance(checkpoint, dict) and "meta" in checkpoint else checkpoint
    mismatches = []
    checks = [
        ("prefix_hash", str(expected_prefix_hash), str(meta.get("prefix_hash", ""))),
    ]
    if expected_frame is not None:
        checks.append(("frame", int(expected_frame), int(meta.get("frame", -1))))
    if expected_solver_revision is not None:
        checks.append(("solver_revision", str(expected_solver_revision), str(meta.get("solver_revision", ""))))
    if expected_settings_digest is not None:
        checks.append(("settings_digest", str(expected_settings_digest), str(meta.get("settings_digest", ""))))
    if expected_constraints_digest is not None:
        checks.append(("constraints_digest", str(expected_constraints_digest), str(meta.get("constraints_digest", ""))))

    for field, want, got in checks:
        if want != got:
            mismatches.append({"field": field, "expected": want, "stored": got})
    return {
        "ok": len(mismatches) == 0,
        "first_changed_input": mismatches[0]["field"] if mismatches else None,
        "mismatches": mismatches,
    }
