.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Stylized Hair
=============

Native stylized and anime hair authoring toolkit combining an interactive 3D viewport curve-to-wall drawing workflow,
a non-modal corner card, strand painting and six typed scene-program operations. Open from chat bar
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

Hair Texture
------------

Finish shaping the hair and apply any highlight shader first. Each lock needs a UV island with **U** across
its width and **V** increasing from root to tip. Hair walls already have these UVs. Separate islands can overlap.

#. In Object Mode, select the hair mesh and the material slot to paint. Open **Hair Texture** from the
   **Stylized Hair** card or use **F3** > **Hair Texture**. This opens the **Hair** tab in the 3D Viewport sidebar.
#. Optionally add **Gradient**. Pick two colors and choose **Root to Tip**, **Across**, or **Height**.
   Height runs from top to bottom in the mesh's local Z direction across the whole slot. Use
   **Vary per Strand** to vary hue, saturation and value. The same **Seed** repeats the tints.
   A **Fill** layer uses one color.
#. Add **Marks**, choose **Color** and **Tip**, then click **Paint Hair Texture**. Draw across a lock and
   release. The line extends to both edges and the color fills toward the tip. **Root** fills the other side.
   **Loop** fills a closed shape. **Brush** paints a line. Press **Esc** to cancel a drag or leave the tool.
#. Use **Flip Last** to reverse an open fill or **Undo Last** to remove the selected layer's last stroke.
   To put a glint inside the fill, add another **Marks** layer, set **Clip to** to the fill's layer,
   then paint with **Brush**. Flipping the fill also moves the clipping boundary.

Use **Settings** for opacity and a white or black starting mask. **Hide** and **Reveal** edit that mask.
**Erase** removes paint on a Marks layer. An anchor must stay below its clipped layers.

The first edit creates a separate UV map and a private material for the slot. The packed image and editable
layers travel with the blend file. Material Preview shows the painted colors as emission over the original
shader. Lower the layer opacity to let more of the shader through. Replacing the material detaches the layers.
Changes to topology, UVs or face assignments can invalidate the map. Restore the original layout to resume edits.

Typed scene-program operations
------------------------------

Six ``angelo_scene_program`` operations run on staged data with atomic commit, rollback and Undo support.

* ``stylized_hair_panel``: builds a curved 3D Drawing Panel anchored to an optional read-only ``head_object``.
* ``stylized_hair_wall``: bridges 2–16 staged curves or inline ``guide_points`` into a quad-strip hair wall with
  optional live endpoint welding, scalp BVH clearance, profile thickness extrusion, and Pose Lock ``unpose_to_rest``.
* ``stylized_hair_braid``: sweeps a modular all-quad link-based braid array (3–64 links, 2–4 strands) along a staged
  ``curve``, inline ``guide_points``, or a default hanging spine.
* ``stylized_hair_highlight``: builds and assigns an EEVEE Next and Cycles anime hair highlight material to the target
  mesh while preserving any existing inverted-hull outline ink slot.
* ``stylized_hair_texture`` edits a named layer in one material slot. Use ``ADD``, ``UPDATE``, ``MOVE``,
  ``REMOVE``, ``STROKE``, ``FLIP_LAST`` or ``UNDO_LAST``. A color stroke creates a missing Marks layer.
  Strand numbers start at zero in first-face order within the slot. Points are normalized UV pairs within
  that strand. Colors are linear RGBA. This example paints the first lock on a previously created wall.

.. code-block:: json

   {
     "kind": "stylized_hair_texture",
     "target": "$wall",
     "parameters": {
       "operation": "STROKE",
       "layer": "Tips",
       "stroke": {
         "mode": "TIP",
         "strand": 0,
         "color": [1, 0.28, 0.09, 1],
         "points": [[0.1, 0.6], [0.5, 0.4], [0.9, 0.6]]
       }
     }
   }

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

Refine a JSON hairstyle in v2.5.0
---------------------------------

Keep the layer and lock JSON as the source of truth. Pass its contents as the
``spec_json`` string in ``stylized_hair_spec`` with the bound head, collider and camera
handles. For relative masks, set the operation's ``base_dir`` to the directory containing
the JSON. Match ``img_w`` and ``img_h`` to the square-pixel reference plates. Preview
and Apply use these dimensions for projection and restore the staged render settings
afterwards. Check ``mask_warnings`` for missing views. If no shell mask loads, the
builder fits a scalp from the head or skips a volume shell. The report lists up to
eight affected layers and eight missing bound views per layer.

Use ``angelo_scene_program`` in ``PREVIEW`` mode to inspect the result.
Start with ``"silhouette_fairing": {"max_shift_mm": 0}`` at the top level. This measures
the finished locks and sheet strands without moving any vertices. Read the six largest
remaining turns in ``silhouette_fairing.worst``. Each entry identifies a layer, lock
``id``, zero-based ``strand`` and ``ring``, normalized ``v``, and the center or edge rail.
An intentional curl can have a large turn.

For example, to soften the lower half of one cheek curl, add this field to the lock.

.. code-block:: json

   {
     "silhouette_fairing": {
       "max_shift_mm": 2,
       "target_turn_deg": 25,
       "range_v": [0.5, 1]
     }
   }

