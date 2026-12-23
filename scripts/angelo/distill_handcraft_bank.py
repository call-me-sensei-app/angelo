# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reproducible offline distiller: MIT Handcraft ``hands.glb`` + metadata -> compact Angelo motion bank.

Reads ``hands.glb``, ``catalog.json``, ``bindings.json``, ``LICENSE``, and ``NOTICE`` from a local
checkout or scratch directory of ``kevintngo/handcraft`` (MIT License) and writes:

* ``scripts/addons_core/angelo_agent/assets/handcraft_motion_bank.npz``
* ``scripts/addons_core/angelo_agent/assets/handcraft_catalog.json``
* ``scripts/addons_core/angelo_agent/assets/handcraft_LICENSE.txt``
* ``scripts/addons_core/angelo_agent/assets/handcraft_NOTICE.txt``

Storage layout inside ``handcraft_motion_bank.npz`` (all arrays loaded with ``allow_pickle=False``):
* ``finger_q_xyz_delta``: ``int16 (total_finger_frames, 15, 3)`` — first-order frame-differenced
  hemisphere-aligned (``w >= 0``) quantized local quaternions ``round(xyz * 32767)`` for the 15
  finger joints in canonical order ``index/middle/ring/pinky/thumb 01..03``.
* ``wrist_q_xyz_delta``: ``int16 (total_wrist_frames, 3)`` — same encoding for ``hand_l`` / ``hand_r``.
* ``finger_offsets``: ``uint32 (128, 2)`` — ``[start_frame, frame_count]`` per ``(take_idx * 2 + side_idx)``.
* ``wrist_offsets``: ``uint32 (128, 2)`` — ``[start_frame, frame_count]`` per ``(take_idx * 2 + side_idx)``.
* ``bind_rot_l`` / ``bind_rot_r``: ``float32 (16, 4)`` — bind local quaternions ``xyzw`` for
  ``[hand, index_01..03, middle_01..03, ring_01..03, pinky_01..03, thumb_01..03]``.
