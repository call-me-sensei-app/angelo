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
   ``garment_pattern_graph`` / ``angelo.garment_pattern_create`` / ``angelo.garment_import_pattern`` / ``angelo.garment_export_pattern``):
   drafts one of 14 parametric all-quad garment blocks around the selected
   avatar body (``OVERSIZED_TEE``, ``FITTED_TEE``, ``COLLARED_SHIRT``,
   ``HOODIE`` with 2-piece hood, ``TAILORED_BLAZER``, ``KIMONO_JACKET``, ``PLEATED_SKIRT``, ``ALINE_SKIRT``,
   ``TAILORED_TROUSERS``, ``CARGO_TROUSERS``, ``SHIFT_DRESS``, ``SCARF_RIBBON``,
   ``CAPE``, ``HARNESS_STRAPS``) with 6 built-in size charts (``XS``–``XL`` & ``ANIME_STANDARD``),
   imports/exports DXF-AAMA and SVG 2D patterns, and supports pattern extraction,
   tailoring edits (darts, pleats, elastic, pins, cut/split, mirror/clone), ease measurement,
   fit diagnostics, and intentional unequal-length seam gathering via ``planned_ba_ratio``
   (automatically preserving many-to-one gathered folds during seam welding). Alternatively, **Draw Panel** (``angelo.garment_draw_panel``) builds custom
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
   plasticity/tearing, Shape Key / PC2 baking, native loose-edge sewing springs
   (auto-detected in both ``deformable_physics_sim`` and **Live Grab Drape** with
   progressive ``ramp_seams`` rest-length closure for wide gathering gaps and
   optional ``remove_loose_edges`` post-drape cleanup), interactive Live Drape grabbing/pinning/shrinking, and
   native C++20/Metal/CUDA **Exact IPC** zero-self-intersection cloth, Finite-Cell volumetric soft bodies (on open
   or closed meshes), closed-shell ideal-gas inflatables (``pressure_preset`` / ``pressure_pa``), sharp-edge N/m
   tearing (``tear_strength_nm``), and drop-in Blender ``Cloth``/``Soft Body`` modifier ``.bphys`` point-cache
   baking (``solver_mode="IPC_EXACT"``, ``operation="BAKE_MODIFIER"``, ``angelo.ipc_bake_modifier``).
3. **2D Flat Retopo & Procedural Pattern-Free Shell** (``garment_flat_retopo`` /
   ``garment_procedural_shell`` / ``angelo.garment_flat_retopo`` / ``angelo.garment_procedural_shell``):
   flattens draped panels to 2D for quad retopology with live 3D barycentric transfer,
   or extracts pattern-free body shells, retargets across bodies, grows hems/sleeves,
   adds ruffles, sewing-driven gathered folds (``SEW_GATHER_FOLDS``: ``SKIRT_GATHER``
   wide detached skirt/panel + loose sewing springs, ``BRIDGE_RIMS`` opposing rim
   stitching, and ``SURFACE_TUCKS`` localized pinch-tuck threads with ``RADIAL``,
   ``STAGGERED_TUCKS``, or ``DIRECTIONAL_PLEATS`` bias + ramped drape), real 3D zipper teeth/sliders, distressed rips, pockets, stitching, and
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
6. **Sewing-Driven Gather Folds** (``garment_procedural_shell(SEW_GATHER_FOLDS)`` /
   ``deformable_physics_sim`` / ``garment_pattern_graph`` / **Gather & Sew** on
   the Garment Studio card): generates physically gathered skirts, ruffles,
   peplums, sleeves, and ruched tucks from loose sewing edges across macOS,
   Windows, and Linux. See :ref:`Sewing-Driven Gather Folds <sewing-gather-folds>`
   below.
