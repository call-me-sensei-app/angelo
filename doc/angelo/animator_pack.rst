.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Animator Pack
=============

Complete tactile character animation workflows built directly into the 3D viewport,
Graph Editor, Dope Sheet, and Timeline: docked 17-mode Animation Sliders, Temporary
Pivot tools, World-Space Xform copy/paste/pin/transfer, Global Offset, 3D Spline
Animation Repathing, Full-Range Mirror Animation, persistent Custom Selection Sets,
zero-pop space switching (including Camera Space), straight-leg knee anti-pop
softening, per-bone Action Layer masking, editable World & Camera-Space 3D motion
trails with velocity coloring and live auto-refresh, 3D mesh ghosting, and an
auto-generated 2D Rig Picker.

Features
--------

* **Docked 17-Mode Animation Sliders & Interactive Scrubber** (``anim_sliders`` /
  ``angelo.anim_slider_scrub`` / ``angelo.anim_slider_apply`` /
  ``angelo.anim_sliders_toggle``): docked right in the Graph Editor, Dope Sheet,
  and Timeline headers (plus an interactive horizontal-drag modal scrubber with
  overshoot and Escape rollback). Covers ``TWEEN``, ``BLEND_NEIGHBOR``,
  ``BLEND_DEFAULT``, ``BLEND_EASE``, ``PUSH_PULL``, ``SCALE_LEFT``,
  ``SCALE_RIGHT``, ``SCALE_AVERAGE``, ``SCALE_DEFAULT``, ``CONNECT_NEIGHBOR``,
  ``BLEND_INFINITY``, ``SMOOTH_HARSH``, ``SIMPLIFY_BAKE``, ``TIME_OFFSET``,
  hierarchy-ordered ``TIME_OFFSET_STAGGER`` (overlapping action on bone chains),
  ``WAVE_NOISE``, and ``EASE_TANGENTS``. Works across Armature Pose Bones,
  Objects, and Mesh Shape Keys while strictly scoping writes to each datablock's
  active Blender 5.3 Action Layer and Action Slot, with automatic quaternion
  normalization and sign continuity.
* **Pose-Mode Persistent Pivot Bank & Live Multi-Pivot Controllers** (``anim_motion_tools`` ``TEMP_PIVOT``,
  ``MULTI_PIVOT_APPLY`` & ``MULTI_PIVOT_INSPECT``, ``PIVOT_BANK_SET`` / ``PIVOT_BANK_PRESETS`` /
  ``PIVOT_BANK_ROTATE`` / ``PIVOT_BANK_REMOVE`` / ``angelo.anim_pivot_bank_modal`` /
  ``angelo.anim_pivot_bank_presets`` / ``angelo.anim_pivot_bank_add`` / ``angelo.anim_temp_pivot_create`` /
  ``angelo.anim_temp_pivot_bake`` / ``angelo.anim_pivot_session_start`` / ``angelo.anim_pivot_add`` /
  ``angelo.anim_pivot_relocate`` / ``angelo.anim_pivot_roll_key`` / ``angelo.anim_pivot_session_bake`` /
  ``angelo.anim_pivot_session_cancel``): persist up to 12 local contact pivots per bone or object in
  ``obj["angelo_pivot_bank_v1"]`` (with mesh-aware foot-sole extraction for ``heel``, ``ball``, ``toe``,
  ``outer_edge``, ``inner_edge``, mesh-aware hand presets for ``palm_heel``, ``fingertips``, ``thumb_edge``,
  ``ulnar_edge``, ``wrist_pivot``, or geometric fallbacks, preserving manual pivots), switch and drag-rotate
  around any pivot directly in Pose Mode (click / ``1``–``9`` / ``Tab`` to switch, ``P``+LMB surface raycast
  picker, ``R`` + ``X/Y/Z``/``Shift``/numeric-angle rotate with ``POST_PIXEL`` pivot labels and axis ribbon,
  respecting native Auto-Key without mode switching), or chain ordered multi-pivot rolls via ``at``, ``At: Bank``,
  or ``bank_name`` with whole + half-frame contact-slip verification (``< 0.1 mm``) and either ``DENSE`` or
  Blender-verified ``SPARSE_FIT`` minimal editable Bezier keys onto ``BASE`` or a non-destructive Blender 5.3
  ``OFFSET_LAYER`` with zero helper datablocks left behind.
* **World-Space Xform** (``anim_motion_tools`` ``XFORM_HOLD`` & ``XFORM_TRANSFER`` /
  ``angelo.anim_xform``): copy/paste exact world-space transforms on single frames
  or ranges, pin/hold a bone or object in world space with smooth entry/exit blend
  and zero constraints left behind, or transfer world motion directly between
  controls.
* **Global Animation Offset** (``anim_motion_tools`` ``GLOBAL_OFFSET`` /
  ``angelo.anim_global_offset``): offset animated position and rotation in
  ``WORLD``, ``LOCAL`` (sparse-key preserving), or ``CAMERA`` space across a full
  action or feathered sub-range, or capture an unkeyed live pose adjustment and
  propagate it across frames with automatic Euler unwrap.
