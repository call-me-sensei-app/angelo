# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real-Time Webcam Facial MoCap -> ARKit-52 + Head Pose Bridge (v3.2.0).

Supports optional local ``cv2`` + ``mediapipe`` FaceLandmarker (52 native ARKit blendshapes) with
a pure-NumPy 468-landmark geometric fallback so webcam capture works cleanly without cloud calls.
Feeds frames directly into ``face_rig_stream.Receiver`` or ``vrm_sandbox.VTuberSandbox``.
"""

import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np

from . import child_process, grant_guard, mocap_backends, owned_paths

FACECAM_HELPER = "angelo_facecam"


def facecam_helper_path():
    """Locate Angelo's bundled native macOS Apple Vision webcam helper, if present."""
    if sys.platform != "darwin":
        return None
    candidates = []
    try:
        import bpy
        exe = Path(bpy.app.binary_path).resolve()
        candidates.append(exe.parent.parent / "Helpers" / FACECAM_HELPER)
    except Exception:
        pass
    try:
        py_exe = Path(sys.executable).resolve()
        for parent in py_exe.parents:
            if parent.name == "Contents":
                candidates.append(parent / "Helpers" / FACECAM_HELPER)
                break
    except Exception:
        pass
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def probe_webcam_backends():
    """Return available cross-platform webcam MoCap & live-stream backends without opening any camera."""
    helper = facecam_helper_path()
    has_vision = False
    vision_info = {}
    if helper:
        try:
            proc = child_process.run([helper, "--check"], capture_output=True, text=True, timeout=5, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                vision_info = json.loads(proc.stdout.strip().splitlines()[-1])
                has_vision = bool(vision_info.get("available"))
        except Exception:
            has_vision = False
    has_cv2 = False
    has_mp = False
    has_mp_solutions = False
    try:
        import cv2  # noqa: F401
        has_cv2 = True
    except Exception:
        pass
    try:
        import mediapipe as mp
        has_mp = True
        has_mp_solutions = bool(getattr(getattr(mp, "solutions", None), "face_mesh", None))
    except Exception:
        pass
    catalog = mocap_backends.probe_mocap_backends(
        has_vision=has_vision, vision_helper=helper or "", has_cv2=has_cv2,
        has_mp=has_mp, has_mp_solutions=has_mp_solutions,
    )
    has_mp_tasks = catalog["mediapipe_tasks"]
    has_mp_mesh = catalog["mediapipe_mesh"]
    has_osf = catalog["openseeface"]
    backend = (
        "mediapipe_tasks" if has_mp_tasks
        else ("apple_vision" if has_vision
              else ("mediapipe_cv2" if has_mp_mesh
                    else ("openseeface" if has_osf
                          else ("opencv_only" if has_cv2 else "geometric_only"))))
    )
    return {
        "apple_vision": has_vision,
        "vision_helper": helper or "",
        "camera_count": int(vision_info.get("camera_count", 0)) if vision_info else 0,
        "opencv": has_cv2,
        "mediapipe": has_mp,
        "mediapipe_mesh": has_mp_mesh,
        "mediapipe_tasks": has_mp_tasks,
        "mediapipe_model": catalog["mediapipe_model"],
        "openseeface": has_osf,
        "openseeface_cli": catalog["openseeface_cli"],
        "backends": catalog["webcam_backends"],
        "stream_presets": catalog["stream_presets"],
        "ready": has_vision or has_mp_tasks or (has_cv2 and has_mp) or has_osf,
        "backend": backend,
    }


def _clamp01(x):
    return float(max(0.0, min(1.0, x)))


def _dist(a, b):
    d = a - b
    return float(math.sqrt(float(d[0] * d[0] + d[1] * d[1] + (d[2] * d[2] if len(d) > 2 else 0.0))))


def landmarks_to_arkit_and_pose(landmarks):
    """Estimate ARKit-52 blendshapes & head Euler (pitch, yaw, roll in rad) from MediaPipe 468-pt landmarks.

    Accepts an ``(N, 3)`` or ``(N, 2)`` array-like of normalized face landmarks (N >= 468).
    """
    pts = np.asarray(landmarks, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 468 or pts.shape[1] < 2:
        raise ValueError("Expected at least 468 2D/3D face landmarks.")
    if pts.shape[1] == 2:
        pts = np.concatenate([pts, np.zeros((pts.shape[0], 1), dtype=np.float64)], axis=1)

    # Canonical MediaPipe FaceMesh indices
    nose_tip, chin = pts[1], pts[152]
    l_eye_out, l_eye_in, l_eye_top, l_eye_bot = pts[33], pts[133], pts[159], pts[145]
    r_eye_in, r_eye_out, r_eye_top, r_eye_bot = pts[362], pts[263], pts[386], pts[374]
    l_brow, r_brow = pts[105], pts[334]
    lip_top, lip_bot = pts[13], pts[14]
    mouth_l, mouth_r = pts[61], pts[291]
    forehead = pts[10]

    iod = max(1e-5, _dist(l_eye_out, r_eye_out))
    face_h = max(1e-5, _dist(forehead, chin))

    # Eye Aspect Ratios -> Blink / Wide
    l_ear = _dist(l_eye_top, l_eye_bot) / max(1e-5, _dist(l_eye_out, l_eye_in))
    r_ear = _dist(r_eye_top, r_eye_bot) / max(1e-5, _dist(r_eye_out, r_eye_in))
    l_blink = _clamp01((0.26 - l_ear) / 0.16)
    r_blink = _clamp01((0.26 - r_ear) / 0.16)
    l_wide = _clamp01((l_ear - 0.34) / 0.16)
    r_wide = _clamp01((r_ear - 0.34) / 0.16)

    # Mouth open / width / smile / pucker
    m_open = _dist(lip_top, lip_bot) / face_h
    m_width = _dist(mouth_l, mouth_r) / iod
    jaw_open = _clamp01((m_open - 0.02) / 0.22)
    pucker = _clamp01((0.46 - m_width) / 0.16)
    mouth_mid_y = 0.5 * (lip_top[1] + lip_bot[1])
    l_corner_lift = (mouth_mid_y - mouth_l[1]) / face_h
    r_corner_lift = (mouth_mid_y - mouth_r[1]) / face_h
    smile_l = _clamp01((l_corner_lift + 0.015) / 0.065)
    smile_r = _clamp01((r_corner_lift + 0.015) / 0.065)
    frown_l = _clamp01((-l_corner_lift - 0.01) / 0.05)
    frown_r = _clamp01((-r_corner_lift - 0.01) / 0.05)

    # Brow raise / furrow
    l_brow_h = _dist(l_brow, l_eye_top) / face_h
    r_brow_h = _dist(r_brow, r_eye_top) / face_h
    brow_up = _clamp01(((l_brow_h + r_brow_h) * 0.5 - 0.08) / 0.06)
    brow_down_l = _clamp01((0.075 - l_brow_h) / 0.04)
    brow_down_r = _clamp01((0.075 - r_brow_h) / 0.04)

    # Head pose (yaw, pitch, roll in radians)
    eye_vec = r_eye_out - l_eye_out
    roll = float(math.atan2(eye_vec[1], eye_vec[0]))
    eye_mid = 0.5 * (l_eye_out + r_eye_out)
    yaw = float(max(-1.2, min(1.2, ((nose_tip[0] - eye_mid[0]) / iod) * 2.4)))
    face_mid_y = 0.5 * (forehead[1] + chin[1])
    pitch = float(max(-1.0, min(1.0, ((nose_tip[1] - face_mid_y) / face_h) * 2.2)))

    shapes = {
        "eyeBlinkLeft": l_blink,
        "eyeBlinkRight": r_blink,
        "eyeWideLeft": l_wide,
        "eyeWideRight": r_wide,
        "jawOpen": jaw_open,
        "mouthPucker": pucker,
        "mouthFunnel": _clamp01(jaw_open * 0.4 + pucker * 0.5),
        "mouthSmileLeft": smile_l,
        "mouthSmileRight": smile_r,
        "mouthFrownLeft": frown_l,
        "mouthFrownRight": frown_r,
        "browInnerUp": brow_up,
        "browOuterUpLeft": brow_up * 0.85,
        "browOuterUpRight": brow_up * 0.85,
        "browDownLeft": brow_down_l,
        "browDownRight": brow_down_r,
    }
    pose = {"headYaw": yaw, "headPitch": pitch, "headRoll": roll}
    return shapes, pose


class WebcamFaceTracker:
    """Background webcam capture loop streaming ARKit-52 + head pose into a callback or ``Receiver``."""

    def __init__(self, camera_index=0, fps=30.0, receiver=None, on_frame=None, backend="auto"):
        self.camera_index = int(camera_index)
        self.fps = float(max(5.0, min(60.0, fps)))
        self.receiver = receiver
        self.on_frame = on_frame
        self.backend = str(backend or "auto").strip().lower()
        self.active_backend = ""
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._shapes = {}
        self._pose = {}
        self._frames = 0
        self._proc = None
        self._osf_receiver = None
        self.last_error = ""

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def _select_backend(self, info):
        return mocap_backends.select_webcam_backend(self.backend, info)

    def start(self):
        if grant_guard.script_running():
            raise grant_guard.Refused()
        info = probe_webcam_backends()
        selected = self._select_backend(info)
        if not selected:
            self.last_error = (
                "Local webcam MoCap requires MediaPipe (`opencv-python` + `mediapipe`), OpenSeeFace "
                "(`facetracker`), or macOS Apple Vision; or use a live stream (VMC/OSC, Live Link, Rokoko)."
            )
            return False
        if self.running:
            self.stop()
        stop_evt = threading.Event()
        self._stop = stop_evt
        self.active_backend = selected
        targets = {
            "apple_vision": self._loop_vision,
            "mediapipe_tasks": self._loop_mediapipe_tasks,
            "mediapipe_mesh": self._loop,
            "openseeface": self._loop_openseeface,
        }
        self._thread = threading.Thread(target=targets[selected], args=(stop_evt,), name="angelo-webcam-mocap", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        with self._lock:
            proc = self._proc
            osf_rec = self._osf_receiver
            self._osf_receiver = None
        if osf_rec is not None:
            try:
                osf_rec.stop()
            except Exception:
                pass
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self._thread = None
        with self._lock:
            if self._proc is proc:
                self._proc = None

    def _loop_vision(self, stop_evt):
        helper = facecam_helper_path()
        if not helper:
            self.last_error = "angelo_facecam helper not found."
            return
        proc = None
        try:
            proc = child_process.popen(
                [helper, "--camera", str(self.camera_index), "--fps", f"{self.fps:.1f}"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
            )
            with self._lock:
                self._proc = proc
            if stop_evt.is_set():
                return
            for line in proc.stdout:
                if stop_evt.is_set():
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("event") == "frame":
                    self._publish(msg.get("blendshapes") or {}, msg.get("pose") or {})
                elif msg.get("event") == "error":
                    self.last_error = str(msg.get("message") or "facecam error")
        except Exception as exc:
            self.last_error = str(exc)
        finally:
            if proc is not None:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.0)
                        except Exception:
                            proc.kill()
                            proc.wait(timeout=1.0)
                except Exception:
                    pass
                try:
                    if proc.stdout is not None:
                        proc.stdout.close()
                except Exception:
                    pass
                with self._lock:
                    if self._proc is proc:
                        self._proc = None

    def latest(self):
        with self._lock:
            return self._frames, dict(self._shapes), dict(self._pose)

    def inject_landmarks(self, landmarks):
        """Process a 468-landmark frame directly (used by external camera feeds and tests)."""
        shapes, pose = landmarks_to_arkit_and_pose(landmarks)
        self._publish(shapes, pose)
        return shapes, pose

    def _publish(self, shapes, pose):
        with self._lock:
            self._shapes = dict(shapes)
            self._pose = dict(pose)
            self._frames += 1
        if self.receiver is not None:
            ingest = getattr(self.receiver, "ingest_dict", None)
            if callable(ingest):
                ingest(shapes, pose, sender="webcam")
            else:
                payload = json.dumps({"blendshapes": shapes, "pose": pose}).encode("utf-8")
                self.receiver.accept(payload, sender="webcam")
        if callable(self.on_frame):
            self.on_frame(shapes, pose)

    def _loop_mediapipe_tasks(self, stop_evt):
        from . import face_webcam_runners
        face_webcam_runners.loop_mediapipe_tasks(self, stop_evt)

    def _loop_openseeface(self, stop_evt):
        from . import face_webcam_runners
        face_webcam_runners.loop_openseeface(self, stop_evt)

    def _loop(self, stop_evt):
        try:
            import cv2
            import mediapipe as mp
        except Exception as exc:
            self.last_error = str(exc)
            return
        mesh_mod = getattr(getattr(mp, "solutions", None), "face_mesh", None)
        if mesh_mod is None:
            self.last_error = "Installed mediapipe lacks mp.solutions.face_mesh; provide a face_landmarker.task model for MediaPipe Tasks."
            return
        cap = cv2.VideoCapture(self.camera_index)
        if not cap.isOpened():
            self.last_error = f"Unable to open camera index {self.camera_index}."
            return
        face_mesh = None
        period = 1.0 / self.fps
        try:
            face_mesh = mesh_mod.FaceMesh(max_num_faces=1, refine_landmarks=True)
            while not stop_evt.is_set():
                t0 = time.monotonic()
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.05)
                    continue
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = face_mesh.process(rgb)
                if res.multi_face_landmarks:
                    lm = res.multi_face_landmarks[0].landmark
                    pts = np.array([[p.x, p.y, p.z] for p in lm], dtype=np.float64)
                    shapes, pose = landmarks_to_arkit_and_pose(pts)
                    self._publish(shapes, pose)
                dt = time.monotonic() - t0
                if dt < period:
                    time.sleep(period - dt)
        except Exception as exc:
            self.last_error = str(exc)
        finally:
            if face_mesh is not None:
                face_mesh.close()
            cap.release()


_LAST_START_ERROR = ""


def last_start_error():
    return _LAST_START_ERROR


@grant_guard.entry
def start_webcam_capture(camera_index=0, fps=30.0, receiver=None, on_frame=None, backend="auto"):
    """Guarded cross-platform webcam MoCap entry point (refuses calls from agent scripts)."""
    global _LAST_START_ERROR
    cam = WebcamFaceTracker(camera_index=camera_index, fps=fps, receiver=receiver, on_frame=on_frame, backend=backend)
    if cam.start():
        _LAST_START_ERROR = ""
        return cam
    _LAST_START_ERROR = cam.last_error or "Webcam MoCap backend unavailable."
    return None
