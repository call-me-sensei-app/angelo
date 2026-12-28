# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Facial & Body MoCap backend catalog and open protocol decoders (v3.3.0).

Local Webcam Trackers:
- ``mediapipe_tasks``: Google MediaPipe Tasks FaceLandmarker (Apache-2.0, native 52 ARKit
  blendshapes + 4x4 head transformation matrix on macOS, Windows, Linux).
- ``mediapipe_mesh``: MediaPipe FaceMesh + OpenCV 468-landmark fallback (when ``mp.solutions`` exists).
- ``openseeface``: OpenSeeFace (BSD-2-Clause, CPU ONNX tracker via standalone CLI or UDP).
- ``apple_vision``: Bundled macOS Apple Vision helper (``angelo_facecam``; one option on macOS).

Built-in Network Live-Stream Protocols (all 3 OSes, zero external binaries required):
- **Live Link Face** (UDP :11111 — Epic Games iOS ARKit)
- **iFacialMocap / MeowFace** (UDP :49983 — iOS & Android ARKit text pairs)
- **VMC / OSC** (UDP :39539 — XR Animator, VSeeFace, Warudo, Waidayo, SlimeVR face + full body)
- **OpenSeeFace** (UDP :11573 — binary little-endian 68-landmark + pose + features packet)
- **Rokoko Studio Live** (UDP :14043 — JSON v2/v3 Rokoko Vision webcam AI, Smartsuit & Smartgloves)