* Omit the field to inherit the parent setting. A layer or lock object replaces
  the complete inherited value. Use ``false`` to disable it. Omission everywhere
  retains the original build. Cap geometry, accessories and source paths are unchanged.
* ``max_shift_mm`` is a required total displacement budget from 0 to 10 mm after
  seating, curl and clearance. ``target_turn_deg`` is a soft target from 5 to 60 degrees
  and defaults to 25. The optional ``range_v`` defaults to ``[0, 1]``. Only rows strictly
  inside that interval may move. V is the row index divided by the last row index,
  so changing sample density can move the interval in physical space.
* Root and tip positions stay fixed during this step. Each front/back pair moves
  together. Sheet strands share the same positions above their split. The solver
  preserves connectivity, UVs and triangle count. It reduces or cancels unsafe
  moves near anatomy, reversed faces or sharper peaks. Check ``limited_by`` and
  adjust the original points if a fold remains.
* Enabled locks need a thickened surface and 4–64 length samples. Sheets accept
  2–16 subdivisions across each of at most 64 strands, with at least eight rows.
  The work limit is 32,768 row-column pairs per spec, reserving five columns for
  individual locks and ``subdiv_u + 1`` per sheet strand.

Controlling curl direction, tip widths and line weight
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A wide lock can look like a thin line in one view. On a ``spline_3d`` lock, use the
camera key from ``cameras`` to turn its broad face toward the drawing. For example,
add this field to an existing lock.

.. code-block:: json

   {
     "face_view": {"view": "000", "strength": 0.7}
   }

The builder uses the camera's viewing axis once during construction. Moving the
camera afterwards leaves the mesh fixed. Strength ranges from 0 (off) to 1 (full
correction, the default when a view is supplied). The first row keeps its original
frame. Subsequent rows take up to 18 degrees of correction per sample before
``twists_deg`` is added. Where a tangent points straight at the camera the previous
correction carries over. Both three- and five-column splines use this rule. Check
the opposite profile because a curl that opens in front can narrow from the side.

For a ``sculpted_sheet``, give the lock a common width profile or override individual
entries of ``strands``. This is useful when a long curl sits beside a much shorter tip.

.. code-block:: json

   {
     "id": "Side fans",
     "mode": "sculpted_sheet",
     "samples_v": 18,
     "split_v": 0.5,
     "prong_widths_mm": [26, 19, 9, 0],
     "strands": [
       {"points_xyz": [[0.02, 0, 0.22], [0.09, 0.01, 0.15], [0.1, 0.01, 0.08]]},
       {"points_xyz": [[0.02, 0.01, 0.22], [0.09, 0.04, 0.15], [0.08, 0.03, 0.04]],
        "prong_widths_mm": [23, 16, 6, 0]}
     ]
   }

Supply 2–32 full widths in millimeters. Each must be in [0.1, 250] except the last,
which must be zero. The samples are equally spaced along the free arc from the
split to the tip. The first quarter blends from the shared seam into a smooth
profile in each strand's own frame. The split stays welded and the tip retains a
single vertex. A strand inherits the lock setting. Use ``false`` to restore the
neighbor-based taper on one strand. With no setting the original taper applies.
Inspect the resulting mesh after collision offsets and fairing.

Optional painted edges work on ``strand_uv``, ``anime_comb`` and ``dome_comb`` materials.
For example, set these fields in ``material``.

.. code-block:: json

   {
     "highlight_mode": "anime_comb",
     "edge_ink_strength": 0.75,
     "edge_ink_width": 0.06,
     "edge_ink_rgb": [0.009, 0.004, 0.003]
   }

Strength ranges from 0 (off, the default) to 1. Width is a fraction of each
strand's UV span per edge, from 0.005 to 0.25 (default 0.07). Color defaults to
40% of the shadow RGB. The painted line narrows with each tip and fades over
the joined part of a sheet. It adds no geometry and preserves the paint UV map.
The reviewer's ID outline is a separate image effect.

Reviewing the build
^^^^^^^^^^^^^^^^^^^

Review ``hard_gates`` and ``silhouette_smoothness`` as well. The latter measures individual
lock bodies. The additional fairing measurements include the final segment into the
collapsed tip and each prong of a sheet. They do not change the pass criteria.
Check visible gaps and the part from multiple angles because later locks can respond
to the edited layers. On ``APPLY``, the default ``persist_datablock`` setting stores the
spec and audit on the root alongside the generated children. Undo removes the assembly.
When a file also contains an older ``AngeloHairSpec.json`` text, ``load_spec_from_blend(root)``
reads the given root first. Calling it without a root prefers the file's text.

For a file-based build, run ``Angelo -b --factory-startup -P
scripts/addons_core/angelo_agent/hair_sculpt_spec_review.py -- /path/to/hair_spec.json``.
Use a separate output directory with the spec, source blend and review references.
The CLI writes a blend, comparison sheets and ``audit_spec.json`` with per-lock
``fairing.before`` and ``fairing.after`` measurements. Enable ``render_turntable_8view``
for a full rotation in color and clay.

Known limits
------------

