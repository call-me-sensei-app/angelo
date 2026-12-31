# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Live Performance Stage: drives ANY rig (body + hands + face + props) on all 3 OSes.

Threading & headless invariants:
- Network receiver thread NEVER touches ``bpy`` — it decodes packets into canonical ``PoseFrame``
  objects, tees raw bytes into an optional ``.amcap`` file, and updates a latest-wins buffer +
  recording list protected by a lock.
- ``stage.tick(now)`` runs on Blender's main thread (via timer in GUI or direct call in ``-b``
  headless tests) to apply live poses, manage 3-2-1 pre-roll, and bake takes cleanly on stop.
- All sockets and companion servers open strictly through ``CaptureGate``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import socket
import threading
import time

import numpy as np

from ..capture.gate import CaptureGate, default_gate
from ..capture.server import CompanionServer
from ..protocols.capfile import CapFileWriter, read_capfile
from ..protocols.mocopi import MOCOPI_PORT, MocopiDecoder
from ..protocols.natnet import NATNET_DATA_PORT, NatNetDecoder
from ..protocols.types import BASIS_UNITY_LH_YUP, JointTransform, PoseFrame
from ..protocols.vrc_trackers import VRC_OSC_TRACKERS_PORT, VrcTrackerDecoder
from ..protocols.xsens_mvn import XSENS_MVN_PORT, XsensMvnDecoder
from ..solve.ik import solve_trackers_full_body
from ..solve.interact import apply_calibration_offset, compute_calibration_offsets
from ..solve.quat import ensure_continuity, q_conj, q_mul, q_normalize
from .apply import (
    pose_bone_local_quat_to_armature_delta,
    resolve_armature_role_map,
    world_delta_to_pose_bone_local_quat,
    write_armature_action_clip,
    write_face_shape_keys_clip,
    write_fcurve_bulk,
)
from .layers import create_offset_layer
from .vcam import default_vcam

CALIBRATION_PROP = "angelo_mocap_calibration_v1"

PROTOCOL_DEFAULTS = {
    "VMC": 39539,
    "ROKOKO": 14043,
    "XSENS_MVN": XSENS_MVN_PORT,
    "NATNET": NATNET_DATA_PORT,
    "MOCOPI": MOCOPI_PORT,
    "VRC_TRACKERS": VRC_OSC_TRACKERS_PORT,
    "LIVELINK": 11111,
    "OPENSEEFACE": 11573,
    "IFACIALMOCAP": 49983,
    "COMPANION_WEB": 0,
}

# Helpful next-step hints when a live stream receives zero packets (artist UX).
PROTOCOL_NO_DATA_HINTS = {
    "ROKOKO": "Nothing received from Rokoko on port {port}. Turn on Studio Live streaming in Rokoko Studio.",
    "XSENS_MVN": "Nothing received from Xsens MVN on port {port}. Enable Network Streamer (Quaternion / MXTP02) in MVN.",
    "NATNET": "Nothing received from OptiTrack Motive on port {port}. Enable NatNet Broadcast Frame Data in Motive.",
    "MOCOPI": "Nothing received from Sony Mocopi on port {port}. Set target IP and port in the Mocopi app.",
    "VMC": "Nothing received on VMC/OSC port {port}. Enable VMC Protocol Sender in SlimeVR, XR Animator, VSeeFace, or Warudo.",
    "VRC_TRACKERS": "Nothing received on OSC Trackers port {port}. Enable VRChat/OSC Trackers output in SlimeVR Server.",
    "LIVELINK": "Nothing received from Live Link Face on port {port}. Set this computer's LAN IP in Live Link Face.",
    "OPENSEEFACE": "Nothing received from OpenSeeFace on port {port}. Start facetracker targeting this port.",
    "COMPANION_WEB": "Waiting for Browser/Phone Companion. Scan the QR code or open the local URL.",
}


def _pose_dict_to_frame(
    *,
    t_ns: int,
    source: str,
    actor_id: str,
    shapes: dict | None,
    pose: dict | None,
) -> PoseFrame:
    joints: dict[str, JointTransform] = {}
    vmc_bones = (pose or {}).get("vmc_bones") or {}
    for bname, bdata in vmc_bones.items():
        if not isinstance(bdata, dict):
            continue
        qxyzw = bdata.get("quat_xyzw")
        pos = bdata.get("pos")
        if isinstance(qxyzw, (list, tuple)) and len(qxyzw) == 4:
            qx, qy, qz, qw = (float(c) for c in qxyzw)
            p_tup = tuple(float(c) for c in pos[:3]) if isinstance(pos, (list, tuple)) and len(pos) >= 3 else None
            camel = bname[0].lower() + bname[1:] if bname else bname
            joints[camel] = JointTransform(quat_wxyz=(qw, qx, qy, qz), pos=p_tup, conf=1.0)
    space = "world" if str((pose or {}).get("bone_space") or "") == "world_lh_yup" else "local"
    return PoseFrame(
        t_ns=t_ns,
        source=source,
        basis=BASIS_UNITY_LH_YUP,
        scale=1.0,
        space=space,
        actor_id=str(actor_id or "actor_0"),
        joints=joints,
        face=dict(shapes or {}),
        conf=1.0,
    ).to_blender_space()


