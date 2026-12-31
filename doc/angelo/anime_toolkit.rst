.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Anime & Stylized
================

Non-modal 3D-view corner card for stylized and anime production shading, outlines, face normals, Line Art, hair strands,
3-point anime lighting, 3D-native **2.5D Layered Puppets** (with layered ``.psd`` I/O and 2.5D-head-on-3D-body hybrid
rigging), full-360° **2D-Look 3D Camera Cheats** and **Wide-Angle Lens Flattening** (Guilty Gear dynamic
camera-axis perspective flattening with Auto-FOV telephoto equivalence, 1-click Weight Paint mask, and MIT
cross-engine shaders; see :doc:`puppet_25d`), **Painterly Foliage & Stylized Canopies**
(see :doc:`painterly_foliage`), and the **3D Painterly Brushstroke Studio** (watercolor, gouache, oil impasto, dry
brush, caustic water & paper canvas; see :doc:`painterly_studio`). Open from chat bar
:menuselection:`+ --> Create --> Render --> Anime & Stylized` or **F3** > **Anime & Stylized** (``angelo.anime_card``).

Surface Effects
---------------

Select a mesh in Object Mode and choose **Material Properties > Surface Effects** or
**Object > Quick Effects > Surface Effects**. Switch to **Material Preview** or **Rendered**
to see the shading. With several material slots, choose a slot used by the faces to coat.
An object with no materials gets the effect across the whole mesh. The five modifier presets below work without UVs.

* **Swept Fur** adds long tapered tufts. Aim **Direction** along the object from root to
  tip. The color gradient follows this direction. Raise **Sweep** to lay the tufts flatter.
* **Plush** starts with a short, dense coat. Lower **Tufts** for faster editing, change
  **Seed** for a different distribution and adjust **Scatter** to break up uniform growth.
  **Length** and **Width** are fractions of the square root of the coated area in object
  space. Unapplied nonuniform scale stretches the coat with the mesh.
* **Velvet** adds a fine nap and grazing sheen. **Opal** mixes cloud-like color variation
  with an angle-dependent tint and thin film. **Hammered Metal** adds rounded dents.
  Tune **Texture Scale**, **Roughness** and the palette in the same panel.

Each choice adds one Geometry Nodes modifier and a fresh material. The original slots and
source mesh remain intact. Use the monitor and camera toggles to compare or **X** to remove
the effect before picking another for that slot. The modifier follows a slot **index**, so
check placement after reordering slots. Duplicates made after adding the effect can share
the generated material. Palette edits then affect both copies.

The coat distributes up to 40,000 five-sided tufts (240,000 added faces) per modifier.
The actual count varies with triangle sampling. A changed surface can redistribute them.
For an animated groom with individually placed guides, use the hair tools instead.
EEVEE uses the **Light and shadow** ramp for cel shading. Cycles uses the same surface
palette with Principled lighting. Baking and game-engine shader conversion are separate steps.

For an approved Python edit use ``bpy.ops.angelo.surface_effect(preset="SWEPT_FUR")``
with the intended object and slot active. The other identifiers are ``PLUSH``, ``VELVET``,
``OPAL`` and ``HAMMERED``. The operator supports Undo and refuses a second effect on the
same slot. This is a modifier operation outside the typed material actions.

Run ``tests/python/angelo_agent/run_native_suites.py --include test_blender_surface_effects``
with the development binary for shared meshes, multiple slots, Undo, save/load and renders.
Add ``--gui`` to capture the panel before and after removal.

Real-Time Fur
-------------

On a UV-mapped mesh, choose **Material Properties > Surface Effects > Real-Time Fur**.
This creates an opaque shader on the active slot with no additional geometry. Specify
**Root**, **Middle** and **Tip** colors. Align UV islands from root to tip in one tile
and choose the matching **UV Flow**. **Clumping** blends from a fine two-color coat
at zero to overlapping tapered locks at one. Lower **Clumps Across** for broader
locks, increase **Fiber Length** for longer points and set **Fiber Density** for
fine streaks. Change **Seed** to redistribute the locks. These settings only affect
map generation. The animated mesh keeps its original topology.

Use **Restyle Fur** on an existing coat to regenerate this slot's shader and both maps.
It recalls the last generation settings for coats saved with this feature. Older coats
start with the new defaults. Restyling resets manual shader or texture edits on that
slot. Linked copies keep their material. Use Material Preview to tune roughness, sheen,
anisotropy and normal strength after restyling.

Starting from Swept Fur or Plush replaces its tuft modifier. The dialog takes the
end colors and the middle color from the palette. Undo restores the modifier, while **Remove Real-Time
Fur** restores the underlying slot binding. Neither the tuft positions nor their
direction transfer to the UV pattern. For a reviewed Python edit, use
``bpy.ops.angelo.realtime_fur(clumping=0.85, clumps=29)``,
``bpy.ops.angelo.restyle_realtime_fur(clumps=18)`` or ``bpy.ops.angelo.remove_realtime_fur()``.

