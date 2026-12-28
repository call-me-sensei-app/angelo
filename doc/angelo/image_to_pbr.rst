.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Image to PBR & Photo Peel
=========================

Angelo turns a straight or angled surface photograph into complete, perspective-rectified, seamless 5-map PBR
materials, lets you paint extracted swatches directly onto 3D model surfaces, and packs multi-swatch PBR texture
atlases locally on your machine across macOS, Windows, and Linux with zero external software required.

Open it from the chat bar :menuselection:`+ --> Model --> Image to PBR`, **View --> Angelo --> Model --> Image to PBR**
(or :kbd:`F3` search), **Properties --> Material --> Image to PBR**, drop any photo onto a mesh in the 3D view and
choose **Make PBR material**, or invoke ``image_to_pbr`` / ``photo_peel_ops`` from ``angelo_scene_program``.

Photo Peel workflow (v4.0.0)
----------------------------

The Image to PBR Studio card now consolidates four tabs (**PBR | Peel | Paint | Atlas**) with zero net-new floating
cards:

* **Perspective Quad & Curved-Edge Rectification (Peel tab / ``EXTRACT_SWATCH``)**: mark 4 corners on an angled photo
  using ``angelo.image_to_pbr_pick_quad`` (interactive GPU overlay with rule-of-thirds perspective grid, curved-edge
  bend handles for arches/columns/pipes via cubic Hermite + Coons patch blending, and a crisp 4× magnifier loupe).
  Heckbert closed-form homography, Zhang & He vanishing-point automatic aspect-ratio inference, and anisotropic
  trilinear mipmap resampling (up to 8 taps) extract flat, alias-free textures from steep perspectives.
* **Upgraded Seamless Tiling (``OFF`` / ``STITCH`` / ``STAMP``)**:
  - **Edge Color-Tilt Matching**: equalizes opposite border exposure/color drift before seam synthesis.
  - **Stitch**: high-pass luminance pattern-period alignment ("Line up the pattern") so bricks/tiles/planks match
    phase, followed by periodic 2-band frequency dynamic-programming seam carving (broad low-frequency color blend +
    tight detail-preserving seam cut).
  - **Stamp**: organic seam synthesis for grass, gravel, soil, moss, and bark using deterministic Fibonacci-spiral
    probe search and harmonic-lobe irregular cloned patches.
* **Direct 3D Model Surface Painting (Paint tab / ``SEGMENT_SURFACES`` & ``PAINT_SURFACE``)**:
  - Segments meshes by crease angle (default 25°) into flat/curved surfaces (``ONE_SURFACE``) and connected parts
    (``WHOLE_PART``).
  - Interactive 3D viewport painter (``angelo.image_to_pbr_paint_surface``) raycasts base mesh geometry (safe with
    modifier stacks), draws a depth-offset hover highlight, paints non-destructively into a dedicated ``PhotoPeel`` UV
    layer with upright Z-up projection (``AUTO`` / ``FILL`` / ``REPEAT`` / ``MODEL_UV``), ``Repeats``, ``Tile Size``,
    90° ``Turn``, ``1-9/,/.`` swatch cycling, ``X`` / ``Shift+RMB`` / ``Alt+LMB`` clear, and ``Shift+LMB`` eyedropper.
* **Multi-Swatch PBR Atlas & Tiled-UV-Safe Baking (Atlas tab / ``PLAN_ATLAS`` & ``BUILD_ATLAS``)**:
  - Packs extracted swatches using **MaxRects Best Short Side Fit (BSSF)** with optional power-of-two sizing,
    ``2 × padding`` interior gutters with clean edge-pixel extrusion (zero neighbor bleed), anti-aliased tile downscale,
    automatic OpenGL/DirectX normal conversion, and **90° tangent-space Normal vector rotation**.
  - Exports ``<atlas_name>_BaseColor/Normal/Roughness/AO/Height/ORM.png`` + ``<atlas_name>_atlas.json`` (with explicit
    ``origin: "bottom_left"`` and top-down ``y_top``), and optionally bakes a consolidated PBR Atlas material into a
    dedicated ``PhotoPeel_Atlas`` UV layer while preserving untouched materials, bones, animations, and repeating faces
    (``bake_tiled_mode="KEEP_TILED"`` default).