* **Hair Texture** requires a local, single-user mesh and a data-linked slot outside the outline. Use a
  hair wall or highlighted hair when an Armature modifier is present. One stroke affects one island. Each
  slot supports up to 256 islands, 16 layers and 128 marks of up to 256 points each, at up to 2048 × 2048.
  Staged edits require an exact scene revision. Other image dependencies can prevent that revision.
* **Pose Lock deform stack**: Pose Lock requires a single active vertex-group Linear Blend Skinning (LBS) ``ARMATURE``
  modifier (``use_deform_preserve_volume=False``, ``use_bone_envelopes=False``) and refuses Dual Quaternion Skinning,
  bone-parented meshes, stacked armature modifiers, other active mesh deformers, singular/zero-scale pose bones, and
  unweighted target regions.
* **Linked and overridden datablocks**: every interactive operator and staged kernel refuses linked
  (``library is not None``) or library-overridden (``override_library is not None``) objects, meshes, armatures, and
  materials before mutating scene data.
* **Work budgets**: walls accept up to 16 guide curves (64 control points each, up to 64 length samples), and link-based
  braids are capped at 64 modular links per operation.

Pick a visible lock in a finished file review
--------------------------------------------

From the repository root, run the following after the review CLI finishes.
Replace both example paths with paths in the same review directory.

.. code-block:: sh

   python3 scripts/angelo/hair_review/pick_locks.py /path/to/hair_spec.json > /path/to/locks.html

Open ``locks.html`` locally beside ``.spec_renders``. Choose a view and click the
hair in color, clay or the lock ID image. The picker matches the ID pixel to
the legend and shows the lock, its layer and a zero-based JSON Pointer such
as ``/layers/3/locks/2``. Copy that path with the lock name when requesting an
edit. The list also includes hidden locks. The scalp and pixels without one
clear match are excluded. Selections identify the complete lock or sheet.

The page is a snapshot. The generator checks the file hash against
``audit_spec.json`` to prevent pairing an edited file with an earlier render.
After any edits, rebuild the review and regenerate the page. The HTML contains
the lock definitions and ID images. Keep it with the other local model files.

Guide construction in v2.5.0
----------------------------

Build the static asset first and inspect its shape. This optional file command
runs independently of the motion solver. It accepts explicit three-dimensional
guides in a rigid parent's coordinates. It can also be used without animation.

.. code-block:: sh

   "$ANGELO_BINARY" --background --factory-startup --disable-autoexec --python-exit-code 1 \
       --python scripts/angelo/hair_construction/construct.py -- /path/to/construction.json /path/to/output

Keep the source Blend beside the recipe and use an existing output directory.
For example, a scene with a unit-scale Empty named Mirror can use this file.

.. code-block:: json

   {
     "version": 1,
     "source_blend": "Base.blend",
     "parent": "Mirror",
     "clearance_mm": 1.5,
     "colliders": {},
     "sampling": {
       "max_sides": 14, "spacing_mm": 4, "equator_mm": 0, "crown_rise_mm": 80
     },
     "guides": {
       "Wave": {
         "azimuth_deg": 0,
         "roll_deg": [0, 8, 35],
         "knots_mm": [[0, -50, 80, 7, 4], [7, -80, 48, 18, 8],
                      [15, -85, 4, 13, 6], [37, -72, 8, 0, 0]]
       }
     }
   }

Each name in ``guides`` becomes a mesh object. A knot holds x, y, z, full
width and full depth in millimetres. Give 3–64 distinct successive positions,
positive section dimensions and a final zero-width, zero-depth point. Width
and depth vary monotonically within each interval. The path is a natural
cubic spline. Sampling follows path length, curvature and maximum width.
Use a smaller ``spacing_mm`` for detail and an even ``max_sides`` of 6–32.
Each guide uses 12–128 cross-sections and a single welded tip.

Azimuth zero faces negative Y. Positive angles turn toward positive X. Above
``equator_mm`` the preferred surface normal tilts up over ``crown_rise_mm``.
Optional ``roll_deg`` samples twist the transported frame from root to tip.
``relief`` (0–0.25) and ``phase`` (radians) adjust ridges on the section.
Tight bends can narrow the profile to keep the two sides from folding.
Set a top-level ``material`` to reuse a named material from the source.
The UV seam runs along the inner side and the V axis follows arc length.

Map collider names to ``outward`` for meshes with outward normals,
``inward`` for reversed normals or ``two_sided`` for an open surface.
The fit moves entire cross-sections at frame 1, feathering offsets over
neighboring rows. ``clearance_mm`` is a spacing target and can be overridden
per guide. Inspect large shifts in ``construction-checks.json``. The static
check looks for intersections with the named surfaces and between faces of
the same lock that share no vertex. It does not guarantee a minimum gap,
catch fully enclosed volumes or reject overlaps between separate layers.
A detected intersection leaves a report without a rest Blend.

Every build gets a new ``groom-*`` directory with a recipe snapshot and
checks. A successful build adds ``Rest.blend`` with ordinary mesh UVs and
the point attribute ``angelo_hair_row``. To start a motion recipe, substitute
that directory for ``$GROOM`` and use a new output filename.

.. code-block:: sh

   python3 scripts/angelo/hair_motion/from_spec.py "$GROOM/construction.json" > "$GROOM/motion.json"

