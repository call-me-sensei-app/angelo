.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Animator Pack
=============

Tactile character animation workflows built directly into the 3D viewport:
zero-pop space switching, per-bone Action Layer masking, editable 3D motion
trails, 3D mesh ghosting, and an auto-generated 2D Rig Picker.

Features
--------

* **Zero-Pop Space Switcher** (``anim_space_switch`` / ``angelo.anim_space_switch``):
  samples exact world-space pose bone matrices across a frame range, switches the
  ``Angelo_SpaceSwitch`` ``CHILD_OF`` constraint between ``WORLD``, ``ROOT``,
  ``BONE``, and ``OBJECT`` targets, and writes compensated local keyframes with
  ``< 0.1 mm`` measured world-space trajectory pop.
* **Action Layer Per-Bone / Collection Masks** (``angelo.anim_bone_mask``):
  non-destructively mutes/unmutes layered Action F-Curves on Blender 5.3 Action
  Layers (preserving the Base layer) by semantic body preset
  (``ALL``, ``UPPER_BODY``, ``LOWER_BODY``, ``ARMS_ONLY``, ``HANDS_ONLY``,
  ``HEAD_FACE``, ``SPINE_ONLY``) or ``BoneCollection``.
* **Interactive Editable 3D Motion Trails** (``angelo.anim_motion_trail_edit``):
  samples world-space bone or object arcs, highlights keyframed knot frames,
  and lets the user pick and drag 3D keyframe knots directly in the viewport
  with live re-keying and Escape rollback.
* **3D Mesh Ghosting (Onion Skinning)** (``angelo.anim_ghost_overlay``):
  captures evaluated deformed mesh edge snapshots before (cyan) and after (amber)
  the current frame as a clean ``POST_VIEW`` GPU overlay with automatic ``load_pre``
  and unregister teardown.
* **Auto-Generated 2D Rig Picker** (``anim_rig_picker_build``): projects armature
  rest bone positions into collision-free 2D front-body buttons persisted on
  ``armature.data["angelo_rig_picker_v1"]`` for 1-click bone selection.
* **Live Tactile Hand Feel** (``tactile_hand_feel`` / ``angelo.tactile_hand_feel``):
  live contour-sensing multi-mesh surface grasping across arbitrary shapes with
  anatomical phalanx limits, lateral MCP spread-to-fit, and ``Shift+Drag`` depth control.
* **Full-Body Puppet Posing & Viewport Pose Tweener** (``puppet_body_pose`` /
  ``angelo.puppet_pose_modal`` / ``angelo.pose_tween_slider`` /
  ``angelo.puppet_pose_plant_feet`` / ``angelo.puppet_pose_fit_ground`` /
  ``angelo.puppet_pose_mirror``): 16-slot whole-body IK/FK puppet posing with
  ``M`` full-body vs local 2-bone handle mode, clickable world-root ring,
  torso avoidance, Look-At, foot planting between keys, Fit Ground, Mirror Paste,
  and interactive Breakdown/Push/Relax/Blend viewport pose tweening with overshoot.

User Interface
--------------

Open from the chat bar :menuselection:`+ --> Rig --> Animator Pack` or via
**F3** > **Animator Pack** (``angelo.animator_pack_card``).