* **3D Spline Animation Repathing** (``anim_motion_tools`` ``REPATH_EXTRACT`` &
  ``REPATH_APPLY`` / ``angelo.anim_repath_extract`` / ``angelo.anim_repath_apply``):
  extract a character's locomotion onto an editable 3D NURBS spline and bend or
  redirect the clip along any edited curve with arc-length stride-speed
  preservation, vertical bounce and lateral sway retention, automatic heading
  alignment, optional turn banking, and synchronized world-space IK follower
  transfer.
* **Full-Range Mirror Animation** (``anim_motion_tools`` ``MIRROR_ANIMATION`` /
  ``angelo.anim_mirror_animation``): mirror an entire clip (``MIRROR_CLIP``),
  copy ``MIRROR_L_TO_R`` or ``MIRROR_R_TO_L`` across keyframes (supporting English
  and Japanese MMD bone names), and optionally apply ``cycle_half_offset`` for
  one-click walk/run half-cycle phase flips.
* **Custom Bone Selection Sets** (``anim_motion_tools`` ``SELECTION_SET_*`` /
  ``angelo.anim_selection_set``): persistent named bone groups stored natively on
  ``armature.data["angelo_selection_sets_v1"]`` (zero external dependencies) with
  Replace/Add/Toggle selection, 1-click Key Set, Reset Set, and Auto-Create
  Humanoid Sets.
* **Zero-Pop Space Switcher** (``anim_space_switch`` / ``angelo.anim_space_switch``):
  samples exact world-space pose bone matrices across a frame range, switches the
  ``Angelo_SpaceSwitch`` ``CHILD_OF`` constraint between ``WORLD``, ``ROOT``,
  ``BONE``, ``OBJECT``, and ``CAMERA`` targets, and writes compensated local
  keyframes with ``< 0.1 mm`` measured world-space trajectory pop.
* **Live Rig Soft-IK & Limb Anti-Pop v2 (Knees & Elbows)** (``anim_leg_antipop`` / ``angelo.anim_leg_antipop``):
  installs real-time, scale-invariant, acyclic C Simple Expression Soft-IK drivers directly on Angelo IK rigs
  (``LIVE_SOFT_IK_SET`` / ``LIVE_SOFT_IK_REMOVE`` / ``LIVE_SOFT_IK_INSPECT``, zero Python frame handlers,
  ``driver.is_simple_expression == True``, exact inverse FK→IK snapping without double compression), overlays an
  opt-in cross-platform **Limb Extension HUD** arc gauge at knees/elbows (green/amber/red raw reach + cyan live
  Soft-IK tick), and inspects (``INSPECT``) or bake-fixes (``APPLY``) straight-limb popping and hyperextension
  across ``limb_scope="LEGS"|"ARMS"|"ALL"`` (arms never pull the pelvis) with automatic per-frame mid-clip
  IK/FK segmentation (preserving ``BLEND`` transitions), optional gated high-frequency ``jitter_damp``, and both
  direct ``BASE`` and non-destructive Blender 5.3 ``OFFSET_LAYER`` output (``DENSE``, ``KEYFRAMES_ONLY``,
  ``CURRENT_FRAME``). The Animator Pack card exposes Limb Scope, Live Soft-IK (including 50%/100% strength and
  **Remove Helpers**), Reach HUD, Micro-Jitter Damping, limb-aware Check/Soften, Output/Keys selectors, and
  frame-jump navigation.
* **Motion Video Reference Deck** (``motion_ref_deck_ops`` /
  ``angelo.motion_ref_deck_overlay`` / ``angelo.motion_ref_deck_add_file``):
  cross-platform (macOS, Windows, Linux) MoveSpirit-grade multi-clip video and image
  reference deck hosted in Animator Pack's **Ref Deck** tab. Supports tabbed
  ``1X1``/``2X1``/``2X2``/``3X3`` boards, tag filtering, ``TIMELINE`` or ``INDEPENDENT``
  playback, ``REAL_TIME`` / ``FRAME_FOR_FRAME`` frame mapping, ``0.25x``/``0.5x``/``1x``/``2x``
  speed scaling, interactive selected-cell A-B scrub strip with hover hotkeys (``[`` / ``]``
  in/out, ``G`` guide cycle, ``V`` grayscale), per-cell composition/balance guides (``THIRDS``,
  ``CENTER_CROSS``, ``DYNAMIC_SYMMETRY``, directly draggable ``PLUMB_LINE``), portable Rec.709 GPU/CPU
  grayscale mode, H/V flip, zoom/pan, frame-bound & onion-skinned draw-over annotations
  (``FREEHAND``, ``LINE``, ``ARROW``, ``ARC``, ``TRAJECTORY``, and inline editable ``TEXT`` beat notes with
  ``ANNOTATE(UPDATE)``), passive 2D GPU viewport overlay (never blocks posing), and headless ``CONTACT_SHEET``
  (with guides & grayscale parity, readable via ``angelo_view``) & ``EXPORT_FRAMES``.
