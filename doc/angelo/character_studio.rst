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
* **Mesh-to-Hair v2 & UE5 Groom Alembic v1.5** (``mesh_to_hair_groom``, ``angelo.export_groom_abc``): adds 5-zone head
  and facial hair (``head_hair``, ``mustache``, ``beard``, ``stubble``, ``eyebrows``) with FUE acute-angle root emergence,
  watertight scalp-dome closure + matrix-free PCG Dirichlet dermal reconstruction, 3-stage linear despill, and verified
  UE5 Groom v1.5 Ogawa ``.abc`` export.