Pure Python standard library (zero ``bpy`` dependency; safe for host tests).
"""

import importlib.util
import math
import os
from pathlib import Path
import shutil
import struct
import sys

from . import product_env
from .face_rig_spec import canonical

OPENSEEFACE_PORT = 11573
ROKOKO_PORT = 14043
VMC_PORT = 39539
IFACIALMOCAP_PORT = 49983
LIVELINK_PORT = 11111
XSENS_MVN_PORT = 9763
NATNET_DATA_PORT = 1511
MOCOPI_PORT = 12351
VRC_OSC_TRACKERS_PORT = 9000

ALL_PLATFORMS = ("darwin", "win32", "linux")

WEBCAM_BACKEND_IDS = ("auto", "browser_companion", "mediapipe_tasks", "mediapipe_mesh", "openseeface", "apple_vision")

WEBCAM_BACKENDS_META = {
    "auto": {"label": "Auto (Best available local tracker)", "platforms": ALL_PLATFORMS},
    "browser_companion": {"label": "Local Browser Companion (127.0.0.1 — Zero Setup)", "platforms": ALL_PLATFORMS},
    "mediapipe_tasks": {"label": "MediaPipe Face Landmarker (Native ARKit 52)", "platforms": ALL_PLATFORMS},
    "mediapipe_mesh": {"label": "MediaPipe FaceMesh + OpenCV (468-pt)", "platforms": ALL_PLATFORMS},
    "openseeface": {"label": "OpenSeeFace (CPU ONNX tracker)", "platforms": ALL_PLATFORMS},
    "apple_vision": {"label": "Apple Vision (macOS optional accelerator)", "platforms": ("darwin",)},
}

STREAM_PRESETS = (
    (LIVELINK_PORT, "Live Link Face", "Epic Games iOS ARKit face capture"),
    (IFACIALMOCAP_PORT, "iFacialMocap / MeowFace", "iOS iFacialMocap & Android MeowFace ARKit"),
    (VMC_PORT, "VMC / OSC", "XR Animator, VSeeFace, Warudo, Waidayo & SlimeVR (face + full body)"),
    (OPENSEEFACE_PORT, "OpenSeeFace", "Open-source CPU webcam tracker (UDP binary)"),
    (ROKOKO_PORT, "Rokoko Studio Live", "Rokoko Vision webcam AI MoCap, Smartsuit & Smartgloves (JSON v2/v3 + built-in LZ4)"),
    (XSENS_MVN_PORT, "Xsens / Movella MVN", "Pro inertial suit UDP stream (MXTP02 quaternion + position)"),
    (NATNET_DATA_PORT, "OptiTrack NatNet", "Optical skeletons, rigid-body props & labeled markers"),
    (MOCOPI_PORT, "Sony Mocopi", "6-sensor mobile inertial suit (MMF/UDP)"),
    (VRC_OSC_TRACKERS_PORT, "SlimeVR / VRChat OSC Trackers", "Raw 6-DoF body trackers solved with Angelo full-body IK"),
)

# OpenSeeFace binary UDP record layout (verified against emilianavt/OpenSeeFace facetracker.py):
# Header: double time (8) + int32 id (4) + 2f w/h (8) + 2f eye_r/eye_l (8) + uint8 success (1)
#       + float pnp_err (4) + 4f quat (16) + 3f euler (12) + 3f translation (12) = 73 bytes.
# Landmarks: 68f conf (272) + 68*2f 2D (544) + 70*3f 3D (840) = 1656 bytes -> 1729 bytes (no features).
# Features: 14f (56 bytes) -> 1785 bytes full record. Multi-face datagrams concatenate N * 1785 bytes.
_OSF_HEADER_FMT = "<di2f2fBf4f3f3f"
_OSF_HEADER_SIZE = struct.calcsize(_OSF_HEADER_FMT)  # 73
_OSF_FEATURES_COUNT = 14
_OSF_NO_FEAT_SIZE = _OSF_HEADER_SIZE + (68 * 4) + (68 * 8) + (70 * 12)  # 1729
_OSF_FULL_SIZE = _OSF_NO_FEAT_SIZE + (_OSF_FEATURES_COUNT * 4)  # 1785

# Rokoko Studio Live body & finger bone names -> VRM humanoid camelCase names.
_ROKOKO_TO_HUMANOID = {
    "hip": "hips", "spine": "spine", "chest": "chest", "neck": "neck", "head": "head",
    "leftShoulder": "leftShoulder", "leftUpperArm": "leftUpperArm",
    "leftLowerArm": "leftLowerArm", "leftHand": "leftHand",
    "rightShoulder": "rightShoulder", "rightUpperArm": "rightUpperArm",
    "rightLowerArm": "rightLowerArm", "rightHand": "rightHand",
    "leftUpLeg": "leftUpperLeg", "leftLeg": "leftLowerLeg",
    "leftFoot": "leftFoot", "leftToe": "leftToes",
    "rightUpLeg": "rightUpperLeg", "rightLeg": "rightLowerLeg",
    "rightFoot": "rightFoot", "rightToe": "rightToes",
}
for _side in ("left", "right"):
    for _finger in ("Thumb", "Index", "Middle", "Ring", "Little"):
        _ROKOKO_TO_HUMANOID[f"{_side}{_finger}Proximal"] = f"{_side}{_finger}Proximal"
        _ROKOKO_TO_HUMANOID[f"{_side}{_finger}Medial"] = f"{_side}{_finger}Intermediate"
        _ROKOKO_TO_HUMANOID[f"{_side}{_finger}Distal"] = f"{_side}{_finger}Distal"


def _clamp01(v):
    fv = float(v)
    return min(max(fv, 0.0), 1.0) if math.isfinite(fv) else None


def _wrap180(deg):
    """Wrap degrees to ``[-180, 180]``."""
    return ((float(deg) + 180.0) % 360.0) - 180.0


def _rokoko_face_canonical(name):
    """Map Rokoko prefix-sided ARKit names (e.g. ``leftEyeBlink`` -> ``eyeBlinkLeft``)."""
    raw = str(name or "").strip()
    hit = canonical(raw)
    if hit is not None:
        return hit
    low = raw.lower()
    if low.startswith("left") and len(raw) > 4:
        return canonical(raw[4:] + "Left")
    if low.startswith("right") and len(raw) > 5:
        return canonical(raw[5:] + "Right")
    return None


def _has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def find_mediapipe_landmarker_model(environ=None, platform=None):
    """Locate optional MediaPipe ``face_landmarker.task`` model file across macOS, Windows, Linux."""
    env = os.environ if environ is None else environ
    plat = str(sys.platform if platform is None else platform).lower()
    override, _ = product_env.lookup("MEDIAPIPE_FACE_MODEL", env)
    if override:
        p = Path(os.path.expanduser(override.strip()))
        return str(p) if p.is_file() else None
    home = Path(os.path.expanduser("~"))
    dirs = [home / ".local" / "share" / "angelo" / "mocap", home / ".cache" / "angelo" / "mocap", home / "models" / "mediapipe"]
    if plat.startswith("win"):
        local_app = env.get("LOCALAPPDATA")
        if local_app:
            dirs.insert(0, Path(local_app) / "Angelo" / "mocap")
    elif plat == "darwin":
        dirs.insert(0, home / "Library" / "Application Support" / "Angelo" / "mocap")
    for folder in dirs:
        for fname in ("face_landmarker_v2_with_blendshapes.task", "face_landmarker.task"):
            cand = folder / fname
            if cand.is_file():
                return str(cand)
    return None


def find_openseeface_cli(environ=None, platform=None):
    """Locate an installed OpenSeeFace ``facetracker`` executable or Python script."""
    env = os.environ if environ is None else environ
    plat = str(sys.platform if platform is None else platform).lower()
    override, _ = product_env.lookup("OPENSEEFACE_CLI", env)
    if override:
        p = Path(os.path.expanduser(override.strip()))
        return str(p) if p.is_file() else None
    path_env = env.get("PATH")
    names = ("facetracker.exe", "facetracker") if plat.startswith("win") else ("facetracker", "openseeface-facetracker")
    for name in names:
        found = shutil.which(name, path=path_env)
        if found:
            return found
    return None


def openseeface_command(camera_index=0, fps=30.0, port=OPENSEEFACE_PORT, *, cli_path=None, environ=None, platform=None):
    """Build validated argv to launch OpenSeeFace ``facetracker`` streaming to loopback UDP."""
    env = os.environ if environ is None else environ
    cli = cli_path or find_openseeface_cli(environ=env, platform=platform)
    if not cli:
        raise FileNotFoundError("OpenSeeFace facetracker was not found; set ANGELO_OPENSEEFACE_CLI or install OpenSeeFace")
    cam = max(0, min(32, int(camera_index)))
    rate = max(5, min(60, int(round(float(fps)))))
    udp_port = max(1024, min(65535, int(port)))
    if str(cli).lower().endswith(".py"):
        py_override, _ = product_env.lookup("OPENSEEFACE_PYTHON", env)
        py_exe = os.path.expanduser(py_override.strip()) if py_override else (shutil.which("python3", path=env.get("PATH")) or sys.executable)
        base = [py_exe, str(cli)]
    else:
        base = [str(cli)]
    return [
        *base,
        "--capture", str(cam), "--fps", str(rate),
        "--ip", "127.0.0.1", "--port", str(udp_port),
        "--silent", "1", "--visualize", "0",
    ]


def matrix4x4_to_head_pose(matrix):
    """Extract ``{headPitch, headYaw, headRoll}`` in radians from a 4x4 MediaPipe transform matrix."""
    try:
        r00, r01, r02 = float(matrix[0][0]), float(matrix[0][1]), float(matrix[0][2])
        r10, r11, r12 = float(matrix[1][0]), float(matrix[1][1]), float(matrix[1][2])
        r20, r21, r22 = float(matrix[2][0]), float(matrix[2][1]), float(matrix[2][2])
    except (IndexError, TypeError, ValueError):
        return {}
    if not all(math.isfinite(v) for v in (r00, r01, r02, r10, r11, r12, r20, r21, r22)):
        return {}
    sy = math.sqrt(r00 * r00 + r10 * r10)
    if sy > 1e-6:
        pitch = math.atan2(r21, r22)
        yaw = math.atan2(-r20, sy)
        roll = math.atan2(r10, r00)
    else:
        pitch = math.atan2(-r12, r11)
        yaw = math.atan2(-r20, sy)
        roll = 0.0
    return {
        "headPitch": float(max(-1.2, min(1.2, pitch))),
        "headYaw": float(max(-1.4, min(1.4, yaw))),
        "headRoll": float(max(-1.2, min(1.2, roll))),
    }


def is_openseeface_packet_size(length):
    """True when ``length`` matches a valid single- or multi-face OpenSeeFace UDP datagram."""
    return length == _OSF_NO_FEAT_SIZE or (length >= _OSF_FULL_SIZE and length % _OSF_FULL_SIZE == 0)


def _parse_single_osf_record(data, offset, rec_size):
    try:
        unpacked = struct.unpack_from(_OSF_HEADER_FMT, data, offset)
    except struct.error:
        return None
    timestamp, face_id, width, height, eye_r, eye_l, success, pnp_err = unpacked[:8]
    qx, qy, qz, qw = unpacked[8:12]
    ex, ey, ez = unpacked[12:15]
    if success != 1 or face_id < 0 or face_id > 64:
        return None
    if not all(math.isfinite(v) for v in (timestamp, width, height, eye_r, eye_l, pnp_err, qx, qy, qz, qw, ex, ey, ez)):
        return None
    if timestamp < 0.0 or not (16.0 <= width <= 8192.0 and 16.0 <= height <= 8192.0):
        return None
    q_norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if not (0.5 <= q_norm <= 1.5):
        return None

    shapes = {}
    blink_l = _clamp01(1.0 - eye_l)
    blink_r = _clamp01(1.0 - eye_r)
    if blink_l is not None:
        shapes["eyeBlinkLeft"] = blink_l
    if blink_r is not None:
        shapes["eyeBlinkRight"] = blink_r

    if rec_size == _OSF_FULL_SIZE:
        feats = struct.unpack_from(f"<{_OSF_FEATURES_COUNT}f", data, offset + _OSF_NO_FEAT_SIZE)
        if all(math.isfinite(f) for f in feats):
            brow_up_l, brow_up_r = feats[3], feats[6]
            corner_ud_l, corner_io_l = feats[8], feats[9]
            corner_ud_r, corner_io_r = feats[10], feats[11]
            mouth_open, mouth_wide = feats[12], feats[13]
            shapes["jawOpen"] = _clamp01(mouth_open)
            shapes["mouthSmileLeft"] = _clamp01(max(0.0, corner_ud_l))
            shapes["mouthSmileRight"] = _clamp01(max(0.0, corner_ud_r))
            shapes["mouthFrownLeft"] = _clamp01(max(0.0, -corner_ud_l))
            shapes["mouthFrownRight"] = _clamp01(max(0.0, -corner_ud_r))
            shapes["mouthPucker"] = _clamp01(max(0.0, -mouth_wide))
            shapes["mouthStretchLeft"] = _clamp01(max(0.0, corner_io_l))
            shapes["mouthStretchRight"] = _clamp01(max(0.0, corner_io_r))
            shapes["browInnerUp"] = _clamp01(max(0.0, 0.5 * (brow_up_l + brow_up_r)))
            shapes["browOuterUpLeft"] = _clamp01(max(0.0, brow_up_l))
            shapes["browOuterUpRight"] = _clamp01(max(0.0, brow_up_r))
            shapes["browDownLeft"] = _clamp01(max(0.0, -brow_up_l))
            shapes["browDownRight"] = _clamp01(max(0.0, -brow_up_r))

    # OpenSee.cs neutral Euler conversion: neutral face faces ~(-180, 0, +90) deg.
    pitch_deg = -_wrap180(ex + 180.0)
    yaw_deg = _wrap180(ey)
    roll_deg = _wrap180(ez - 90.0)
    pose = {
        "headPitch": float(max(-1.2, min(1.2, math.radians(pitch_deg)))),
        "headYaw": float(max(-1.4, min(1.4, math.radians(yaw_deg)))),
        "headRoll": float(max(-1.2, min(1.2, math.radians(roll_deg)))),
    }
    return face_id, shapes, pose


def parse_openseeface_packet(data, *, target_face_id=0):
    """Parse an OpenSeeFace single- or multi-face binary UDP datagram into ``(shapes, pose)``."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None, {}
    n = len(data)
    if not is_openseeface_packet_size(n):
        return None, {}
    rec_size = _OSF_NO_FEAT_SIZE if n == _OSF_NO_FEAT_SIZE else _OSF_FULL_SIZE
    first_valid = None
    for off in range(0, n, rec_size):
        rec = _parse_single_osf_record(data, off, rec_size)
        if rec is None:
            continue
        fid, shapes, pose = rec
        if fid == target_face_id:
            return (shapes or None), pose
        if first_valid is None:
            first_valid = (shapes or None, pose)
    return first_valid if first_valid is not None else (None, {})


