# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""SlimeVR / VRChat OSC 6-DoF Tracker protocol decoder (``/tracking/trackers/*``, port 9000).

Stdlib-only. Decodes position ``(x, y, z)`` and Euler ZXY degrees ``(pitch, yaw, roll)`` or
quaternion packets for head + up to 8 body trackers (hip, chest, left/right foot, knee, elbow),
storing latest tracker transforms in ``PoseFrame.trackers`` for ``solve/ik.py`` full-body IK.
"""

from __future__ import annotations

import math
import struct
import time

from .types import BASIS_UNITY_LH_YUP, JointTransform, PoseFrame

VRC_OSC_TRACKERS_PORT = 9000

# Conventional SlimeVR / VRChat tracker slot -> semantic tracker role mapping.
DEFAULT_TRACKER_SLOTS = {
    "head": "head",
    "1": "hips",
    "2": "chest",
    "3": "leftFoot",
    "4": "rightFoot",
    "5": "leftLowerLeg",
    "6": "rightLowerLeg",
    "7": "leftLowerArm",
    "8": "rightLowerArm",
}


def _euler_deg_zxy_to_wxyz(rx_deg: float, ry_deg: float, rz_deg: float) -> tuple[float, float, float, float]:
    """Unity/VRChat OSC ZXY Euler degrees -> unit quaternion ``(w, x, y, z)``."""
    hx = math.radians(rx_deg) * 0.5
    hy = math.radians(ry_deg) * 0.5
    hz = math.radians(rz_deg) * 0.5
    cx, sx = math.cos(hx), math.sin(hx)
    cy, sy = math.cos(hy), math.sin(hy)
    cz, sz = math.cos(hz), math.sin(hz)
    # q = q_y * q_x * q_z (Unity Euler order Z then X then Y)
    w = cy * cx * cz + sy * sx * sz
    x = cy * sx * cz + sy * cx * sz
    y = sy * cx * cz - cy * sx * sz
    z = cy * cx * sz - sy * sx * cz
    n = math.sqrt(w * w + x * x + y * y + z * z)
    return (w / n, x / n, y / n, z / n) if n > 1e-8 else (1.0, 0.0, 0.0, 0.0)


def _osc_read_str(data: bytes, pos: int) -> tuple[str, int]:
    end = data.index(b"\x00", pos)
    return data[pos:end].decode("utf-8", errors="replace"), (end + 4) & ~3


def _parse_osc_messages(data: bytes, depth: int = 0):
    if depth > 8 or not data:
        return
    if data.startswith(b"#bundle\x00"):
        pos = 16
        while pos + 4 <= len(data):
            (sz,) = struct.unpack_from(">i", data, pos)
            pos += 4
            if sz <= 0 or pos + sz > len(data):
                break
            yield from _parse_osc_messages(data[pos:pos + sz], depth + 1)
            pos += sz
        return
    try:
        addr, pos = _osc_read_str(data, 0)
        if pos >= len(data) or data[pos:pos + 1] != b",":
            return
        tags, pos = _osc_read_str(data, pos)
        nums = []
        for tag in tags[1:]:
            if tag == "f":
                nums.append(struct.unpack_from(">f", data, pos)[0])
                pos += 4
            elif tag == "i":
                nums.append(float(struct.unpack_from(">i", data, pos)[0]))
                pos += 4
            elif tag == "d":
                nums.append(struct.unpack_from(">d", data, pos)[0])
                pos += 8
            elif tag == "s":
                _, pos = _osc_read_str(data, pos)
            elif tag in "TFNI":
                continue
            else:
                return
        yield addr, nums
    except (ValueError, struct.error):
        return


class VrcTrackerDecoder:
    """Stateful OSC decoder accumulating ``/tracking/trackers/<slot>/{position,rotation}``."""

    def __init__(self, slot_roles: dict[str, str] | None = None):
        self.slot_roles = dict(DEFAULT_TRACKER_SLOTS if slot_roles is None else slot_roles)
        self._pos: dict[str, tuple[float, float, float]] = {}
        self._rot: dict[str, tuple[float, float, float, float]] = {}

    def feed(self, data: bytes | bytearray | memoryview, *, t_ns: int | None = None) -> PoseFrame | None:
        raw = bytes(data)
        updated = False
        for addr, nums in _parse_osc_messages(raw):
            if not addr.startswith("/tracking/trackers/"):
                continue
            parts = addr.strip("/").split("/")
            # /tracking/trackers/<slot>/<prop>
            if len(parts) != 4:
                continue
            slot, prop = parts[2], parts[3]
            role = self.slot_roles.get(slot, f"tracker_{slot}")
            if prop == "position" and len(nums) >= 3 and all(math.isfinite(v) for v in nums[:3]):
                self._pos[role] = (float(nums[0]), float(nums[1]), float(nums[2]))
                updated = True
            elif prop == "rotation" and len(nums) >= 3 and all(math.isfinite(v) for v in nums[:3]):
                if len(nums) >= 4 and math.isfinite(nums[3]):
                    # Optional quaternion (x, y, z, w) extension
                    qx, qy, qz, qw = (float(nums[0]), float(nums[1]), float(nums[2]), float(nums[3]))
                    n = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
                    if n > 1e-6:
                        self._rot[role] = (qw / n, qx / n, qy / n, qz / n)
                        updated = True
                else:
                    self._rot[role] = _euler_deg_zxy_to_wxyz(nums[0], nums[1], nums[2])
                    updated = True

        if not updated:
            return None

        trackers: dict[str, JointTransform] = {}
        for role in set(self._pos) | set(self._rot):
            trackers[role] = JointTransform(
                quat_wxyz=self._rot.get(role, (1.0, 0.0, 0.0, 0.0)),
                pos=self._pos.get(role),
                conf=1.0,
            )
        return PoseFrame(
            t_ns=time.monotonic_ns() if t_ns is None else int(t_ns),
            source="vrc_trackers",
            basis=BASIS_UNITY_LH_YUP,
            scale=1.0,
            space="world",
            actor_id="slimevr_0",
            trackers=trackers,
            conf=1.0,
        )


def encode_osc_tracker_msg(address: str, floats: list[float]) -> bytes:
    """Encode a single OSC float message (used for deterministic SlimeVR/VRC tracker tests)."""
    def _pad(b: bytes) -> bytes:
        b += b"\x00"
        rem = len(b) % 4
        return b + (b"\x00" * (4 - rem) if rem else b"")

    addr_b = _pad(address.encode("utf-8"))
    tags_b = _pad(("," + "f" * len(floats)).encode("ascii"))
    vals_b = struct.pack(f">{len(floats)}f", *(float(v) for v in floats))
    return addr_b + tags_b + vals_b
