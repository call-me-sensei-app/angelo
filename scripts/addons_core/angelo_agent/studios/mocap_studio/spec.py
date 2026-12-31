# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified spec, schemas, grant metadata and per-op help for ``mocap_studio_ops`` (NO_NUMPY_OK).

Single compact action tool keeping deferred MCP discovery well within budget while exposing full
per-operation schemas via ``operation="HELP"``.
"""

from __future__ import annotations

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

MOCAP_STUDIO_OPS = (
    "HELP",
    "STATUS",
    "IMPORT",
    "VIDEO",
    "PHOTO_TO_POSE",
    "TRIANGULATE",
    "RETARGET",
    "CALIBRATE",
    "CLEAN",
    "CONTACTS",
    "BALANCE",
    "PROPS",
    "INTERACT",
    "LOOP",
    "MIRROR",
    "LAYER",
    "VCAM",
    "BATCH",
    "JOB",
    "LIVE",
)

MOCAP_READ_ONLY_OPS = frozenset({"HELP", "STATUS"})

# Typed grant classes enforced by capture/gate.py (AI agents never mint these silently).
GRANT_CLASSES = frozenset({
    "camera",
    "udp_listen",
    "lan_server",
    "external_process",
    "model_download",
    "remote_upload",
})

LIVE_ACTIONS = ("STATUS", "REQUEST", "START", "STOP", "RECORD_START", "RECORD_STOP", "TICK", "REPLAY_CAPFILE")
IMPORT_FORMATS = ("AUTO", "C3D", "BVH", "FBX", "AMCAP", "KEYPOINTS_JSON")
CLEAN_MODES = ("CHECK", "FIX", "ONE_EURO", "SAVGOL", "POP_REPAIR", "UNWRAP", "FACE_ADAPTIVE", "REVERT_FACE")
CONTACT_MODES = ("DETECT", "PIN", "CLEAR", "EXPORT_STRIPS")
VCAM_MODES = ("STATUS", "REQUEST", "START", "STOP", "APPLY_FRAME", "BAKE", "REMOVE")
LAYER_MODES = ("CREATE_OFFSET", "BAKE_OFFSET", "TOGGLE_OFFSET", "LIST")
VIDEO_BACKENDS = ("AUTO", "MEDIAPIPE_HOLISTIC", "RTMW3D_ONNX", "KEYPOINTS_JSON", "ANGELO_SERVER")


def validate_video_args(args: dict, *, max_frames_limit: int = 3600) -> tuple[str, str, str] | None:
    """Validate ``VIDEO`` operation ``args`` keys and ``max_frames``; returns ``(code, message, field)`` or ``None``."""
    import difflib

    unknown_keys = sorted(set((args or {}).keys()) - VIDEO_ALLOWED_ARGS)
    if unknown_keys:
        hints = []
        for uk in unknown_keys[:4]:
            near = difflib.get_close_matches(uk, sorted(VIDEO_ALLOWED_ARGS), n=2, cutoff=0.5)
            hints.append(f"{uk!r}" + (f" (did you mean {near[0]!r}?)" if near else ""))
        return (
            "VALIDATION",
            f"Unknown VIDEO args key(s): {', '.join(hints)}. Call operation='HELP' for valid VIDEO args.",
            "args",
        )
    if (args or {}).get("max_frames") is not None:
        try:
            mf_val = int(args["max_frames"])
        except (TypeError, ValueError):
            return ("VALIDATION", f"args.max_frames must be an integer in [2, {max_frames_limit}].", "args.max_frames")
        if mf_val < 2 or mf_val > max_frames_limit:
            return ("VALIDATION", f"args.max_frames={mf_val} must be in [2, {max_frames_limit}].", "args.max_frames")
    return None

# Per-operation detailed help metadata served on-demand by operation="HELP" (never bloats deferred MCP schema).
MOCAP_OP_HELP = {
    "HELP": {
        "summary": "Return schema, defaults, grant class and examples for a mocap_studio_ops operation.",
        "grant": None,
        "args": {"topic": "Optional operation name from MOCAP_STUDIO_OPS"},
    },
    "STATUS": {
        "summary": "Probe 3-OS webcam/companion availability, live stream state, active takes, hardware protocols and grant status.",
        "grant": None,
        "args": {},
    },
    "IMPORT": {
        "summary": "Import C3D optical markers (Intel/DEC/SGI + gap-fill + skeleton solve), raw .amcap packet capture, BVH/FBX or 3D keypoints JSON.",
        "grant": None,
        "args": {
            "filepath": "Source file path (.c3d, .amcap, .bvh, .fbx, .json)",
            "format": "AUTO | C3D | BVH | FBX | AMCAP | KEYPOINTS_JSON",
            "target": "Optional primary target armature to retarget/solve onto",
            "targets": "Optional ordered list of armatures [ArmA, ArmB, ...] for multi-person C3D/AMCAP/JSON",
            "actor_targets": "Optional {actor_id: armature_name} mapping for multi-person C3D/AMCAP/JSON",
            "gap_fill": "bool (default True): cubic + rigid-body Kabsch optical marker gap-filling",
            "max_gap_s": "float (default 0.5): max optical gap in seconds to inpaint",
            "solve_skeleton": "bool (default True): solve C3D markers to armature bones (splits ActorA:/ActorB: prefixes)",
        },
    },
    "VIDEO": {
        "summary": "Commercial-safe monocular video -> full body + 42 hand joints + GLR-Small 729-pt OpenXR 68/gaze/tongue + speech-gated audio lip-sync fusion -> optional green GNM Body preview -> retarget onto any VRM/Rigify character + deterministic VRM SpringBone bake.",
        "grant": "model_download (user click) to install optional Apache-2.0 video_capture/gnm_body packs; remote_upload only when backend=ANGELO_SERVER; local keypoints JSON needs no grant",
        "args": {
            "filepath": "Video path (.mp4/.mov/.mkv/.webm) or pre-extracted multi-actor keypoints JSON",
            "target": "Primary target armature name (optional when gnm_preview=True and GNM Body pack is installed)",
            "targets": "Optional list of target armatures [ArmA, ArmB, ...] for multi-person video",
            "actor_targets": "Optional {actor_id: armature_name} map for multi-person assignment",
            "face_mesh": "Optional primary face mesh name",
            "face_meshes": "Optional list of face meshes matching targets[]",
            "actor_face_targets": "Optional {actor_id: face_mesh_name} map for multi-person face routing",
            "backend": "AUTO | MEDIAPIPE_HOLISTIC | KEYPOINTS_JSON | ANGELO_SERVER",
            "include_hands": "bool (default True)",
            "include_face": "bool (default True): runs GLR-Small 729-pt OpenXR-68/gaze/tongue when installed",
            "face_smoothing": "ADAPTIVE (default, blink-safe zero-phase) | LIGHT | STRONG | NONE",
            "face_smoothing_strength": "float (0.0..1.0, default 1.0)",
            "include_audio_lipsync": "bool (default True): speech-gated convex Audaspace/WAV mouth fusion (tongue stays visual-only)",
            "gnm_preview": "bool (default False): spawn green GNM Body preview mannequin driven alongside target",
            "finish": "Optional list from ['CLEAN', 'CONTACTS', 'BALANCE', 'SPRINGS'] (deterministic VRM SpringBone bake)",
            "root_motion": "KEEP | IN_PLACE | ROOT (default KEEP)",
            "limbs": "FK | IK (default FK)",
            "plant_feet": "bool (default True)",
            "start_frame": "Optional int (defaults to scene playhead at submit time)",
            "actor_height_m": "Optional float (meters; estimated from video landmarks when omitted)",
            "max_frames": "int (2..3600, default 3600): safety cap on decoded video frames",
            "max_actors": "int (1..6, default 2)",
            "timeout_s": "float (default 600.0): job budget / worker timeout in seconds",
            "minutes": "Optional float: explicit job time budget in minutes",
            "queue": "bool (default False): queue behind an active job instead of refusing",
            "surface_objects": "Optional list of floor/prop mesh names for CONTACTS finish pass",
            "use_retarget": "bool (default False): force clip-retarget pipeline on blender_space keypoints JSON",
        },
    },
    "PHOTO_TO_POSE": {
        "summary": "Lift a single still image (.png/.jpg/.webp, or single-frame keypoints .json) into an editable 3D body + 42-joint hand pose on any humanoid rig (or auto-spawned studio mannequin) with automatic floor grounding and biomechanical quality check.",
        "grant": "model_download (user click) for Apache-2.0 video_capture pack on real photos; local keypoints JSON needs no pack",
        "args": {
            "filepath": "Still photo path (.png/.jpg/.jpeg/.webp) or single-frame keypoints .json",
            "target": "Optional primary target armature name (auto-selects active/first rig or spawns mannequin when spawn_mannequin=True)",
            "targets": "Optional list of armatures [ArmA, ArmB] for multi-person photos",
            "include_hands": "bool (default True): lift 42-joint left/right hands from wrist crops",
            "lock_ground": "bool (default True): snap lowest evaluated mesh/foot contact cleanly to ground_z",
            "ground_z": "float (default 0.0): floor plane Z height in meters",
            "enforce_limits": "bool (default True): clamp lifted joints to AAOS anatomical ROM (no backward knees/elbows)",
            "avoid_collisions": "bool (default True): push arms/limbs cleanly out of target character's deformed mesh & partner bodies",
            "install_constraints": "bool (default True): install live toggleable Angelo_PoseROM LIMIT_ROTATION constraints",
            "spawn_mannequin": "bool (default False): spawn a full-body sculpted Reference Studio mannequin if no armature target exists",
            "max_actors": "int (1..6, default 2)",
            "keyframe": "bool (default False): insert keyframes at current scene frame",
        },
    },
    "TRIANGULATE": {
        "summary": "Self-calibrating multi-camera multi-person Test-Time Optimization (TTO): unlabeled cross-view epipolar association + 3D tracking, Schur-complement GNC/Tukey bundle adjustment, per-camera window quarantine & sync-offset recovery, O(F) block-pentadiagonal smoothing, and 14-capsule anti-interpenetration.",
        "grant": None,
        "args": {
            "session_path": "Path to multi-camera JSON bundle (cameras + unlabeled detections_by_frame, multi-person actors[], or single-actor tracks[])",
            "target": "Optional primary target armature name",
            "targets": "Optional list of target armatures [ArmA, ArmB, ...] for multi-person triangulation",
            "actor_targets": "Optional {actor_id: armature_name} mapping (canonical IDs A1, A2, ... or session actor IDs)",
            "trust": "high (1 deg/3 cm) | medium (5 deg/15 cm, default) | low (15 deg/50 cm) extrinsic prior trust",
            "smoothing": "tight | balanced (default) | smooth physical acceleration preset",
            "diagnose": "bool (default False): run S0-S4 calibration/quarantine diagnostics read-only without modifying scene",
            "actor_height_m": "Optional float (m) or {actor_id: m} map: metric similarity scale about anchor camera",
            "contact_anchors": "Optional list of {actor_a, actor_b, capsule_a?, capsule_b?, frames?} exempted from interpenetration push",
            "refine_extrinsics": "bool (default True): run Schur-LM self-calibration BA",
            "detect_sync": "bool (default True): detect and correct per-camera frame/subframe sync lag",
            "resolve_interpenetration": "bool (default True): multi-person 14-capsule PBD with reprojection veto",
            "min_ray_angle_deg": "float (default 5.0)",
            "enforce_bone_lengths": "bool (default True)",
            "max_actors": "int (1..8, default 6)",
            "time_budget_s": "float (default 3.0)",
            "seed": "int (default 0)",
        },
    },
    "RETARGET": {
        "summary": "Role-based mocap retargeting with optional T/A-pose calibration, root motion mode and scene-surface foot planting.",
        "grant": None,
        "args": {
            "source": "Source armature name",
            "target": "Target armature name",
            "root_motion": "KEEP | IN_PLACE | ROOT",
            "limbs": "FK | IK",
            "plant_feet": "bool (default True)",
            "surface_objects": "Optional list of mesh names for multi-surface foot planting",
            "preserve_raw_layer": "bool (default True)",
        },
    },
    "CALIBRATE": {
        "summary": "Capture T-pose or A-pose per-bone rest calibration offset on a target rig for live streaming or retargeting.",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "pose_type": "T_POSE | A_POSE | CURRENT",
            "reset": "bool (default False)",
        },
    },
    "CLEAN": {
        "summary": "MoCap Doctor: inspect take for body pops/jitter & facial shape-key/control-board jitter; run repair -> One-Euro/SavGol on body + blink-safe zero-phase adaptive smoothing (or REVERT_FACE) on face & eye gaze.",
        "grant": None,
        "args": {
            "target": "Target armature name OR face mesh / control-board name",
            "mode": "CHECK | FIX | ONE_EURO | SAVGOL | POP_REPAIR | UNWRAP | FACE_ADAPTIVE | REVERT_FACE",
            "include_face": "bool (default True on CHECK/FIX): also inspect or stabilize linked/child face mesh(es) & eye gaze",
            "face_mesh": "Optional explicit face mesh name (auto-discovers child mesh(es) with face animation if omitted)",
            "face_preset": "ADAPTIVE (default) | LIGHT | STRONG | NONE (alias: face_smoothing)",
            "face_strength": "float (0.0..1.0, default 1.0; alias: face_smoothing_strength)",
            "source": "AUTO (default: re-smooth cleanly from preserved raw take) | RAW | ACTIVE",
            "min_cutoff_hz": "float (0.1..20.0, default 1.5)",
            "beta": "float (0.0..5.0, default 0.35)",
            "pop_mad_sigma": "float (3.0..12.0, default 6.0)",
            "max_gap_s": "float (0.05..2.0, default 0.5)",
            "frame_start": "Optional int (non-destructive partial-range splice preserves outside keys)",
            "frame_end": "Optional int",
            "preserve_raw_action": "bool (default True)",
        },
    },
    "CONTACTS": {
        "summary": "Multi-surface foot & hand contact pinning onto arbitrary scene meshes (barycentric anchors, heel-to-toe pivot, soft IK reach clamp).",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "mode": "DETECT | PIN | CLEAR | EXPORT_STRIPS",
            "limbs": "List of roles e.g. ['LeftFoot','RightFoot','LeftHand','RightHand']",
            "surface_objects": "Optional list of mesh names (default all visible scene meshes)",
            "enter_height_m": "float (default 0.04)",
            "exit_height_m": "float (default 0.07)",
            "soft_reach_ratio": "float (0.01..0.10, default 0.03)",
            "heel_toe_pivot": "bool (default True)",
        },
    },
    "BALANCE": {
        "summary": "Extrapolated Center-of-Mass (XCoM) support-polygon balance correction & landing hip compression on near-static frames.",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "strength": "float (0.0..1.0, default 0.5)",
            "static_speed_mps": "float (0.05..1.5, default 0.35)",
            "floor_z": "float (default 0.0)",
            "landing_compression": "bool (default True)",
        },
    },
    "PROPS": {
        "summary": "Single- or two-handed prop pinning with zero wrist drift during a mocap take.",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "prop_object": "Prop object name",
            "hand": "LEFT | RIGHT | BOTH",
            "frame_start": "Optional int",
            "frame_end": "Optional int",
        },
    },
    "INTERACT": {
        "summary": "Relative-contact-preserving retargeting between two differently proportioned characters (handshake, grapple, parry).",
        "grant": None,
        "args": {
            "target": "Primary armature name",
            "partner": "Secondary armature name",
            "contact_bone_a": "Bone/role name on primary rig (e.g. RightHand)",
            "contact_bone_b": "Bone/role name on partner rig (e.g. RightHand)",
            "frame_start": "Optional int",
            "frame_end": "Optional int",
            "weight_a": "float (0.0..1.0, default 0.5)",
        },
    },
    "LOOP": {
        "summary": "Locomotion Loop Maker: find heading-free + matching-contact seam, quintic inertialize, straighten root heading & normalize speed.",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "min_frames": "int (8..2000, default 20)",
            "blend_frames": "int (2..60, default 10)",
            "straighten_heading": "bool (default True)",
            "target_speed_mps": "Optional float (normalize stride speed for Unreal/Unity/Godot)",
            "in_place": "bool (default False)",
        },
    },
    "MIRROR": {
        "summary": "One-click left/right take mirroring on any role-mapped armature preserving root travel.",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "axis": "X | Y (default X)",
            "new_action_name": "Optional string",
        },
    },
    "LAYER": {
        "summary": "Manage non-destructive additive/combine Offset Layers over read-only raw mocap Actions.",
        "grant": None,
        "args": {
            "target": "Target armature name",
            "mode": "CREATE_OFFSET | BAKE_OFFSET | TOGGLE_OFFSET | LIST",
            "layer_name": "Optional string (default 'MoCap_Offset')",
            "influence": "float (0.0..1.0, default 1.0)",
        },
    },
    "VCAM": {
        "summary": "6-DoF Phone/WebXR/OptiTrack Virtual Camera driving camera_studio Physical Camera Rig with One-Euro smoothing & focus pull.",
        "grant": "lan_server or udp_listen for live listening; APPLY_FRAME/BAKE/REMOVE need no grant",
        "args": {
            "mode": "STATUS | REQUEST | START | STOP | APPLY_FRAME | BAKE | REMOVE",
            "camera_object": "Optional camera name",
            "pose": "Optional {pos:[x,y,z], quat_wxyz:[w,x,y,z], focal_mm, focus_m}",
            "min_cutoff_hz": "float (default 2.0)",
        },
    },
    "BATCH": {
        "summary": "Headless batch folder pipeline: MP4/BVH/FBX/C3D -> retarget -> MoCap Doctor -> export (never overwrites source files).",
        "grant": None,
        "args": {
            "input_dir": "Folder of mocap source files",
            "output_dir": "Destination folder (must differ from input_dir or write suffixed outputs)",
            "target": "Target armature name",
            "clean": "bool (default True)",
            "pin_contacts": "bool (default True)",
            "make_loop": "bool (default False)",
            "export_format": "BLEND | GLB | FBX | BVH (default GLB)",
        },
    },
    "JOB": {
        "summary": "Query status or cancel an asynchronous mocap video/batch job in Angelo's JobManager.",
        "grant": None,
        "args": {
            "action": "STATUS | CANCEL (default STATUS)",
            "job_id": "Optional Job ID string (omit on STATUS to list recent mocap_video jobs)",
            "cancel": "bool (default False; alias for action='CANCEL')",
        },
    },
    "LIVE": {
        "summary": "Live Performance Stage supporting single- or multi-person rigs (body+hands+face+audio across Xsens/NatNet/Mocopi/Rokoko/VMC/SlimeVR/WebXR/Companion). Agents can query STATUS, REQUEST a user grant prompt, STOP, or REPLAY_CAPFILE.",
        "grant": "udp_listen / camera / lan_server (user click required for START)",
        "args": {
            "action": "STATUS | REQUEST | START | STOP | RECORD_START | RECORD_STOP | TICK | REPLAY_CAPFILE",
            "protocol": "VMC | ROKOKO | XSENS_MVN | NATNET | MOCOPI | VRC_TRACKERS | LIVELINK | OPENSEEFACE | COMPANION_WEB",
            "port": "int (1024..65535)",
            "target": "Primary target armature name",
            "targets": "Optional list of target armatures [ArmA, ArmB, ...] for simultaneous multi-person capture",
            "actor_targets": "Optional {actor_id: armature_name} map (e.g. {'xsens_0': 'HeroA', 'xsens_1': 'HeroB'})",
            "face_mesh": "Optional primary face mesh name",
            "face_meshes": "Optional list of face meshes matching targets[]",
            "actor_face_targets": "Optional {actor_id: face_mesh_name} map",
            "capfile_path": "Optional .amcap path for recording tee or deterministic replay",
            "preroll_s": "float (0..10, default 3.0)",
            "overdub_layer": "bool (default False)",
            "record_body": "bool (default True)",
            "record_hands": "bool (default True)",
            "record_face": "bool (default True)",
            "record_audio": "bool (default False)",
        },
    },
}

# Compact strict open-map schema for per-op args (validates cleanly under action_schema_types._validate
# while keeping deferred MCP discovery well within budget; call operation="HELP" for per-op arg docs).
_ARG_SCALAR = {"oneOf": [
    {"type": "boolean"},
    {"type": "number", "minimum": -1e12, "maximum": 1e12},
    {"type": "string", "minLength": 1, "maxLength": 1024},
    {"type": "null"},
]}
_ARG_FLAT_LIST = {"type": "array", "items": _ARG_SCALAR, "minItems": 0, "maxItems": 512}
_ARG_FLAT_VALUE = {"oneOf": [*_ARG_SCALAR["oneOf"], _ARG_FLAT_LIST]}
_ARG_NESTED_MAP = {
    "type": "object",
    "properties": {},
    "additionalProperties": _ARG_FLAT_VALUE,
    "minProperties": 0,
    "maxProperties": 64,
}
_ARG_LIST = {"type": "array", "items": {"oneOf": [*_ARG_SCALAR["oneOf"], _ARG_NESTED_MAP]}, "minItems": 0, "maxItems": 64}
_ARG_VALUE = {"oneOf": [*_ARG_SCALAR["oneOf"], _ARG_LIST, _ARG_NESTED_MAP]}
_MOCAP_ARGS_SCHEMA = {
    "type": "object",
    "properties": {},
    "additionalProperties": _ARG_VALUE,
    "propertyNames": {"pattern": r"^[A-Za-z][A-Za-z0-9_]{0,63}$"},
    "minProperties": 0,
    "maxProperties": 32,
    "default": {},
}

MOCAP_STUDIO_SCHEMA = obj({
    "operation": enum(MOCAP_STUDIO_OPS, "STATUS"),
    "target": nullable(text(64)),
    "args": _MOCAP_ARGS_SCHEMA,
}, required=("operation",))

VIDEO_ALLOWED_ARGS = frozenset(MOCAP_OP_HELP["VIDEO"]["args"].keys())

MOCAP_STUDIO_SCHEMAS = {"mocap_studio_ops": MOCAP_STUDIO_SCHEMA}
MOCAP_STUDIO_SCENE_KINDS = {"mocap_studio_ops"}
MOCAP_STUDIO_MUTATIONS = {"mocap_studio_ops": ("scene", "object", "armature", "animation", "camera")}
MOCAP_STUDIO_GEOMETRY_KEEPS = set()
MOCAP_STUDIO_NOTES = {
    "mocap_studio_ops": (
        "mocap_studio_ops: Cross-platform Multi-Person MoCap Studio — Live Performance Stage (Xsens/NatNet/Mocopi/Rokoko/VMC/SlimeVR/Companion), "
        "Video-to-Character capture (isolated runtime: body+hands+GLR-Small 729-pt face/gaze/tongue+audio -> green GNM Body preview -> VRM/Rigify retarget + VRM SpringBone bake), "
        "MoCap Doctor (pop repair, One-Euro/SavGol, blink-safe adaptive facial/gaze smoothing, multi-surface BVH contacts, XCoM balance, loops, offset layers), "
        "C3D optical solver, self-calibrating multi-camera multi-person TTO triangulation, VCam, JOB & batch. Call operation='HELP' for per-op args."
    ),
}
