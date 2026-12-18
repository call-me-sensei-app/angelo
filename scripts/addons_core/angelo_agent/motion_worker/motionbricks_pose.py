# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MotionBricks' pose math for Angelo's worker (motionbricks_worker; doc/angelo/ai_motion.rst, "In-between"): the SOMA
skeleton tables and a NumPy port of NVIDIA's Apache-2.0 SOMA engine at the pinned revision
(``motionbricks/model/soma/kernels.py``: heading alignment, the input tensors, decoding, endpoint correction), plus
Angelo's foot locking. NumPy only; no model, no file or network access, so the worker, Blender and host tests share
it."""

import math

import numpy as np

FPS = 30.0
POSES_PER_TOKEN = 4
BOUNDARY = POSES_PER_TOKEN - 1
MIN_TOKENS, MAX_TOKENS = 6, 16
MIN_GAP = POSES_PER_TOKEN * MIN_TOKENS - 2 * BOUNDARY - 1    # 17 frames (0.57 s) from the last context pose ...
MAX_GAP = POSES_PER_TOKEN * MAX_TOKENS - 2 * BOUNDARY - 1    # ... to the first target pose; 57 frames (1.9 s).
HEADING_JOINTS = ("RightLeg", "LeftLeg")
CONTACTS = ("LeftFoot", "LeftToeBase", "RightFoot", "RightToeBase")

# The SOMA skeleton the model works on (30 joints, the model's order: ``soma_n1.json``) at rest, from NVIDIA's runtime
# skeleton at the pinned revision (Apache-2.0 ``motionbricks/assets/human/soma_base_skel_minimal_no_root.usd``, its
# restTransforms chained to world space, centimeters to meters): a T-pose in the model frame (Y up, facing +Z, left
# = +X). ``SOMA_REST`` holds each joint's position, ``SOMA_ORIENT`` its orientation (a rotation matrix, row-major):
# the model's rotations are world orientations of these joints, so a pose's rotation "from rest" R (identity at
# rest, Angelo's clip convention) is the model's R @ SOMA_ORIENT[j].
JOINTS = ("Hips", "Spine1", "Spine2", "Chest", "Neck1", "Neck2", "Head", "Jaw", "LeftEye", "RightEye", "LeftShoulder",
          "LeftArm", "LeftForeArm", "LeftHand", "LeftHandThumbEnd", "LeftHandMiddleEnd", "RightShoulder", "RightArm",
          "RightForeArm", "RightHand", "RightHandThumbEnd", "RightHandMiddleEnd", "LeftLeg", "LeftShin", "LeftFoot",
          "LeftToeBase", "RightLeg", "RightShin", "RightFoot", "RightToeBase")
PARENTS = (-1, 0, 1, 2, 3, 4, 5, 6, 6, 6, 3, 10, 11, 12, 13, 13, 3, 16, 17, 18, 19, 19, 0, 22, 23, 24, 0, 26, 27, 28)
SOMA_REST = np.array([
    [0.000000, 1.012054, 0.000000],
    [-0.000000, 1.063368, -0.000108],
    [-0.000000, 1.135412, -0.001685],
    [0.000000, 1.207740, -0.008222],
    [-0.000000, 1.471246, -0.009154],
    [-0.000000, 1.546482, 0.014008],
    [-0.000000, 1.610127, 0.033602],
    [-0.000000, 1.615077, 0.063428],
    [0.031058, 1.663201, 0.109702],
    [-0.031058, 1.663201, 0.109702],
    [0.016136, 1.441801, 0.041332],
    [0.163842, 1.441801, -0.013140],
    [0.453002, 1.441801, -0.013140],
    [0.723264, 1.441801, -0.013140],
    [0.844584, 1.409665, 0.034544],
    [0.912391, 1.441804, -0.013131],
    [-0.016167, 1.441801, 0.041332],
    [-0.163873, 1.441801, -0.013141],
    [-0.453024, 1.441801, -0.013141],
    [-0.723286, 1.441801, -0.013141],
    [-0.844608, 1.409665, 0.034543],
    [-0.912415, 1.441804, -0.013131],
    [0.100069, 0.929273, 0.022392],
    [0.100069, 0.496270, 0.022392],
    [0.100069, 0.072029, 0.022392],
    [0.100069, 0.021553, 0.154399],
    [-0.100015, 0.929273, 0.022392],
    [-0.100015, 0.496269, 0.022392],
    [-0.100015, 0.072029, 0.022392],
    [-0.100015, 0.021553, 0.154399],
])
SOMA_ORIENT = np.array([
    [0.000000, -0.000000, 1.000000, 0.999907, 0.013661, -0.000000, -0.013661, 0.999907, 0.000000],
    [0.000000, 0.000000, 1.000000, 0.999761, 0.021882, -0.000000, -0.021882, 0.999761, 0.000000],
    [0.000000, 0.000000, 1.000000, 0.996725, 0.080863, -0.000000, -0.080863, 0.996725, 0.000000],
    [0.000000, -0.000000, 1.000000, 0.999994, 0.003537, -0.000000, -0.003537, 0.999994, 0.000000],
    [0.000000, -0.000000, 1.000000, 0.955736, -0.294227, -0.000000, 0.294227, 0.955736, 0.000000],
    [0.000000, -0.000000, 1.000000, 0.955736, -0.294227, -0.000000, 0.294227, 0.955736, 0.000000],
    [0.000000, 0.000000, 1.000000, 0.991860, 0.127334, -0.000000, -0.127334, 0.991860, 0.000000],
    [0.000000, -0.000000, 1.000000, 0.993077, 0.117469, 0.000000, -0.117469, 0.993077, 0.000000],
    [0.004449, 0.066037, 0.997807, 0.997739, -0.067214, 0.000000, 0.067067, 0.995551, -0.066187],
    [-0.004449, -0.066037, 0.997807, 0.997739, -0.067214, 0.000000, 0.067067, 0.995551, 0.066187],
    [0.938230, 0.346012, -0.000000, -0.000000, 0.000000, -1.000000, -0.346012, 0.938230, 0.000000],
    [1.000000, -0.000000, -0.000000, -0.000000, 0.000000, -1.000000, 0.000000, 1.000000, 0.000000],
    [1.000000, -0.000000, -0.000000, -0.000000, 0.000000, -1.000000, 0.000000, 1.000000, 0.000000],
    [1.000000, -0.000575, 0.000278, 0.000177, -0.168724, -0.985663, 0.000613, 0.985663, -0.168724],
    [1.000000, 0.000000, 0.000000, 0.000000, -1.000000, 0.000000, 0.000000, -0.000000, -1.000000],
    [1.000000, -0.000000, -0.000000, -0.000000, 0.000000, -1.000000, 0.000000, 1.000000, -0.000000],
    [0.938230, 0.346012, 0.000000, -0.000000, -0.000000, 1.000000, 0.346012, -0.938230, -0.000000],
    [1.000000, 0.000000, 0.000000, -0.000000, -0.000000, 1.000000, 0.000000, -1.000000, -0.000000],
    [1.000000, 0.000000, 0.000000, -0.000000, -0.000000, 1.000000, 0.000000, -1.000000, -0.000000],
    [1.000000, -0.000575, 0.000278, -0.000177, 0.168724, 0.985663, -0.000613, -0.985663, 0.168724],
    [1.000000, 0.000000, -0.000000, -0.000000, 1.000000, -0.000000, 0.000000, 0.000000, 1.000000],
    [1.000000, 0.000000, -0.000000, 0.000000, -0.000000, 1.000000, 0.000000, -1.000000, -0.000000],
    [-0.000000, 0.000000, 1.000000, -1.000000, 0.000000, -0.000000, -0.000000, -1.000000, 0.000000],
    [-0.000000, 0.000000, 1.000000, -1.000000, 0.000000, -0.000000, -0.000000, -1.000000, 0.000000],
    [-0.000000, -0.000000, 1.000000, -0.357152, -0.934046, -0.000000, 0.934046, -0.357152, 0.000000],
    [-0.001416, 0.000411, 0.999999, -0.278923, -0.960313, -0.000000, 0.960312, -0.278923, 0.001475],
    [0.000000, -0.000000, 1.000000, 1.000000, 0.000000, -0.000000, -0.000000, 1.000000, 0.000000],
    [0.000000, -0.000000, 1.000000, 1.000000, 0.000000, -0.000000, -0.000000, 1.000000, 0.000000],
    [0.000000, 0.000000, 1.000000, 0.357152, 0.934046, -0.000000, -0.934046, 0.357152, 0.000000],
    [-0.001417, 0.000412, 0.999999, 0.278927, 0.960312, -0.000000, -0.960311, 0.278926, -0.001476],
]).reshape(-1, 3, 3)
J = len(JOINTS)
RIGHT, LEFT = JOINTS.index(HEADING_JOINTS[0]), JOINTS.index(HEADING_JOINTS[1])


def rot_y(angle):
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def heading(right, left):
    """The training representation's heading ("hips_pos"): forward = up x (right hip - left hip), as atan2(x, z)."""
    across = np.array([right[0] - left[0], 0.0, right[2] - left[2]])
    length = np.linalg.norm(across)
    if length <= 1e-6:
        return 0.0
    forward = np.cross([0.0, 1.0, 0.0], across / length)
    return math.atan2(forward[0], forward[2])


