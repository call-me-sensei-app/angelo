# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OptiTrack NatNet UDP binary protocol decoder (ports 1510 command / 1511 data).

Stdlib-only. Little-endian wire format, ``xyzw`` quaternions converted to ``wxyz``, versioned layout
(NatNet 3.x and 4.1+ optional section byte sizes), bone IDs unpacked ``(skeleton_id = id >> 16,
bone_id = id & 0xFFFF)``, rigid-body props and tracking-valid flag enforcement.
"""

from __future__ import annotations

import math
import struct
import time

from .types import BASIS_RH_YUP, JointTransform, PoseFrame

NATNET_COMMAND_PORT = 1510
NATNET_DATA_PORT = 1511
NAT_CONNECT = 0
NAT_SERVERINFO = 1
NAT_MODELDEF = 5
NAT_FRAMEOFDATA = 7

# Standard OptiTrack Motive 21-bone baseline skeleton indices (1-based bone_id within skeleton).
OPTITRACK_BONE_ROLES = {
    1: "hips",
    2: "spine",
    3: "chest",
    4: "neck",
    5: "head",
    6: "leftShoulder",
    7: "leftUpperArm",
    8: "leftLowerArm",
    9: "leftHand",
    10: "rightShoulder",
    11: "rightUpperArm",
    12: "rightLowerArm",
    13: "rightHand",
    14: "leftUpperLeg",
    15: "leftLowerLeg",
    16: "leftFoot",
    17: "leftToes",
    18: "rightUpperLeg",
    19: "rightLowerLeg",
    20: "rightFoot",
    21: "rightToes",
}


class NatNetDecoder:
    """Version-aware OptiTrack NatNet UDP decoder (supports NatNet 3.0–4.2+ frame packets)."""

    def __init__(self, *, version: tuple[int, int] = (4, 1)):
        self.version = (int(version[0]), int(version[1]))
        self.server_name = ""
        self.rigid_body_names: dict[int, str] = {}
        self.skeleton_names: dict[int, str] = {}

    @property
    def has_section_sizes(self) -> bool:
        return self.version >= (4, 1)

    @staticmethod
    def build_connect_packet() -> bytes:
        """Build a NatNet ``NAT_CONNECT`` handshake datagram (sent on command port 1510)."""
        return struct.pack("<HH", NAT_CONNECT, 0)

    def _read_cstr(self, mv: memoryview, pos: int) -> tuple[str, int]:
        raw = bytes(mv[pos:])
        nul = raw.find(b"\x00")
        if nul < 0:
            raise ValueError("Unterminated NatNet C-string")
        return raw[:nul].decode("utf-8", errors="replace"), pos + nul + 1

    def feed(self, data: bytes | bytearray | memoryview, *, t_ns: int | None = None) -> PoseFrame | None:
        """Decode one NatNet UDP datagram; returns primary ``PoseFrame`` for ``NAT_FRAMEOFDATA`` else ``None``."""
        frames = self.feed_multi(data, t_ns=t_ns)
        return frames[0] if frames else None

    def feed_multi(self, data: bytes | bytearray | memoryview, *, t_ns: int | None = None) -> list[PoseFrame]:
        """Decode one NatNet UDP datagram into one ``PoseFrame`` per tracked skeleton (multi-person)."""
        mv = memoryview(data)
        if len(mv) < 4:
            return []
        msg_id, payload_size = struct.unpack_from("<HH", mv, 0)
        if 4 + payload_size > len(mv):
            return []
        body = mv[4:4 + payload_size]

        if msg_id == NAT_SERVERINFO:
            self._parse_server_info(body)
            return []
        if msg_id == NAT_FRAMEOFDATA:
            return self._parse_frame_of_data_multi(body, t_ns=t_ns)
        return []

    def _parse_server_info(self, body: memoryview) -> None:
        if len(body) < 268:
            return
        name_raw = bytes(body[:256]).split(b"\x00", 1)[0]
        self.server_name = name_raw.decode("utf-8", errors="replace")
        # Offset 260: NatNet version 4 bytes (major, minor, build, rev)
        major, minor = body[260], body[261]
        if major >= 2:
            self.version = (int(major), int(minor))

    def _parse_frame_of_data(self, mv: memoryview, *, t_ns: int | None = None) -> PoseFrame | None:
        frames = self._parse_frame_of_data_multi(mv, t_ns=t_ns)
        return frames[0] if frames else None

    def _parse_frame_of_data_multi(self, mv: memoryview, *, t_ns: int | None = None) -> list[PoseFrame]:
        n = len(mv)
        pos = 0
        if pos + 8 > n:
            return []
        (frame_num, n_markerset) = struct.unpack_from("<ii", mv, pos)
        pos += 8
        if n_markerset < 0 or n_markerset > 256:
            return []

        markers: dict[str, tuple[float, float, float]] = {}
        try:
            if self.has_section_sizes and pos + 4 <= n:
                (_ms_bytes,) = struct.unpack_from("<i", mv, pos)
                pos += 4
            for _ in range(n_markerset):
                mname, pos = self._read_cstr(mv, pos)
                if pos + 4 > n:
                    return []
                (n_m,) = struct.unpack_from("<i", mv, pos)
                pos += 4
                if n_m < 0 or pos + n_m * 12 > n:
                    return []
                for mi in range(n_m):
                    mx, my, mz = struct.unpack_from("<3f", mv, pos)
                    pos += 12
                    if all(math.isfinite(v) for v in (mx, my, mz)):
                        markers[f"{mname}:{mi}"] = (float(mx), float(my), float(mz))

            # Unlabeled markers
            if pos + 4 > n:
                return []
            (n_unlabeled,) = struct.unpack_from("<i", mv, pos)
            pos += 4
            if n_unlabeled < 0:
                return []
            if self.has_section_sizes and pos + 4 <= n:
                pos += 4
            if pos + n_unlabeled * 12 > n:
                return []
            pos += n_unlabeled * 12

            # Rigid bodies (props / cameras / trackers)
            if pos + 4 > n:
                return []
            (n_rb,) = struct.unpack_from("<i", mv, pos)
            pos += 4
            if n_rb < 0 or n_rb > 512:
                return []
            if self.has_section_sizes and pos + 4 <= n:
                pos += 4
            props: dict[str, JointTransform] = {}
            for _ in range(n_rb):
                if pos + 38 > n:
                    return []
                rb_id, px, py, pz, qx, qy, qz, qw, mean_err, params = struct.unpack_from("<i3f4ffH", mv, pos)
                pos += 38
                tracking_valid = bool(params & 0x01)
                if not tracking_valid:
                    continue
                if not all(math.isfinite(v) for v in (px, py, pz, qx, qy, qz, qw)):
                    continue
                qn = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
                if qn < 1e-6:
                    continue
                inv = 1.0 / qn
                pname = self.rigid_body_names.get(rb_id, f"rigid_body_{rb_id}")
                props[pname] = JointTransform(
                    quat_wxyz=(qw * inv, qx * inv, qy * inv, qz * inv),
                    pos=(float(px), float(py), float(pz)),
                    conf=max(0.0, min(1.0, 1.0 - float(mean_err) * 10.0)) if math.isfinite(mean_err) else 1.0,
                )

            # Skeletons — decode ALL tracked skeletons for multi-person live capture!
            skeleton_frames: list[tuple[str, dict[str, JointTransform]]] = []
            if pos + 4 <= n:
                (n_skel,) = struct.unpack_from("<i", mv, pos)
                pos += 4
                if n_skel < 0 or n_skel > 64:
                    return []
                if self.has_section_sizes and pos + 4 <= n:
                    pos += 4
                for _si in range(n_skel):
                    if pos + 8 > n:
                        return []
                    skel_id, n_bones = struct.unpack_from("<ii", mv, pos)
                    pos += 8
                    if n_bones < 0 or n_bones > 256:
                        return []
                    aid = self.skeleton_names.get(skel_id, f"natnet_skel_{skel_id}")
                    s_joints: dict[str, JointTransform] = {}
                    for _ in range(n_bones):
                        if pos + 38 > n:
                            return []
                        packed_id, px, py, pz, qx, qy, qz, qw, mean_err, params = struct.unpack_from("<i3f4ffH", mv, pos)
                        pos += 38
                        tracking_valid = bool(params & 0x01)
                        if not tracking_valid:
                            continue
                        if not all(math.isfinite(v) for v in (px, py, pz, qx, qy, qz, qw)):
                            continue
                        qn = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
                        if qn < 1e-6:
                            continue
                        inv = 1.0 / qn
                        bone_id = packed_id & 0xFFFF
                        role = OPTITRACK_BONE_ROLES.get(bone_id, f"bone_{bone_id}")
                        s_joints[role] = JointTransform(
                            quat_wxyz=(qw * inv, qx * inv, qy * inv, qz * inv),
                            pos=(float(px), float(py), float(pz)),
                            conf=1.0,
                        )
                    if s_joints:
                        skeleton_frames.append((aid, s_joints))
        except (struct.error, ValueError):
            return []

        ts = time.monotonic_ns() if t_ns is None else int(t_ns)
        if skeleton_frames:
            out: list[PoseFrame] = []
            for idx, (aid, s_joints) in enumerate(skeleton_frames):
                out.append(PoseFrame(
                    t_ns=ts,
                    source="optitrack_natnet",
                    basis=BASIS_RH_YUP,
                    scale=1.0,
                    space="world",
                    actor_id=aid,
                    joints=s_joints,
                    props=props if idx == 0 else {},
                    markers=markers if idx == 0 else {},
                    frame_index=int(frame_num),
                    conf=1.0,
                ))
            return out

        if not props and not markers:
            return []

        return [PoseFrame(
            t_ns=ts,
            source="optitrack_natnet",
            basis=BASIS_RH_YUP,
            scale=1.0,
            space="world",
            actor_id="natnet_0",
            joints={},
            props=props,
            markers=markers,
            frame_index=int(frame_num),
            conf=1.0,
        )]


def encode_natnet_frame(
    *,
    frame_num: int = 1,
    rigid_bodies: list[tuple[int, tuple[float, float, float], tuple[float, float, float, float], bool]] | None = None,
    skeletons: list[tuple[int, list[tuple[int, tuple[float, float, float], tuple[float, float, float, float], bool]]]] | None = None,
    markersets: dict[str, list[tuple[float, float, float]]] | None = None,
    version: tuple[int, int] = (4, 1),
) -> bytes:
    """Build a NatNet ``NAT_FRAMEOFDATA`` datagram for deterministic capfile/loopback tests."""
    has_sizes = version >= (4, 1)
    body = bytearray()
    ms = markersets or {}
    body.extend(struct.pack("<ii", int(frame_num), len(ms)))
    ms_buf = bytearray()
    for name, pts in ms.items():
        ms_buf.extend(name.encode("utf-8") + b"\x00")
        ms_buf.extend(struct.pack("<i", len(pts)))
        for pt in pts:
            ms_buf.extend(struct.pack("<3f", float(pt[0]), float(pt[1]), float(pt[2])))
    if has_sizes:
        body.extend(struct.pack("<i", len(ms_buf)))
    body.extend(ms_buf)

    # 0 unlabeled markers
    body.extend(struct.pack("<i", 0))
    if has_sizes:
        body.extend(struct.pack("<i", 0))

    rbs = rigid_bodies or []
    body.extend(struct.pack("<i", len(rbs)))
    rb_buf = bytearray()
    for rb_id, pos, qxyzw, valid in rbs:
        rb_buf.extend(struct.pack(
            "<i3f4ffH",
            int(rb_id),
            float(pos[0]), float(pos[1]), float(pos[2]),
            float(qxyzw[0]), float(qxyzw[1]), float(qxyzw[2]), float(qxyzw[3]),
            0.001, 1 if valid else 0,
        ))
    if has_sizes:
        body.extend(struct.pack("<i", len(rb_buf)))
    body.extend(rb_buf)

    skels = skeletons or []
    body.extend(struct.pack("<i", len(skels)))
    sk_buf = bytearray()
    for skel_id, bones in skels:
        sk_buf.extend(struct.pack("<ii", int(skel_id), len(bones)))
        for bone_id, pos, qxyzw, valid in bones:
            packed = ((int(skel_id) & 0xFFFF) << 16) | (int(bone_id) & 0xFFFF)
            sk_buf.extend(struct.pack(
                "<i3f4ffH",
                packed,
                float(pos[0]), float(pos[1]), float(pos[2]),
                float(qxyzw[0]), float(qxyzw[1]), float(qxyzw[2]), float(qxyzw[3]),
                0.001, 1 if valid else 0,
            ))
    if has_sizes:
        body.extend(struct.pack("<i", len(sk_buf)))
    body.extend(sk_buf)

    return struct.pack("<HH", NAT_FRAMEOFDATA, len(body)) + bytes(body)