See :doc:`engine_export` for game runtime setup. The base material leaves the silhouette
unchanged. **Open Engine Shaders** opens the optional Godot and Unity URP files for
a fuzzy outline. Run the native suite ``test_blender_realtime_fur`` to verify the
packed maps, deformation and animated GLB exports.

Fitted hairstyles and freeform locks
------------------------------------

Use ``anime_hair_style`` in ``angelo_scene_program`` on the character mesh. This creates a parented,
editable mesh. The card's Hair Strand action adds one strand. For example, to generate a chin-length
bob with a fringe across the wearer's right eye on a previously created character called ``$hero``::

    {"kind": "anime_hair_style", "target": "$hero", "parameters": {
      "back_style": "SHORT_BOB", "bangs": "COVER_RIGHT", "length": 0.98,
      "volume": 0.94, "curl": 0.03, "hair_color": [0.40, 0.69, 1.0, 1.0],
      "tip_color": [0.30, 0.52, 0.90, 1.0]}}

* ``BUZZ`` follows the scalp. ``CROP``, ``SPIKY_SHONEN`` and ``CURLY_TOP`` grow overlapping
  locks from the scalp. The bob uses a rounded continuous sheet and a raised nape.
  ``length`` adjusts growth or drop. ``fringe_length`` independently adjusts bangs.
* ``AUTO`` side locks resolve to ``NONE`` for short cuts, bobs and custom builds, otherwise
  ``MEDIUM``. ``AUTO`` bangs resolve to ``NONE`` for scalp cuts and custom builds, otherwise
  ``M_BANGS``. Explicit choices win. Omitting the back style still selects ``MEDIUM_LAYERED``.
  Rebuilding an older short bob or spiky cut uses the new geometry. Existing saved meshes stay intact.
* Add ``guides`` to any preset, or choose ``CUSTOM`` to supply all the locks. Set ``scalp_cap``
  to false for a bare base, such as a narrow crest. Each guide uses 2–32 distinct consecutive
  points from root to tip, with up to 96 guides per operation. For example::

    {"kind": "anime_hair_style", "target": "$hero", "parameters": {
      "back_style": "CUSTOM", "guides": [
        {"points": [[0, 0, 1], [0, -0.1, 1.25], [0.25, -0.2, 1.5]],
         "width": 0.3, "thickness": 0.12, "tip": 0.05, "roll": 20, "region": "bangs"}]}}

Guide coordinates use head centre as origin and each local axis's head radius as one unit.
Positive X is the wearer's left, negative Y points forward and positive Z points up.
Width and thickness use the X radius. Roll sets the initial cross-section rotation in degrees.
Tip is the final width fraction. Region assigns optional physics weights to ``bangs``, ``side_l``,
``side_r`` or ``back``. Authored paths retain their own length. Place roots on the scalp and
sample curves closely around bends. Vertex clearance cannot prevent every crossing between
sparse samples or between locks. Verify the result from multiple angles. Imported meshes
without head landmarks use a bounds estimate and need to follow the same axis convention.

Interactive operators
---------------------

Every action on the card invokes an Undoable Blender operator (``REGISTER``, ``UNDO``) backed by
``action_anime_shaders`` and ``action_anime_helpers``:

* ``angelo.anime_cel_shader``: Builds a 2-, 3- or 4-band stylized cel shader (default ``NPR_LIGHT`` using Blender 5.3's
  reusable ``AngeloNPRStylized`` v2 Material Lighting node group with per-light diffuse/glossy evaluation, stylized
  ``ShadowRaycast``, warm shadow-terminator scatter, directional light-gated & ridge-safe rim, backlit wrap, and an
  automatic ``CYCLES`` Toon BSDF fallback; plus ``TOUMEIKAN`` translucent anime film look across EEVEE Next and Cycles,
  and legacy ``EEVEE_CEL`` / ``CYCLES_TOON``) on selected meshes. Character skin, garments, anime hair (including
  ``stylized_hair_highlight`` ``TOUMEIKAN_POM`` parallax luster + bang-tip skin bleed), 3-elevation RGB
  ``anime_face_sdf_shader``, Hair Texture Studio v2 and Surface Effects use the same dual ``EEVEE`` (5.3 NPR) /
  ``CYCLES`` output architecture.
* ``angelo.anime_outline``: Adds an inverted-hull Solidify outline with backface-culled ink material (``Thin``,
  ``Medium``, ``Bold``). Works identically in EEVEE and Cycles.
* ``angelo.anime_face_normals``: Smooths face and hair shading with ellipsoidal normals via live ``DATA_TRANSFER``,
  deformation-immune ``BONE_RADIAL`` Geometry Nodes (``Angelo_BoneRadialNormals_GN`` anchored to the posed ``Head``
  bone + ``angelo_smooth_normal`` ``CORNER`` attribute for ridge-safe rim), or baked custom split normals.
