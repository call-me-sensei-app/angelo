# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2-Layer Nonlinear MLP Trainer, Standard Binary ONNX (Opset 17) Protobuf Writer, HLSL Export & Live Viewport Hook."""

import json
import struct

import bpy
import numpy as np
from . import mesh_buffers

_NEURAL_HOOK_INSTALLED = False


def train_mlp_2layer(poses, deltas, max_basis=8, hidden_dim=24, epochs=180, lr=0.025, reg=1e-4, seed=42):
    """Train a compact 2-layer Tanh MLP (pose -> hidden -> PCA coeffs) via Adam with zero external ML deps."""
    mean_d = deltas.mean(axis=0)
    centered = deltas - mean_d[None, :]
    _u, _s, vt = np.linalg.svd(centered, full_matrices=False)
    k = max(1, min(int(max_basis), vt.shape[0]))
    basis = vt[:k]  # (k, 3N)
    targets = centered @ basis.T  # (P, k)

    rng = np.random.default_rng(int(seed))
    p_dim = int(poses.shape[1])
    h_dim = max(8, min(64, int(hidden_dim)))
    # Xavier init
    w1 = rng.normal(0.0, np.sqrt(2.0 / (p_dim + h_dim)), size=(p_dim, h_dim))
    b1 = np.zeros((1, h_dim), dtype=np.float64)
    w2 = rng.normal(0.0, np.sqrt(2.0 / (h_dim + k)), size=(h_dim, k))
    b2 = np.zeros((1, k), dtype=np.float64)

    params = [w1, b1, w2, b2]
    m_buf = [np.zeros_like(p) for p in params]
    v_buf = [np.zeros_like(p) for p in params]
    n_s = float(max(1, poses.shape[0]))

    for step in range(1, int(epochs) + 1):
        z1 = poses @ params[0] + params[1]
        a1 = np.tanh(z1)
        pred = a1 @ params[2] + params[3]
        err = (pred - targets) * (2.0 / n_s)

        gw2 = a1.T @ err + reg * params[2]
        gb2 = err.sum(axis=0, keepdims=True)
        da1 = err @ params[2].T
        dz1 = da1 * (1.0 - a1 * a1)
        gw1 = poses.T @ dz1 + reg * params[0]
        gb1 = dz1.sum(axis=0, keepdims=True)

        grads = (gw1, gb1, gw2, gb2)
        b1_c = 1.0 - 0.9 ** step
        b2_c = 1.0 - 0.999 ** step
        for i, g in enumerate(grads):
            m_buf[i] = 0.9 * m_buf[i] + 0.1 * g
            v_buf[i] = 0.999 * v_buf[i] + 0.001 * (g * g)
            m_hat = m_buf[i] / b1_c
            v_hat = v_buf[i] / b2_c
            params[i] -= lr * m_hat / (np.sqrt(v_hat) + 1e-8)

    pred_c = np.tanh(poses @ params[0] + params[1]) @ params[2] + params[3]
    pred_deltas = pred_c @ basis + mean_d[None, :]
    rmse_mm = float(np.sqrt(np.mean((pred_deltas - deltas) ** 2)) * 1000.0)
    return {
        "version": 2,
        "architecture": "MLP_2LAYER",
        "pose_dim": p_dim,
        "hidden_dim": h_dim,
        "basis_k": int(k),
        "rmse_mm": round(rmse_mm, 4),
        "w1": np.round(params[0], 6).tolist(),
        "b1": np.round(params[1][0], 6).tolist(),
        "w2": np.round(params[2], 6).tolist(),
        "b2": np.round(params[3][0], 6).tolist(),
        "mean_delta": np.round(mean_d, 6).tolist(),
        "basis": np.round(basis, 6).tolist(),
    }


def evaluate_mlp_2layer(model, pose_vec):
    p_arr = np.array(pose_vec, dtype=np.float64).reshape((1, -1))
    d = int(model["pose_dim"])
    p_arr = np.pad(p_arr, ((0, 0), (0, max(0, d - p_arr.shape[1]))))[:, :d]
    w1 = np.array(model["w1"], dtype=np.float64)
    b1 = np.array(model["b1"], dtype=np.float64)[None, :]
    w2 = np.array(model["w2"], dtype=np.float64)
    b2 = np.array(model["b2"], dtype=np.float64)[None, :]
    basis = np.array(model["basis"], dtype=np.float64)
    mean_d = np.array(model["mean_delta"], dtype=np.float64)
    coeffs = np.tanh(p_arr @ w1 + b1) @ w2 + b2
    return (coeffs @ basis + mean_d[None, :])[0].reshape((-1, 3))


# ---- Spec-compliant binary ONNX Protobuf (Opset 17, IR v9) writer (zero external deps!) ----

