# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's isolated Video MoCap & GLR-Small Face worker (macOS, Windows, Linux).

Runs inside Angelo's private ``video_capture`` Python 3.12 runtime (``opencv-python-headless``,
``mediapipe``, ``ai-edge-litert``, ``numpy`` — zero JAX, SciPy, TensorFlow, or network access).
Started by ``motion_engine`` as ``python -I -s video_capture_worker.py`` with offline env vars
and pinned model asset paths.

Protocol: one JSON object per line on stdout (redirected away from library noise via ``_own_stdout``).
Ops: ``ping``, ``load``, ``video_capture``, ``photo_pose``, ``photo_face``, ``video_face``, ``quit``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np

_ASSET_SHA_CACHE: dict[tuple[str, int, int], str] = {}


def _verify_asset_file(path_str: str, expected_sha256: str = "") -> str:
    """Refuse symlinks and verify pinned SHA-256 digest before loading any model weight/metadata file."""
    if not path_str:
        return ""
    p = Path(path_str)
    if p.is_symlink() or not p.is_file():
        return ""
    exp = str(expected_sha256 or "").strip().lower()
    if exp:
        st = p.stat()
        key = (str(p.resolve()), int(st.st_size), int(st.st_mtime_ns))
        digest = _ASSET_SHA_CACHE.get(key)
        if digest is None:
            h = hashlib.sha256()
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            digest = h.hexdigest()
            _ASSET_SHA_CACHE[key] = digest
        if digest != exp:
            raise RuntimeError(f"SHA-256 integrity mismatch on model asset {p.name}")
    return str(p)

# Under ``python -I -s`` add Angelo's addons_core root so pure-NumPy solvers import cleanly.
_ADDONS_ROOT = os.environ.get("ANGELO_ADDONS_ROOT", "").strip()
if _ADDONS_ROOT and _ADDONS_ROOT not in sys.path:
    sys.path.insert(0, _ADDONS_ROOT)

_protocol = None


def _own_stdout():
    """Keep protocol JSON lines strictly isolated on original stdout; library prints go to stderr."""
    global _protocol
    _protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr


def _send(message: dict):
    out = _protocol if _protocol is not None else sys.stdout
    out.write(json.dumps(message) + "\n")
    out.flush()


def _crop_square_constant(rgb: np.ndarray, roi: dict) -> np.ndarray:
    """Extract constant-padded square ROI resized to ``roi_size x roi_size`` (exact GLR preprocessing)."""
    import cv2

    h, w = rgb.shape[:2]
    x0 = int(math.floor(float(roi["x0"])))
    y0 = int(math.floor(float(roi["y0"])))
    side = max(16, int(math.ceil(float(roi["side"]))))
    roi_sz = int(roi["roi_size"])

    x1 = x0 + side
    y1 = y0 + side
    pad_l = max(0, -x0)
    pad_t = max(0, -y0)
    pad_r = max(0, x1 - w)
    pad_b = max(0, y1 - h)
    sx0, sy0 = max(0, x0), max(0, y0)
    sx1, sy1 = min(w, x1), min(h, y1)

    crop = np.zeros((side, side, 3), dtype=np.uint8)
    if sx1 > sx0 and sy1 > sy0:
        crop[pad_t : pad_t + (sy1 - sy0), pad_l : pad_l + (sx1 - sx0)] = rgb[sy0:sy1, sx0:sx1]
    return cv2.resize(crop, (roi_sz, roi_sz), interpolation=cv2.INTER_LINEAR)


