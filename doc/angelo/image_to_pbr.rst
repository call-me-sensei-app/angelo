.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Image to PBR
============

Angelo turns a single surface photograph or image into a complete 5-map PBR material locally on your machine,
with no external software to install.

Open it from the chat bar :menuselection:`+ --> Tools --> Model --> Image to PBR`, **View --> Angelo --> Model -->
Image to PBR** (or :kbd:`F3` search), **Properties --> Material --> Image to PBR**, drop any photo onto a mesh in the
3D view and choose **Make PBR material**, or invoke ``image_to_pbr`` from ``angelo_scene_program``.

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
``image_to_pbr_card``         Ergonomic corner card with disclosures, hydration, sliders & channel preview (NO_NUMPY)
``image_to_pbr_ui``           Operators, Material Properties panel, ``+`` menu & ``View > Angelo`` registration
============================  ========================================================================================

Validation
----------

* ``tests/python/angelo_agent/test_native_image_to_pbr.py`` (host): pure-Python isolation, schema validation, 7-archetype
  classifier matrix, resolution invariance, NaN/Inf/HDR/non-square edge fuzzing, delighting/height/normal/GTAO/roughness
  physics, 2K speed/RAM guard, and card slider/hydration/disclosure tests.
* ``tests/python/angelo_agent/test_blender_image_to_pbr.py`` (native Blender): staged ``angelo_scene_program`` GENERATE,
  RETUNE commit, INSPECT read-only, and rollback zero-leak tests, Photo Drop PBR, POM + glTF AO + DirectX wiring,
  16-bit PNG + ORM export, OBJECT-linked slot isolation, HDR EXR round-trip, path security refusal, and Undo/Redo.
