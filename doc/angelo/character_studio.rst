.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Character Studio
****************

Angelo v3.3.0 adds a clean-room, mesh-agnostic Character Anatomy, Proportion,
Skinning & Textile Studio working on any upright humanoid or garment mesh
(including Angelo's bundled CC0 human base meshes, anime character bases, and
imported/sculpted characters — with zero proprietary asset dependencies).

Capabilities
============

1. **Anthropometric Tapes, Extremity Audit & Canonical Close-Up Cameras (``char_measure``)**
   Read-only 2D Andrew monotone-chain convex-hull plane slicing across torso,
   limbs, and extremities with X-lobe isolation so hanging A-pose arms never
   contaminate waist, bust, or hip girths. Returns height, head ratio, shoulder
   breadth, bust/underbust/waist/hip/thigh/calf/ankle girths, bilateral symmetry
   error (mm), foot/hand dimensions, and deterministic ``{location, look_at, lens}``
   canonical camera presets ready for ``angelo_view`` or 1-click viewport framing.

2. **Parametric Body Proportions & Woodbury Measurement Pinning (``char_proportion_sculpt``)**
   Smooth anatomical-region sculpting (height, shoulders, chest/bust, waist,
   hips, torso depth, arm thickness, leg-centerline-preserving thighs/calves,
   leg length, head, neck) paired with a Woodbury / damped Gauss-Newton solver
   that converges toward centimetre tape targets, with optional non-destructive
   Shape Key output.

3. **Foot/Hand Extremity, Plantar Ground-Squash & Nail-Bed Detailing (``char_extremity_detail``)**
   Normalized ankle–ball soft padding, medial arch lift, instep fullness,
   multi-chamber logarithmic plantar ground-contact compression + friction-scaled
   lateral rim bulge, interdigital toe-break grooves, and dorsal nail-bed /
   perinychial cuticle ridge sculpting.

4. **Motion-Fitted 4-Influence Skin Weight Reduction (``char_skin_reduce``)**
   Combinatorial simplex-QP weight reduction (exact 1-, 2-, 3-, and 4-bone
   enumeration, plus projected-simplex active-set for 5..8 influences) fitted
   against non-destructively sampled rig poses (auto-humanoid battery and/or
   active Action keyframes), reporting quantitative RMS pose-error improvement
   against naive top-K truncation for Unity, VRChat, Roblox, Three.js, and glTF
   4-bone limits.

5. **Export-Ready Procedural Textile PBR Baker (``garment_textile_bake``)**
   Bakes seamless physically-scaled Base Color, Tangent-Space Normal (OpenGL or
   DirectX), Roughness, Ambient Occlusion, Opacity, and packed ORM maps across 8
   microstructures (``PLAIN_WEAVE``, ``TWILL_DENIM``, ``SATIN``, ``RIB_KNIT``,
   ``JERSEY_KNIT``, ``HOSIERY_SHEER``, ``LACE_FLORAL``, ``WOOL_LOOPS``), plus
   anti-aliased physical-mm striped hems and strain-reactive sheer hosiery
   coverage wired to Principled BSDF and glTF Material Output AO.

6. **Per-Panel Garment Fit Map & Chord-Compensated Clearance (``garment_fit_map``)**
   Computes per-panel edge strain (%) (with ``strain_reference`` reporting
   ``rest_mesh`` vs ``local_baseline``) and unsigned body proximity (``0..1``
   over configurable near/far mm bounds) into an ``Angelo_FitMap`` color
   attribute for immediate viewport and ``angelo_view(shading="ATTRIBUTE")``
   inspection, with optional chord-compensated body and inner-layer clearance
   passes.

Artist Entry Points & Verification
==================================

* Chat bar ``+ -> Model -> Character Studio``, ``View -> Angelo -> Character Studio``,
  Studio Command Palette (Character dock), or ``F3 -> Character Studio``.