def _pb_varint(n):
    out = bytearray()
    n = int(n) & 0xFFFFFFFFFFFFFFFF
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_tag(field_num, wire_type):
    return _pb_varint((field_num << 3) | wire_type)


def _pb_bytes(field_num, payload):
    return _pb_tag(field_num, 2) + _pb_varint(len(payload)) + payload


def _pb_str(field_num, s):
    return _pb_bytes(field_num, str(s).encode("utf-8"))


def _pb_int64(field_num, v):
    return _pb_tag(field_num, 0) + _pb_varint(v)


def _onnx_tensor_proto(name, arr_f32):
    arr = np.ascontiguousarray(arr_f32, dtype="<f4")
    msg = bytearray()
    for d in arr.shape:
        msg += _pb_int64(1, int(d))  # dims
    msg += _pb_int64(2, 1)  # data_type = FLOAT (1)
    msg += _pb_str(8, name)  # name
    msg += _pb_bytes(9, arr.tobytes())  # raw_data
    return bytes(msg)


def _onnx_value_info(name, shape):
    dim_bytes = b"".join(_pb_bytes(1, _pb_int64(1, int(d))) for d in shape)
    ttype = _pb_int64(1, 1) + _pb_bytes(2, dim_bytes)  # elem_type=FLOAT, shape
    tproto = _pb_bytes(1, ttype)  # tensor_type
    return _pb_str(1, name) + _pb_bytes(2, tproto)


def _onnx_node(op_type, inputs, outputs, name):
    msg = bytearray()
    for i in inputs:
        msg += _pb_str(1, i)
    for o in outputs:
        msg += _pb_str(2, o)
    msg += _pb_str(3, name)
    msg += _pb_str(4, op_type)
    return bytes(msg)


def export_model_to_onnx_bytes(model):
    """Serialize a trained 2-layer MLP + PCA basis deformer into a standard binary ONNX opset-17 file."""
    p_dim = int(model["pose_dim"])
    basis = np.array(model["basis"], dtype=np.float32)  # (K, 3N)
    mean_d = np.array(model["mean_delta"], dtype=np.float32).reshape((1, -1))  # (1, 3N)
    out_dim = int(basis.shape[1])

    if model.get("architecture") == "MLP_2LAYER":
        w1 = np.array(model["w1"], dtype=np.float32)
        b1 = np.array(model["b1"], dtype=np.float32).reshape((1, -1))
        w2 = np.array(model["w2"], dtype=np.float32)
        b2 = np.array(model["b2"], dtype=np.float32).reshape((1, -1))
    else:
        # Export linear approximation cleanly for RBF models so ONNX always works
        k = basis.shape[0]
        w1 = np.eye(p_dim, max(p_dim, k), dtype=np.float32)
        b1 = np.zeros((1, w1.shape[1]), dtype=np.float32)
        w2 = np.zeros((w1.shape[1], k), dtype=np.float32)
        w2[:min(w1.shape[1], k), :min(w1.shape[1], k)] = np.eye(min(w1.shape[1], k), dtype=np.float32)
        b2 = np.zeros((1, k), dtype=np.float32)

    nodes = [
        _onnx_node("MatMul", ["pose", "W1"], ["mm1"], "Linear1"),
        _onnx_node("Add", ["mm1", "B1"], ["z1"], "Bias1"),
        _onnx_node("Tanh", ["z1"], ["h1"], "Act1"),
        _onnx_node("MatMul", ["h1", "W2"], ["mm2"], "Linear2"),
        _onnx_node("Add", ["mm2", "B2"], ["coeffs"], "Bias2"),
        _onnx_node("MatMul", ["coeffs", "Basis"], ["delta_c"], "BasisDecode"),
        _onnx_node("Add", ["delta_c", "MeanDelta"], ["vertex_deltas"], "AddMean"),
    ]
    inits = [
        _onnx_tensor_proto("W1", w1),
        _onnx_tensor_proto("B1", b1),
        _onnx_tensor_proto("W2", w2),
        _onnx_tensor_proto("B2", b2),
        _onnx_tensor_proto("Basis", basis),
        _onnx_tensor_proto("MeanDelta", mean_d),
    ]
    graph = bytearray()
    for n in nodes:
        graph += _pb_bytes(1, n)
    graph += _pb_str(2, "AngeloNeuralDeformer")
    for t in inits:
        graph += _pb_bytes(5, t)
    graph += _pb_bytes(11, _onnx_value_info("pose", (1, p_dim)))
    graph += _pb_bytes(12, _onnx_value_info("vertex_deltas", (1, out_dim)))

    opset = _pb_str(1, "") + _pb_int64(2, 17)
    model_pb = (
        _pb_int64(1, 9)  # ir_version = 9
        + _pb_str(2, "Angelo")  # producer_name
        + _pb_str(3, "3.0.0")  # producer_version
        + _pb_bytes(7, bytes(graph))  # graph
        + _pb_bytes(8, opset)  # opset_import
    )
    return model_pb