* ``angelo.anime_lineart``: Creates a Grease Pencil v3 ``LINEART`` ink pass for the active mesh.
* ``angelo.anime_hair_strand``: Adds a tapered stylized anime hair strand near the active mesh or 3D cursor.
* ``angelo.anime_lighting``: Creates or refreshes a crisp 3-point anime lighting rig aimed at the active mesh.

Card behaviour
--------------

* Non-modal ``card_kit.BaseCard`` corner card with ``card_fold`` and ``card_keep_clear`` so orbiting, selection and
  viewport navigation continue uninterrupted while open.
* Displays selected mesh count/name and active render engine, warning non-blockingly when an EEVEE-only shader style
  is picked while Cycles is active.
* Bound to its launch scene through ``card_scene.scene_of`` so scene-changing actions refuse safely if another scene
  becomes active.

Known limits
------------

* **Slot changes and slot placement in one agent program:** a program's material replay
  (``program_material_obligations``) plans each material step from the object's material slots as binding read them
  before the program, plus the material steps it replays itself. It does not follow how other steps change the slot
  list or which faces use a slot: an outline, Face Shadow, agent cel shading, a material slot operator such as Remove
  Unused Slots, applying a modifier, or a Mirror Geometry merge. It models a join only from the slots it knows, while
  the native join reuses matching materials and brings in each part's actual slots. After such a step in the same
  program:

  * **An explicit slot can replace a different material at the same slot number.** A cel step's ``slot_index`` or a
    material's ``slot`` applies to the slot list as it is when that step runs. An explicit material slot beyond the
    count the replay planned is refused before approval.
  * **A planned append** (``slot=-1``) is checked just before it runs (``program_material_slots``): it proceeds when
    the object's slot count matches the plan, or, for a ``material_assign`` of an existing material without a copy
    or an ``also`` object, when the planned slot is the first one holding that material; it fills the planned slot
    when every slot from there on is empty; any other count is refused and nothing is changed. After a join the
    refusal may name only "an earlier operation".

  What these steps do to the slot list:

  * **Outline.** The outline expects its ink to be the last slot: its Solidify keeps the material offset it was given,
    so after a material is added (even in a later program) the shell over faces using that material can take it
    instead of the ink. Only the cel step protects the ink slot; an ordinary material placed at the ink's slot number
    replaces the ink, and Remove Unused Slots removes an ink slot no face uses (the Solidify uses it, not a face).
    Running Outline again with the same modifier name re-targets it: it puts the ink in the last slot (reusing that
    slot when no face uses it, which replaces the material there, otherwise appending a new ink slot) and sets the
    offset to it, and Solidify clamps every shell face to that last slot. An earlier ink slot stays in the list. The
    reuse check looks only at the faces' own material indices, so a last slot used only by a modifier (for example a
    Bevel's Material Index) or linked to the Object is not protected: for those, add a fresh empty slot as the last
    slot before running Outline again, or set the outline's material by hand.
  * **Boolean applies and joins.** Applying an Exact Boolean can add the cutter's material to the slot list, in
    Blender's default Index mode as well as in Transfer mode, so a later explicit index aimed at the "next" slot
    replaces the cutter's material. A join brings in each joined part's actual slots, so the same holds after a
    Boolean applied on a part that is then joined.
  * **Mirror Geometry merge.** The merge deletes the faces on the mirror plane, which can leave a material painted
    only there unused; a later Remove Unused Slots removes its slot.
  * **Face Shadow and cel tint.** Face Shadow rebuilds the list as its face material, an optional body skin and, when a
    Solidify with a positive material offset is present, the mesh's last material, which it assumes is the ink (an
    extra trailing material is carried forward as ink; an empty last slot leaves no ink). A cel tint without
    ``slot_index`` on an outlined mesh fills slot 0 of an ``[empty, ink]`` list (the mesh-data slot, even where an
    object-linked material overrides it), and otherwise goes before the ink slot and moves the ink to a new last slot,
    refusing when 32 slots are already allocated.

  Workaround: run each slot-changing step (an outline, Face Shadow, cel shading, Remove Unused Slots, a modifier
  apply, a join) in its own program, then check the slot list before choosing slot numbers in the next one. After
  changing an outlined mesh's materials, run Outline again (same modifier name) in a program of its own, last.

Art-Traced Parametric 2D Face Curves & Idol Pupil Shapes
========================================================

``anime_eye_kit`` accepts ``face_curve_preset`` (``NONE`` | ``IDOL_STAR`` | ``SHARP_CAT`` | ``SOFT_SHOJO`` |
``COOL_ALMOND``), custom millimeter ``face_curves_mm`` polylines (lashes, creases, brows, nose lines, mouths, blush
arcs), and geometric ``pupil_shape`` overlays (``CIRCLE`` | ``STAR`` | ``HEART`` | ``DIAMOND``). Generated face curves
project cleanly onto the head surface and bind via exact barycentric Darboux anchors so they stay seated at
``0.00 mm`` drift across coupled ``char_proportion_sculpt`` edits.
