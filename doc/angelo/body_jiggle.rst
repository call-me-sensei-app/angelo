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
  * Automatically reuses existing breast/glute bones on Rigify (preferring control bones over ``DEF-``), VRM/VRoid,
    MMD, DAZ, and CC4 rigs using whole-token boundary matching (excluding false positives like ``button_chest``), or
    injects unconnected leaf bones (``jiggle_breast.L/R``, ``jiggle_glute.L/R``) with zero-drift anchor weight stealing
    (``w_jiggle = f * w_anchor``, ``w_anchor' = (1 - f) * w_anchor``), 4-bone influence cap, and exact backup restoration
    on ``REMOVE``.
  * Bakes secondary motion non-destructively into a Blender 5.3 native ``Action.layers`` ``OFFSET`` layer
    (``Angelo_Jiggle``) with ``Base`` identity anchor keys so muting or deleting the jiggle layer restores the exact
    original animation (including NLA-only rigs).
* **Exact Closed-Form Physics & Anatomical Regions:**
  * Analytically integrates the damped harmonic oscillator (no RK4/Euler instability or timestep blow-up across 24–120 fps),
    with exact periodic loop closure (``loop=True``), cut/teleport detection, asymmetric ``tanh`` inward/medial wall
    clamping, apex-compensated volume-preserving squash-and-stretch, and 4 presets (``FIRM``, ``NATURAL``, ``SOFT``,
    ``STYLIZED``) plus 4 clothing support modifiers (``NONE``, ``LIGHT``, ``FITTED``, ``TIGHT``).
  * Automatically locates bilateral breast and glute lobes from chest/pelvis anchor bones and 64×48 depth-map rolling-ball
    chest/pelvis wall baselines, warns via ``needs_check`` on loose/skirted silhouettes, and transfers weights to fitted
    garments via nearest-body lookup so clothing moves in lockstep without clipping.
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