To adapt an existing motion recipe from the same head, use the new build's
expanded file and retain its original grooming snapshots beside it.

.. code-block:: sh

   python3 scripts/angelo/hair_motion/from_spec.py "$GROOM/construction.json" --reuse previous.json > "$GROOM/revised.json"

Existing names retain their settings. New splits copy their source's motion
when that source is simulated. Removed names drop out and unselected primary
guides stay static. Review the inherited head, collider names, gravity, wind
and profiles before baking. This command writes JSON to standard output.

The motion recipe uses ``Rest.blend`` beside it. Keep the original source and
construction recipe together for future geometry changes. A wind-only change
needs just the motion step below. Both commands run in a separate background
process. Neither command modifies the open scene or requests a provider.

Optional root placement, splits and sheen
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A guide can set ``root_taper_mm`` between 0 and 1000. A positive distance
fades in the section from a narrow closed root. Zero preserves the original
shape. For an editable layer of secondary locks, append
``--grooming /path/to/grooming.json`` to the construction command. For the
Wave guide above, a minimal grooming file looks like this.

.. code-block:: json

   {
     "version": 1,
     "roots": {"Wave": {"taper_mm": 16}},
     "branches": {
       "Whorl": {
         "source": "Wave",
         "path": [[0.1, 0, 0, 0, 0, 0, 1.5, 1],
                  [0.4, 0.5, 0.8, 0, -1, 0, 3, 2],
                  [0.8, 0.7, 1, 2, -2, 0, 2, 1],
                  [1, 0, 0, 4, 0, 3, 0, 0]]
       }
     }
   }

Each ``roots`` entry overrides the named guide's taper. To bury the start of
another guide inside Wave, include ``"attach": {"source": "Wave", "arc": 0.28}``
alongside its ``taper_mm``. This moves only the first point to the sampled
centerline of the original Wave. All attachments use the same unedited
guides. Then branches sample the adjusted guides, before collider fitting.

Each path row has eight numbers. First give a strictly increasing fraction
of the source arc in [0, 1], then lateral and outward offsets in local
half-widths and half-depths (each in [-4, 4]). These offsets follow the roll
of the section. Next come x, y and z displacements in parent space and the
new full width and depth, all in millimetres. Use 3–64 rows and a zero-size
tip. A branch inherits its source's azimuth, roll, phase, relief and clearance
unless overridden. It has its own section sizes and no inherited taper.
Sources must be original guides. Use new names for branches and keep the
expanded set within 256 guides.

The output preserves ``guide-source.json`` and ``grooming.json``. The expanded
``construction.json`` can be replayed beside the original source Blend without
the grooming flag. Use the expanded recipe for the motion template. Each
branch then has its own motion settings. An attachment defines the rest
shape only. It does not weld two deforming meshes together.

To check the crown from 24 directions, run this against the saved build.
Use a fresh report path. The optional ``--occluder`` argument can be repeated
for other opaque meshes such as a fitted underlayer.

.. code-block:: sh

   "$ANGELO_BINARY" --background --factory-startup --disable-autoexec --python-exit-code 1 \
       --python scripts/angelo/hair_construction/check_roots.py -- "$GROOM" "$GROOM/root-visibility.json"

The check samples the center and an inset ring of each root cap. It estimates
projected area in square millimetres at 15-degree steps, starting at negative
Y and moving toward positive X in the parent frame. It counts the guide
meshes, colliders and extra occluders as opaque. Edge-on projections below
0.001 square millimetres are skipped. Gaps between samples and raised or
lowered views can still reveal a root. Inspect both profiles and the part.

With a named source ``material`` that has a connected surface output, add an
optional top-level ``sheen`` object to the construction JSON.

.. code-block:: json

   {"key": "Key light", "color_linear": [0.14, 0.07, 0.05], "strength": 0.5, "width": 0.12}

All generated locks share a copy of the material. The source stays unchanged.
Three transform drivers track the named object's world position. The UVMap
tangent, normal and view direction shape an additive highlight along the
deforming hair. Use linear RGB components in [0, 1], strength in [0, 10] and
width in [0.001, 1]. This is an art-directed highlight. It ignores light
power, shadows and other lights. A custom finish that replaces the material
can call ``hair_construction.sheen.add_sheen`` on its own material instead.

Combing and spacing the ends
----------------------------

Use the optional top-level ``comb`` map in the grooming file to shift one or
more ends without rewriting the whole guide. Keys may name primary guides
or generated branches.

.. code-block:: json

   {
     "version": 1,
     "roots": {},
     "branches": {},
     "comb": {
       "Wave": {"from_arc": 0.26, "to_arc": 0.55, "offset_mm": [3, -2, 0]}
     }
   }

The builder resolves roots and branches first. It measures distance along
each sampled centerline, then applies a smooth cubic transition from zero
offset at ``from_arc`` to the full parent-space XYZ displacement at ``to_arc``.
Both fractions lie in [0, 1] and must increase. Each component must be within
±1000 mm. The curve keeps the same tip shape beyond the transition before
section orientation and collision fitting. A parent edit in this map leaves
the split paths independent. To move a split with its source, edit the
original source knots or put a ``comb`` object directly on the original guide.
A grooming entry overrides a guide's comb setting for the final sweep.

