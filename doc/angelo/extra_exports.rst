.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

####################
Extended 3D Exporters
####################

In addition to Blender's built-in formats (glTF, FBX, USD, Alembic, OBJ, PLY, STL) and Angelo's native
:doc:`VRM Avatar Export <vrm_export>`, Angelo adds five zero-dependency, non-destructive exporters that stock
Blender 5.x lacks, each under **File > Export** and **F3** search with post-export read-back verification:

3D Manufacturing Format (.3mf)
==============================

**File > Export > 3D Manufacturing Format (.3mf)** (``angelo.export_3mf``).

* Writes a compliant OPC ZIP package (``[Content_Types].xml``, ``_rels/.rels``, ``3D/3dmodel.model``) supporting
  Core Spec 1.2 and the Materials Extension (``basematerials`` display colors and ``colorgroup`` per-vertex color
  attributes).
* Supports millimeter, centimeter, meter, and inch unit output, multi-object build plates, global scale, and
  non-manifold edge reporting for 3D printing slicers (Bambu Studio, PrusaSlicer, Cura, OrcaSlicer).

COLLADA 1.4.1 (.dae)
====================

**File > Export > COLLADA 1.4.1 (.dae)** (``angelo.export_dae``).

* Restores COLLADA export removed in Blender 5.0 for robotics (URDF/ROS/Gazebo), SketchUp, Second Life, and legacy
  game pipelines.
* Exports triangulated meshes, normals, UV maps, vertex colors, Phong/Lambert materials with texture references,
  scene node hierarchy, skeletal skinning (``<library_controllers>`` with inverse bind matrices and vertex weights),
  and optional sampled transform animations (``<library_animations>``).

AutoCAD DXF (.dxf)
==================

**File > Export > AutoCAD DXF (.dxf)** (``angelo.export_dxf``).

* Writes clean ASCII DXF (AC1009 / AutoCAD R12 universal with ``LTYPE``, ``LAYER``, ``$INSUNITS``, and
  ``$MEASUREMENT``) for CAD, CNC, laser cutting, and architectural drafting.
* Exports meshes as ``3DFACE`` surfaces (preserving quads and triangles) or ``LINE`` wireframe edges, plus curve
  objects as ``POLYLINE`` entities on per-object named layers with AutoCAD Color Index (ACI) assignments and
  ``$INSUNITS`` metadata.
* Supports full 3D output as well as 2D orthographic projections (``TOP_XY``, ``FRONT_XZ``, ``SIDE_YZ``).

X3D Extensible 3D (.x3d)
========================

**File > Export > X3D Extensible 3D (.x3d)** (``angelo.export_x3d``).

* Restores X3D 3.3 export removed after Blender 4.1 for scientific visualization, archival repositories, web3D, and
  color 3D printing (Shapeways / Materialise).
* Exports ``IndexedFaceSet`` geometry with normals, texture coordinates, per-vertex RGB colors, ``Material`` and
  ``ImageTexture`` appearances, scene lights, and camera ``Viewpoint`` nodes.

MikuMikuDance Model (.pmx)
==========================

**File > Export > MikuMikuDance (.pmx)** (``angelo.export_pmx``).

* Writes binary PMX 2.0 (UTF-16LE) models compatible with MikuMikuDance (MMD), MikuMikuMoving, and PmxEditor.
* Converts coordinates to left-handed Y-up (``-Z`` forward) with flipped triangle winding and flipped UV V-axis,
  auto-maps humanoid bone names to standard Japanese and English MMD names, writes BDEF1/BDEF2/BDEF4 skinning
  weights, toon materials with outline edges, vertex morphs from Blender shape keys, and display frames.

Modules
=======

``extra_exports_common``, ``extra_exports_3mf``, ``extra_exports_dae_xml``, ``extra_exports_dae``,
``extra_exports_dxf``, ``extra_exports_x3d``, ``extra_exports_pmx_bin``, ``extra_exports_pmx``, and
``extra_exports_ui``.