* Host tests: ``tests/python/angelo_agent/test_native_char_studio_v330.py``
* Native Blender 5.3.1 suite: ``tests/python/angelo_agent/test_blender_char_studio_v330.py``
* Windowed GUI card suite: ``tests/python/angelo_agent/test_blender_char_studio_card_gui.py``

v3.3.0 Character Production Additions (Pillars 14–17)
-----------------------------------------------------

* **Evaluated-Pose Overlap Audit & CSV Report** (``char_measure`` with ``audit_pose_overlap=True`` / ``include_csv=True``,
  plus ``angelo.char_export_measure_csv``): audits non-adjacent triangle self-intersections (digits, nails, palms, torso)
  on the evaluated posed mesh while keeping ``char_measure`` strictly read-only, and formats/exports structured CSV tables.
* **Support-Plane Contact Lock & Contact-Preserving Pose Transfer** (``char_pose_support`` / ``angelo.char_pose_support``):
  pins lowest skin contact flush onto any support plane with zero bone stretching, and transfers static poses across
  differently rolled rigs via damped least-squares 2-bone IK.
* **Relightable Portrait Skin & Polar Iris PBR** (``char_portrait_skin_bake``): aligns front/side portrait photos via
  focal-regularized damped Gauss-Newton PnP (refusing degenerate fits), applies feature-masked delighting, z-buffered UV
  projection, UV-metric-scaled pore/Langer micro-normals, vermilion lip roughness, and polar de-glared iris extraction.
* **Morph-Preserving Character LOD0–LOD3** (``char_lod_chain``): builds LOD1–LOD3 chains via native ``meshoptimizer``
  with morph-importance protection, exact retained-vertex and normal/region-constrained barycentric shape-key transfer
  (preserving ``relative_key``, slider ranges, and drivers), and ``<=4``-bone motion-fitted skin reduction per LOD.
* **Khronos glTF 2.0 Conformance & Mechanical Sanitizer** (``gltf_conformance_check``): separates Khronos spec errors
  from game-profile warnings (typed-numeric-only NaN/Inf scan, sparse bounds, ``CUBICSPLINE``-safe quaternion checks) and
  optionally writes a mechanically sanitized copy to a new output file.
* **Mesh-to-Hair v2, Native C++20 Volumetric Groom, Anime 3D Blades & Maya XGen** (``mesh_to_hair_groom``,
  ``groom_stack_ops`` ``FIT_PREFAB_SCALP`` / ``EXPORT_XGEN``, ``angelo.export_groom_abc``, ``angelo.export_groom_xgen``,
  ``angelo.fit_prefab_scalp``): pairs Angelo's 5-zone
  chroma-key pipeline with the cross-platform C++20 native volumetric head/beard groom and Hair Cards v2 solver
  (``bf_intern_angelo_anyhair``, up to 64k curves, VRoid ``ANIME_BLADES`` & MetaHuman ``REALISTIC_LAYERS``,
  under-scalp root cap, Hair Dynamics scalp binding), 5 um adaptive cubic UE5 Groom v1.5 ``.abc``, and Maya XGen
  Classic cubic B-spline guides / Interactive Groom bundle export.

v4.0.0 Dynamic Foot Ground-Contact Deformation
----------------------------------------------