* **Optional AI Clean Surface (``AI_ENHANCE_STATUS`` / ``AI_CLEAN_SWATCH``)**:
  - All core Photo Peel & PBR operations run 100% locally offline for free.
  - When optional AI surface cleanup is requested, Angelo checks connected Media Studio image-generation providers
    (e.g. Nano Banana / Gemini, Seedream, OpenAI, fal): if none is enabled, it prompts the user with a 1-click button
    to open AI Providers; when enabled, the card shows an explicit 2-step **Confirm & Generate** billing confirmation
    (and agents receive ready-to-run ``angelo_studio_generate`` arguments).

Generated maps
--------------

* **Base Color (Delighted)**: removes specular glare first, detrends warm/cool uneven lighting via 2D quadratic
  log-RGB flattening, and lifts cast shadows with Planckian-invariant guided filtering while preserving surface pigment.
* **Roughness**: separates glossy faces (such as glazed ceramic tiles or polished stone) from matte grout, cracks,
  pores, and worn edges using height/Weber micro-roughness, cavity recess, curvature edge wear, and cluster-level
  specular evidence (with Clearcoat automatically masked off porous matte grout).
* **Normal**: aspect- and resolution-invariant UV-octave Scharr tangent-space normal map (OpenGL ``+Y`` or DirectX
  ``-Y``), stored in floating-point precision and exportable as 16-bit PNG.
* **Height**: multi-scale relief with geometry-based bright/dark mortar polarity detection and optional directional
  shape-from-shading integration so dark glazed tiles with bright grout raise the tile faces and recess the mortar.
* **Ambient Occlusion (AO)**: tangent-aware cosine-weighted horizon AO (GTAO/HBAO) plus full-resolution micro-cavity,
  wired into ``glTF Material Output`` so glTF/GLB exports carry ``occlusionTexture`` automatically.
* **Metallic (optional)**: bimodal dielectric/conductor separation auto-enabled on the **Metal & Patina** profile or
  toggleable on any photo to separate bare metal from matte rust, paint, and grime.

Surface profiles, preview channels and relief modes
---------------------------------------------------

Choose **Auto Detect** or pick a profile (**Ceramic Tile & Glaze**, **Brick, Masonry & Stone**, **Wood & Planks**,
**Fabric & Weave**, **Concrete & Plaster**, **Metal & Patina**, **Leather & Hide**, **Bark, Soil & Organic**).
Switch **Inspect Map Channel** on the card or Material Properties panel to preview **Final**, **Albedo**, **Rough**,
**Normal**, **Height**, **AO**, or **Metal** directly on your 3D mesh in 1 click.

Height can drive true **Displacement + Normal**, real-time **Parallax Occlusion (POM)** with Self Shadow via Angelo's
native POM node group, or **Normal Map Only**. Adjust **Relief Depth** and **UV Tiling Scale** with instant live
shader feedback, enable **Make Seamless Tile** for linear-space minimum-error DP seam synthesis, and use **Retune** or
**Export Maps** (separate PNG maps with 16-bit Height/Normal plus game-ready packed ``_ORM.png``).

Module ownership
----------------

