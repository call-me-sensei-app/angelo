# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coordinate-space retargeting for cross-platform Facial & Body MoCap (v3.3.0).

Converts incoming left-handed Y-up tracking quaternions and translations (VMC / OSC local
rotations and Rokoko Studio Live world rotations) into Blender's right-handed Z-up armature
space and each PoseBone's rest-pose-relative local quaternion space.

Pure Python math + optional ``mathutils`` when running inside Blender (safe for host tests).
"""

import math

# Parent map for VRM / humanoid skeleton hierarchy (used to convert Rokoko world rotations
# to parent-local rotations before applying to Blender PoseBones).
HUMANOID_PARENT = {
    "spine": "hips",
    "chest": "spine",
    "upperChest": "chest",
    "neck": "upperChest",
    "head": "neck",
    "leftShoulder": "upperChest",
    "leftUpperArm": "leftShoulder",
    "leftLowerArm": "leftUpperArm",
    "leftHand": "leftLowerArm",
    "rightShoulder": "upperChest",
    "rightUpperArm": "rightShoulder",
    "rightLowerArm": "rightUpperArm",
    "rightHand": "rightLowerArm",
    "leftUpperLeg": "hips",
    "leftLowerLeg": "leftUpperLeg",
    "leftFoot": "leftLowerLeg",
    "leftToes": "leftFoot",
    "rightUpperLeg": "hips",
    "rightLowerLeg": "rightUpperLeg",
    "rightFoot": "rightLowerLeg",
    "rightToes": "rightFoot",
}


def quat_normalize(q):
    w, x, y, z = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    if not (math.isfinite(w) and math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if n < 1e-6:
        return None
    return (w / n, x / n, y / n, z / n)


def quat_conj(q):
    return (q[0], -q[1], -q[2], -q[3])


def quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def lh_yup_pos_to_blender(pos):
    """Map Unity/Rokoko left-handed Y-up position ``(x, y, z)`` -> Blender Z-up ``(x, -z, y)``."""
    try:
        x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    except (IndexError, TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    return (x, -z, y)


def lh_yup_quat_to_blender_wxyz(qxyzw):
    """Convert left-handed Y-up quaternion ``(qx, qy, qz, qw)`` to Blender RH Z-up ``(w, x, y, z)``.

    Under the VRM/glTF point map ``(x_b, y_b, z_b) = (x_u, -z_u, y_u)``:
    - ``+X`` pitch stays ``+X``
    - ``+Y`` yaw maps to ``+Z``
    - ``+Z`` roll maps to ``-Y``
    """
    if not isinstance(qxyzw, (list, tuple)) or len(qxyzw) != 4:
        return None
    qx, qy, qz, qw = qxyzw
    return quat_normalize((qw, qx, -qz, qy))


def world_to_local_armature_quats(armature_quats):
    """Convert world/armature-space humanoid quaternions (Rokoko) to parent-local rotations."""
    local_out = {}
    for name, q_world in armature_quats.items():
        parent_name = HUMANOID_PARENT.get(name)
        q_parent = None
        while parent_name:
            if parent_name in armature_quats:
                q_parent = armature_quats[parent_name]
                break
            parent_name = HUMANOID_PARENT.get(parent_name)
        if q_parent is not None:
            local_out[name] = quat_mul(quat_conj(q_parent), q_world)
        else:
            local_out[name] = q_world
    return local_out


def conjugate_into_bone_space(delta_arm_wxyz, rest_arm_wxyz):
    """Express an armature-space rotation delta in a PoseBone's local rest-pose basis."""
    return quat_mul(quat_mul(quat_conj(rest_arm_wxyz), delta_arm_wxyz), rest_arm_wxyz)


def head_pose_to_bone_quat_wxyz(pitch, yaw, roll):
    """Build Blender upright head-bone local quaternion (X=pitch, Y=yaw twist, Z=roll)."""
    hp = max(-1.2, min(1.2, float(pitch)))
    hy = max(-1.4, min(1.4, float(yaw)))
    hr = max(-1.2, min(1.2, float(roll)))
    cx, sx = math.cos(hp * 0.5), math.sin(hp * 0.5)
    cy, sy = math.cos(hy * 0.5), math.sin(hy * 0.5)
    cz, sz = math.cos(hr * 0.5), math.sin(hr * 0.5)
    qx = (cx, sx, 0.0, 0.0)
    qy = (cy, 0.0, sy, 0.0)
    qz = (cz, 0.0, 0.0, sz)
    return quat_normalize(quat_mul(quat_mul(qy, qx), qz)) or (1.0, 0.0, 0.0, 0.0)


