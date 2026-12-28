# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Xsens / Movella MVN UDP binary protocol decoder (``MXTP02`` quaternion + position, port 9763).

Stdlib-only. Supports multi-datagram frame reassembly keyed by ``sample_counter`` (top bit ``0x80``
of ``datagram_counter`` marks the final datagram in a frame), both metre and centimetre MVN exports,
and maps all 23 MVN body segments + 40 finger segments to canonical Angelo humanoid roles.
"""

from __future__ import annotations

import math
import struct
import time

from .types import BASIS_XSENS_ZUP, JointTransform, PoseFrame

XSENS_MVN_PORT = 9763
_HEADER_FMT = ">6sIBBBBIH2s"  # 24 bytes: id(6), sample(4), dg(1), n_items(1), timecode(4), avatar_id(1), unused(7) -> exact spec below
_HEADER_SIZE = 24
_SEG_FMT = ">i3f4f"  # 32 bytes: segment_id(i32), x,y,z(3f), qw,qx,qy,qz(4f)
_SEG_SIZE = 32

# Standard Xsens MVN 23-segment humanoid + Manus/Xsens finger segment IDs (1-based in MVN Network Streamer).
XSENS_SEGMENT_ROLES = {
    1: "hips",
    2: "spine",
    3: "spine1",
    4: "chest",
    5: "upperChest",
    6: "neck",
    7: "head",
    8: "rightShoulder",
    9: "rightUpperArm",
    10: "rightLowerArm",
    11: "rightHand",
    12: "leftShoulder",
    13: "leftUpperArm",
    14: "leftLowerArm",
    15: "leftHand",
    16: "rightUpperLeg",
    17: "rightLowerLeg",
    18: "rightFoot",
    19: "rightToes",
    20: "leftUpperLeg",
    21: "leftLowerLeg",
    22: "leftFoot",
    23: "leftToes",
    # Left hand fingers (24..43, MVN Prop/Glove extension)
    24: "leftThumbProximal", 25: "leftThumbIntermediate", 26: "leftThumbDistal",
    28: "leftIndexProximal", 29: "leftIndexIntermediate", 30: "leftIndexDistal",
    32: "leftMiddleProximal", 33: "leftMiddleIntermediate", 34: "leftMiddleDistal",
    36: "leftRingProximal", 37: "leftRingIntermediate", 38: "leftRingDistal",
    40: "leftLittleProximal", 41: "leftLittleIntermediate", 42: "leftLittleDistal",
    # Right hand fingers (44..63)
    44: "rightThumbProximal", 45: "rightThumbIntermediate", 46: "rightThumbDistal",
    48: "rightIndexProximal", 49: "rightIndexIntermediate", 50: "rightIndexDistal",
    52: "rightMiddleProximal", 53: "rightMiddleIntermediate", 54: "rightMiddleDistal",
    56: "rightRingProximal", 57: "rightRingIntermediate", 58: "rightRingDistal",
    60: "rightLittleProximal", 61: "rightLittleIntermediate", 62: "rightLittleDistal",
}


class XsensMvnDecoder:
    """Stateful reassembling decoder for Xsens MVN ``MXTP02`` (quaternion) UDP datagrams."""

    def __init__(self, *, position_unit: str = "auto", max_pending: int = 8):
        self.position_unit = str(position_unit or "auto").lower()  # "m" | "cm" | "auto"
        self._max_pending = max(1, int(max_pending))
        self._pending: dict[tuple[int, int], dict[int, tuple[tuple[float, float, float, float], tuple[float, float, float]]]] = {}
        self._inferred_scale: float | None = None

    def _resolve_scale(self, segments) -> float:
        if self.position_unit == "cm":
            return 0.01
        if self.position_unit == "m":
            return 1.0
        if self._inferred_scale is not None:
            return self._inferred_scale
        # Heuristic on first complete skeleton: human head-to-hips Z span is ~0.4–1.2 m (40–120 cm).
        z_vals = [pos[2] for _, pos in segments.values()]
        if len(z_vals) >= 4:
            span = max(z_vals) - min(z_vals)
            if span > 15.0:
                self._inferred_scale = 0.01
                return 0.01
            if span > 0.1:
                self._inferred_scale = 1.0
                return 1.0
        return 1.0

    def feed(self, data: bytes | bytearray | memoryview, *, t_ns: int | None = None) -> PoseFrame | None:
        """Ingest one UDP datagram; returns a complete ``PoseFrame`` when the final datagram arrives."""
        mv = memoryview(data)
        if len(mv) < _HEADER_SIZE:
            return None
        tag = bytes(mv[:6])
        if tag != b"MXTP02":
            return None

        # Standard MVN 24-byte header:
        # [0:6] ID ("MXTP02"), [6:10] sample_counter (u32), [10] datagram_counter (u8, bit 7 = last),
        # [11] item_count (u8), [12:16] timecode (u32), [16] avatar_id (u8), [17] n_body_segs,
        # [18] n_props, [19] n_finger_segs, [20:22] reserved, [22:24] payload_size (u16).
        sample_counter, dg_byte, item_count, _timecode, avatar_id = struct.unpack_from(">IBBIB", mv, 6)
        is_last = bool(dg_byte & 0x80)
        payload = mv[_HEADER_SIZE:]
        n_possible = len(payload) // _SEG_SIZE
        count = min(int(item_count), n_possible) if item_count > 0 else n_possible
        if count <= 0:
            return None

        key = (int(avatar_id), int(sample_counter))
        bucket = self._pending.setdefault(key, {})
        if len(self._pending) > self._max_pending:
            oldest = next(iter(self._pending))
            if oldest != key:
                self._pending.pop(oldest, None)

        for i in range(count):
            seg_id, px, py, pz, qw, qx, qy, qz = struct.unpack_from(_SEG_FMT, payload, i * _SEG_SIZE)
            if not all(math.isfinite(v) for v in (px, py, pz, qw, qx, qy, qz)):
                continue
            qn = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
            if qn < 1e-6:
                continue
            inv = 1.0 / qn
            bucket[int(seg_id)] = ((qw * inv, qx * inv, qy * inv, qz * inv), (float(px), float(py), float(pz)))

        if not is_last:
            return None

        segments = self._pending.pop(key, {})
        if not segments:
            return None

        scale = self._resolve_scale(segments)
        joints = {}
        props = {}
        for seg_id, (q, pos) in segments.items():
            role = XSENS_SEGMENT_ROLES.get(seg_id)
            if role:
                joints[role] = JointTransform(quat_wxyz=q, pos=pos, conf=1.0)
            elif seg_id > 63:
                props[f"xsens_prop_{seg_id}"] = JointTransform(quat_wxyz=q, pos=pos, conf=1.0)

        return PoseFrame(
            t_ns=time.monotonic_ns() if t_ns is None else int(t_ns),
            source="xsens_mvn",
            basis=BASIS_XSENS_ZUP,
            scale=scale,
            space="world",
            actor_id=f"xsens_{avatar_id}",
            joints=joints,
            props=props,
            frame_index=int(sample_counter),
            conf=1.0,
        )


def encode_xsens_mxtp02(
    segments: dict[int, tuple[tuple[float, float, float], tuple[float, float, float, float]]],
    *,
    sample_counter: int = 1,
    avatar_id: int = 0,
    datagram_index: int = 0,
    is_last: bool = True,
    timecode: int = 0,
) -> bytes:
    """Build a valid ``MXTP02`` datagram (used for deterministic capfile/loopback testing)."""
    items = list(segments.items())
    dg_byte = (datagram_index & 0x7F) | (0x80 if is_last else 0x00)
    payload = bytearray()
    for seg_id, (pos, quat_wxyz) in items:
        payload.extend(struct.pack(
            _SEG_FMT,
            int(seg_id),
            float(pos[0]), float(pos[1]), float(pos[2]),
            float(quat_wxyz[0]), float(quat_wxyz[1]), float(quat_wxyz[2]), float(quat_wxyz[3]),
        ))
    header = bytearray(b"MXTP02")
    header.extend(struct.pack(">IBBIB", int(sample_counter), dg_byte, len(items), int(timecode), int(avatar_id)))
    header.extend(struct.pack(">BBBBBH", len(items), 0, 0, 0, 0, len(payload) & 0xFFFF))
    return bytes(header) + bytes(payload)