To suggest offsets from a saved build, create a separate spacing file.
List only the guides allowed to move. Other guides remain obstacles.
The limit applies to the magnitude of the change in the offset per run,
in millimetres. Use a value from 0.01 to 1000. The interval must match any
existing comb on each listed guide. Set ``start_arc`` at or beyond ``to_arc``
and below 1, leaving at least one complete polygon on every end.

.. code-block:: json

   {
     "version": 1,
     "from_arc": 0.26,
     "to_arc": 0.55,
     "start_arc": 0.6,
     "max_shift_mm": {"Wave": 5}
   }

Point ``GROOM`` at a saved construction folder and ``OUTPUT`` at an existing
directory. Omit ``--take`` to work from the rest meshes alone. To include
motion, give the saved bake folder and comma-separated frame numbers.
Repeat the option for more takes, up to 24 additional frames in total.
Each audit must name the same rest file by SHA-256.

.. code-block:: sh

   "$ANGELO_BINARY" --background --factory-startup --disable-autoexec --python-exit-code 1 \
       --python scripts/angelo/hair_construction/space_ends.py -- \
       "$GROOM" spacing.json "$OUTPUT" --take "$BAKE" 8,18,36

The new ``spacing-*`` folder contains a proposed ``grooming.json`` and a
``spacing-report.json``. Rebuild the **original** construction source with
the proposal as ``--grooming``. Keep the unedited source Blend beside the
source JSON. Check the rebuilt silhouette and rebake to evaluate motion.

The search counts each intersecting pair once per pose. It ranks small
translations, giving priority to rest and preferring shorter moves.
In each of two passes it can sweep and refit up to eight improving
candidates per movable guide. It rejects self-folds, body contacts, new
rest pairs and moves that leave more rest pairs than predicted. The next
guide sees the accepted fitted surface, including changes in which polygons
lie beyond the selected arc. Crowded grooms can take longer to search.

Read ``pairs_before`` and ``estimated_pairs_after`` in sample order. The first
entry of the latter is the fitted rest result, also given in
``fitted_rest_pairs``. Later entries estimate translations of the supplied
motion poses. ``fit_attempts`` counts full trials and ``rejected_trials`` lists
guides with at least one rejected trial, even when another move succeeded.
Check ``changes_mm`` for accepted edits. A search can stop with overlaps.
Check the shape from several angles and rebake to assess contacts above
the selected section, between frames and after dynamics change.

Experimental offline hair motion in v2.5.0
-------------------------------------------

This optional step creates a new Blend with absolute shape keys. The solver
runs during the bake. Playback and scrubbing use ordinary animation data with
no script or external cache. Changing forces, the head action or the groom
requires a new bake.

From the checkout, use a fresh filename for the starter recipe. Copy the ID
from the picker and repeat ``--lock`` to limit the selection. With no selection,
the template includes all ``spline_3d`` locks. Sheets and the scalp remain rigid.

.. code-block:: sh

   python3 scripts/angelo/hair_motion/from_spec.py /path/to/hair_spec.json --lock "Lock ID" > /path/to/motion.json
   "$ANGELO_BINARY" --background --factory-startup --disable-autoexec --python-exit-code 1 \
       --python scripts/angelo/hair_motion/bake.py -- /path/to/motion.json /path/to/existing-output-folder

The recipe lives beside its ``source_blend``. Check ``head`` and ``colliders``
against the built scene. Use a rigid, unit-scale object as the reference frame.
For turns, animate the parent driving the head and hair together. A still
portrait works for gravity and wind. Motion starts at frame 1 at the scene's
frame rate. Frame 1 is the unloaded pose. Allow time to settle before the first
turn or gust. The first and last wind keys extend to the ends of the shot.

* ``frames`` accepts 2–600 samples and ``substeps`` accepts 1–16 steps per frame.
  The file runner limits bakes to 256 locks and 24 million vertex samples.
* ``gravity_m_s2`` is a world-space acceleration vector. ``wind_m_s`` holds
  increasing ``[frame, x, y, z]`` keys in world metres per second. The solver
  interpolates air velocity linearly and includes motion of the head.
* ``locks`` maps exact mesh names to a ``profile`` and optional overrides of
  ``profiles`` values. ``pinned`` is the anchored fraction of the rest arc.
  Raising ``frequency_hz`` stiffens a lock. Raising ``damping_ratio`` reduces
  oscillation. ``drag_per_m`` controls air response and ``max_bend_deg`` limits
  angular travel. The five fields are required after applying overrides.
* Use local single-user mesh objects without shape keys or modifiers. Each
  selected clump must stay fixed in the head frame before baking. A custom mesh
  can supply an integer point attribute ``angelo_hair_row`` with contiguous
  section indices, zero at the root, one index per cross-section. Use 3–512
  rows. A thickened three- or five-column spline wall with its original
  vertex order can instead use the builder's stored topology metadata.
  Supply explicit rows after reordering vertices.

The default uses one damped bend per lock, distributed along its curved
guide. An optional top-level ``response`` object enables independent tip
lag and soft separation. Include all four settings when using this option.

.. code-block:: json

   {
     "tip_follow": 0.8, "tip_frequency_hz": 4,
     "tip_damping_ratio": 0.5, "neighbor_strength": 0.6
   }