def apply_humanoid_bones(arm, cfg, pose, *, neutral_hips=None):
    """Apply VMC (local LH Y-up) or Rokoko (world LH Y-up) bone rotations and root hip translation."""
    from mathutils import Quaternion, Vector

    vmc_bones = pose.get("vmc_bones") or {}
    if not isinstance(vmc_bones, dict) or not vmc_bones:
        return neutral_hips
    space = str(pose.get("bone_space") or "local_lh_yup")
    arm_quats = {}
    hips_pos = None
    for raw_name, bdata in vmc_bones.items():
        if not isinstance(bdata, dict):
            continue
        h_name = raw_name[0].lower() + raw_name[1:] if raw_name else ""
        q_bl = lh_yup_quat_to_blender_wxyz(bdata.get("quat_xyzw"))
        if q_bl is not None:
            arm_quats[h_name] = q_bl
        if h_name == "hips" and "pos" in bdata:
            hips_pos = lh_yup_pos_to_blender(bdata.get("pos"))

    local_quats = world_to_local_armature_quats(arm_quats) if space == "world_lh_yup" else arm_quats
    for h_name, q_delta in local_quats.items():
        mapped = getattr(cfg.humanoid, h_name, "") or h_name
        bpose = arm.pose.bones.get(mapped)
        if bpose is None:
            continue
        rest_q = bpose.bone.matrix_local.to_quaternion()
        rest_wxyz = (rest_q.w, rest_q.x, rest_q.y, rest_q.z)
        q_local = conjugate_into_bone_space(q_delta, rest_wxyz)
        bpose.rotation_mode = "QUATERNION"
        bpose.rotation_quaternion = Quaternion(q_local)
        if h_name == "hips" and hips_pos is not None:
            if neutral_hips is None:
                neutral_hips = hips_pos
            dx = hips_pos[0] - neutral_hips[0]
            dy = hips_pos[1] - neutral_hips[1]
            dz = hips_pos[2] - neutral_hips[2]
            if max(abs(dx), abs(dy), abs(dz)) < 5.0:
                delta_arm = Vector((dx, dy, dz))
                bpose.location = bpose.bone.matrix_local.to_3x3().inverted() @ delta_arm
    return neutral_hips


_LZ4_FRAME_MAGIC = b"\x04\x22\x4d\x18"
_MAX_DECOMPRESSED_PACKET = 2 * 1024 * 1024


def unwrap_lz4_packet(raw, units=None):
    """Decompress LZ4-framed Rokoko v3 packets if present; returns bytes or None on error."""
    if not raw.startswith(_LZ4_FRAME_MAGIC):
        return raw
    try:
        import lz4.frame
        out = lz4.frame.decompress(raw)
        return out if len(out) <= _MAX_DECOMPRESSED_PACKET else None
    except ImportError:
        if isinstance(units, dict):
            units["last_error"] = (
                "Rokoko LZ4 stream received — switch Rokoko Studio Live to JSON v2/uncompressed or install lz4."
            )
        return None
    except Exception:  # noqa: BLE001
        return None


def try_parse_rokoko_text(text, units=None):
    """Parse a JSON text payload as Rokoko v2/v3 if it carries actors/faces; else ``(None, {})``."""
    import json
    from . import mocap_backends
    try:
        raw_obj = json.loads(text)
    except (ValueError, RecursionError):
        return None, {}
    if isinstance(raw_obj, dict) and (
        (isinstance(raw_obj.get("scene"), dict) and isinstance(raw_obj["scene"].get("actors"), list))
        or isinstance(raw_obj.get("actors"), list)
        or isinstance(raw_obj.get("faces"), list)
    ):
        return mocap_backends.parse_rokoko_json(raw_obj, units=units)
    return None, {}


