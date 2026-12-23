================
Hair Card Studio
================

Hair Card Studio generates real-time, game-ready layered hair cards directly on any humanoid head mesh (or converts an existing hair mesh or Blender Hair Curves into cards) with zero external texture dependencies and verified glTF 2.0 export for Three.js, Unity, Unreal Engine, and Godot.

Where to find it
================

* Chat bar :menuselection:`+ --> Model --> Hair Card Studio`
* 3D Viewport menu **View > Angelo > Model > Hair Card Studio**
* Studio Command Palette (**Character & Groom** dock) or ``F3 > Hair Card Studio``

Artist workflow
===============

1. Select a head mesh (or a sculpted hair mesh / curves object) and open **Hair Card Studio**.
2. Pick a source (**Preset**, **From Mesh**, or **From Curves**) and choose from six multi-tier hairstyles (**Wavy Ponytail**, **Curly Fade**, **Layered Bob**, **Long Waves**, **Short Crop**, **Side Part**) plus six melanin-based natural pigment palettes (**Espresso**, **Chestnut**, **Auburn**, **Blonde**, **Raven**, **Silver**).
3. Switch the live viewport at any time between **Curves** (guide flow), **Solid** (pastel layer-colored cards), and **Textured** (full baked strand atlas + dual-lobe specular) using the top segmented control.
4. Shape the groom with **Art Direct Macros** (Length, Volume, Clump, Wave/Curl, Hairline Softness), tune **Natural Pigment & Shader** (Root Darkness, Tip Lightening, Silver/Grey, Atlas Resolution, Portable glTF vs Blender Beauty), toggle individual layer visibility/locks in the **Layer Stack**, capture a **Triptych PNG**, or click **Export GLB**.

Coding-agent API (``angelo_scene_program``)
===========================================

Four lean, orthogonal verbs expose the entire pipeline cleanly to coding agents:

* ``create_hair_cards``: generate hair cards from a preset, custom declarative ``recipe_json``, or ``FROM_MESH`` / ``FROM_CURVES`` on any head mesh, with automatic HU (head-unit) cranial framing, scalp-chart collision avoidance, 12-entry multi-density procedural strand atlas baking, dome/spine split normals, and linear optical-depth vertex AO.
* ``edit_hair_cards``: patch an existing Hair Card Studio asset by stable layer ID or macro/color path (``set``, ``mul``, ``add``, ``add_layer``, ``remove_layer``, ``move_layer``) with optional optimistic-concurrency ``expect_rev``, ``preserve_locked`` protection, fast color-only atlas re-encoding, and structured spatial audit deltas.
* ``view_hair_cards``: switch live display mode (``CURVES``, ``SOLID``, ``TEXTURED``) or render a synchronized ``Curves | Solid | Textured`` diagnostic ``TRIPTYCH`` PNG (restoring all scene render/camera/lighting state cleanly).
* ``inspect_hair_cards`` (read-only): list presets, schema constants, current recipe, spatial audit metrics (coverage, penetration, tip stagger, symmetry, triangle budget, mip drift), machine-applicable edit hints, and glTF 2.0 export preflight checks.

Verified glTF 2.0 export contract
=================================

Every Hair Card Studio material in ``PORTABLE`` mode exports natively through Blender 5.3's glTF 2.0 exporter with:

* ``alphaMode: "MASK"`` and mip-calibrated ``alphaCutoff``
* ``doubleSided: true``
* ``baseColorTexture`` multiplied by linear ``COLOR_0`` vertex AO/clump tint
* Dual-lobe specular via ``normalTexture`` (root-shifted secondary lobe) and ``KHR_materials_clearcoat.clearcoatNormalTexture`` (tip-shifted primary lobe)
* Shared packed ``ORM`` image wired to both ``occlusionTexture`` (R) and ``metallicRoughnessTexture`` (G/B)
* Custom dome/spine split ``NORMAL`` attributes
