.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#################
VRM Avatar Studio
#################

Angelo natively creates, imports, previews, validates, bakes, exports, and read-back verifies **VRM 1.0** (``VRMC_vrm``),
**VRM 0.x** (legacy ``VRM`` 0.0), and **VRM Animation** (``.vrma`` / ``VRMC_vrm_animation``) files across
macOS, Windows, and Linux without installing third-party extensions.

Where to find it
================

* **Drag-and-drop**: drop ``.vrm`` or ``.vrma`` files directly into the 3D Viewport.
* **File > Import > VRM Avatar (.vrm)** and **File > Import > VRM Animation (.vrma)**.
* **File > Export > VRM (.vrm)** and **File > Export > VRM Animation (.vrma)**.
* **Add > Armature > VRM Humanoid** (``Shift+A``) or **3D Viewport sidebar (N) > VRM > Create VRM Humanoid**.
* Chat bar :menuselection:`+ --> Inspect --> VRM Avatar Export`.
* **3D Viewport sidebar (N) > VRM** tab (readiness badges, create humanoid starter, import/export VRM & VRMA, full
  metadata/license/permissions, humanoid bones, expressions with baseline-preserving preview & Solo toggles, per-joint
  spring bones with non-destructive Action-layer baking and collider mirroring, 3D viewport gizmos with X-ray toggle,
  first-person/LookAt, wrapped validation findings with inline fixes, and live VTuber/MoCap sandbox).
* **Properties > Material > VRM MToon** panel (live reactive MToon toon shading, base tint, alpha cutout/blend,
  emissive color/strength/texture, shade color/texture, rim lighting, matcap, outlines, UV animation, and dual EEVEE NPR
  / Cycles Toon viewport shader builder).
* **Typed Agent Action**: ``vrm_studio_ops`` inside ``angelo_scene_program`` (``INSPECT``, ``VALIDATE``,
  ``CREATE_HUMANOID``, ``AUTO_SETUP``, ``SET_METADATA``, ``CONFIGURE_HUMANOID``, ``CONFIGURE_EXPRESSION``,
  ``CONFIGURE_SPRING``, ``CONFIGURE_MTOON``, ``BAKE_SPRINGS``, ``IMPORT_VRM``, ``IMPORT_VRMA``, ``EXPORT_VRM``,
  ``EXPORT_VRMA``).
* **Headless & Managed Asset I/O**: ``angelo_import_file`` / ``angelo_export_file``, ``asset_import`` / ``asset_export``
  (``VRM``, ``VRM0``, ``VRMA``), ``angelo_engine_export`` (``format: "VRM" | "VRM0" | "VRMA"``), and MCP guide
  ``angelo://guides/vrm-vrma``.

What it creates, imports, and writes
====================================

* **Canonical VRM Humanoid Starter (55 bones)**: ``vrm_studio_ops(CREATE_HUMANOID)`` / ``angelo.vrm_create_humanoid``
  transactionally spawns a clean, symmetric T-pose 55-bone humanoid armature (``hips`` through all 30 finger bones,
  eyes, and jaw) with configurable height, pre-mapped to ``Armature.angelo_vrm`` and seeded with canonical VRM 1.0
  Y-up body colliders.
* **Canonical VRM 1.0 Coordinates (Single Source of Truth)**: ``vrm_coords`` unifies coordinate conversions across
  import, 3D viewport gizmos, live SpringBone preview, deterministic SpringBone baking, VRMA retargeting, and VRM
  1.0/0.x export for both ``-Y`` and ``+Y`` facing rigs, rotated armatures, and non-unit scales (such as Mixamo 0.01).
* **Humanoid Skeleton Auto-Mapping (55 bones)**: Idempotent fill-missing ``AUTO_SETUP`` (optional ``reset=True``)
  auto-maps bones across VRM/VRoid ``J_Bip_*``, Mixamo, Rigify, UE5 Mannequin, Godot, MMD Japanese, and Angelo rigs,
  plus imports existing ``vrm_addon_extension`` metadata. VRM 0.x remaps thumbs to ``leftThumbProximal`` /
  ``leftThumbIntermediate`` / ``leftThumbDistal``.
