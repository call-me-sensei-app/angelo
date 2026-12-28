.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Procedural Crowd Studio
=======================

Angelo v4.0.0 adds a native, cross-platform **Procedural Crowd Studio** (``crowd_studio_ops``) running directly on
Blender 5.3's compiled C++ Geometry Nodes engine and Angelo's Metal, CUDA, HIP, Intel oneAPI, and C++17 RVO2 crowd
kernel—with zero Python per-frame handlers and zero base-installer asset bloat.

Capabilities
------------

1. **10 Formations & Behavior Modes**
   - ``AUDIENCE`` — jittered seating/standing blocks with live ``focus`` Look-At blending.
   - ``CIRCLE`` — equal-area radial rings and arcs (``radius``, ``thickness``, ``arc_deg``).
   - ``FOLLOW_CURVE`` — multi-lane pedestrian flows along any curve (``WRAP``, ``UTURN``, ``STOP``).
   - ``SIDEWALK`` — 1-click extraction from ``roads_facades_ops`` networks (``Angelo_Road_Network``), automatically
     trimming at intersection hubs and building opposing dual lanes with rounded U-turn loops.
   - ``MARCH`` — tight rows × columns phalanx with shared speed (live linear motion or grounded trajectory over
     sloped terrain).
   - ``STADIUM`` — stepped bleacher tiers with deterministic ``fill`` thinning and optional curved arc radius.
   - ``SURFACE`` & ``WEIGHT_PAINT`` — fixed-order deterministic Poisson-disk dart throwing over triangulated meshes
     respecting ``max_slope_deg`` and vertex-group masks (increasing ``count`` only appends new agents).
   - ``GROUPS`` — social clusters of 2–8 agents oriented around cluster centroids with natural yaw jitter.
   - ``RVO2_SIM`` — evaluated walkable-slope NavMesh (strictly refusing cliffs), height-band obstacle rasterization
     into native ``obstacles_xyr``, shared per-goal Dijkstra flow fields, GPU/CPU RVO2 collision avoidance at scene
     FPS, NumPy spatial-grid separation, bridge-safe local step-height Z snapping, and unwrapped smoothed headings.

2. **Built-In Articulated 2-Bone IK Actors & Custom Rig Support**
   - Ships zero external asset files: generates 6 stylized low-poly human variants across body builds and headwear
     with 16-joint pure-NumPy LBS skinning, analytic 2-bone IK foot-locked ``WALK`` and ``RUN`` cycles (sub-millimetre
     stance foot slide), ``CHEER``, ``IDLE``, and ``SEATED`` clips, and 3 geometric LOD tiers.
   - Supports any custom rigged character collection or static mesh (auto-baking in an isolated temporary scene,
     Blender 5.3 Action Slot assignment, silent T-pose refusal, root-travel stride measurement, 20% loop crossfade,
     and Decimate-before-Armature LOD generation).

3. **Zero-Python Live Geometry Nodes & Anti-Clone Art Direction**
   - Single verified Geometry Nodes tree (``ANGELO_CROWD_SYSTEM``, source ``crowd_studio``) with continuous fractional
     root motion and rounded pose selection for clean Cycles/EEVEE motion blur.
   - Per-instance linear RGBA ``angelo_crowd_skin``, ``angelo_crowd_top``, and ``angelo_crowd_bottom`` attributes read
     via ``INSTANCER`` shader nodes across 6 curated palettes and up to 8 team uniform colors.
   - Camera frustum & distance culling (viewport ON, render OFF by default so off-screen extras keep shadows),
     3-tier distance LOD switching, and stable-ID viewport thinning.
   - Keyed per-agent override table (``OVERRIDE_INSTANCE`` by ``agent_id`` or evaluated ``at_location``) that survives
     count/layout edits and `.blend` reload, preserving dormant overrides when agents are temporarily thinned.

4. **Realize & Engine-Ready VAT/glTF Export**
   - ``REALIZE`` converts up to 500 agents at the current frame into editable meshes, copying Instancer color
     attributes onto object custom properties and hiding realized agents via overrides in one Undo step.
   - ``EXPORT_CROWD`` writes ``crowd.json``, ``agents.csv``, little-endian ``float32`` ``tracks.bin`` in glTF Y-up
     space, per-actor ``.glb`` meshes with UV2 vertex-row coordinates, EXR Vertex Animation Textures, and MIT shaders
     for Unreal, Unity, Godot, and Three.js using atomic directory swap and manifest overwrite protection.

Artist Entry Points & Verification
----------------------------------

- Chat bar :menuselection:`+ --> Model --> Scene Groups, Primitives & Splines` (**Procedural Crowds** disclosure)
- :menuselection:`View --> Angelo --> Model --> Procedural Crowds` or **F3** (**Create Procedural Crowd**,
  **Populate Road Sidewalks**, **Simulate RVO2 Crowd**, **Realize Crowd Instances**, **Export Crowd Package**)
- Quick jump from **Multi-Physics, Fracture & World** (**Crowd RVO2 Studio**)
- Host unit tests: ``tests/python/angelo_agent/test_native_v400_crowd_studio.py``
- Live Blender 5.3.1 E2E suite: ``tests/python/angelo_agent/test_blender_v400_crowd_studio_e2e.py``