def _background_motion_estimate(prev_gray: np.ndarray | None, cur_gray: np.ndarray) -> float:
    """Estimate background pixel shift (in full-frame pixels) from downscaled border strips."""
    import cv2

    if prev_gray is None or prev_gray.shape != cur_gray.shape:
        return 0.0
    h, w = cur_gray.shape[:2]
    scale = 1.0
    if max(h, w) > 640:
        scale = 640.0 / float(max(h, w))
        sw, sh = max(32, int(round(w * scale))), max(32, int(round(h * scale)))
        p_g = cv2.resize(prev_gray, (sw, sh), interpolation=cv2.INTER_AREA)
        c_g = cv2.resize(cur_gray, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        p_g, c_g = prev_gray, cur_gray
    sh, sw = c_g.shape[:2]
    bw = max(8, sw // 10)
    bh = max(8, sh // 10)
    # Phase correlation on top + left + right strips (usually background, outside central subject)
    shifts = []
    for strip_a, strip_b in (
        (p_g[:bh, :], c_g[:bh, :]),
        (p_g[:, :bw], c_g[:, :bw]),
        (p_g[:, -bw:], c_g[:, -bw:]),
    ):
        if strip_a.size < 64:
            continue
        (dx, dy), resp = cv2.phaseCorrelate(strip_a.astype(np.float32), strip_b.astype(np.float32))
        if resp > 0.15 and math.isfinite(dx) and math.isfinite(dy):
            shifts.append(math.hypot(dx, dy) / scale)
    return float(np.median(shifts)) if shifts else 0.0


class _GLRRunner:
    """Wraps Google GLR-Small LiteRT interpreter + pure-NumPy ``GLRHeadRig``."""

    def __init__(self, model_path: str, meta_path: str, gnm_head_path: str):
        from ai_edge_litert.interpreter import Interpreter
        from angelo_agent.studios.mocap_studio.solve.face_glr import GLRHeadRig

        self.rig = GLRHeadRig.from_files(gnm_head_path, meta_path)
        self.interp = Interpreter(model_path=model_path)
        self.interp.allocate_tensors()
        self.sig = self.interp.get_signature_runner("serving_default")
        self._in_details = self.interp.get_input_details()
        self._in_dtype = self._in_details[0]["dtype"] if self._in_details else np.float32

    def infer_roi(self, rgb_448: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Run GLR-Small on a 448x448 RGB image -> ``(landmarks_pixel [729, 2], variances [729])``."""
        if self._in_dtype == np.uint8:
            inp = rgb_448[None, ...].astype(np.uint8)
        else:
            inp = (rgb_448[None, ...].astype(np.float32)) / 255.0
        out = self.sig(image=inp)
        coords = np.asarray(out["landmarks_pixel"], dtype=np.float64).reshape(-1, 2)
        raw_var = np.asarray(out["landmarks_variances"], dtype=np.float64).reshape(-1)
        # Support either scalar variance per landmark (729,) or 2D variance (729, 2)
        if len(raw_var) == 2 * len(coords):
            raw_var = raw_var.reshape(len(coords), 2).mean(axis=-1)
        return coords, np.maximum(0.25, raw_var)

    def detect_two_pass(self, rgb: np.ndarray, init_pts_xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Two-pass 448x448 square ROI refinement returning full-image ``(uv [729, 2], sigma [729])``."""
        from angelo_agent.studios.mocap_studio.solve.face_glr import compute_square_face_roi, roi_to_full_image

        h, w = rgb.shape[:2]
        roi1 = compute_square_face_roi(init_pts_xy, w, h, expansion_factor=self.rig.expansion_factor, roi_size=self.rig.roi_size)
        crop1 = _crop_square_constant(rgb, roi1)
        c1, v1 = self.infer_roi(crop1)
        uv1, sig1 = roi_to_full_image(c1, v1, roi1)

        roi2 = compute_square_face_roi(uv1, w, h, expansion_factor=self.rig.expansion_factor, roi_size=self.rig.roi_size)
        crop2 = _crop_square_constant(rgb, roi2)
        c2, v2 = self.infer_roi(crop2)
        return roi_to_full_image(c2, v2, roi2)


class VideoCaptureWorker:
    def __init__(self):
        self.glr: _GLRRunner | None = None
        self.pose_model = os.environ.get("ANGELO_VIDEO_POSE_MODEL", "").strip()
        self.hand_model = os.environ.get("ANGELO_VIDEO_HAND_MODEL", "").strip()
        self.face_model = os.environ.get("ANGELO_VIDEO_FACE_MODEL", "").strip()
        self.glr_model = os.environ.get("ANGELO_VIDEO_GLR_MODEL", "").strip()
        self.glr_meta = os.environ.get("ANGELO_VIDEO_GLR_META", "").strip()
        self.gnm_head = os.environ.get("ANGELO_VIDEO_GNM_HEAD", "").strip()
        self.pose_sha = os.environ.get("ANGELO_VIDEO_POSE_SHA256", "").strip()
        self.hand_sha = os.environ.get("ANGELO_VIDEO_HAND_SHA256", "").strip()
        self.face_sha = os.environ.get("ANGELO_VIDEO_FACE_SHA256", "").strip()
        self.glr_model_sha = os.environ.get("ANGELO_VIDEO_GLR_MODEL_SHA256", "").strip()
        self.glr_meta_sha = os.environ.get("ANGELO_VIDEO_GLR_META_SHA256", "").strip()
        self.gnm_head_sha = os.environ.get("ANGELO_VIDEO_GNM_HEAD_SHA256", "").strip()

    def _ensure_glr(self) -> _GLRRunner | None:
        if self.glr is not None:
            return self.glr
        if self.glr_model and self.glr_meta and self.gnm_head:
            gm = _verify_asset_file(self.glr_model, self.glr_model_sha)
            gt = _verify_asset_file(self.glr_meta, self.glr_meta_sha)
            gh = _verify_asset_file(self.gnm_head, self.gnm_head_sha)
            if gm and gt and gh:
                self.glr = _GLRRunner(gm, gt, gh)
        return self.glr

    def ping(self, _req: dict) -> dict:
        return {"ok": True, "op": "ping", "glr_available": bool(self.glr_model and self.glr_meta and self.gnm_head)}

    def load(self, _req: dict) -> dict:
        t0 = time.perf_counter()
        glr = self._ensure_glr()
        return {
            "ok": True,
            "op": "load",
            "seconds": round(time.perf_counter() - t0, 3),
            "glr_ready": glr is not None,
            "pose_ready": bool(self.pose_model and Path(self.pose_model).is_file()),
            "hand_ready": bool(self.hand_model and Path(self.hand_model).is_file()),
            "face_ready": bool(self.face_model and Path(self.face_model).is_file()),
        }

    def _detect_hand_on_wrist(self, hand_det, rgb: np.ndarray, pose_img_33: np.ndarray, side: str) -> np.ndarray | None:
        """Crop wrist-anchored hand ROI, run IMAGE HandLandmarker, ignore handedness label, verify wrist distance."""
        import mediapipe as mp

        h, w = rgb.shape[:2]
        w_id, e_id = (15, 13) if side == "L" else (16, 14)
        sh_mid = 0.5 * (pose_img_33[11, :2] + pose_img_33[12, :2])
        hp_mid = 0.5 * (pose_img_33[23, :2] + pose_img_33[24, :2])
        torso_px = float(np.linalg.norm((sh_mid - hp_mid) * np.array((w, h))))
        w_px = pose_img_33[w_id, :2] * np.array((w, h))
        e_px = pose_img_33[e_id, :2] * np.array((w, h))
        if not (np.all(np.isfinite(w_px)) and np.all(np.isfinite(e_px))):
            return None
        arm_vec = w_px - e_px
        arm_len = float(np.linalg.norm(arm_vec))
        crop_side = max(2.2 * arm_len, 0.25 * torso_px, 64.0)
        ctr = w_px + 0.35 * arm_vec
        roi = {
            "x0": float(ctr[0] - 0.5 * crop_side),
            "y0": float(ctr[1] - 0.5 * crop_side),
            "side": float(crop_side),
            "roi_size": 256,
            "scale": 256.0 / crop_side,
        }
        crop = _crop_square_constant(rgb, roi)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=crop)
        res = hand_det.detect(mp_img)
        if not res.hand_landmarks or not res.hand_world_landmarks:
            return None
        # Pick the detected hand whose wrist is closest to the pose wrist (handles 2 hands crossing inside ROI);
        # IGNORE MediaPipe's handedness label!
        best_i = -1
        best_dist = 0.25 * crop_side
        n_h = min(len(res.hand_landmarks), len(res.hand_world_landmarks))
        for hi in range(n_h):
            lms_2d = res.hand_landmarks[hi]
            if not lms_2d:
                continue
            det_w_px = np.array((lms_2d[0].x * crop_side + roi["x0"], lms_2d[0].y * crop_side + roi["y0"]), dtype=np.float64)
            dist = float(np.linalg.norm(det_w_px - w_px))
            if dist <= best_dist:
                best_dist = dist
                best_i = hi
        if best_i < 0:
            return None
        wlms = res.hand_world_landmarks[best_i]
        if len(wlms) < 21:
            return None
        return np.array([(lm.x, lm.y, lm.z) for lm in wlms[:21]], dtype=np.float64)

    def _detect_face_mediapipe(self, face_det, rgb: np.ndarray, pose_img_33: np.ndarray) -> tuple[np.ndarray, float] | None:
        """Fallback MediaPipe FaceLandmarker (51 ARKit channels -> OpenXR-68; tongue strictly unavailable!)."""
        import mediapipe as mp
        from angelo_agent.studios.gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS, arkit52_to_openxr68
        from angelo_agent.studios.mocap_studio.solve.face_glr import compute_square_face_roi

        h, w = rgb.shape[:2]
        head_pts = pose_img_33[:11, :2] * np.array((w, h))
        roi = compute_square_face_roi(head_pts, w, h, expansion_factor=0.35, roi_size=320)
        crop = _crop_square_constant(rgb, roi)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=crop)
        res = face_det.detect(mp_img)
        if not res.face_blendshapes:
            return None
        ark = {cat.category_name: float(cat.score) for cat in res.face_blendshapes[0]}
        oxr_d = arkit52_to_openxr68(ark)
        vec = np.array([float(oxr_d.get(nm, 0.0)) for nm in OPENXR_68_EXPRESSIONS], dtype=np.float32)
        return vec, 0.85

    def video_capture(self, request: dict) -> dict:
        import cv2
        import mediapipe as mp
        from angelo_agent.studios.mocap_studio.solve.mono_pose import (
            build_rigid_motion_clip,
            compute_limb_ratios,
            compute_torso_histogram,
            pose_bbox_from_image_landmarks,
            track_actors_image_space,
        )

        req_id = request.get("id")
        filepath = str(request.get("filepath") or "")
        out_stem = str(request.get("out") or "")
        max_actors = max(1, min(6, int(request.get("max_actors", 2))))
        include_hands = bool(request.get("include_hands", True))
        include_face = bool(request.get("include_face", True))
        actor_height_m = request.get("actor_height_m")
        root_motion = str(request.get("root_motion") or "KEEP").upper()
        max_frames = max(2, min(3600, int(request.get("max_frames") or 3600)))

        pose_path = _verify_asset_file(self.pose_model, self.pose_sha)
        if not pose_path:
            return {"ok": False, "op": "video_capture", "error": "pack_missing", "detail": "pose_landmarker_heavy.task missing"}

        cap = None
        hand_det = None
        face_det = None
        glr = None
        frames_dets: list[list[dict]] = []
        bg_shifts: list[float] = []
        prev_gray = None
        fps = 30.0
        width = 1280
        height = 720
        t0 = time.perf_counter()

        try:
            cap = cv2.VideoCapture(filepath)
            if not cap.isOpened():
                return {"ok": False, "op": "video_capture", "error": "bad_video", "detail": f"Unable to open video: {filepath}"}

            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            if not (1.0 <= fps <= 240.0):
                fps = 30.0
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
            total_est = min(max_frames, max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)))

            BaseOptions = mp.tasks.BaseOptions
            Vision = mp.tasks.vision
            pose_opts = Vision.PoseLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=pose_path),
                running_mode=Vision.RunningMode.VIDEO,
                num_poses=max_actors,
            )
            hand_path = _verify_asset_file(self.hand_model, self.hand_sha) if include_hands else ""
            if include_hands and hand_path:
                hand_det = Vision.HandLandmarker.create_from_options(
                    Vision.HandLandmarkerOptions(
                        base_options=BaseOptions(model_asset_path=hand_path),
                        running_mode=Vision.RunningMode.IMAGE,
                        num_hands=2,
                    )
                )
            glr = self._ensure_glr() if include_face else None
            face_path = _verify_asset_file(self.face_model, self.face_sha) if (include_face and glr is None) else ""
            if include_face and glr is None and face_path:
                face_det = Vision.FaceLandmarker.create_from_options(
                    Vision.FaceLandmarkerOptions(
                        base_options=BaseOptions(model_asset_path=face_path),
                        running_mode=Vision.RunningMode.IMAGE,
                        output_face_blendshapes=True,
                        num_faces=1,
                    )
                )

            raw_source_frames = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
            truncated = False
            prev_ts_ms = -1
            with Vision.PoseLandmarker.create_from_options(pose_opts) as pose_det:
                fi = 0
                while fi < max_frames:
                    ok, bgr = cap.read()
                    if not ok:
                        break
                    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                    if fi == 0:
                        # Trust actual decoded frame dimensions (fixes rotated portrait phone videos!)
                        height, width = int(rgb.shape[0]), int(rgb.shape[1])
                    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                    bg_shifts.append(_background_motion_estimate(prev_gray, gray))
                    prev_gray = gray

                    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                    ts_ms = max(prev_ts_ms + 1, int(round((fi * 1000.0) / fps)))
                    prev_ts_ms = ts_ms
                    res = pose_det.detect_for_video(mp_img, ts_ms)

                    f_dets = []
                    n_found = min(len(res.pose_landmarks or ()), len(res.pose_world_landmarks or ()))
                    for pi in range(n_found):
                        ilms = res.pose_landmarks[pi]
                        wlms = res.pose_world_landmarks[pi]
                        if len(ilms) < 33 or len(wlms) < 33:
                            continue
                        p_img = np.array([(lm.x, lm.y, lm.z) for lm in ilms[:33]], dtype=np.float64)
                        p_wld = np.array([(lm.x, lm.y, lm.z) for lm in wlms[:33]], dtype=np.float64)
                        vis = np.array([float(getattr(lm, "visibility", 1.0)) for lm in ilms[:33]], dtype=np.float64)
                        det: dict = {
                            "pose_img_33": p_img,
                            "pose_world_33": p_wld,
                            "vis_33": vis,
                            "bbox": pose_bbox_from_image_landmarks(p_img, vis),
                            "torso_hist": compute_torso_histogram(rgb, p_img),
                            "limb_ratios": compute_limb_ratios(p_img, vis),
                        }
                        if hand_det is not None:
                            det["left_hand_21"] = self._detect_hand_on_wrist(hand_det, rgb, p_img, "L")
                            det["right_hand_21"] = self._detect_hand_on_wrist(hand_det, rgb, p_img, "R")
                        if glr is not None:
                            head_xy = p_img[:11, :2] * np.array((width, height))
                            if float(np.mean(vis[:5])) >= 0.3 and np.all(np.isfinite(head_xy[:5])):
                                uv_lm, sig_lm = glr.detect_two_pass(rgb, head_xy)
                                det["glr_uv"] = uv_lm
                                det["glr_sig"] = sig_lm
                        elif face_det is not None:
                            if float(np.mean(vis[:5])) >= 0.3:
                                mp_f = self._detect_face_mediapipe(face_det, rgb, p_img)
                                if mp_f is not None:
                                    det["mp_oxr68"], det["mp_conf"] = mp_f
                        f_dets.append(det)
                    frames_dets.append(f_dets)
                    fi += 1
                    if fi % 5 == 0 or fi == total_est:
                        _send({"op": "progress", "id": req_id, "done": fi, "total": max(total_est, fi)})
                # Probe one more frame to truthfully detect truncation even when container metadata lacks frame count
                if fi >= max_frames:
                    more_ok, _ = cap.read()
                    if more_ok or raw_source_frames > max_frames:
                        truncated = True
        finally:
            if cap is not None:
                cap.release()
            if hand_det is not None:
                hand_det.close()
            if face_det is not None:
                face_det.close()

        n_frames = len(frames_dets)
        if n_frames < 2:
            return {"ok": False, "op": "video_capture", "error": "too_short", "detail": "Video has fewer than 2 readable frames"}

        tracks = track_actors_image_space(frames_dets, fps=fps, max_actors=max_actors)
        if not tracks:
            return {"ok": False, "op": "video_capture", "error": "no_person", "detail": "No human subject detected in video"}

        bg_med = float(np.median(bg_shifts)) if bg_shifts else 0.0
        out_dir = os.path.dirname(out_stem)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        actors_meta = []

        for tid, samples in tracks.items():
            pw = np.full((n_frames, 33, 3), np.nan, dtype=np.float64)
            pi_arr = np.full((n_frames, 33, 3), np.nan, dtype=np.float64)
            vis_arr = np.zeros((n_frames, 33), dtype=np.float64)
            p_val = np.zeros((n_frames, 33), dtype=bool)
            lh = np.full((n_frames, 21, 3), np.nan, dtype=np.float64)
            lh_v = np.zeros(n_frames, dtype=bool)
            rh = np.full((n_frames, 21, 3), np.nan, dtype=np.float64)
            rh_v = np.zeros(n_frames, dtype=bool)

            glr_uv = np.full((n_frames, 729, 2), np.nan, dtype=np.float64) if glr is not None else None
            glr_sig = np.full((n_frames, 729), 999.0, dtype=np.float64) if glr is not None else None
            mp_oxr = np.zeros((n_frames, 68), dtype=np.float32)
            mp_conf = np.zeros(n_frames, dtype=np.float32)

            for fi, det in samples:
                pw[fi] = det["pose_world_33"]
                pi_arr[fi] = det["pose_img_33"]
                vis_arr[fi] = det["vis_33"]
                p_val[fi] = det["vis_33"] >= 0.25
                if det.get("left_hand_21") is not None:
                    lh[fi] = det["left_hand_21"]
                    lh_v[fi] = True
                if det.get("right_hand_21") is not None:
                    rh[fi] = det["right_hand_21"]
                    rh_v[fi] = True
                if glr_uv is not None and det.get("glr_uv") is not None:
                    glr_uv[fi] = det["glr_uv"]
                    glr_sig[fi] = det["glr_sig"]
                elif det.get("mp_oxr68") is not None:
                    mp_oxr[fi] = det["mp_oxr68"]
                    mp_conf[fi] = det["mp_conf"]

            face_w68 = mp_oxr
            face_c = mp_conf
            gaze_arr = None
            head_rot_bl = None
            head_rot_v = None
            tongue_status = "unavailable"
            tongue_pct = 0.0

            face_smooth_mode = str(request.get("face_smoothing") or "ADAPTIVE").upper()
            face_smooth_strength = float(request.get("face_smoothing_strength", 1.0))
            face_smooth_meta: dict[str, Any] = {
                "preset": "NONE",
                "strength": 0.0,
                "applied": False,
                "jitter_before": 0.0,
                "jitter_after": 0.0,
                "jitter_reduction_pct": 0.0,
                "blink_peaks_total": 0,
                "blink_peaks_preserved": 0,
            }
            if glr is not None and glr_uv is not None and np.any(np.isfinite(glr_uv[:, 0, 0])):
                fres = glr.rig.solve_sequence(
                    glr_uv, glr_sig, img_w=width, img_h=height, calibrate=True,
                    fps=fps, smoothing=face_smooth_mode, smoothing_strength=face_smooth_strength,
                )
                face_w68 = fres["oxr68"]
                face_c = fres["face_conf"]
                gaze_arr = fres["gaze"]
                head_rot_bl = fres["head_rot_bl"]
                head_rot_v = fres["head_rot_valid"]
                tongue_status = fres["tongue_status"]
                tongue_pct = fres["tongue_observed_pct"]
                face_smooth_meta = {
                    "preset": str(fres.get("smoothing", face_smooth_mode)),
                    "strength": face_smooth_strength if str(fres.get("smoothing", "NONE")) != "NONE" else 0.0,
                    "applied": bool(str(fres.get("smoothing", "NONE")) != "NONE"),
                    "jitter_before": float(fres.get("face_jitter_before", 0.0)),
                    "jitter_after": float(fres.get("face_jitter_after", 0.0)),
                    "jitter_reduction_pct": float(fres.get("face_jitter_reduction_pct", 0.0)),
                    "blink_peaks_total": int(fres.get("face_blink_peaks_total", 0)),
                    "blink_peaks_preserved": int(fres.get("face_blink_peaks_preserved", 0)),
                }
            elif face_smooth_mode != "NONE" and face_smooth_strength > 1e-6 and len(face_w68) >= 3 and np.any(face_c > 0.0):
                from angelo_agent.studios.mocap_studio.solve.face_smooth import stabilize_openxr68
                face_w68, fstats = stabilize_openxr68(
                    face_w68, fps=fps, preset=face_smooth_mode, strength=face_smooth_strength, confidence=face_c,
                )
                face_smooth_meta = {
                    "preset": str(fstats.get("preset", face_smooth_mode)),
                    "strength": face_smooth_strength,
                    "applied": True,
                    "jitter_before": float(fstats.get("jitter_before", 0.0)),
                    "jitter_after": float(fstats.get("jitter_after", 0.0)),
                    "jitter_reduction_pct": float(fstats.get("jitter_reduction_pct", 0.0)),
                    "blink_peaks_total": int(fstats.get("blink_peaks_total", 0)),
                    "blink_peaks_preserved": int(fstats.get("blink_peaks_preserved", 0)),
                }

            header, arrays, meta = build_rigid_motion_clip(
                pw,
                pose_img_33=pi_arr,
                pose_valid=p_val,
                vis_33=vis_arr,
                left_hand_21=lh if np.any(lh_v) else None,
                left_hand_valid=lh_v,
                right_hand_21=rh if np.any(rh_v) else None,
                right_hand_valid=rh_v,
                head_rot_mats=head_rot_bl,
                head_rot_valid=head_rot_v,
                face_w_68=face_w68,
                face_conf=face_c,
                gaze_yaw_pitch=gaze_arr,
                tongue_status=tongue_status,
                tongue_observed_pct=tongue_pct,
                width=width,
                height=height,
                fps=fps,
                actor_height_m=actor_height_m,
                root_motion=root_motion,
                background_motion_px=bg_med,
            )
            actor_stem = f"{out_stem}_actor_{tid}"
            np.savez_compressed(actor_stem + ".npz", **arrays)
            Path(actor_stem + ".json").write_text(json.dumps(header), encoding="utf-8")
            actors_meta.append({
                "actor_id": f"actor_{tid}",
                "clip": actor_stem,
                "face_smoothing_applied": face_smooth_meta,
                **meta,
            })

        return {
            "ok": True,
            "op": "video_capture",
            "id": req_id,
            "fps": round(fps, 4),
            "width": width,
            "height": height,
            "frames": n_frames,
            "source_frames": max(raw_source_frames, n_frames),
            "truncated": bool(truncated),
            "warnings": (["VIDEO_TRUNCATED_TO_MAX_FRAMES"] if truncated else []),
            "background_motion_px": round(bg_med, 2),
            "face_backend": "glr_small" if glr is not None else ("mediapipe_face" if face_det is not None else "none"),
            "actors": actors_meta,
            "seconds": round(time.perf_counter() - t0, 3),
        }

    def _detect_photo_glr(self, glr: _GLRRunner, fp: str, pdet: Any = None, orig_index: int = 0) -> dict:
        import cv2

        p_img = Path(fp) if fp else None
        if p_img is None or p_img.is_symlink() or not p_img.is_file():
            return {"ok": False, "orig_index": int(orig_index), "error": "bad_image", "detail": f"Photo file not found: {fp}"}
        if p_img.stat().st_size > 64 * 1024 * 1024:
            return {"ok": False, "orig_index": int(orig_index), "error": "bad_image", "detail": "Photo exceeds 64 MB safety cap"}
        buf = np.fromfile(fp, dtype=np.uint8)
        bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size > 0 else None
        if bgr is None:
            return {"ok": False, "orig_index": int(orig_index), "error": "bad_image", "detail": f"Could not read photo: {fp}"}
        h0, w0 = bgr.shape[:2]
        if w0 < 16 or h0 < 16:
            return {"ok": False, "orig_index": int(orig_index), "error": "bad_image", "detail": f"Photo too small ({w0}x{h0}): {fp}"}
        # Downsample huge inputs (> 4096px max edge or > 16M px) to bound memory safely
        if w0 * h0 > 4096 * 4096 or max(w0, h0) > 4096:
            scale = min(2048.0 / max(w0, h0), math.sqrt((4096.0 * 4096.0) / float(w0 * h0)))
            nw, nh = max(64, int(round(w0 * scale))), max(64, int(round(h0 * scale)))
            bgr = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        init_box = np.array([[0.15 * w, 0.1 * h], [0.85 * w, 0.9 * h]], dtype=np.float64)
        if pdet is not None:
            try:
                import mediapipe as mp
                pres = pdet.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                if pres.pose_landmarks and len(pres.pose_landmarks[0]) >= 11:
                    head_xy = np.array([(lm.x * w, lm.y * h) for lm in pres.pose_landmarks[0][:11]], dtype=np.float64)
                    if np.all(np.isfinite(head_xy[:5])):
                        init_box = head_xy
            except Exception:
                pass
        uv, sig = glr.detect_two_pass(rgb, init_box)
        return {"ok": True, "orig_index": int(orig_index), "filepath": fp, "obs_uv": uv, "obs_sigma": sig, "img_w": int(w), "img_h": int(h)}

    def photo_pose(self, request: dict) -> dict:
        """Lift a single still image (.png/.jpg/.webp) into rigid-FK 3D body + 42-joint hand pose clip(s)."""
        import cv2
        import mediapipe as mp
        from angelo_agent.studios.mocap_studio.solve.mono_pose import build_rigid_motion_clip

        filepath = str(request.get("filepath") or "")
        out_stem = str(request.get("out") or "")
        max_actors = max(1, min(6, int(request.get("max_actors", 2))))
        include_hands = bool(request.get("include_hands", True))
        actor_height_m = request.get("actor_height_m")

        pose_path = _verify_asset_file(self.pose_model, self.pose_sha)
        if not pose_path:
            return {"ok": False, "op": "photo_pose", "error": "pack_missing", "detail": "pose_landmarker_heavy.task missing"}
        p_img_path = Path(filepath) if filepath else None
        if p_img_path is None or p_img_path.is_symlink() or not p_img_path.is_file():
            return {"ok": False, "op": "photo_pose", "error": "bad_image", "detail": f"Image file not found: {filepath}"}
        bgr = cv2.imread(str(p_img_path), cv2.IMREAD_COLOR)
        if bgr is None or bgr.size == 0:
            return {"ok": False, "op": "photo_pose", "error": "bad_image", "detail": f"Unable to decode image: {filepath}"}
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        height, width = int(rgb.shape[0]), int(rgb.shape[1])

        BaseOptions = mp.tasks.BaseOptions
        Vision = mp.tasks.vision
        hand_det = None
        try:
            pose_opts = Vision.PoseLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=pose_path),
                running_mode=Vision.RunningMode.IMAGE,
                num_poses=max_actors,
            )
            hand_path = _verify_asset_file(self.hand_model, self.hand_sha) if include_hands else ""
            if include_hands and hand_path:
                hand_det = Vision.HandLandmarker.create_from_options(
                    Vision.HandLandmarkerOptions(
                        base_options=BaseOptions(model_asset_path=hand_path),
                        running_mode=Vision.RunningMode.IMAGE,
                        num_hands=2,
                    )
                )
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            with Vision.PoseLandmarker.create_from_options(pose_opts) as pose_det:
                res = pose_det.detect(mp_img)
            n_found = min(len(res.pose_landmarks or ()), len(res.pose_world_landmarks or ()))
            if n_found == 0:
                return {"ok": False, "op": "photo_pose", "error": "no_person", "detail": "No human subject detected in photo"}

            out_dir = os.path.dirname(out_stem)
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
            actors_meta = []
            for pi in range(min(n_found, max_actors)):
                ilms = res.pose_landmarks[pi]
                wlms = res.pose_world_landmarks[pi]
                if len(ilms) < 33 or len(wlms) < 33:
                    continue
                p_img = np.array([(lm.x, lm.y, lm.z) for lm in ilms[:33]], dtype=np.float64)
                p_wld = np.array([(lm.x, lm.y, lm.z) for lm in wlms[:33]], dtype=np.float64)
                vis = np.array([float(getattr(lm, "visibility", 1.0)) for lm in ilms[:33]], dtype=np.float64)
                lh_single = self._detect_hand_on_wrist(hand_det, rgb, p_img, "L") if hand_det is not None else None
                rh_single = self._detect_hand_on_wrist(hand_det, rgb, p_img, "R") if hand_det is not None else None

                # Duplicate single frame to T=2 so rigid FK clip loader reads an exact static pose cleanly
                pw = np.stack([p_wld, p_wld], axis=0)
                pi_arr = np.stack([p_img, p_img], axis=0)
                vis_arr = np.stack([vis, vis], axis=0)
                lh = np.stack([lh_single, lh_single], axis=0) if lh_single is not None else None
                rh = np.stack([rh_single, rh_single], axis=0) if rh_single is not None else None
                lh_v = np.array([True, True], dtype=bool) if lh_single is not None else None
                rh_v = np.array([True, True], dtype=bool) if rh_single is not None else None

                header, arrays, meta = build_rigid_motion_clip(
                    pw,
                    pose_img_33=pi_arr,
                    vis_33=vis_arr,
                    left_hand_21=lh,
                    left_hand_valid=lh_v,
                    right_hand_21=rh,
                    right_hand_valid=rh_v,
                    fps=30.0,
                    width=width,
                    height=height,
                    actor_height_m=actor_height_m,
                    root_motion="IN_PLACE",
                    source_label="Angelo Photo-to-Pose (MediaPipe Tasks)",
                )
                clip_base = f"{out_stem}_actor{pi + 1}"
                np.savez_compressed(f"{clip_base}.npz", **arrays)
                Path(f"{clip_base}.json").write_text(json.dumps(header), encoding="utf-8")
                obs = meta.get("observed") or {}
                actors_meta.append({
                    "actor_id": f"A{pi + 1}",
                    "clip_stem": clip_base,
                    "hands_detected": {"left": lh_single is not None, "right": rh_single is not None},
                    "body_observed_pct": float(obs.get("body_pct", 100.0)),
                })
            if not actors_meta:
                return {"ok": False, "op": "photo_pose", "error": "no_person", "detail": "No valid 33-landmark pose found in photo"}
            return {
                "ok": True,
                "op": "photo_pose",
                "id": request.get("id"),
                "width": width,
                "height": height,
                "actors": actors_meta,
            }
        finally:
            if hand_det is not None:
                hand_det.close()

    def photo_face(self, request: dict) -> dict:
        glr = self._ensure_glr()
        if glr is None:
            return {"ok": False, "op": "photo_face", "error": "pack_missing", "detail": "GLR-Small or gnm_openxr_head.npz missing"}

        raw_list = request.get("filepaths")
        filepaths: list[str] = []
        if isinstance(raw_list, list) and raw_list:
            filepaths = [str(p).strip() for p in raw_list[:5] if str(p or "").strip()]
        else:
            fp_single = str(request.get("filepath") or "").strip()
            if fp_single:
                filepaths = [fp_single]
        if not filepaths:
            return {"ok": False, "op": "photo_face", "error": "bad_image", "detail": "Photo file not found"}

        pose_path = _verify_asset_file(self.pose_model, self.pose_sha)
        pdet = None
        if pose_path:
            try:
                import mediapipe as mp
                Vision = mp.tasks.vision
                pdet = Vision.PoseLandmarker.create_from_options(
                    Vision.PoseLandmarkerOptions(
                        base_options=mp.tasks.BaseOptions(model_asset_path=pose_path),
                        running_mode=Vision.RunningMode.IMAGE,
                        num_poses=1,
                    )
                )
            except Exception:
                pdet = None
        detected: list[dict] = []
        skipped_indices: list[int] = []
        try:
            for idx, fp in enumerate(filepaths):
                det = self._detect_photo_glr(glr, fp, pdet=pdet, orig_index=idx)
                if not det.get("ok"):
                    if idx == 0:
                        return {"ok": False, "op": "photo_face", "error": det.get("error", "bad_image"), "detail": det.get("detail", "Could not read photo")}
                    skipped_indices.append(idx)
                    continue
                detected.append(det)
        finally:
            if pdet is not None:
                try:
                    pdet.close()
                except Exception:
                    pass

        if len(detected) == 1:
            d0 = detected[0]
            w, h = d0["img_w"], d0["img_h"]
            f_init = math.hypot(w, h) / (2.0 * math.tan(math.radians(30.0)))
            beta, f_cal = glr.rig.calibrate_identity_and_focal(
                d0["obs_uv"][None, ...], d0["obs_sigma"][None, ...], img_w=w, img_h=h, focal_init=f_init, n_rounds=3,
            )
            st = glr.rig.solve_frame(
                d0["obs_uv"], d0["obs_sigma"], beta=beta, focal_px=f_cal, cx=0.5 * w, cy=0.5 * h, n_iters=10,
            )
            cal_valid = bool(np.any(np.abs(beta) > 1e-6) and math.isfinite(float(st["reproj_px"])) and float(st["reproj_px"]) < max(35.0, 0.04 * math.hypot(w, h)))
            R_cam_neutral = np.diag((1.0, -1.0, -1.0))
            R_rel = R_cam_neutral.T @ st["R_gnm"]
            yaw_deg = round(math.degrees(math.atan2(float(R_rel[0, 2]), float(R_rel[2, 2]))), 2)
            view_out = [{
                "index": int(d0.get("orig_index", 0)),
                "filepath": d0["filepath"],
                "accepted": bool(cal_valid),
                "R_gnm": [[round(float(c), 6) for c in row] for row in st["R_gnm"].tolist()],
                "tvec": [round(float(c), 6) for c in st["tvec"].tolist()],
                "focal_px": round(float(f_cal), 2),
                "cx": round(0.5 * float(w), 2),
                "cy": round(0.5 * float(h), 2),
                "width": int(w),
                "height": int(h),
                "yaw_deg": yaw_deg,
                "reproj_px": round(float(st["reproj_px"]), 2),
            }]
            return {
                "ok": True,
                "op": "photo_face",
                "id": request.get("id"),
                "calibration_valid": bool(cal_valid),
                "oxr68": [round(float(v), 5) for v in st["oxr68"].tolist()],
                "beta": [round(float(v), 5) for v in beta.tolist()],
                "gaze": [round(float(v), 5) for v in st["gaze"].tolist()],
                "lip_gap_mm": round(st["lip_gap_m"] * 1000.0, 2),
                "tongue_accepted": bool(st["tongue_accepted"]),
                "reproj_px": round(st["reproj_px"], 2),
                "focal_px": round(f_cal, 2),
                "R_gnm": view_out[0]["R_gnm"],
                "tvec": view_out[0]["tvec"],
                "width": int(w),
                "height": int(h),
                "views": view_out,
                "accepted_views": 1 if cal_valid else 0,
                "rejected_views": sorted(set(skipped_indices + ([] if cal_valid else [0]))),
            }

        mv = glr.rig.calibrate_multiview_photos(detected, n_beta_active=48, n_rounds=4)
        beta = mv["beta"]
        v0 = mv["views"][0]
        views_json = []
        for idx, vw in enumerate(mv["views"]):
            views_json.append({
                "index": int(vw["index"]),
                "filepath": detected[idx]["filepath"],
                "accepted": bool(vw["accepted"]),
                "R_gnm": [[round(float(c), 6) for c in row] for row in vw["R_gnm"].tolist()],
                "tvec": [round(float(c), 6) for c in vw["tvec"].tolist()],
                "focal_px": round(float(vw["focal_px"]), 2),
                "cx": round(float(vw["cx"]), 2),
                "cy": round(float(vw["cy"]), 2),
                "width": int(vw["width"]),
                "height": int(vw["height"]),
                "yaw_deg": float(vw["yaw_deg"]),
                "reproj_px": float(vw["reproj_px"]),
            })
        all_rejected = sorted(set(skipped_indices) | set(int(i) for i in mv["rejected_indices"]))
        cal_valid = bool(int(mv["accepted_count"]) >= 1 and np.any(np.abs(beta) > 1e-6))
        return {
            "ok": True,
            "op": "photo_face",
            "id": request.get("id"),
            "calibration_valid": bool(cal_valid),
            "oxr68": [round(float(v), 5) for v in v0["oxr68"].tolist()],
            "beta": [round(float(v), 5) for v in beta.tolist()],
            "gaze": [round(float(v), 5) for v in v0["gaze"].tolist()],
            "lip_gap_mm": round(v0["lip_gap_m"] * 1000.0, 2),
            "tongue_accepted": bool(v0["tongue_accepted"]),
            "reproj_px": float(v0["reproj_px"]),
            "focal_px": float(v0["focal_px"]),
            "R_gnm": views_json[0]["R_gnm"],
            "tvec": views_json[0]["tvec"],
            "width": int(v0["width"]),
            "height": int(v0["height"]),
            "views": views_json,
            "accepted_views": int(mv["accepted_count"]),
            "rejected_views": all_rejected,
        }

    def video_face(self, request: dict) -> dict:
        import cv2

        glr = self._ensure_glr()
        if glr is None:
            return {"ok": False, "op": "video_face", "error": "pack_missing", "detail": "GLR-Small or gnm_openxr_head.npz missing"}
        fp = str(request.get("filepath") or "")
        p_vid = Path(fp) if fp else None
        if p_vid is None or p_vid.is_symlink() or not p_vid.is_file():
            return {"ok": False, "op": "video_face", "error": "bad_video", "detail": "Video file not found"}
        cap = cv2.VideoCapture(fp)
        if not cap.isOpened():
            return {"ok": False, "op": "video_face", "error": "bad_video", "detail": "Unable to open video"}
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if not (1.0 <= fps <= 240.0):
            fps = 30.0
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
        max_f = max(2, min(2400, int(request.get("max_frames") or 1800)))
        total_est = min(max_f, max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)))
        req_id = request.get("id")
        uvs, sigs = [], []
        prev_uv = None
        try:
            while len(uvs) < max_f:
                ok, bgr = cap.read()
                if not ok:
                    break
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                if not uvs:
                    h, w = int(rgb.shape[0]), int(rgb.shape[1])
                    prev_uv = np.array([[0.15 * w, 0.1 * h], [0.85 * w, 0.9 * h]], dtype=np.float64)
                uv, sig = glr.detect_two_pass(rgb, prev_uv)
                uvs.append(uv)
                sigs.append(sig)
                if np.all(np.isfinite(uv)):
                    prev_uv = uv
                if len(uvs) % 10 == 0:
                    _send({"op": "progress", "id": req_id, "done": len(uvs), "total": max(total_est, len(uvs))})
        finally:
            cap.release()
        if not uvs:
            return {"ok": False, "op": "video_face", "error": "too_short", "detail": "No readable frames"}
        face_smooth_mode = str(request.get("face_smoothing") or "ADAPTIVE").upper()
        face_smooth_strength = float(request.get("face_smoothing_strength", 1.0))
        fres = glr.rig.solve_sequence(
            np.stack(uvs, axis=0), np.stack(sigs, axis=0), img_w=w, img_h=h, calibrate=True,
            fps=fps, smoothing=face_smooth_mode, smoothing_strength=face_smooth_strength,
        )
        return {
            "ok": True,
            "op": "video_face",
            "id": request.get("id"),
            "fps": round(fps, 4),
            "frames": len(uvs),
            "oxr68": np.round(fres["oxr68"], 4).tolist(),
            "gaze": np.round(fres["gaze"], 4).tolist(),
            "head_rot_bl": np.round(fres["head_rot_bl"], 5).tolist() if np.any(fres.get("head_rot_valid", False)) else None,
            "head_rot_valid": [bool(x) for x in fres.get("head_rot_valid", [])],
            "face_conf": np.round(fres["face_conf"], 3).tolist(),
            "tongue_status": fres["tongue_status"],
            "tongue_observed_pct": fres["tongue_observed_pct"],
            "smoothing": fres.get("smoothing", face_smooth_mode),
            "face_jitter_before": fres.get("face_jitter_before", 0.0),
            "face_jitter_after": fres.get("face_jitter_after", 0.0),
            "face_jitter_reduction_pct": fres.get("face_jitter_reduction_pct", 0.0),
            "face_blink_peaks_total": int(fres.get("face_blink_peaks_total", 0)),
            "face_blink_peaks_preserved": int(fres.get("face_blink_peaks_preserved", 0)),
            "face_max_blink_peak_drift_frames": int(fres.get("face_max_blink_peak_drift_frames", 0)),
        }


def main():
    _own_stdout()
    if hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8")
        except Exception:
            pass
    worker = VideoCaptureWorker()
    handlers = {
        "ping": worker.ping,
        "load": worker.load,
        "video_capture": worker.video_capture,
        "photo_pose": worker.photo_pose,
        "photo_face": worker.photo_face,
        "video_face": worker.video_face,
    }
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req.get("op") if isinstance(req, dict) else None
        except ValueError:
            _send({"ok": False, "op": None, "error": "bad_request", "detail": "not JSON"})
            continue
        if op == "quit":
            _send({"ok": True, "op": "quit", "id": req.get("id")})
            return
        fn = handlers.get(op)
        if fn is None:
            _send({"ok": False, "op": op, "id": req.get("id"), "error": "bad_request", "detail": "unknown op"})
            continue
        try:
            reply = fn(req)
            reply.setdefault("id", req.get("id"))
            _send(reply)
        except Exception as err:
            traceback.print_exc(file=sys.stderr)
            _send({"ok": False, "op": op, "id": req.get("id"), "error": "failed", "detail": str(err)[:300]})


if __name__ == "__main__":
    main()
