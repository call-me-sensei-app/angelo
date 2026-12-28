.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

##############################################
Limb Twist Ramp & Game-Ready Corrective Bones
##############################################

Angelo v4.0.0 adds a cross-platform (macOS, Windows, Linux) limb twist-bone builder, anisotropic harmonic edge-loop
"coil-spring" weight ramper, and automated game-ready corrective-bone studio hosted inside **Geodesic Skinning &
Playback** (zero net-new floating cards), exposed to every built-in and external MCP agent via
``twist_corrective_ops``, and hooked directly into **Rig from Markers** (``rig_auto_weights.clean_weights``).

Capabilities
============

1. **Game-Engine-Safe Limb Twist Chains** (``BUILD_TWIST``, ``ADOPT_TWIST``):
   Creates sibling deforming twist bones under Forearm, UpperArm, Thigh, and Shin (``N = 2..6``, or auto-sized via
   ``M >= ceil(tau / (2 * acos(rho)))`` — ``N = 3`` achieves 97.3% LBS cross-section radius retention at 80° twist)
   without ever inserting bones between direct game-engine parent pairs (``hand_l <- lowerarm_l``,
   ``foot_l <- calf_l`` remain intact for UE5 Mannequin, Unity, and Godot). Supports ``DISTAL``, ``PROXIMAL``
   counter-twist, ``BOTH``, and ``AUTO`` modes, driving single-axis ``rotation_euler[1]`` (``rotation_mode='XYZ'``)
   purely via Blender 5.3 C Simple Expressions (``SWING_TWIST_Y`` or sign-flip-invariant projected quaternion twist
   for misaligned hands/feet, zero Python runtime handlers, safe under ``--disable-autoexec``). Automatically adopts
   existing Rigify ``DEF-forearm.*`` / UE5 twist chains without overriding keyed animations.

2. **Anisotropic Harmonic "Coil-Spring" Edge-Loop Weight Ramp** (``SMOOTH_RAMP`` + ``rig_auto_twist_ramp``):
   Solves a positive-weight anisotropic Laplace equation ``L u = 0`` on the limb mesh patch with circumferential
   edges perpendicular to the bone axis weighted ``anisotropy`` (default ``6x``) stiffer than axial edges, spatial
   vertex welding across FBX/UV hard-edge seams, and automatic axial fallback for disconnected sleeves/cuffs. Maps
   ``u in [0, 1]`` through a strict 2-node partition-of-unity basis (``LINEAR`` default for uniform coil twist rate,
   ``SMOOTHSTEP`` for ``N <= 2``, and ``SEAM`` mode for Rigify B-bone limbs) while preserving total limb share
   ``S_F(v)`` and capping vertices at ``max_influences`` (default ``4``) via chain-aware folding.

3. **Automated Game-Ready Corrective Bones** (``BUILD_CORRECTIVES``):
   Builds anatomical volume-preserving corrective bones (``HIP_GLUTE``, ``HIP_FRONT_CROTCH``, ``SHOULDER_DELTOID``,
   ``SHOULDER_AXILLA``, ``ELBOW``, ``KNEE``, ``WRIST``, ``FULL_BODY``, and ``CUSTOM``) placed via armature-space BVH
   surface raycasting and local limb-radius estimation. Driven strictly by roll-, twist-, and sign-flip-invariant
   bilinear quaternion ``PLANAR`` (with optional ball-joint out-of-plane gate) or ``CONE`` C Simple Expressions with
   mandatory live depsgraph probing. Weights are carved exclusively from each corrective bone's own parent donor via
   geodesic Dijkstra + hemisphere + ellipsoidal falloff so non-trigger poses remain mathematically identical.

4. **LBS Deformation Validation, Action Baking & Exact Reversible Removal** (``INSPECT``, ``DIAGNOSE``, ``PLAN``,
   ``VALIDATE_DEFORM``, ``BAKE``, ``REMOVE``):
   Runs quantitative deformation tests with Armature ``Preserve Volume`` disabled (pure engine LBS), verifying
   ring twist uniformity, linearity/monotonicity, minimum cross-section radius retention, joint bend volume retention,
   rest-pose identity, <=4 influences, native C driver compliance (``driver_rules.problem is None``), and
   ``game_rig_names.plan`` hierarchy compliance. ``BAKE`` writes evaluated deform-bone local keyframes (no
   object-level root motion) to a new Blender 5.3 Action with full 4×4 translation/rotation/scale fidelity
   verification, and ``REMOVE`` restores exact pre-edit per-vertex deform weights across all skinned meshes
   referencing the armature (twist drivers assume axial twists within ``±170°`` to avoid ``±180°`` wrap pops).

Verification
============

* Pure-Python host tests (``NO_NUMPY_OK``): ``tests/python/angelo_agent/test_native_v400_twist_corrective.py``.
* Headless Blender 5.3.1 E2E suite (incl. ``--disable-autoexec`` native driver verification):
  ``tests/python/angelo_agent/test_blender_v400_twist_corrective_e2e.py``.
