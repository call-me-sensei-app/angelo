.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

2.5D Layered Puppet & 2D-Look Anime
===================================

Angelo 4.0 ships a 3D-native **2.5D Layered Puppet, Hybrid 2.5D-Head-on-3D-Body & Full-360° Camera-Driven 2D-Look**
studio inside the **Anime & Stylized** corner card (:menuselection:`+ --> Create --> Render --> Anime & Stylized`,
**2.5D Puppet** and **2D-Look 3D** tabs) and via the typed ``puppet_25d_ops`` scene-program action.

No proprietary Live2D SDK, WebGL runtime, or external image library is required: every puppet and view-cheat rig uses
native Blender 5.3 meshes, shader nodes, Armatures, Shape Keys, and Python-free C Simple Expression drivers that work
identically on macOS, Windows, and Linux and export via ``.glb`` / ``.fbx`` or layered ``.psd``.

Capabilities
------------

* **3D-Native 2.5D Layered Puppet (``BUILD_PUPPET``, ``DECOMPOSE_IMAGE``):**
  * Accepts an existing layered Adobe ``.psd`` file (pure-Python v1 8-bit RGB/RGBA PackBits reader with full Unicode
    ``8BIMluni`` CJK/Latin layer names and raster layer masks), a folder or list of aligned transparent PNG layers, a
    single portrait image (border-connected background keying + harmonic occlusion inpainting behind bangs, eyes, mouth,
    and chin + anti-fringe RGB dilation), or built-in procedural anime starter presets (``ANIME_PORTRAIT``,
    ``CHIBI_PUPPET``, ``HYBRID_HEAD_ONLY``).
  * Builds alpha-trimmed, concentric curved subdivided quad cards spaced in deterministic Z-strata (default ``3.5 mm``)
    so EEVEE and Cycles render crisp depth order without Z-fighting or layer crossing.
  * Wires dynamic sclera-anchored shader eye-iris clipping (mask stays locked to the sclera card in object space as the
    iris shifts; note that glTF 2.0 does not preserve multi-texture alpha-multiply shaders, so bake or use mask geometry
    when targeting external glTF engines), an Armature with secondary spring hair bones (``Bangs``, ``SideHair_L``,
    ``SideHair_R``, ``BackHair``), spherical-shell ``HeadTurn_L/R`` and ``HeadPitch_Up/Down`` FFD shape keys, 14 core
    ARKit-named facial expression keys (blink, gaze, brow, jaw, smile, cheek puff), a glTF-excluded rear 3D shadow-caster
    proxy sphere, and pose-aware ``HeadPivot`` + ``XYZ`` ``CamRef`` C Simple Expression camera-angle drivers.
* **Upright 2.5D Head on a 3D Body (``ATTACH_TO_BODY``):**
  * Mounts a 2.5D layered head rig strictly upright onto any 3D body mesh or rigged armature ``Head`` bone (even on
    rolled, tilted, or scaled rigs), hides redundant 2D body cards, and adds a skin-shaded 3D neck collar bridge.
* **Full-360° Camera-Driven 2D-Look Cheats on Real 3D Anime Heads (``SETUP_3D_VIEW_CHEAT``):**
  * Works on standalone heads AND full-body T-pose/A-pose characters (via Angelo's ``angelo_anime_landmarks``, Head bone
    vertex weights, or vertical neck-width profiling).
  * Adds 6 smooth, neck-seam-safe symmetric additive corrective shape keys (``Angelo2D_YawLeft``, ``Angelo2D_YawRight``,
    ``Angelo2D_PitchUp``, ``Angelo2D_PitchDown``, ``Angelo2D_DepthFlatten``, ``Angelo2D_SilhouettePop``) driven by a
    pose-aware ``HeadPivot`` + ``XYZ`` ``TRACK_TO`` camera reference and pure C Simple Expressions (runs with Auto-Run
    Python Scripts disabled; tracks the bound scene camera cleanly while keeping 3D cast shadows and reflections intact).
* **Layered ``.psd`` Export & Cross-Engine Runtime Scripts (``EXPORT_PSD``, ``EXPORT_ENGINE_SCRIPTS``):**
  * Pure-Python PackBits-compressed 8-bit RGBA ``.psd`` export (preserving Unicode layer names, opacity, and visibility)
    compatible with Photoshop, Clip Studio Paint, Live2D Cubism, Spine, and Inochi2D.
  * Verified engine-matched runtime scripts for Unity (``Angelo2DViewCheat.cs``, left-handed ``-X`` yaw), Godot 4
    (``angelo_2d_view_cheat.gd``), Three.js (``angelo2DViewCheat.js``, zero per-frame allocations), and Unreal Engine
    (``angelo_2d_view_cheat_spec.json``, left-handed ``+X`` forward / ``-Y`` left).
* **Turn Preview & Secondary Spring Hair Bake (``BAKE_TURN_PREVIEW``):**
  * Bakes yaw/pitch sweep, 360° orbit, or idle sway plus damped secondary spring hair bone motion onto Blender 5.3
    layered Action ``ChannelBag`` F-Curves using a dedicated non-destructive preview camera when orbiting 3D heads.

Verification
------------

* Host unit, PSD codec round-trip, math symmetry, and fail-closed PREVIEW security suite:
  ``tests/python/angelo_agent/test_native_v400_puppet_25d.py``.
* Live headless Blender 5.3.1 end-to-end suite (including depsgraph zero-cycle audit and real rendered verification):
  ``tests/python/angelo_agent/test_blender_v400_puppet_25d_e2e.py``.
