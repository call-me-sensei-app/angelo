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
   - **Repair Clipping** reduces penetration using inverse-LBS rest-space clearance expansion (``REST_PUSH``),
     pose-driven ``CORRECTIVE`` Shape Keys (``corr_refit_<pose>``, ``CORRECTIVE_KEYS``), non-destructive covered-body
     mask expansion (``angelo_covered`` + ``MASK`` modifier, ``BODY_MASK``), or ``HYBRID``.
   - Always measures and reports exact ``pre_clipped_verts``, ``pre_max_penetration_mm``, ``worst_pose``,
     ``post_clipped_verts``, and ``post_max_penetration_mm`` without masking unresolved residual penetration.
4. **Export & Toggle** (``bpy.ops.angelo.cloth_refit_export``):
   - **Shape Key mode**: stores refit displacement non-destructively as ``Refit_<Avatar>`` over the original ``Basis``
     (or keeps ``Basis`` refitted with an ``Original_Fit`` key) and links matching body shape keys via ``shape_key_sync``.
   - **Avatar Toggle mode**: creates a custom toggle property on the armature or body driving garment viewport/render
     visibility alongside the coordinated covered-body ``MASK`` modifier so toggling clothing off cleanly reveals skin.

Choosing fabric
---------------

Select a single-user garment mesh in Object Mode and open **F3** > **Fabric Physics**.
The same editor is available in **Garment Studio** and under **Refit Options** in
**Clothing Refit**. Choose one of 16 presets or enter a short English description.

* "This is a leather jacket" selects **Jacket Leather** (620 g/m²). **Soft Leather**
  (390 g/m²), **Heavy Leather** (850 g/m²) and **Faux Leather** are separate choices.
  The three hide presets are artist estimates. Actual hides, seams and linings vary.
* "Silk" or "silk satin" selects **Charmeuse Satin**, with directional reflections.
  "Lightweight silk satin" selects **Silk Satin (88 GSM)**. Its weight, thickness,
  tensile response and bending length draw on
  `Kuijpers' S2 sample <https://pure.manchester.ac.uk/ws/portalfiles/portal/54590373/FULL_TEXT.PDF#page=151>`_.
  This preset averages bending rigidity across the two grain directions and uses
  Charmeuse Satin estimates for friction and damping.
  "Silk chiffon" or "sheer silk" selects a lighter, sheer weave. For a lined garment, select the lining separately
  and give it its own fabric. Keep the fabric picker on **Auto** for stacked fitting.
* **Stretch stiffness** and **Bend stiffness** are multipliers. At 1.0 the
  cloth uses the preset's stiffness at the selected weight. Higher values resist
  stretching and folding. Weight also affects bending. Thickness affects the gap
  between layers. Damping reduces residual motion. Body and fabric friction
  resist sliding. Fabric friction is used during layered fitting.
* **Hem support** affects a new moving-collider bake of pinned cloth with
  rest shape preservation enabled (the default). At 1, the fabric's bending length and
  **Bend stiffness** determine how strongly the edge recovers its folds.
  Use 0 for a free edge, or increase toward 4 to approximate a reinforced
  facing. The edge can swing and rotate. The solver approximates reinforcement
  through local shape constraints. The setting does not alter a static refit.
* **Apply realistic finish** assigns a new material to the active slot. Leave it
  off to keep existing artwork. Inspect the result in Material Preview or Rendered
  view. Solid view shows only the display color. Satin uses a procedural
  five-end weave with a four-over, one-under repeat. Align V with the warp
  and U with the weft. A bias cut belongs in the UVs. No extra rotation
  is applied by the shader. The lightweight preset has a softer reflection
  than charmeuse. Reapply the finish to update an older material. Saved
  materials are left alone until you choose to replace them.

**Save Fabric** stores the settings on the mesh. Run Drape or Refit again to
update the shape, or start a new live drape or animation bake. **Use preset defaults**
clears that garment's adjustments on save. An explicit fabric selection takes priority
over saved settings, then the pattern supplies the default. A different preset starts
with fresh controls. An imported garment without a fabric keeps the original fit workflow.
An explicit refit in chat can also select a preset, for example "Refit the jacket to the
avatar using jacket leather." Inspect the preview before applying. The optional surface
finish is a separate editor action.