def from_6d(x_raw, y_raw):
    x = x_raw / max(np.linalg.norm(x_raw), 1e-12)
    z = np.cross(x, y_raw)
    z = z / max(np.linalg.norm(z), 1e-12)
    return np.stack([x, np.cross(z, x), z], axis=1)


def log_rot(m):
    """Axis-angle vector of a rotation matrix."""
    cos = max(-1.0, min(1.0, (np.trace(m) - 1.0) / 2.0))
    angle = math.acos(cos)
    if angle < 1e-9:
        return np.zeros(3)
    axis = np.array([m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]])
    norm = np.linalg.norm(axis)
    if norm < 1e-9:   # Half a turn: the axis from the symmetric part.
        values, vectors = np.linalg.eigh((m + np.eye(3)) / 2.0)
        return vectors[:, int(np.argmax(values))] * angle
    return axis / norm * angle


def exp_rot(v):
    angle = np.linalg.norm(v)
    if angle < 1e-12:
        return np.eye(3)
    k = v / angle
    kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    return np.eye(3) + math.sin(angle) * kx + (1.0 - math.cos(angle)) * kx @ kx


def alignment(context_positions):
    """(translation, rotation) that turns the last context pose to face +X with its hips over the origin; the
    inverse maps the model's output back into place (kernels.compute_guide_alignment_kernel)."""
    last = context_positions[-1]
    current = heading(last[RIGHT], last[LEFT])
    desired = math.atan2(1.0, 0.0)
    return np.array([last[0, 0], 0.0, last[0, 2]]), rot_y(current - desired)


