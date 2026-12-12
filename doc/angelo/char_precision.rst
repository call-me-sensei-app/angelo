.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Character Precision
*******************

The Character Precision toolkit brings tactile character topology, reference
silhouette auditing, pose-space corrective deformation, and multi-layer hair
precision tools into one unified workflow.

Opening the tool
================

* Chat bar :menuselection:`+ --> Model --> Character Precision` (or **F3** >
  **Character Precision**): opens the non-modal corner card over the 3D view.
* **F3** > **Manual Surface Retopology**: interactive modal BVH surface-snapped
  retopology tool (**Click** surface dots, **Shift+Click** quad fill, **R**
  surface-locked relax, **M** L/R symmetry mirror, **Enter** finish).

Capabilities
============

1. **Manual Surface Retopology** (``angelo.retopo_surface_draw``): live BVH
   surface snapping onto a high-poly sculpt or scan, outward-wound quad build
   with optional X-symmetry, quad-ring surface loop insertion, boundary strip
   extension, and surface-locked Laplacian relax.
2. **Set Flow & Smart Extrude** (``mesh_set_flow``, ``mesh_smart_extrude``):
   centripetal Catmull-Rom cubic loop curvature fitting across surrounding
   rings, plus push-pull Smart Extrude with automatic side-wall merging,
   internal lamina-face cleanup, coplanar dissolve, and manifold welding.
3. **Pose-Space RBF Correctives** (``pose_rbf_corrective`` /
   ``angelo.pose_rbf_capture``) capture a sculpt at a particular bone rotation.
   Pose the character, duplicate the evaluated surface with the original
   vertex order, sculpt the duplicate and supply it as **Posed Target Mesh**
   (``source`` for the agent). Disable modifiers that change topology before
   capture. The tool converts the difference from the current pose back
   through Blender's deformation matrices, including Preserve Volume. Other
   active expressions stay separate. Check the result at the captured pose
   and at rest. The key can be mirrored across ``X = 0``.

   With only the armature enabled, omitting the sculpt captures the current
   relative shape-key mix. For additional modifiers, supply a sculpt to
   avoid the linear skinning approximation used by the source-free bake.
   Multi-pose quaternion weights use Gaussian, Multiquadric or Inverse
   Multiquadric kernels.
4. **5-View Reference Board Audit** (``ref_board_audit`` /
   ``angelo.ref_board_audit``): scores a character mesh across ``FRONT``,
   ``BACK``, ``LEFT``, ``RIGHT``, and ``TOP`` orthographic views for silhouette
   IoU, mean/p95/max outline distance in mm, 3D ``IN``/``OUT`` silhouette gap
   markers (rendered non-destructively in the viewport), and triangle budget
   compliance.
5. **Stylized Hair Layer Precision** (``hair_sculpt_layers.py``): outward
   collider normal auto-orientation, multi-collider + cumulative lower-layer
   clearance, clamped tip-tapered outlines, and 5-layer solo/exploded toggles.