def decode_protocol_packets(
    protocol: str,
    raw: bytes,
    decoders: dict,
    *,
    t_ns: int | None = None,
    sender_id: str = "",
) -> list[PoseFrame]:
    """Decode one raw UDP datagram into 0..N Blender-space ``PoseFrame`` objects (full multi-person)."""
    proto = str(protocol or "VMC").upper()
    ts = time.monotonic_ns() if t_ns is None else int(t_ns)

    if proto == "XSENS_MVN":
        dec = decoders.setdefault(("xsens", sender_id), XsensMvnDecoder())
        pf = dec.feed(raw, t_ns=ts)
        return [pf.to_blender_space()] if pf is not None else []
    if proto == "NATNET":
        dec = decoders.setdefault(("natnet", sender_id), NatNetDecoder())
        return [pf.to_blender_space() for pf in dec.feed_multi(raw, t_ns=ts)]
    if proto == "MOCOPI":
        dec = decoders.setdefault(("mocopi", sender_id), MocopiDecoder())
        pf = dec.feed(raw, t_ns=ts)
        if pf is None:
            return []
        if sender_id and pf.actor_id == "mocopi_0":
            pf.actor_id = f"mocopi_{sender_id}"
        return [pf.to_blender_space()]
    if proto == "VRC_TRACKERS":
        dec = decoders.setdefault(("vrc", sender_id), VrcTrackerDecoder())
        pf = dec.feed(raw, t_ns=ts)
        if pf is None:
            return []
        if sender_id and pf.actor_id in ("vrc_0", "slimevr_0"):
            pf.actor_id = f"slimevr_{sender_id}"
        return [pf.to_blender_space()]

    # Rokoko v2/v3 multi-actor JSON (plain or built-in LZ4-framed!)
    if proto == "ROKOKO":
        from .... import mocap_backends, mocap_retarget
        units = decoders.setdefault("units", {"percent": None})
        unwrapped = mocap_retarget.unwrap_lz4_packet(raw, units=units)
        if unwrapped:
            try:
                obj = json.loads(unwrapped.decode("utf-8", errors="strict"))
            except (ValueError, UnicodeDecodeError):
                obj = None
            if isinstance(obj, dict):
                actors = mocap_backends.parse_rokoko_json_actors(obj, units=units)
                if actors:
                    return [
                        _pose_dict_to_frame(t_ns=ts, source="rokoko", actor_id=aid, shapes=sh, pose=po)
                        for aid, sh, po in actors
                    ]

    # VMC / LiveLink / OpenSeeFace / iFacialMocap / fallback Rokoko -> face_rig_stream.read_packet_full
    from .... import face_rig_stream
    units = decoders.setdefault("units", {"percent": None})
    fmt, shapes, pose = face_rig_stream.read_packet_full(raw, units=units)
    if not fmt:
        return []
    aid = f"{fmt.lower()}_{sender_id}" if sender_id else f"{fmt.lower()}_0"
    return [_pose_dict_to_frame(t_ns=ts, source=fmt.lower(), actor_id=aid, shapes=shapes, pose=pose)]


def decode_protocol_packet(protocol: str, raw: bytes, decoders: dict, *, t_ns: int | None = None) -> PoseFrame | None:
    """Backward-compatible single-frame wrapper returning the first decoded ``PoseFrame``."""
    frames = decode_protocol_packets(protocol, raw, decoders, t_ns=t_ns)
    return frames[0] if frames else None


