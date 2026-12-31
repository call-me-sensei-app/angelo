#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Distill MIT-licensed Ajian Motion 6.3.1+ examples and synthetic PhaseNetwork weights into
SHA-256-verified compressed .npz assets for Angelo v4.1.0.

Strictly excludes all non-commercial character assets (Ajian-AC02.ajian, Start.html).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import struct

import numpy as np


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _hemisphere_align_quats(q: np.ndarray) -> np.ndarray:
    """Align [T, J, 4] XYZW quaternions so w >= 0 (minimal-error int16 XYZ encoding)."""
    q = np.asarray(q, dtype=np.float64).copy()
    norms = np.linalg.norm(q, axis=-1, keepdims=True)
    q /= np.maximum(norms, 1e-12)
    flip = q[..., 3] < 0.0
    q[flip] *= -1.0
    return q


def _encode_quats_i16(q: np.ndarray) -> tuple[np.ndarray, float]:
    """Encode hemisphere-aligned [T, J, 4] XYZW quaternions to int16 XYZW (no w≈0 sqrt singularity)."""
    qa = _hemisphere_align_quats(q)
    xyzw_i16 = np.clip(np.round(qa * 32767.0), -32767, 32767).astype(np.int16)
    q_dec = xyzw_i16.astype(np.float64) / 32767.0
    q_dec /= np.maximum(np.linalg.norm(q_dec, axis=-1, keepdims=True), 1e-12)
    dots = np.clip(np.abs(np.sum(qa * q_dec, axis=-1)), 0.0, 1.0)
    max_deg = float(np.degrees(2.0 * np.arccos(dots)).max())
    return xyzw_i16, max_deg