7. **Stylized Planar Folds** (``garment_stylized_folds`` /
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
8. **Dynamic Wrinkle & Tension Maps** (``wrinkle_tension_maps`` /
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
9. **Dynamic Flex Folds & Stretch Shading** (``flex_folds_ops`` /
   ``angelo.flex_folds_place_zone``): adds zero-mesh-edit, pose-driven clothing
   creases and sheer fabric stretching via a post-armature Geometry Nodes
   anisotropic strain modifier (``Angelo_FlexFolds_GN``) + pure-C joint-bend
   drivers spliced non-destructively into Principled BSDF, Anime NPR, and
   ``ShaderNodeTexAngeloCloth`` (8 presets, ``DARKEN``/``MULTIPLY``/``REPLACE``
   blend modes, sheer-tights stretching + denser folds, 3D fold-zone gizmos,
   drawn crease strokes, resting-wrinkle suppression, safe ``PREVIEW_BEND``,
   verbatim 1-click ``REMOVE``, and MIT VRChat/Unity/UE5/Godot/Three.js/Quest
   runtime shader export).
10. **True Folded Pleats, Render-Time 3D Yarn Weave & Cloth Physics Sweep**
    (``garment_pattern_create`` ``pleat_style``/``pleat_depth_ratio``,
    ``deformable_physics_sim`` ``fold_memory``/``stiffness_scale``/``PARAM_SWEEP``/``INSPECT_SWEEP``/``APPLY_SWEEP_VARIANT``/``CLEAR_SWEEP``,
    ``garment_procedural_shell`` ``YARN_WEAVE_ADD``/``YARN_WEAVE_REMOVE``/``YARN_WEAVE_INSPECT``,
    ``angelo.garment_yarn_weave``, ``angelo.garment_cloth_sweep``): drafts true
    crossing-free overlapping flat-strip pleats (``KNIFE``, ``BOX``,
    ``INVERTED_BOX``, ``ACCORDION``) with per-row 1:1 unfolded metric UVs and
    monotonic localized Exact IPC crease ``fold_memory``, binds live render-time
    3D woven/knitted warp & weft yarn curves/tubes onto simulated cloth via native
    ``GeometryNodeSampleUVSurface`` + early ``GeometryNodeIsViewport`` LOD (with
    UV-chart isolation, hem-aware ``hem_stripes``, plaid, and backlit surface-frame
    micro-fuzz), and runs multi-variant stiffness × fold-memory drape sweeps with
    signed-dihedral pleat-retention telemetry, render-hidden 3D comparison galleries,
    and 1-click winner selection & application inside Garment Studio.

.. _sewing-gather-folds:

Sewing-Driven Gather Folds
==========================

The **Gather & Sew** collapsible section in Garment Studio (and
``garment_procedural_shell`` with ``operation="SEW_GATHER_FOLDS"``) drives
natural gathered pleats, ruffles, and ruched pinch folds from tension-only
loose sewing threads:

* **Modes**: ``AUTO`` (selects ``BRIDGE_RIMS`` when a second garment object or
  two detached islands exist, otherwise ``SKIRT_GATHER``), ``SKIRT_GATHER``
  (builds a world-space gathered panel with metric ``UVMap`` + packed
  ``UVMap_Packed`` and rim armature weights), ``BRIDGE_RIMS`` (sews two
  detached rims across one mesh or two selected meshes via ``garment_object``),
  and ``SURFACE_TUCKS`` (inserts non-overlapping pinch/ruching tucks on an
  ``OPENING``, ``MID_BAND``, ``SELECTION``, or ``VERTEX_GROUP``).
* **Tuck & Seam Control**: supports ``RADIAL``, ``STAGGERED_TUCKS``, and
  ``DIRECTIONAL_PLEATS`` distributions, ``LOOP_NORMAL`` opening orientation for
  rotated/scaled assets, ``angelo_sew_thread`` edge tagging (preserving user
  drawstrings/wires), unilateral tension-only progressive seam ramping
  (``ramp_seams``, ``loose_edge_filter="TAGGED_FIRST"``, ``has_floor="AUTO"``)
  across CPU/Accelerate, Metal, CUDA, and NumPy, and ``seam_finish``
  (``AUTO``/``BRIDGE_FACES`` watertight seam faces, ``KEEP_THREADS`` for live
  sculpting, or ``REMOVE``).
* **Interactive & Pattern Integration**: click **Stage for Live Drape** to
  attach tagged threads and anchor pins (``Angelo_GatherAnchor``) directly into
  **Live Cloth Drape** (``angelo.garment_live_drape``), or author unequal-length
  2D seams via ``planned_ba_ratio`` (``0.25..4.0``) in
  ``garment_pattern_graph`` with automatic gather-safe seam welding. Chain into
  ``garment_stylized_folds(PHYSICS_PLANAR_FINISH)`` for crisp stylized facets.

Agent native operations
=======================

All ten workflow stages are exposed as closed, transactional
``angelo_scene_program`` operations with staging, preview/apply/rollback,
single-step Undo, linked-library refusal, and quantitative topology and
penetration read-back:

* ``garment_pattern_create``: creates a staged aliased garment object around
  ``body_object`` from 14 blocks and 6 size charts, with true overlapping folded
  pleats (``pleat_style`` / ``pleat_depth_ratio``) and per-row unfolded metric UVs.
* ``garment_pattern_tools``: extracts 2D patterns, applies tailoring edits
  (darts, pleats, elastic, pins, mirror/clone, primitives), auto-arranges,
  measures ease, and diagnoses fit.
* ``garment_flat_retopo``: builds 2D flat retopology guides and transfers clean
  quad topology back to 3D via barycentric mapping.
* ``garment_procedural_shell``: extracts pattern-free body shells, retargets,
  grows hems, generates sewing-driven gathered folds (``SEW_GATHER_FOLDS``), adds zippers/rips/pockets/stitching, masks covered body faces, and binds/removes/inspects non-destructive render-time 3D yarn weave (``YARN_WEAVE_ADD`` / ``YARN_WEAVE_REMOVE`` / read-only ``YARN_WEAVE_INSPECT``).
* ``deformable_physics_sim``: runs unified Cloth/Soft-Body/Hair/Volumetric
  deformable physics (Apple Metal GPU / NVIDIA CUDA / Accelerate AMX / portable
  C++17 + 113K learned optimizer) with ST-kNN & DAT collision, Exact IPC
  zero-self-intersection CCD/Newton cloth (with localized crease ``fold_memory``
  & ``stiffness_scale``) & Finite-Cell volumetric soft bodies
  (``solver_mode="IPC_EXACT"``), multi-variant drape sweeps
  (``PARAM_SWEEP`` / read-only ``INSPECT_SWEEP`` / ``APPLY_SWEEP_VARIANT`` /
  ``CLEAR_SWEEP``), closed-shell ideal-gas inflatables
  (``pressure_preset`` / ``pressure_pa``), sharp-edge N/m tearing, drop-in
  Blender ``Cloth``/``Soft Body`` modifier ``.bphys`` baking
  (``operation="BAKE_MODIFIER"`` / ``MODIFIER_CACHE``), read-only
  ``operation="INSPECT_IPC"``, plasticity, tearing, and Shape Key / PC2 baking.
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
* ``flex_folds_ops``: installs post-armature anisotropic strain + pure-C
  joint-bend dynamic creases and sheer-stretch shading (``QUICK_SETUP``,
  ``CONFIGURE``, ``ADD_ZONE``/``UPDATE_ZONE``/``REMOVE_ZONE``,
  ``STAMP_DRAWN_CREASES``, ``RESTING_WRINKLES``, ``PREVIEW_BEND``,
  ``EXPORT_RUNTIME``, ``REMOVE``).

* **Multi-Tier Pleated Bell Skirts, Costume Haberdashery Trims & Radial Secondary Chains**:
  coaxial crossing-free multi-tier pleated bell skirts (``garment_pattern_create`` ``block="PLEATED_SKIRT"``
  ``tier_preset=IDOL_4_TIER|PETTICOAT_2_TIER|GOTHIC_3_TIER|ASYMMETRIC_PEPLUM`` or ``garment_procedural_shell``
  ``MULTI_TIER_SKIRT``), barycentric-Darboux-anchored all-quad costume trims (``COSTUME_TRIM_ADD`` /
  ``COSTUME_TRIM_INSPECT`` / ``COSTUME_TRIM_REMOVE``: ``RIBBON_BOW``, ``BRAIDED_CORD``, ``EPAULETTE_FRINGE``,
  ``LACE_RUFFLE``, ``STAR_ORNAMENT``), and one-click radial skirt/coat/ribbon spring-bone chains + thigh colliders
  (``rig_anim_studio_ops`` ``SECONDARY_CHAIN_BUILD`` / ``SECONDARY_CHAIN_INSPECT`` / ``SECONDARY_CHAIN_REMOVE``).

* **Tailor Mode Craft, Non-Destructive Finished View, Multi-Pass Adaptive IPC & ``AngeloSimNodeTree``**:
  Multi-seam 3D viewport Tailor Seam Picker (``angelo.garment_tailor_seam_modal`` with BLF ease gauge & Tab/A suggestion
  cycling) and ``garment_pattern_graph`` ``SUGGEST_SEAMS`` / ``APPLY_SEAM`` / ``TAILOR_INSPECT`` with ``GREEN``/``AMBER``/``RED``
  ease bands; analytic resolution-independent multi-ply seam allowances (``NONE``/``PRESSED_OPEN``/``TO_ONE_SIDE``/``FELLED``/``FRENCH``
  via ``SEAM_ALLOWANCE_SET``) and signed ``seam_fold_deg`` preserving explicit ``0.0°`` without rest-edge stretch; layered
  dressing (``START_FROM_FRAME`` / ``BACK_TO_FIRST_START`` preserving immutable flat-pattern rest tension, ``CHECK_FIT_SLIDE``,
  barycentric Darboux ``HOLD_WAIST``); elastic ``TOPSTITCH_ADD``/``TOPSTITCH_REMOVE`` IPC struts and 3D-bound
  ``TRIM_TACK_ADD``/``TRIM_TACK_REMOVE`` trims; non-destructive Blender 5.3 ``GeometryNodeMergePoints``
  ``FINISHED_VIEW_BUILD`` / ``FINISHED_VIEW_REMOVE`` / ``FINISHED_VIEW_INSPECT`` welding only authorized closed seam pairs
  with active plies/piping/handmade/exact lining & rim materials; multi-pass adaptive Exact IPC cloth refinement
  (``refine_passes=1..4``, ``REFINE_SHELLS``, ``RESTORE_COARSE_MESH``) with cloth/collider clearance & float32 certification,
  automatic Finished View suspend/rebuild, and compressed coarse backup; and native bidirectional ``AngeloSimNodeTree``
  visual pipeline graph synced 1:1 with Garment Studio & Physics cards.

Cache recovery
==============

In Physics Properties, **Bake with Angelo Exact IPC** writes a new generation
for the selected Cloth or Soft Body cache. **Restore Prev** verifies the
modifier and the external cache name, path and index before switching slots.
**Free Cache** follows the active slot's history back to its internal cache.
An ambiguous legacy attachment is refused. Save the document before baking
if you need a recoverable copy of frames held in memory.

For a saved document, Angelo records the expected files, frame count and
checksums. It imports a working copy and checks the actual frame count once
Blender has returned to memory playback. Keep the recovery directory if
Blender reports an incomplete import. Replace any missing or damaged frames
from a known good copy before retrying.

The simulation graph snapshots garment and groom caches before projecting
airflow settings onto the scene. It uses sibling files for atomic disk
replacement and retains previous airflow files until commit. Rollback errors
identify the affected caches and any retained recovery copies. A PC2 bake
requires an unused modifier name or an existing Angelo PC2 playback modifier.

Verification
============

* Host suites: ``tests/python/angelo_agent/test_native_garment_studio.py``,
  ``test_native_garment_pattern_retopo.py``, ``test_native_wrinkle_maps.py``,
  ``test_native_v410_sewing_gather_folds.py``, ``test_native_v410_ipc_physics.py``,
  ``test_native_v410_yarn_tailoring.py``, ``test_native_v410_parametric_character.py``,
  and ``test_native_v410_tailor_airflow_ipc.py``
  (pure-Python ``NO_NUMPY_OK`` import checks, all 13 garment blocks, quad-only
  and metric UV assertions, crossing-free folded pleats in Morton order, coaxial
  multi-tier skirts & Darboux costume trims, radial secondary spring chains, 3D yarn
  weave UV calibration & hem stripes, cloth sweep telemetry & ranking, 2D-to-3D
  barycentric transfer, unilateral stitch ramping & gather-safe weld protection,
  clean-fold filter, proxy-blended normals, Seam AO, LTR/RTL card layout, and
  schema validation).
* Native Blender suites: ``tests/python/angelo_agent/test_blender_garment_studio.py``,
  ``test_blender_garment_pattern_retopo.py``, ``test_blender_deformable_gpu.py``,
  ``test_blender_wrinkle_maps.py``, ``test_blender_v410_sewing_gather_folds.py``,
  ``test_blender_v410_ipc_physics.py``, ``test_blender_v410_yarn_tailoring.py``,
  ``test_blender_v410_parametric_character.py``, and ``test_blender_v410_tailor_airflow_ipc.py``
  (end-to-end 3-layer tailored outfit via ``angelo_scene_program``, 3D drawn
  surface panel, sewing-driven gathered skirts/rim bridges/surface tucks/Live
  Drape & watertight ``BRIDGE_FACES``, Metal GPU / Accelerate / NumPy 3-way physics parity,
  triangle budget check ``<= 4,500`` tris/garment, zero
  non-manifold edges, zero body penetration, PREVIEW/APPLY/Undo rollback, and
  linked-library refusal).