def encode(context, target):
    """The seven input tensors (batch of one) and the alignment, from world poses (kernels.encode_..._kernel and
    generation.write_conditions)."""
    positions = np.concatenate([context["positions"], target["positions"]]).astype(float)
    rotations = np.concatenate([context["rotations"], target["rotations"]]).astype(float)
    given = len(target["positions"])
    pad = POSES_PER_TOKEN - given
    if pad:   # Slots without a pose: masked off below; filled with the last given pose.
        positions = np.concatenate([positions, np.repeat(positions[-1:], pad, axis=0)])
        rotations = np.concatenate([rotations, np.repeat(rotations[-1:], pad, axis=0)])
    shift, turn = alignment(np.asarray(context["positions"], dtype=float))
    aligned = (positions - shift) @ turn          # turn^T (p - shift), row vectors.
    model_rot = np.einsum("fjab,jbc->fjac", rotations, SOMA_ORIENT)   # From rest to the model's orientations.
    aligned_rot = np.einsum("ab,fjbc->fjac", turn.T, model_rot)        # turn^T G, per pose and joint.
    slots = 2 * POSES_PER_TOKEN
    global_root = np.zeros((1, slots, 5), np.float32)
    local_root = np.zeros((1, slots, 4), np.float32)
    local_poses = np.zeros((1, slots, (J - 1) * 3 + J * 6), np.float32)
    for f in range(slots):
        nxt = f if f == POSES_PER_TOKEN - 1 else min(f + 1, slots - 1)
        hips, hips_next = aligned[f, 0], aligned[nxt, 0]
        h = heading(aligned[f, RIGHT], aligned[f, LEFT])
        h_next = heading(aligned[nxt, RIGHT], aligned[nxt, LEFT])
        delta = math.atan2(math.sin(h_next - h), math.cos(h_next - h))
        global_root[0, f] = (hips[0], hips[1], hips[2], math.cos(h), math.sin(h))
        local_root[0, f] = (delta * FPS, (hips_next[0] - hips[0]) * FPS, (hips_next[2] - hips[2]) * FPS, hips[1])
        ground = np.array([hips[0], 0.0, hips[2]])
        local_poses[0, f, :(J - 1) * 3] = (aligned[f, 1:] - ground).reshape(-1)
        six = np.concatenate([aligned_rot[f, :, :, 0], aligned_rot[f, :, :, 1]], axis=1)   # [J, 6]: x then y axis.
        local_poses[0, f, (J - 1) * 3:] = six.reshape(-1)
    mask = np.array([[1 if i < POSES_PER_TOKEN + given else 0 for i in range(slots)]], np.int32)
    local_mask = mask.copy()
    local_mask[0, POSES_PER_TOKEN - 1] = 0
    local_mask[0, POSES_PER_TOKEN + given - 1] = 0
    return {"global_root_values": global_root, "local_root_values": local_root, "local_poses": local_poses,
            "has_global_root_values": mask, "has_local_root_values": local_mask, "has_local_poses": mask}, (shift, turn)


