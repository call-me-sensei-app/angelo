.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Google GNM Body v4.0 & Video-to-Character MoCap
***********************************************

Angelo v4.0.0 integrates Google's Apache-2.0 **GNM v4.0** full-body parametric human model
(``gnm_body.npz`` + ``gnm_openxr_head.npz``) with an isolated 3-OS **Video-to-Character MoCap**
pipeline (body + 42 hand joints + **GLR-Small** 729-point face/gaze/tongue + audio lip-sync
fusion) and deterministic **VRM SpringBone** secondary-motion baking across **macOS, Windows,
and Linux**.

Zero proprietary or Apache-2.0 weights are bundled into the Angelo installer. Every optional pack
downloads strictly on demand after explicit user consent and SHA-256 verification, and offline
mode (``ANGELO_OFFLINE=1``) refuses all network access cleanly.

GNM Body v4.0 (``gnm_head_studio``)
===================================

* **37,105-Vertex All-Quad Body + Exact OpenXR 68 + XR_ANDROID Tongue**:
  ``GENERATE_BODY`` loads ``gnm_body.npz`` and ``gnm_openxr_head.npz`` purely in NumPy and transfers
  all 68 OpenXR facial blendshapes (including ``XR_ANDROID_face_tracking`` tongue shapes:
  ``TongueOut``, ``TongueLeft``, ``TongueRight``, ``TongueUp``, ``TongueDown``) onto the 37K body
  via an exact oriented half-edge quad-walk isomorphism (100% bijective; corrupted topologies fail
  closed with ``PACK_TOPOLOGY_MISMATCH``). Optional ARKit 52 shapes are derived cleanly via the
  OpenXR <-> ARKit bridge.
* **64 Control Bones + 28 Twist Helpers (Auto-Run-Safe Drivers)**:
  Builds a Rigify-named 64-bone control skeleton mapping all 54 Angelo MoCap roles and VRM
  humanoid bone slots, plus 28 twist-driven helper bones in a hidden ``Twist`` collection using
  Blender simple-expression ``atan2`` drivers (auto-run safe, ``< 1e-4`` matrix error across poses).
* **Parametric Identity & Live Refit (``UPDATE_BODY``)**:
  Adjust ``body.height_m`` (1.20–2.20 m), ``body.build`` (-1..+1), ``body.shoulders`` (-1..+1),
  ``body.arms`` (-1..+1), ``body.legs`` (-1..+1), ``body.twist_rig`` (bool), and
  ``body.preview_green`` (bool) in-place while refitting all 92 bones (and their twist driver
  axes) while preserving existing Actions and keyframes.
* **Optional Green Preview Look**:
  ``body.preview_green=True`` applies the matte "little green man" GNM preview look with brow-group
  anchoring for clear silhouette and facial/tongue inspection.

Operations
----------

* ``PACK_STATUS`` (``pack="HEAD"|"BODY"|"CAPTURE"|"BOTH"``) — read-only install & SHA-256 status.
* ``DOWNLOAD_PACK`` (``pack="HEAD"|"BODY"|"CAPTURE"|"BOTH"``) — requires user-minted
  ``model_download`` grant and respects ``ANGELO_OFFLINE=1``.
* ``GENERATE_BODY`` — builds the 37,105-vertex body mesh, 64+28 twist armature, and OpenXR 68
  shape keys by default (pass ``shape_standard="BOTH"`` or ``"ARKIT_52"`` to include ARKit 52).
* ``UPDATE_BODY`` — partially updates only supplied ``body`` fields (preserving omitted proportions,
  height, and ``preview_green`` state) and refits all 92 bones without destroying existing animation
  Actions (refuses linked read-only mesh or armature data).
* ``GENERATE_HEAD``, ``UPDATE_IDENTITY``, ``SET_EXPRESSION``, ``BRIDGE_OPENXR_ARKIT``,
  ``STITCH_NECK_SEAM``, ``PHOTO_TO_HEAD`` (1–5 photos via multi-view Schur-complement GLR-Small
  fitting with outlier rejection, default ``neutralize_expression=True``, and automatic 4-map
  UDIM 1001 PBR skin baking via ``bake_pbr=True``), ``BAKE_SKIN_PBR`` (standalone 1–5 photo
  CIE Lab exposure-matched, 3-band frequency-fused Base Color + tri-planar micro-pore Normal +
  zoned Roughness + glTF-ready AO bake on skin UDIM 1001), ``EDIT_SLIDERS_MM`` (31 millimeter
  anatomical sliders across skull/eyes/ears/nose/cheeks/mouth/jaw/chin/neck with 10 unilateral
  ``_left``/``_right`` variants, coupled ``keep_sliders`` cross-influence decoupling, rigid eyeball
  tracking, and automatic versioned snapshots), ``LIST_SLIDERS`` (read-only 31-slider catalog &
  current mm values), ``HISTORY_REVERT`` (non-destructive rollback to ``v001`` / ``PREV`` / ``BASE``
  with automatic facial hair refit), ``INSPECT_HEAD`` (read-only sliders, history, PBR maps,
  facial hair & ``face_animation`` smoothing state), ``GROOM_FACIAL_HAIR`` (standalone barycentric-anchored 3D ``eyebrows``,
  ``eyelashes``, ``mustache``, ``beard``, and ``stubble`` in Blender Hair Curves or GLB-ready
  ``MESH_STRANDS`` locked 0.00 mm to skin across every head reshape), ``VIDEO_FACE_CAPTURE`` (with
  default blink-safe zero-phase adaptive smoothing and hardened external Google GNM OpenXR
  ``params_npz_path`` import applying shape keys & ``Head`` bone rotation), and ``STABILIZE_FACE``
  (non-destructive partial-range adaptive facial shape-key & Quaternion/Euler eye-bone de-jittering
  supporting ``head_name`` or ``body_object``, ``source="AUTO"|"RAW"|"ACTIVE"``, and
  ``revert_raw=True``) — head & GLR-Small face ops.

