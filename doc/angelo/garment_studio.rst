.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Garment Studio
**************

Garment Studio authors clean, game-ready tailored clothing directly inside
Angelo from parametric 2D patterns or custom 3D surface panels. Every pattern
panel is constructed as an all-quad mesh with 1:1 real-world metric pattern UVs
(``UVMap``) and packed texture-atlas UVs (``UVMap_Packed``), sewn and draped
under cited real-world textile physics with self-collision and anti-leak
geodesic skinning, refined into bold clean-fold stylized quads with
proxy-blended smooth normals, and finished with clamped trim, rigid hardware,
Seam AO, stylized fabric shading, and weighted inverted-hull outlines.

Opening the tool
================

* Chat bar :menuselection:`+ --> Model --> Garment Studio` (or **F3** >
  **Garment Studio**): opens the non-modal corner card over the 3D view.
* **F3** > **Draw Garment Panel on Surface** (or **Draw Panel** on the card):
  interactive modal 3D surface drawing tool with live BVH raycast projection
  and L/R mirroring (**M**).
* **F3** > **Sketch Stylized Cloth Folds** (or **Stylized Folds** > **Sketch Folds**
  on the card): interactive modal 3D fold sketch tool with cyan **Peak** (**P**)
  and yellow **Valley** (**V**) strokes, L/R mirror (**M**), depth adjustment
  (**[** / **]**), auto-clean clamped fold bevel, and ordered
  ``WeightedNormal`` + ``Subdivision Surface`` shading.

Workflow stages
===============

1. **Draft Pattern & Pattern I/O** (``garment_pattern_create`` / ``garment_pattern_tools`` /
   ``angelo.garment_pattern_create`` / ``angelo.garment_import_pattern`` / ``angelo.garment_export_pattern``):
   drafts one of 13 parametric all-quad garment blocks around the selected
   avatar body (``OVERSIZED_TEE``, ``FITTED_TEE``, ``COLLARED_SHIRT``,
   ``HOODIE`` with 2-piece hood, ``TAILORED_BLAZER``, ``PLEATED_SKIRT``, ``ALINE_SKIRT``,
   ``TAILORED_TROUSERS``, ``CARGO_TROUSERS``, ``SHIFT_DRESS``, ``SCARF_RIBBON``,
   ``CAPE``, ``HARNESS_STRAPS``) with 6 built-in size charts (``XS``–``XL`` & ``ANIME_STANDARD``),
   imports/exports DXF-AAMA and SVG 2D patterns, and supports pattern extraction,
   tailoring edits (darts, pleats, elastic, pins, cut/split, mirror/clone), ease measurement,
   and fit diagnostics. Alternatively, **Draw Panel** (``angelo.garment_draw_panel``) builds custom
   all-quad panels directly from clicked avatar-surface points.
2. **Sew, Drape & Unified Deformable Physics** (``garment_sew_drape`` / ``deformable_physics_sim`` /
   ``angelo.garment_sew_drape`` / ``angelo.garment_live_drape`` / ``angelo.deformable_simulate``):
   pulls pattern seam pairs together and drapes the garment (alone or
   simultaneously with stacked multi-layer garments) over the avatar body using
   cited ISO/ASTM textile parameters from the 12-fabric library, gravity,
   ST-kNN VT/EE & DAT self/body collision, deterministic seeded variants, anti-leak
   geodesic weight painting, and optional spring-bone hem tagging
   (``angelo_spring_hem``). Unified Cloth / Soft-Body / Hair / Volumetric
   Deformable Physics runs on built-in Apple Metal GPU, NVIDIA CUDA (CUDA builds),
   Apple Accelerate AMX, and portable C++17 (with optional runtime plugin hooks for
   AMD HIP and Intel oneAPI where installed), paired with the bundled 113,574-parameter
   Apache-2.0 learned optimizer, active-set strain limiting (CPU/Metal/CUDA), in-place
   O(N) refittable layer BVHs with quality-triggered rebuilds, ordered-layer directional
   tri-vs-tri prism witness polish (barycentric bounded clearance, same-side body-frame
   guards, group-locked seam welds, monotone Lipschitz feathering, and independent
   geometric + directional residual verification), opt-in deterministic local sleep
   (``local_sleep_steps`` in analytical mode with static colliders; floor contact uses
   hard unilateral z-clamping without separate tangential floor friction, and in multi-layer
   draping hard body/inter-layer contact takes precedence over soft inferred pins while rigid
   islands remain locked) plus interactive Live Drape ``Settled · Idle`` viewport hysteresis,
   plasticity/tearing, Shape Key / PC2 baking, and interactive Live Drape grabbing/pinning/shrinking.
3. **2D Flat Retopo & Procedural Pattern-Free Shell** (``garment_flat_retopo`` /
   ``garment_procedural_shell`` / ``angelo.garment_flat_retopo`` / ``angelo.garment_procedural_shell``):
   flattens draped panels to 2D for quad retopology with live 3D barycentric transfer,
   or extracts pattern-free body shells, retargets across bodies, grows hems/sleeves,
   adds ruffles, real 3D zipper teeth/sliders, distressed rips, pockets, stitching, and
   non-destructive covered-body masking.
4. **Clean Quads & Normals** (``garment_quad_finalize`` /
   ``angelo.garment_quad_finalize``): welds matching seam boundaries into a
   manifold all-quad cloth shell, applies a curvature-preserving clean-fold
   filter that removes micro-noise chatter while preserving major silhouette
   folds and pleats, builds 1:1 metric + packed UVs, writes proxy-blended
   smooth custom normals for clean cel shading terminators, and computes
   ``angelo_seam_ao``, ``angelo_panel_id``, and ``angelo_fold_mask`` attributes.
