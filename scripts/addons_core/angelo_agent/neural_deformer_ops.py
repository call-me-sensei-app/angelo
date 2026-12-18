# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local PCA + RBF-MLP Neural Deformer trained directly from simulated cloth & soft-tissue poses."""

import json
import math
from pathlib import Path
import time

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .neural_deformer_export import (
    evaluate_mlp_2layer,
    export_model_to_hlsl,
    export_model_to_onnx_bytes,
    install_neural_live_hook,
    train_mlp_2layer,
)
from .refusal_codes import RefusalError
from .v27_char_spec import NEURAL_DEFORM_PROP
from .v300_path_guard import require_write_path
from . import mesh_buffers


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _featurize(poses_pd, centers_cd, sigma):
    # Non-linear RBF + trigonometric + affine feature map: [1, theta, sin(theta), cos(theta), exp(-||theta-c||^2 / 2s^2)]
    p, _d = poses_pd.shape
    diff = poses_pd[:, None, :] - centers_cd[None, :, :]
    sq = np.sum(diff * diff, axis=2)
    rbf = np.exp(-sq / max(1e-6, 2.0 * sigma * sigma))
    return np.concatenate([np.ones((p, 1), dtype=np.float64), poses_pd, np.sin(poses_pd), np.cos(poses_pd), rbf], axis=1)


def _simulate_training_poses(obj, rest_co, edges, rest_len, n_samples):
    # Physically simulate cloth/soft-tissue equilibrium under varied joint bend/twist/gravity-tilted poses!
    n_v = rest_co.shape[0]
    poses = np.zeros((n_samples, 3), dtype=np.float64)
    deltas = np.zeros((n_samples, n_v * 3), dtype=np.float64)
    z_max = float(rest_co[:, 2].max()) if n_v else 0.0
    pinned = (rest_co[:, 2] >= z_max - 0.05) if n_v else np.zeros(0, dtype=bool)
    free = ~pinned

    for i in range(n_samples):
        ang_x = math.sin(2.0 * math.pi * i / n_samples) * 0.75
        ang_y = math.cos(2.0 * math.pi * i / n_samples) * 0.65
        twist_z = math.sin(4.0 * math.pi * i / n_samples) * 0.45
        poses[i] = (ang_x, ang_y, twist_z)

        pos = rest_co.astype(np.float64).copy()
        # Exact SO(3) rotated gravity vector: R_x(ang_x) * R_y(ang_y) * [0, 0, -9.81] has exact norm 9.81
        grav_pose = np.array([
            -math.sin(ang_y) * 9.81,
            math.sin(ang_x) * math.cos(ang_y) * 9.81,
            -math.cos(ang_x) * math.cos(ang_y) * 9.81,
        ])
        ct, st = math.cos(twist_z * 0.5), math.sin(twist_z * 0.5)
        px, py = pos[pinned, 0].copy(), pos[pinned, 1].copy()
        pos[pinned, 0] = ct * px - st * py
        pos[pinned, 1] = st * px + ct * py

        vel = np.zeros_like(pos)
        dt = 1.0 / 60.0
        val_deg = np.maximum(1.0, np.bincount(edges.ravel(), minlength=n_v).astype(np.float64))[:, None] if len(edges) else None
        for _ in range(8):
            old_pos = pos.copy()
            vel[free] = vel[free] * math.exp(-4.0 * dt) + grav_pose * dt
            pos[free] += vel[free] * dt
            if len(edges):
                for _it in range(3):
                    d = pos[edges[:, 1]] - pos[edges[:, 0]]
                    ln = np.linalg.norm(d, axis=1, keepdims=True)
                    ok = ln[:, 0] > 1e-7
                    corr = np.zeros_like(d)
                    corr[ok] = ((ln[ok] - rest_len[ok, None]) / ln[ok]) * d[ok] * 0.48
                    dp = np.zeros_like(pos)
                    np.add.at(dp, edges[:, 0], np.where(pinned[edges[:, 0], None], 0.0, corr))
                    np.add.at(dp, edges[:, 1], np.where(pinned[edges[:, 1], None], 0.0, -corr))
                    pos += dp / val_deg
            vel[free] = (pos[free] - old_pos[free]) / dt
        deltas[i] = (pos - rest_co).ravel()
    return poses, deltas