class LivePerformanceStage:
    """Manages one cross-platform live MoCap session & take recorder (safe for GUI & headless ``-b``)."""

    def __init__(self, *, gate: CaptureGate | None = None):
        self.gate = default_gate() if gate is None else gate
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._companion: CompanionServer | None = None
        self._cap_writer: CapFileWriter | None = None
        self._decoders: dict = {}

        self.protocol: str = "VMC"
        self.host: str = "127.0.0.1"
        self.port: int = 39539
        self.target_name: str = ""
        self.face_name: str = ""
        self.targets: list[str] = []
        self.face_targets: list[str] = []
        self.actor_targets: dict[str, str] = {}
        self.actor_face_targets: dict[str, str] = {}
        self.record_body: bool = True
        self.record_hands: bool = True
        self.record_face: bool = True
        self.record_audio: bool = False
        self.overdub_layer: bool = False

        self.packets_received: int = 0
        self.frames_decoded: int = 0
        self.last_packet_t: float | None = None
        self.started_at: float | None = None
        self._latest_frame: PoseFrame | None = None
        self._latest_by_actor: dict[str, PoseFrame] = {}
        self._actor_order: list[str] = []
        self._neutral_hips: tuple[float, float, float] | None = None
        self._neutral_hips_by_actor: dict[str, tuple[float, float, float]] = {}
        self._take_counter: int = 0
        self.takes: list[dict] = []

        # Recording state
        self._recording: bool = False
        self._preroll_until: float = 0.0
        self._record_start_t: float = 0.0
        self._record_start_frame: int = 1
        self._recorded_frames: list[PoseFrame] = []
        self._recorded_by_actor: dict[str, list[PoseFrame]] = {}
        self._companion_info: dict = {}
        self._timer_fn = None
        self._last_vcam_pose: dict | None = None
        self.camera_name: str = ""

    @property
    def running(self) -> bool:
        if self._companion is not None and self._companion.running:
            return True
        return self._thread is not None and self._thread.is_alive()

    def _ensure_gui_timer(self) -> None:
        """Register a 60 Hz main-thread Blender timer pump in GUI mode (no-op in headless ``-b``)."""
        try:
            import bpy
            if getattr(bpy.app, "background", True):
                return
            if self._timer_fn is not None and bpy.app.timers.is_registered(self._timer_fn):
                return
            stage_ref = self

            def _pump():
                if not stage_ref.running:
                    stage_ref._timer_fn = None
                    return None
                try:
                    scn = getattr(bpy.context, "scene", None)
                    if scn is not None:
                        stage_ref.tick(scn)
                except Exception:
                    pass
                return 1.0 / 60.0

            self._timer_fn = _pump
            bpy.app.timers.register(_pump, first_interval=1.0 / 60.0)
        except Exception:
            pass

    def _clear_gui_timer(self) -> None:
        fn = self._timer_fn
        self._timer_fn = None
        if fn is None:
            return
        try:
            import bpy
            if bpy.app.timers.is_registered(fn):
                bpy.app.timers.unregister(fn)
        except Exception:
            pass

    def start(
        self,
        *,
        protocol: str = "VMC",
        host: str = "127.0.0.1",
        port: int | None = None,
        target_name: str = "",
        face_name: str = "",
        targets: list[str] | None = None,
        face_targets: list[str] | None = None,
        actor_targets: dict[str, str] | None = None,
        actor_face_targets: dict[str, str] | None = None,
        capfile_path: str | Path | None = None,
        companion_mode: str = "webcam",
        lan_ips: list[str] | None = None,
        camera_name: str = "",
    ) -> dict:
        self.stop()
        proto = str(protocol or "VMC").upper()
        if proto not in PROTOCOL_DEFAULTS:
            raise ValueError(f"Unsupported MoCap protocol: {proto!r}")
        use_port = PROTOCOL_DEFAULTS[proto] if port is None else int(port)

        self.protocol = proto
        self.host = str(host)
        self.targets = [str(t) for t in (targets or []) if t]
        self.face_targets = [str(f) for f in (face_targets or []) if f]
        self.actor_targets = {str(k): str(v) for k, v in (actor_targets or {}).items() if v}
        self.actor_face_targets = {str(k): str(v) for k, v in (actor_face_targets or {}).items() if v}
        self.target_name = str(target_name or (self.targets[0] if self.targets else ""))
        self.face_name = str(face_name or (self.face_targets[0] if self.face_targets else ""))
        self.camera_name = str(camera_name or "")
        self._decoders = {}
        self._latest_frame = None
        self._latest_by_actor = {}
        self._last_vcam_pose = None
        self._actor_order = []
        self._neutral_hips = None
        self._neutral_hips_by_actor = {}
        self.packets_received = 0
        self.frames_decoded = 0
        self.last_packet_t = None
        self.started_at = time.monotonic()
        self._stop.clear()

        if proto == "COMPANION_WEB":
            comp = CompanionServer(
                host=self.host,
                port=use_port,
                lan_ips=lan_ips,
                gate=self.gate,
                mode=companion_mode,
            )
            info = comp.start()
            self._companion = comp
            self._companion_info = info
            self.port = comp.port
            if capfile_path:
                self._cap_writer = CapFileWriter(
                    capfile_path,
                    metadata={
                        "protocol": proto,
                        "target": self.target_name,
                        "targets": self.targets,
                        "actor_targets": self.actor_targets,
                    },
                )
            self._ensure_gui_timer()
            return self.status()

        # Open gated UDP socket FIRST (never leak an empty capfile on GrantDeniedError!)
        self._sock = self.gate.open_udp_socket(self.host, use_port, timeout=0.1)
        self.port = int(self._sock.getsockname()[1])
        if capfile_path:
            self._cap_writer = CapFileWriter(
                capfile_path,
                metadata={
                    "protocol": proto,
                    "target": self.target_name,
                    "targets": self.targets,
                    "actor_targets": self.actor_targets,
                },
            )
        self._thread = threading.Thread(target=self._udp_loop, name=f"angelo-mocap-{proto.lower()}", daemon=True)
        self._thread.start()
        self._ensure_gui_timer()
        return self.status()

    def _ingest_decoded_frames_locked(self, frames: list[PoseFrame], *, now: float) -> None:
        for pf in frames:
            self.frames_decoded += 1
            aid = str(pf.actor_id or "actor_0")
            if aid not in self._actor_order:
                self._actor_order.append(aid)
            self._latest_by_actor[aid] = pf
            self._latest_frame = pf
            if self._recording and now >= self._preroll_until:
                self._recorded_frames.append(pf)
                self._recorded_by_actor.setdefault(aid, []).append(pf)

    def _resolve_actor_target_names(self, actor_id: str) -> tuple[str, str]:
        """Resolve ``(armature_name, face_mesh_name)`` for ``actor_id`` (explicit map -> positional list -> default)."""
        aid = str(actor_id or "actor_0")
        idx = self._actor_order.index(aid) if aid in self._actor_order else 0

        arm_name = self.actor_targets.get(aid, "")
        if not arm_name and idx < len(self.targets):
            arm_name = self.targets[idx]
        if not arm_name and idx == 0:
            arm_name = self.target_name

        face_name = self.actor_face_targets.get(aid, "")
        if not face_name and idx < len(self.face_targets):
            face_name = self.face_targets[idx]
        if not face_name and idx == 0:
            face_name = self.face_name
        return arm_name, face_name

    def _udp_loop(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                raw, addr = sock.recvfrom(65507)
            except socket.timeout:
                continue
            except OSError:
                break
            t_ns = time.monotonic_ns()
            sender = f"{addr[0]}:{addr[1]}"
            if self._cap_writer is not None:
                try:
                    self._cap_writer.write(t_ns, self.protocol, raw, sender=sender)
                except Exception:
                    pass
            frames = decode_protocol_packets(self.protocol, raw, self._decoders, t_ns=t_ns, sender_id=sender)
            now = time.monotonic()
            with self._lock:
                self.packets_received += 1
                self.last_packet_t = now
                if frames:
                    self._ingest_decoded_frames_locked(frames, now=now)

    def start_recording(
        self,
        *,
        start_frame: int = 1,
        preroll_s: float = 0.0,
        overdub_layer: bool = False,
        record_body: bool = True,
        record_hands: bool = True,
        record_face: bool = True,
        record_audio: bool = False,
    ) -> dict:
        now = time.monotonic()
        with self._lock:
            self._recording = True
            self._preroll_until = now + max(0.0, float(preroll_s))
            self._record_start_t = self._preroll_until
            self._record_start_frame = int(start_frame)
            self._recorded_frames = []
            self._recorded_by_actor = {}
            self.overdub_layer = bool(overdub_layer)
            self.record_body = bool(record_body)
            self.record_hands = bool(record_hands)
            self.record_face = bool(record_face)
            self.record_audio = bool(record_audio)
        return self.status()

    def tick(self, scene, *, now: float | None = None) -> dict:
        """Main-thread tick (callable directly in headless ``-b`` tests) applying latest frames to ALL bound rigs & VCam."""
        t_now = time.monotonic() if now is None else float(now)
        vcam_applied = False
        if self._companion is not None and self._companion.running:
            raw_frames = self._companion.drain_poses()
            if raw_frames:
                frames = [pf.to_blender_space() for pf in raw_frames]
                with self._lock:
                    self.packets_received += len(frames)
                    self.last_packet_t = t_now
                    self._ingest_decoded_frames_locked(frames, now=t_now)
            vpose = self._companion.latest_vcam()
            if vpose is not None and vpose != self._last_vcam_pose and scene is not None:
                self._last_vcam_pose = dict(vpose)
                cam_obj = (
                    scene.objects.get(self.camera_name) if self.camera_name else None
                ) or getattr(scene, "camera", None)
                if cam_obj is None:
                    cam_obj = next((o for o in scene.objects if getattr(o, "type", "") == "CAMERA"), None)
                if cam_obj is not None and getattr(cam_obj, "type", "") == "CAMERA":
                    default_vcam().apply_pose(
                        scene,
                        cam_obj,
                        pos=vpose.get("pos"),
                        quat_wxyz=vpose.get("quat_wxyz"),
                        focal_mm=vpose.get("focal_mm"),
                        focus_m=vpose.get("focus_m"),
                        t_sec=t_now,
                    )
                    vcam_applied = True

        with self._lock:
            latest_map = dict(self._latest_by_actor)
        if not latest_map or scene is None:
            return {"applied": bool(vcam_applied), "vcam_applied": vcam_applied, "frames_decoded": self.frames_decoded, "actors_applied": []}

        total_bones = 0
        total_shapes = 0
        actors_applied: list[dict] = []
        for aid, pf in latest_map.items():
            arm_name, face_name = self._resolve_actor_target_names(aid)
            arm = scene.objects.get(arm_name) if arm_name else None
            face_obj = scene.objects.get(face_name) if face_name else None
            applied_bones = 0
            applied_shapes = 0

            if arm is not None and arm.type == "ARMATURE":
                applied_bones = self._apply_pose_frame_to_armature(arm, pf)
            if face_obj is not None and face_obj.type == "MESH" and pf.face:
                sk = getattr(face_obj.data, "shape_keys", None)
                if sk is not None:
                    for sname, sval in pf.face.items():
                        kb = sk.key_blocks.get(sname)
                        if kb is not None:
                            kb.value = max(0.0, min(1.0, float(sval)))
                            applied_shapes += 1

            total_bones += applied_bones
            total_shapes += applied_shapes
            if applied_bones or applied_shapes:
                actors_applied.append({
                    "actor_id": aid,
                    "target": arm_name or None,
                    "bones": applied_bones,
                    "shapes": applied_shapes,
                })

        return {
            "applied": bool(total_bones or total_shapes or vcam_applied),
            "vcam_applied": vcam_applied,
            "bones": total_bones,
            "shapes": total_shapes,
            "actors_applied": actors_applied,
        }

    def _load_calibration(self, arm_obj) -> dict[str, tuple[float, float, float, float]]:
        raw = arm_obj.get(CALIBRATION_PROP)
        if not raw:
            return {}
        try:
            doc = json.loads(str(raw))
            return {k: tuple(float(c) for c in v) for k, v in (doc.get("offsets") or {}).items() if len(v) == 4}
        except Exception:
            return {}

    def _apply_pose_frame_to_armature(self, arm_obj, pf: PoseFrame) -> int:
        from mathutils import Quaternion, Vector

        role_map = resolve_armature_role_map(arm_obj)
        cal = self._load_calibration(arm_obj)
        joints_to_apply = dict(pf.joints)

        # Solve SlimeVR / VRChat 6-DoF trackers -> full-body joints via analytical + FABRIK IK
        if pf.trackers and not joints_to_apply:
            rest_joints = {}
            for role, bname in role_map.items():
                bone = arm_obj.data.bones.get(bname)
                if bone is not None:
                    h = arm_obj.matrix_world @ bone.head_local
                    rest_joints[role] = np.array((h.x, h.y, h.z), dtype=np.float64)
            tracker_in = {
                r: (
                    np.array(jt.pos, dtype=np.float64) if jt.pos is not None else None,
                    np.array(jt.quat_wxyz, dtype=np.float64),
                )
                for r, jt in pf.trackers.items()
            }
            solved = solve_trackers_full_body(rest_joints, tracker_in)
            for role, (pos_3, q_4) in solved.items():
                joints_to_apply[role] = JointTransform(
                    quat_wxyz=tuple(float(c) for c in q_4),
                    pos=tuple(float(c) for c in pos_3),
                )

        # Convert world-space bone rotations to parent-local deltas before PoseBone application
        from ....mocap_retarget import HUMANOID_PARENT, world_to_local_armature_quats
        raw_quats = {r: jt.quat_wxyz for r, jt in joints_to_apply.items()}
        if pf.space == "world":
            local_quats = world_to_local_armature_quats(raw_quats)
        else:
            local_quats = raw_quats

        applied = 0
        for role, q_arm in local_quats.items():
            bname = role_map.get(role)
            if not bname:
                continue
            pb = arm_obj.pose.bones.get(bname)
            if pb is None:
                continue
            q_val = np.asarray(q_arm, dtype=np.float64)
            if role in cal:
                q_val = apply_calibration_offset(q_val, cal[role])
            q_local = world_delta_to_pose_bone_local_quat(pb, q_val)
            pb.rotation_mode = "QUATERNION"
            pb.rotation_quaternion = Quaternion((float(q_local[0]), float(q_local[1]), float(q_local[2]), float(q_local[3])))
            jt = joints_to_apply.get(role)
            if role == "hips" and jt is not None and jt.pos is not None:
                aid = str(pf.actor_id or "actor_0")
                neutral = self._neutral_hips_by_actor.get(aid)
                if neutral is None:
                    neutral = jt.pos
                    self._neutral_hips_by_actor[aid] = neutral
                    if self._neutral_hips is None:
                        self._neutral_hips = neutral
                dx = jt.pos[0] - neutral[0]
                dy = jt.pos[1] - neutral[1]
                dz = jt.pos[2] - neutral[2]
                if max(abs(dx), abs(dy), abs(dz)) < 10.0:
                    pb.location = (arm_obj.matrix_world @ pb.bone.matrix_local).to_3x3().inverted() @ Vector((dx, dy, dz))
            applied += 1
        return applied

    def _bake_single_actor(
        self,
        scene,
        actor_id: str,
        recorded: list[PoseFrame],
        *,
        t0_ns: int,
        start_f: int,
        fps: float,
        take_name: str,
        overdub: bool,
    ) -> dict:
        frame_times = np.array(
            [start_f + ((pf.t_ns - t0_ns) * 1e-9) * fps for pf in recorded],
            dtype=np.float64,
        )
        for i in range(1, len(frame_times)):
            if frame_times[i] <= frame_times[i - 1]:
                frame_times[i] = frame_times[i - 1] + 0.001

        arm_name, face_name = self._resolve_actor_target_names(actor_id)
        arm = scene.objects.get(arm_name) if (scene is not None and arm_name) else None
        face_obj = scene.objects.get(face_name) if (scene is not None and face_name) else None
        action_name = f"{arm.name}_{take_name.replace(' ', '_')}" if arm is not None else f"{actor_id}_{take_name.replace(' ', '_')}"

        bones_written = 0
        shapes_written = 0
        if arm is not None and arm.type == "ARMATURE":
            if overdub and getattr(arm, "animation_data", None) and arm.animation_data.action is not None:
                create_offset_layer(arm, layer_name=take_name.replace(" ", "_"))
            role_map = resolve_armature_role_map(arm)
            cal = self._load_calibration(arm)
            bone_quats: dict[str, list[tuple[float, np.ndarray]]] = {}
            bone_locs: dict[str, list[tuple[float, np.ndarray]]] = {}
            hips_neutral = None

            from ....mocap_retarget import world_to_local_armature_quats
            for fi_idx, pf in enumerate(recorded):
                ft = float(frame_times[fi_idx])
                jts = dict(pf.joints)
                if pf.trackers and not jts:
                    rest_j = {
                        r: np.array(tuple(arm.matrix_world @ arm.data.bones[bn].head_local), dtype=np.float64)
                        for r, bn in role_map.items() if bn in arm.data.bones
                    }
                    t_in = {
                        r: (np.array(jt.pos, dtype=np.float64) if jt.pos is not None else None, np.array(jt.quat_wxyz, dtype=np.float64))
                        for r, jt in pf.trackers.items()
                    }
                    for r, (p3, q4) in solve_trackers_full_body(rest_j, t_in).items():
                        jts[r] = JointTransform(quat_wxyz=tuple(float(c) for c in q4), pos=tuple(float(c) for c in p3))

                raw_q = {r: jt.quat_wxyz for r, jt in jts.items()}
                loc_q = world_to_local_armature_quats(raw_q) if pf.space == "world" else raw_q
                for role, q_arm in loc_q.items():
                    is_finger = any(f in role for f in ("Thumb", "Index", "Middle", "Ring", "Little"))
                    if is_finger and not self.record_hands:
                        continue
                    if (not is_finger) and not self.record_body:
                        continue
                    bname = role_map.get(role)
                    if not bname or bname not in arm.pose.bones:
                        continue
                    pb = arm.pose.bones[bname]
                    qv = np.asarray(q_arm, dtype=np.float64)
                    if role in cal:
                        qv = apply_calibration_offset(qv, cal[role])
                    ql = world_delta_to_pose_bone_local_quat(pb, qv)
                    bone_quats.setdefault(bname, []).append((ft, ql))
                    if role == "hips" and jts[role].pos is not None:
                        if hips_neutral is None:
                            hips_neutral = jts[role].pos
                        p_delta = np.array((
                            jts[role].pos[0] - hips_neutral[0],
                            jts[role].pos[1] - hips_neutral[1],
                            jts[role].pos[2] - hips_neutral[2],
                        ), dtype=np.float64)
                        mat_inv = np.array((arm.matrix_world @ pb.bone.matrix_local).to_3x3().inverted(), dtype=np.float64)
                        bone_locs.setdefault(bname, []).append((ft, mat_inv @ p_delta))

            if bone_quats or bone_locs:
                import bpy
                if not overdub:
                    ad = arm.animation_data or arm.animation_data_create()
                    act = bpy.data.actions.new(name=action_name)
                    ad.action = act
                    ad.action_slot = act.slots.new(id_type="OBJECT", name=arm.name)
                else:
                    from ..._shared.fcurve_io import ensure_channelbag
                    act, _sl, _bg = ensure_channelbag(arm, action_name=action_name)
                for bname, pairs in bone_quats.items():
                    pb = arm.pose.bones.get(bname)
                    if pb is None or not pairs:
                        continue
                    pb.rotation_mode = "QUATERNION"
                    ts_b = np.array([p[0] for p in pairs], dtype=np.float64)
                    qc = ensure_continuity(np.stack([p[1] for p in pairs], axis=0))
                    dp = f'pose.bones["{bname}"].rotation_quaternion'
                    for idx_c in range(4):
                        write_fcurve_bulk(arm, dp, idx_c, ts_b, qc[:, idx_c], action_name=act.name)
                    bones_written += 1
                for bname, pairs in bone_locs.items():
                    if bname not in arm.pose.bones or not pairs:
                        continue
                    ts_b = np.array([p[0] for p in pairs], dtype=np.float64)
                    la = np.stack([p[1] for p in pairs], axis=0)
                    dp = f'pose.bones["{bname}"].location'
                    for idx_c in range(3):
                        write_fcurve_bulk(arm, dp, idx_c, ts_b, la[:, idx_c], action_name=act.name)

        if face_obj is not None and self.record_face:
            face_rows = [pf.face for pf in recorded]
            if any(face_rows):
                smooth_preset = str(getattr(self, "face_smoothing", "ADAPTIVE") or "ADAPTIVE").upper()
                if smooth_preset != "NONE" and len(face_rows) >= 3:
                    from ..solve.face_smooth import stabilize_face_curves
                    all_names = sorted({k for row in face_rows for k in (row or {}).keys()})
                    if all_names:
                        raw_map = {
                            nm: np.array([float((row or {}).get(nm, 0.0)) for row in face_rows], dtype=np.float64)
                            for nm in all_names
                        }
                        dt_med = float(np.median(np.diff(frame_times))) if len(frame_times) > 1 else 1.0
                        scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
                        eff_fps = scene_fps / max(0.05, dt_med)
                        clean_map, _fstats = stabilize_face_curves(raw_map, fps=eff_fps, preset=smooth_preset, strength=1.0)
                        face_rows = [
                            {nm: float(clean_map[nm][i]) for nm in all_names}
                            for i in range(len(face_rows))
                        ]
                shapes_written = write_face_shape_keys_clip(face_obj, frame_times, face_rows, action_name=f"{action_name}_Face")

        return {
            "actor_id": actor_id,
            "target": arm.name if arm is not None else None,
            "action": action_name if (bones_written or shapes_written) else None,
            "frames": len(recorded),
            "bones": bones_written,
            "shapes": shapes_written,
            "frame_start": round(float(frame_times[0]), 2),
            "frame_end": round(float(frame_times[-1]), 2),
        }

    def stop_recording_and_bake(self, scene) -> dict:
        """Stop recording and bake buffered ``PoseFrame`` samples onto ALL bound armatures/faces by timestamp."""
        with self._lock:
            self._recording = False
            recorded_all = list(self._recorded_frames)
            recorded_map = {aid: list(seq) for aid, seq in self._recorded_by_actor.items() if seq}
            self._recorded_frames = []
            self._recorded_by_actor = {}
            start_f = self._record_start_frame
            overdub = self.overdub_layer

        if not recorded_all:
            return {"baked": False, "frames": 0, "reason": "No frames captured during recording"}
        if not recorded_map:
            recorded_map = {str(recorded_all[0].actor_id or "actor_0"): recorded_all}

        self._take_counter += 1
        take_name = f"Take {self._take_counter:02d}"
        fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base)) if scene is not None else 30.0
        t0_ns = min(seq[0].t_ns for seq in recorded_map.values())

        per_actor = [
            self._bake_single_actor(scene, aid, seq, t0_ns=t0_ns, start_f=start_f, fps=fps, take_name=take_name, overdub=overdub)
            for aid, seq in recorded_map.items()
        ]
        primary = per_actor[0]
        take_rec = {
            "take": take_name,
            "action": primary["action"],
            "frames": int(sum(a["frames"] for a in per_actor)) if len(per_actor) == 1 else int(primary["frames"]),
            "total_frames": int(len(recorded_all)),
            "bones": int(sum(a["bones"] for a in per_actor)),
            "shapes": int(sum(a["shapes"] for a in per_actor)),
            "frame_start": primary["frame_start"],
            "frame_end": max(a["frame_end"] for a in per_actor),
            "actors": per_actor,
        }
        self.takes.append(take_rec)
        return {"baked": True, **take_rec}

    def replay_capfile(
        self,
        scene,
        capfile_path: str | Path,
        *,
        target_name: str = "",
        targets: list[str] | None = None,
        actor_targets: dict[str, str] | None = None,
        start_frame: int = 1,
    ) -> dict:
        """Deterministically replay a recorded single- or multi-person ``.amcap`` file through the exact live decoder & bake."""
        meta, packets = read_capfile(capfile_path)
        if not packets:
            raise ValueError(f"Capfile '{capfile_path}' contains zero packets")
        proto = str(meta.get("protocol") or packets[0].protocol or "VMC").upper()
        self.protocol = proto
        self.targets = [str(t) for t in (targets if targets is not None else (meta.get("targets") or [])) if t]
        self.actor_targets = {str(k): str(v) for k, v in (actor_targets if actor_targets is not None else (meta.get("actor_targets") or {})).items() if v}
        self.target_name = str(target_name or (self.targets[0] if self.targets else meta.get("target") or self.target_name))
        self._actor_order = []
        decoders: dict = {}
        decoded: list[PoseFrame] = []
        by_actor: dict[str, list[PoseFrame]] = {}
        for pkt in packets:
            frames = decode_protocol_packets(pkt.protocol or proto, pkt.payload, decoders, t_ns=pkt.t_ns, sender_id=pkt.sender)
            for pf in frames:
                aid = str(pf.actor_id or "actor_0")
                if aid not in self._actor_order:
                    self._actor_order.append(aid)
                decoded.append(pf)
                by_actor.setdefault(aid, []).append(pf)
        if not decoded:
            raise ValueError(f"No valid frames decoded from capfile '{capfile_path}' (protocol={proto})")
        with self._lock:
            self._recording = True
            self._record_start_frame = int(start_frame)
            self._recorded_frames = decoded
            self._recorded_by_actor = by_actor
            self._latest_by_actor = {aid: seq[-1] for aid, seq in by_actor.items()}
            self._latest_frame = decoded[-1]
        res = self.stop_recording_and_bake(scene)
        res["protocol"] = proto
        res["packets_replayed"] = len(packets)
        return res

    def calibrate_armature(self, arm_obj, *, pose_type: str = "T_POSE", reset: bool = False, actor_id: str | None = None) -> dict:
        """Save or reset per-bone T-pose/A-pose calibration offsets on ``arm_obj`` (actor-aware)."""
        if reset:
            if CALIBRATION_PROP in arm_obj:
                del arm_obj[CALIBRATION_PROP]
            return {"calibrated": False, "reset": True, "bones": 0}

        role_map = resolve_armature_role_map(arm_obj)
        with self._lock:
            pf = None
            if actor_id and actor_id in self._latest_by_actor:
                pf = self._latest_by_actor[actor_id]
            else:
                for aid, frame in self._latest_by_actor.items():
                    if self._resolve_actor_target_names(aid)[0] == arm_obj.name:
                        pf = frame
                        break
            if pf is None:
                pf = self._latest_frame
        from ....mocap_retarget import world_to_local_armature_quats
        src_map: dict[str, tuple[float, float, float, float]] = {}
        if pf is not None and pf.joints:
            raw_q = {r: jt.quat_wxyz for r, jt in pf.joints.items()}
            src_map = world_to_local_armature_quats(raw_q) if pf.space == "world" else raw_q

        src_quats: dict[str, np.ndarray] = {}
        tgt_quats: dict[str, np.ndarray] = {}
        ident = np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64)
        for role, bname in role_map.items():
            pb = arm_obj.pose.bones.get(bname)
            if pb is None:
                continue
            # Target rest pose corresponds to identity armature-space delta (zero offset from rest!)
            tgt_quats[role] = ident
            if role in src_map:
                src_quats[role] = np.array(src_map[role], dtype=np.float64)
            else:
                q_loc = pb.rotation_quaternion if pb.rotation_mode == "QUATERNION" else pb.rotation_euler.to_quaternion()
                src_quats[role] = pose_bone_local_quat_to_armature_delta(
                    pb, np.array((float(q_loc.w), float(q_loc.x), float(q_loc.y), float(q_loc.z)), dtype=np.float64),
                )

        offsets = compute_calibration_offsets(src_quats, tgt_quats)
        arm_obj[CALIBRATION_PROP] = json.dumps({"pose_type": str(pose_type), "offsets": offsets}, separators=(",", ":"))
        return {"calibrated": True, "pose_type": str(pose_type), "bones": len(offsets)}

    def stop(self) -> dict:
        self._stop.set()
        self._clear_gui_timer()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._companion is not None:
            self._companion.stop()
            self._companion = None
        cap_summary = None
        if self._cap_writer is not None:
            cap_summary = self._cap_writer.close()
            self._cap_writer = None
        return {"stopped": True, "capfile": cap_summary}

    def status(self) -> dict:
        now = time.monotonic()
        with self._lock:
            pkt_cnt = self.packets_received
            fr_cnt = self.frames_decoded
            rec = self._recording
            preroll_rem = max(0.0, self._preroll_until - now) if rec else 0.0
            last_age = (now - self.last_packet_t) if self.last_packet_t is not None else None
            actors_seen = list(self._actor_order)
        hint = ""
        if self.running and pkt_cnt == 0:
            tpl = PROTOCOL_NO_DATA_HINTS.get(self.protocol, "Waiting for incoming packets on port {port}.")
            hint = tpl.format(port=self.port)
        out = {
            "running": self.running,
            "protocol": self.protocol,
            "host": self.host,
            "port": self.port,
            "target": self.target_name,
            "targets": list(self.targets),
            "actor_targets": dict(self.actor_targets),
            "actors_seen": actors_seen,
            "face": self.face_name,
            "packets": pkt_cnt,
            "frames_decoded": fr_cnt,
            "last_packet_age_s": round(last_age, 2) if last_age is not None else None,
            "recording": rec,
            "preroll_remaining_s": round(preroll_rem, 2),
            "takes": list(self.takes[-8:]),
            "hint": hint,
        }
        if self._companion_info and self._companion is not None and self._companion.running:
            out["companion"] = {
                "url": self._companion_info.get("url"),
                "scheme": self._companion_info.get("scheme"),
                "tls_active": self._companion_info.get("tls_active"),
                "tls_notice": self._companion_info.get("tls_notice"),
            }
        return out


_STAGE = LivePerformanceStage()
_VCAM_STAGE = LivePerformanceStage()


def default_stage() -> LivePerformanceStage:
    return _STAGE


def default_vcam_stage() -> LivePerformanceStage:
    """Dedicated live companion stage for Phone VCam so starting VCam never stops active Body MoCap."""
    return _VCAM_STAGE