* ``bind_trans_l`` / ``bind_trans_r``: ``float32 (16, 3)`` — bind local translations (metres).
* ``distal_lengths_m``: ``float32 (5, 3)`` — proximal/middle/distal segment lengths in metres.
"""

import argparse
import hashlib
import json
import shutil
import struct
from pathlib import Path

import numpy as np

CONVERTER_VERSION = 1
FINGER_ROLES = ("index", "middle", "ring", "pinky", "thumb")
JOINT_SLOTS = tuple(f"{role}_{seg:02d}" for role in FINGER_ROLES for seg in (1, 2, 3))
ALL_SLOTS = ("hand",) + JOINT_SLOTS


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_glb(path):
    data = Path(path).read_bytes()
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise ValueError(f"Invalid GLB header in {path}")
    jlen, jtype = struct.unpack_from("<I4s", data, 12)
    if jtype != b"JSON":
        raise ValueError("Missing JSON chunk")
    gltf = json.loads(data[20:20 + jlen].decode("utf-8"))
    off = 20 + jlen
    blen, btype = struct.unpack_from("<I4s", data, off)
    if btype != b"BIN\x00":
        raise ValueError("Missing BIN chunk")
    blob = data[off + 8:off + 8 + blen]
    return gltf, blob


def _read_accessor(gltf, blob, idx):
    acc = gltf["accessors"][idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    cnt = int(acc["count"])
    dt = {5126: np.float32, 5123: np.uint16, 5125: np.uint32}[int(acc["componentType"])]
    comp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    arr = np.frombuffer(blob, dtype=dt, count=cnt * comp, offset=off)
    return arr.reshape(cnt, comp).copy() if comp > 1 else arr.copy()


def _encode_quats_delta(quats_xyzw):
    """Hemisphere-align ``w >= 0``, quantize ``xyz`` to ``int16``, and first-order delta-encode."""
    q = np.asarray(quats_xyzw, dtype=np.float64)
    q = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    neg = q[..., 3] < 0.0
    q[neg] = -q[neg]
    q_i16 = np.round(np.clip(q[..., :3], -1.0, 1.0) * 32767.0).astype(np.int16)
    xyz_rec = q_i16.astype(np.float64) / 32767.0
    w_rec = np.sqrt(np.maximum(0.0, 1.0 - np.sum(xyz_rec * xyz_rec, axis=-1, keepdims=True)))
    q_rec = np.concatenate([xyz_rec, w_rec], axis=-1)
    dot = np.clip(np.abs(np.sum(q * q_rec, axis=-1)), 0.0, 1.0)
    max_err = float(np.degrees(2.0 * np.arccos(dot)).max()) if dot.size else 0.0
    delta = np.empty_like(q_i16)
    delta[0] = q_i16[0]
    if len(q_i16) > 1:
        delta[1:] = (q_i16[1:].astype(np.int32) - q_i16[:-1].astype(np.int32)).astype(np.int16)
    return delta, max_err


def distill(src_dir, out_dir, *, source_revision="kevintngo/handcraft@main"):
    src = Path(src_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    glb_path = src / "hands.glb"
    cat_path = src / "handcraft_catalog.json"
    if not cat_path.is_file():
        cat_path = src / "catalog.json"
    bind_path = src / "handcraft_bindings.json"
    if not bind_path.is_file():
        bind_path = src / "bindings.json"
    lic_path = src / "handcraft_LICENSE"
    if not lic_path.is_file():
        lic_path = src / "LICENSE"
    not_path = src / "handcraft_NOTICE"
    if not not_path.is_file():
        not_path = src / "NOTICE"

    gltf, blob = _parse_glb(glb_path)
    catalog = json.loads(cat_path.read_text(encoding="utf-8"))
    bindings = json.loads(bind_path.read_text(encoding="utf-8"))
    anims_by_name = {a["name"]: a for a in gltf.get("animations", ())}
    nodes = gltf.get("nodes", [])

    def _pack_bind(side):
        bmap = {b["joint"]: b for b in bindings["bones"][side]}
        rot = np.zeros((16, 4), dtype=np.float32)
        trn = np.zeros((16, 3), dtype=np.float32)
        for idx, slot in enumerate(ALL_SLOTS):
            rec = bmap[f"{slot}_{side}"]
            rot[idx] = np.asarray(rec["bindRotation"], dtype=np.float32)
            trn[idx] = np.asarray(rec["bindTranslation"], dtype=np.float32)
        return rot, trn

    bind_rot_l, bind_trans_l = _pack_bind("l")
    bind_rot_r, bind_trans_r = _pack_bind("r")
    distal_lengths = np.asarray(bindings["lengthsM"], dtype=np.float32)

    takes = catalog["takes"]
    n_takes = len(takes)
    finger_chunks = []
    wrist_chunks = []
    finger_offsets = np.zeros((n_takes * 2, 2), dtype=np.uint32)
    wrist_offsets = np.zeros((n_takes * 2, 2), dtype=np.uint32)
    f_cursor = 0
    w_cursor = 0
    max_err_deg = 0.0

    out_takes = []
    for ti, take in enumerate(takes):
        expected_frames = int(take["frames"])
        for si, side in enumerate(("l", "r")):
            slot_idx = ti * 2 + si
            h_name = take["handClips"][side]
            w_name = take["wristClips"][side]
            h_anim = anims_by_name[h_name]
            w_anim = anims_by_name[w_name]

            # Build (N, 15, 4) finger tensor in canonical JOINT_SLOTS order.
            f_arr = np.zeros((expected_frames, 15, 4), dtype=np.float32)
            seen = set()
            for ch in h_anim["channels"]:
                jname = nodes[ch["target"]["node"]]["name"]
                suffix = f"_{side}"
                if not jname.endswith(suffix):
                    raise ValueError(f"Unexpected joint {jname!r} in {h_name}")
                stem = jname[:-len(suffix)]
                jidx = JOINT_SLOTS.index(stem)
                q = _read_accessor(gltf, blob, h_anim["samplers"][ch["sampler"]]["output"])
                if len(q) != expected_frames:
                    raise ValueError(f"Frame count mismatch in {h_name}/{jname}: {len(q)} != {expected_frames}")
                f_arr[:, jidx, :] = q
                seen.add(jidx)
            if len(seen) != 15:
                raise ValueError(f"Incomplete finger channels in {h_name}: {len(seen)}/15")
            f_delta, err_f = _encode_quats_delta(f_arr)
            max_err_deg = max(max_err_deg, err_f)
            finger_chunks.append(f_delta)
            finger_offsets[slot_idx] = (f_cursor, expected_frames)
            f_cursor += expected_frames

            w_ch = w_anim["channels"][0]
            w_q = _read_accessor(gltf, blob, w_anim["samplers"][w_ch["sampler"]]["output"])
            if len(w_q) != expected_frames:
                raise ValueError(f"Wrist frame count mismatch in {w_name}: {len(w_q)} != {expected_frames}")
            w_delta, err_w = _encode_quats_delta(w_q)
            max_err_deg = max(max_err_deg, err_w)
            wrist_chunks.append(w_delta)
            wrist_offsets[slot_idx] = (w_cursor, expected_frames)
            w_cursor += expected_frames

        rec = {
            "index": ti,
            "id": take["id"],
            "label": take["label"],
            "group": take["group"],
            "description": take.get("description", ""),
            "loop": bool(take.get("loop", False)),
            "frames": expected_frames,
            "duration": float(take.get("duration", (expected_frames - 1) / 60.0)),
            "entry": take.get("entry", "rest"),
            "exit": take.get("exit", "rest"),
            "events": take.get("events", []),
            "contacts": take.get("contacts", []),
            "prop": take.get("prop"),
        }
        if take.get("partner"):
            rec["partner"] = take["partner"]
        if take.get("synchronization"):
            rec["synchronization"] = take["synchronization"]
        if take.get("interaction"):
            rec["interaction"] = take["interaction"]
        out_takes.append(rec)

    npz_path = out / "handcraft_motion_bank.npz"
    np.savez_compressed(
        npz_path,
        finger_q_xyz_delta=np.concatenate(finger_chunks, axis=0),
        wrist_q_xyz_delta=np.concatenate(wrist_chunks, axis=0),
        finger_offsets=finger_offsets,
        wrist_offsets=wrist_offsets,
        bind_rot_l=bind_rot_l,
        bind_rot_r=bind_rot_r,
        bind_trans_l=bind_trans_l,
        bind_trans_r=bind_trans_r,
        distal_lengths_m=distal_lengths,
    )

    shutil.copyfile(lic_path, out / "handcraft_LICENSE.txt")
    shutil.copyfile(not_path, out / "handcraft_NOTICE.txt")

    cat_out = {
        "schema": "angelo-handcraft-bank/1",
        "converter_version": CONVERTER_VERSION,
        "source_revision": source_revision,
        "source_license": "MIT",
        "source_sha256": {
            "hands.glb": _sha256_file(glb_path),
            "catalog.json": _sha256_file(cat_path),
            "bindings.json": _sha256_file(bind_path),
        },
        "bank_sha256": _sha256_file(npz_path),
        "rate": int(catalog.get("rate", 60)),
        "groups": list(catalog.get("groups", ())),
        "joint_slots": list(JOINT_SLOTS),
        "frame": bindings["frame"],
        "end_at_distal_local_x": bool(bindings.get("endAtDistalLocalX", True)),
        "max_quantization_error_deg": round(max_err_deg, 5),
        "takes": out_takes,
    }
    cat_out_path = out / "handcraft_catalog.json"
    cat_out_path.write_text(json.dumps(cat_out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Distilled {n_takes} takes (256 clips, {f_cursor} frames) -> "
        f"{npz_path.name} ({npz_path.stat().st_size:,} B), "
        f"{cat_out_path.name} ({cat_out_path.stat().st_size:,} B), "
        f"max_err={max_err_deg:.5f} deg"
    )


def main():
    ap = argparse.ArgumentParser(description="Distill MIT Handcraft hands.glb into Angelo motion bank.")
    ap.add_argument("--src", required=True, help="Directory with hands.glb, catalog.json, bindings.json, LICENSE, NOTICE")
    ap.add_argument("--out", required=True, help="Destination assets directory")
    args = ap.parse_args()
    distill(args.src, args.out)


if __name__ == "__main__":
    main()
