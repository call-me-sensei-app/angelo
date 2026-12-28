.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

3D Painterly Brushstroke Studio
===============================

Angelo 4.0 ships a 3D-native **Painterly Brushstroke, Watercolor/Gouache/Oil, Caustic Water & Paper Canvas Studio**
hosted inside the **Anime & Stylized** corner card (:menuselection:`+ --> Create --> Render --> Anime & Stylized`,
**Painterly** tab), linked from **Material Properties > Surface Effects**, and exposed via the typed
``painterly_studio_ops`` scene-program action.

Built entirely on native Blender 5.3 Geometry Nodes, Shader Nodes, a deterministic 16-tile procedural bristle atlas,
and Blender 5.3 ``Scene.compositor_effects`` (zero external ML weights, zero C++/CUDA build dependencies), it runs
identically across macOS, Windows, and Linux with matching **EEVEE 5.3** and **Cycles** renders.

Capabilities
------------

* **Rest-Bound Stroke Shell (``APPLY_LOOK``, ``PAINT_PASSES``, ``SET_FLOW``, ``REBIND``):**
  * Turns any clay, sculpted, rigged, non-manifold, or UV-less mesh into a rest-space anchored 3D brushstroke shell
    (``<Target>.Painterly``) without mutating the source mesh's topology or materials.
  * Generates up to 8 distinct passes using deterministic cross-platform SplitMix64 counter hashing and sign-free
    2-RoSy (``e^{2i\theta}``) tangent flow smoothing (guide curves > principal curvature > global grain > downhill):
    **Underpaint** (pass ``-1``, joined inside the shell so gaps reveal cohesive underpainting), **Base** (wide
    faceted coverage strokes with clustered convex-ridge silhouette overhangs), **Fill** (secondary gap strokes),
    **Lichen** (3D noise patches), **Moss** (damp upward-ledge strokes), **Dabs** (lighting-independent cavity darks
    and convex lights), **Flecks** (pale directional grain speckles), and **Foliage** (standing root-bound grass cards).
  * **Self-Validating Deformation Skinning (``AngeloPainterlySkin``):** Fast barycentric ``SampleIndex`` triangle-frame
    reconstruction with automatic per-stroke ``rest_position`` nearest-surface fallback when topology changes (such as
    Subsurf viewport vs. render level mismatches), ensuring zero stroke swimming on animated rigs.
* **Shared 16-Tile Procedural Bristle Atlas & Dual Lighting Parity:**
  * Five curated medium presets: ``GOUACHE``, ``WATERCOLOR``, ``OIL_IMPASTO``, ``DRY_BRUSH``, and ``INK_WASH``.
  * Strictly binary alpha (``surface_render_method = 'DITHERED'``, pressure drives bristle density and wet color bleed)
    eliminates EEVEE alpha-sorting pops and Cycles dither noise; automatic Cycles ``transparent_max_bounces`` headroom
    prevents black overlap specks; camera-only ray visibility prevents self-shadowing blobs.
  * Default ``PAINTED`` mode computes faceted sun lighting + GN ``Raycast`` shadows with stroke-level coherence for
    exact EEVEE 5.3 <-> Cycles parity; optional ``SCENE_LIT`` mode provides calibrated multi-light BSDF shading.
* **Opaque Painterly Water (``PAINT_WATER``):**
  * ``AngeloPainterlyWaterPrep`` computes camera-independent ``water_depth`` via GN ``Raycast`` against terrain,
    driving Beer-Lambert blue-green depth washes, two-phase crossfaded warped 4D Voronoi ``DISTANCE_TO_EDGE`` caustics,
    current-aligned sky reflections, and broken pale shore foam.
* **Terminal Paper & Dry-Brush Silhouette Compositor (``SET_PAPER``):**
  * Installed safely via ``studios/_shared/compositor_stack.py`` without hijacking ``compositor_effects.active`` or
    clobbering ``lookdev_turntable`` / user compositor trees.
  * Resolution-independent 2-octave paper tooth, thickness-aware inward dry-brush silhouette fray, pigment granulation,
    highlight paper-show, watercolor rim darkening, and automatic noon-to-sunset paper tinting.
* **Time-of-Day Relighting & Game-Ready Export (``RELIGHT``, ``BAKE_EXPORT``, ``REMOVE``):**
  * ``scene["angelo_painterly_tod"]`` drives Sun elevation/azimuth, ``Light.temperature``, ``AngeloPainterlyEnv``, and
    the paper compositor via pure C Simple Expression drivers (no Auto-Run Python required) while preserving identical
    stroke geometry hashes.
  * ``BAKE_EXPORT`` writes instant ``REALIZED_CARDS`` glTF 2.0 ``.glb`` files (``TEXCOORD_0`` atlas tile UV,
    ``TEXCOORD_1`` pressure/seed, ``COLOR_0`` pigment+pressure, custom faceted ``NORMAL``, ``alphaMode: MASK``) or
    ``UV_TEXTURE`` albedo PNG bakes. ``REMOVE`` cleanly restores visibility, view transform, film transparency, bounces,
    and world settings.

Verification
------------

* Host unit suite (pure stdlib ``NO_NUMPY_OK`` SplitMix64 parity, OKLab, Toon math, RoSy smoothing, lift bounds, schema,
  and compositor stack ownership): ``tests/python/angelo_agent/test_native_v400_painterly.py``.
* Live headless Blender 5.3.1 E2E & visual render parity suite (EEVEE <-> Cycles parity, noon -> sunset relighting,
  rig deformation binding, Cycles transparent bounce check, compositor interleaving with ``lookdev_turntable``, GLB
  export round-trip, and full lifecycle restore): ``tests/python/angelo_agent/test_blender_v400_painterly_e2e.py``.