* **Canonical Skeleton Normalization**: Non-destructively zeros local joint rotations and scales into pure translation
  hierarchies, bakes skinned mesh positions, normals, tangents, and nonuniform-scale-exact morph normal/tangent deltas
  into identity bind space with exact ``inverseBindMatrices``, keeps bone-parented rigid props attached when
  ``bake_pose=True``, aligns forward orientation (``+Z`` for VRM 1.0, ``-Z`` for VRM 0.x), and injects synthetic leaf
  tail nodes for VRM 1.0 spring chains.
* **VRM Animation (.vrma) Import & Export**: Strictly validates and imports ``VRMC_vrm_animation`` 1.0 files
  (``LINEAR``, ``STEP``, and true Hermite ``CUBICSPLINE`` samplers; normalized integer accessors; union-timestamp
  multi-expression tracks; LookAt eye rotation retargeting; unmapped ancestor folding; parent-scale preservation).
  Transactionally writes Blender 5.3 layered Actions with ``STASH`` (default), ``REPLACE``, or ``NEW_LAYER`` modes.
  ``EXPORT_VRMA`` preserves clean rest skeletons regardless of frame-0 pose and exports humanoid bone tracks,
  expression X-translation tracks, and LookAt quaternion tracks.
* **Expressions, Perfect Sync & Baseline-Preserving Preview**: Auto-maps 18 VRM preset expressions and optional ARKit 52
  Perfect Sync custom expressions, preserves expression overrides and material/texture bind extras, and snapshots
  pre-preview shape-key baselines so previewing or soloing expressions never zeroes unrelated shape keys.
* **Lossless MToon Import, Live Reactive Viewport Shader & Export**: Losslessly round-trips VRM 1.0
  ``VRMC_materials_mtoon`` (with ``KHR_materials_unlit``, ``KHR_materials_emissive_strength``, ``baseColorFactor``,
  ``alphaMode``/``alphaCutoff``, ``doubleSided``, ``shadingShiftTexture``, UV animation, optional
  ``shadeMultiplyTexture``, and texture samplers) and VRM 0.x ``VRM/MToon`` (with exact sRGB rim/emission conversion and
  screen-coordinate outline scaling). Embedded images load in memory without temporary files, PNG export encodes pure
  linear/sRGB pixels without AgX color-management darkening, and material property edits update EEVEE NPR and Cycles
  Toon sockets live.
* **Per-Joint Spring Bones, Deterministic Baking & 3D Gizmos**: Shared parent-before-child ``ArmatureSpringDriver``
  powers both live preview and transactional baking (``NEW_LAYER`` or ``REPLACE_RANGE``), always excludes humanoid
  bones, respects multi-group colliders and VRM 1.0 empty-group semantics, draws cached cross-platform wireframe gizmos
  with X-ray toggle and ``.blend`` load persistence, and preserves ``VRMC_node_constraint`` and
  ``VRMC_springBone_extended_collider``.
* **Validation & Binary Read-Back**: Checks required bones, ancestry, duplicate assignments, spring joint ancestry,
  T-pose arm slope, metadata/license enums, UV presence, >4 weight influences, and expression targets before export,
  then verifies the written ``.vrm`` / ``.vrma`` binary container on read-back with zero external URIs or path leaks.

Modules
=======

``vrm_coords``, ``vrm_spec``, ``vrm_humanoid``, ``vrm_mapping``, ``vrm_validate``, ``vrm_math``, ``vrm_glb_io``,
``vrm_glb``, ``vrm_builder``, ``vrm_builder_v0``, ``vrm_vrma``, ``vrm_vrma_import``, ``vrm_verify``, ``vrm_materials``,
``vrm_props``, ``vrm_gather``, ``vrm_export``, ``vrm_overlay``, ``vrm_sandbox``, ``vrm_sandbox_ops``,
``vrm_spring_solver``, ``vrm_spring_bake``, ``vrm_panels``, ``vrm_ui``, and ``studios/vrm_studio/{spec,ops}``.