The second damped mode follows the shaft at each integration step. A higher
frequency catches up sooner. Its contribution increases quadratically over
the free length, reaching ``tip_follow`` at the tip. Setting that weight to
zero disables lag. Both angular modes obey the same travel bounds.

``neighbor_strength`` (0–1) sets the strength of five simultaneous correction
passes per saved frame. Zero disables them. The solver samples up to eight
rows per free arc and keeps nearby pairs from different guides. It resists
compression along their rest directions, allowing existing overlaps. This
is a linearized approximation in bend space. It may damp motion and miss
fast crossings or contacts between samples. It has no friction model.
``neighbor_projection`` reports the sample pair count and mean projected
compression in millimetres before and after these passes, prior to any body
retries. These values do not measure mesh intersections.

Reintegrating rotated rest segments keeps the centerline length and
ring widths. ``clearance_mm`` reserves space in the initial vertex-distance
bound. This can constrain motion even away from a close surface. The runner
also tests mesh intersections at each integer frame, including evaluated
animated colliders. For a touching panel it halves that lock's bend over the
whole shot, up to eight times. Review ``contact_gains`` and ``bend_limits_deg``
for nearly frozen locks and adjust the resting guides. A collision at frame 1
or a persistent intersection leaves an audit and no output Blend. This body check
covers surface crossings with listed colliders at integer frames. To check
separate locks between frames, enable continuous contact below.

An optional top-level ``max_section_compression`` fraction (0–0.25, default 0)
checks for self-intersection of non-adjacent faces at every baked frame. A
positive value enables a bounded local correction. At a fold, the affected
sections narrow around the same centerline, tapering the correction into
nearby rows. The root stays fixed. The motion audit lists the frame, lock and
largest fractional reduction under ``section_corrections``. The solver checks
the corrected mesh against body surfaces. A fold at rest or one that exceeds
the limit stops the run. Fix the guide in that case. Leave the option at zero
for the original constant-width behavior. This extra check costs time and
does not prevent intersections between distinct locks or between frames.

Each run creates a new ``motion-*`` folder. ``audit.json`` records hashes of
the recipe, source Blend and solved geometry, the lock order, the first
remaining contact frame per lock, maximum guide errors and ``tip_offsets_mm``
in head space. Offsets are indexed by frame minus one, then by the lock list.
Compare geometry hashes on the same build and input files. Changing the
scene, frame rate or application build can change the result.

Continuous contact between locks
--------------------------------

To keep moving locks from passing through one another, add the following
optional top-level object to the motion recipe. A recipe without this object
keeps the previous solver and playback path. The groom does not change.
The option works with either one or two angular modes, with or without the
soft neighbour projection.

.. code-block:: json

   {"strand_contact": {"start_arc": 0.6, "gap_mm": 0.15, "release_ms": 65}}

* ``start_arc`` is a fraction of each resting centerline from 0 to 0.99.
  The sweep includes polygons with all vertices at or beyond this fraction.
  For example, 0.6 selects the last 40 percent of each lock. Start at 0
  for the entire lock, bearing in mind that layers may touch at the roots.
  Use triangles or quads in the selected region. A rigid root cap can have
  more sides. Every simulated lock must have at least one complete face.
* ``gap_mm`` (0.01–5) sets the target separation for a contact correction.
  It is not a minimum distance throughout the animation.
* ``release_ms`` (1–1000) is the decay time of the angular correction.
  After this many milliseconds, approximately 37 percent of an isolated
  correction remains. Longer values make the locks settle more gradually.

The solver tests the motion between poses in the head frame. Nested swept
boxes find potential neighbours from both endpoints. For each polygon pair
it advances along the linearly interpolated vertex paths while a separating
plane proves clearance. It treats a quad as a convex hull, so either diagonal
is covered. It treats an inconclusive search as a contact. This can produce
an early response, especially on twisted quads or grazing paths.

The first contact per pair redirects both bends according to the contact
normal and angular leverage. Thin locks yield more, and a zero bend limit
holds a lock fixed. When projection stalls, the solver shortens the affected
step and checks again. A jammed lock can pause for a frame. The offline pass
smooths the correction over two frames on either side and projects again
with half the gap target. This can anticipate an impact by two frames.
A body contact can reduce the bend of one lock after this pass and put it
in the path of a neighbour. If a body retry changed a trajectory and there
are multiple locks, Angelo runs one more projection with those reduced
trajectories held fixed. Other locks can yield. The runner repeats fold
and body checks if any poses changed. This can add bake time. A stalled
projection discards the attempted changes. The optional ``body_retry``
entry records the held indices, projection events and any stall.

Finally the runner checks stored positions after collider retries, section
compression and rounding. An unresolved crossing prevents a saved motion
Blend. Inspect the affected guides in the rest pose and along the path.

Read ``audit.json`` under ``strand_contact``. The entries in
``excluded_rest_pairs`` use zero-based indices into ``locks``. Pairs already
touching at rest, including a 0.0005 mm numerical tolerance, are excluded
as a whole for the take. Check these layers separately. Both ``projection``
and ``refinement`` list frames that required intervention, the number of
iterations and triples of two lock indices and the first estimated contact
fraction in the interval ending at that frame. These describe attempted
poses. ``checked_intervals`` counts final intervals that passed and should
equal the frame count minus one on success. If final validation fails,
``unresolved`` identifies the interval and affected pairs.

