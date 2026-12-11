.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Stylized Hair
=============

Native stylized and anime hair authoring toolkit combining an interactive 3D viewport curve-to-wall drawing workflow,
a non-modal corner card, and five bounded typed scene-program operations. Open from chat bar
:menuselection:`+ --> Model --> Stylized Hair` or **F3** > **Stylized Hair** (``angelo.stylized_hair_card``).

Interactive 3D viewport workflow
--------------------------------

Start **Draw Stylized Hair Guides** from the card or **F3** > **Draw Stylized Hair Guides**
(``angelo.stylized_hair_draw``):

* **Left-drag**: draws a 3D hair guide curve with live endpoint/control-point welding (highlighted in amber when snapped)
  and optional projection onto Drawing Panels or the active scalp mesh with outward clearance. Each stroke pushes its own
  Undo step.
* **F / Shift+F** (``angelo.stylized_hair_bridge``): bridges newly drawn unbridged guide curves into a clean quad-strip
  hair wall with consistent outward normals and V-aligned hair UVs (``u`` across the wall, ``v`` from root ``0`` to tip
  ``1``). Hold **Shift+F** to retain the last curve for continuous strip chaining.
* **E** (``angelo.stylized_hair_thicken``): extrudes tapered outline-safe stylized volume thickness onto the active hair
  wall (Diamond, Crescent, Ribbon, Oval), preserving V-aligned UVs and smooth outward normals while protecting rigged
  character head meshes.
* **P**: toggles Drawing Panel surface snapping on or off while drawing.
* **L / Shift+L** (``angelo.stylized_hair_pose_lock``): locks the active character rig pose; press **Shift+L** to clear
  an active Pose Lock without baking.
* **B** (``angelo.stylized_hair_braid``): sweeps a modular all-quad link-based braid array along the last drawn guide.
* **Backspace / Ctrl+Z**: removes the last drawn guide curve or undoes the previous step cleanly.
* **1–4**: cycles the active cross-section profile (Diamond, Crescent, Ribbon, Oval).
* **Esc / Right-click**: cancels the in-progress stroke while drawing, or exits cleanly when idle.

Production features
-------------------

* **Drawing Panels** (``angelo.stylized_hair_panel``): generates curved 3D floating guide ribbons and shells
  (``FRONT_BANGS``, ``SIDE_LOCKS``, ``BACK_SHELL``, ``CROWN_CAP``, ``FREE_RIBBON``) anchored to a head or scalp mesh so
  drawn curves lock cleanly in 3D depth. Panels are shown with wire overlay and hidden from renders by default.
* **Pose Lock** (``angelo.stylized_hair_pose_lock``): snapshots the active character armature's posed linear-blend
  skinning (LBS) transforms while authoring hair curves or walls in posed viewport space, then maps authored hair
  vertices back into rest-bind space via exact per-vertex LBS inverse matrices and transfers normalized deform bone
  weights plus an LBS ``ARMATURE`` modifier.
* **Link-Based Braid Arrays** (``angelo.stylized_hair_braid``): generates interlocking all-quad procedural braid links
  (2, 3 or 4 strands) along a guide curve with configurable link count, helical twist, weave tightness, root/tip taper,
  and continuous V-aligned UVs.
* **Anime Hair Highlight** (``angelo.stylized_hair_highlight``): builds a customizable EEVEE Next and Cycles anime hair
  shader (root-to-tip ombre, comb-broken angel-ring band, view-dependent tilt, optional secondary highlight band) synced
  to Solid viewport display through ``material_display_sync.sync(..., CREATED)`` and exposed on both the **Stylized
  Hair** card and the **Anime & Stylized** card.

Typed scene-program operations
------------------------------

Five deferred ``angelo_scene_program`` verbs run strictly on disposable staged datablocks with atomic commit, rollback,
and Undo support:

* ``stylized_hair_panel``: builds a curved 3D Drawing Panel anchored to an optional read-only ``head_object``.
* ``stylized_hair_wall``: bridges 2–16 staged curves or inline ``guide_points`` into a quad-strip hair wall with
  optional live endpoint welding, scalp BVH clearance, profile thickness extrusion, and Pose Lock ``unpose_to_rest``.
* ``stylized_hair_braid``: sweeps a modular all-quad link-based braid array (3–64 links, 2–4 strands) along a staged
  ``curve``, inline ``guide_points``, or a default hanging spine.
* ``stylized_hair_highlight``: builds and assigns an EEVEE Next and Cycles anime hair highlight material to the target
  mesh while preserving any existing inverted-hull outline ink slot.
* ``stylized_hair_spec``: declarative Spec-Only multi-layer hair builder supporting three user-selectable
  ``construction_method`` styles:

  * **Hybrid Relief Sheets + Hero Clumps** (``HYBRID_SHEETS``, recommended default): continuous closed multi-tip
    crown/parting/nape sheets with sculpted ``strand_relief_mm`` waves (zero crown root zippers) paired with rounded
    5-rail ``spline_3d`` hero locks for bangs, ear framing, side waves, and wide crossing ribbons.
  * **Smooth Sculpted Sheets / Paint-Over Shell** (``SCULPTED_SHEETS``): HoYoverse-style continuous closed multi-tip
    hair sheets (``strand_relief_mm = 0``) with clean low-seam ``[0, 1]`` strand-aligned UVs and minimal accent locks —
    built for artists who prefer to hand-paint or texture-paint hair strands over a smooth anime shell, or target
    ultra-low mobile triangle budgets.
  * **Layered 3D Clumps** (``LAYERED_CLUMPS``): 100% individual volumetric Big/Medium/Small 5-rail ``spline_3d`` clumps
    layered inner-to-outer for maximum 3D silhouette depth, per-strand rigging, and physics simulation.

  Spec builds also support exact 2D reference-edge placement on ``spline_3d`` locks (``left_px`` / ``right_px`` paired
  with ``depths_mm`` or ``side_profile_px``), optional radial/cylindrical inter-layer clearance
  (``layer_clearance_mm``, ``clear_same_layer``, ``clear_layers``), automatic multi-view Lock-ID fragment auditing
  (``audit['id_matte_fragments']`` with ``allows_crossing`` for intentional X-crossings), whole-head map-structure
  fidelity auditing (``audit['map_structure_fidelity']`` flagging oversized slabs swallowing multiple reference locks
  and left-vs-right articulation asymmetry across all four views), multicolor hair-map guide extraction
  (``extract_map_lock_guides``), and the view-consistent comb-broken cel hair shader
  (``material.highlight_mode = "anime_comb"`` with 3D inter-lock AO, strand micro-fibers, and warm rim/curl catchlights).

Known limits
------------

* **Pose Lock deform stack**: Pose Lock requires a single active vertex-group Linear Blend Skinning (LBS) ``ARMATURE``
  modifier (``use_deform_preserve_volume=False``, ``use_bone_envelopes=False``) and refuses Dual Quaternion Skinning,
  bone-parented meshes, stacked armature modifiers, other active mesh deformers, singular/zero-scale pose bones, and
  unweighted target regions.
* **Linked and overridden datablocks**: every interactive operator and staged kernel refuses linked
  (``library is not None``) or library-overridden (``override_library is not None``) objects, meshes, armatures, and
  materials before mutating scene data.
* **Work budgets**: walls accept up to 16 guide curves (64 control points each, up to 64 length samples), and link-based
  braids are capped at 64 modular links per operation.