def _extract_rokoko_actor_and_face(found):
    """Support both Rokoko Studio Live v3 (``scene.actors``) and v2 (top-level ``actors``/``faces``)."""
    scene = found.get("scene")
    if isinstance(scene, dict) and isinstance(scene.get("actors"), list):
        actors = [a for a in scene["actors"] if isinstance(a, dict)]
        if actors:
            actor = actors[0]
            return actor, actor.get("face"), actor.get("body")
    actors = found.get("actors")
    faces = found.get("faces")
    if isinstance(actors, list) or isinstance(faces, list):
        actor = actors[0] if (isinstance(actors, list) and actors and isinstance(actors[0], dict)) else None
        face = actor.get("face") if (actor and isinstance(actor.get("face"), dict)) else None
        if face is None and isinstance(faces, list) and faces and isinstance(faces[0], dict):
            face = faces[0].get("blendshapes") or faces[0].get("face") or faces[0]
        body = actor.get("body") if (actor and isinstance(actor.get("body"), dict)) else None
        if actor is not None or face is not None:
            return actor, face, body
    return None, None, None


def _parse_single_rokoko_actor(actor, face, body, *, units=None):
    """Parse one Rokoko actor's ``(face, body)`` dicts into ``(shapes, pose)``."""
    shapes = {}
    if isinstance(face, dict):
        raw_vals = {}
        for name, val in face.items():
            shape = _rokoko_face_canonical(name)
            if shape is not None and isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
                raw_vals[shape] = float(val)
        if raw_vals:
            is_percent = True
            if isinstance(units, dict):
                if units.get("rokoko_percent") is None:
                    # Rokoko Studio Live v2/v3 reports ARKit face blendshapes on 0..100 unless explicitly 0..1.
                    units["rokoko_percent"] = True if any(v > 1.05 for v in raw_vals.values()) else (
                        False if all(0.0 <= v <= 1.0 for v in raw_vals.values()) and any(0.05 < v <= 1.0 for v in raw_vals.values()) else None
                    )
                elif any(v > 1.05 for v in raw_vals.values()):
                    units["rokoko_percent"] = True
                is_percent = True if units.get("rokoko_percent") is None else bool(units["rokoko_percent"])
            else:
                is_percent = any(v > 1.05 for v in raw_vals.values())
            for shape, val in raw_vals.items():
                clamped = _clamp01(val / 100.0 if is_percent else val)
                if clamped is not None:
                    shapes[shape] = clamped

    pose = {}
    if isinstance(body, dict):
        vmc_bones = {}
        for bname, bval in body.items():
            if not isinstance(bval, dict):
                continue
            pos = bval.get("position") or {}
            rot = bval.get("rotation") or {}
            if not isinstance(rot, dict):
                continue
            try:
                qx, qy, qz, qw = float(rot.get("x", 0.0)), float(rot.get("y", 0.0)), float(rot.get("z", 0.0)), float(rot.get("w", 1.0))
                px = float(pos.get("x", 0.0)) if isinstance(pos, dict) else 0.0
                py = float(pos.get("y", 0.0)) if isinstance(pos, dict) else 0.0
                pz = float(pos.get("z", 0.0)) if isinstance(pos, dict) else 0.0
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(v) for v in (px, py, pz, qx, qy, qz, qw)):
                continue
            mapped = _ROKOKO_TO_HUMANOID.get(str(bname), str(bname))
            vmc_bones[mapped] = {"pos": [px, py, pz], "quat_xyzw": [qx, qy, qz, qw]}
        if vmc_bones:
            pose["vmc_bones"] = vmc_bones
            pose["bone_space"] = "world_lh_yup"

    return (shapes or None), pose


