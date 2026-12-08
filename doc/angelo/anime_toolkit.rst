.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Anime & Stylized
================

Non-modal 3D-view corner card for stylized and anime production shading, outlines, face normals, Line Art, hair strands
and 3-point anime lighting. Open from chat bar :menuselection:`+ --> Create --> Render --> Anime & Stylized` or **F3** >
**Anime & Stylized** (``angelo.anime_card``).

Interactive operators
---------------------

Every action on the card invokes an Undoable Blender operator (``REGISTER``, ``UNDO``) backed by
``action_anime_shaders`` and ``action_anime_helpers``:

* ``angelo.anime_cel_shader``: Builds a 2-, 3- or 4-band cel shader (``EEVEE_CEL``, ``NPR_LIGHT``, ``CYCLES_TOON``) on
  selected meshes.
* ``angelo.anime_outline``: Adds an inverted-hull Solidify outline with backface-culled ink material (``Thin``,
  ``Medium``, ``Bold``). Works identically in EEVEE and Cycles.
* ``angelo.anime_face_normals``: Transfers smooth ellipsoidal proxy normals onto selected meshes (live ``DATA_TRANSFER``
  modifier or baked custom split normals).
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