* **Dynamic Foot Ground-Contact Studio** (``char_foot_contact``, ``angelo.char_foot_contact_setup``,
  ``angelo.char_foot_contact_bake``, ``angelo.char_foot_contact_export``, plus ``toe_splay`` and
  ``coupled_arch_flatten`` in ``char_extremity_detail``):
  * Authors orthogonal per-foot BlendShapes (``SPLIT_4``: ``Angelo_FootHeelSquash_{L,R}``,
    ``Angelo_FootBallSquash_{L,R}``, ``Angelo_FootArchFlatten_{L,R}``, ``Angelo_FootToeSplay_{L,R}``,
    or unified ``COMBINED`` ``Angelo_FootContact_{L,R}``) covering calcaneal heel pad compression,
    metatarsal ball & toe-pad squash with lateral rim bulge, medial longitudinal arch flattening
    with Windlass elongation, and ray-coherent radial MTP toe spreading under pressure.
  * Wires zero-Python Blender C simple-expression drivers (``is_simple_expression=True``, safe with
    Auto Run Python Scripts disabled) reacting live to foot/toe bones or object height against a
    floor plane or animated ``floor_object``.
  * Bakes evaluated skin-pad clearance with bilateral single/double-support weight transfer, stance
    velocity gating, and asymmetric attack/release tissue damping into Blender 5.3 Slotted Actions
    for clean FBX/GLB export.
  * Exports an opt-in MIT cross-engine runtime package (``angelo_foot_contact_manifest.json`` plus
    drop-in **Unity C#**, **Godot 4 GDScript**, **Unreal Engine 5 C++**, and **Three.js / WebGPU**
    runtime components) for live game-engine floor-contact deformation across macOS, Windows, and Linux.

v4.0.0 Strand Hair Dynamics & Deforming-Mesh Collision
------------------------------------------------------

* **Strand Hair Dynamics Studio** (``hair_dynamics_sim``, **Hair Sim** tab in ``v27_char_card``, plus
  ``angelo.hair_dynamics_setup``, ``angelo.hair_dynamics_add_collider``, ``angelo.hair_dynamics_bake``,
  ``angelo.hair_dynamics_hand_sweep_test``, and ``angelo.hair_dynamics_remove``):
  * Runs on Blender 5.3's native Geometry Nodes XPBD Cosserat-rod ``Hair Dynamics`` solver in
    ``Physics (Experimental)`` mode identically across macOS, Windows, and Linux.
  * Automatically repairs overlapping/mirrored scalp UVs onto a dedicated ``Angelo_HairAttachUV``
    layer, writes exact barycentric ``surface_uv_coordinate`` and ``surface_normal`` on guide
    curves, installs ``Capture Rest Geometry`` at modifier slot 0 with ``add_rest_position_attribute``
    so roots track deforming skinned heads with sub-millimeter drift.
  * Splits articulated rigged hands into closed per-digit + palm bone-parented capsule proxies
    (and caps open boundary loops / strips Subsurf on open mesh colliders), auto-computes
    anti-tunneling substeps from collider speed and thickness, enables ``Edge Contacts`` for
    thin fingers/props, and orders ``Angelo_HairDynamics`` before non-swimming child strands
    followed by a post-child ``Angelo_HairChildPushout`` pass.
  * Offers calibrated ``SILK``, ``NATURAL``, ``COARSE``, and ``STYLED`` feel presets, ``DRAFT`` /
    ``GOOD`` / ``FINAL`` quality tiers, ``Custom Force`` wind, a one-click **Hand-Sweep Collision
    Test** fixture, and verified ``SimCacheStore('HAIR')`` ``.blob`` disk baking with staleness
    fingerprinting.

v4.1.0 Coupled Parametric Character Recipe & Millimeter Cross-Section Spec
--------------------------------------------------------------------------

* **Coupled Character Cascade** (``char_measure`` ``include_cross_sections=True`` &
  ``char_proportion_sculpt`` ``body_fat``, ``cross_section_table_mm``, ``cascade_garments``,
  ``cascade_trims``, ``cascade_hair``, ``skirt_length_scale``, ``hair_length_scale``,
  ``hair_hue_shift``, ``cascade_armature``; operator ``angelo.char_coupled_recipe``):
  * Captures an immutable ``_Angelo_ParamBase`` rest key so repeated ``body_fat`` and proportion
    edits evaluate cleanly from rest without compounding drift.
  * Extracts and fits 2D-art millimeter cross-section profiles (``width_mm`` / ``depth_mm`` along
    height ``z_ratio``), cascades body edits onto bound garments with clearance clamping, re-seats
    barycentric-Darboux-anchored trims & face curves at ``0.00 mm`` drift, scales/hues hair, and
    refits armature joints while saving ``angelo_char_recipe_v1`` metadata.
