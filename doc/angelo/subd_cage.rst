.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

###################################################
Low-LoD SubD Control Cages & Bought-Asset Cleanup
###################################################

Overview
========

``subd_cage_ops`` turns dense, sloppy bought or AI-generated meshes into clean low-LoD quad control cages with proper
edge loops, holding loops, bevel weights/creases, and render-time GPU Subdivision across macOS, Windows, and Linux.

Operations (``subd_cage_ops``)
==============================

* ``AUDIT`` *(read-only)*: reports ``subd_score`` (0-100), quad ratio, **curved-region N-gons and triangles**
  (separated from harmless planar caps), vertex valence poles (3, 5, 6+ and curved hotspots), non-planar quad warp,
  sliver quads, coplanar redundant-face waste, unsupported sharp edges, bevel clamp-overlap collapse risk, live C++
  ``SubsurfModifier.gpu_subdivision_status``, and optional two-sided Hausdorff fidelity against ``reference_object``.
* ``RECONSTRUCT_CAGE``:
  * **Path A (Reverse-SubD)**: detects baked Catmull-Clark meshes and runs guarded ``DECIMATE(UNSUBDIV)`` verified
    against the source with two-sided Hausdorff distance.
  * **Path B (Bought-Asset / Sculpt / Tri-Soup)**: optionally strips baked bevels via native ``mesh.bevel_edit(REMOVE)``,
    runs native C++ ``object.retopology`` (``use_marked_edges=True``, ``pure_quads=True``), applies chosen
    ``edge_support`` (``BEVEL_WEIGHT``, ``HOLDING_LOOPS``, or ``CREASE``), and places ``SUBSURF(levels=0, render_levels=2)``
    last in the modifier stack so GPU Subdivision stays enabled.
* ``ADD_HOLDING_LOOPS``: inserts symmetric twin holding loops on both sides of sharp or indexed edges
  (``segments=2, profile=1.0``).
* ``SET_BEVEL_WEIGHT``: writes Blender 5.3 ``bevel_weight_edge`` mesh attributes + ``BEVEL(WEIGHT, MITER_ARC)`` + ``SUBSURF`` last.
* ``SET_CREASE``: writes Blender 5.3 ``crease_edge`` mesh attributes + ``SUBSURF`` last.
* ``FLOW_CONNECT``: relaxes interior quad edge loops smoothly along surface curvature flow.
* ``CONVERT_BAKED_BEVEL``: strips destructive baked bevels with ``mesh.bevel_edit(REMOVE)`` and installs live ``BEVEL(WEIGHT)`` + ``SUBSURF``.

Related Modeling & Generation Upgrades
======================================

* ``mesh_remesh(mode='RETOPOLOGY')``: invokes Angelo's native C++ quad retopology directly inside scene programs.
* ``mesh_loop_cut(cuts=2, offset=0.8)``: symmetric twin holding-loop pinch along quad edge rings.
* ``mesh_profile(op='EXTRUDE', subd_caps=True)``: quad perimeter-inset flat caps for pinch-free SubD.
* ``angelo_studio_generate`` -> ``subd_cage_ops(operation='RECONSTRUCT_CAGE')``: converts imported AI-generated GLB meshes into low-LoD quad SubD cages with live render-time GPU Subdivision.
* ``mesh_remesh(mode='RETOPOLOGY')`` & ``subd_cage_ops``: expose Angelo's native C++ ``object.retopology`` controls
  (``sharp_angle_deg``, ``use_marked_edges``, ``curvature_weight``, ``pure_quads``, ``preserve_attributes``);
  use ``job_retopology`` for asynchronous background retopology jobs on very dense sculpts.

UI Access
=========

Open chat bar :menuselection:`+ --> Model --> Scene Groups, Primitives & Splines` (or **F3** > **Pro Scene**) and
expand **SubD & Low-LoD Cage**.
