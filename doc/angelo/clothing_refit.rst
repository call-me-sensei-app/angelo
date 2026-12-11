.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Clothing Refit
==============

Profile-free avatar clothing refit toolkit for fitting any garment mesh onto any humanoid avatar body without
conversion profiles. Open from chat bar :menuselection:`+ --> Rig --> Clothing Refit` or **F3** > **Clothing Refit**
(``angelo.cloth_refit_card``).

Workflow
--------

1. **Select the target avatar body mesh and garment mesh** in the 3D view (use **Swap Roles** on the card if
   auto-detection picks the opposite role).
2. **Refit & Physics** (``bpy.ops.angelo.cloth_refit``):
   - Infers torso cross-sections, anatomical landmarks, and A-pose / T-pose rest arm angles directly from the target
     body mesh and optional armature (or source-to-target body correspondence when a source body is provided).
   - Runs a deterministic XPBD cloth solver with stretch/bending preservation, body BVH collision clearance, optional
     ease, hem lift/drop, and soft pin vertex groups.
   - Detects small disconnected rigid trim islands (buttons, buckles, badges, hardware) and carries them on rigid local
     surface frames so they never shear during refit.
   - Repaints bone weights via surface-projected + Gaussian multi-neighbor sampling, topological Laplacian smoothing,
     unified rigid-island centroid weighting, and optional max-4-bone pruning/normalization for game and social engines.
3. **Movement Clipping** (``bpy.ops.angelo.cloth_refit_clipping``):
   - **Scan Poses** runs a read-only multi-pose test battery (arms raised, arms forward, torso twist, crouch bend,
     shoulder shrug, plus optional custom frame range) using evaluated posed meshes and BVH penetration queries.
   - **Repair Clipping** eliminates penetration using inverse-LBS rest-space clearance expansion (``REST_PUSH``),
     pose-driven ``CORRECTIVE`` Shape Keys (``corr_refit_<pose>``, ``CORRECTIVE_KEYS``), non-destructive covered-body
     mask expansion (``angelo_covered`` + ``MASK`` modifier, ``BODY_MASK``), or ``HYBRID``.
   - Always measures and reports exact ``pre_clipped_verts``, ``pre_max_penetration_mm``, ``worst_pose``,
     ``post_clipped_verts``, and ``post_max_penetration_mm`` without masking unresolved residual penetration.
4. **Export & Toggle** (``bpy.ops.angelo.cloth_refit_export``):
   - **Shape Key mode**: stores refit displacement non-destructively as ``Refit_<Avatar>`` over the original ``Basis``
     (or keeps ``Basis`` refitted with an ``Original_Fit`` key) and links matching body shape keys via ``shape_key_sync``.
   - **Avatar Toggle mode**: creates a custom toggle property on the armature or body driving garment viewport/render
     visibility alongside the coordinated covered-body ``MASK`` modifier so toggling clothing off cleanly reveals skin.

Agent Scene-Program Verbs
-------------------------

All three workflows are exposed as typed transactional ``angelo_scene_program`` operations with Undo and linked-data
refusal:

* ``cloth_refit_avatar``: profile-free alignment, XPBD cloth collision refit, alterations, and weight repainting.
* ``cloth_refit_clipping_fix``: multi-pose clipping detection, automatic repair, and quantitative penetration receipt.
* ``cloth_refit_export_toggle``: non-destructive Shape Key / ``Original_Fit`` export, body shape-key sync, and toggle
  driver setup.

Known Limits
------------

* Refuses linked or library-overridden objects, meshes, armatures, and shape keys; make data local first.
* Bounded by vertex budgets (150,000 garment vertices; 250,000 body vertices) and 60 XPBD physics substeps per call.
* Extreme topological mismatches (e.g. non-humanoid quadruped bodies or multi-layer self-intersecting garments with zero
  separable shell) may leave residual penetration, which is reported truthfully in ``post_max_penetration_mm``.
