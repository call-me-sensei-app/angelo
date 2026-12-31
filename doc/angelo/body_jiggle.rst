.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Body Jiggle Studio (Breast & Butt Secondary Motion)
===================================================

Angelo 4.0 ships a unified **Body Jiggle Studio** for anatomical soft-tissue secondary motion on breasts and glutes
inside the **Animator Pack** corner card (:menuselection:`+ --> Rig --> Animator Pack`, **Body Jiggle** tab). Quick
links also open it from :menuselection:`+ --> Rig --> Flesh` and the VRM export panel, alongside
**View > Angelo > Rig** (**Set Up Body Jiggle**, **Adjust Body Jiggle Regions**, **Test Body Jiggle Bounce**,
**Remove Body Jiggle** — also in **F3** operator search), and the typed ``body_jiggle_ops`` scene-program action.

Everything runs on one exact closed-form damped harmonic oscillator solver and one cross-platform Blender 5.3 pipeline
(identical on macOS, Windows, and Linux) with zero per-frame Python handlers.

Architecture & Modes
--------------------

* **Mesh Mode (default ``mode="AUTO"`` — zero rig edits):**
  * Drives body meshes and bound garments in lockstep via bone-parented anchor/jiggle Empty proxies (``A`` + ``J``)
    feeding a shared compiled Geometry Nodes deformer (``Angelo_BodyJiggle_GN``) using local-frame delta
    ``M = T_J * Invert(T_A)`` weighted by smooth per-region mesh attributes.
  * Works accurately under arbitrary 180° torso rotations, supports Cycles/EEVEE multi-step motion blur, never modifies
    your rig bones or vertex weights, and leaves an un-jiggled mesh bit-exact (``0.0 mm`` drift).
* **Bone Mode (``mode="BONE"`` — game/VTuber export ready):**
  * Automatically reuses existing breast/glute bones on Rigify (preferring control bones over ``DEF-`` and anchoring to
    their true parent bone such as ``ORG-spine.003``), VRM/VRoid, MMD, DAZ, and CC4 rigs using whole-token boundary
    matching (excluding false positives like ``button_chest``), or injects unconnected leaf bones (``jiggle_breast.L/R``,
    ``jiggle_glute.L/R``) with zero-drift rigid-cluster anchor weight stealing (including Rigify ``DEF-pelvis.L/R``
    siblings with slot-freeing consolidation into the primary anchor under the 4-bone influence cap) and exact backup
    restoration on ``REMOVE``.
  * Bakes secondary motion non-destructively into a Blender 5.3 native ``Action.layers`` ``OFFSET`` layer
    (``Angelo_Jiggle``) with ``Base`` identity anchor keys so muting or deleting the jiggle layer restores the exact
    original animation (including NLA-only rigs).
* **Coupled Cloth + Soft-Tissue IPC Mode (``mode="COUPLED_IPC"`` — two-way frictional contact):**
  * Drives an animated rigged character's torso kinematically (``hold = -1.0``) while simulating breast and glute regions
    as volumetric Finite-Cell ``FLESH_TISSUE`` soft bodies coupled two-way with zero-self-intersection frictional cloth
    garments via Angelo's native C++ ``bf_intern_angelo_deformable`` Exact IPC solver (macOS Metal/CPU, Windows CUDA/CPU,
    Linux CUDA/CPU).
  * Supports unrigged loose garments (slip dresses, open necklines), multi-zone garment stiffness maps
    (``fabric_zone_mode="ANATOMICAL"`` or explicit ``fabric_zones`` vertex-group panels via ``fabric_of``), non-destructive
    post-Armature Geometry Nodes Shape-Key playback, and quantitative contact telemetry (``median_side_gap_mm``,
    ``median_center_gap_mm``, ``side_within_3mm_pct``, ``center_drapes_freely``, ``vertical_cushioning_pct``).
* **Anisotropic Piecewise Physics & Anatomical Regions:**
  * Analytically integrates a 3-axis anisotropic piecewise asymmetric damped harmonic oscillator (sub-stepped closed-form
    propagators at ``<= 1/120 s`` for frame-rate invariance across 24–120 fps, stiffer inward chest/pelvis wall rebound
    and softer downward drop vs snappy upward rebound), with exact Newton-shot periodic loop closure (``loop=True``),
    cut/teleport detection, asymmetric ``tanh`` inward/medial wall clamping, multi-axis volume-preserving squash-and-stretch
    driven by both outward normal and vertical bounce (``sx * sy * sz == 1.0``), and 4 presets (``FIRM``, ``NATURAL``,
    ``SOFT``, ``STYLIZED``) plus 4 clothing support modifiers (``NONE``, ``LIGHT``, ``FITTED``, ``TIGHT``).
  * Automatically locates bilateral breast and glute lobes from half-space-filtered 64×48 depth-map baselines, anchors
    to upper-chest/existing-bone parents, applies a cohesive ``C²`` dome weight profile, warns via ``needs_check`` on
    loose/skirted silhouettes, and transfers weights to fitted garments via nearest-body lookup so clothing moves in
    lockstep without clipping.
  * Coexists cleanly with Angelo's native **Flesh** modifier (``Armature -> Angelo_BodyJiggle -> Flesh -> Subsurf``) with
    automatic ``flesh_attenuation``.
* **Interactive Viewport Editor & Non-Destructive Preview:**
  * **Adjust Body Jiggle Regions** (``angelo.body_jiggle_regions_modal``) draws mirrored 3D ellipsoid handles and a live
    thermal falloff weight heatmap without mutating mesh data until Enter.
  * **Test Bounce** (``TEST_BOUNCE`` / ``angelo.body_jiggle_test_bounce``) plays a non-destructive 2-hop preview on idle
    characters and auto-restores on cancel, ``load_pre``, or ``save_pre``.
* **Cross-Engine Physics Export (Double-Apply Guarded):**
  * Strictly separates ``BAKED`` (baked curves, runtime physics disabled) from ``RUNTIME`` (live baked jiggle muted during
    export via ``runtime_export_guard``; refuses Mesh mode with ``REQUIRES_BONES`` instead of silently editing the rig).
  * Exports pole-matched parameters for **VRM 1.0** (``VRMC_springBone`` merging cleanly with auto-detected hair springs),
    **VRChat** (``VRCPhysBone v1.1`` manifest + Unity C# installer), **Godot 4.6+** (``SpringBoneSimulator3D`` JSON +
    ``EditorScenePostImport`` GDScript), and **Unreal 5** (experimental ``AnimDynamics`` / ``KawaiiPhysics`` JSON +
    pasteable AnimBP snippet).

Verification
------------

* Host pure-Python/NumPy math, anatomical detector, weight transfer, parameter mapping, companion generator, schema,
  discovery, and UI shell suite: ``tests/python/angelo_agent/test_native_v400_body_jiggle.py``.
* Live headless Blender 5.3.1 end-to-end suite (verifying Mesh GN parity under 180° rotation, garment lockstep, Flesh
  modifier stacking, Bone mode zero-drift weight stealing, Blender 5.3 ``Action.layers`` ``OFFSET`` baking, VRM/VRChat/
  Godot/Unreal exports, exact ``REMOVE`` restoration, and PREVIEW isolation):
  ``tests/python/angelo_agent/test_blender_v400_body_jiggle_e2e.py``.