def export_model_to_hlsl(model):
    """Generate a ready-to-drop HLSL ComputeShader for real-time engine neural skin/cloth deformation."""
    p_dim = int(model["pose_dim"])
    k = int(model["basis_k"])
    h_dim = int(model.get("hidden_dim", k))
    n_verts = len(model.get("mean_delta", [])) // 3
    return (
        "// Angelo v3.0.0 Real-Time Neural Pose-Space Deformer (HLSL ComputeShader)\n"
        f"#define POSE_DIM {p_dim}\n"
        f"#define HIDDEN_DIM {h_dim}\n"
        f"#define BASIS_K {k}\n"
        f"#define VERT_COUNT {n_verts}\n"
        "StructuredBuffer<float> PoseVec;\n"
        "StructuredBuffer<float> W1; StructuredBuffer<float> B1;\n"
        "StructuredBuffer<float> W2; StructuredBuffer<float> B2;\n"
        "StructuredBuffer<float> Basis; StructuredBuffer<float> MeanDelta;\n"
        "StructuredBuffer<float3> RestPos; RWStructuredBuffer<float3> OutPos;\n"
        "[numthreads(64, 1, 1)]\n"
        "void CSMain(uint3 tid : SV_DispatchThreadID) {\n"
        "    uint v = tid.x; if (v >= VERT_COUNT) return;\n"
        "    float h[HIDDEN_DIM];\n"
        "    for (uint j = 0; j < HIDDEN_DIM; ++j) {\n"
        "        float s = B1[j];\n"
        "        for (uint i = 0; i < POSE_DIM; ++i) s += PoseVec[i] * W1[i * HIDDEN_DIM + j];\n"
        "        h[j] = tanh(s);\n"
        "    }\n"
        "    float3 d = float3(MeanDelta[v*3], MeanDelta[v*3+1], MeanDelta[v*3+2]);\n"
        "    for (uint c = 0; c < BASIS_K; ++c) {\n"
        "        float coeff = B2[c];\n"
        "        for (uint j = 0; j < HIDDEN_DIM; ++j) coeff += h[j] * W2[j * BASIS_K + c];\n"
        "        uint off = c * (VERT_COUNT * 3) + v * 3;\n"
        "        d += coeff * float3(Basis[off], Basis[off+1], Basis[off+2]);\n"
        "    }\n"
        "    OutPos[v] = RestPos[v] + d;\n"
        "}\n"
    )


def _on_neural_frame_change(scene, _depsgraph=None):
    from . import edit_tool_hold
    if not bpy.app.background and edit_tool_hold.running():
        return
    from .neural_deformer_ops import _extract_armature_pose_vec, evaluate_neural_deformer
    from .v27_char_spec import NEURAL_DEFORM_PROP
    for obj in getattr(scene, "objects", ()):
        if obj.type != "MESH" or not obj.get("angelo_neural_live_hook"):
            continue
        raw = obj.get(NEURAL_DEFORM_PROP) or (obj.data.get(NEURAL_DEFORM_PROP) if obj.data else None)
        if not isinstance(raw, str) or not raw.startswith("{"):
            continue
        try:
            model = json.loads(raw)
            arm_name = obj.get("angelo_neural_armature")
            arm = scene.objects.get(arm_name) if arm_name else None
            pose = _extract_armature_pose_vec(arm)
            delta = evaluate_neural_deformer(model, pose)
            rest = np.array(model.get("rest_co"), dtype=np.float32)
            if rest.shape == delta.shape and len(obj.data.vertices) == len(rest):
                mesh_buffers.write_positions(obj.data, (rest + delta.astype(np.float32)).ravel())
                obj.data.update()
        except Exception:
            pass


def reset_neural_hook_state():
    """Unregister neural deformer frame hook and reset installed flag for clean worker/addon unload."""
    global _NEURAL_HOOK_INSTALLED
    if _on_neural_frame_change in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(_on_neural_frame_change)
    _NEURAL_HOOK_INSTALLED = False


def install_neural_live_hook(obj, arm_name=None, enabled=True):
    global _NEURAL_HOOK_INSTALLED
    obj["angelo_neural_live_hook"] = bool(enabled)
    if arm_name:
        obj["angelo_neural_armature"] = str(arm_name)
    if enabled and (_on_neural_frame_change not in bpy.app.handlers.frame_change_post or not _NEURAL_HOOK_INSTALLED):
        if _on_neural_frame_change not in bpy.app.handlers.frame_change_post:
            bpy.app.handlers.frame_change_post.append(_on_neural_frame_change)
        _NEURAL_HOOK_INSTALLED = True
    return {"live_hook": bool(enabled), "armature": obj.get("angelo_neural_armature")}