For a supported garment, assign the edge held in place (such as a waistband)
to **angelo_pin** with weight 1.0. Use lower weights where the fabric should
give. Native fitting first clears the body and inner layers, then captures the
support positions. If collision pushes reverse an edge between supports,
the multilayer fit tries to redistribute those offsets among nearby displaced
pins before capture. This preserves the original cut and leaves clear anchors
alone during that step. Refit from the original pattern to update a garment
with a folded support, then bake again. Fitting limits stretch along connected
fabric paths and lets slack fold under gravity. Collision clearance can still
move a support.
An open waist without a pin group uses inferred support. If the fit receipt
reports ``converged=False``, compare the folds at 60 and 180 **Physics Steps**.
The latter allows up to one second of settling and can take longer on dense
meshes. A clear frame alone does not establish that the fabric has settled.
The Python fallback only has local stretch and bend constraints.

Select the character, props and any unsimulated garments that can touch the
cloth. Make the garment to simulate active. **Live Drape** takes a snapshot
of these mesh surfaces with their modifiers when the session starts. Restart
it after moving a prop. For animated contact use a timeline bake. The
**Colliders** field overrides the selected meshes when filled in. A separate
**Body** stays included. The surfaces drive the cloth in one direction.
Add a moving lining as a coupled target for interaction between two fabrics.

For native DAT cloth bakes keep collider topology stable and normals facing
out. Nearby fast motion can raise the substep count up to 32, so these
frames may take longer. Thinner surfaces or larger jumps may still require
more animation frames. Local limits resist collapsing diagonals and tight
folds along connected edges. Check the rest mesh before pinning it. A
crossing between fixed vertices cannot be resolved during the bake.
The solver samples contact between mesh vertices and estimates
the effect of subdivision. Inspect the evaluated mesh at the most extreme poses.
In Auto mode, the native moving-collider solver uses the analytical optimizer
for pinned cloth with one or more layers unless custom weights are supplied.
Explicit optimizer choices take precedence.

The solver distributes tension along connected runs of edges. It lets slack
fold and uses the local contact plane to slide cloth over a moving surface.
When an edge remains highly stretched or a fold collapses, the solver
rechecks tension and clearance on a copy of the frame before saving it.
It can run up to two more rounds if excess stretch is still decreasing.
These extra adjustments taper off near hard attachments and stay out
of the next frame's velocity.
The extra work can increase bake time. Garment Studio reports the largest
edge stretch ratio and the first frame that reached it. A value of 1.10×
means an edge extended by 10% over its rest length. Check that frame for
pulling at a pin, insufficient garment ease or a fold caught on a prop.
The cloth simulation result includes ``peak_stretch_ratio`` and
``peak_stretch_frame`` across all simulated layers at frame boundaries.
``max_stretch_ratio`` still describes the last frame only.

The native moving-collider solver uses **angelo_hem** to locate the edge
of each configured garment. Without this vertex group it uses closed,
unpinned boundaries connected to a pinned region, such as the free end of
a sleeve. Tag the hem explicitly on open panels or garments with cutouts.
The **Bending Group** scales the local response. A new bake is required
after adjusting support. Tearing, plasticity and soft attachment use their
own solver path without this constraint. Inspect folds for self-intersections
as well as checking clearance to the body and other garments.

Checking fit in motion
----------------------

Garment Studio and Refit use the active relative body shape keys in the rest pose.
For a transfer between avatars, supply the source body when available, especially
for cropped sleeves, unusual proportions or different rest poses. Keep the garment
oriented like its source. Without a source, Auto Fit estimates the original
size from the garment and assumes it faces the same direction as the target.

* With rest-pose matching enabled, Auto Fit follows the cloth from the cuff toward
  the shoulder. It uses the shoulder, elbow and wrist of each arm independently.
  On an unrigged body it looks for the wrist narrowing before the palm. Indistinct
  landmarks and missing cuff openings retain the angle-based alignment.
* Garment Studio gives long cuffs soft anchors in ``angelo_pin``. Both single and
  layered refits use this group by default. Specifying pin groups overrides it.
  Newly bound garments inherit **Preserve Volume** from the body's active armature
  modifier. Existing garment modifiers keep their settings.
* On sleeved garments, geodesic weight transfer limits how abruptly the
  upper arm can pull one endpoint of a short edge away from the other.
  Garment Studio includes paired panel edges during binding, before the
  cap and side seams are welded. Long sleeves finish with a straight cuff.
