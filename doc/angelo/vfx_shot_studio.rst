.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

VFX Shot Studio & Adaptive Workspace Focus
==========================================

Angelo v4.0.0 ships a pure-native, cross-platform **VFX Shot Studio** (macOS, Windows, and Linux) together with
**Adaptive Workspace Focus** artist discipline profiles. Every VFX workflow is hosted directly inside existing Studio
corner cards (zero net-new floating cards) and exposed to AI coding agents through a single operation-dispatched native
verb (``vfx_shot_ops``; zero extra top-level deferred MCP tools).

Where to Find It
----------------

* **VFX Plate, Lens, LookDev & Shadow Catcher Pro**: chat bar
  :menuselection:`+ --> Render --> Light Mixer & Camera` (open the **VFX** tab).
* **VFX Render Layers, Multi-Layer EXR AOVs, Nuke/Fusion Scripts & Dailies**: chat bar
  :menuselection:`+ --> Render --> Takes & Render Queue` (open the **VFX Layers** tab).
* **OCIO/ACES Audit, Log Plate Ingest, 2.5D Projection, Clean Plate & 3DGS Set Extension**: chat bar
  :menuselection:`+ --> Render --> Pipeline, USD & Deep EXR` (open the **VFX Pipeline** tab).
* **Adaptive Workspace Focus & Starter Shelves**: First-Launch Setup Card (**Focus** picker) or chat bar
  :menuselection:`+ --> Model --> Custom Shelves & Guide`.

Adaptive Workspace Focus (Never Hides Tools)
--------------------------------------------

Artists can choose one of 7 discipline profiles without ever hiding a feature or mutating ``.blend`` files:

* ``ALL_AROUND`` — All-Around 3D (balanced default)
* ``VFX_FILM`` — VFX & Compositing
* ``GAME_DEV`` — Game Dev & Real-Time
* ``CHARACTER_AVATAR`` — Characters & VTuber
* ``ANIMATION_MOCAP`` — Animation & MoCap
* ``ARCHVIZ_BIM`` — ArchViz & BIM
* ``PRODUCT_MAKER`` — Product & 3D Print

Preferences persist atomically to ``workspace_focus.json`` under the Angelo user config directory, broadcast
``PREF_UPDATE`` on ``StateBus``, and prioritize Studio Command Palette results, intent sections, card default tabs,
empty-chat prompt suggestions, Workflow Migrator ranking, and 1-click starter Custom Shelves & Radial Pie slots.

VFX Shot Studio Pillars (``vfx_shot_ops``)
------------------------------------------

1. **Color, OCIO / ACES & Plate Ingest**:
   ``AUDIT_COLOR``, ``FIX_COLOR``, ``SET_OCIO_PROFILE`` (``ACES_2_0``, ``ACES_1_3``, ``AGX``, ``STANDARD``),
   ``INGEST_PLATE`` (ARRI LogC4/LogC3, Sony S-Log3, REDLog3G10, Canon Log 2, Apple Log, linear EXR, sRGB with
   ``.cube`` LUT validation & ASC CDL grading), and ``CALIBRATE_MACBETH`` (24-patch linear ColorChecker solver).
2. **Camera Overscan, Lens Calibration & 32-Bit STMaps**:
   ``SET_OVERSCAN``, ``CLEAR_OVERSCAN`` (FOV-preserving sensor scaling + EXR ``displayWindow``/``dataWindow``),
   ``SOLVE_LENS_GRID`` (Brown-Conrady radial/tangential Levenberg-Marquardt solver), ``GENERATE_STMAPS`` (paired
   32-bit float OpenEXR undistort & redistort STMaps), ``VERIFY_STMAP_ROUNDTRIP`` (sub-pixel error audit), and
   ``EXPORT_VFX_CAMERA`` (Z-up to Y-up coordinate conversion for Foundry Nuke, Houdini, Maya, and After Effects).
3. **LookDev Reference Rig & Clipped-HDRI Unclipper**:
   ``SPAWN_LOOKDEV_RIG`` (18% linear mid-grey ball, pristine mirror chrome, realistic micro-roughness chrome, and
   24-patch linear Macbeth card parented cleanly to the camera), ``REMOVE_LOOKDEV_RIG``, ``BUILD_LOOKDEV_WEDGE``
   (360-degree multi-HDRI turntable wedge), and ``UNCLIP_HDRI`` (clipped-sun hotspot extractor + analytical Sun lamp
   placement + smooth-cone HDRI unclipping).
4. **CG-to-Plate Integration & Shadow Catcher Pro**:
   ``SETUP_SHADOW_CATCHER_PRO`` (separates cast shadow, GI bounce, specular reflection, and ambient occlusion without
   Cycles' milky background brightening), ``MATCH_PLATE_GRAIN`` (Immerkaer high-pass + MAD per-channel plate noise
   matcher), and ``TUNE_INTEGRATION`` (optical light wrap, black/white floor match, and premult edge blend).
5. **Declarative VFX View Layers, EXR AOVs & Nuke/Fusion Comp Bridge**:
   ``MANAGE_LAYERS`` (``INCLUDE``, ``HOLDOUT``, ``INDIRECT_ONLY``, ``EXCLUDE`` + Cycles Light Linking),
   ``APPLY_AOV_PRESET`` (``VFX_COMP_STANDARD``, ``VFX_RELIGHT_LIGHTGROUPS``, ``VFX_CRYPTOMATTE_FULL``,
   ``VFX_DATA_UTILITY`` with VRAM buffer estimator), ``VALIDATE_AOVS`` (beauty-parity verification), and
   ``EXPORT_COMP_SCRIPT`` (1-click Foundry Nuke ``.nk``, DaVinci Resolve Fusion ``.comp``, or Blender Compositor
   node graph).
6. **2.5D Projection, Clean Plate, 3DGS Set Extension, OTIO/EDL & Dailies**:
   ``SETUP_PROJECTION``, ``BAKE_PROJECTION`` (multi-camera feathered 2.5D projection), ``EXTRACT_CLEAN_PLATE``
   (temporal-median occluder removal), ``SETUP_GSPLAT_SET_EXT`` (hybrid 3D Gaussian Splatting shadow-catcher set
   extension), ``INGEST_TIMELINE`` (OpenTimelineIO ``.otio`` & CMX 3600 ``.edl`` shot ingest), ``EXPORT_DAILIES``
   (pure-stdlib/NumPy bitmap VFX Slate + dynamic burn-in PNG dailies + Kitsu/AYON/ShotGrid publish manifest), and
   ``PREFLIGHT_VFX_QUEUE`` (pre-render VRAM & disk footprint check).

Read-Only Operations
--------------------

``HELP``, ``INSPECT``, ``AUDIT_COLOR``, ``SOLVE_LENS_GRID``, ``VERIFY_STMAP_ROUNDTRIP``, ``VALIDATE_AOVS``, and
``PREFLIGHT_VFX_QUEUE`` execute without mutating scene data.