def tokens_for(gap):
    """The token count whose valid length (4T - 6 frames, 4T - 7 between its ends) is nearest ``gap`` frames."""
    return min(range(MIN_TOKENS, MAX_TOKENS + 1), key=lambda t: (abs(POSES_PER_TOKEN * t - 7 - gap), t))


def variation(gap, given, seed):
    """Choose a distinct conditioning request on each retry. SOMA has no seed tensor.

    Start with the original nearest duration and the entire target window. Try other durations within
    one token of the requested span, then give the model less of the follow-through. Always retain the
    target pose and its outgoing velocity when supplied. These are finite choices, so they cycle.
    """
    if type(seed) is not int or seed < 0:
        raise ValueError("the variation seed must be a non-negative integer")
    first = tokens_for(gap)
    lengths = [first]
    for other in (first - 1, first + 1):
        span = POSES_PER_TOKEN * other - 2 * BOUNDARY - 1
        if MIN_TOKENS <= other <= MAX_TOKENS and abs(span - gap) <= POSES_PER_TOKEN:
            lengths.append(other)
    window, length = divmod(seed, len(lengths))
    return lengths[length], given - window % max(1, given - 1)


def prediction_inputs(context, target, gap, seed):
    """Build exactly the seven ONNX tensors. Frame fitting and endpoint correction use the original gap."""
    tokens, count = variation(gap, len(target["positions"]), seed)
    inputs, placement = encode(context, {k: values[:count] for k, values in target.items()})
    allowed = np.zeros((1, MAX_TOKENS - MIN_TOKENS + 1), np.int32)
    allowed[0, tokens - MIN_TOKENS] = 1
    inputs["allowed_pred_num_tokens"] = allowed
    return inputs, placement, tokens, count


def forward_kinematics(root, rotations):
    """Joint world positions [F, J, 3] from the root's and every joint's world rotation on the SOMA skeleton."""
    positions = np.zeros(rotations.shape[:2] + (3,))
    positions[:, 0] = root
    for j in range(1, J):
        p = PARENTS[j]
        positions[:, j] = positions[:, p] + np.einsum("fab,b->fa", rotations[:, p], SOMA_REST[j] - SOMA_REST[p])
    return positions


