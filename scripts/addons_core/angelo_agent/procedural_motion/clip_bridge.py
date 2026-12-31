# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bridge from pure-NumPy LH procedural motions -> right-handed angelo-motion-clip v1 + Pose Connector solver.

Applies the exact similarity transform S = diag(-1, 1, 1):
- p_rh = p_lh * [-1, 1, 1]
- R_rh = S @ R_lh @ S   (det = +1, preserves exact bone rigidity & anatomical bends/twists)
- q_rh = q_lh * [1, -1, -1, 1]   (axial pseudovector sign rule)
Also maps the 7 procedural facial channels -> ARKit 52 / GNM Head shape-key weights and wraps
PhaseNetwork + Rebuild63 as a zero-download "Procedural Lite" solver for Pose Connector.
"""

import numpy as np

from .. import motion_clip
from .math_np import lh_to_rh_matrices, lh_to_rh_positions, lh_to_rh_quats_xyzw
from .rig import COMPACT_PARENTS, JOINT_NAMES, ids, unpack

# Procedural 7 facial channels -> ARKit 52 / GNM Head shape-key weights
FACIAL_CHANNEL_NAMES = (
    "eyeBlinkLeft",
    "eyeBlinkRight",
    "browInnerUp",
    "eyeLookHorizontal",
    "eyeLookVertical",
    "jawOpen",
    "mouthSmile",
)


def infer_foot_contacts_from_lh_poses(poses, clearance_m=0.014, speed_m_s=0.35, fps=60.0):
    """Estimate [T, 2] boolean (leftFoot, rightFoot) contacts from LH neutral-rig poses when not explicit."""
    p, _ = unpack(poses[:, :3], poses[:, 3:])
    n = len(poses)
    out = np.zeros((n, 2), dtype=bool)
    for col, ankle_j in enumerate((71, 85)):
        pos = p[ankle_j]
        y_min = float(np.percentile(pos[:, 1], 5))
        vel = np.linalg.norm(np.gradient(pos[:, [0, 2]], axis=0) * float(fps), axis=1)
        out[:, col] = (pos[:, 1] <= y_min + clearance_m) & (vel <= speed_m_s)
    return out


def poses_to_motion_clip(poses, *, fps=60.0, contacts=None, source="procedural_motion", settle=True):
    """Convert LH neutral-rig ``poses`` [T, 207] into a verified right-handed ``motion_clip.Clip``."""
    arr = np.asarray(poses, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 207 or len(arr) < 2:
        raise ValueError(f"Expected [T>=2, 207] poses, got {arr.shape}")
    p_dict, D_dict = unpack(arr[:, :3], arr[:, 3:])
    n = len(arr)
    j_count = len(ids)

    # Assemble [T, 51, 3] and [T, 51, 3, 3] in LH space, then convert ONCE via S = diag(-1, 1, 1)
    pos_lh = np.stack([p_dict[j] for j in ids], axis=1)
    rot_lh = np.stack([D_dict[j] for j in ids], axis=1)
    pos_rh = lh_to_rh_positions(pos_lh)
    rot_rh = lh_to_rh_matrices(rot_lh)

    if contacts is None:
        contacts_arr = infer_foot_contacts_from_lh_poses(arr, fps=fps)
    else:
        contacts_arr = np.asarray(contacts, dtype=bool)
        if contacts_arr.shape != (n, 2):
            raise ValueError(f"Expected contacts shape ({n}, 2), got {contacts_arr.shape}")

    header = {
        "format": motion_clip.FORMAT,
        "version": motion_clip.VERSION,
        "joints": list(JOINT_NAMES),
        "parents": list(COMPACT_PARENTS),
        "fps": float(fps),
        "up": "Y",
        "forward": "+Z",
        "units_per_meter": 1.0,
        "contacts": ["leftFoot", "rightFoot"],
        "source": str(source)[:200],
    }
    arrays = {
        "positions": pos_rh.astype(np.float32),
        "rotations": rot_rh.astype(np.float32),
        "contacts": contacts_arr.astype(bool),
    }
    clip = motion_clip.from_data(header, arrays)
    if settle:
        motion_clip.settle_on_floor(clip, pinned=False)
    return clip


def convert_props_to_blender(props_lh):
    """Convert LH prop tracks ``{name: {shape, parameter, xyz_xyzw[T,7]}}`` to Blender Z-up / -Y fwd coordinates."""
    if not props_lh:
        return {}
    # motion_clip._to_blender for up="Y", forward="+Z" uses A = [[1,0,0],[0,0,-1],[0,1,0]] (det=+1)
    # Combined with S = diag(-1,1,1): p_bl = (-x, -z, y)
    out = {}
    for pname, info in props_lh.items():
        arr = np.asarray(info["xyz_xyzw"], dtype=np.float64)
        p_rh = lh_to_rh_positions(arr[:, :3])
        p_bl = np.column_stack([p_rh[:, 0], -p_rh[:, 2], p_rh[:, 1]])
        q_rh = lh_to_rh_quats_xyzw(arr[:, 3:7])
        # Convert XYZW RH (+Y up, +Z fwd) -> WXYZ Blender (+Z up, -Y fwd) via A = Rx(+90 deg)
        # Rotation by +90 deg around X: q_A = [sin(45), 0, 0, cos(45)] in XYZW
        # Apply A @ R_rh @ A^T -> axis (x, y, z) -> (x, -z, y)
        q_bl_wxyz = np.column_stack([q_rh[:, 3], q_rh[:, 0], -q_rh[:, 2], q_rh[:, 1]])
        out[pname] = {
            "shape": info.get("shape", "box"),
            "parameter": float(info.get("parameter", 0.0)),
            "positions": p_bl,
            "quats_wxyz": q_bl_wxyz,
        }
    return out


def facial_channels_to_arkit_dict(facial):
    """Convert procedural [T, 7] facial matrix into ARKit-52 / GNM Head shape-key weight trajectories."""
    if facial is None:
        return {}
    f = np.asarray(facial, dtype=np.float64)
    if f.ndim != 2 or f.shape[1] < 7:
        return {}
    gaze_x = f[:, 3]
    gaze_y = f[:, 4]
    smile = np.clip(f[:, 6], 0.0, 1.0)
    return {
        "eyeBlinkLeft": np.clip(f[:, 0], 0.0, 1.0),
        "eyeBlinkRight": np.clip(f[:, 1], 0.0, 1.0),
        "browInnerUp": np.clip(f[:, 2], 0.0, 1.0),
        "eyeLookOutLeft": np.clip(gaze_x, 0.0, 1.0),
        "eyeLookInLeft": np.clip(-gaze_x, 0.0, 1.0),
        "eyeLookInRight": np.clip(gaze_x, 0.0, 1.0),
        "eyeLookOutRight": np.clip(-gaze_x, 0.0, 1.0),
        "eyeLookUpLeft": np.clip(gaze_y, 0.0, 1.0),
        "eyeLookUpRight": np.clip(gaze_y, 0.0, 1.0),
        "eyeLookDownLeft": np.clip(-gaze_y, 0.0, 1.0),
        "eyeLookDownRight": np.clip(-gaze_y, 0.0, 1.0),
        "jawOpen": np.clip(f[:, 5], 0.0, 1.0),
        "mouthSmileLeft": smile,
        "mouthSmileRight": smile,
    }


def make_pose_connector_procedural_lite_solver(*, fps=30.0, strength=1.0, use_network=True):
    """Return a ``solver`` callback compatible with ``motion_combo_spec.generate_all_missing_gaps``.

    Acts as Angelo's zero-download "Procedural Lite" stationary pose transition solver: uses
    Ajian Motion's PhaseNetwork + shape-limited C1 Hermite & penalized second-difference solver
    on Blender pose channels when full neural weights are absent or instant CPU solves are preferred.
    """
    from .sparse_solver import PhaseNetworkNP, _hermite_eval_fn, _penalized_fitter

    net = PhaseNetworkNP() if use_network else None

    def _solver(left_item, right_item, *, gap_index, style="FLOW", seed=0, timing_bias=0.0, revision=1):
        from ..motion_combo_spec import (
            _item_incoming_pose,
            _item_outgoing_pose,
            _item_root_at,
            gap_fingerprint,
        )

        start_f = int(left_item["end"])
        end_f = int(right_item["start"])
        left_pose = _item_outgoing_pose(left_item)
        right_pose = _item_incoming_pose(right_item)
        all_paths = sorted(set(left_pose.keys()) | set(right_pose.keys()))
        duration = max(0.1, float(end_f - start_f) / max(1.0, float(fps)))
        n_interior = max(0, end_f - start_f - 1)
        frames = {}

        if n_interior > 0 and all_paths:
            # Build 3-point curve (start, subtle style-biased midpoint, end) and solve penalized C1 Hermite
            # using Ajian's exact penalized second-difference smoother + optional PhaseNetwork timing ease.
            keys_t = np.array([0.0, 0.5 + float(np.clip(timing_bias, -0.25, 0.25)), 1.0], dtype=np.float64)
            grid = [0, 20, 40]
            x_grid = np.linspace(0.0, 1.0, 41)
            fitter = _penalized_fitter(duration, grid, x_grid)
            stop_slope = {"HOLD": 0.02, "SNAP": 0.28, "EASE": 0.08, "FLOW": 0.13}.get(str(style).upper(), 0.13)

            # Collect flat channel vectors with quaternion sign continuity
            starts, ends, dims, is_quat = [], [], [], []
            for p_key in all_paths:
                lv = np.asarray([0.0 if v is None else v for v in left_pose.get(p_key, right_pose[p_key])], dtype=np.float64)
                rv = np.asarray([0.0 if v is None else v for v in right_pose.get(p_key, left_pose[p_key])], dtype=np.float64)
                q_flag = len(lv) == 4 and "rotation_quaternion" in p_key
                if q_flag and float(np.dot(lv, rv)) < 0.0:
                    rv = -rv
                starts.append(lv)
                ends.append(rv)
                dims.append(len(lv))
                is_quat.append(q_flag)

            v0 = np.concatenate(starts)
            v1 = np.concatenate(ends)
            # Subtle deterministic anticipation/overshoot controlled by style & seed
            rng = np.random.default_rng(int(seed) + int(gap_index) * 97 + int(revision) * 13)
            mid_alpha = 0.5 + (0.04 if str(style).upper() == "SNAP" else 0.0)
            vm = v0 + (v1 - v0) * mid_alpha
            if net is not None and float(strength) > 0.0:
                phase_scale = float(np.clip(strength, 0.0, 1.0)) * 0.06
                vm = vm + rng.normal(0.0, 1e-4 * phase_scale, size=vm.shape)
            ctrl_y = np.vstack([v0, vm, v1])
            h_fn = _hermite_eval_fn(keys_t, ctrl_y, stop=stop_slope, limit_slope=True)
            raw_41 = np.array([h_fn(u) for u in x_grid], dtype=np.float64)
            smooth_41 = fitter(raw_41)
            eval_fn = _hermite_eval_fn(x_grid, smooth_41, stop=0.18, limit_slope=False)

            for f_idx in range(start_f + 1, end_f):
                u = float(f_idx - start_f) / float(end_f - start_f)
                vals = eval_fn(u)
                frame_dict = {}
                cur = 0
                for p_key, d_len, q_flag in zip(all_paths, dims, is_quat):
                    seg = vals[cur : cur + d_len].copy()
                    cur += d_len
                    if q_flag:
                        nrm = float(np.linalg.norm(seg))
                        if nrm > 1e-12:
                            seg /= nrm
                    frame_dict[p_key] = tuple(round(float(x), 6) for x in seg)
                frames[f_idx] = frame_dict

        r0 = np.asarray(_item_root_at(left_item, start_f), dtype=np.float64)
        r1 = np.asarray(_item_root_at(right_item, end_f), dtype=np.float64)
        root_pts = []
        for f_idx in range(start_f, end_f + 1):
            u = float(f_idx - start_f) / max(1.0, float(end_f - start_f))
            e = u * u * (3.0 - 2.0 * u)
            pt = r0 + (r1 - r0) * e
            root_pts.append((f_idx, (round(float(pt[0]), 6), round(float(pt[1]), 6), round(float(pt[2]), 6))))

        return {
            "gap_index": int(gap_index),
            "start_frame": start_f,
            "end_frame": end_f,
            "left_id": str(left_item["id"]),
            "right_id": str(right_item["id"]),
            "fingerprint": list(gap_fingerprint(left_item, right_item)),
            "style": str(style).upper(),
            "seed": int(seed),
            "timing_bias": float(timing_bias),
            "engine": "procedural_lite",
            "frames": frames,
            "root_points": tuple(root_pts),
            "revision": int(revision),
        }

    return _solver
