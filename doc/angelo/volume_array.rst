.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Volume, Array & Metric UV
=========================

Procedural modeling, layout, metric UV calibration, and plane-locked 2.5D snapping
in one compact corner card.

Features
--------

* **Volume Builder SDF** (``volume_sdf_build`` / ``angelo.volume_sdf_build``):
  Geometry-Nodes-backed SDF CSG (``UNION``, ``DIFFERENCE``, ``INTERSECT``) with
  smooth iterations and normal-offset Dilate/Erode in millimeters. Uses native
  OpenVDB ``MeshToVolume`` / ``VolumeToMesh`` when available and falls back
  cleanly to exact Manifold Boolean + Taubin SDF smoothing.
* **Parametric Array** (``parametric_array_build`` / ``angelo.parametric_array_build``):
  deterministic ``GRID``, ``RADIAL``, ``SPLINE`` (along a curve object), and
  ``PHYLLOTAXIS`` (Vogel golden-angle spiral) arrays with curve-tangent alignment
  and seeded scale/rotation jitter.
* **Real-World Map Size UV** (``uv_real_world_scale`` / ``angelo.uv_real_world_scale``):
  rescales UV islands around their centroids so 1.0 UV unit maps to an exact
  real-world metric tile size (``tile_size_m`` meters).
* **2.5D Surface Snap** (``angelo.snap_25d``): snaps an object onto a target
  surface along two free axes while strictly locking the third work-plane axis
  (``XY``, ``XZ``, or ``YZ``).

User Interface
--------------

Open from the chat bar :menuselection:`+ --> Model --> Volume, Array & Metric UV`
or via **F3** > **Volume, Array & Metric UV** (``angelo.volume_array_card``).