def decode(motion, tokens, placement):
    """World positions, rotations, foot contacts and the convention drift of the valid frames
    (kernels.decode_motionbricks_output_kernel; positions rebuilt by forward kinematics as the engine does)."""
    shift, turn = placement
    count = POSES_PER_TOKEN * tokens - 2 * BOUNDARY
    frames = motion[0, BOUNDARY:BOUNDARY + count].astype(float)
    rot_at = 5 + (J - 1) * 3
    local_rot = np.zeros((count, J, 3, 3))   # Rotations from rest in the aligned frame (G @ SOMA_ORIENT^T).
    for j in range(J):
        offset = rot_at + j * 6
        for f in range(count):
            local_rot[f, j] = from_6d(frames[f, offset:offset + 3], frames[f, offset + 3:offset + 6]) @ SOMA_ORIENT[j].T
    root = frames[:, :3]
    predicted = np.concatenate([root[:, None], frames[:, 5:rot_at].reshape(count, J - 1, 3)
                                + np.stack([root[:, 0], np.zeros(count), root[:, 2]], axis=1)[:, None]], axis=1)
    rebuilt = forward_kinematics(root, local_rot)
    drift = float(np.max(np.linalg.norm(rebuilt - predicted, axis=-1)))
    world_rot = np.einsum("ab,fjbc->fjac", turn, local_rot)
    world_root = root @ turn.T + shift
    contacts = np.clip(frames[:, -len(CONTACTS):], 0.0, 1.0)
    return world_root, world_rot, contacts, drift


def foot_slide(positions, contacts):
    """The model output's own foot slide: per contact column, the farthest a labelled joint drifts on the ground
    plane from where its contact stretch began (meters): what the model made, before any retargeting."""
    worst = 0.0
    for column, name in enumerate(CONTACTS):
        track = positions[:, JOINTS.index(name)][:, [0, 2]]
        start = None
        for f, touching in enumerate(contacts[:, column]):
            if touching and start is None:
                start = f
            elif not touching:
                start = None
            if start is not None:
                worst = max(worst, float(np.linalg.norm(track[f] - track[start])))
    return worst


LEGS = (("LeftLeg", "LeftShin", "LeftFoot", "LeftToeBase"),
        ("RightLeg", "RightShin", "RightFoot", "RightToeBase"))
RAMP = 3   # Frames over which a foot lock fades in and out.


def _smooth(u):
    u = 0.0 if u <= 0.0 else (1.0 if u >= 1.0 else u)
    return u * u * (3.0 - 2.0 * u)


def _between(u, v):
    """The smallest rotation taking direction ``u`` to direction ``v``."""
    u, v = u / max(np.linalg.norm(u), 1e-12), v / max(np.linalg.norm(v), 1e-12)
    axis = np.cross(u, v)
    sin, cos = np.linalg.norm(axis), float(np.clip(u @ v, -1.0, 1.0))
    if sin < 1e-9:
        return np.eye(3)
    return exp_rot(axis / sin * math.atan2(sin, cos))


def _stretches(flags):
    out, start = [], None
    for f, on in enumerate(list(flags) + [False]):
        if on and start is None:
            start = f
        elif not on and start is not None:
            out.append((start, f - 1))
            start = None
    return out


