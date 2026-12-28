# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's isolated Video MoCap & GLR-Small Face worker (macOS, Windows, Linux).

Runs inside Angelo's private ``video_capture`` Python 3.12 runtime (``opencv-python-headless``,
``mediapipe``, ``ai-edge-litert``, ``numpy`` — zero JAX, SciPy, TensorFlow, or network access).
Started by ``motion_engine`` as ``python -I -s video_capture_worker.py`` with offline env vars
and pinned model asset paths.

Protocol: one JSON object per line on stdout (redirected away from library noise via ``_own_stdout``).
Ops: ``ping``, ``load``, ``video_capture``, ``photo_face``, ``video_face``, ``quit``.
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

            if glr is not None and glr_uv is not None and np.any(np.isfinite(glr_uv[:, 0, 0])):
                fres = glr.rig.solve_sequence(glr_uv, glr_sig, img_w=width, img_h=height, calibrate=True)
                face_w68 = fres["oxr68"]
                face_c = fres["face_conf"]
                gaze_arr = fres["gaze"]
                head_rot_bl = fres["head_rot_bl"]
                head_rot_v = fres["head_rot_valid"]
                tongue_status = fres["tongue_status"]
                tongue_pct = fres["tongue_observed_pct"]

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

    def photo_face(self, request: dict) -> dict:
        import cv2

        glr = self._ensure_glr()
        if glr is None:
            return {"ok": False, "op": "photo_face", "error": "pack_missing", "detail": "GLR-Small or gnm_openxr_head.npz missing"}
        fp = str(request.get("filepath") or "")
        p_img = Path(fp) if fp else None
        if p_img is None or p_img.is_symlink() or not p_img.is_file():
            return {"ok": False, "op": "photo_face", "error": "bad_image", "detail": "Photo file not found"}
        if p_img.stat().st_size > 64 * 1024 * 1024:
            return {"ok": False, "op": "photo_face", "error": "bad_image", "detail": "Photo exceeds 64 MB safety cap"}
        # Unicode-safe Windows/macOS/Linux image read (cv2.imread fails on non-ASCII Windows paths)
        buf = np.fromfile(fp, dtype=np.uint8)
        bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size > 0 else None
        if bgr is None:
            return {"ok": False, "op": "photo_face", "error": "bad_image", "detail": "Could not read photo"}
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        # Prefer PoseLandmarker head box when pose model is installed (helps full-body portraits), else central box
        init_box = np.array([[0.15 * w, 0.1 * h], [0.85 * w, 0.9 * h]], dtype=np.float64)
        pose_path = _verify_asset_file(self.pose_model, self.pose_sha)
        if pose_path:
            try:
                import mediapipe as mp
                Vision = mp.tasks.vision
                with Vision.PoseLandmarker.create_from_options(
                    Vision.PoseLandmarkerOptions(
                        base_options=mp.tasks.BaseOptions(model_asset_path=pose_path),
                        running_mode=Vision.RunningMode.IMAGE,
                        num_poses=1,
                    )
                ) as pdet:
                    pres = pdet.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                    if pres.pose_landmarks and len(pres.pose_landmarks[0]) >= 11:
                        head_xy = np.array([(lm.x * w, lm.y * h) for lm in pres.pose_landmarks[0][:11]], dtype=np.float64)
                        if np.all(np.isfinite(head_xy[:5])):
                            init_box = head_xy
            except Exception:
                pass
        uv, sig = glr.detect_two_pass(rgb, init_box)
        f_init = math.hypot(w, h) / (2.0 * math.tan(math.radians(30.0)))
        beta, f_cal = glr.rig.calibrate_identity_and_focal(uv[None, ...], sig[None, ...], img_w=w, img_h=h, focal_init=f_init, n_rounds=3)
        st = glr.rig.solve_frame(uv, sig, beta=beta, focal_px=f_cal, cx=0.5 * w, cy=0.5 * h, n_iters=10)
        return {
            "ok": True,
            "op": "photo_face",
            "id": request.get("id"),
            "oxr68": [round(float(v), 5) for v in st["oxr68"].tolist()],
            "beta": [round(float(v), 5) for v in beta.tolist()],
            "gaze": [round(float(v), 5) for v in st["gaze"].tolist()],
            "lip_gap_mm": round(st["lip_gap_m"] * 1000.0, 2),
            "tongue_accepted": bool(st["tongue_accepted"]),
            "reproj_px": round(st["reproj_px"], 2),
            "focal_px": round(f_cal, 2),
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
        fres = glr.rig.solve_sequence(np.stack(uvs, axis=0), np.stack(sigs, axis=0), img_w=w, img_h=h, calibrate=True)
        return {
            "ok": True,
            "op": "video_face",
            "id": request.get("id"),
            "fps": round(fps, 4),
            "frames": len(uvs),
            "oxr68": np.round(fres["oxr68"], 4).tolist(),
            "gaze": np.round(fres["gaze"], 4).tolist(),
            "face_conf": np.round(fres["face_conf"], 3).tolist(),
            "tongue_status": fres["tongue_status"],
            "tongue_observed_pct": fres["tongue_observed_pct"],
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
