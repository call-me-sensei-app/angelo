# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MediaPipe Tasks FaceLandmarker and OpenSeeFace webcam capture worker loops (v3.3.0)."""

from pathlib import Path
import subprocess
import time

from . import child_process, mocap_backends, owned_paths


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def loop_mediapipe_tasks(tracker, stop_evt):
    """MediaPipe Tasks FaceLandmarker VIDEO-mode loop (native 52 ARKit blendshapes + pose)."""
    model = mocap_backends.find_mediapipe_landmarker_model()
    if not model:
        tracker.last_error = "MediaPipe Face Landmarker model (face_landmarker.task) was not found."
        return
    try:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision
    except Exception as exc:
        tracker.last_error = str(exc)
        return
    cap = cv2.VideoCapture(tracker.camera_index)
    if not cap.isOpened():
        tracker.last_error = f"Unable to open camera index {tracker.camera_index}."
        return
    landmarker = None
    period = 1.0 / tracker.fps
    start_ms = int(time.monotonic() * 1000)
    last_ts = -1
    try:
        running_mode = getattr(mp_vision, "RunningMode", None)
        opts_kwargs = dict(
            base_options=mp_python.BaseOptions(model_asset_path=model),
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
            num_faces=1,
        )
        if running_mode is not None and hasattr(running_mode, "VIDEO"):
            opts_kwargs["running_mode"] = running_mode.VIDEO
        landmarker = mp_vision.FaceLandmarker.create_from_options(mp_vision.FaceLandmarkerOptions(**opts_kwargs))
        use_video = hasattr(landmarker, "detect_for_video") and "running_mode" in opts_kwargs
        while not stop_evt.is_set():
            t0 = time.monotonic()
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            if use_video:
                ts = max(last_ts + 1, int(time.monotonic() * 1000) - start_ms)
                last_ts = ts
                res = landmarker.detect_for_video(mp_img, ts)
            else:
                res = landmarker.detect(mp_img)
            shapes, pose = {}, {}
            if getattr(res, "face_blendshapes", None):
                for cat in res.face_blendshapes[0]:
                    shapes[str(cat.category_name)] = _clamp01(cat.score)
            if getattr(res, "facial_transformation_matrixes", None):
                pose = mocap_backends.matrix4x4_to_head_pose(res.facial_transformation_matrixes[0])
            if shapes or pose:
                tracker._publish(shapes, pose)
            dt = time.monotonic() - t0
            if dt < period:
                time.sleep(period - dt)
    except Exception as exc:
        tracker.last_error = str(exc)
    finally:
        if landmarker is not None:
            try:
                landmarker.close()
            except Exception:
                pass
        cap.release()


def loop_openseeface(tracker, stop_evt):
    """Launch OpenSeeFace ``facetracker`` and ingest its loopback binary UDP frames."""
    from . import face_rig_stream
    rec = face_rig_stream.Receiver(port=0, host="127.0.0.1")
    proc = None
    try:
        rec.start()
        with tracker._lock:
            tracker._osf_receiver = rec
        cli = mocap_backends.find_openseeface_cli()
        argv = mocap_backends.openseeface_command(tracker.camera_index, tracker.fps, rec.port, cli_path=cli)
        owned_paths.require_runnable(argv[0])
        run_cwd = str(Path(cli).resolve().parent) if cli and Path(cli).is_file() else None
        proc = child_process.popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, cwd=run_cwd)
        with tracker._lock:
            tracker._proc = proc
        last_frame = 0
        while not stop_evt.is_set():
            if proc.poll() is not None:
                err = ""
                if proc.stderr is not None:
                    try:
                        err = proc.stderr.read(512).decode("utf-8", errors="replace").strip()
                    except OSError:
                        err = ""
                tracker.last_error = (
                    f"OpenSeeFace exited (code {proc.returncode}): {err}" if err
                    else f"OpenSeeFace exited with code {proc.returncode}."
                )
                break
            fr, shapes = rec.latest()
            _, pose = rec.latest_pose()
            if fr != last_frame and (shapes or pose):
                last_frame = fr
                tracker._publish(shapes, pose)
            time.sleep(1.0 / max(30.0, tracker.fps))
    except Exception as exc:
        tracker.last_error = str(exc)
    finally:
        rec.stop()
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            except Exception:
                pass
        with tracker._lock:
            if tracker._proc is proc:
                tracker._proc = None
            if tracker._osf_receiver is rec:
                tracker._osf_receiver = None