def _solve_leg_ik(rotations, positions, f, h, k, a, upper, lower, goal):
    """Two-bone IK solving hip/knee rotations at frame ``f`` so ankle reaches ``goal``, with straight-leg knee
    fallback along the thigh's forward (+Z) direction so straight legs never pop."""
    hip, knee, ankle = positions[f, h], positions[f, k], positions[f, a]
    reach = goal - hip
    dist = float(np.linalg.norm(reach))
    length = float(np.clip(dist, 1e-6, (upper + lower) * 0.999))
    along = reach / max(dist, 1e-12)
    bend = (knee - hip) - ((knee - hip) @ along) * along
    if np.linalg.norm(bend) < 1e-6:
        fwd = rotations[f, h] @ np.array([0.0, 0.0, 1.0])
        bend = fwd - (fwd @ along) * along
        if np.linalg.norm(bend) < 1e-6:
            return
    bend /= np.linalg.norm(bend)
    x = (upper ** 2 - lower ** 2 + length ** 2) / (2.0 * length)
    new_knee = hip + along * x + bend * math.sqrt(max(upper ** 2 - x ** 2, 0.0))
    new_ankle = hip + along * length
    turn_hip = _between(knee - hip, new_knee - hip)
    rotations[f, h] = turn_hip @ rotations[f, h]
    turned_lower = turn_hip @ (ankle - knee)
    rotations[f, k] = _between(turned_lower, new_ankle - new_knee) @ turn_hip @ rotations[f, k]


def lock_feet(root, rotations, contacts):
    """Hold each ankle and toe-only roll-over stretch in place while its contact label says it touches the ground:
    Pass 1 locks ankles on ankle stretches (interpolating orientation across full-span stretches, preserving
    non-overwriting ramp weights, and propagating ankle rotation deltas to child ToeBase so local toe angles stay
    undistorted); Pass 2 locks toe balls on toe-only push-off/landing stretches while allowing the heel to roll."""
    rotations = rotations.copy()
    count = len(root)
    for hip_name, knee_name, ankle_name, toe_name in LEGS:
        h, k = JOINTS.index(hip_name), JOINTS.index(knee_name)
        a, t = JOINTS.index(ankle_name), JOINTS.index(toe_name)
        col_a, col_t = CONTACTS.index(ankle_name), CONTACTS.index(toe_name)
        upper = float(np.linalg.norm(SOMA_REST[k] - SOMA_REST[h]))
        lower = float(np.linalg.norm(SOMA_REST[a] - SOMA_REST[k]))
        positions = forward_kinematics(root, rotations)
        target = positions[:, a].copy()
        facing = rotations[:, a].copy()
        weight = np.zeros(count)
        ankle_on = np.asarray(contacts[:, col_a], dtype=bool)
        for first, last in _stretches(ankle_on):
            track = positions[first:last + 1, a]
            span = max(len(track) - 1, 1)
            if first == 0 and last == count - 1:
                ws = np.array([_smooth(i / span) for i in range(len(track))])
                held = track[0][None] * (1.0 - ws[:, None]) + track[-1][None] * ws[:, None]
                d_rot = log_rot(rotations[0, a].T @ rotations[-1, a])
                pose_arr = np.array([rotations[0, a] @ exp_rot(d_rot * w) for w in ws])
            elif first == 0:
                held = np.repeat(track[:1], len(track), axis=0)
                pose_arr = np.repeat(rotations[0:1, a], len(track), axis=0)
            elif last == count - 1:
                held = np.repeat(track[-1:], len(track), axis=0)
                pose_arr = np.repeat(rotations[-1:, a], len(track), axis=0)
            else:
                held = np.repeat(track.mean(axis=0, keepdims=True), len(track), axis=0)
                mid = (first + last) // 2
                pose_arr = np.repeat(rotations[mid:mid + 1, a], len(track), axis=0)
            for f in range(max(0, first - RAMP), min(count, last + RAMP + 1)):
                inside = first <= f <= last
                u = 1.0 if inside else 1.0 - min(abs(f - first), abs(f - last)) / (RAMP + 1.0)
                fade = _smooth(u)
                if fade > weight[f]:
                    weight[f] = fade
                    target[f] = held[f - first] if inside else (held[0] if f < first else held[-1])
                    facing[f] = pose_arr[f - first] if inside else (pose_arr[0] if f < first else pose_arr[-1])
        for f in range(count):
            if weight[f] <= 0.0 or f in (0, count - 1):
                continue
            goal = positions[f, a] + (target[f] - positions[f, a]) * weight[f]
            _solve_leg_ik(rotations, positions, f, h, k, a, upper, lower, goal)
            delta_a = exp_rot(log_rot(facing[f] @ rotations[f, a].T) * weight[f])
            rotations[f, a] = delta_a @ rotations[f, a]
            rotations[f, t] = delta_a @ rotations[f, t]
        positions = forward_kinematics(root, rotations)
        toe_only = np.asarray(contacts[:, col_t], dtype=bool) & ~ankle_on
        toe_off = SOMA_REST[t] - SOMA_REST[a]
        t_target = positions[:, t].copy()
        t_weight = np.zeros(count)
        for first, last in _stretches(toe_only):
            p_left = positions[first - 1, t] if first > 0 and ankle_on[first - 1] else (
                positions[0, t] if first == 0 else None)
            p_right = positions[last + 1, t] if last + 1 < count and ankle_on[last + 1] else (
                positions[-1, t] if last == count - 1 else None)
            n_sub = last - first + 1
            if p_left is not None and p_right is not None:
                ws = np.array([_smooth((i + 1) / (n_sub + 1)) for i in range(n_sub)])
                held_t = p_left[None] * (1.0 - ws[:, None]) + p_right[None] * ws[:, None]
            elif p_left is not None:
                held_t = np.repeat(p_left[None], n_sub, axis=0)
            elif p_right is not None:
                held_t = np.repeat(p_right[None], n_sub, axis=0)
            else:
                held_t = np.repeat(positions[first:last + 1, t].mean(axis=0, keepdims=True), n_sub, axis=0)
            for f in range(max(0, first - RAMP), min(count, last + RAMP + 1)):
                if ankle_on[f]:
                    continue
                inside = first <= f <= last
                u = 1.0 if inside else 1.0 - min(abs(f - first), abs(f - last)) / (RAMP + 1.0)
                fade = _smooth(u)
                if fade > t_weight[f]:
                    t_weight[f] = fade
                    t_target[f] = held_t[f - first] if inside else (held_t[0] if f < first else held_t[-1])
        for f in range(count):
            if t_weight[f] <= 0.0 or f in (0, count - 1) or ankle_on[f]:
                continue
            goal_toe = positions[f, t] + (t_target[f] - positions[f, t]) * t_weight[f]
            goal_ankle = goal_toe - (rotations[f, a] @ toe_off)
            _solve_leg_ik(rotations, positions, f, h, k, a, upper, lower, goal_ankle)
    return rotations


