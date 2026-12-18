.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#################
VRM Avatar Export
#################

Angelo natively authors, validates, exports, and read-back verifies **VRM 1.0** (``VRMC_vrm``), **VRM 0.x**
(legacy ``VRM`` 0.0), and **VRM Animation** (``.vrma`` / ``VRMC_vrm_animation``) files with full parity with the
Blender VRM Add-on, without installing third-party extensions.

Where to find it
================

* **File > Export > VRM (.vrm)** and **File > Export > VRM Animation (.vrma)**.
* Chat bar :menuselection:`+ --> Inspect --> VRM Avatar Export`.
* **3D Viewport sidebar (N) > VRM** tab (armature metadata, humanoid bones, expressions, spring bones, colliders,
  first-person, LookAt, validation, and one-click export).
* **Properties > Material > VRM MToon** panel (per-material MToon toon shading, shade color, rim lighting, matcap,
  and outline controls).
* Agent tool ``angelo_engine_export`` with ``format: "VRM"`` (VRM 1.0) or ``format: "VRM0"`` (VRM 0.x).

What it writes
==============

* **Humanoid Skeleton (55 bones)**: Auto-mapped from Angelo's geometric skeleton classifier and multi-ecosystem bone
  names (VRM/VRoid ``J_Bip_*``, Mixamo, Rigify, UE5 Mannequin, Godot, MMD Japanese, and Angelo rigs), plus automatic
  import of existing ``vrm_addon_extension`` metadata from Blender VRM Add-on ``.blend`` files. VRM 0.x automatically
  remaps thumb bones to ``leftThumbProximal`` / ``leftThumbIntermediate`` / ``leftThumbDistal``.
* **Canonical Skeleton Normalization**: Non-destructively zeros local joint rotations and scales into pure translation
  hierarchies, bakes skinned mesh positions, normals, tangents, and shape-key morph deltas into identity bind space
  with exact ``inverseBindMatrices``, aligns forward orientation (``+Z`` for VRM 1.0, ``-Z`` for VRM 0.x), resets
  rest morph weights to ``0.0``, and injects synthetic leaf tail nodes for VRM 1.0 spring chains. The source Blender
  scene is never modified.
* **Expressions & Perfect Sync**: Auto-maps all 18 VRM preset expressions (``happy``, ``angry``, ``sad``, ``relaxed``,
  ``surprised``, ``aa``, ``ih``, ``ou``, ``ee``, ``oh``, ``blink``, ``blinkLeft``, ``blinkRight``, ``lookUp``,
  ``lookDown``, ``lookLeft``, ``lookRight``, ``neutral``) from direct shape keys or ARKit 52 composite recipes, with
  optional export of all 52 ARKit custom expressions for VTuber Perfect Sync tracking.
* **MToon Shaders**: Emits ``VRMC_materials_mtoon`` (VRM 1.0) and ``VRM/MToon`` ``materialProperties`` (VRM 0.x),
  automatically bridging Angelo Anime Toon, Principled BSDF, and emissive/unlit materials and embedding textures.
* **Spring Bones, Colliders & Constraints**: Auto-detects hair, skirt, ribbon, coat, and accessory chains with default
  body sphere/capsule colliders, exports ``VRMC_springBone`` (VRM 1.0) or ``secondaryAnimation`` (VRM 0.x with
  3-sphere capsule approximation), and converts Blender ``COPY_ROTATION`` / ``TRACK_TO`` / ``DAMPED_TRACK`` bone
  constraints into ``VRMC_node_constraint`` (VRM 1.0).
* **Validation & Binary Read-Back**: Checks required bones, ancestry, duplicate assignments, T-pose arm slope,
  metadata/license enums, UV presence, >4 weight influences, and expression targets before export, then parses the
  written ``.vrm`` / ``.vrma`` container back to verify GLB chunk alignment, schema compliance, index bounds,
  zero external URIs, and zero local path leaks.

Modules
=======

``vrm_spec``, ``vrm_mapping``, ``vrm_validate``, ``vrm_math``, ``vrm_glb_io``, ``vrm_glb``, ``vrm_builder``,
``vrm_builder_v0``, ``vrm_vrma``, ``vrm_verify``, ``vrm_materials``, ``vrm_props``, ``vrm_gather``, ``vrm_export``,
``vrm_panels``, and ``vrm_ui``.