Video-to-Character MoCap (``mocap_studio_ops``)
===============================================

Monocular dance/performance video -> optional green GNM Body preview mannequin -> retargeted onto
any custom 3D / anime / VRM character with face/gaze/tongue and secondary hair/ear physics:

1. **Isolated 3-OS ``video_capture`` Runtime**:
   Runs MediaPipe Tasks (``PoseLandmarker`` + wrist-anchored ``HandLandmarker``) and Google
   **GLR-Small** (33.4 MB, 729 facial/eye/tongue landmarks) inside Angelo's private Python 3.12
   worker (``motion_worker/video_capture_worker.py``) with hash-locked ``darwin``, ``win32``, and
   ``linux`` lockfiles (``opencv-python-headless`` only — zero ``cv2``/``mediapipe`` in Blender's
   in-process Python).
2. **Multi-Actor Tracking, Camera-Space Root & Rigid FK (``solve/mono_pose.py``)**:
   Image-space IoU + torso appearance + limb-ratio tracking (zero unison-dancer ID swaps), WLS +
   Gauss-Newton camera-space root depth solving with moving-camera ``IN_PLACE`` guard, full limb
   orientations & roll, gap-filling with ``BREAKDOWN`` mask, and rigid-length ``angelo-motion-clip``.
3. **GLR-Small Face, Gaze & Tongue Solver (``solve/face_glr.py``) + Audio Fusion (``solve/face_fuse.py``)**:
   Schur-complement identity/focal calibration + warm-started Huber Gauss-Newton + active-set
   ``[0, 1]`` solver over 60 OpenXR weights + 2D gaze, analytic eyelid follow, and a strict
   ``> 4 mm`` lip-gap gate for tongue visibility (never fabricates tongue weights when unavailable).
   Audaspace/WAV audio lip-sync blends convexly into mouth channels while keeping tongue, brows,
   and eyes strictly visual-only.
4. **Single-Standard Face Routing (``blender/face_router.py``) & Deterministic VRM Springs (``vrm_spring_bake.py``)**:
   Writes **one** facial standard per character (``OPENXR_68``, ``ARKIT_52``, or joint-NNLS VRM
   vowels + eye-bone/lid gaze — never double-driving OpenXR + ARKit together), and bakes VRM
   SpringBone chains deterministically (1/60 s fixed substeps, 1 s preroll, Y-up -> Z-up gravity)
   via ``finish=["CLEAN", "CONTACTS", "BALANCE", "SPRINGS"]`` in a single Undo step.
5. **Non-Blocking Background Jobs (``JOB``)**:
   Real video files execute in ``VideoMocapRunner`` through Angelo's ``JobManager`` with
   time-sliced Blender apply steps (honoring ``start_frame``, ``actor_height_m``, and
   ``root_motion="CAMERA_SPACE"|"ROOT"|"IN_PLACE"``) and can be inspected or cancelled cleanly via
   ``mocap_studio_ops(operation="JOB", args={"action": "STATUS"|"CANCEL", "job_id": "..."})``.

Release Mirror Publishing Gate
==============================

Before tagging a release, publish the 4 pinned Apache-2.0 model folders to ``downloads.angelo.studio``
and verify every mirror object over HTTPS::

    scripts/angelo/publish_models.sh --stage /tmp/angelo-models --upload \
        --model gnm-v4-openxr-head --model gnm-v4-body \
        --model glr-v4-small --model mediapipe-tasks-vision
    python3 scripts/angelo/publish_models.py --check-mirror \
        --model gnm-v4-openxr-head --model gnm-v4-body \
        --model glr-v4-small --model mediapipe-tasks-vision

Artist Entry Points & Verification
==================================

* **Character Studio** (``angelo.char_studio_card``): **Realistic Human Head & Body** -> **Head (17.8K) | Full Body (37K)** (both modes include inline **Subtle / Adaptive / Strong**, **Stabilize Face**, **Raw | Smooth**, and **Revert Raw**).
* **Animator Pack** (``angelo.animator_pack_card``): **MoCap** -> **Video** tab (with inline pending-grant approval, pack download, Hands/Face/Face Smoothing/Green Preview/Springs toggles, and Capture/Cancel) and **Clean** tab (**Stabilize Face**, **Raw | Smooth**, **Revert Raw**, **Check Take**).
* Host tests: ``tests/python/angelo_agent/test_native_v400_gnm_head.py``, ``test_native_v400_mocap_studio.py``, ``test_native_motion_models.py``.
* Live Blender 5.3.1 E2E: ``tests/python/angelo_agent/test_blender_v400_mocap_e2e.py``.
