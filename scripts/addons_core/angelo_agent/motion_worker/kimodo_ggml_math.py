# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure NumPy/stdlib skeleton math, GLB/f32 parsers, foot-contact detector and rigid segment stitching
for Angelo's ``kimodo_ggml_worker.py`` (split out to stay well under the 500-line module limit).
"""

import json
import math
from pathlib import Path
import struct

MODEL_FPS = 30.0

# Canonical NVIDIA Kimodo-SOMA-RP-v1.2 30-joint skeleton (Y up, facing +Z, left = +X, meters).
# Joint order, parent hierarchy, and local rest offsets match tests/python/angelo_agent/motion_walk_fixture.json
# and NVIDIA's SOMASkeleton30 (motionbricks_pose.py:28-32).
SOMA30_JOINTS = (
    "Hips", "Spine1", "Spine2", "Chest", "Neck1", "Neck2", "Head", "Jaw", "LeftEye", "RightEye",
    "LeftShoulder", "LeftArm", "LeftForeArm", "LeftHand", "LeftHandThumbEnd", "LeftHandMiddleEnd",
    "RightShoulder", "RightArm", "RightForeArm", "RightHand", "RightHandThumbEnd", "RightHandMiddleEnd",
    "LeftLeg", "LeftShin", "LeftFoot", "LeftToeBase",
    "RightLeg", "RightShin", "RightFoot", "RightToeBase",
)
SOMA30_PARENTS = (
    -1, 0, 1, 2, 3, 4, 5, 6, 6, 6,
    3, 10, 11, 12, 13, 13,
    3, 16, 17, 18, 19, 19,
    0, 22, 23, 24,
    0, 26, 27, 28,
)
SOMA30_HIPS_REST = (0.0, 0.9952, 0.0)
SOMA30_OFFSETS = (
    (0.0, 0.0, 0.0), (-0.0001, 0.05, -0.0005), (0.0, 0.0713, -0.0003), (0.0, 0.0755, -0.0082),
    (-0.0018, 0.2631, -0.0055), (0.0, 0.0771, 0.023), (0.0, 0.0613, 0.0195), (0.0, 0.0048, 0.0309),
    (0.0321, 0.0538, 0.0759), (-0.0322, 0.0536, 0.0756), (0.0162, 0.2324, 0.0511), (0.1492, 0.0, -0.055),
    (0.2874, 0.0, 0.0), (0.2709, 0.0, 0.0), (0.1184, -0.053, 0.0265), (0.166, -0.0579, -0.0069),
    (-0.0138, 0.2318, 0.0521), (-0.1504, 0.0, -0.0555), (-0.2874, 0.0, 0.0), (-0.2713, 0.0, 0.0),
    (-0.1194, -0.0491, 0.033), (-0.1733, -0.0484, -0.0044), (0.1004, -0.0843, 0.026), (0.0, -0.4322, -0.008),
    (0.0, -0.4216, -0.0348), (0.0, -0.0506, 0.1323), (-0.1005, -0.083, 0.0262), (0.0, -0.4336, -0.0081),
    (0.0, -0.4212, -0.0348), (0.0, -0.0508, 0.1328),
)


def _build_soma30_rest():
    pts = []
    for j, parent in enumerate(SOMA30_PARENTS):
        ox, oy, oz = SOMA30_OFFSETS[j]
        if parent < 0:
            pts.append(SOMA30_HIPS_REST)
        else:
            px, py, pz = pts[parent]
            pts.append((round(px + ox, 6), round(py + oy, 6), round(pz + oz, 6)))
    return tuple(pts)


SOMA30_REST = _build_soma30_rest()
SOMA30_LEFT_HAND = ("LeftHand",)
SOMA30_RIGHT_HAND = ("RightHand",)
SOMA30_LEFT_FOOT = ("LeftFoot", "LeftToeBase")
SOMA30_RIGHT_FOOT = ("RightFoot", "RightToeBase")


def _quat_to_mat(q):
    """Quaternion ``(x, y, z, w)`` (glTF order) to 3x3 rotation matrix."""
    import numpy as np
    x, y, z, w = [float(v) for v in q]
    n = math.sqrt(x * x + y * y + z * z + w * w)
    if n < 1e-12:
        return np.eye(3, dtype=np.float64)
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def _axis_angle_to_mat(vec):
    import numpy as np
    v = np.asarray(vec, dtype=np.float64)
    angle = float(np.linalg.norm(v))
    if angle < 1e-10:
        return np.eye(3, dtype=np.float64)
    ax = v / angle
    k = np.array([[0.0, -ax[2], ax[1]], [ax[2], 0.0, -ax[0]], [-ax[1], ax[0], 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(angle) * k + (1.0 - math.cos(angle)) * (k @ k)


def _slerp_mat(a, b, alpha):
    """Shortest-arc SO(3) blend between rotation matrices ``a`` and ``b``, including exact 180-degree half-turns."""
    import numpy as np
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    w = float(alpha)
    if w <= 0.0:
        return a.copy()
    if w >= 1.0:
        return b.copy()
    rel = a.T @ b
    cos_t = max(-1.0, min(1.0, (float(np.trace(rel)) - 1.0) * 0.5))
    angle = math.acos(cos_t)
    if angle < 1e-9:
        return a.copy()
    axis = np.array([rel[2, 1] - rel[1, 2], rel[0, 2] - rel[2, 0], rel[1, 0] - rel[0, 1]], dtype=np.float64)
    norm = float(np.linalg.norm(axis))
    if norm < 1e-7:   # Exact half-turn (angle ~= pi): recover axis from symmetric (rel + I) / 2 eigenvectors.
        vals, vecs = np.linalg.eigh((rel + np.eye(3, dtype=np.float64)) * 0.5)
        ax = vecs[:, int(np.argmax(vals))]
    else:
        ax = axis / norm
    return a @ _axis_angle_to_mat(ax * (angle * w))


def recover_rest_offsets(positions, rotations, parents):
    """Recover immutable per-joint rest offsets in parent rest frames from frame 0."""
    import numpy as np
    pos0 = np.asarray(positions[0], dtype=np.float64)
    rot0 = np.asarray(rotations[0], dtype=np.float64)
    offsets = np.zeros((len(parents), 3), dtype=np.float64)
    for j, p in enumerate(parents):
        if p >= 0:
            offsets[j] = rot0[p].T @ (pos0[j] - pos0[p])
    return offsets


def world_to_local_rots(rotations, parents):
    """Convert world rotation matrices ``[T, J, 3, 3]`` into parent-relative local rotations."""
    import numpy as np
    rot = np.asarray(rotations, dtype=np.float64)
    t_count, j_count = rot.shape[0], rot.shape[1]
    local = np.empty((t_count, j_count, 3, 3), dtype=np.float64)
    for j, p in enumerate(parents):
        if p < 0:
            local[:, j] = rot[:, j]
        else:
            local[:, j] = np.matmul(np.swapaxes(rot[:, p], -1, -2), rot[:, j])
    return local


def fk_from_local(root_positions, local_rots, parents, offsets):
    """Reconstruct exact rigid world ``(positions [T,J,3], rotations [T,J,3,3])`` via forward kinematics."""
    import numpy as np
    t_count = len(root_positions)
    j_count = len(parents)
    pos = np.zeros((t_count, j_count, 3), dtype=np.float64)
    rot = np.zeros((t_count, j_count, 3, 3), dtype=np.float64)
    off = np.asarray(offsets, dtype=np.float64)
    root_p = np.asarray(root_positions, dtype=np.float64)
    loc = np.asarray(local_rots, dtype=np.float64)
    for j, p in enumerate(parents):
        if p < 0:
            rot[:, j] = loc[:, j]
            pos[:, j] = root_p
        else:
            rot[:, j] = np.matmul(rot[:, p], loc[:, j])
            pos[:, j] = pos[:, p] + np.einsum("tij,j->ti", rot[:, p], off[j])
    return pos, rot


def detect_foot_contacts(positions, foot_indices, fps=MODEL_FPS, rest_positions=SOMA30_REST):
    """Estimate planted foot contacts ``[T, len(foot_indices)]`` relative to model floor (not airborne percentiles)."""
    import numpy as np
    pos = np.asarray(positions, dtype=np.float64)
    t_count = pos.shape[0]
    contacts = np.zeros((t_count, len(foot_indices)), dtype=bool)
    if t_count == 0 or not foot_indices:
        return contacts
    rest = np.asarray(rest_positions, dtype=np.float64)
    rest_floor = float(rest[:, 1].min())
    for k, j in enumerate(foot_indices):
        traj = pos[:, j, :]
        vel = np.zeros(t_count, dtype=np.float64)
        if t_count > 1:
            step = np.linalg.norm(np.diff(traj, axis=0), axis=1) * float(fps)
            vel[:-1] = step
            vel[-1] = step[-1]
        rest_clearance = max(0.0, float(rest[j, 1]) - rest_floor) if j < len(rest) else 0.05
        # Absolute model-ground envelope: elevated airborne feet (e.g. 0.6 m) are never marked planted.
        max_height = rest_floor + rest_clearance + 0.085
        raw = (traj[:, 1] <= max_height) & (vel <= 0.35)
        if t_count >= 4:   # Suppress single-frame noise spikes while keeping genuine stances.
            cleaned = raw.copy()
            for t in range(1, t_count - 1):
                if raw[t] and not raw[t - 1] and not raw[t + 1]:
                    cleaned[t] = False
            raw = cleaned
        contacts[:, k] = raw
    return contacts


def pin_root(positions, root, constraints):
    """Pin horizontal root trajectory onto ``root2d`` waypoints/paths without altering any bone length."""
    import numpy as np
    known = {}
    for c in constraints or ():
        if c.get("type") != "root2d":
            continue
        for frame, (x, z) in zip(c.get("frame_indices", ()), c.get("smooth_root_2d", ())):
            idx = int(frame)
            if 0 <= idx < len(positions):
                known[idx] = np.array([float(x), float(z)], dtype=np.float64) - positions[idx, root, [0, 2]]
    if not known:
        return positions
    frames = sorted(known)
    xs = [0] + frames if frames[0] > 0 else frames
    ys = ([np.zeros(2)] if frames[0] > 0 else []) + [known[f] for f in frames]
    t = np.arange(len(positions))
    offset = np.stack([np.interp(t, xs, [y[0] for y in ys]), np.interp(t, xs, [y[1] for y in ys])], axis=1)
    out = np.asarray(positions, dtype=np.float64).copy()
    out[:, :, 0] += offset[:, None, 0]
    out[:, :, 2] += offset[:, None, 1]
    return out


def apply_pose_endpoints(positions, rotations, parents, constraints, window_frames=12):
    """Blend ``fullbody`` pose constraints in local rotation + root space, then reconstruct rigid FK positions."""
    import numpy as np
    pos = np.asarray(positions, dtype=np.float64)
    rot = np.asarray(rotations, dtype=np.float64)
    t_count, j_count = pos.shape[0], pos.shape[1]
    if t_count < 2:
        return pos.copy(), rot.copy()
    root_idx = parents.index(-1)
    offsets = recover_rest_offsets(pos, rot, parents)
    local_rots = world_to_local_rots(rot, parents)
    root_pos = pos[:, root_idx, :].copy()
    has_root2d = any(c.get("type") == "root2d" for c in (constraints or ()))
    changed = False
    for c in constraints or ():
        if c.get("type") != "fullbody":
            continue
        for f_idx, local_aa, target_root in zip(
            c.get("frame_indices", ()), c.get("local_joints_rot", ()), c.get("root_positions", ())
        ):
            frame = int(f_idx)
            if not (0 <= frame < t_count):
                continue
            changed = True
            target_loc = np.zeros((j_count, 3, 3), dtype=np.float64)
            for j in range(j_count):
                aa = local_aa[j] if j < len(local_aa) else (0.0, 0.0, 0.0)
                target_loc[j] = _axis_angle_to_mat(aa)
            root_delta = np.asarray(target_root, dtype=np.float64) - root_pos[frame]
            if has_root2d:   # Never overwrite horizontal XZ path/waypoint targets with endpoint root deltas.
                root_delta[0] = 0.0
                root_delta[2] = 0.0
            radius = max(2, min(int(window_frames), t_count - 1))
            lo, hi = max(0, frame - radius), min(t_count - 1, frame + radius)
            for t in range(lo, hi + 1):
                u = abs(t - frame) / float(radius)
                w = 0.5 * (1.0 + math.cos(math.pi * min(1.0, u)))
                if w <= 1e-6:
                    continue
                root_pos[t] += root_delta * w
                for j in range(j_count):
                    local_rots[t, j] = _slerp_mat(local_rots[t, j], target_loc[j], w)
    if not changed:
        return pos.copy(), rot.copy()
    return fk_from_local(root_pos, local_rots, parents, offsets)


def stitch_segments(segment_clips, parents=SOMA30_PARENTS, blend_frames=6):
    """Chain sequential ``(positions, rotations)`` clips while preserving exact total frame count and rigid FK."""
    import numpy as np
    if not segment_clips:
        raise ValueError("no segment clips to stitch")
    if len(segment_clips) == 1:
        return np.asarray(segment_clips[0][0], dtype=np.float64).copy(), np.asarray(segment_clips[0][1], dtype=np.float64).copy()
    root_idx = parents.index(-1)
    offsets = recover_rest_offsets(segment_clips[0][0], segment_clips[0][1], parents)
    acc_root = np.asarray(segment_clips[0][0], dtype=np.float64)[:, root_idx, :].copy()
    acc_loc = world_to_local_rots(segment_clips[0][1], parents)
    for next_pos, next_rot in segment_clips[1:]:
        n_root = np.asarray(next_pos, dtype=np.float64)[:, root_idx, :].copy()
        n_loc = world_to_local_rots(next_rot, parents)
        step_xz = (acc_root[-1, [0, 2]] - acc_root[-2, [0, 2]]) if len(acc_root) >= 2 else np.zeros(2)
        delta_xz = (acc_root[-1, [0, 2]] + step_xz) - n_root[0, [0, 2]]
        n_root[:, 0] += delta_xz[0]
        n_root[:, 2] += delta_xz[1]
        seam = len(acc_root)
        acc_root = np.concatenate([acc_root, n_root], axis=0)
        acc_loc = np.concatenate([acc_loc, n_loc], axis=0)
        # Smooth seam in local rotation & root height space without dropping frames.
        hw = min(max(1, int(blend_frames) // 2), seam - 1, len(n_root) - 1)
        if hw >= 1:
            mid_y = 0.5 * (acc_root[seam - 1, 1] + acc_root[seam, 1])
            mid_loc = [_slerp_mat(acc_loc[seam - 1, j], acc_loc[seam, j], 0.5) for j in range(len(parents))]
            for k in range(hw):
                w = 0.5 * (1.0 - math.cos(math.pi * (k + 1) / float(hw + 1)))
                t_pre = seam - hw + k
                t_post = seam + (hw - 1 - k)
                acc_root[t_pre, 1] = (1.0 - w) * acc_root[t_pre, 1] + w * mid_y
                acc_root[t_post, 1] = (1.0 - w) * acc_root[t_post, 1] + w * mid_y
                for j in range(len(parents)):
                    acc_loc[t_pre, j] = _slerp_mat(acc_loc[t_pre, j], mid_loc[j], w)
                    acc_loc[t_post, j] = _slerp_mat(acc_loc[t_post, j], mid_loc[j], w)
    return fk_from_local(acc_root, acc_loc, parents, offsets)


def _resample_times(src_times, values, dst_times, is_quat=False):
    import numpy as np
    if len(values) == 0:
        return values
    if src_times is None or len(src_times) != len(values) or len(values) == 1:
        idx = np.clip(np.arange(len(dst_times)), 0, len(values) - 1)
        return values[idx]
    t_arr = np.asarray(src_times, dtype=np.float64)
    out = np.empty((len(dst_times),) + values.shape[1:], dtype=np.float64)
    for k, dt in enumerate(dst_times):
        if dt <= t_arr[0]:
            out[k] = values[0]
            continue
        if dt >= t_arr[-1]:
            out[k] = values[-1]
            continue
        hi = int(np.searchsorted(t_arr, dt, side="right"))
        lo = max(0, hi - 1)
        hi = min(len(t_arr) - 1, hi)
        span = max(1e-9, float(t_arr[hi] - t_arr[lo]))
        a = max(0.0, min(1.0, (float(dt) - float(t_arr[lo])) / span))
        if is_quat:
            q0 = np.asarray(values[lo], dtype=np.float64)
            q1 = np.asarray(values[hi], dtype=np.float64)
            if float(np.dot(q0, q1)) < 0.0:
                q1 = -q1
            q = (1.0 - a) * q0 + a * q1
            n = float(np.linalg.norm(q))
            out[k] = q / n if n > 1e-12 else q0
        else:
            out[k] = (1.0 - a) * values[lo] + a * values[hi]
    return out


def parse_f32_streams(root_pos_path, local_rot_xyzw_path, *, joints=SOMA30_JOINTS, parents=SOMA30_PARENTS,
                      offsets=SOMA30_OFFSETS, target_frames=None):
    """Load upstream kimodo.cpp native ``root_positions.f32`` and ``local_rotations_xyzw.f32`` via exact FK."""
    import numpy as np
    root_raw = np.fromfile(Path(root_pos_path), dtype=np.float32)
    rot_raw = np.fromfile(Path(local_rot_xyzw_path), dtype=np.float32)
    j_count = len(joints)
    if root_raw.size == 0 or root_raw.size % 3 != 0:
        raise ValueError("invalid root_positions.f32 stream")
    t_count = root_raw.size // 3
    if rot_raw.size != t_count * j_count * 4:
        raise ValueError("local_rotations_xyzw.f32 shape mismatch (%d floats for %d frames x %d joints)"
                         % (rot_raw.size, t_count, j_count))
    root_pos = root_raw.reshape((t_count, 3)).astype(np.float64)
    quats = rot_raw.reshape((t_count, j_count, 4)).astype(np.float64)
    if target_frames and int(target_frames) != t_count and t_count >= 2:
        src_t = np.linspace(0.0, 1.0, t_count)
        dst_t = np.linspace(0.0, 1.0, int(target_frames))
        root_pos = _resample_times(src_t, root_pos, dst_t, is_quat=False)
        quats = np.stack([_resample_times(src_t, quats[:, j], dst_t, is_quat=True) for j in range(j_count)], axis=1)
        t_count = int(target_frames)
    local_rots = np.empty((t_count, j_count, 3, 3), dtype=np.float64)
    for t in range(t_count):
        for j in range(j_count):
            local_rots[t, j] = _quat_to_mat(quats[t, j])
    return fk_from_local(root_pos, local_rots, parents, offsets)


def parse_glb_skeleton_animation(glb_path, joints=SOMA30_JOINTS, parents=SOMA30_PARENTS,
                                 rest_positions=SOMA30_REST, target_frames=None, offsets=SOMA30_OFFSETS):
    """Read a skeleton GLB into exact rigid ``(positions [T,J,3], rotations [T,J,3,3])``."""
    import numpy as np
    raw = Path(glb_path).read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise ValueError("not a valid GLB file")
    off = 12
    json_chunk = bin_chunk = None
    while off + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, off)
        off += 8
        data = raw[off:off + chunk_len]
        off += chunk_len
        if chunk_type == 0x4E4F534A:
            json_chunk = json.loads(data.decode("utf-8"))
        elif chunk_type == 0x004E4942:
            bin_chunk = data
    if not json_chunk or bin_chunk is None:
        raise ValueError("GLB missing JSON or BIN chunk")
    accessors = json_chunk.get("accessors", [])
    views = json_chunk.get("bufferViews", [])
    nodes = json_chunk.get("nodes", [])
    anims = json_chunk.get("animations", [])
    if not anims:
        raise ValueError("GLB contains no animations")

    def read_accessor(idx):
        acc = accessors[idx]
        view = views[acc["bufferView"]]
        base_off = int(view.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        count = int(acc["count"])
        comp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
        dtype = {5126: np.float32, 5123: np.uint16, 5125: np.uint32}[acc["componentType"]]
        item_sz = np.dtype(dtype).itemsize
        stride = int(view.get("byteStride") or (comp * item_sz))
        if stride == comp * item_sz:
            arr = np.frombuffer(bin_chunk, dtype=dtype, count=count * comp, offset=base_off)
            return arr.reshape((count, comp)).copy() if comp > 1 else arr.copy()
        out = np.empty((count, comp), dtype=dtype)
        for k in range(count):
            out[k] = np.frombuffer(bin_chunk, dtype=dtype, count=comp, offset=base_off + k * stride)
        return out if comp > 1 else out[:, 0]

    name_to_idx = {n: i for i, n in enumerate(joints)}
    node_to_joint = {ni: name_to_idx[nd.get("name", "")] for ni, nd in enumerate(nodes)
                     if nd.get("name", "") in name_to_idx}
    if not node_to_joint:
        raise ValueError("unrecognized_skeleton: GLB nodes do not match canonical SOMA30 joints")
    anim = anims[0]
    samplers = anim.get("samplers", [])
    local_rots, local_times = {}, {}
    root_trans = root_times = None
    max_time = 0.0
    max_samples = 0
    for ch in anim.get("channels", []):
        tgt = ch.get("target", {})
        node_idx = tgt.get("node")
        if node_idx not in node_to_joint:
            continue
        j_idx = node_to_joint[node_idx]
        sampler = samplers[ch["sampler"]]
        values = read_accessor(sampler["output"])
        times = read_accessor(sampler["input"]) if "input" in sampler else None
        max_samples = max(max_samples, len(values))
        if times is not None and len(times):
            max_time = max(max_time, float(times[-1]))
        if tgt.get("path") == "rotation":
            local_rots[j_idx], local_times[j_idx] = values, times
        elif tgt.get("path") == "translation" and parents[j_idx] < 0:
            root_trans, root_times = values, times
    if not local_rots and root_trans is None:
        raise ValueError("unrecognized_skeleton: GLB animation has no matching joint channels")

    if target_frames:
        frame_count = max(2, int(target_frames))
    elif max_time > 0.0:
        frame_count = max(2, int(round(max_time * MODEL_FPS)) + 1)
    else:
        frame_count = max(2, max_samples)
    dst_times = (np.linspace(0.0, max_time, frame_count) if max_time > 0.0
                 else np.arange(frame_count, dtype=np.float64) / MODEL_FPS)

    # Prefer node rest translations from the GLB when present; fall back to canonical SOMA30 offsets.
    eff_offsets = np.asarray(offsets, dtype=np.float64).copy()
    node_rest_rot_inv = {}
    for ni, j_idx in node_to_joint.items():
        nd = nodes[ni]
        if "translation" in nd and parents[j_idx] >= 0:
            eff_offsets[j_idx] = np.asarray(nd["translation"], dtype=np.float64)
        if "rotation" in nd:
            node_rest_rot_inv[j_idx] = _quat_to_mat(nd["rotation"]).T

    if root_trans is not None:
        root_pos = _resample_times(root_times, np.asarray(root_trans, dtype=np.float64), dst_times, is_quat=False)
    else:
        root_pos = np.repeat(np.asarray(rest_positions[0], dtype=np.float64)[None, :], frame_count, axis=0)

    loc_mats = np.empty((frame_count, len(joints), 3, 3), dtype=np.float64)
    for j in range(len(joints)):
        if j in local_rots:
            qs = _resample_times(local_times[j], np.asarray(local_rots[j], dtype=np.float64), dst_times, is_quat=True)
            r_inv = node_rest_rot_inv.get(j)
            for t in range(frame_count):
                m = _quat_to_mat(qs[t])
                loc_mats[t, j] = (r_inv @ m) if r_inv is not None else m
        else:
            loc_mats[:, j] = np.eye(3, dtype=np.float64)
    return fk_from_local(root_pos, loc_mats, parents, eff_offsets)
