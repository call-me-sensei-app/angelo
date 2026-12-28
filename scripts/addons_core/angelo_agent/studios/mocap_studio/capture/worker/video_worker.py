# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Commercial-safe video-to-full-body/hands/face capture probe & keypoints loader (macOS, Windows, Linux).

Licensing & isolation invariants:
- Never imports ``cv2``, ``mediapipe``, or ``ai_edge_litert`` in Blender's Python process.
- Real video capture runs in Angelo's isolated ``video_capture`` private runtime
  (``motion_runtime`` + ``motion_worker/video_capture_worker.py``) with pinned Apache-2.0 weights.
- Pre-extracted ``KEYPOINTS_JSON`` loads synchronously via pure NumPy.
- Never fabricates synthetic motion from video pixels when the pack/runtime is absent — returns
  an honest ``PACK_REQUIRED`` / ``DETECTOR_MISSING`` refusal.
- Remote ``angelo-server`` offload strictly requires a user-minted ``remote_upload`` grant.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from ...solve.lift import lift_mediapipe_holistic_sequence
from ..gate import CaptureGate, default_gate


def _safe_regular_file(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str)
    try:
        if not p.is_symlink() and p.is_file():
            return str(p)
    except OSError:
        return ""
    return ""


def _video_capture_asset_paths(environ=None, *, verify_hash=True) -> dict[str, str]:
    """Locate installed Apache-2.0 MediaPipe Tasks + GLR-Small + GNM Head paths without importing ML libs."""
    env = os.environ if environ is None else environ
    out = {
        "pose_model": "",
        "hand_model": "",
        "face_model": "",
        "glr_model": "",
        "glr_meta": "",
        "gnm_head": "",
    }
    env_map = {
        "pose_model": "ANGELO_VIDEO_POSE_MODEL",
        "hand_model": "ANGELO_VIDEO_HAND_MODEL",
        "face_model": "ANGELO_VIDEO_FACE_MODEL",
        "glr_model": "ANGELO_VIDEO_GLR_MODEL",
        "glr_meta": "ANGELO_VIDEO_GLR_META",
        "gnm_head": "ANGELO_VIDEO_GNM_HEAD",
    }
    for k, ev in env_map.items():
        val = _safe_regular_file(str(env.get(ev) or "").strip())
        if val:
            out[k] = val
    if not out["pose_model"]:
        explicit = _safe_regular_file(str(env.get("ANGELO_MEDIAPIPE_POSE_MODEL") or "").strip())
        if explicit:
            out["pose_model"] = explicit

    from ..... import motion_install, motion_models

    try:
        base = motion_install.root()
        if base is not None and "video_capture" in motion_models.PACKS:
            mdir = motion_install.models_dir(base)
            for mod, mf in motion_models.pack_files("video_capture"):
                p = motion_models.hf_cache_path(mdir, mod, mf)
                if p.is_symlink() or not p.is_file():
                    continue
                sp = str(p)
                if mf.path.endswith("pose_landmarker_heavy.task") and not out["pose_model"]:
                    out["pose_model"] = sp
                elif mf.path.endswith("hand_landmarker.task") and not out["hand_model"]:
                    out["hand_model"] = sp
                elif mf.path.endswith("face_landmarker.task") and not out["face_model"]:
                    out["face_model"] = sp
                elif mf.path.endswith("glr_head_small/model.tflite") and not out["glr_model"]:
                    out["glr_model"] = sp
                elif mf.path.endswith("glr_head_small/metadata.json") and not out["glr_meta"]:
                    out["glr_meta"] = sp
                elif mf.path.endswith("gnm_openxr_head.npz") and not out["gnm_head"]:
                    out["gnm_head"] = sp
    except OSError:
        pass

    if not out["pose_model"] and environ is None:
        for d in (
            Path.home() / ".angelo" / "models" / "mediapipe",
            Path.home() / "AppData" / "Local" / "Angelo" / "models" / "mediapipe",
            Path.home() / "Library" / "Application Support" / "Angelo" / "models" / "mediapipe",
        ):
            if not d.is_dir():
                continue
            for pat in ("pose_landmarker_heavy.task", "pose_landmarker_full.task", "pose_landmarker_lite.task", "pose_landmarker*.task"):
                hits = [h for h in sorted(d.glob(pat)) if not h.is_symlink() and h.is_file()]
                if hits:
                    out["pose_model"] = str(hits[0])
                    break
            if out["pose_model"]:
                break

    if not out["gnm_head"]:
        from ....gnm_head.model import resolve_gnm_pack_status
        try:
            hst = resolve_gnm_pack_status(verify_hash=verify_hash)
            if hst.get("installed") and hst.get("path"):
                out["gnm_head"] = str(hst["path"])
        except OSError:
            pass
    return out