def locals_of(rotations):
    """Each joint's rotation relative to its parent's [..., J, 3, 3] (the root's is its world rotation)."""
    out = rotations.copy()
    for j in range(1, J):
        out[..., j, :, :] = np.swapaxes(rotations[..., PARENTS[j], :, :], -1, -2) @ rotations[..., j, :, :]
    return out


def correct_endpoints(root, rotations, start, end):
    """The first frame onto the last context pose and the last frame onto the first target pose, the corrections
    fading across the motion (kernels.compute/apply_endpoint_deltas_kernel): root positions linearly, every joint's
    local rotation by a scaled delta. ``start``/``end``: (root position, world rotations [J, 3, 3])."""
    n = len(root)
    local = locals_of(rotations)
    start_local, end_local = locals_of(start[1][None])[0], locals_of(end[1][None])[0]
    d_start = [log_rot(local[0, j].T @ start_local[j]) for j in range(J)]
    d_end = [log_rot(local[-1, j].T @ end_local[j]) for j in range(J)]
    p_start, p_end = np.asarray(start[0]) - root[0], np.asarray(end[0]) - root[-1]
    out_root, out_local = root.copy(), local.copy()
    for f in range(n):
        u = f / (n - 1) if n > 1 else 1.0
        w_end = _smooth(u)
        w_start = 1.0 - w_end
        out_root[f] = root[f] + p_start * w_start + p_end * w_end
        for j in range(J):
            out_local[f, j] = local[f, j] @ exp_rot(d_start[j] * w_start) @ exp_rot(d_end[j] * w_end)
    world = out_local.copy()
    for j in range(1, J):
        world[:, j] = world[:, PARENTS[j]] @ out_local[:, j]
    return out_root, world
