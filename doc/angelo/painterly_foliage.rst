.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Painterly Foliage & Stylized Canopies
=====================================

Angelo 4.0 ships a native **Painterly Foliage & Stylized Canopy Studio** inside the **Anime & Stylized** corner card
(:menuselection:`+ --> Create --> Render --> Anime & Stylized`, **Painterly Foliage** tab), **Foliage Studio**
(:menuselection:`3D Viewport Sidebar (N) --> Foliage --> Biomes`), **View > Angelo > Model > Painterly Foliage**,
**F3** operator search, and the typed ``painterly_foliage_ops`` scene-program action.

Everything runs natively on pure Python/NumPy procedural generators and compiled Blender 5.3 Geometry Nodes + Shader
Nodes (zero external ML weights, identical across macOS, Windows, and Linux) so artists and agents can build, restyle,
and export hand-painted anime trees, bushes, hedges, and painted clouds in seconds.

Capabilities
------------

* **One-Click Stylized Tree & Canopy Generation (``CREATE_TREE``):**
  * Generates asymmetric multi-lobe stylized silhouettes across 6 curated presets (``BROADLEAF``, ``SAKURA``,
    ``PINE_TIERS``, ``CYPRESS``, ``BUSH``, ``CLOUD``) with Runions space-colonized S-bend trunks, pipe-model
    ``r^2.5`` tapering, flared roots, double-reflection RMF quad tubes, ``wind_mask``/``pf_ao`` attributes, and
    metaball-unioned canopy proxy volumes.
* **Live Smooth-Normal Canopy Dressing (``DRESS_PROXY`` & ``SET_PARAMS``):**
  * Dresses any sculpted, metaball, or imported canopy proxy mesh with a flat compiled Geometry Nodes modifier
    (``ANGELO_PAINTERLY_FOLIAGE`` at stack index 0) scattering cupped 9-vertex chamfered inscribed-octagon leaf cards
    with Poisson-disk spacing, deterministic density budgeting, ``FANNED`` or camera-tracked ``BILLBOARD`` orientation
    (via allowlisted ``View Camera`` socket), and ``SceneTime`` wind animation.
  * Transfers smooth point-domain proxy surface normals onto every leaf card via ``FieldOnDomain(POINT, Normal)`` +
    ``SampleNearestSurface`` + ``SetMeshNormal(FREE, POINT)`` in ``REALIZED`` mode (default, exact across all
    exporters and nested transforms) or tangent/object-space ``pf_nl`` in ``INSTANCED`` mode for large forests.
  * Pairs a deterministic 2×2 defringed brushstroke alpha atlas (``GOUACHE_CLUSTER``, ``ANIME_CRISP``,
    ``SAKURA_BLOSSOM``, ``PINE_DAB``, ``CLOUD_PUFF``, or confined ``CUSTOM`` PNG) with a dual-output foliage shader
    combining Blender 5.3 EEVEE ``AngeloNPRStylized`` (per-light OKLCh warm-lit / cool-shadow ramp) and Cycles
    ``BsdfToon`` / shadow fill / rim + backface normal un-flipping and automatic Cycles transparent-bounce sizing.
* **Non-Destructive Existing-Tree Restyling (``RESTYLE_MESH``):**
  * Converts any existing foliage or tree mesh (Foliage Studio, Botanical Growth, or imported trees) into painterly
    anime foliage by fitting smooth canopy lobes (k-means++ PCA ellipsoids, convex hull, or user proxy), baking
    smooth canopy normals onto leaf slots, and upgrading leaf materials without modifying the source unless
    ``in_place=True``.
* **Game-Ready LOD Baking & Engine Export (``BAKE_GAME_READY``):**
  * Evaluates and bakes realized leaf cards at rest pose with verified custom split normals (``<= 0.5°`` median error),
    2×2 tiled ``UVMap``, per-card pivot attributes (``UV_PivotXY``, ``UV_PivotZSize``, linear float ``_pf_pivot``,
    ``_pf_card_size``, ``_pf_wind_mask``, ``_pf_wind_phase``, ``_pf_sky_ao``), neutral-white ``Col`` for clean glTF
    ``COLOR_0`` multiplication, ``DUPLICATE`` (with ``-1e-4`` backface offset) or ``TWO_SIDED`` backface handling,
    automatic ``_LOD0``–``_LOD3`` progressive thinning with area-preserving scale compensation and Principled bark
    trunk export, and atomic portable ``.glb`` (``alphaMode="MASK"``) or ``.fbx`` (embedded textures) export under path
    confinement.
* **Diagnostics & Cleanup (``INSPECT`` & ``REMOVE``):**
  * Read-only ``INSPECT`` reports scene-wide or per-canopy card budgets, normal mode, atlas SHA-256, Cycles bounce
    warnings, open-proxy checks, manual GN edits, and post-bake normal integrity; ``REMOVE`` cleanly tears down
    generated canopies, shadow proxies, and orphaned node groups.

Verification
------------

* Host pure-Python & NumPy schema, OKLCh ramp, brush-atlas coverage/defringe, skeleton pipe-model/angle, AnimeCard
  LTR/RTL layout, live GN registry allowlist, and fail-closed PREVIEW security suite:
  ``tests/python/angelo_agent/test_native_v400_painterly_foliage.py``.
* Live headless Blender 5.3.1 end-to-end suite (verifying all 7 operations, smooth normal transfer accuracy,
  ``INSTANCED`` rigid-rotation invariance, EEVEE & Cycles render parity, Cycles transparent bounce check, and
  glTF 2.0 ``alphaMode="MASK"`` + LOD0–LOD3 round-trip):
  ``tests/python/angelo_agent/test_blender_v400_painterly_foliage_e2e.py``.