def parse_rokoko_json_actors(found, units=None):
    """Parse ALL actors in a Rokoko Studio Live v2/v3 JSON packet -> ``[(actor_id, shapes, pose), ...]``."""
    if not isinstance(found, dict):
        return []
    entries = []
    scene = found.get("scene")
    raw_actors = None
    if isinstance(scene, dict) and isinstance(scene.get("actors"), list):
        raw_actors = [a for a in scene["actors"] if isinstance(a, dict)]
    elif isinstance(found.get("actors"), list):
        raw_actors = [a for a in found["actors"] if isinstance(a, dict)]
    raw_faces = found.get("faces") if isinstance(found.get("faces"), list) else []

    if raw_actors:
        for idx, actor in enumerate(raw_actors):
            aid = str(actor.get("name") or actor.get("id") or f"rokoko_{idx}")
            face = actor.get("face") if isinstance(actor.get("face"), dict) else None
            if face is None and idx < len(raw_faces) and isinstance(raw_faces[idx], dict):
                face = raw_faces[idx].get("blendshapes") or raw_faces[idx].get("face") or raw_faces[idx]
            body = actor.get("body") if isinstance(actor.get("body"), dict) else None
            shapes, pose = _parse_single_rokoko_actor(actor, face, body, units=units)
            if shapes or pose:
                entries.append((aid, shapes, pose))
        return entries

    if raw_faces:
        for idx, fobj in enumerate(raw_faces):
            if not isinstance(fobj, dict):
                continue
            aid = str(fobj.get("name") or fobj.get("id") or f"rokoko_face_{idx}")
            face = fobj.get("blendshapes") or fobj.get("face") or fobj
            shapes, pose = _parse_single_rokoko_actor(None, face, None, units=units)
            if shapes or pose:
                entries.append((aid, shapes, pose))
    return entries