def _extract_armature_pose_vec(arm_obj):
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return np.zeros(3, dtype=np.float64)
    vals = []
    for pb in list(arm_obj.pose.bones)[:3]:
        eul = pb.rotation_euler if pb.rotation_mode != "QUATERNION" else pb.rotation_quaternion.to_euler()
        vals.append(float(eul.x))
    while len(vals) < 3:
        vals.append(0.0)
    return np.array(vals[:3], dtype=np.float64)


def _train_model(poses, deltas, max_basis, reg):
    # SVD spatial PCA compression + closed-form regularized RBF-MLP regression
    mean_d = deltas.mean(axis=0)
    centered = deltas - mean_d[None, :]
    _u, s, vt = np.linalg.svd(centered, full_matrices=False)
    k = max(1, min(int(max_basis), vt.shape[0]))
    basis = vt[:k]  # (k, 3N)
    coeffs = centered @ basis.T  # (P, k)

    centers = poses.copy()
    sigma = max(0.35, float(np.std(poses)) * 1.1)
    phi = _featurize(poses, centers, sigma)  # (P, F)
    gram = phi.T @ phi + float(reg) * np.eye(phi.shape[1], dtype=np.float64)
    weights = np.linalg.solve(gram, phi.T @ coeffs)  # (F, k)

    pred_deltas = (phi @ weights) @ basis + mean_d[None, :]
    rmse_mm = float(np.sqrt(np.mean((pred_deltas - deltas) ** 2)) * 1000.0)
    return {
        "version": 1,
        "pose_dim": int(poses.shape[1]),
        "basis_k": int(k),
        "sigma": float(sigma),
        "rmse_mm": round(rmse_mm, 4),
        "centers": centers.tolist(),
        "weights": weights.tolist(),
        "mean_delta": np.round(mean_d, 6).tolist(),
        "basis": np.round(basis, 6).tolist(),
    }


def evaluate_neural_deformer(model, pose_vec):
    """Evaluate trained neural deformer (2-layer MLP or RBF) in < 1 ms and return (N, 3) offset array."""
    if model.get("architecture") == "MLP_2LAYER":
        return evaluate_mlp_2layer(model, pose_vec)
    p_arr = np.array(pose_vec, dtype=np.float64).reshape((1, -1))
    d = int(model["pose_dim"])
    if p_arr.shape[1] < d:
        p_arr = np.pad(p_arr, ((0, 0), (0, d - p_arr.shape[1])))
    else:
        p_arr = p_arr[:, :d]
    centers = np.array(model["centers"], dtype=np.float64)
    weights = np.array(model["weights"], dtype=np.float64)
    basis = np.array(model["basis"], dtype=np.float64)
    mean_d = np.array(model["mean_delta"], dtype=np.float64)
    phi = _featurize(p_arr, centers, float(model["sigma"]))
    delta_flat = ((phi @ weights) @ basis + mean_d[None, :])[0]
    return delta_flat.reshape((-1, 3))