============================  ========================================================================================
Module                        Responsibility
============================  ========================================================================================
``image_to_pbr_spec``         Closed schema, surface preset defaults and parameter resolution (pure Python, NO_NUMPY)
``image_to_pbr_filters``      Pyramid Gaussian blur, Fast Guided Filter, morphology, Scharr, color & alpha helpers
``image_to_pbr_seamless``     Linear-space DP minimum-error boundary-cut seamless tiling & vectorized 8/16-bit PNG
``image_to_pbr_delight``      3-phase specular/illumination/shadow delighting & canonical 256px surface classifier
``image_to_pbr_math``         Grout-polarity Height, SFS, UV-octave Normal, tangent GTAO & Roughness/Metallic engine
``image_to_pbr_blender``      Blender image I/O (EXR/16-bit), Principled/POM/glTF shader graph, Preview & cleanup
``image_to_pbr_ops``          Runtime entry, staging guards, Retune, Inspect, Photo Drop & atomic PNG/ORM export
``image_to_pbr_card``         Ergonomic 4-tab corner card (PBR / Peel / Paint / Atlas), disclosures & preview (NO_NUMPY)
``image_to_pbr_card_tabs``    Compact Peel, Paint, Atlas tab builders & 2-step AI Clean confirmation UI (NO_NUMPY)
``image_to_pbr_ui``           Operators, Material Properties panel, ``+`` menu & ``View > Angelo`` registration
``photo_peel/spec``           Closed ``photo_peel_ops`` schema & seamless mode normalization (NO_NUMPY)
``photo_peel/geometry``       Heckbert homography, Zhang-He aspect, PCHIP Coons edges & stripe-tiled mipmap warp
``photo_peel/seamless``       Edge color-tilt match, exact period alignment, 2-band DP Stitch & organic Stamp
``photo_peel/surfaces``       Vectorized crease-angle segmentation & upright Z-up Fill/Repeat/Model-UV projection
``photo_peel/atlas``          MaxRects BSSF packer (2x-pad gutters), normal-safe 90-deg rotate & ORM compositor
``photo_peel/ai_enhance``     Media Studio image-gen account discovery, missing-provider prompt & billing consent
``photo_peel/ops*``           Blender swatch palette, FACE-attribute non-destructive painting, atlas bake & AI Clean
``photo_peel/interactive_*``  GPU modal 4-corner Quad Picker (4x loupe), base-mesh 3D Surface Painter & AI shortcut
============================  ========================================================================================

Validation
----------

* ``tests/python/angelo_agent/test_native_image_to_pbr.py`` (host): pure-Python isolation, schema validation, 7-archetype
  classifier matrix, resolution invariance, NaN/Inf/HDR/non-square edge fuzzing, delighting/height/normal/GTAO/roughness
  physics, 2K speed/RAM guard, and card slider/hydration/disclosure tests.
* ``tests/python/angelo_agent/test_native_v400_photo_peel.py`` (host): homography, Zhang-He aspect, all-4-edge PCHIP
  Coons bends, RGBA edge matching, exact pattern-period alignment, Stitch & worst-case Stamp seam coverage, vectorized
  10K-face segmentation & Fill/Repeat/90-deg UV projection, 2x-pad atlas gutters, OpenGL/DirectX 90-deg normal rotation,
  real Media Studio account discovery, 2-step AI Clean confirm & compact 4-tab card height (< 720 px) checks.
* ``tests/python/angelo_agent/test_blender_image_to_pbr.py`` (native Blender): staged ``angelo_scene_program`` GENERATE,
  RETUNE commit, INSPECT read-only, and rollback zero-leak tests, Photo Drop PBR, POM + glTF AO + DirectX wiring,
  16-bit PNG + ORM export, OBJECT-linked slot isolation, HDR EXR round-trip, path security refusal, and Undo/Redo.
* ``tests/python/angelo_agent/test_blender_v400_photo_peel_e2e.py`` (native Blender): perspective extraction, spaced
  names, auto-naming collision safety, save/reload ``use_fake_user`` persistence, non-destructive Paint + Clear restoring
  original UVs & material slots, tiled-UV-safe & idempotent double-bake PBR Atlas, mixed DirectX/OpenGL normal conversion,
  multi-user mesh refusal, ``execute_read_only_program``, staged ``PREVIEW``/``APPLY``, and AI Providers operator safety.