def parse_rokoko_json(found, units=None):
    """Parse a Rokoko Studio Live v2/v3 JSON object into ``(shapes, pose)`` with sticky unit tracking."""
    if not isinstance(found, dict):
        return None, {}
    actor, face, body = _extract_rokoko_actor_and_face(found)
    if actor is None and face is None:
        return None, {}
    return _parse_single_rokoko_actor(actor, face, body, units=units)


def probe_mocap_backends(*, has_vision=False, vision_helper="", has_cv2=False, has_mp=False,
                         has_mp_solutions=None, platform=None, environ=None):
    """Build accurate cross-platform availability catalog of webcam and stream MoCap backends."""
    plat = str(sys.platform if platform is None else platform).lower()
    mp_model = find_mediapipe_landmarker_model(environ=environ, platform=plat)
    osf_cli = find_openseeface_cli(environ=environ, platform=plat)
    mp_solutions_ok = bool(has_mp) if has_mp_solutions is None else bool(has_mp_solutions)
    has_mp_tasks = bool(has_cv2 and has_mp and mp_model)
    has_mp_mesh = bool(has_cv2 and has_mp and mp_solutions_ok)
    has_osf = bool(osf_cli)

    webcam = [
        {
            "id": "browser_companion",
            "label": WEBCAM_BACKENDS_META["browser_companion"]["label"],
            "platforms": ALL_PLATFORMS,
            "available": True,
            "detail": "Ready (127.0.0.1 secure browser context on macOS, Windows & Linux)",
        },
        {
            "id": "mediapipe_tasks",
            "label": WEBCAM_BACKENDS_META["mediapipe_tasks"]["label"],
            "platforms": ALL_PLATFORMS,
            "available": has_mp_tasks,
            "detail": (f"Ready ({Path(mp_model).name})" if has_mp_tasks
                       else "Needs opencv-python, mediapipe, and a face_landmarker.task model"),
        },
        {
            "id": "mediapipe_mesh",
            "label": WEBCAM_BACKENDS_META["mediapipe_mesh"]["label"],
            "platforms": ALL_PLATFORMS,
            "available": has_mp_mesh,
            "detail": ("Ready (OpenCV + MediaPipe FaceMesh)" if has_mp_mesh
                       else "Needs opencv-python + mediapipe with mp.solutions.face_mesh"),
        },
        {
            "id": "openseeface",
            "label": WEBCAM_BACKENDS_META["openseeface"]["label"],
            "platforms": ALL_PLATFORMS,
            "available": has_osf,
            "detail": (f"Ready ({Path(osf_cli).name})" if has_osf
                       else f"Install OpenSeeFace facetracker or stream UDP to port {OPENSEEFACE_PORT}"),
        },
    ]
    if plat == "darwin":
        webcam.append({
            "id": "apple_vision",
            "label": WEBCAM_BACKENDS_META["apple_vision"]["label"],
            "platforms": ("darwin",),
            "available": bool(has_vision),
            "detail": "Ready (macOS optional accelerator)" if has_vision else "Unavailable",
        })

    streams = [
        {"port": port, "name": name, "description": desc, "platforms": ALL_PLATFORMS, "available": True}
        for port, name, desc in STREAM_PRESETS
    ]
    return {
        "platform": plat,
        "browser_companion": True,
        "mediapipe_tasks": has_mp_tasks,
        "mediapipe_mesh": has_mp_mesh,
        "mediapipe_model": mp_model or "",
        "openseeface": has_osf,
        "openseeface_cli": osf_cli or "",
        "webcam_backends": webcam,
        "stream_presets": streams,
    }


