# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live 6-DoF Virtual Camera (VCam) driving Angelo's ``camera_studio`` Physical Camera Rig.

Supports Android WebXR 6-DoF AR, iOS Safari orientation + touch move stick / ChArUco optical 6-DoF,
and OptiTrack NatNet rigid bodies via a parent rig empty with real-time One-Euro smoothing, live
focal-length & DoF focus-distance pulling, clean keyframe baking, and lossless rig removal.
"""

from __future__ import annotations

import json
import time

import numpy as np

from ..solve.filters import LiveOneEuroFilter
from ..solve.quat import ensure_continuity
from .apply import write_fcurve_bulk

VCAM_META_PROP = "angelo_mocap_vcam_v1"


class VCamController:
    """Manages one non-destructive VCam parent-rig session with One-Euro smoothing & recording."""

    def __init__(self):
        self.filter = LiveOneEuroFilter(min_cutoff_hz=2.0, beta=0.4)
        self.recording = False
        self._frames: list[tuple[float, np.ndarray, np.ndarray, float | None, float | None]] = []

    def ensure_vcam_rig(self, scene, cam_obj):
        import bpy

        parent = cam_obj.parent
        if parent is not None and parent.get(VCAM_META_PROP):
            return parent
        rig = bpy.data.objects.new(f"{cam_obj.name}_VCamRig", None)
        rig.empty_display_type = "ARROWS"
        rig.empty_display_size = 0.25
        scene.collection.objects.link(rig)
        rig.location = cam_obj.matrix_world.translation.copy()
        rig.rotation_mode = "QUATERNION"
        rig.rotation_quaternion = cam_obj.matrix_world.to_quaternion()
        orig = {
            "orig_parent": cam_obj.parent.name if cam_obj.parent else None,
            "orig_loc": list(cam_obj.location),
            "orig_rot_mode": str(cam_obj.rotation_mode),
            "orig_rot_euler": list(cam_obj.rotation_euler),
            "orig_rot_quat": list(cam_obj.rotation_quaternion),
        }
        rig[VCAM_META_PROP] = json.dumps(orig)
        cam_obj.parent = rig
        cam_obj.location = (0.0, 0.0, 0.0)
        cam_obj.rotation_mode = "QUATERNION"
        cam_obj.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        return rig

    def apply_pose(
        self,
        scene,
        cam_obj,
        *,
        pos: list[float] | np.ndarray | None = None,
        quat_wxyz: list[float] | np.ndarray | None = None,
        focal_mm: float | None = None,
        focus_m: float | None = None,
        t_sec: float | None = None,
        min_cutoff_hz: float | None = None,
        record_frame: float | None = None,
    ) -> dict:
        from mathutils import Quaternion, Vector

        if min_cutoff_hz is not None:
            self.filter.min_cutoff_hz = max(0.1, float(min_cutoff_hz))
        rig = self.ensure_vcam_rig(scene, cam_obj)
        t = time.monotonic() if t_sec is None else float(t_sec)
        p_sm, q_sm = self.filter.update(pos, quat_wxyz, t)

        if p_sm is not None:
            rig.location = Vector((float(p_sm[0]), float(p_sm[1]), float(p_sm[2])))
        if q_sm is not None:
            rig.rotation_mode = "QUATERNION"
            rig.rotation_quaternion = Quaternion((float(q_sm[0]), float(q_sm[1]), float(q_sm[2]), float(q_sm[3])))
        if focal_mm is not None and cam_obj.data is not None:
            cam_obj.data.lens = max(4.0, min(500.0, float(focal_mm)))
        if focus_m is not None and cam_obj.data is not None:
            cam_obj.data.dof.use_dof = True
            cam_obj.data.dof.focus_distance = max(0.05, float(focus_m))

        if record_frame is not None or self.recording:
            fr = float(scene.frame_current if record_frame is None else record_frame)
            cur_p = np.array((rig.location.x, rig.location.y, rig.location.z), dtype=np.float64)
            cur_q = np.array((
                rig.rotation_quaternion.w,
                rig.rotation_quaternion.x,
                rig.rotation_quaternion.y,
                rig.rotation_quaternion.z,
            ), dtype=np.float64)
            self._frames.append((fr, cur_p, cur_q, focal_mm, focus_m))

        return {
            "camera": cam_obj.name,
            "rig": rig.name,
            "pos": [round(float(rig.location.x), 4), round(float(rig.location.y), 4), round(float(rig.location.z), 4)],
            "lens_mm": round(float(cam_obj.data.lens), 2) if cam_obj.data else None,
            "recorded_frames": len(self._frames),
        }

    def bake(self, scene, cam_obj) -> dict:
        """Bake buffered VCam frames onto ``cam_obj`` (and lens/DoF) via Blender 5.3 ChannelBags."""
        rig = cam_obj.parent if (cam_obj.parent and cam_obj.parent.get(VCAM_META_PROP)) else None
        if not self._frames:
            return {"baked": False, "frames": 0}
        fr = np.array([row[0] for row in self._frames], dtype=np.float64)
        pos = np.stack([row[1] for row in self._frames], axis=0)
        quats = ensure_continuity(np.stack([row[2] for row in self._frames], axis=0))

        target = rig if rig is not None else cam_obj
        target.rotation_mode = "QUATERNION"
        for i in range(3):
            write_fcurve_bulk(target, "location", i, fr, pos[:, i], action_name=f"{cam_obj.name}_VCam")
        for i in range(4):
            write_fcurve_bulk(target, "rotation_quaternion", i, fr, quats[:, i], action_name=f"{cam_obj.name}_VCam")

        focal_pts = [(row[0], float(row[3])) for row in self._frames if row[3] is not None]
        if focal_pts and cam_obj.data is not None:
            ffr = np.array([p[0] for p in focal_pts], dtype=np.float64)
            fval = np.array([p[1] for p in focal_pts], dtype=np.float64)
            write_fcurve_bulk(cam_obj.data, "lens", 0, ffr, fval, action_name=f"{cam_obj.name}_VCamData")

        focus_pts = [(row[0], max(0.05, float(row[4]))) for row in self._frames if row[4] is not None]
        if focus_pts and cam_obj.data is not None:
            cam_obj.data.dof.use_dof = True
            dfr = np.array([p[0] for p in focus_pts], dtype=np.float64)
            dval = np.array([p[1] for p in focus_pts], dtype=np.float64)
            write_fcurve_bulk(cam_obj.data, "dof.focus_distance", 0, dfr, dval, action_name=f"{cam_obj.name}_VCamData")

        n = len(self._frames)
        self._frames = []
        self.recording = False
        return {"baked": True, "camera": cam_obj.name, "frames": n}

    def remove(self, scene, cam_obj) -> dict:
        """Remove VCam parent empty and restore camera's original parent & local transform losslessly."""
        import bpy
        from mathutils import Euler, Quaternion, Vector

        rig = cam_obj.parent
        if rig is None or not rig.get(VCAM_META_PROP):
            return {"removed": False, "camera": cam_obj.name}
        orig = json.loads(str(rig[VCAM_META_PROP]))
        cam_obj.parent = bpy.data.objects.get(orig["orig_parent"]) if orig.get("orig_parent") else None
        cam_obj.location = Vector(orig["orig_loc"])
        cam_obj.rotation_mode = orig["orig_rot_mode"]
        cam_obj.rotation_euler = Euler(orig["orig_rot_euler"])
        cam_obj.rotation_quaternion = Quaternion(orig["orig_rot_quat"])
        bpy.data.objects.remove(rig, do_unlink=True)
        self.filter.reset()
        self._frames = []
        return {"removed": True, "camera": cam_obj.name}


_VCAM = VCamController()


def default_vcam() -> VCamController:
    return _VCAM