The extra work depends on the number and density of the selected faces.
The bake uses linear shape keys and linear time curves to keep selected
locks synchronized. Changing timing, modifiers, topology or parent motion
independently after the bake invalidates this check. The sweep applies only
to the selected portions of separate simulated locks. It does not test
single-lock folding or body surfaces continuously, resolve existing
overlaps, simulate friction or model individual fibres inside a lock.

v3.3.0 End-to-End Hair Production Pipeline
------------------------------------------

Angelo 3.3.0 adds a six-pillar production pipeline that works on **both**
Angelo-generated hair walls and arbitrary polygon, sculpted, or imported hair
meshes via a shared strand topology analyzer (``hair_strand_math``).

Open the **Production Pipeline (UV · Bake · Rig · Fit)** disclosure on the
**Stylized Hair** card (``angelo.stylized_hair_card``) or use the **Hair**
sidebar tab (**Texture Studio v2 & Colorways**):

* **Strip UV Rectifier & Flow Checker** (``angelo.hair_strip_uv``,
  ``angelo.hair_flow_checker``): detects front/back seams on thickened strands
  and rectifies both quad strips and tapered triangle-tip strands into
  root-to-tip vertical strips (``STRIP``) or proportional sheets (``STANDARD``)
  with mip-safe gutters and optional accessory UV splitting. Toggle **Flow
  Checker** to preview strand direction and UV uniformity non-destructively.
* **Strand-Aware Topology Optimizer, Rhythm & Silhouette Split**
  (``angelo.hair_optimize_strands``, ``angelo.hair_rhythm_vary``,
  ``angelo.hair_silhouette_split``): collapses redundant straight-span rings
  while protecting roots, tips, and sharp bends (duplicating by default and
  refusing in-place reduction on shape-keyed meshes); applies deterministic
  Large/Medium/Small (大・中・小) width, bend, and splay hierarchy with pinned
  roots; and toggles a synchronized orthographic silhouette split viewport.
* **Hair Texture Studio v2 & Colorways** (``angelo.hair_texture_studio_bake``,
  ``angelo.hair_colorway_switch``, ``angelo.hair_colorway_batch_export``):
  generates packed multi-scale anisotropic fiber streaks, tangent-space normal
  maps, comb-broken angel-ring reflection masks, toon-safe BVH ambient
  occlusion / directional / crown lighting bakes (with shadow-floor clamp), and
  front-only face-proximity warm blush. Switch between 8 gradient-map colorways
  with harmonized toon shadow colors without rebaking AO or normals, or batch
  export PNG sets. Existing ``angelo_hair_texture_v1`` stacks are preserved
  untouched.
* **One-Click Hair Physics Auto-Rig & Live Sway Test**
  (``angelo.hair_physics_rig``, ``angelo.hair_sway_test``): clusters strands by
  region and side within a bone budget, builds chains with flip-free
  parallel-transport outward Bone Roll, assigns root-pinned smooth normalized
  weights (``<= 4`` influences per vertex), fits Head/Neck/Chest/Arm capsule
  colliders, and previews Verlet motion with exact pose restoration.
* **Frame-Preserving Hair Head-Refit & Customization Shape Keys**
  (``angelo.hair_refit_avatar``, ``angelo.hair_custom_shapekeys``): adapts hair
  and companion hair bones to a different avatar head while preserving lock
  cross-section thickness (``SHAPE_KEY`` or ``APPLY`` mode), and generates
  Basis-relative customization BlendShapes (``Bangs_Long/Short/Wide/Narrow/Shift_L/R``,
  ``SideL/R_Long/Short``, ``Twintail_Height/Spread``, ``Hair_Volume``) with
  pinned roots.
* **Anime Hair HM Map, Proxy-Free Normals & Live Ring Studio**
  (``angelo.hair_hm_generate_all``, ``angelo.hair_hm_normals``,
  ``angelo.hair_hm_fix_strands``, ``angelo.hair_hm_ring_layer``,
  ``angelo.hair_hm_light_gizmo``, ``angelo.hair_hm_export_maps``): generates
  proxy-free custom anime hair normals (``HYBRID_ANIME``, ``SPHERICAL_DOME``,
  ``CYLINDER_FLOW``, ``STRAND_SMOOTH``) with per-strand normal fix/smooth/flip,
  bakes multi-channel HM shadow/ring-shift/cavity maps (plus grayscale
  ``lilToon`` shadow masks), edits real-time **Live Ring** highlight layers
  (``ZIGZAG``, ``WAVE``, ``SOFT_ARC``, ``DOUBLE_BAND``, ``CRYSTAL``) with
  switchable comparison layers, and binds an autoexec-safe 3D viewport **Light
  Direction Gizmo** so both cel shadows and highlight rings track the light
  live in EEVEE Next and Cycles. Upgraded **Hair Texture** layers now also
  support blend modes (``NORMAL``, ``MULTIPLY``, ``SCREEN``, ``OVERLAY``,
  ``ADD``), non-destructive HSV **Adjust** layers, **Image** layers, serrated
  **Jagged** strand strokes, **Feed Shader** albedo routing, and dedicated
  **HM Shadow** layers whose strokes directly reshape dynamic cel shadows.