def find_mediapipe_pose_task_model(environ=None) -> str:
    """Locate an Apache-2.0 MediaPipe Tasks ``pose_landmarker*.task`` asset for multi-person video tracking."""
    return _video_capture_asset_paths(environ=environ, verify_hash=False)["pose_model"]


def probe_video_backends(environ=None, *, fast=False) -> dict:
    """Inspect locally available commercial-safe video MoCap pack & isolated runtime across macOS/Windows/Linux."""
    from ..... import motion_install, motion_models, motion_runtime
    from ....gnm_head.body_model import resolve_gnm_body_pack_status

    pack_ok = False
    runtime_ok = False
    gnm_body_ok = False
    pack_size_bytes = int(motion_models.pack_size("video_capture")) if "video_capture" in motion_models.PACKS else 0
    try:
        base = motion_install.root()
        if base is not None:
            pack_ok = bool(motion_install.installed(base, "video_capture"))
            runtime_ok = bool(motion_runtime.installed(base, "video_capture"))
    except OSError:
        pass
    try:
        bst = resolve_gnm_body_pack_status(verify_hash=not fast)
        gnm_body_ok = bool(bst.get("installed") and bst.get("ready_for_openxr"))
    except OSError:
        pass

    assets = _video_capture_asset_paths(environ=environ, verify_hash=not fast)
    glr_ready = bool(assets["glr_model"] and assets["glr_meta"] and assets["gnm_head"])
    worker_ready = bool(pack_ok and runtime_ok)
    return {
        "video_capture_pack_installed": pack_ok,
        "video_capture_runtime_installed": runtime_ok,
        "video_capture_ready": worker_ready,
        "video_capture_pack_bytes": pack_size_bytes,
        "gnm_body_ready": gnm_body_ok,
        "glr_small_ready": glr_ready,
        "mediapipe_pose_task_model": assets["pose_model"],
        "mediapipe_holistic_ready": worker_ready,
        "mediapipe_multi_person_ready": worker_ready,
        "rtmw3d_onnx_ready": False,
        "keypoints_json_ready": True,
        "browser_companion_ready": True,
        "license": "Apache-2.0",
    }


