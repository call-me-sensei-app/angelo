.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

##############
Jewelry Studio
##############

Jewelry Studio provides an end-to-end millimeter-scale CAD, stone-setting, optical rendering, and lost-wax casting
workflow inside Angelo 3.0.

Coordinate & Scene Conventions
==============================

* **Ring Shanks** (``jewelry_ring_build``): upright in the **XZ plane** with the finger bore along **Y**, crown at
  **+Z**, and palm at **-Z** centered at the world origin. Each build reports ``inner_diameter_mm``, ``equivalents``
  (US, EU/ISO, UK BS 6820:1987 including half sizes, JP/JIS), ``crown_outer_z_mm``, and ``palm_outer_z_mm``.
* **Calibrated Gemstones** (``jewelry_gem_build``): table facing **+Z** with the girdle centered at **Z = 0** (and flat
  cabochon base at **Z = 0**). Passing ``host_ring`` (including a same-program ``$alias``) automatically seats the
  stone flush atop the ring crown along **+Z** with configurable ``seat_clearance_mm``.
* **Scale Length Invariance**: all millimeter dimensions convert via ``0.001 / scene.unit_settings.scale_length``,
  preserving exact physical millimeters regardless of whether ``scale_length`` is ``1.0`` or ``0.001``.
* **Cycles Spectral Dispersion**: gemstone shaders configure Blender 5.3's native Principled BSDF
  ``Transmission Dispersion Scale`` (``[0, 1]``) and ``Transmission Dispersion Abbe Number`` (``[9, 91]``), plus
  Beer-Lambert ``Volume Absorption`` for colored stones. Set ``render.engine = "CYCLES"`` (configured automatically by
  the Jewelry Studio card's **Macro Studio** button) to render physical diamond/moissanite spectral fire.

Capabilities
============

* **Millimeter Workspace Setup** (``angelo.jewelry_mm_scene`` / ``jewelry_setting_build`` ``SETUP_MILLIMETER_SCENE``):
  switches scene units to millimeters, sets a 1 mm viewport grid, and lowers 3D View ``clip_start`` to 0.5 mm while
  preserving existing ``scale_length`` and supporting full Undo rollback.
* **Parametric Ring Size, Profiles & Resizing** (``jewelry_ring_build``): converts US, EU/ISO, UK/AU (BS 6820:1987),
  JP/CN (JIS), or direct millimeter diameters (including fractional strings such as ``"7 1/2"`` or ``"N 1/2"``) to
  watertight castable quad shanks across six profiles (Comfort Fit, D-Shape, Flat, Knife-Edge, Euro-Shank, Cathedral)
  with independent crown/palm width and thickness taper. ``operation: "RESIZE"`` resizes an existing shank in place
  while preserving crown seat Z alignment (``lock_crown_seats``).
* **Calibrated Gemstone Cut Library & Boolean Seat Cutters** (``jewelry_gem_build``): builds 10 watertight cuts
  (57-facet / 73-face coplanar Tolkowsky Round Brilliant, modified-brilliant Princess, Oval, linear-keel Emerald &
  Baguette, Cushion, C¹ Pear, C¹ Marquise, Asscher, flat-base Cabochon) sized by millimeters or GIA carat weight across
  10 gem species with matched wire-displayed boolean seat & azuring cutters (``alias`` & ``cutter_alias`` chaining).
* **Prongs, Bezels, Pave, Seat Cuts & Ring Engraving** (``jewelry_setting_build``): builds exact-unioned watertight
  4/6/8-prong heads with cut-aware corner/V-tip prong anchors and gallery rails (optional ``cut_gem_seats``), open
  miter-safe tapered bezels matched to every cut contour, gap-spaced pave/halo/shoulder/eternity distributions
  (``HALO_AROUND_GEM``, ``RING_SHOULDERS``, ``ETERNITY_BAND``, ``CURVE``) with paired castable shared prongs,
  surface-conformed inside/outside ring engraving with boolean cut (``apply_boolean=True`` default), and ``SEAT_CUT``
  boolean cutter installation.
* **Casting Preflight, Wall-Thickness Heatmap, Thicken, Alloy Weights & Spec Reports** (``jewelry_preflight``): audits
  watertightness, signed-volume hollow cavities, self-intersections, overhangs, and inward-raycast minimum wall
  thickness on the evaluated depsgraph mesh (writing live ``angelo_wall_thickness_mm``, ``angelo_thin_wall_risk``, and
  active ``Angelo_WallThickness_Heatmap`` attributes plus clustered ``thin_spots``), thickens thin walls via
  ``THICKEN_THIN_WALLS``, computes casting weight across 17 precious alloys and wax/resin media (including per-alloy
  multi-tone BOM breakdowns), exports exact ``1 / (1 - s)`` shrinkage-compensated millimeter STL/3MF files (with
  optional ``boolean_union_metals``), and writes symlink-safe atomic JSON/CSV/Markdown Jewelry Spec / BOM reports.
* **OpenPBR Spectral Dispersion, Precious Metal Presets & Jewelry Macro Studio**: calibrated OpenPBR metallic F0 and
  dispersion presets (18K Yellow/Rose/White Gold, Platinum 950/Co & 950/Ru, Sterling Silver 925, Diamond, Ruby,
  Sapphire, Emerald, Pearl) plus ``JEWELRY_MACRO`` studio framing (105 mm macro lens, specular softboxes, 24 Cycles
  transmission bounces).
* **Native OpenNURBS ``.3dm`` Import**: decodes genuine Rhino ``.3dm`` (v2–v8, including zlib ``<QIB``/``<IIB``
  compressed chunks, CRC32 verification, ``ON_UnitSystem`` scaling, ``ON_Extrusion``, welded B-rep seams, and separate
  parented ``_Curves`` objects for mixed mesh+curve files, plus optional ``rhino3dm`` fast path) alongside STEP, IGES,
  and DXF via ``cad_import_ops`` or ``File > Import > Rhino / CAD``.