* **VRChat / Social-Avatar Export & Unity Companion**
  (``angelo.hair_vrchat_export`` and **File > Export > Game Engine** →
  **VRChat**): runs hair-only VRChat PC/Quest performance advisories, exports a
  read-back-verified FBX (``-Z Forward``, ``Y Up``, ``Add Leaf Bones: OFF``),
  and optionally writes ``angelo_hair_manifest.json`` (including HM shadow &
  ring maps and ``lilToon`` material hints when authored) plus the
  self-contained, dry-run/Undo-safe Unity Editor helper
  ``AngeloHairVRChatSetup.cs``.

Additional v3.3.0 ``angelo_scene_program`` operations (all object-targeted on a
staged hair mesh with atomic commit and rollback):

* ``hair_analyze_strands`` (read-only strand topology, region, and rhythm audit)
* ``hair_strip_uv``
* ``hair_optimize_strands``
* ``hair_rhythm_vary``
* ``hair_texture_studio`` (``BAKE``, ``SWITCH_COLORWAY``, ``BATCH_EXPORT``)
* ``hair_hm_studio`` (``GENERATE_ALL``, ``COMPUTE_NORMALS``, ``FIX_STRAND_NORMALS``, ``GENERATE_HM_MAP``, ``UPDATE_RING``, ``ADD_RING_LAYER``, ``SELECT_RING_LAYER``, ``REMOVE_RING_LAYER``, ``SET_LIGHT_GIZMO``, ``APPLY_HM_SHADER``)
* ``hair_physics_rig`` (``RIG``, ``TEST_SWAY``, ``RESTORE_SWAY``)
* ``hair_refit_avatar``
* ``hair_custom_shapekeys``

v4.1.0 Artist Ergonomics: Shapeable Panels, Marker Painting, 3D Sketch & Sub-Assembly Migration
-----------------------------------------------------------------------------------------------

Hosted inside the **Stylized Hair** card (**Panels, Crown & Inspect**), the modal draw tool
(``angelo.stylized_hair_draw``), and extended ``stylized_hair_panel`` scene-program operations
across macOS, Windows, and Linux:

* **3D Hair Sketch Plan** (hotkey **T**, ``angelo.hair_sketch_plan``, ``stylized_hair_panel(operation="SKETCH_PLAN")``):
  draws thin white non-renderable 3D hairstyle planning strokes around the head (or spawns a fitted preset:
  ``ANIME_BOB``, ``LONG_STRAIGHT``, ``TWIN_TAILS``, ``SHORT_LAYERED``) before placing panels or locks.
* **Shapeable Drawing Panels** (hotkey **S**, ``angelo.hair_panel_shape``, ``stylized_hair_panel(operation="SHAPE_POINTS")``):
  displays green lattice control points on curved Drawing Panels with a true 3D surface-aligned yellow **Soft** falloff
  reach ring (``[`` / ``]``), camera-plane drag, smooth C1 falloff displacement, head-local X-symmetry, brush-local
  scalp BVH clearance, and full cancel/Undo rollback (plus copy-on-write mesh transfer in staged programs).
* **Panel Marker Strand Painting & Quad Compilation** (hotkey **A**, ``angelo.hair_panel_paint`` /
  ``angelo.hair_panel_compile``, ``stylized_hair_panel(operation="PAINT_STRAND"|"ERASE_STRAND"|"COMPILE_LOCKS")``):
  paint rainbow Lock-ID strands across single or 2-island (``SIDE_LOCKS``) panels root-to-tip, outline wide locks
  (visible 3D contour + translucent fill preview) and right-click inside to auto-fill, hold **Ctrl** to erase
  (splitting gaps cleanly), mirror with **X** (with live mirror ghost stroke), cycle **Trunk → Branch → Twig** tiers
  with **Q**, undo strokes with **Backspace**, inspect all panels' silhouettes together in 3D, and press **Enter** to
  compile clean thickened quad hair locks with Strip UVs and canonical ``angelo_hair_spec_json`` writeback (compatible
  with ``hair_strand_gizmo`` & ``hair_lock_patch`` across all nested tiers).
* **Hair / Tail Sub-Assembly Migration & Head Proxy** (``angelo.hair_migrate_subassembly`` /
  ``angelo.hair_head_proxy``, ``stylized_hair_panel(operation="MIGRATE_SUBASSEMBLY"|"HEAD_PROXY"|"INSPECT")``):
  drop reusable procedural sub-assembly cards (``FLUFFY_TAIL``, ``TWIN_TAILS``, ``ANIME_BANGS``, ``SIDE_BRAID_ACCENT``,
  ``AHOGE_CREST``) or pick another ``.blend`` via **From .blend…** with strict donor filtering, tracked datablocks,
  and truthful ``hair_refit_avatar`` alignment, and optionally check centered ``ANIME_HEAD`` / ``REALISTIC_HEAD`` /
  ``CHIBI_HEAD`` proxy shaped-surface patch overlap. Read-only ``INSPECT`` summarizes panel islands & painted strands.