def apply_neural_deformer_ops(context, obj, operation):
    """Train, evaluate, or export local neural pose-space deformer weights on ``obj``."""
    _mesh(context, obj)
    p = operation["parameters"]
    op = p["operation"]
    n_v = len(obj.data.vertices)
    rest = np.empty(n_v * 3, dtype=np.float32)
    mesh_buffers.read_positions(obj.data, rest)
    rest = rest.reshape((n_v, 3))

    if op == "TRAIN_FROM_SIM":
        edges = np.array([(e.vertices[0], e.vertices[1]) for e in obj.data.edges], dtype=np.int32)
        if edges.size == 0:
            edges = np.zeros((0, 2), dtype=np.int32)
        rest_len = np.linalg.norm(rest[edges[:, 1]] - rest[edges[:, 0]], axis=1) if len(edges) else np.zeros(0, dtype=np.float32)
        t0 = time.perf_counter()
        poses, deltas = _simulate_training_poses(obj, rest, edges, rest_len, int(p["pose_samples"]))
        arch = str(p.get("architecture") or "MLP_2LAYER").upper()
        if arch == "MLP_2LAYER":
            model = train_mlp_2layer(
                poses, deltas, max_basis=int(p["hidden_basis"]),
                hidden_dim=int(p.get("hidden_dim", 24)), reg=float(p["regularization"]),
            )
        else:
            model = _train_model(poses, deltas, int(p["hidden_basis"]), float(p["regularization"]))
            model["architecture"] = "RBF_RIDGE"
        model["schema"] = "angelo_neural_deformer_v1"
        model["rest_co"] = np.round(rest, 6).tolist()
        train_ms = (time.perf_counter() - t0) * 1000.0
        raw = json.dumps(model)
        obj[NEURAL_DEFORM_PROP] = raw
        obj.data[NEURAL_DEFORM_PROP] = raw
        if hasattr(context, "extras") and operation.get("target"):
            context.extras.setdefault("v300_prop_syncs", []).append((operation["target"], NEURAL_DEFORM_PROP, raw))
        _update_stage(context)
        return _readback(obj, operation, neural_deformer={
            "trained": True, "architecture": model["architecture"], "samples": int(p["pose_samples"]),
            "basis_k": model["basis_k"], "train_rmse_mm": model["rmse_mm"], "train_ms": round(train_ms, 2),
        })

    raw = (obj.data.get(NEURAL_DEFORM_PROP) if obj.data else None) or obj.get(NEURAL_DEFORM_PROP)
    if not isinstance(raw, str) or not raw.startswith("{"):
        raise RefusalError("neural_deformer_ops: no trained model on object; run TRAIN_FROM_SIM first", code="VALIDATION")
    model = json.loads(raw)

    if op in {"EXPORT_WEIGHTS", "EXPORT_ONNX", "EXPORT_HLSL"}:
        out_p = require_write_path(p["export_path"])
        if op == "EXPORT_ONNX":
            payload = export_model_to_onnx_bytes(model)
        elif op == "EXPORT_HLSL":
            payload = export_model_to_hlsl(model)
        else:
            payload = raw
        if hasattr(context, "extras"):
            context.extras.setdefault("v300_file_writes", []).append((str(out_p), payload))
        else:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(payload, (bytes, bytearray)):
                out_p.write_bytes(payload)
            else:
                out_p.write_text(payload, encoding="utf-8")
        _update_stage(context)
        return _readback(obj, operation, neural_deformer={
            "exported_path": str(out_p), "format": op.replace("EXPORT_", ""), "bytes": len(payload),
        })

    if op in {"INSTALL_LIVE_HOOK", "REMOVE_LIVE_HOOK"}:
        from .scene_checkpoint_ops import _canonical_obj_name
        arm = _resolve_obj(context, context.scene, p.get("armature"))
        arm_canon = _canonical_obj_name(arm.name) if arm is not None else None
        enabled = op == "INSTALL_LIVE_HOOK"
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v300_neural_live_hooks", []).append((operation["target"], arm_canon, enabled))
            _update_stage(context)
            return _readback(obj, operation, neural_deformer={"planned": True, "live_hook": enabled, "armature": arm_canon})
        st = install_neural_live_hook(obj, arm_name=arm_canon, enabled=enabled)
        _update_stage(context)
        return _readback(obj, operation, neural_deformer=st)

    # EVALUATE_POSE
    arm = _resolve_obj(context, context.scene, p.get("armature"))
    pose_vec = p.get("pose_vector") if p.get("pose_vector") is not None else _extract_armature_pose_vec(arm)
    t0 = time.perf_counter()
    delta = evaluate_neural_deformer(model, pose_vec)
    eval_ms = (time.perf_counter() - t0) * 1000.0
    base_rest = np.array(model.get("rest_co", rest), dtype=np.float32)
    if base_rest.shape != (n_v, 3) or delta.shape != (n_v, 3):
        raise RefusalError(
            f"neural_deformer_ops: mesh vertex count ({n_v}) does not match trained model ({len(base_rest)})",
            code="VALIDATION",
        )
    deformed = base_rest + delta.astype(np.float32)
    mesh_buffers.write_positions(obj.data, deformed.ravel())
    obj.data.update()
    _update_stage(context)
    return _readback(obj, operation, neural_deformer={
        "evaluated": True, "max_disp_mm": round(float(np.linalg.norm(delta, axis=1).max()) * 1000.0, 3),
        "eval_ms": round(eval_ms, 3),
    })