5. **Trim, Hardware & Shading** (``garment_trim_shade`` /
   ``angelo.garment_trim_shade``): adds clamped 2-ring rolled hems (never
   double-walling the full cloth shell), optional standalone structured collars,
   uniform tubular seam piping, rigid-frame hardware (``BUTTONS``, ``ZIPPER``,
   ``BUCKLES``), a calibrated stylized fabric shader (EEVEE Next & Cycles
   reading live ``angelo_seam_ao``), and a clamped vertex-weight-driven
   inverted-hull outline.
6. **Stylized Planar Folds** (``garment_stylized_folds`` /
   ``angelo.garment_stylized_folds`` / ``angelo.garment_sketch_folds``):
   produces crisp planar stylized cloth folds either via direct polygon fold
   cutting (``SKETCH_CUT``: cuts Peak/Valley polylines across mesh faces,
   offsets silhouette peaks and valleys with optional body-clearance clamping,
   and runs clamped BMesh fold beveling with automatic corner-overlap artifact
   cleanup) or via **Physics-Drape Planar Fold Finish**
   (``PHYSICS_PLANAR_FINISH``: detects real physics-draped crest and valley
   crease chains from dihedral curvature and bevels them cleanly without faking
   the drape), finishing with ordered ``WeightedNormal`` (``Face Area & Angle``,
   weight 50, threshold 0.01, Keep Sharp) followed by Catmull-Clark
   ``Subdivision Surface`` (1/2) or optional baked game-ready split normals.
7. **Dynamic Wrinkle & Tension Maps** (``wrinkle_tension_maps`` /
   ``angelo.wrinkle_tension_maps`` / ``angelo.wrinkle_export_pack``):
   drives real-time dynamic cloth folds and facial wrinkles on clean low-poly
   meshes without runtime cloth simulation. Installs a zero-Python Geometry
   Nodes edge-strain modifier (``Angelo_Wrinkle_Tension``) writing live
   ``angelo_tension_compress`` and ``angelo_tension_stretch`` vertex attributes
   from rest edge lengths (``angelo_rest_edge_len``), bakes physics-simulated
   or shape-key tangent-space ``Normal_Rest``, ``Normal_Compress``,
   ``Normal_Stretch``, ``Wrinkle_AO``, and 4-channel ``Wrinkle_Regions_RGBA``
   maps into packed Blender images, wires a live EEVEE Next / Cycles
   wrinkle-blending shader, and exports clean PNG + ``wrinkle_pack.json``
   packs for real-time game engines.

Agent native operations
=======================

All ten workflow stages are exposed as closed, transactional
``angelo_scene_program`` operations with staging, preview/apply/rollback,
single-step Undo, linked-library refusal, and quantitative topology and
penetration read-back:

* ``garment_pattern_create``: creates a staged aliased garment object around
  ``body_object`` from 13 blocks and 6 size charts.
* ``garment_pattern_tools``: extracts 2D patterns, applies tailoring edits
  (darts, pleats, elastic, pins, mirror/clone, primitives), auto-arranges,
  measures ease, and diagnoses fit.
* ``garment_flat_retopo``: builds 2D flat retopology guides and transfers clean
  quad topology back to 3D via barycentric mapping.
* ``garment_procedural_shell``: extracts pattern-free body shells, retargets,
  grows hems, adds zippers/rips/pockets/stitching, and masks covered body faces.
* ``deformable_physics_sim``: runs unified Cloth/Soft-Body/Hair/Volumetric
  deformable physics (Apple Metal GPU / Accelerate AMX / portable C++17 +
  113K learned optimizer) with ST-kNN & DAT collision, plasticity, tearing,
  and Shape Key / PC2 baking.
* ``garment_sew_drape``: sews seam pairs and drapes the target garment
  (optionally alongside ``garments`` in one coupled multi-layer solve).
* ``garment_quad_finalize``: welds seams, cleans micro-folds, packs UVs,
  blends smooth cel normals, and writes Seam AO / Fold Mask attributes.
* ``garment_trim_shade``: installs rolled hems, collar, piping, rigid hardware,
  stylized fabric shader, and clamped weighted outline.
* ``garment_stylized_folds``: runs direct polygon fold cutting (``SKETCH_CUT``),
  physics-draped crease sharpening (``PHYSICS_PLANAR_FINISH``), or stack setup
  (``STACK_ONLY``) with ``WeightedNormal`` -> ``Subdivision Surface`` or baked
  planar split normals.
* ``wrinkle_tension_maps``: installs the live Geometry Nodes tension modifier,
  bakes physics/shape-key tangent-space wrinkle normal maps and RGBA masks into
  packed images, and wires the live wrinkle-blending shader.

Verification
============

* Host suites: ``tests/python/angelo_agent/test_native_garment_studio.py``,
  ``test_native_garment_pattern_retopo.py``, and ``test_native_wrinkle_maps.py``
  (pure-Python ``NO_NUMPY_OK`` import checks, all 13 garment blocks, quad-only
  and metric UV assertions, 2D-to-3D barycentric transfer, clean-fold filter,
  proxy-blended normals, Seam AO, LTR/RTL card layout, and schema validation).
* Native Blender suites: ``tests/python/angelo_agent/test_blender_garment_studio.py``,
  ``test_blender_garment_pattern_retopo.py``, ``test_blender_deformable_gpu.py``,
  and ``test_blender_wrinkle_maps.py``
  (end-to-end 3-layer tailored outfit via ``angelo_scene_program``, 3D drawn
  surface panel, Metal GPU / Accelerate / NumPy 3-way physics parity,
  triangle budget check ``<= 4,500`` tris/garment, zero
  non-manifold edges, zero body penetration, PREVIEW/APPLY/Undo rollback, and
  linked-library refusal).
