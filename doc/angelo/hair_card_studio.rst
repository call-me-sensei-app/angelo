================
Hair Card Studio
================

Hair Card Studio generates real-time, game-ready layered hair cards directly on any humanoid head mesh (or converts an existing hair mesh, Blender Hair Curves, or tagged Hair Guide Cage root into cards) with zero external texture dependencies and verified glTF 2.0 export for Three.js, Unity, Unreal Engine, and Godot.

Where to find it
================

* Chat bar :menuselection:`+ --> Model --> Hair Card Studio`
* 3D Viewport menu **View > Angelo > Model > Hair Card Studio**
* Studio Command Palette (**Character & Groom** dock) or ``F3 > Hair Card Studio``

Artist workflow
===============

1. Select a head mesh (or a sculpted hair mesh, curves object, or tagged Hair Guide Cage root) and open **Hair Card Studio**.
   For a cage, select its root and choose **From Curves**. The studio uses the bound head mesh unless you
   select another mesh with the cage. It reads visible guides and supplementary locks. An explicitly selected
   source takes priority over a deselected active object.
2. Pick a source (**Preset**, **From Mesh**, or **From Curves**) and choose from six multi-tier hairstyles (**Wavy Ponytail**, **Curly Fade**, **Layered Bob**, **Long Waves**, **Short Crop**, **Side Part**) plus six melanin-based natural pigment palettes (**Espresso**, **Chestnut**, **Auburn**, **Blonde**, **Raven**, **Silver**).
3. Switch the live viewport at any time between **Curves** (guide flow), **Solid** (pastel layer-colored cards), and **Textured** (full baked strand atlas + dual-lobe specular) using the top segmented control.
4. Shape the groom with **Art Direct Macros** (Length, Volume, Clump, Wave/Curl, Hairline Softness), tune **Natural Pigment & Shader** (Root Darkness, Tip Lightening, Silver/Grey, Atlas Resolution, Portable glTF vs Blender Beauty), toggle individual layer visibility/locks in the **Layer Stack**, capture a **Triptych PNG**, or click **Export GLB**.

Coding-agent API (``angelo_scene_program``)
===========================================

Four lean, orthogonal verbs expose the entire pipeline cleanly to coding agents:

* ``create_hair_cards``: generate hair cards from a preset, custom declarative ``recipe_json``, or ``FROM_MESH`` / ``FROM_CURVES`` on a head mesh, with automatic HU (head-unit) cranial framing, scalp-chart collision avoidance, 12-entry multi-density procedural strand atlas baking, dome/spine split normals, and linear optical-depth vertex AO.
  For ``FROM_CURVES``, pass the tagged Guide Cage Empty as ``source_object`` and the head mesh as ``head_object``.
  By default ``hide_source=True`` requires the source in ``write_set`` and hides the root and its owned children.
  Hiding refuses objects shared across scenes. With ``hide_source=False`` the source can stay in ``read_set``
  and keeps its visibility.
* ``edit_hair_cards``: patch an existing Hair Card Studio asset by stable layer ID or macro/color path (``set``, ``mul``, ``add``, ``add_layer``, ``remove_layer``, ``move_layer``) with optional optimistic-concurrency ``expect_rev``, ``preserve_locked`` protection, fast color-only atlas re-encoding, and structured spatial audit deltas.
* ``view_hair_cards``: switch live display mode (``CURVES``, ``SOLID``, ``TEXTURED``) or render a synchronized ``Curves | Solid | Textured`` diagnostic ``TRIPTYCH`` PNG (restoring all scene render/camera/lighting state cleanly).
* ``inspect_hair_cards`` (read-only): pass the scene handle as the target to list presets, schema constants, current recipe, spatial audit metrics (coverage, penetration, tip stagger, symmetry, triangle budget, mip drift), machine-applicable edit hints, and glTF 2.0 export preflight checks.

Verified glTF 2.0 export contract
=================================

Every Hair Card Studio material in ``PORTABLE`` mode exports natively through Blender 5.3's glTF 2.0 exporter with:

* ``alphaMode: "MASK"`` and mip-calibrated ``alphaCutoff``
* ``doubleSided: true``
* ``baseColorTexture`` multiplied by linear ``COLOR_0`` vertex AO/clump tint
* Dual-lobe specular via ``normalTexture`` (root-shifted secondary lobe) and ``KHR_materials_clearcoat.clearcoatNormalTexture`` (tip-shifted primary lobe)
* Shared packed ``ORM`` image wired to both ``occlusionTexture`` (R) and ``metallicRoughnessTexture`` (G/B)
* Custom dome/spine split ``NORMAL`` attributes

Native C++20 Volumetric Mesh-to-Hair, Beard Groom, Anime 3D Blades & Maya XGen
==============================================================================

Angelo v4.1.0 bundles the cross-platform C++20 native volumetric hair, beard, and Hair Cards v2 solver
(``bf_intern_angelo_anyhair``, deterministic CPU BVH4 across macOS, Windows, and Linux) directly inside
**Creature Rig, Groom, Flesh & Time** (``mesh_to_hair_groom``, ``groom_stack_ops``) and **Hair Card Studio**
(``create_hair_cards``):

* **Volumetric Head & Sculpted Beard Grooms** (``mesh_to_hair_groom`` ``solver_backend="AUTO"|"NATIVE_VOLUMETRIC"``,
  ``groom_mode="HEAD_HAIR"|"FACIAL_HAIR"``, ``groom_preset="DRAFT"|"STANDARD"|"HIGH"|"ULTRA"`` up to 64k curves,
  ``facial_preset="STUBBLE"|"SHORT_BEARD"|"FULL_BEARD"|"LONG_BEARD"|"SCRUFFY"|"GOATEE"|"MUSTACHE"|"BROW_LASH"``,
  ``parting_mode``, ``flow_precision``, ``under_scalp_root_cap=True``): converts sculpted or AI-generated hair/beard
  meshes into native Blender 5.3 ``CURVES`` bound directly to a UV-mapped scalp mesh with full UE5 Groom v1.5 and
  Angelo Hair Dynamics (XPBD / Cosserat Rod) attributes.
* **Hair Cards v2 & Realistic Curves-to-Anime-Blades** (``create_hair_cards`` / ``mesh_to_hair_groom``
  ``card_style="ANIME_BLADES"|"REALISTIC_LAYERS"``): generates closed 3D VRoid opaque anime foil blades with
  knife-edge crease normals or MetaHuman 16-tile alpha-atlas strips from sculpted hair meshes, OR converts
  realistic hair curves (``source_mode="FROM_CURVES", card_style="ANIME_BLADES"``) directly into stylized
  opaque 3D anime hair cards ready for glTF 2.0 export.
* **Prefab Quad Scalp, 5 um Cubic UE5 .abc & Maya XGen Export** (``groom_stack_ops``
  ``groom_type="FIT_PREFAB_SCALP"|"EXPORT_XGEN"``, ``angelo.fit_prefab_scalp``, ``angelo.export_groom_xgen``,
  ``export_abc_cubic=True``, ``export_xgen_path``): fits a seam-free quad-disk scalp mesh with circular UVs,
  exports linear-basis UE5 Groom ``.abc`` polylines adaptively tessellated from clamped cubic B-splines to
  strictly ``<= 5 um`` chord accuracy, and exports Maya XGen Classic clamped cubic B-spline guides or
  Interactive Groom caches with UV scalp ``.obj`` and a Maya Python import helper.