def load_keypoints_json_sequence(filepath: str | Path, *, max_actors: int | None = None) -> dict:
    """Load pre-extracted MediaPipe Holistic / multi-actor 3D keypoints JSON for lifting."""
    from .....v300_path_guard import require_read_path

    p = Path(require_read_path(filepath, forbid_symlinks=True))
    if not p.is_file():
        raise FileNotFoundError(f"Keypoints JSON not found: {p}")
    if p.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Keypoints JSON exceeds 64 MB safety cap")
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("Keypoints JSON root must be an object")
    fps = float(doc.get("fps") or 30.0)
    if isinstance(doc.get("actors"), list) and doc["actors"]:
        actors = doc["actors"][:max(1, int(max_actors))] if max_actors is not None else doc["actors"]
    elif "pose_world_33" in doc:
        actors = [doc]
    else:
        raise ValueError("Keypoints JSON must contain 'pose_world_33' or non-empty 'actors' list")

    lifted_actors = []
    for idx, actor in enumerate(actors):
        pose_arr = np.asarray(actor["pose_world_33"], dtype=np.float64)
        lh = np.asarray(actor["left_hand_21"], dtype=np.float64) if actor.get("left_hand_21") is not None else None
        rh = np.asarray(actor["right_hand_21"], dtype=np.float64) if actor.get("right_hand_21") is not None else None
        already_bl = bool(actor.get("blender_space", False))
        role_quats, root_pos, joint_pos = lift_mediapipe_holistic_sequence(
            pose_arr,
            left_hand_21=lh,
            right_hand_21=rh,
            floor_z=float(doc.get("floor_z", 0.0)),
            already_blender_space=already_bl,
        )
        p_img_raw = actor.get("pose_image_33")
        if p_img_raw is None:
            p_img_raw = actor.get("pose_img_33")
        face_raw = actor.get("face") or actor.get("face_openxr68") or actor.get("face_frames") or actor.get("face_weights") or []
        lifted_actors.append({
            "actor_id": str(actor.get("id", f"actor_{idx}")),
            "frames": int(len(root_pos)),
            "role_quats": role_quats,
            "root_pos": root_pos,
            "joint_pos": joint_pos,
            "pose_world_33": pose_arr,
            "pose_image_33": np.asarray(p_img_raw, dtype=np.float64) if p_img_raw is not None else None,
            "left_hand_21": lh,
            "right_hand_21": rh,
            "already_blender_space": already_bl,
            "face_frames": face_raw,
            "gaze_frames": actor.get("gaze"),
        })
    return {
        "backend": "keypoints_json",
        "fps": fps,
        "actors": lifted_actors,
        "audio_path": doc.get("audio_path"),
    }


def extract_video_motion(
    filepath: str | Path,
    *,
    backend: str = "AUTO",
    include_hands: bool = True,
    include_face: bool = True,
    max_actors: int = 2,
    gate: CaptureGate | None = None,
) -> dict:
    """Synchronous keypoints-JSON lifter and honest refusal guard for non-JSON video files.

    Real video files (``.mp4``, ``.mov``, etc.) run asynchronously in Angelo's isolated
    ``video_capture`` worker via ``VideoMocapRunner`` (never importing ``cv2`` or ``mediapipe``
    into Blender's main Python process).
    """
    p = Path(filepath)
    if not p.is_file():
        raise FileNotFoundError(f"Video or keypoints file not found: {p}")

    be = str(backend or "AUTO").upper()
    if p.suffix.lower() == ".json" or be == "KEYPOINTS_JSON":
        return load_keypoints_json_sequence(p, max_actors=max_actors)

    if be == "ANGELO_SERVER":
        active_gate = default_gate() if gate is None else gate
        active_gate.require("remote_upload")
        raise RuntimeError(
            "Remote angelo-server video offload is authorized, but no server endpoint is configured in preferences."
        )

    if be == "RTMW3D_ONNX":
        raise RuntimeError(
            "DETECTOR_MISSING: RTMW3D ONNX weights are optional (check dataset licensing for commercial projects) and not downloaded yet. "
            "Install the Apache-2.0 Video Capture pack or capture via the Local Browser Companion."
        )

    caps = probe_video_backends()
    if not caps["video_capture_ready"]:
        raise RuntimeError(
            "PACK_REQUIRED: DETECTOR_MISSING: Video Capture pack (109.3 MB, Apache-2.0) and private runtime are not installed. "
            "Download it from Animator Pack -> MoCap -> Video, use the built-in Local Browser Companion (127.0.0.1), or supply a keypoints JSON."
        )
    raise RuntimeError(
        "ASYNC_REQUIRED: Real video files execute asynchronously through VideoMocapRunner in the isolated video_capture worker."
    )