* Check that the wrists pass through both cuffs at rest and when reaching forward.
  A detached sleeve can pass a penetration scan. For a skirt, also check that the
  hem stretches smoothly between the legs during a stride. Geodesic transfer blends
  the influence of both legs on loose panels spanning the thighs.
* For rigged garments, use **Movement Clipping** and **Repair Clipping**
  with **Hybrid** to fit the moving shoulder. The repair relaxes stretched
  edges in the lifted arm, protects the garment openings and writes the
  result to left and right corrective keys. During forward motion the
  innermost sleeve can draw back toward its original patch of skin where
  the arm passes the chest. Inner garments are read-only obstacles while
  repairing an outer layer, so work from the inside out. If tight folds
  remain, the final corrective passes limit vertex pushes to the detected
  contacts and recheck the full pose list at the requested clearance.
* The additional face checks target small residual crossings on direct
  meshes with at most 16,000 cloth triangles and 60,000 obstacle triangles.
  Hidden body surfaces, topology changes and extra deformers retain their
  existing repair paths. The clearance scan can still flag close layers
  even where no triangle crosses another.
* Scan the intended poses after repair. The extended sweep checks the resulting
  corrections together at the requested clearance. Intermediate animation frames
  and extreme bends can still require artist adjustments.

Agent Scene-Program Verbs
-------------------------

All four workflows are exposed as typed transactional ``angelo_scene_program`` operations with Undo and linked-data
refusal, alongside standalone Robust Skin Weight Transfer:

* ``skin_weight_layer(operation="TRANSFER")`` (and ``bpy.ops.angelo.weight_transfer`` / **Geodesic Skinning & Playback**
  > **Transfer** tab / **Clothing Refit** > **Transfer Weights**): standalone, zero-geometry-edit harmonic skin weight
  transfer powered by bundled C++17 Eigen ``SimplicialLDLT`` with automatic pure-NumPy Jacobi-PCG fallback
  (``inpaint_mode="POINT"|"SURFACE"``, ``anatomy_guard="AUTO"|"ON"|"OFF"``, ``transfer_mask``, ``inpaint_mask``,
  ``invert_transfer_mask``, ``invert_inpaint_mask``, ``inpaint_threshold``, ``max_distance``, ``max_normal_angle``,
  ``smooth_strength``, ``max_influences``, ``preserve_rigid_islands``, ``bind_armature="AUTO"|"MATCH_SOURCE"|"WEIGHTS_ONLY"``).
  Couples double-walled garment shells to reduce lining drift, bridges detached trims/collars, mitigates armpit/thigh
  bleed on humanoid rigs, preserves locked & garment-only deform groups, and commits multi-target transfers atomically.
* ``cloth_refit_avatar``: profile-free alignment, cited-fabric XPBD cloth collision refit, alterations, Robust Inpaint
  (``weight_transfer_mode="ROBUST_INPAINT"``) or anti-leak geodesic weight repainting, and optional spring-bone hem
  tagging.
* ``cloth_refit_multilayer``: simultaneous coupled multi-layer drape (``L0 Underwear`` .. ``L4 Straps & Trim``) with
  real textile properties, spatial-hash self-collision, layer-priority outward separation, deterministic seeded
  variants, and shared-source Robust Inpaint or anti-leak geodesic weight transfer.
* ``cloth_refit_clipping_fix``: multi-pose clipping detection (``STANDARD``, ``UPPER_BODY``, ``LOWER_BODY``,
  ``FULL``, and ``EXTENDED`` with seated, squat, cross-reach, and overhead poses), automatic repair, and quantitative
  penetration receipt.
* ``cloth_refit_export_toggle``: non-destructive Shape Key / ``Original_Fit`` export, body shape-key sync, and toggle
  driver setup.

Known Limits
------------

* Refuses linked or library-overridden objects, meshes, armatures, and shape keys; make data local first.
* Bounded by vertex budgets (150,000 garment vertices; 250,000 body vertices) and 60 XPBD physics substeps per call.
* Extreme topological mismatches (e.g. non-humanoid quadruped bodies or multi-layer self-intersecting garments with zero
  separable shell) may leave residual penetration, which is reported truthfully in ``post_max_penetration_mm``.