def select_webcam_backend(choice, info):
    """Resolve webcam backend strictly: only ``auto`` falls back across backends."""
    c = str(choice or "auto").strip().lower()
    mesh_ok = bool(info.get("mediapipe_mesh") if "mediapipe_mesh" in info else (info.get("opencv") and info.get("mediapipe")))
    if c == "browser_companion":
        return "browser_companion" if info.get("browser_companion", True) else ""
    if c == "apple_vision":
        return "apple_vision" if info.get("apple_vision") else ""
    if c == "mediapipe_tasks":
        return "mediapipe_tasks" if info.get("mediapipe_tasks") else ""
    if c == "mediapipe":
        return "mediapipe_tasks" if info.get("mediapipe_tasks") else ("mediapipe_mesh" if mesh_ok else "")
    if c == "mediapipe_mesh":
        return "mediapipe_mesh" if mesh_ok else ""
    if c == "openseeface":
        return "openseeface" if info.get("openseeface") else ""
    for name, ok in (
        ("mediapipe_tasks", info.get("mediapipe_tasks")),
        ("apple_vision", info.get("apple_vision")),
        ("mediapipe_mesh", mesh_ok),
        ("openseeface", info.get("openseeface")),
        ("browser_companion", info.get("browser_companion", False)),
    ):
        if ok:
            return name
    return ""