* **Action Layer Per-Bone / Collection Masks** (``angelo.anim_bone_mask``):
  non-destructively mutes/unmutes layered Action F-Curves on Blender 5.3 Action
  Layers (preserving the Base layer) by semantic body preset
  (``ALL``, ``UPPER_BODY``, ``LOWER_BODY``, ``ARMS_ONLY``, ``HANDS_ONLY``,
  ``HEAD_FACE``, ``SPINE_ONLY``) or ``BoneCollection``.
* **Interactive Editable World & Camera-Space 3D Motion Trails & Bezier Handles**
  (``anim_motion_tools`` ``PATH_INSPECT`` / ``KNOT_NUDGE`` / ``HANDLE_NUDGE`` /
  ``angelo.anim_motion_trail_edit``): samples world-space or camera-space
  bone/object arcs with physical ``m/s`` velocity coloring (respecting scene
  ``unit_settings.scale_length``), overlap-avoiding ``m/s`` viewport badges
  (``L`` toggle), cached Metal/OpenGL-safe polyline and point batches, hover and
  active highlights, optional bounded live auto-refresh while posing, and direct
  3D dragging of both keyframe knots and 3D Bezier tangent handles (with
  ``X``/``Y``/``Z`` axis lock, ``Shift`` persistent aligned tangents, ``Alt``
  handle pull on flat knots, per-drag ``RMB`` cancel, live Graph Editor / Dope
  Sheet sync, and full transactional ``Esc`` rollback).
* **3D Speed Ghosts (Onion Skinning)** (``anim_motion_tools`` ``SPEED_GHOSTS`` /
  ``angelo.anim_ghost_overlay``): captures evaluated deformed meshes across
  ``±step / ±2×step`` or range-wide ``Every N Frames`` intervals in
  ``Edges (Wireframe)``, ``Silhouette``, hemisphere-shaded translucent ``Faces``
  with backface culling and temporal distance fade, lightweight ``Points`` cloud,
  or ``Silhouette + Faces`` display modes, colored either by past/future or
  physical velocity (``m/s``) with clean ``POST_VIEW`` / ``POST_PIXEL`` overlay
  teardown on ``load_pre`` and unregister.
* **30-Preset Path Ease Library, Even Speed & Face Travel Direction**
  (``anim_motion_tools`` ``APPLY_EASE_PRESET``, ``EVEN_SPEED``, ``FACE_TRAVEL`` &
  ``FACE_TRAVEL_RESTORE`` / ``angelo.anim_apply_ease_preset`` /
  ``angelo.anim_even_speed`` / ``angelo.anim_face_travel``): apply 30 built-in
  easing presets (Linear, Sine, Quad, Cubic, Quart, Quint, Expo, Circ, Back,
  Bounce, Elastic, and Gravity Arc — plus custom 4-float Bezier curves with
  ``x1, x2 in [0, 1]``) either natively to Blender keyframes (scoping to
  ``LOCATION`` by default with flat-channel Elastic guards) or via supersampled
  **Lock 3D Path Shape** arc-length re-timing with verified post-write speed CV
  and two-way path deviation telemetry; equalize velocity with one-click
  **Even Speed**; and auto-orient objects or bones along their travel tangent
  (upright around world ``+Z`` without U-turn flips, or full 3D parallel
  transport with FPS-independent inward turn banking, range-local rotation
  continuity, and Action/slot-bound original rotation restore).
* **Auto-Generated 2D Rig Picker** (``anim_rig_picker_build``): projects armature
  rest bone positions into collision-free 2D front-body buttons persisted on
  ``armature.data["angelo_rig_picker_v1"]`` for 1-click bone selection.
* **Live Tactile Hand Feel** (``tactile_hand_feel`` / ``angelo.tactile_hand_feel``):
  live contour-sensing multi-mesh surface grasping across arbitrary shapes with
  anatomical phalanx limits, lateral MCP spread-to-fit, and ``Shift+Drag`` depth control.
* **Full-Body Puppet Posing, 84-Pose 3D Starter Bank & Viewport Pose Tweener**
  (``puppet_body_pose``, ``pose_library_ops`` ``SEARCH_BANK`` / ``APPLY_BANK`` /
  ``INSPECT_POSE`` / ``angelo.puppet_pose_modal`` / ``angelo.pose_tween_slider`` /
  ``angelo.puppet_pose_plant_feet`` / ``angelo.puppet_pose_fit_ground`` /
  ``angelo.puppet_pose_mirror``): 16-slot whole-body IK/FK puppet posing with
  ``M`` full-body vs local 2-bone handle mode, clickable world-root ring,
  torso avoidance, Look-At, foot planting between keys, Fit Ground, Mirror Paste,
  84 built-in biomechanical single & two-character Duo starter poses (with mirror,
  0–100% blend, automatic finger posing, and evaluated-mesh floor locking in the
  **Pose Library** tab), and interactive Breakdown/Push/Relax/Blend viewport pose
  tweening with overshoot.

User Interface
--------------

Open from the chat bar :menuselection:`+ --> Rig --> Animator Pack` or via
**F3** > **Animator Pack** (``angelo.animator_pack_card``).
