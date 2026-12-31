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
* **Dynamic 360° Camera-Axis Perspective Flattening (``SETUP_CAMERA_FLATTEN``, ``TOGGLE_CAMERA_FLATTEN`` — v4.1.0):**
  * Implements the *Guilty Gear* / wide-angle anime facial-distortion correction technique across macOS, Windows, and
    Linux using a compiled Blender 5.3 Geometry Nodes modifier (``Angelo_CameraFlatten_GN``, zero Python handlers).
  * Compresses vertex depth dynamically along the active camera's live viewing axis (``CAMERA_Z`` sensor-parallel exact
    telephoto focal equivalence, or ``TO_CAMERA`` radial sightline) around a pose-aware ``HeadPivot`` Empty so wide-angle
    close-up lenses (e.g. ``16–28 mm``) project facial features with natural portrait/telephoto proportions
    (``target_focal_mm``, e.g. ``85–135 mm``) from every angle across a full 360° orbit while keeping the scene, jacket
    collar, and torso in dramatic wide-angle 3D.
  * Supports ``AUTO_FOV`` (unified long-edge 35 mm focal equivalence across landscape & portrait frames, optional
    ``distance_falloff_m``, auto-disabling on telephoto, orthographic, panoramic, or missing cameras/pivots) and
    ``MANUAL`` (``0.0–0.95``, strictly depth-order preserving for bangs, eyes, lashes, and inverted-hull ink outlines),
    auto-links sibling hair (including Angelo Stylized Hair root Empties), eye, brow, lash, and accessory meshes in
    lockstep, sums ``Head`` + all recursive descendant bone weights (VRoid eyes, Rigify jaw/teeth, hair chains) in a
    unified metric world frame (immune to FBX ``+90° X`` / ``0.01`` scale and already-posed rigs), writes editable
    Weight-Paint ``Angelo_CamFlatten_Mask`` vertex groups (with 1-click **Paint Mask** in the card, ``HEAD`` / ``WHOLE``
    / ``CUSTOM_VGROUP``), pins the modifier strictly last (``use_pin_to_last``), automatically suppresses flattening
    during mesh/engine exports (GLB/FBX/OBJ/STL/USD/Link) so characters never double-flatten, captures and restores
    pre-flatten ``CORNER`` split normals via ``GeometryNodeSetMeshNormal(mode='FREE', domain='CORNER')`` with ``0.0``
    drift for cel/toon lighting, bumps Cycles ``shadow_terminator_geometry_offset`` (restored on ``REMOVE``), and
    provides an instant keyframeable **Before / After** toggle. Note: extreme flattening (``>= 0.80``) under hard side
    lights can narrow cast shadows and subtly shift tangent-space normal maps whose tangents recompute from deformed
    positions; cel/toon shading and custom split normals remain exact.
* **Through-Bangs Eye, Lash & Brow Transparency (``SETUP_THROUGH_BANGS``, ``TOGGLE_THROUGH_BANGS`` — v4.1.0):**
  * Clean-room native Blender 5.3 Geometry Nodes overlay (``Angelo_ThroughBangs_GN``, zero Python handlers, EEVEE Next
    and Cycles parity) that projects occluded lashes, eyebrows, and optional eyes over front hair/bangs strictly along
    the active camera ray (``0.0 px`` screen-space perspective shift) using a lightweight camera-ray-only shadowless
    subset mesh (``LASHES_BROWS``, ``LASHES_ONLY``, or ``EYES_AND_BROWS``).
  * Evaluates live hair occlusion via ``GeometryNodeRaycast`` across both Perspective and Orthographic cameras (auto-gating panoramic cameras and multi-lock ``Hair Collection`` or single-mesh VRoid hair proxies), smoothly fades out at side-profile head angles
    (``profile_fade_start_deg=45°`` to ``profile_fade_end_deg=78°``) using a ``Head``-bone-parented pivot Empty,
    deletes unoccluded overlay points cleanly, preserves source Shape Keys (via pure-C ``AVERAGE`` RNA drivers), source Base Color & alpha-cutout lash textures, coexists in strict stack order with ``Angelo_CameraFlatten_GN`` (automatically suppressed during mesh/engine exports),
    supports instant **Before / After** toggling, and exports clean-room **MIT** stencil/depth shaders for Unity URP,
    Unreal Engine 5, Godot 4, and Three.js (``EXPORT_ENGINE_SCRIPTS(include_through_bangs_shaders=True)``).
* **Layered ``.psd`` Export & Cross-Engine Runtime Scripts / MIT Shaders (``EXPORT_PSD``, ``EXPORT_ENGINE_SCRIPTS``):**
  * Pure-Python PackBits-compressed 8-bit RGBA ``.psd`` export (preserving Unicode layer names, opacity, and visibility)
    compatible with Photoshop, Clip Studio Paint, Live2D Cubism, Spine, and Inochi2D.
  * Verified engine-matched 2D-Look blendshape scripts for Unity (``Angelo2DViewCheat.cs``, left-handed ``-X`` yaw),
    Godot 4 (``angelo_2d_view_cheat.gd``), Three.js (``angelo2DViewCheat.js``, zero per-frame allocations), and Unreal
    Engine (``angelo_2d_view_cheat_spec.json``), plus clean-room **MIT** Camera-Axis Perspective Flatten vertex shaders
    (``AngeloCameraFlatten.hlsl``, ``AngeloCameraFlatten_UE5.hlsl``, ``angelo_camera_flatten.gdshader``,
    ``angeloCameraFlatten.js``) and **MIT** Through-Bangs Transparency shaders (``AngeloThroughBangs_UnityURP.shader``,
    ``AngeloThroughBangs_UE5.hlsl``, ``angelo_through_bangs.gdshader``, ``angeloThroughBangs.js``).
* **Turn Preview & Secondary Spring Hair Bake (``BAKE_TURN_PREVIEW``):**
  * Bakes yaw/pitch sweep, 360° orbit, or idle sway plus damped secondary spring hair bone motion onto Blender 5.3
    layered Action ``ChannelBag`` F-Curves using a dedicated non-destructive preview camera when orbiting 3D heads.

Verification
------------

* Host unit, PSD codec round-trip, math symmetry, optical telephoto proof, and fail-closed PREVIEW security suites:
  ``tests/python/angelo_agent/test_native_v400_puppet_25d.py``,
  ``tests/python/angelo_agent/test_native_v410_camera_flatten.py``, and
  ``tests/python/angelo_agent/test_native_v410_toumeikan_anime.py``.
* Live headless Blender 5.3.1 end-to-end suites (including depsgraph zero-cycle audit, 360° orbit flattening, ``0.0``
  normal-drift proof, Through-Bangs camera-ray alignment, and real EEVEE Next & Cycles rendered verification):
  ``tests/python/angelo_agent/test_blender_v400_puppet_25d_e2e.py``,
  ``tests/python/angelo_agent/test_blender_v410_camera_flatten.py``, and
  ``tests/python/angelo_agent/test_blender_v410_toumeikan_anime.py``.
