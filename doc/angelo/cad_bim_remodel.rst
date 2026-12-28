.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

##############################################
CAD / BIM / Revit Remodeling & 3-Way Rev Sync
##############################################

Overview
========

``cad_bim_remodel_ops`` turns raw architect Revit, IFC, STEP, IGES, DXF, DWG, and 3DM exports into clean, instanced,
render-ready archviz assets and keeps remodeled work intact across future architect revisions (``Rev 1 -> Rev 2 -> Rev 3``).
Available identically across macOS, Windows, and Linux.

Ingestion Upgrades
==================

* **IFC2x3 / IFC4 / IFC4.3** (``arch_ifc_io``): raised 512 MiB cap, welded B-Rep shell vertices (1e-6 m grid),
  local origin preservation (``matrix_world``), Revit Element ID (``angelo_revit_element_id``) and Family/Type
  (``angelo_bim_family_type``) extraction, shared Type mesh instancing, Exact Boolean ``IFCRELVOIDSELEMENT`` opening
  cuts, ``Storey -> Category`` collections, and Principled BSDF materials.
* **Revit FBX / glTF / OBJ / STL Assemblies** (``asset_import``): ``profile="ARCH_ASSEMBLY"`` raises default limits
  to 8,192 objects / 10M vertices (hard cap 16,384 / 20M) and tags Revit ``[123456]`` Element IDs automatically.
* **STEP / IGES / DXF / 3DM** (``cad_import_ops``): cross-platform ``angelo_occt`` CMake build (`.dll`/`.so`/`.dylib`),
  plus ``preserve_assembly=True`` preserving DXF layers, ``BLOCK``/``INSERT`` instances, ``POLYLINE``/``SPLINE``, and
  Rhino ``.3dm`` per-object/layer hierarchies.

Operations (``cad_bim_remodel_ops``)
====================================

* ``DIAGNOSE`` *(read-only)*: audits triangle soup, baked ``(0,0,0)`` origins, non-manifold edges, missing UVs,
  uninstanced repeated families, and coplanar z-fighting pairs.
* ``REGISTER_BASELINE``: snapshots the raw architect geometry hash, canonical PCA world matrix, IFC GlobalId, and
  Revit Element ID on ``scene["angelo_bim_sync_v1"]`` before remodeling.
* ``CLEAN_PLANAR``: welds vertices, removes duplicate faces, dissolves coplanar CAD triangles while respecting
  materials/seams/sharps, rebases baked origins, and attaches ``Angelo_ArchBevel`` + ``WeightedNormal``.
* ``AUTO_INSTANCE``: transform-invariant PCA/OBB matching links identical windows, doors, mullions, and columns at any
  world position/rotation onto shared master meshes.
* ``RESOLVE_ZFIGHTING``: detects coplanar overlapping faces (e.g. Revit wall/slab overlaps) and applies deterministic
  0.5 mm clearance.
* ``METRIC_UV``: gravity- and wall-plane-aligned 1 m architectural box UV projection.
* ``REBUILD_ARCHITECTURAL``: replaces sloppy CAD walls, windows, curtain walls, doors, slabs, or columns with clean
  beveled quad archviz geometry.
* ``INSPECT_REVISION_DIFF`` *(read-only when ``show_overlay=False``)*: 4-tier matcher (``IFC_GUID -> REVIT_ID ->
  NAME_CLASS/NAME -> GEOM_OBB``) comparing Rev 2 against the stored **raw Rev 1 baseline**.
* ``APPLY_REVISION_SYNC``: preserves 100% of remodeled meshes on ``UNCHANGED`` and ``MOVED_ONLY`` elements, archives
  previous remodels into ``_BIM_Sync_Previous`` on ``GEOMETRY_CHANGED``, auto-instances ``ADDED`` elements onto matching
  remodeled families, and quarantines ``DELETED`` elements into ``_BIM_Sync_Quarantine``.
* ``CLEAR_DIFF_OVERLAY``: restores original viewport object colors.

UI Access
=========

Open chat bar :menuselection:`+ --> Model --> CAD & Architecture Studio` (or **F3** > **CAD & Architecture Studio**)
and select the **Remodel** tab.