def distill(source_repo: Path, assets_dir: Path, source_revision: str) -> dict:
    assets_dir.mkdir(parents=True, exist_ok=True)
    idx_path = source_repo / "examples" / "index.json"
    model_path = source_repo / "model" / "synthetic.json"
    lic_path = source_repo / "LICENSE"
    notice_path = source_repo / "NOTICE.md"

    for p in (idx_path, model_path, lic_path):
        if not p.is_file():
            raise FileNotFoundError(f"Required MIT source file missing: {p}")

    # 1. Distill the 15 MIT full-body tracks + prop paths into ajian_motion_bank.npz
    index = json.loads(idx_path.read_text(encoding="utf-8"))
    bank_arrays: dict[str, np.ndarray] = {}
    catalog_clips: list[dict] = []
    max_quant_deg = 0.0

    for entry in index:
        if entry.get("solver") != "clip":
            continue
        clip_id = str(entry["id"])
        clip_path = source_repo / entry["path"]
        raw = json.loads(clip_path.read_text(encoding="utf-8"))
        poses = np.asarray(raw["poses"], dtype=np.float64)
        if poses.ndim != 2 or poses.shape[1] != 207:
            raise ValueError(f"Unexpected pose shape in {clip_id}: {poses.shape}")
        roots = poses[:, :3].astype(np.float32)
        quats = poses[:, 3:].reshape(len(poses), 51, 4)
        q_i16, err_deg = _encode_quats_i16(quats)
        max_quant_deg = max(max_quant_deg, err_deg)

        key_safe = clip_id.replace("-", "_")
        bank_arrays[f"clip__{key_safe}__root"] = roots
        bank_arrays[f"clip__{key_safe}__qxyzw"] = q_i16

        prop_meta: list[dict] = []
        raw_props = raw.get("props")
        if isinstance(raw_props, dict):
            for pname, pval in raw_props.items():
                if isinstance(pval, dict) and "xyz_xyzw" in pval:
                    arr = np.asarray(pval["xyz_xyzw"], dtype=np.float32)
                    if arr.ndim == 2 and arr.shape[1] >= 7:
                        prop_meta.append({
                            "name": str(pname),
                            "shape": str(pval.get("shape") or "box"),
                            "parameter": float(pval.get("parameter") or 0.0),
                        })
                        bank_arrays[f"prop__{key_safe}__{pname}"] = arr[:, :7]
                else:
                    arr = np.asarray(pval, dtype=np.float32)
                    if arr.ndim == 2 and arr.shape[1] >= 7:
                        prop_meta.append({"name": str(pname), "shape": "box", "parameter": 0.0})
                        bank_arrays[f"prop__{key_safe}__{pname}"] = arr[:, :7]

        duration = float(raw["duration"])
        fps = round((len(poses) - 1) / duration, 3) if duration > 0 and len(poses) > 1 else 30.0
        catalog_clips.append({
            "id": clip_id,
            "key": key_safe,
            "title": str(entry.get("title") or clip_id),
            "group": str(entry.get("group") or "Moving"),
            "source": str(entry.get("source") or "Procedural"),
            "duration": round(duration, 6),
            "frames": int(len(poses)),
            "fps": fps,
            "props": prop_meta,
            "has_kitchen": bool("kitchen" in raw),
        })

    bank_path = assets_dir / "ajian_motion_bank.npz"
    np.savez_compressed(bank_path, **bank_arrays)
    bank_sha256 = _sha256_file(bank_path)

    # 2. Distill PhaseNetwork synthetic.json weights as exact float32 into ajian_motion_weights.npz
    model_raw = json.loads(model_path.read_text(encoding="utf-8"))
    raw_bytes = base64.b64decode(model_raw["weights"])
    total_floats = int(model_raw["count"])
    if len(raw_bytes) != total_floats * 4:
        raise ValueError(f"Weight byte size mismatch: {len(raw_bytes)} vs {total_floats * 4}")
    flat_f32 = np.frombuffer(raw_bytes, dtype="<f4").copy()
    weight_arrays: dict[str, np.ndarray] = {}
    weight_keys: list[str] = []
    for name, offset, count in model_raw["names"]:
        arr = flat_f32[int(offset) : int(offset) + int(count)].copy()
        if not np.isfinite(arr).all():
            raise ValueError(f"Non-finite weight in {name}")
        weight_arrays[str(name)] = arr
        weight_keys.append(str(name))

    weights_path = assets_dir / "ajian_motion_weights.npz"
    np.savez_compressed(weights_path, **weight_arrays)
    weights_sha256 = _sha256_file(weights_path)

    # 3. Write MIT license, notice, and catalog JSON
    license_out = assets_dir / "ajian_motion_LICENSE.txt"
    license_out.write_text(lic_path.read_text(encoding="utf-8"), encoding="utf-8")

    notice_lines = [
        "Ajian Motion (MIT Subset) — Third-Party Notice for Angelo",
        "=========================================================",
        "",
        "Upstream project: https://github.com/Ajian-Motion/ajian-motion",
        "Author / Maintainer: TY (@dycwjb5992363 / ycwdjb599-hub) & Ajian Motion contributors",
        f"Source revision: {source_revision}",
        "License: MIT License (see ajian_motion_LICENSE.txt)",
        "",
        "Bundled MIT Assets (commercial-output safe):",
        f"  - ajian_motion_bank.npz    (15 MIT motion tracks + prop paths)  SHA-256: {bank_sha256}",
        f"  - ajian_motion_weights.npz (PhaseNetwork synthetic fp32 weights) SHA-256: {weights_sha256}",
        "  - Pure-NumPy port of neutral 51-joint rig, locomotion/run/sprint/compose controllers,",
        "    and PhaseNetwork + Rebuild63 + Motion62 sparse solver.",
        "",
        "Excluded Non-Commercial Assets:",
        "  - Ajian-AC02.ajian, Start.html, and all Ajian Character License 1.0 assets are",
        "    strictly NOT bundled, mirrored, or referenced by Angelo.",
        "",
    ]
    if notice_path.is_file():
        notice_lines.append("Upstream NOTICE.md excerpt (MIT License Map):")
        notice_lines.append("-" * 45)
        for line in notice_path.read_text(encoding="utf-8").splitlines()[:18]:
            notice_lines.append(line)
        notice_lines.append("")
    (assets_dir / "ajian_motion_NOTICE.txt").write_text("\n".join(notice_lines), encoding="utf-8")

    catalog = {
        "schema": "angelo-ajian-motion-bank/1",
        "source_repo": "https://github.com/Ajian-Motion/ajian-motion",
        "source_author": "TY (@dycwjb5992363 / ycwdjb599-hub)",
        "source_license": "MIT",
        "source_revision": source_revision,
        "bank_sha256": bank_sha256,
        "weights_sha256": weights_sha256,
        "weights_dtype": "float32",
        "weights_param_count": total_floats,
        "weights_keys": weight_keys,
        "max_quantization_error_deg": round(max_quant_deg, 6),
        "groups": sorted({c["group"] for c in catalog_clips}),
        "gait_controllers": ["walk", "run", "sprint"],
        "clips": catalog_clips,
    }
    catalog_path = assets_dir / "ajian_motion_catalog.json"
    catalog_path.write_text(json.dumps(catalog, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return {
        "clips": len(catalog_clips),
        "bank_bytes": bank_path.stat().st_size,
        "weights_bytes": weights_path.stat().st_size,
        "max_quant_error_deg": round(max_quant_deg, 6),
        "bank_sha256": bank_sha256,
        "weights_sha256": weights_sha256,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--assets-dir", type=Path, required=True)
    ap.add_argument("--revision", default="094e335ac1611b89491a735a37c0c8d267dc2167")
    args = ap.parse_args()
    summary = distill(args.source, args.assets_dir, args.revision)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
