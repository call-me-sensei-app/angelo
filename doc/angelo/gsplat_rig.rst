.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Animated Mesh-to-3DGS & Triangle-Bound Splats
=============================================

Angelo 4.0 ships a native **Animated Mesh-to-3DGS & Triangle-Bound Gaussian Splat Studio** inside the **Game Dev
Studio** corner card (:menuselection:`+ --> Inspect --> Game Dev Studio`, **3DGS Splats** tab), the **View > Angelo >
Model > Gaussian Splats (3DGS / 4DGS)** submenu (and **F3** operator search), and the typed ``gsplat_rig_ops``
scene-program action (with exact ``POINTCLOUD`` and packed/on-disk UV-texture revision tracking).

Everything runs natively on Blender 5.3's cross-platform ``PointCloudType::GSplat`` GPU renderer (EEVEE, Workbench, and
Cycles with multi-step ``motion_gsplat`` motion blur) and a compiled C++ Geometry Nodes modifier
(``ANGELO_GSPLAT_RIG``) with zero Python per-frame handlers and identical behavior across macOS (Metal), Windows
(D3D12/Vulkan/CUDA), and Linux (Vulkan/CUDA/HIP/CPU).

Capabilities
------------

* **UV-Textured Adaptive Mesh-to-Animated-3DGS (``MESH_TO_ANIMATED_SPLATS``):**
  * Samples any static or deforming mesh (Armatures, Shape Keys, Cloth, GNM Head expressions, modifiers) into surface-aligned
    planar 3D Gaussian Splats, with optional ``hide_source=True``.
  * Reads per-material Principled BSDF / Emission / Diffuse UV image textures (including 1/2/3/4-channel images,
    ``ShaderNodeMapping`` & ``ShaderNodeUVMap`` transforms, ``REPEAT``/``EXTEND``/``CLIP`` wrapping, Mix/Multiply tints,
    vertex ``POINT``/``CORNER`` colors, and exact linear-to-sRGB color-space conversion for Cycles ``radiance:base``).
  * Clusters splat density adaptively (``ADAPTIVE``, ``UNIFORM``, ``CURVATURE_ONLY``, ``TEXTURE_ONLY``) using chunked Sobel
    RGB texture gradients (eyebrows, eyes, freckles, seams), physical dihedral edge curvature, and open/crease silhouette
    boundaries, with exact density-aware surfel radius scaling.
  * Enforces razor-sharp silhouettes via true boundary/ridge edge-clearance clamping (``silhouette_sharpness``) and thin
    planar surfel scaling (``flatness``), plus world-space normal-transformed PGSR Principled BSDF relighting.
* **Compiled C++ Geometry Nodes Triangle Binding (``ANGELO_GSPLAT_RIG``):**
  * Binds every splat via stored triangle vertex indices ``(gs_v0, gs_v1, gs_v2)``, barycentric coordinates ``gs_bary``,
    bound mask ``gs_bound_mask``, rest-frame local offset ``gs_local_offset``, rest local quaternion ``gs_local_rot``,
    rest scale ``gs_rest_scale``, rest triangle edge/altitude metrics ``gs_rest_metric``, and local shading normal
    ``gs_local_normal``.
  * Evaluates deformed positions, quaternions, PGSR normals, collapsed-triangle opacity fade, and **local-axis-projected
    elbow-bend-safe stretch-clamped scales** (``ANISOTROPIC`` / ``ISOTROPIC`` / ``RIGID`` clamped to
    ``[min_stretch, max_stretch]``) natively on all CPU threads.
  * Guards against deleted source meshes and F12 Subdivision viewport/render vertex-count mismatches via a ``Bound Verts``
    domain-size switch that safely holds the rest cloud intact rather than scrambling splats.
* **Bind Captured 3DGS Scans to Rigged Meshes (``BIND_CAPTURED_SPLATS``):**
  * Attaches imported ``.ply`` / ``.spz`` 3D Gaussian Splat captures onto any proxy or rigged character mesh using compiled
    C++ BVH nearest-triangle search and scale-normalized Voronoi point-to-triangle projection (accurate down to sub-mm).
  * Supports ``max_bind_distance`` with either ``prune_unbound=True`` or ``prune_unbound=False`` (freezing distant splats
    via ``gs_bound_mask``).
  * Performs **exact real-time Wigner-D L1 Spherical Harmonics rotation** (``radiance:sh_0..2``) gated at the geometry
    level so SH0 clouds never gain zero SH attributes.
* **Density Heatmap, Detail-Preserving Optimization & 4DGS Sequence Export:**
  * ``DENSITY_HEATMAP`` toggles a reversible blue-cyan-yellow-red cluster heatmap shader (``gs_density_heat``) with
    refcounted material restoration.
  * ``OPTIMIZE_SPLATS`` cuts heavy splat counts (``keep_ratio`` or ``target_splats``, defaulting to 50%) while protecting
    high-detail/silhouette splats, dilating each survivor's two largest surfel axes and preserving live triangle rigs.
  * ``BAKE_4DGS_SEQUENCE`` evaluates the live animated cloud across ``[frame_start, frame_end]`` (with pre-flight path &
    overwrite checks and total splat-frame caps) and writes spec-compliant Niantic **SPZ v2** (``.spz``, RUB coordinates,
    ``COLOR_SCALE=0.15``, exact ``R_x(-pi/2)`` SH bands 1–3 matching Blender 5.3's native C++ SPZ importer) or standard
    binary 3DGS **PLY** sequences alongside ``4dgs_manifest.json``.
  * ``UPDATE_RIG_PARAMS`` (partial updates preserving omitted fields), ``UNBIND_RIG`` (``angelo.gsplat_unbind_rig``),
    ``REMOVE``, and scene-wide/object ``INSPECT`` complete the lifecycle.

Verification
------------

* Host pure-NumPy math, Sobel clustering, silhouette clamping, Voronoi triangle binding, Wigner-D L1 SH rotation,
  optimization, schema, discovery, UI shell, and fail-closed PREVIEW security suite:
  ``tests/python/angelo_agent/test_native_v400_gsplat_rig.py``.
* Live headless Blender 5.3.1 end-to-end suite (verifying ``< 1e-4`` Geometry Nodes vs NumPy parity across position,
  quaternion, anisotropic stretch-clamped scale, PGSR normal, Wigner-D L1 SH, density heatmap, optimization, 4DGS
  SPZ/PLY round-trip, unbind, and rollback):
  ``tests/python/angelo_agent/test_blender_v400_gsplat_rig_e2e.py``.
