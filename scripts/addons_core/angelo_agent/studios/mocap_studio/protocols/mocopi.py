# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sony Mocopi MMF/UDP nested length-tag chunk binary protocol decoder (port 12351).

Stdlib-only. Every chunk header is ``<I4s`` (little-endian payload length + 4-byte ASCII tag) with
strict parent-length bounds checking. Holds incoming ``fram`` packets until the ``skdf`` skeleton
definition arrives (or decodes immediately once ``skdf`` has been received).
"""

from __future__ import annotations

import math
import struct
import time

from .types import BASIS_RH_YUP, JointTransform, PoseFrame

MOCOPI_PORT = 12351
_MAX_DEPTH = 8
_MAX_PENDING_FRAMES = 32

# Standard Sony Mocopi 27-joint bone ID -> canonical Angelo humanoid role mapping.
MOCOPI_BONE_ROLES = {
    0: "hips",
    1: "spine",
    2: "spine1",
    3: "chest",
    4: "upperChest",
    5: "spine3",
    6: "spine4",
    7: "chest_top",
    8: "neck",
    9: "neck1",
    10: "head",
    11: "leftShoulder",
    12: "leftUpperArm",
    13: "leftLowerArm",
    14: "leftHand",
    15: "rightShoulder",
    16: "rightUpperArm",
    17: "rightLowerArm",
    18: "rightHand",
    19: "leftUpperLeg",
    20: "leftLowerLeg",
    21: "leftFoot",
    22: "leftToes",
    23: "rightUpperLeg",
    24: "rightLowerLeg",
    25: "rightFoot",
    26: "rightToes",
}


def iter_chunks(mv: memoryview, start: int = 0, end: int | None = None):
    """Yield ``(tag_bytes, payload_memoryview)`` strictly bounded by ``[start, end]``."""
    limit = len(mv) if end is None else min(len(mv), int(end))
    pos = int(start)
    while pos + 8 <= limit:
        length, tag = struct.unpack_from("<I4s", mv, pos)
        pos += 8
        if length > limit - pos:
            raise ValueError(f"Mocopi chunk {tag!r} length {length} overflows parent boundary {limit - pos}")
        yield tag, mv[pos:pos + length]
        pos += length


class MocopiDecoder:
    """Stateful Sony Mocopi MMF/UDP decoder that caches ``skdf`` before emitting ``fram`` poses."""

    def __init__(self, *, require_skdf: bool = True):
        self.require_skdf = bool(require_skdf)
        self.skeleton_parents: dict[int, int] = {}
        self.skeleton_ready = False
        self._held_frames: list[tuple[bytes, int | None]] = []

    def feed(self, data: bytes | bytearray | memoryview, *, t_ns: int | None = None) -> PoseFrame | None:
        """Ingest one Mocopi UDP packet; returns latest decoded ``PoseFrame`` when ready."""
        mv = memoryview(data)
        if len(mv) < 8:
            return None
        try:
            top = dict(iter_chunks(mv))
        except ValueError:
            return None

        if b"skdf" in top:
            self._parse_skdf(top[b"skdf"])
            latest = None
            held = self._held_frames
            self._held_frames = []
            for raw_fram, held_t in held:
                pf = self._parse_fram(memoryview(raw_fram), t_ns=held_t)
                if pf is not None:
                    latest = pf
            return latest

        if b"fram" in top:
            if self.require_skdf and not self.skeleton_ready:
                if len(self._held_frames) >= _MAX_PENDING_FRAMES:
                    self._held_frames.pop(0)
                self._held_frames.append((bytes(top[b"fram"]), t_ns))
                return None
            return self._parse_fram(top[b"fram"], t_ns=t_ns)

        return None

    def _parse_skdf(self, skdf_mv: memoryview) -> None:
        try:
            for tag, payload in iter_chunks(skdf_mv):
                if tag == b"bons":
                    for btag, bdata in iter_chunks(payload):
                        if btag == b"bndt":
                            bid = pid = None
                            for ftag, fdata in iter_chunks(bdata):
                                if ftag == b"bnid" and len(fdata) >= 2:
                                    (bid,) = struct.unpack_from("<H", fdata, 0)
                                elif ftag == b"pbid" and len(fdata) >= 2:
                                    (pid,) = struct.unpack_from("<h", fdata, 0)
                            if bid is not None:
                                self.skeleton_parents[int(bid)] = -1 if pid is None else int(pid)
        except ValueError:
            return
        if self.skeleton_parents:
            self.skeleton_ready = True

    def _parse_fram(self, fram_mv: memoryview, *, t_ns: int | None = None) -> PoseFrame | None:
        frame_num = 0
        joints: dict[str, JointTransform] = {}
        try:
            for tag, payload in iter_chunks(fram_mv):
                if tag == b"fnum" and len(payload) >= 4:
                    (frame_num,) = struct.unpack_from("<I", payload, 0)
                elif tag == b"btrs":
                    for btag, bdata in iter_chunks(payload):
                        if btag != b"btdt":
                            continue
                        bid = None
                        tran = None
                        for ftag, fdata in iter_chunks(bdata):
                            if ftag == b"bnid" and len(fdata) >= 2:
                                (bid,) = struct.unpack_from("<H", fdata, 0)
                            elif ftag == b"tran" and len(fdata) >= 28:
                                # Mocopi tran: 7 floats: qx, qy, qz, qw, px, py, pz
                                tran = struct.unpack_from("<7f", fdata, 0)
                        if bid is None or tran is None:
                            continue
                        qx, qy, qz, qw, px, py, pz = tran
                        if not all(math.isfinite(v) for v in (qx, qy, qz, qw, px, py, pz)):
                            continue
                        qn = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
                        if qn < 1e-6:
                            continue
                        inv = 1.0 / qn
                        role = MOCOPI_BONE_ROLES.get(int(bid), f"mocopi_bone_{bid}")
                        joints[role] = JointTransform(
                            quat_wxyz=(qw * inv, qx * inv, qy * inv, qz * inv),
                            pos=(float(px), float(py), float(pz)),
                            conf=1.0,
                        )
        except ValueError:
            return None

        if not joints:
            return None

        return PoseFrame(
            t_ns=time.monotonic_ns() if t_ns is None else int(t_ns),
            source="sony_mocopi",
            basis=BASIS_RH_YUP,
            scale=1.0,
            space="local",
            actor_id="mocopi_0",
            joints=joints,
            frame_index=int(frame_num),
            conf=1.0,
        )


def _pack_chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack("<I4s", len(payload), tag[:4]) + payload


def encode_mocopi_skdf(bone_parents: dict[int, int] | None = None) -> bytes:
    """Build a valid Sony Mocopi ``skdf`` skeleton definition packet."""
    parents = bone_parents if bone_parents is not None else {0: -1, 1: 0, 8: 1, 10: 8}
    bons_buf = bytearray()
    for bid, pid in parents.items():
        bndt = _pack_chunk(b"bnid", struct.pack("<H", int(bid))) + _pack_chunk(b"pbid", struct.pack("<h", int(pid)))
        bons_buf.extend(_pack_chunk(b"bndt", bndt))
    skdf = _pack_chunk(b"bons", bytes(bons_buf))
    return _pack_chunk(b"head", b"MMF1") + _pack_chunk(b"skdf", skdf)


def encode_mocopi_frame(
    bones: dict[int, tuple[tuple[float, float, float, float], tuple[float, float, float]]],
    *,
    frame_num: int = 1,
) -> bytes:
    """Build a valid Sony Mocopi ``fram`` packet (``bones[id] = (quat_xyzw, pos_xyz)``)."""
    btrs_buf = bytearray()
    for bid, (qxyzw, pos) in bones.items():
        tran = struct.pack(
            "<7f",
            float(qxyzw[0]), float(qxyzw[1]), float(qxyzw[2]), float(qxyzw[3]),
            float(pos[0]), float(pos[1]), float(pos[2]),
        )
        btdt = _pack_chunk(b"bnid", struct.pack("<H", int(bid))) + _pack_chunk(b"tran", tran)
        btrs_buf.extend(_pack_chunk(b"btdt", btdt))
    fram = _pack_chunk(b"fnum", struct.pack("<I", int(frame_num))) + _pack_chunk(b"btrs", bytes(btrs_buf))
    return _pack_chunk(b"head", b"MMF1") + _pack_chunk(b"fram", fram)