6. **Character Conform** (``character_conform`` / ``angelo.char_conform_card``):
   wraps any clean base head or body mesh (plus rig, shape keys, eyeballs, and
   garments) onto a 3D target mesh or 2D turnaround silhouettes while preserving
   source topology, UVs, and open eye/lip/neck edge loops. For orthographic
   turnarounds, include a front view with both eyes visible and a profile
   showing the chin and throat. Use a clean head outline. Hair, glasses
   and clothing in the mask can change the shape of the fitted head.
   The solver uses edges on both sides of the front image to distinguish
   the eye openings from a stronger brow. For softer edges it checks for
   matching lid spans and local contrast in both eyes. When both rims fit
   a sharp pair of image features to within one working pixel, the solver
   resists larger drifts in the front view. Depth stays free. A pin or
   lock on either rim disables this extra constraint.
   A gradual change from a brighter chin to a darker neck can guide the
   jaw if it rises consistently on both sides. A smooth temple bounds
   ear spread. The source supplies ear shape when the outline hides it.
   The solver adjusts the mouth when it finds both a lip line in the
   image and a matching crease on the mesh.
   When the profile also shows a distinct eye and lip crease, the solver
   checks their heights against the front view. If both suggest a similar
   vertical shift, it applies half the smaller shift to both features.
   This keeps their spacing intact. Ambiguous or conflicting evidence
   leaves the front measurements unchanged.
   With silhouettes alone it skips these image-based adjustments.
   The profile guides the nose bridge and jaw. The front outline limits
   neck width where the collar meets the jaw. Custom landmark picks also
   guide the final head pass. Use ``PIN_WORLD`` for vertices that must
   remain fixed. A second pass over the jaw and neck can redistribute
   compressed rows at the nape. Both passes share a displacement limit.
   If the extra pass fails its geometry checks, the first fit stands.

   The head pass finds real openings before separating the neck from the
   jaw. It reduces the pull of the narrower neck outline where neighbouring
   vertices disagree about that boundary. With a profile and a front or
   back outline, the head pass compares bends between neighbouring
   triangles with the curvature around each source edge. It checks
   inward and outward bends separately.
   On the sides of the jaw and neck, it first softens broader ripples
   in proportion to the extra bending. The pass accounts for local edge
   spacing so a coarse mesh does not spread the correction farther.
   It then reduces sharp creases on the jaw, neck and scalp. This protects
   the fitted outlines, open edges, ears, cavities and pins. At a compressed
   nape it allows up to half a pixel of depth adjustment on the profile
   edge, while preserving the signed area of already compressed faces.
   If a triangle folds, the pass restores its neighbourhood and checks
   the whole surface again. Inspect the area below each ear and
   the back of the neck. A pair of outlines leaves the curvature between
   those views uncertain.

   In 3D, Balanced and Tight Sculpt recover local detail on nearby surfaces
   with compatible normals. The correction accounts for the remaining
   distance to the original hit as the vertex moves. It respects protected
   rims, stays within the local target plane on free exterior vertices and
   leaves initially distant matches out of the detail pass. Soft keeps the
   smoothed correction. The solver checks for local triangle folds after
   projection and pinning and attempts local repairs. If compressed
   triangles compete for space, a final attempt addresses only inverted
   faces and keeps the result only if all local folds clear.

   For a closed head with a much shorter neck, Balanced and Tight Sculpt
   can also shorten and taper the excess collar below the target cut.
   A second step follows the nearest surface. Its travel decreases near
   the cut and around compressed triangles. Open rims, protected vertices
   or locks in that area prevent the taper.
   The solver rejects harmful changes in edge length, collapsed faces,
   local folds and any increase in distance to the target. The reported
   distances include the remaining collar. Check the result at the base
   of the neck before attaching a body.

   If neither eye is found and no eyeball positions are supplied, the
   solver can retry using head width at eye level. It accepts this pair
   only when both recesses are deep and similar in size and height.
   For closed sockets with a clear pocket, the solver maps lid positions
   relative to each opening's width and height. This lets the corners
   follow a change in eye shape without pulling the whole temple along.
   An open eye boundary gives no measurement of the depth of a closed
   source pocket. If the first fit exposes a patch of the pocket's back
   surface, the solver can try the original socket depth once. It keeps
   that fit only when visibility, rim error and exterior distance improve
   without worsening the landmark, silhouette or orientation checks.
   The tool warns when it uses this alternative. Check eyeball clearance
   because preserving the pocket may increase interior distances.

   UV matching measures folds while keeping the supplied correspondence on
   unpinned vertices. A low surface error or zero local folds cannot rule out
   intersections between distant parts of a mesh. Inspect the eye sockets,
   mouth, ears and neck from a three-quarter view before accepting a fit.
7. **Transfer Rig & Skinning** (``rig_transfer`` / ``angelo.rig_transfer_card``):
   target-topology-preserving complement to Character Conform that wraps a
   disposable copy of a rigged donor mesh (or the built-in clean-room Angelo
   Studio Donor Rig with 52 base bones, 12 COR helper bones (64 bones total), and 8 volume-preserving
   corrective shape keys) onto an unrigged target character mesh without altering
   target geometry, UVs, or materials. Supports 5-finger per-digit alignment,
   anatomical cross-section joint-pivot centering, 3-factor confidence-masked
   part/digit-isolated harmonic weight inpainting, cross-topology corrective
   shape-key and non-scripted native driver transfer (with safe AST compilation
   of linear scripted drivers), interactive 3D viewport joint-pivot nudging
   (``angelo.rig_transfer_joints_modal``) with 1-click Refit and Revert, and
   optional worn-garment cascade. Studio corrections follow the skin weights
   of the affected limb. Rolling a bone around its length leaves the elbow,
   knee, shoulder and hip bend drivers unchanged. If a dense donor needs a
   nearest-vertex fallback, the search runs on compatible body parts and digits.

Verification
============

* Character Conform has host tests in
  ``tests/python/angelo_agent/test_native_char_conform.py`` for projection,
  paired eye and lip evidence, chin shading, ear visibility, socket
  proportions, neck width, landmark fitting, cavity clearance, surface
  bending, jaw and mouth separation, front and profile registration,
  eyelid drift, compressed neck rows, slanted cuts, fallback after a
  rejected refinement, lock weights and triangle orientation.
  Run the native ``test_blender_char_conform`` suite through
  ``tests/python/angelo_agent/run_native_suites.py`` to exercise the card,
  agent action, rig and shape-key transfer, and Undo.

* Host suite: ``tests/python/angelo_agent/test_native_char_precision.py``
  (pure-Python ``NO_NUMPY_OK`` import checks, Catmull-Rom Set Flow curvature
  fitting, multi-pose quaternion RBF exactness & antipodal safety, inverse-LBS
  and X-mirror math, 5-view orthographic rasterization & IoU/gap detection,
  ``CharPrecisionCard`` LTR/RTL layout, and schema validation).
* Native Blender suite: ``tests/python/angelo_agent/test_blender_char_precision.py``
  (manual BVH surface retopology on a sphere head, staged ``mesh_set_flow`` &
  ``mesh_smart_extrude`` commit + Undo, multi-axis posed shoulder
  ``pose_rbf_corrective`` with L/R mirror verification, 5-view
  ``ref_board_audit`` with known deformation gap detection, and hair layer
  clearance/outline/solo-explode verification).
