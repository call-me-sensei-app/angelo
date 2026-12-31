<!-- SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd. -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Angelo release notes

What changed in each Angelo release, written for the people who use it. This file is the single
source: the app's What's New, the update notice and the website's release page all come from it.
The format is checked by `scripts/angelo/changelog.py` and described in
[the updates and reports contract](doc/angelo/updates_and_reports.rst). Add the new release at the
top; run `python3 scripts/angelo/changelog.py export` after editing.

## 4.1.0 — 2026-12-31
Based on Blender 5.3.1.

Angelo 4.1.0 brings exact IPC cloth, Jolt rigid bodies, coupled airflow, GPU APIC liquids, volumetric AnyHair and hair cards v2, parametric characters, VRM 1.0, infinite-zoom PBR shaders, visual diagnostics and post-crash session continuity to macOS, Windows and Linux.

### Highlights
- Simulate zero-self-intersection exact IPC cloth, two-way coupled airflow, Jolt rigid bodies, Body Jiggle and 5M-particle GPU APIC liquids.
- Groom volumetric hair and sculpted beards up to 64k strands, build Anime 3D Blades or MetaHuman cards, and export XGen and UE5 Alembic.
- Build coupled parametric characters, multi-tier pleated skirts, Toumeikan anime shading, 3D Pose Gallery shots and native VRM 1.0 avatars.
- Shade at infinite zoom with native Solid, Earth, Snow, Cloth and Micro-Scratches PBR nodes, 12-layer winter snow and greybox level tools.
- Reopen files after a crash without losing chat progress, carry context with Continue in new chat, and inspect models with visual diff tools.

### New
- Add native exact IPC cloth, volumetric soft bodies, inflatables, drop-in Cloth and Soft Body modifier baking and multi-pass adaptive cloth fold refinement across Metal, CUDA, HIP and CPU.
- Add native multi-threaded Jolt rigid-body physics with Rigid Body World point-cache and keyframe baking, all 8 constraint types, concave auto-decomposition and bonded structural fracture.
- Add two-way coupled Eulerian airflow, wind nozzles, Flow View streamlines and a 16-node Simulation Pipeline Graph alongside Garment Studio seam matching in Tailor mode, multi-ply allowances, layered dressing, topstitching and Finished View.
- Introduce Body Jiggle Physics Studio with Mesh, Bone and two-way Coupled IPC soft-tissue contact, Dynamic pose-driven Flex Folds with sheer-stretch shading, true folded pleats, render-time 3D Yarn Weave and Sewing-Driven Gather Folds.
- Add volumetric Mesh-to-Hair and sculpted beard grooming up to 64k strands, VRoid Anime 3D Blades and MetaHuman alpha-atlas hair cards, realistic curves-to-blades conversion, prefab quad scalp and XGen export.
- Add Composable Virtual Hairdressing Salon with semantic Zone Dye, Coupled 6-Group Hair Guide Cage, Shapeable Hair Drawing Panels with marker painting, closed-loop concept-art hair matching and banded Cosserat rod hair dynamics.
- Add coupled parametric character recipes with millimeter cross-section fitting, multi-tier pleated skirts, anchored costume trims, radial spring-bone chains, art-traced 2D face curves, multi-photo portrait PBR skin baking and native VRM 1.0, 0.x and VRMA support.
- Add translucent anime film shading (Toumeikan) with native Through-Bangs eye transparency, Bone-Radial smooth normals and dynamic wide-angle Camera Flatten with MIT shaders for Unity, Unreal Engine, Godot and Three.js.
- Add Robust Skin Weight Transfer via native harmonic inpainting across double-wall garments and rigid trims, plus 3D Pose Gallery (84 single and duo poses), Photo-to-Pose, Control Ref Packs and runtime collision and joint-limit guards.
- Add procedural humanoid motion with scene-aware stair climbing and ballistic jumps, Live Soft-IK and Pose-Mode Pivot Banks, adaptive zero-phase facial capture smoothing and Weighted Cinematic Camera Studio with 18 physical rigs and continuity audits.
- Add sparse-tiled GPU APIC liquids up to 5 million particles with surface bubbles and BFECC steam, 12-layer winter snow with GPU snow tracks and 22-degree ice halos, infinite-resolution Solid, Earth, Snow, Cloth and Micro-Scratches PBR shader nodes, and Game Level Design greybox blockout.
- Add native Visual Diagnostics with 1-image multi-angle turnaround contact sheets, pure black-and-white silhouettes, read-only part isolation, before-and-after diff heatmaps and automatic defect hotspot zoom.
- Add post-crash document continuity and Continue in new chat to reopen saved, unsaved or auto-saved files without losing your chat, and carry a redacted summary of requests, Project Brief, goals and interrupted steps into a fresh chat on any file.
- Add default left-to-right non-overlapping Node Editor Auto-Layout across Shader, Geometry Nodes, Compositor and Texture trees, plus 6 offline interactive guided viewport lessons with ghost stroke playback and control spotlighting.

### Improved
- Extend Engine Link material translation to stylized NPR cel shaders and infinite-resolution procedural PBR nodes, and upgrade Image to PBR with close-up Detail Grain overlays and slope-variance roughness mipmaps.
- Upgrade MCP tool routing across headless, compact, deferred and unified server modes with shared offscreen GPU probe caching, and backport Cycles 5.3 node-graph conversion, shading kernel and GPU sorting optimizations.

### Fixed
- Keep chats attached across crashes, file revert, Recover Auto Save, Recover Last Session and multi-chat saves even for files not yet saved in Angelo, and clear temp paths on recovered untitled auto-saves so saving never overwrites temp folders.
- Polish Light and Dark theme contrast across overlays and studio cards, keep the chat composer caret blinking reliably across focus changes, align studio card rhythm in LTR and RTL layouts, and refine modal viewport pass-through.

## 4.0.3 — 2026-12-30
Based on Blender 5.3.1.

Angelo 4.0.3 fixes Windows Installer Error 1304 failures during in-app updates and manual installs, preserves custom per-user Windows install folders across upgrades, and hardens cross-platform updater state locking, receipt tracking and Linux user-file recovery.

### Highlights
- Fix Windows Error 1304 install and update failures caused by locked bytecode archives and background processes.
- Preserve custom per-user Windows install folders across MSI upgrades and cleanly stop background workers first.
- Harden updater state locking, receipt tracking, rollback protection and Linux user-file recovery across all platforms.

### Fixed
- Release the bundled Python bytecode archive handle immediately after loading modules into memory and verify archive identity on fallback reads so Windows processes no longer block upgrades with Error 1304.
- Add a native Windows Installer pre-check for file locks and folder write access before copying files, display live MSI install progress and remember custom per-user install folders across upgrades.
- Stop background Angelo CLI workers and cancel pending Windows named-pipe calls cleanly before update handoff, and fall back to opening the MSI interactively if another process still holds files open.
- Serialize cross-process updater state access, preserve pending install receipts across cleanup and startup, refuse corrupted or stale state writes, and protect user files inside Linux install folders during updates.

## 4.0.2 — 2026-12-29
Based on Blender 5.3.1.

Angelo 4.0.2 restores native C++ speed on complex multi-object scenes, GLB exports and persistent headless workers across macOS, Windows and Linux, and fixes Light and Dark theme contrast across setup, menus, cards, chat and overlays.

### Highlights
- Restore native C++ speed on complex scenes, GLB exports and shader fingerprinting across macOS, Windows and Linux.
- Keep headless server workers and scripts fast by removing redundant resets, disk suspend cycles and folder scans.
- Fix Light and Dark theme contrast across setup, dropdown menus, segmented controls, cards, chat, overlays and web previews.

### Improved
- Restore native C++ primitive extraction for standard GLB exports with the Angelo add-on active and expand native C++ shader fingerprinting to cover ColorRamp, texture mapping and 35 standard PBR and procedural shader nodes.
- Accelerate agent program stage checks, script analysis and scene handlers across complex scenes, and keep headless server worker jobs resident in memory without unnecessary disk suspend or duplicate reset cycles.
- Update Angelo's UI kit, controls, popovers, scrollbars, chat replies, usage meter, Generation Flow cards and web preview stylesheets to resolve theme colors dynamically at draw time with WCAG-checked contrast in both Light and Dark themes.

### Fixed
- Fix unreadable dark-on-dark text in Angelo Light on brand-banner headers, segmented controls, open dropdown menus, header close buttons, Media Studio video badges and overlay pills.
- Keep Asset Shelf empty states, Connect links and session end screens legible in both Light and Dark themes, and update the first-launch Light mode note to reflect Light chat and card support.

## 4.0.1 — 2026-12-28
Based on Blender 5.3.1.

Angelo 4.0.1 eliminates warm headless file-saving and scene-reset overhead across macOS, Windows and Linux, cutting persistent background workflow runtimes below stock Blender 5.3.1 while keeping full hardware-synced durability for interactive saves.

### Highlights
- Speed up warm headless .blend saves across macOS, Windows and Linux by removing redundant per-save background drive flushes and hook scans.
- Accelerate alternating scene resets and saves in persistent workers and CLI sessions with multi-slot symlink-aware write-root caching.
- Keep full hardware-synced save durability for interactive GUI saves, auto-saves, preferences and opt-in durable background pipelines.

### Improved
- Skip per-save hardware write-cache flushes by default in background headless saves across macOS, Windows and Linux while keeping atomic temporary-file writes and renames, with an environment-variable opt-in when headless pipelines require per-save hardware sync.
- Deduplicate load and save write-root handlers, share call-local policy resolution and cache unchanged shared roots across alternating scene resets and saves while keeping full live verification before confined agent scripts run.
- Cache startup project folder lookups by file modification metadata, skip redundant project-folder rewrites on file load and skip chat font reloads in background headless sessions.

### Fixed
- Reset warm worker document anchors cleanly when a pooled worker switches parts or returns to idle so relative paths and confined document roots stay synchronized.
- Preserve agent-modal deferred root refresh and symlink target change detection across document folders, asset libraries and temporary directories.

## 4.0.0 — 2026-12-28
Based on Blender 5.3.1.

Angelo 4.0 adds unified simulation caching, GPU whitewater, 100K MoGraph, 4K PBR layer painting, GNM human heads, Maya and Houdini parity, interior and 3D print suites, Metal/CUDA AI scene-acceleration silicon, and faster C++ Edit Mode and Subsurf.

### Highlights
- Paint 4K PBR layers with dirty-tile GPU compositing, 20 Smart Materials, height blending, procedural stencils and triplanar projection.
- Generate parametric all-quad human heads with UDIM layouts, OpenXR 68 to ARKit 52 bridging, neck stitching and photo fitting.
- Cache and scrub OpenVDB sequences and Metal, CUDA, HIP, Intel oneAPI and CPU whitewater while instancing up to 100,000 MoGraph clones.
- Turn DXF floor plans into BIM shells, one-click 2-point interior shots, herringbones, FF&E schedules and multi-filament 3MF prints.
- Enter Edit Mode up to 2.5x faster on million-quad meshes, evaluate CPU Subsurf faster and bake 100K splat colors 12.5x faster.

### New
- Add a unified Simulation Cache Manager with SHA-256 staleness tracking, background bake queuing, animated OpenVDB sequences and cross-platform GPU whitewater foam, spray and bubbles.
- Expand MoGraph and Fields to 100,000 GPU-instanced clones with Object fields, Surface, Spline Bead and Partition distributions, and Push Apart, Shader and Formula effectors.
- Upgrade 3D PBR Layer Painter to 4K dirty-tile GPU and CPU compositing with RNM normal blending, height-blended layers, 20 Smart Materials, 8 procedural triplanar patterns and 8 alpha stencils.
- Add a parametric realistic human head studio with a 1,008-quad UDIM head, eyes, teeth, gums and tongue submeshes, bidirectional OpenXR 68 and ARKit 52 mapping, neck-seam stitching, landmark-guided head fitting and F-Curve expression baking.
- Add multi-view hair lock tracing across two or more reference drawings into one clean root-to-tip ribbon, plus synchronized side-by-side turnaround comparison views and per-angle export sheets in Stylized Hair.
- Add DCC parity tools including Persistent Preserve UVs, Edit Mode soft-selection heatmaps, Apply Modifiers Keeping Shape Keys, and CAD Zebra, Curvature and Draft-Angle inspection shaders.
- Add Visual Pose and Clip Library with 0 to 100 percent slerp blending, left-right mirroring, cross-rig bone matching across Mixamo, Rigify, VRM, Unreal and Unity, biomechanical Center-of-Mass HUD and one-click Secondary Overlap.
- Add Soft-Body, Rigid-Body and Fluid Vertex Animation Textures with MIT shaders for Unreal, Unity, Godot and Three.js, evaluated-geometry VFX Flipbooks, live link v2 descriptors and four-stage Guided AI Mesh Cleanup.
- Add Architecture and Interior Design Suite with floor-plan-to-BIM shells, 2-point interior shots with reversible GI wall cutaways, Kelvin lighting, Herringbone and Chevron floors, millwork, FF&E schedules and WebGL2 360-degree A/B/C Design Takes.
- Add offline Director Take Review and A/B Comparison Sheets to Takes and Overrides batch renders, generating a self-contained HTML contact sheet (Split Wipe, Side-by-Side, Toggle A/B and sequence scrubbing) plus a JSON receipt with SHA-256 digests, contrast checks and pairwise pixel-diff metrics.
- Add Maker 3D Print Prep with reversible overhang angle heatmaps, automatic hollowing with drain holes, dowel and dovetail keyed splitting, and Bambu AMS and Prusa MMU multi-filament 3MF export.
- Add lossless IFC4X3 round-trip retention preserving GlobalId, ISO STEP Unicode labels and host-wall opening void and fill relationships.
- Add native perspective camera matching (1, 2 and 3-point vanishing-line solver with metric calibration and shadow-cue relighting) and Physical Camera controls (EV100, Kelvin WB, tilt-shift and procedural rigs) in Light Mixer and Camera.
- Add a cross-platform non-blocking background render queue in Takes and Overrides with smooth-viewport CPU throttling, cooperative pause and resume, crash-safe worker isolation and Director HTML review sheets.
- Add an AI and Scan Mesh to Game-Ready Pipeline chaining surface spherical-harmonics albedo delighting, sharp auto-seam, quad retopology, UV packing, safe auto-extruded cage baking and Unreal, Unity and Godot channel packing.
- Add a VRChat, VTuber and Game Avatar Optimizer with hemisphere ray-cast body-under-clothing masking, shape-key-preserving baked export copies, non-rotating PBR and MToon texture atlas merging and VRChat rank auditing.
- Add an Audio-Reactive FFT Spectrum Engine with cross-platform WAV, MP3, OGG and FLAC decoding, dual-window 4 to 32-band STFT, onset and BPM detection, attack and release envelopes and Blender 5.3 ChannelBag F-Curve baking.
- Add a 3D Printing Functional Maker Kit generating tolerance-compensated watertight ISO M2 to M20 bolts and nuts, heat-set brass insert pockets, strain-checked cantilever snap-fits and living hinges and 42 by 7 millimeter Gridfinity parts.
- Add parametric packaging dieline-to-3D folding (FEFCO 0201 Box, FEFCO 0427 Mailer, Tuck-End Carton crease rigs, Stand-Up Pouch inflate and Bottle Lathe label wrap) and animated parent-space ProductViz Exploded Assembly Views.
- Add editable 3D viewport motion-path tools for spatial arc smoothing, constant arc-length spacing, retiming and time-normalized 3D Bezier handle editing on Blender 5.3 ChannelBags.
- Add CAD Basepoint Snapping, a non-destructive Live Boolean Cutter Manager with Manifold or Exact solvers, auto-bevel and weighted normals, Modifier Stack jump and isolate controls and auto-restoring Shader Node Preview.
- Add a visual material manager in Materials and Paint with structural node-graph duplicate consolidation, Geometry Nodes safe slot purging, material user selection and lossless viewport Clay, Wireframe and Texel Density overrides.
- Add Cross-Platform MoCap Studio across macOS, Windows and Linux with a multi-person live performance stage for any rig, built-in pure-Python LZ4 Rokoko, Xsens MVN, OptiTrack NatNet, Sony Mocopi, SlimeVR OSC trackers and browser companion capture, plus deterministic raw packet recording and replay.
- Add Real-Time Cornea and Eye Studio in Character Studio with single-mesh Snell refraction, concave iris caustics, tapetum eyeshine in EEVEE and Cycles, round and slit pupils, eyeball pairs, GNM upgrades, fallback baking and MIT shaders for VRChat, Unity, Godot, Unreal and Three.js.
- Add MoCap Doctor cleanup with velocity-aware One-Euro filtering, Savitzky-Golay smoothing, automatic limb-pop repair, multi-surface raycast foot and hand pinning with zero-jump heel-to-toe roll, Hof balance, non-destructive offset layers, seamless locomotion loops and headless batch processing.
- Add native Intel, DEC VAX and SGI multi-actor C3D optical marker import and skeleton solving, commercial-safe multi-person video-to-body, hands and face capture, and a QR-paired Phone and WebXR Virtual Camera in Light Mixer and Camera.
- Add self-calibrating multi-camera multi-person Test-Time Optimization with unlabeled epipolar tracking, Schur bundle adjustment, corrupt-camera quarantine, sync recovery, block-pentadiagonal smoothing and 14-capsule anti-interpenetration.
- Add visual-effects matchmove and plate compositing in Light Mixer and Camera with GRIC Free and Tripod camera solving, 7-DOF gauge-fixed GNC bundle adjustment, sliding-track quarantine, planar tracking, distortion overscan and a Blender 5.3 CGI-to-plate compositor rig.
- Add paintable bake skew cages and Cross-Engine Procedural Shader Translator in Game Dev Studio with per-corner split-ray unskew baking, casefolded low-high matching, BVH miss previews and UE5 HLSL and Python, Unity URP and HDRP, Godot 4 and Three.js TSL export with fallback baking.
- Add 2D parametric CAD sketching and LiDAR point-cloud-to-BIM in CAD and Architecture Studio with AST-safe expression variables, SVD DOF and conflict diagnostics, float64 georeferenced LAS, E57 and XYZ import, 27-neighbor SOR cleanup and orientation-constrained RANSAC planes.
- Add Vehicle and Mechanical Rigging in Animator Pack (Ackermann steering, subframe wheel rolling, involute gear trains, pistons, treads and cables), Procedural Roads and RailClone Facades in Pro Scene and Botanical Vines with UE5 Pivot Painter 2.0 wind in Foliage Studio.
- Add 2D and 3D Storyboard and Previs (rational FPS, SMPTE drop-frame timecode, camera binding and VSE cut assembly) and GPU VRAM Doctor and Dependency Relinker in Takes and Overrides.
- Add Cinema Lookdev and Turntables in Light Mixer, 3DGS Studio cleanup and AgX shadow catchers in Pipeline, and a Vertex-ID-Safe Broken-Mesh Guard for Character Conform.
- Add 2.5D layered puppets, layered PSD export, hybrid 2.5D heads on 3D bodies and 360-degree camera-driven 2D-look anime head cheats.
- Add Animated Mesh-to-3DGS and Triangle-Bound Splat Studio with UV-textured adaptive detail clustering, sharp silhouettes, compiled Geometry Nodes splat rigs (with live Wigner-D L1 SH rotation for captured scans), density heatmaps, splat optimization and 4DGS SPZ v2 or PLY export.
- Add live multi-pivot chains, non-destructive Offset Action Layer and sparse or current-frame Knee Anti-Pop, and a cross-platform Motion Video Reference Deck with timeline sync, flip, zoom, pan, draw-over annotations and contact sheets in Animator Pack.
- Add Painterly Foliage in Anime and Stylized (with Foliage Studio shortcut) for anime trees, bushes and clouds, smooth canopy normal transfer on brushstroke cutout cards, dual EEVEE NPR and Cycles Toon shading, tree restyling and game-ready LOD0 to LOD3 glTF/FBX baking.
- Add Body Jiggle Studio in Animator Pack for breast and butt secondary motion with zero-rig-edit Geometry Nodes Mesh mode, Blender 5.3 Action-layer Bone mode, 3D ellipsoid editing, garment lockstep and VRM 1.0, VRChat PhysBone, Godot 4.6 and Unreal 5 exports.
- Upgrade Decals with Conform Wrap surface unfolding, 2D Procrustes relaxation, double-sided sheet support, live conforming hover previews, smooth placement normals, Facing Fade, per-decal Roughness and Normal Strength, stretch diagnostics and synchronous edit/inspect operators.
- Add Compact .blend and reversible .angelo scene and multi-file bundle compression across macOS, Windows and Linux with safe lossless defaults, Save Back to .angelo working copies, opt-in perceptual shrinking, SHA-256 verification and a zero-Blender converter CLI.
- Add TreeGen native botany in Foliage Studio across macOS, Windows and Linux, growing 2,137 ProcThreeTree v2.25.0 trees, plants and rocks with cut-wood rings, 9 turf and soil presets, ocean wave PBR, parametric LODs and .treegen import.
- Add Agentic CAD, BIM and Revit Remodeling with 3-Way Revision Sync in CAD and Architecture Studio (Remodel tab), preserving remodeled work across architect updates with 512 MiB welded/instanced IFC, Revit assemblies and DXF/3DM block hierarchies.
- Add low-LoD SubD control cages and Bought-Asset Cleanup in Pro Scene (SubD & Low-LoD Cage), with a curved-defect/Hausdorff/GPU-SubD auditor, Reverse-SubD and C++ quad retopo cages, holding loops, crease/bevel weights and quad AI 3D generation.
- Add Heavy-Scene Stability across macOS, Windows and Linux with one-click Stabilize Scene, EEVEE shadow-atlas and Cycles light-group guards, camera-adaptive packed/UDIM downscaling, Cycles .tx cache, GUI undo caps and C++ modifier explosion guards.
- Add photo-peel tools inside Image to PBR with 4-corner perspective and curved-edge rectification, pattern-aligned Stitch and organic Stamp seamless tiling, interactive 3D model surface painting, MaxRects PBR atlas packing with 90-degree normal rotation and optional AI clean-surface cleanup.
- Add Adaptive Workspace Focus artist discipline profiles (All-Around, VFX, Game Development, Character, Animation & MoCap, ArchViz & BIM, Product & 3D Print) in First-Launch Setup and Custom Shelves to prioritize studios, search, tabs, starter shelves and suggestions without hiding tools.
- Add cross-platform VFX shot tools with OCIO/ACES auditing, camera Log plate ingest, Macbeth 24 calibration, native overscan, Brown-Conrady lens calibration, paired 32-bit EXR STMaps, Nuke/Houdini/Maya/AE camera exchange, LookDev rigs and clipped-HDRI sun unclipping.
- Add Shadow Catcher Pro without background brightening, sampled plate grain matching, optical light wrap, declarative VFX view layers and EXR AOV presets, 1-click Nuke and Fusion rebuild scripts, 2.5D projection, clean plates, 3DGS set extensions, OTIO/EDL ingest and bitmap slate dailies.
- Add Procedural Crowd Studio in Pro Scene with up to 10,000 Geometry Nodes instanced agents across 10 formations (including Road Sidewalks, Stadiums, Follow Curve and cross-platform GPU RVO2 navigation), IK foot-locked actors or custom rigs, Teams palettes, culling, 3-tier LOD and glTF/VAT export.
- Add a 3D Painterly Brushstroke Studio in Anime and Stylized with rest-bound watercolor, gouache, oil impasto, dry-brush and ink-wash ribbons, lichen, moss, flecks and foliage passes, caustic painterly water, dry-brush paper framing, sunset relighting and GLB export.
- Add Modular Procedural Rigging with Reference Layers, layered bone and matrix-curve skinning, direct surface posing, per-shot Sculpt and Sticky Pin layers, Delta Mush, RBF and Voronoi deformers, live pre-Subsurf AGCD cage streaming, zero-mutation cached playback and multi-shot sequences.
- Lay the pure-Python UI shell, StudioRegistry, StateBus and manifest seam preparing Angelo 5.0 dual native Studio and Blender Classic modes without adding floating cards.
- Add native Metal, CUDA/NVRTC and C++17 AI scene silicon for single-call APVM-Lite scene compilation, live GPU geometry JIT, sub-millisecond BVH grounding, differentiable lookdev and cloth draping, and online Neural Radiance Cache with ReSTIR reuse.
- Add relightable Gaussian surfel proxies, virtualized meshlet QEM LOD cuts, field-aligned quad retopology with ABF++ UV unwrapping, point-cloud-to-APVM decompilation, grammar-locked tool decoding and conflict-free multi-agent scene CRDT merging.

### Improved
- Speed up million-quad BMesh conversion by 2.57x and Edit Mode entry by 2.23x with zero-length temporary UV pin layers, precomputed POD custom-data plans and parallel face and loop copies.
- Accelerate CPU Subdivision Surface evaluation by skipping unused vertex and corner attribute interpolation and batching interleaved ORCO and Cloth ORCO uploads.
- Speed up nearest Gaussian splat color baking by up to 12.5x using compiled multithreaded Geometry Nodes with bit-exact parity.
- Accelerate dense 640,000-vertex scatter bounds and instance placement by 2.4x to 59x and add Preview, Good and Final fluid tiers with safety caps and dynamic voxel sizing.
- Trim the deferred external MCP tool catalog by 20 percent to 16 KB while routing all 9 new Angelo 4.0 workflows cleanly through existing studios.
- Add a manual per-model Vision toggle for personal AI endpoints and document headless background workflows across macOS, Windows and Linux.
- Add camera-space target regions, consecutive rendered-look pixel-change summaries with changed-pixel bounding boxes, and 2-to-8 frame contact strips with objective frame checks for finished animation render jobs in native visual inspection.
- Upgrade the bundled Codex runtime to 0.180.0 with extra-high thinking on Gemini 4 Neon, add OpenCode v2 support, and verify compatibility with the latest Claude Code, Antigravity, OpenCode, Kimi, Qwen, MiniMax and DeepSeek CLIs across macOS, Windows and Linux.

### Fixed
- Start newly added shape keys and facial expressions at zero weight across the Shape Keys UI, Python scripts, staged shape-key editing and PMX imports so expressions do not stack and collapse faces during clip playback.
- Prevent GPU, Vulkan, OpenImageIO, Asset Shelf and macOS headless crashes across macOS, Windows and Linux, and add a cross-OS crash report symbolicator.
- Fix headless background scene-material reuse, worker environment flag forwarding and keyword name handling on APVM-Lite procedural geometry builtins.
- Prevent background web export with dynamic sky from hanging headless sessions.
- Propagate submitted CLI options across OpenCode and ACP coding harnesses so unpinned turns validate reasoning effort cleanly — contributed by ClinicalSuppression (@ClinicalSuppression).
- Keep BIM architectural wall openings live with parented boolean cutters and three distinct material slots.
- Fix a shutdown crash when background tasks check the open document folder during exit, a startup crash in the dummy graphics storage-buffer path, a multilayer cloth solver binary-layout crash, and missing Python LZMA support in release builds.
- Return viewport captures and post-edit preview images reliably in headless Angelo Server sessions without invalid observation store IDs or duplicate file collection — contributed by 0007heiniger-coder (@0007heiniger-coder).
- Fix a Cycles OptiX acceleration structure race where non-blocking BVH builds could read in-flight uploads, preventing intermittent CUDA illegal-address crashes and corrupted animation frames — reported and diagnosed by Alan Cervantes (@4lxn).
- Fix crashes in Mesh to Volume, Mesh to SDF Grid, Points to Volume, Volume Cube, Fracture Edge Damage and Cycles heterogeneous volumes when OpenVDB was used before initialization — reported by @LinkesAuge and confirmed by @k1yr5.
- Guard OpenImageIO Python handles, Cycles malformed image loading, object selection with missing view layers and indirect GPU batch draw calls against null-pointer crashes and uncaught exceptions across macOS, Windows and Linux.
- Preserve additional vertex color attributes such as TreeGen wind channels during GLB export and ensure decals register their object properties automatically in headless background mode.

## 3.3.2 — 2026-12-24
Based on Blender 5.3.1.

Angelo 3.3.2 delivers faster multi-agent assembly, a warm CLI worker daemon, faster Windows and headless startup, upgraded Reference Studio hands and reactive cloth physics, and reliable headless rendering and shape-key-safe export.

### Highlights
- Speed up multi-agent scene assembly and privacy checks by up to 6x across macOS, Windows and Linux with native C++ scanning.
- Add a cross-platform warm CLI worker daemon so repeated headless commands reuse warm Angelo workers instead of cold-starting.
- Cut Windows cold startup below stock Blender 5.3.1 by deferring FFmpeg, OpenVDB, USD plugin scanning and policy setup until first use.
- Upgrade Reference Studio with refined rigged hands, reactive pose-coupled cloth physics, custom garment uploads and EEVEE study looks.
- Fix headless background rendering, still-render jobs and shape-key-safe GLB and FBX export while deferring disk-only post-commit renders.

### New
- Add the cross-platform angelo daemon command with warm worker pools over private local sockets on macOS and Linux and named pipes on Windows.
- Support custom garment uploads, upgraded rigged hand geometry, reactive cloth physics and EEVEE study lighting looks inside Reference Studio.
- Support synchronous rendered looks and still-render jobs in headless background mode with Cycles time limits and confined staging.

### Improved
- Accelerate multi-agent part assembly with native C++ leak scanning, direct PNG scanline re-encoding, parallel media writing, deferred saves and concurrent part staging.
- Reduce cold-start time across Windows, macOS and Linux by lazily initializing FFmpeg, OpenVDB and USD confinement on first use, checking Windows policies before importing networking modules and expanding packed bytecode caches.
- Derive scene-program validation schemas and compact MCP discovery hints directly from live tool definitions so AI coding agents get accurate guidance.

### Fixed
- Respect OS display scaling and Blender Resolution Scale across Media Studio drawing, text, clipping, hit-testing and drag interactions on Windows, macOS and Linux.
- Fix Tripo Studio (MCP) image-to-3D generation by forwarding required presigned upload headers and passing a single image reference key for both Tripo 3.1 and Tripo P2.
- Preserve active multi-key shape keys on headless GLB and FBX exports while selectively baking modifiers on static meshes, and add GLB readback and case-safe overwrite guards.
- Replace field-name Base64 exemptions with strict binary magic-byte detection so spoofed payloads stay redacted without corrupting real image data.
- Defer disk-only post-commit renders and contact sheets outside native undo protection and guard glTF exporter window scene access.

## 3.3.1 — 2026-12-23
Based on Blender 5.3.1.

Angelo 3.3.1 adds headless import and export across all supported 3D formats, fixes Garment Studio and Cloth Refit for Unity, Mixamo and modular character rigs, and improves external MCP tool discovery.

### Highlights
- Import and export all supported 3D and CAD formats headlessly in background MCP and Angelo Server, including FBX, glTF, USD and OBJ.
- Fix Garment Studio, Pattern Graph and Cloth Refit on Unity, Mixamo, VRM and modular body rigs while preserving skin weights and shape keys.
- Expose headless import, export and garment workflows upfront in compact external MCP sessions so AI coding agents use native tools first.

### Improved
- Support headless import across 15 mesh and CAD formats and headless export across all 20 supported formats in background MCP sessions and Angelo Server, including engine preflight for Unity, Unreal, Godot and Roblox.
- Expose file status, headless import and headless export directly in compact MCP sessions and surface garment, cloth refit and asset import verbs in agent routing cards.

### Fixed
- Detect Mixamo, Unity, VRM and Biped bone naming conventions and modular torso-only rigs so garments face the right direction and scale accurately.
- Align generated sleeves to real arm poses from T-pose through A-pose instead of assuming a fixed shoulder angle, and auto-skin simulated pattern garments to the body rig.
- Preserve bone weights and relative shape keys across welded seams, rolled hems, collars, piping and rigid trim, and place front hardware using the detected forward axis.
- Convert local shape-key deltas to world space during engine preflight so centimeter-scaled Unity FBX blendshapes no longer trigger false oversize warnings.
- Accept valid centimeter and millimeter FBX arm transforms, skip unused leaf bones during rest-matrix checks and raise character mesh limits to 250,000 body vertices.

## 3.3.0 — 2026-12-23
Based on Blender 5.3.1.

Angelo 3.3 brings end-to-end stylized and real-time hair studios, local Image to PBR, procedural fracture, Reference Studio, Blender 5.3 per-light anime shading, Live-Link v2, four new local coding harnesses and faster cross-platform startup and rendering.

### Highlights
- Create, optimize, strip-unwrap, texture, colorway, rig and export stylized and real-time card hair for games and VRChat.
- Turn a single photo into delighted Base Color, Roughness, Normal, Height, AO and Metallic PBR maps locally with zero cloud calls.
- Fracture props with 3D cut gizmos, drape clothes in Reference Studio and shade characters with Blender 5.3 per-light anime nodes.
- Compile shaders, auto-refit collision hulls and hot-swap live meshes in Unreal, Unity, Godot and Web with Live-Link v2.
- Connect DeepSeek Harness, Qwen Code, MiniMax Code and Kimi Code in chat and MCP, with cross-platform voice, mocap and faster EEVEE.

### New
- Add Real-Time Hair Card Studio with 6 styles, a 12-strip strand atlas, melanin palettes, dome normals, live view modes and glTF 2.0 export.
- Add strand-aware hair optimization, width-rhythm variation, dual-view silhouette split, native Hair Strip UV rectification and a flow stripe checker.
- Build procedural hair textures with strand fibers, toon-safe AO and light bakes, face-proximity warm blush, reflection masks and batch gradient-map colorways.
- Add one-click hair physics rigging with outward bone roll, smooth normalized gradient weights, sway pose tests, live collider previews, hair refit, customization shape keys and VRChat FBX plus Unity setup export.
- Add local Image to PBR Studio and 1-click photo drop conversion with glare-free delighting, normal and POM or displacement relief, GTAO, seamless tiling, channel inspection and ORM PNG export.
- Add procedural Fracture and Edge Damage with Auto and manual 3D cut gizmos, interior relief, hairline cracks, SDF edge chipping and watertight shard baking.
- Add Reference Studio with rigged studio mannequins, 3-style rigged hands across 16 anatomical poses, 11 body poses, live pose-coupled cloth draping, fold snapshots and Default, Notan and Line Art looks.
- Add Character Anatomy, Proportion, Skinning and Textile Studio with anthropometric measurement, extremity sculpting, simplex 4-bone skin reduction, strain fit maps, procedural textile baking and relightable portrait skin and iris PBR.
- Add 64 contact-aware hand motion takes for NLA layering, live eye gaze with vergence and auto-blink, 5-zone facial hair with UE5 Groom Alembic export, morph-preserving character LODs and glTF 2.0 conformance sanitization.
- Add four on-demand high-Multires realistic human base meshes for 25 total CC0 base meshes, universal GGML local text-to-motion across Metal, Vulkan and CPU, and Pose Connector's resizable Prompt Timeline with zero-rig auditioning.
- Add Blender 5.3 per-light NPR stylized shading as the default across anime characters, hair, garments and props with automatic Cycles fallback and VRM MToon export.
- Add Live-Link v2 compiling procedural nodes into Godot spatial shaders, Unity HLSL functions and MaterialX 1.39 sidecars, with selective auto-baking, automatic collision hull refit and live Play Mode, PIE and Godot runtime sync.
- Add Kling 4.5 Preview across direct Kling AI, official MCP, fal and Higgsfield, plus Seedance 2.6 and 2.6 Flash on BytePlus ModelArk and fal.
- Add DeepSeek Harness, Qwen Code, MiniMax Code and Kimi Code as built-in ACP chat harnesses and external MCP clients, plus one-command hosted Angelo Server deploy templates for Cloud Run and Alibaba Cloud.
- Add cross-platform voice capture, selectable local dictation engines including OS native, whisper.cpp, faster-whisper, sherpa-onnx, Vosk and Cloud STT, MediaPipe and OpenSeeFace webcam mocap, and VMC, Live Link Face, iFacialMocap and Rokoko live streams.

### Improved
- Speed up multi-view rendering, EEVEE animation playback, warm startup and undo memory while lowering GPU memory usage and Windows startup library load time across macOS, Windows and Linux.
- Add Preferences management for optional UI language packs and Cycles GPU kernel packs with SHA-256 verification while keeping all languages and GPU kernels ready out of the box.

## 3.2.1 — 2026-12-22
Based on Blender 5.3.1.

Angelo 3.2.1 fixes MCP connections across Claude Code, Codex and Gemini CLI, adds Claude Opus 5.6 and Sonnet 5.6 support, and cuts the Linux install size to match Blender 5.3.1.

### Highlights
- Fix MCP server handshakes so Claude Code, Codex, Gemini CLI and other MCP clients connect cleanly and load all Angelo tools.
- Add Claude Opus 5.6 and Sonnet 5.6 support and require Claude Code 2.1.354 or newer so both models appear automatically.
- Cut Linux installed size by roughly 600 MB with slimmed agent runtime binaries, packed bytecode and pruned static Python archives.

### Improved
- Support Claude Opus 5.6 and Sonnet 5.6 in Claude connections and require Claude Code 2.1.354 or newer so both models show up automatically.
- Shrink the Linux install by roughly a third with slimmed agent runtime binaries, pruned static Python archives and build-time packages, deduplicated MaterialX libraries and packed shipped bytecode.

### Fixed
- Fix the MCP initialize capabilities format so Claude Code, Codex, Gemini CLI and other MCP clients connect cleanly instead of failing handshake validation.
- Find Claude Code and other CLIs in user and package-manager folders when connecting external AI apps from a Finder or desktop launch.

## 3.2.0 — 2026-12-21
Based on Blender 5.3.1.

Angelo 3.2 brings live two-way engine sync, parametric B-Rep CAD, facial capture, VRM preview, 3DGS editing, node co-authoring, visual diffs and major whole-app speed, memory and disk gains.

### Highlights
- Sync transforms, MaterialX shaders, rigs and cameras both ways with open Unreal Engine, Unity and Godot editor sessions.
- Model with a parametric B-Rep and NURBS CAD kernel featuring fillets, chamfers, shelling and lossless STEP, IGES and 3DM exchange.
- Generate multilingual audio-to-ARKit-52 lip-sync, track webcam and VMC motion and preview VRM 1.0 avatars with live SpringBones.
- Crop, prune floaters, composite with Spherical Harmonics rotation, relight with Principled BSDF and convert 3DGS to and from meshes.
- Launch faster, render EEVEE and Cycles faster, and cut installed disk, RAM, undo and GPU memory use across the whole app.

### New
- Extend Live-Link with bidirectional coordinate conversion, loop suppression and live delta sync for Godot, Unity and Unreal plugins.
- Add OpenCASCADE acceleration plus pure-Python NURBS derivatives, parametric feature trees and STEP AP214, IGES 5.3 and 3DM export.
- Add native VRM 1.0 import, Verlet SpringBone physics with sphere and capsule colliders, webcam ARKit-52 estimation and audio lip-sync.
- Add native 3DGS Box/Sphere/Plane cropping, Wigner-D SH compositing, PGSR relighting, Mesh-to-3DGS conversion and compact SPZ v2 I/O.
- Compare 3D checkpoints across vertices, shaders and keyframes, turn web review pins into Lasso chat tasks and search local assets with a fast visual and text index.
- Add single-call post-edit saves, preview captures with exposure, color and alignment checks against references, iteration logs and dry-run previews for agent edits.
- Add lightweight headless authoring with a shared GPU render pool, persistent shader cache, idle session parking and wake controls, and Compute Server status in Preferences and the 3D View sidebar.
- Add fast exact clearance checks between meshes, multi-frame timeline quality sweeps, saved quality baselines and a 3D View Scene QA & Clearance sidebar panel.
- Add automatic frame caching with missing-frame repair, incremental scene uploads, multi-worker sequence rendering with cross-machine color checks and fast video conform with loudness mastering.
- Accelerate video encoding, decoding and color conversion with hardware encoders and decoders across macOS, Windows and Linux plus parallel pixel processing.

### Improved
- Cut installed app footprint by more than half with native VTK-free OpenCASCADE, packed shipped bytecode, on-demand loading for OpenUSD, Hydra and Cycles OSL, and leaner release binaries.
- Speed up startup, EEVEE and Cycles while lowering RAM, undo and GPU memory use with dynamic SDR and HDR Metal swapchains, volatile idle GPU texture pools, ProMotion static-TAA pacing, compressed cold undo history and inactive-scene cleanup.
- Auto-arrange Geometry Nodes and MaterialX graphs cleanly with frames, reroutes and artist sliders while keeping SPZ captures and float16 asset indexes compact on disk.
- Catch silent property errors inside agent scripts, add Preferences switches for Strict Script Checks and Automatic Scene QA, and restore modified workspace files if a script fails or runs as a dry run.

### Fixed
- Keep Connect Gemini personal Google sign-ins isolated inside each Angelo connection instead of reading or writing the shared OS keyring on Windows, macOS and Linux.

## 3.1.0 — 2026-12-18
Based on Blender 5.3.1.

Angelo 3.1 focuses on speed, cross-platform parity and lower memory, GPU and disk usage across the Angelo 3.0 toolset.

### Highlights
- Add AMD HIP/ROCm and Intel oneAPI GPU parity alongside Metal and CUDA, plus native C++/GPU retopo, UV, skinning and hair.
- Paint and sculpt 10M+ meshes and 4K/8K UDIMs with dirty-tile baking, tilt curves, tile streaming and frame budgets.
- Record verified AI sequences as reusable zero-token macros and batch-run them across 100+ assets at zero LLM cost.
- Run automatic geometry, UV and silhouette self-QA checks inside the agent loop before a turn finishes.
- Bring offline voice dictation to Windows and Linux, and offload heavy jobs to a headless Angelo server with one click.

### New
- Extend native GPU kernels for deformable physics, smoke, fire, liquids, erosion and procedural textures to HIP/ROCm and oneAPI.
- Move quad retopology field smoothing, occupancy UV packing, geodesic voxel skinning and hair collision to native C++ and GPU.
- Enable incremental dirty-tile Cycles baking, tablet pressure and tilt curves, and LRU UDIM tile streaming up to 8K.
- Save, parameterize and batch-execute zero-token Angelo agent macros across asset libraries and headless server workers.
- Wire 1-click desktop offload for baking, fluids, cloth simulation and batch exports into Angelo Preferences and tool cards.

### Improved
- Pool GPU buffers, alias FP16 activations and compress snapshots and checkpoints to cut peak RAM, VRAM and disk use.

## 3.0.0 — 2026-12-17
Based on Blender 5.3.1.

Angelo 3.0 brings OpenCode to chat, adds layered texture painting and simulation tools, and connects character, game and architectural workflows to reusable assets and batch jobs.

### Highlights
- Connect OpenCode to Angelo chat, choose a model from your local setup, review scripts, approve scene edits and undo changes.
- Paint color, roughness, metallic, height and normals together in a stack of editable layers.
- Simulate layered clothing, hair and ropes, fracture rigid bodies and add smoke, fire, liquids and particles.
- Prepare game assets with cage baking, levels of detail, collision hulls and checks before export.
- Build architectural elements, exchange IFC models, generate drawings and study sunlight across a site.

### New
- Circle target areas directly in the 3D view with Lasso Target Area or draw closed Lasso regions on attached pictures to send both the highlighted view and 3D object, face and bounding-box coordinates to the agent.
- Render interactive 3D viewports and final stills or animations through a local Unreal Engine 5.9 process (Unreal 5.9 render engine) over Metal, Direct3D 12 and Vulkan with live camera, light, material and viewport shading sync.
- Use macOS Dictation to write and correct chat messages. Review your draft and undo changes before sending.
- Paint and dress landscapes with Foliage Studio: a 6-mode viewport brush (Paint, Erase, Stamp, Fill, Select and Reapply), multi-species palettes with automatic LODs, and Photo-to-Foliage plant generation from local extraction or paid AI models.
- Connect imported clips and sparse artist poses in Pose Connector with interactive timeline dragging, 3D ghost pose and root-path overlays, CPU gap generation and per-gap rerolls that keep your authored keys intact.
- Choose approved Working, Renders, Exports and References folders in Startup Places so renders, exports and agent file writes stay neatly organized and confined to folders you trust.
- Switch from third-party Blender MCP add-ons to Angelo's built-in MCP server in one guided step from Preferences or the detection notice.
- Use cloners, effectors and fields for motion graphics. Share modifiers across a collection and refine shapes with editable primitives, polygon operations and spline sweeps.
- Create materials with OpenPBR, exchange MaterialX files and preview surface depth with parallax occlusion.
- Design and cast millimeter-scale jewelry with Jewelry Studio: US/EU/UK/JP ring shanks, 10 gemstone cuts with seat cutters, prong/bezel/pave settings, engraving, castability preflight, shrinkage-compensated STL/3MF export, Cycles dispersion presets, and Rhino .3dm import.
- Bind layered garments with voxel weights, groom hair and feathers, rig creatures and train a local neural deformer on simulated poses.
- Draft and sew custom multi-panel 2D garments in the split-pane 2D Pattern CAD Editor with millimeter dimensions, grainlines, snapping, color-coded seams, snapshots and live Metal or CUDA GPU draping with per-panel Linear and Non-Linear (KES) directional fabrics, puckering, buttons and zippers.
- Pull and fold garments directly in 3D during Live Grab Drape and the 2D Pattern CAD Editor with force-limited grabbing (2 N cap) so stiff fabrics resist over-stretching, alongside dense 5 mm cloth stability with cloth-to-cloth friction, Chebyshev acceleration, strain limiting and crossing repair.
- Match root motion across animation clips, polish keyframes, soften straight-leg knee popping and hyperextension while keeping planted feet locked, and cache rigged meshes for playback.
- Polish character animation with 17 docked Animation Sliders (with chain stagger and shape keys), Temporary Pivots, World-Space Xform, global offset, 3D spline repathing, full-range animation mirroring, custom Selection Sets, and Camera-Space switching and arcs.
- Shape 3D motion paths and Bezier tangent handles directly in the viewport with velocity-colored arcs, m/s speed badges, multi-mode onion-skin speed ghosts, 30 easing presets with shape-locked re-timing, uniform speed equalization and automatic travel-direction rotation with restore.
- Shape terrain with erosion, guide crowds along walkable surfaces and scatter assets using terrain masks.
- Compare parameter variations, package procedural assets, edit OpenUSD layers and variants, and run batch jobs across asset libraries.
- Export synchronized camera passes for blockout videos and exchange Deep EXR images, cameras and render passes with compositors.
- Export verified VRM 1.0 and VRM 0.x humanoid avatars (.vrm) and VRM Animations (.vrma) with auto-mapped skeletons, canonical bone normalization, preset and ARKit 52 expressions, MToon shaders, spring bones and colliders.
- Export 3D models to five additional formats missing from stock Blender 5.x: 3MF (.3mf), COLLADA 1.4.1 (.dae), AutoCAD DXF (.dxf) with 2D projections, X3D 3.3 (.x3d) and MikuMikuDance PMX 2.0 (.pmx).
- Run scene, rigging, cloth and rendering jobs on a self-hosted headless server with live job cancellation. Blockout renders can use a specific Cycles device.
- Check and export assets for Roblox Studio with built-in triangle, dimension, texture, bone-influence and file-size preflight, plus headless export from both background MCP sessions and the headless server.
- Read and import GIS maps directly from GeoPackage (.gpkg), GeoJSON, KML and GPX files in chat attachments, context folders and architectural site imports with automatic CRS and metric origin handling.
- Choose a default project folder in Preferences (with an optional per-project override) so unsaved scenes save renders outside AppData, preview full frame and video output paths before approving a render, pause if an external drive is missing, and avoid accidental duplicate renders.

### Improved
- Bundled Codex agent runtime is now built with 2-stage LLVM Profile-Guided Optimization and ThinLTO, paired with compact action-catalog discovery that cuts MCP discovery responses by up to 93 percent and adds natural-language search across all studios.
- Hard-surface retopology now preserves thin tubes, curved arches, welded handles and open shells instead of collapsing narrow cross-sections or capping open rims.
- Engine export preflight now flags flipped polygons and inward-facing closed shells across Godot, Unity, Unreal, Roblox Studio and Web exports, with an approval-based targeted fix that reverses only defective faces while preserving interior cavities and open shells.
- Headless background runs support memory limits, cross-process job queuing and automatic serialization for heavy retopology and voxel remesh jobs so concurrent multi-million-triangle jobs finish cleanly instead of exhausting RAM.
- Tidy Mesh now clears custom split normals automatically when cleaning a mesh while marking sharp creases to preserve hard-surface shading, leaving clean meshes intact and offering an option to keep custom normals when needed.

### Fixed
- Fixed an intermittent Windows 11 issue where confirmed Japanese IME text could disappear after pressing Enter in the chat input.
- Connect Gemini on Windows now shows live sign-in progress, a Cancel action and clear failure reasons instead of appearing unresponsive, and pen displays can tap Angelo buttons directly without first hovering with a mouse.
- Backported four Blender 5.4 crash fixes covering cyclic shader links during USD export, background image undo edits on headless workers, out-of-range vertex group removals and rigid-body disk cache toggles.

## 2.5.0 — 2026-12-12
Based on Blender 5.3.1.

Angelo 2.5 brings character conforming, rig transfer, multi-layer clothing refit, Garment Studio physics and wrinkle maps, Character Precision retopo and pose correctives, Takes, Light Mixer, Animator Pack, Volume SDF and Arrays, Custom Shelves and GPT-6.3 Astra.

### Highlights
- Fit a character to a 3D scan or 2D turnaround and transfer donor rigs, helper bones and skin weights while keeping target topology.
- Draft garment panels, simulate cloth and soft bodies on Metal GPU or CPU, bake dynamic wrinkle maps and fit stacked clothing layers.
- Retopologize on surfaces with Set Flow and Smart Extrude, capture pose-space RBF correctives and audit silhouettes across 5 views.
- Compare scene takes with non-destructive overrides, rebalance lights after rendering with Light Mixer and project procedural gobos.
- Choose GPT-6.3 Astra on supported connections, connect DeepSeek or Qwen4 API keys and customize shelves and radial pie menus.

### New
- Character Conform wraps a clean character mesh onto a 3D sculpt or 2D turnaround while seating eyes and lashes and refitting worn clothing.
- Transfer Rig and Skinning copies donor skeletons, helper bones, skin weights and corrective shape keys onto unrigged characters with a built-in Studio Donor and interactive joint nudging.
- Garment Studio adds 2D flat retopology, procedural garment shells, live drape recording, fold sketching, dynamic wrinkle and tension maps and unified cloth and tetrahedral soft-body simulation.
- Stylized Hair adds tip shaping, silhouette refinement, Pose Lock and 5-layer sculpting helpers with solo and exploded layer inspection.
- Animator Pack adds Live Puppet Pose, Tactile Hand Feel, a Viewport Pose Tweener, Plant Feet Between Keys, Zero-Pop Space Switching, Action Layer bone masks, editable 3D motion trails, mesh ghosting and a 2D rig picker.
- Volume, Array and Metric UV adds Geometry-Nodes Volume Builder SDF booleans, Grid, Radial, Spline and Phyllotaxis arrays, 1:1 Real-World Map Size UVs and 2.5D Surface Snap.
- Custom Shelves and Guide lets you pin modeling, rigging and lookdev tools to custom shelves and an 8-slot radial pie menu, paired with the Workflow Migrator Coach.
- Connect DeepSeek and Alibaba Cloud Qwen4 API keys directly alongside existing providers, and choose GPT-6.3 Astra on supported connections while existing chats keep their selected model.

### Improved
- The bundled Codex runtime is now 0.177.3. Refresh models to see the choices available to your account.
- Interactive transform edits reuse cached dependency-graph data for faster viewport feedback.

### For IT administrators
- Organizations can now configure denied-read folder rules so coding agents cannot read or inspect protected local directories.

## 2.4.0 — 2026-12-11
Based on Blender 5.3.1.

Angelo 2.4 brings Stylized Hair Sculpting, massive-scene editing and undo scaling, profile-free Clothing Refit, Learn Angelo viewport coaching, direct MCP and CLI tools with parallel parts, official provider MCP sign-in, faster headless baking and glTF export, and Cycles GPU optimizations.

### Highlights
- Stylized Hair Sculpting draws and shapes hair locks with live 2D profile editing, crown partings, braids, split ends and mesh brushes.
- Massive scenes stay responsive while Clothing Refit fits garments onto rigged characters with collision clearance and weight transfer.
- Learn Angelo guides you step by step in the 3D view with 3D trace guides, Coach Mode and live feedback as you build.
- Direct MCP and CLI tools run Angelo's modeling, shading and rendering tools, parallel background parts and headless --file edits directly.
- Media Studio adds HappyWan, Higgsfield, Scenario LoRAs, Magnific, Meshy T3 quad 3D and direct OAuth MCP sign-in for provider plans.

### New
- Stylized Hair Sculpting draws hair locks over a head, edits custom 2D cross-section profiles, connects locks to a crown parting or whorl, adds curls, twists, braids and split ends, and refines islands with Curve, Relax, Shape Grab and Surface Snap brushes.
- Clothing Refit aligns, shrinks and smooths garments over a character without body profiles, transfers rig weights, masks covered body faces and checks poses for poke-through.
- Learn Angelo walks you through hands-on 3D lessons right in the viewport with 3D target and hair trace guides, interactive Coach Mode and live step verification.
- External AI apps and the angelo CLI can now call Angelo's modeling, shading, rigging and rendering tools directly, run parallel background part workers and edit .blend files headlessly with --file while keeping approvals, undo and context folders intact.
- Media Studio adds direct OAuth sign-in over official MCP for Tripo, Meshy, Magnific, Scenario, fal and Higgsfield subscriptions alongside API keys.
- Media Studio adds HappyWan and HappyWan Prime video through Alibaba Cloud Model Studio and fal, plus Higgsfield video and Soul 2 / Soul Cinema images with Soul ID.
- Media Studio adds Scenario studio model discovery and multi-LoRA composition, plus Magnific Upscaler, Relight and Style Transfer directly from the viewport, Render Result, materials or Media Studio.
- Media Studio adds Meshy T3 Preview for single-call quad-topology 3D generation (100 to 15,000 quads) with optional PBR textures on your Meshy or team connection.
- Signed remote model catalog updates keep Media Studio models and pricing current in the background without requiring an app restart.
- Organizations can now control personal Media Studio connections separately from coding agents (AllowPersonalMediaConnections) and scope Scenario requests to an organization project (ScenarioProjectId).
- Headless multi-pass texture baking and faster native glTF texture export speed up game-asset pipelines without opening extra windows.
- Cycles GPU rendering on NVIDIA CUDA and OptiX hardware speeds up lighting, hair and heavy shader evaluation.

### Improved
- Moving or editing objects in scenes with tens of thousands to a million objects stays fast instead of slowing down with total scene size.
- Undo, redo and bulk deletion in massive scenes skip unnecessary full-scene rebuilds and use far less memory.
- Looking up objects, materials and other scene items by name in Python scripts scales instantly on very large projects.
- Chat sessions are now automatically named from the request you worked on, persist custom titles safely across windows, and report a clear result or expiry for external coding tasks — contributed by yewangqiang (@yekailove).
- Auto-Rig, Rig Twist, Hand Grab, Face Expressions, Flesh soft-tissue contacts, humanoid motion retargeting and the Anime & Stylized toolkit received broad deformation, shading and UI polish.
- Built on Blender 5.3.1 with upstream fixes for modeling, rendering, animation and stability.

### Fixed
- Typing a fluid or simulation cache folder again after an agent edited it now vouches the folder cleanly so your own bake runs while keeping agent scripts confined.
- Fixed an issue where newly created, linked or override-resynced objects could momentarily miss fast name lookups in large scenes.
- Fixed Cycles and compositor cache handling so final renders and texture bakes always refresh cleanly.

## 2.3.0 — 2026-12-06
Based on Blender 5.3.0.

Angelo 2.3 brings character work forward with Rig from Markers, Flesh, Hand Grab and animation layers, adds an Anime & Stylized toolkit, bakes every map in one job and runs the agent on your own model servers. Linux arrives as a beta.

### Highlights
- Anime & Stylized adds cel shading, ink outlines for EEVEE and Cycles, anime face normals, line art, hair strands and anime lighting.
- Bake every map bakes many low-poly pieces from their high-poly sources in one job, pairing them by name and measuring how far rays reach.
- Rig from Markers finds a standing character's joints as markers you check, then builds a Rigify rig with IK and FK and skins the mesh.
- Flesh squashes knees and elbows as they bend, and a collider you pick, such as a chair, a hand or a body, dents it with a bulge around it.
- Run Angelo's agent on Ollama, LM Studio, vLLM or llama.cpp from Your model servers: no Angelo account, sent straight to your server.

### New
- Motion from Words… animates your character from plain sentences on this computer's NVIDIA graphics card; it can follow a curve, walk to an object and keep your own key poses.
- In-between… fills the motion between two key poses of your character on the computer's processor, with no graphics card needed, and leaves every other key as it was.
- Animation layers stack motion on an object's own action; when you key a pose in the 3D view, Angelo solves it for the active layer, so the pose shows wherever the playing layers allow it.
- In-between… also works on characters moved by their controls, such as IK or a Rigify rig, and checks the result through the rig itself before anything changes.
- Test connection asks your model server how much of Angelo's request it keeps, and says what to set in Ollama, LM Studio or vLLM when that is too short.
- When a model writes a tool call as text instead of using the tool, the chat says that nothing was done and suggests a larger model.
- Scatter wind sways a scatter's instances in a seeded wind with no keyframes, and EEVEE and Cycles render the same pose.
- Make Editable turns a scatter into objects you can move, rotate, scale or delete one by one; Bring Back Scatter returns the scatter.
- Linux (beta): an x86-64 tar.xz for distributions with glibc 2.28 or newer, signed with minisign; the key is on the downloads page.
- On Linux, the first window offers to add Angelo to your apps menu, with its icon, a search for Angelo or Blender that finds it, and .blend files that open in it; angelo -r does the same from a terminal and angelo --unregister removes it.
- On Linux, API keys you save are kept in your desktop's keyring (GNOME Keyring, KWallet 5.97 or later, KeePassXC).
- On Linux, if the connection to the display server is lost, Angelo keeps your session for File › Recover › Last Session and closes instead of crashing.
- On Linux, Fab signs in and downloads in its own private Chrome profile, kept apart from your everyday browser and your desktop keyring.
- On macOS, Fab can use Chromium when Google Chrome isn't installed. Chromium is used only as it was when Angelo started: after an update, restart Angelo.
- Rig from Markers finds a standing character's joints as markers you check, then builds a Rigify rig with IK and FK and skins the mesh.
- The agent can propose the markers for Rig from Markers, including where it sees joints in a picture of the character; you check every marker before anything is built.
- Fingertip markers place each finger: drag a fingertip, or press F to frame a hand first; fingers you leave follow the hand.
- Face Expressions fits the 52 standard expression shape keys (ARKit names) to a head from markers you check, and checks each.
- Face Controls drives a face's expressions from a board; Face Capture keys a recorded face-tracking take onto them by ARKit name.
- Live Face Capture streams a phone's face tracking onto a face and records it to keys; it has not yet been tested with a phone.
- Twist limits keep the arms', legs', spine's and head's turn about their own length within a body's range when Angelo retargets or poses a rig, and name any joint the rig still turns further; Limit While Posing holds them as you pose by hand, except on a Rigify rig's controls.
- Flesh squashes knees and elbows as they bend, and a collider you pick, such as a chair, a hand or a body, dents it with a bulge around it.
- Flesh in the Rig group of the + menu sets up a posed character in one click, from the pose alone, with no simulation or bake.
- Strength takes Flesh further, contacts can press in deeper, and the agent sets it up when you ask.
- Hand Grab wraps a character's fingers around a prop, Rig from Markers' rigs included, aiming for the clearance you choose on the mesh Angelo shows; if a part would go in too far or a modifier can't be checked, the pose stays as it was and Angelo names the parts or the modifier.
- Shape Key Toolkit links or copies values between matching body and clothing shape keys, removes empty and duplicate keys while keeping locked keys and, by default, driven ones, removes broken drivers, sorts keys by kind and saves presets.
- Bake every map bakes many low-poly pieces from their high-poly sources in one job, pairing them by name and measuring how far rays reach.
- One Texture Set for All bakes several objects into the same maps, so a game engine can use one material for all of them.
- Mesh maps for texturing bakes curvature, thickness, material ID and object-space normal maps to paint and mask with.
- Custom Packed Map writes one file with your own channel layout, such as metallic, occlusion and smoothness together.
- Bake every map also bakes transmission, coat, sheen, specular and subsurface where a material uses them; the baked material keeps them.
- Lighting and Node Maps bakes Cycles' lighting (combined, shadow, diffuse, glossy and transmission) and the output of the node active in the Shader Editor, each as a file of its own.
- Sky and Sun puts the sun where it really is for the place and time you choose, adds clouds, haze or fog, the moon and stars at night, and can run the sun through the day.
- Place Light moves a light by pointing at a surface, so its highlight, its light or a shadow lands there; Lights lists every light to solo, turn off or change its power, color, pattern or IES profile, and adds key, fill and rim lights placed for the camera.
- Camera Autofocus keeps the surface under a point of the camera's frame in focus on every frame, with no keyframes; a panoramic camera focuses along its view axis.
- Bake Autofocus turns the focus Camera Autofocus follows into Focus Distance keys you can edit, and Rack Time sets how quickly the baked focus moves from one subject to the next.
- Anime & Stylized adds cel shading, ink outlines for EEVEE and Cycles, anime face normals, line art, hair strands and anime lighting.
- The agent can build an original anime character: head and body, eyes, brows and mouth, hair and clothes fitted to the body, a face shadow that follows the light in EEVEE and Cycles, and check the result.
- AI apps work with Angelo's agent on Windows: connect Claude Code or Codex in AI Providers, and your approvals stay in Angelo.
- On Windows, apps reach Angelo through a private connection only your Windows account can open, with no network port.
- Organizations choose which AI apps (Claude Code, Codex, Cursor and others) may use Angelo, or let them only look.
- Organizations can stop add-ons from opening servers in Angelo, as Blender MCP add-ons do.
- Decals: pick one of 23 original decals and click surfaces to place it, or ask the agent, such as “add warning stickers to this crate”.
- Your own pictures make decals too: drop PNG, JPEG or OpenEXR files on a model and choose Use as decals; Angelo works out which part of each picture to show and keeps their sizes true to each other.
- A picture or model in a folder you attached with Folder as context… can go into the scene the same way.
- Detail Kit splits the faces you choose into seeded panels with greebles, hangs cables or runs pipes between objects, and adds its node groups to the file as modifiers you can reuse.
- In Arabic, the Angelo Library reads right to left like the chat: search, results, sources and the docked browser.
- Detail Kit also adds seeded screws, bolts or rivets along the edges of the faces you choose, grilles of holes, slots or wire mesh, and quilted cloth with stitches.
- Quick Helpers (Shift+Q) set objects down on what is below them, line them up, space them evenly and mirror them across another object.
- Tidy Mesh merges doubled points, removes duplicate faces, recalculates face normals and says what each step fixed; turn on Remove Loose Parts to also remove loose edges and lone points from meshes with faces.
- Chat with Gemini 4 Carbon on your own Google plan: Connect Gemini in AI Providers signs in with Google's Antigravity CLI. For individual accounts only.
- Edit Bevels works on the bevels it recognizes, whoever made them: drag to change the width, scroll for segments and press P for the profile. Remove Bevels turns them back into sharp edges, Select Bevels selects them, and the agent can do the same; a mesh with shape keys is measured but not changed.
- Insert Detail joins a vent, bolt or panel to an undeformed mesh surface. Follow Surface bends compatible details along one sheet, and the seam keeps the surface's shading.
- Takes by Action Slot in the FBX exporter writes one clip per action with every object it animates, instead of a clip per object.
- File › Import › FBX turns bones to point at their children (Bone Orientation: Point at Children, the new default), so characters from Maya, 3ds Max, MotionBuilder and game engines import with their bones along the limbs.
- Fab and the engine link import ASCII FBX files and FBX files older than version 7.1.
- Hunyuan 3D v3.6 makes a 3D model from a description or one front-view picture, with PBR textures or as bare geometry, through your fal key; the estimated price shows on Generate before you pay.
- Media Studio adds Seedream 5.5, the new BytePlus default, and Seedream 5.0 Flash, Seedance 2.5 Flash, and on fal Seedream, Seedance 2.0 Mini, Tripo P2, Tripo H3.1, Meshy 7.1 and Meshy T2.5; Meshy 7.1 is now Meshy's default.
- Media Studio's model list names the connection each model runs on, such as fal or BytePlus, and its estimated price or rate when one is known.
- The agent builds with new steps: lathes, sweeps, pipes, linear and radial patterns, bridged and cleaned-up meshes, PBR material presets and a studio backdrop with lights; it places objects on surfaces, aligns and arranges them.
- The agent checks its work with a cross-section through a mesh and the gap or overlap between two parts.
- UV Inspection, in the UV editor's Overlays, marks overlapping faces, islands too close for your texture's padding, mirrored faces and islands outside their tile, with a count and a button that selects each kind.
- On Windows, a connected app can open a file in Angelo with its window hidden and work with Angelo's agent; the window appears when the app brings it up, or you bring it up by opening Angelo again from the Start menu, or with unsaved work if Angelo can't save when the session ends.
- Stop Sooner When Denoising, a new Cycles sampling setting, can make final renders with denoising stop sampling sooner when their sampling settings allow it: faster, at the cost of a little fine detail. It is off by default, so by default Cycles decides when to stop sampling as stock Blender does.
- Pixel Art, under Model in the chat bar's + menu, bakes a model's look into a palette; the Pixel Pencil paints, erases and fills whole pixels.
- Ask the agent, such as “give this model an 8-bit look with a 24-color palette”; Export Pixel Art Texture saves the picture and a palette for Aseprite, Krita or GIMP.
- MiniMax M3 is replaced by MiniMax M4 with image input and adjustable thinking from low to max (high by default); saved MiniMax M3 choices switch to MiniMax M4 automatically, and MiniMax M Plan subscriptions now connect with their own key in AI Providers.
- Grok 4.7 is now the default model on Grok connections with a 500K context window and image input, while Grok 4.6 stays selectable.
- Kimi K3.1 is now the default model on Kimi connections while Kimi K3 stays selectable, and Kimi Code subscriptions now connect with their own key in AI Providers.

- Animation Layers, under Rig in the chat bar's + menu, opens the Animation Layers panel: add, reorder, Merge Down or Merge All.
- Ask the agent in your own words to add, mute or merge a layer; an animation with only one layer still plays directly, without layer blending.
### Improved
- Fab tells you before you search when Google Chrome is missing, and signing in opens Fab's sign-in page with clear next steps.
- After you buy an asset on Fab, Angelo no longer adds it to your scene by itself, so you see which version you add; choose it and press Add to scene.
- On Windows, Angelo won't run Claude Code, Codex or Node.js from a folder any account on the computer can change, and says where it found it and what to do.
- A scatter made in Angelo 2.1 looks as it did until you rebuild it: select it and choose Scatter in the chat bar's + menu, and its card offers Rebuild Scatter, which brings it up to this release's fixes and keeps its settings.
- Deleting thousands of objects is much faster.
- Saving a multilayer OpenEXR now converts its half-float channels in bands, so large saves need much less temporary memory.

### Fixed
- Media Studio no longer shows Turn into a flow on its Video tab, where clicking it stopped Media Studio from responding.
- Flow cards in the chat no longer show an error after a click that worked.
- Plan first no longer ends with a plan written only in the chat, without its card of approaches to choose from.
- Each chat on an unsaved document keeps its working files in its own folder, which scripts in other chats and connected apps can't open.
- Motion from Words and In-between… never change an action linked from another file, and say what to change when a rig's pole controls, constraints or drivers would make the motion play differently.
- Camera Look's contrast no longer turns dark or night shots red or black; middle grey stays where it is.
- Cards that change your scene, such as Camera Look's Apply and Take Off, now act only on the scene they were opened for.
- Camera Look's Take Off deleted a focal-length driver of yours, or a compositor node you named "Angelo Look", even when no look was on; it now removes only what the look added and puts back only what the look changed.
- Camera Look's Take Off now removes a look saved by Angelo 2.1, also after you renamed, replaced or deleted its camera, instead of saying the look has your edits; a look you changed in the compositor stays yours.
- Sheets such as Add connection, long dropdown lists and the Welcome to Angelo screen scroll when they don't fit the window, and Tab now reaches every button, including Connect.
- Return on a button you moved to from the keyboard now works the first time; a button that has only just appeared asks you to press again in a moment, and one that lost the keyboard's focus, for example while you were in another app, asks you to press Tab to reach it again.
- A panel or menu whose drawing code no longer matches what Angelo passes it no longer leaks memory on every redraw.
- Cards that open on their own (a region render or AI render finishing, notices) now appear for the scene they belong to, and closing a window that shows a card no longer blocks every later card.
- Fab's license and acquisition notice is now always shown in full before Add to scene can be pressed, at any panel width and in every language; where it can't fit, Add to scene waits with a hint to make room.
- Add to scene and the Library's direct add wait while an Angelo card or the Asset Shelf covers the Library panel, and the panel says what to move.
- A Fab listing whose title or publisher has no visible characters is refused with a reason, and a Library item whose license has none is never added directly.
- A second Add to scene on the same Fab listing no longer hangs, a batch of Fab items that need license terms no longer stops, and Buy on Fab no longer leaves the panel stuck adding.
- Bake Maps: after you renamed a baked object, Use Baked Material could put the material on another object that took the old name, or on every object sharing its mesh.
- Use Baked Material now follows the baked object through renames, changes only that object, and names it if it was deleted or is no longer in the card's scene.
- AI Render: if the scene camera changed after the card opened, the card kept naming the old camera while rendering the new one. It now shows the current camera and price, and a Render click made for another camera starts nothing and asks you to check the card.
- Face Expressions: Stop and Key and Stop Live failed after you switched the window to another scene; they now key into the face's own scene. Bake Maps' Unwrap no longer fails restoring your selection with two windows open.
- Motion from Words, Face Expressions, Scatter, Detail Kit and Lights now keep following an object you renamed after opening them, never act on another object that took its old name, and say so when the object was deleted.
- Detail Kit panels you add now stay on faces that aren't rectangles, such as tapered sides, trapezoids and skewed quads, instead of sticking out of them.
- Detail Kit Greebles you add now stay on panels that aren't rectangles, and panels on faces whose corners lie on one line no longer stick out sideways.
- Scatter: a Library model that finished downloading after you switched the window to another scene, or after you closed the card, was added there anyway. It is now added only to the card's own scene, and nothing is added after the card closes.
- Bake Maps: renaming a material while it bakes no longer leaves the bake's temporary nodes behind in it.
- Bake Maps keeps using the material you chose for node maps, also in bakes the agent starts after your approval, through renames and name conflicts with linked materials. If several materials already share the name, it refuses to start and says how to resolve it.
- A Generation Flow or AI render now refuses to start a paid generation when its connection's API key or team account changed after you approved it, and says why, instead of billing the new key or account. Generations already sent may still finish.
- With an organization policy that requires the Angelo team sign-in and allows personal connections, the chat's welcome and AI Providers now offer your personal connections once you are signed in to your team.
- While Angelo can't reach your team, the Angelo team section in AI Providers now says whether personal connections keep working or wait until Angelo reaches your team again.
- Camera Autofocus now reports the Focus Distance it uses when no surface is under the frame point.
- Under a policy that requires the Angelo team sign-in, signing in to or adding a personal connection now waits for the team sign-in and says why, instead of going ahead.
- Cancelling the file browser that Save and Restart opens for an unsaved file now ends the restart: before, with an Asset Browser open, your next ordinary save could install the update and quit Angelo.
- Baking a texture set no longer keeps finished image data in memory while the bake's writer threads wait for more work.
- Angelo's bakes, such as Bake Maps, no longer write stale results into an image you resize, reload or paint while they bake: your change stays, nothing from that bake is written, and Bake Maps offers Try Again.
- Show Decals Again could leave a material slot empty after the file was saved and reopened: the bake let the original material be discarded. Originals are now kept, even if renamed, and come back; if one was deleted, Show Decals Again names it and changes nothing.
- Bake into Textures could overwrite a material or image whose name matched the bake's, even another mesh's earlier bake. It now writes only its own images and material and never touches yours, also for a duplicated or renamed mesh.
- On the Decals card, Bake into Textures could change another scene's render engine and samples, and Cancel could undo a samples change made during the bake. The bake now runs only in the scene the card was opened for and keeps your render settings.
- Undo and Redo of Bake into Textures and Show Decals Again now bring back the mesh's materials and the baked textures exactly.
- Editing a decal's picture no longer replaces or deletes a relief you painted on: decals keep it, and new decals get a fresh one.
- Fit Collision Hulls on a mirrored mesh (a negative scale) made hulls that rendered and exported inside out; they now face out. On a mesh scaled to nothing along an axis the button is unavailable and its tooltip says why, instead of the fit failing.
- Place Character with a mirrored part (a model whose node has a -1 scale) turned that part inside out, so hiding covered body and fitting clothing went wrong; mirrored parts now keep facing out.
- Joining a mirrored object, adding a mirrored model from Media Studio, a decal mirrored by its own scale, the hand pose tools on a mirrored hand mesh, and volume checks under a mirrored transform no longer turn faces inside out or flip the volume's sign.
- When the agent views an OpenEXR render pass that needs Angelo's external decoder and its channels don't fit in memory, Angelo now says so and stops that decoder before waiting for it.
- Opening an FBX from a Unity, Godot, Unreal or web project through a linked folder inside the project left out its textures; they are imported again.
- A texture set whose saving fails partway is no longer saved a second time under a new name and reported as done: the bake fails, says why, and keeps its maps for you to open.
- Hidden staging folders that a stopped or interrupted Bake Maps job could leave next to its output when Angelo quit before the bake's files were written are now removed the next time Angelo starts.
- Quitting during Bake Maps no longer waits on maps that had not started writing, and a stopped, failed or closed Bake Maps job, or one whose scene you delete, now waits for its writers instead of leaving a hidden folder behind.
- When publishing a job's output fails partway, the message now names the files that stayed published instead of saying nothing was published.
- Publishing a job's output to an exFAT or FAT drive on macOS no longer leaves hidden .angelo-cleanup folders behind.
- The agent's UV check no longer reports cameras, lights and empties as objects without a UV map, and closing the UV Editor with Inspect UVs on no longer freezes Angelo for seconds on very large meshes or on an edge shared by thousands of faces.
- Camera Look's film grain now scales with the image, so brightening a dark shot no longer turns it to grain; darker parts of the image get less grain and brighter parts more. To update a look applied in 2.1, apply it again with the same settings.
- Warm Portrait, Vintage and Anamorphic now warm the picture as intended; they cooled it before.
- Engine preflight warns when Unreal would drop a mesh's shape keys or keep only one clip of objects animated without an armature.
- Approval cards name what they do, such as a file export or a file write, instead of calling everything Scene changes.
- Retargeted feet stay flat on the floor when the two rigs' feet are shaped differently, instead of lifting their toes.
- An FBX file you export now names the .blend file it came from without that file's folder.
- Summaries that count layers, islands or tiles read correctly in every language, instead of writing “layer(s)”.
- The approval tooltips say change to the scene instead of an engineering word.
- The Ask before changes tooltip no longer offers to always run an exact script, which this version can't do.
- In Arabic, the Angelo Library's docked browser opens on the right, never under the sidebar, and clicks land on what is drawn.
- On a small window, the setup card no longer cuts the Explore the empty scene link or the line pointing to the chat in half; they show again when the card closes.
- Save Crash Report no longer replaces a file, folder or link that is already there when it adds .json to the name you typed.
- The ambient occlusion and bevel shader nodes no longer give neighbouring pixels the same noise, in renders and bakes, so denoising removes it.
- Renders with a bevel node, or an ambient occlusion node above 1 sample, have a different noise pattern than in 2.1; brightness is unchanged on average.
- A bake that cannot run on its device, for example a GPU that cannot load its kernels, now fails and says why, instead of reporting success.
- With Persistent Data on, a bake after a render now bakes; it used to write a blank image and report success.
- Fab no longer gets stuck when it can't open: it tidies up at once, says why, and keeps your sign-in if its browser never started.
- On macOS, Fab can close its browser even after the browser stops responding.
- Fab works when your home folder is reached through a system link.
- In Arabic, the Sessions panel reads right to left: it stands on the right, its sessions run from the right, and clicks land on what is drawn.
- In Arabic, reports with several numbers, such as Retopology's result, show each number in its own place, on Windows too.
- In a narrow window, the Sessions panel moves below the navigation gizmo instead of covering it, wherever it fits there.
- A bake from an object that Cycles does not render now says why; it used to bake nothing and report success.
- A bake no longer depends on where the scene camera points: Simplify's culling never leaves out the object being baked.
- A bake from an object that is also instanced elsewhere, for example by a collection instance, now bakes the object itself instead of one of its instances.
- Tightened what agent scripts can open through the colour-management libraries.
- Tightened what agent scripts can reach inside Cycles' and Hydra's render engines, and what they can write through Cycles' denoise, merge and texture tools.
- Bake every map now bakes an object whose UV tiles start after 1001; it used to fail in the app.
- A Python loop that applies or removes each of an object's modifiers in turn goes through all of them, instead of stopping with an error after the first.
- A Boolean modifier or Mesh Boolean node with the Exact solver keeps each object's vertex groups and other point attributes; the second object's points used to take the first object's.
- A .blend file whose animation has a malformed curve on a single value no longer writes outside its memory when that animation plays in the NLA, which could crash Angelo; the value now animates.
- Removing an animation layer from Python no longer leaves its keyframes behind in the saved file.
- Final renders with the compositor's frame cache on now always run the compositor, instead of reusing a frame cached while you worked.
- Adjusting a compositor node tree no longer crashes Angelo.
- The compositor's viewer image no longer flickers when a compositing run is cancelled.
- Retarget, Pose Body, Rig from Markers and the other rigging tools act on the rig you selected, never on one an earlier button or the agent named.
- Fit Collision Hulls no longer fills in the inside corner of an L-shaped or other notched part when the object is rotated or mirrored, so its colliders no longer block the gap; character assembly and the agent's cut checks no longer misjudge such parts either.
- Fab: when Fab asks you to accept its license agreement first, the Library now says right away that the license hasn't been confirmed, instead of failing after a long wait.
- Fab: assets that offer 17 to 24 files, such as Quixel Megascans 3D assets, can now be added.
- When you browse Fab in the Library, Add to scene adds the version highlighted in the list and works only while that version is shown; the mouse wheel now reaches every version.
- Quitting Angelo while a Bake Maps job runs or stops no longer hangs.
- Retargeting animation now moves Rigify rigs and other rigs that drive their own bones, by keying their controls.
- Pose Body now moves the limbs of rigs whose IK controls are on and of rigs that drive their own bones, such as a generated Rigify rig, through their controls; before, the limbs those controls held stayed where they were.
- The rig check no longer loses a Rigify rig's upper body when its pelvis bones start exactly where its spine does.
- Cards over the 3D Viewport no longer cover the Toolbar, the Sidebar, Adjust Last Operation or the Asset Shelf's buttons wherever the view leaves them room, and keep their corner in Arabic.
- Cards over the viewport now follow the Resolution Scale and scroll when they don't fit, and a card that would hide what it works on opens folded.
- When a bake can't start, Bake every map now names the object and what to do, such as unwrapping a piece without a UV map.
- Bake every map stops and says why when Cycles can't bake on the graphics card, instead of saving blank maps.
- The 3D view says when its material preview is still getting ready, instead of going blank without a word.
- A script the agent wrote no longer fails on a file you attached with a message about private settings and keys: Angelo brings the picture or model into the scene itself, and the agent tells you when it can't see or use one.
- A failing property callback in a script the agent ran no longer crashes Angelo when it reports the error.
- Buttons, panels and menus that Angelo's agent adds keep working after its script finishes.
- A callback an agent script defined can no longer crash Angelo by removing a panel or another interface class while Angelo is drawing it.
- When you import an FBX from Team Library or an attachment, its embedded textures come with it. Textures it references elsewhere on your computer are left out.
- If your saved Fab session expires, the Sign in to Fab button in the desktop library now reopens the sign-in window.
- On macOS, Angelo checks that the saved Fab browser profile is private before reusing it and closes only the browser it opened.
- You can select and copy text from sent messages and replies in the chat with Ctrl+C on Windows and Linux or Cmd+C on macOS.
- Includes fixes from the upcoming Blender 5.3.1 for crashes when opening damaged .blend files, in video editing and after deleting a World with an animated node tree, and for Cycles with volumes and on Apple GPUs.
- A Scatter layer with several assets places one of them at each point, chosen by weight, instead of all of them at once.
- Scatter keeps seeds above 16 million distinct instead of rounding them together, and culling to the camera no longer removes what the camera can see.
- Scatter spaces assets that lean, by tilt or by following the ground, by how far they lean, so leaning posts on rolling ground no longer cross; a layer that follows the ground with no slope limit now spaces more widely.
- Alembic files, and FBX texture references written with Strip Path, no longer record the folders of the computer they were made on.
- Engine preflight finds a clip that Unity's FBX conversion would cut at the scene's frame range, and its fix widens the range.
- Blender's FBX importer keeps a bone's animated offset from its parent, such as a fingertip that moves.
- Chat steps say Needs you while their card waits, say Done, with problems or with warnings when their report found some, no longer say Changes applied after an export, and approval cards name the folder a file goes to.
- When Fab or the engine link imports an FBX, it reads textures only from inside the model's own folder. Textures it names elsewhere on your computer are left out.
- Blender's native FBX importer refuses a file nested more than 128 levels deep with a message, instead of closing Angelo.
- The chat bar's + menu keeps every feature within reach at large interface scales and in small windows: it no longer shrinks to a sliver, and page titles wrap instead of being cut.
- In a narrow chat, the composer's approval control, voice, model chip and the send arrow shown during a turn move into the + menu, under This chat, instead of covering + and Send; while you talk, End voice takes Send's place.
- In Manual, workspace tabs that don't fit go behind a +N button instead of being cut off, and Studio and Flows keep their labels whenever they fit.
- The welcome screen keeps your interface scale in every window: where it doesn't fit, it scrolls instead of shrinking.
- When you decline a step and Angelo stops the request there, the chat now says in your language that it and anything after it didn't run, instead of an English message meant for the agent.
- A first launch no longer says you were signed out of a team you never had. It happened on computers whose key store couldn't be read, such as Linux without a keyring.
- If Cycles' denoiser fails during a render that can still go on, such as when the denoiser runs out of memory, the render now falls back to the noisy image instead of an empty or out-of-date denoised one, as long as the noisy pixels can still be delivered.
- A decal placed on a mirrored object, or on the mirrored half of a mesh, now sits on the outside of the surface and faces the way the face under it does; it could end up inside the surface or with no faces.
- Place Character keeps the shape keys of a part placed with a rotation and an uneven scale; they used to come out in the wrong pose.
- Opening an asset linked from a Unity, Godot, Unreal or web project now checks it again just before reading it and reads only the checked file inside the project.
- A bake from or onto an object with a zero or invalid scale on some axis now stops before any image is cleared and names the object; it used to bake empty or flat maps.

- Making a game rig no longer adds a slot to an action linked from another file; one with no slot for the rig is refused by name, and the library stays as it is.
- An API key you type stays with the provider or model server address you typed it for: changing the provider, the way you connect or the address clears it, and a key that clearly belongs to another provider is refused before anything is sent.
- When an update that moves your chats and snapshots into a newer Blender version's folder finds another Angelo open, they now open and save where they are, and Angelo says so; quit every Angelo and open the new version again to finish the move.
- Bake Maps' Unwrap now prefers a 3D view that shows the object, including one in a split view or Local View, and UV Layout leaves your UVs as they were when it has nothing to pack.
- Card actions keep to the scene and view layer they were opened for: new face markers, a scatter system, a decal or a bake cage go only into that scene, even when it shares collections with another scene, as a Linked Copy does.
### For IT administrators
- On Windows, the AllowLocalCLIAccess registry policy turns off app access to Angelo, as it does on macOS.
- New policy keys decide which AI apps may use Angelo (AllowExternalApps, ExternalApps), whether they may only look (AllowExternalAppSteering) and whether add-ons may accept connections (AllowAddOnServers), from the registry, a macOS profile, /etc/angelo/policy.json on Linux or the Teams console.

### Known issues
- Linux (beta): voice input is not available yet.
- Linux (beta): on X11, Chinese, Japanese and Korean input methods don't type into Angelo, as in Blender.
- Linux (beta): graphics cards and distributions are still being tested with this release.
- On Linux, Fab needs Google Chrome or your distribution's Chromium package, not a Snap or Flatpak, and signing in needs X11 or XWayland.
- On Windows, start Angelo and the app the same way: both as administrator, or both normally.
- Right after you open a list, switch a setting or scroll in AI Providers, the first click on a connection button may need to be repeated.
- In Media Studio docked at a short height, a notice can cover the bottom of the columns, and a click on it can reach a control underneath; drag Media Studio taller or close the notice.
- If Angelo quits or your computer loses power while Fab's sign-in window is starting or closing, Fab may then say "Fab needs help recovering this browser profile. Contact support."; report it at angelo.studio/support/report-a-bug and we'll help you clear it.
- Shutting down, restarting or logging out while Angelo is connected to Fab may sign you out of Fab, so you'll need to sign in again (seen on Linux). Quit Angelo first to stay signed in.
- Fab: assets that offer more than 24 files can't be added yet; the Library reports that it couldn't finish.
- If Fab changes an item's license in the few seconds between Angelo showing it and adding it to your Fab library, Angelo may add it under the new license; check the license on Fab if an item's terms matter to you.
- Angelo's texture bake can restore images after a stop, or a failure after it wrote its pixels, only if all its ordinary images fit one 4096 × 4096 pixel budget and every UDIM image's tiles are saved or packed and unchanged; otherwise baked pixels can stay in any of them.
- When baking Cycles image textures, the built-in Bake button also refuses an image that changed while it baked, but writes image by image, so an initial clear or writes to other images can stay; with Bake from Multires it writes without that check.
- Connect Gemini has been tested end to end on macOS; on Windows and Linux it uses the same sign-in steps, but signing in there has not been tested end to end yet.
- In Cycles with Denoise on, a Sky and Sun night sky brightened by several stops of exposure loses its faintest stars and can smear others into short streaks, most at low sample counts; for starry skies, turn Denoise off and raise Max Samples, or render in EEVEE.
- Baking to an exFAT or network drive that keeps failing can leave an empty file at the output name, and a material bake may then save its maps beside it under a numbered name.
- A bake from other objects onto a target whose source is a card duplicated in place with a different triangulation (the same quad split along the other diagonal) can read that card as solid. Remove the duplicate layer before baking.
- Where a mesh's UV map gives a face no direction (all of its UVs on one point), its baked tangent normal map holds no normal there. Unwrap the face before baking a normal map.
- Bake Maps doesn't measure how much of a tangent normal map baked from other objects was covered: Angelo fills missed texels with the flat normal. If the rays reach none of the sources, the normal map comes out flat; the receipt says the coverage was not measured.
- After the update, Angelo asks you to enter an older saved API key again when it can't verify where that key was meant to go, and holds the key back until you do.
- In one agent program, changing material slots can make a later indexed edit replace the wrong material, or cause a placement to be refused. Run the slot changes first, then inspect the updated slots.

## 2.1.0 — 2026-11-24
Based on Blender 5.3.0.

Angelo 2.1 plans with you before it builds, adds Retopology, UV Layout, Shape Cut and rigging tools that you and the agent can use, turns Gaussian splats into meshes and brings features from Blender 5.4.

### Highlights
- Retopology turns a scan, sculpt or generated mesh into clean quads: it finished all 42 held-out test runs, where QuadriFlow finished 22.
- Plan first talks a task through before anything changes, then offers up to three approaches with their steps, risks and an estimate.
- Rig tools retarget animation, make game rigs for Unreal Engine, Unity and Godot, and add IK controls to any humanoid armature.
- Mark up a picture… lets you draw, add arrows, shapes and text, and pin numbered comments on a picture or the 3D view for the agent.

### New
- UV Layout unwraps and packs a texture set at the texel density you choose, with padding that holds up at the mip levels you ask for.
- Shape Cut draws cuts, insets and panel lines on a surface; they stay live and editable until you apply them.
- Splats to Mesh turns Gaussian splats into a collision mesh that fits its triangle budget and keeps the walls, or into a coloured mesh, and Export Splats writes them back as PLY.
- From Blender 5.4: reorder workspace tabs, snap Color Ramp stops, Grease Pencil's Armature modifier on curves, and more.
- Click a picture attached in the chat to open it full size and mark it up; with nothing attached, Mark up a picture… captures the 3D view as it is now. Nothing reaches the agent until you send it.
- Folder as context… lets a chat use up to five of your folders: Angelo reads them, and writes notes, checklists and plans as text files only in the working folder.
- Rules… holds instructions Angelo follows in every request, for this project (saved in the file) or for all projects. Rules that come with someone else's file wait for your review.
- Type @ in the message box to pick an object, collection or material by name; it is still the one you meant if you rename it before sending.
- A request cut off when Angelo closed, by a crash, a forced quit or a restart to update, can be continued: Angelo says what was done and what may have applied, and runs nothing twice.
- Root motion moves the hips' travel onto the root bone or keeps a clip in place, and Export clips writes one clip per action, the way each engine imports them.
- Pose Body poses the whole body from where the hands, feet, head or hips should be, within a human range of motion and balanced over the planted feet.
- A Loops menu in edit mode's right-click menu holds the built-in loop tools under the names LoopTools users know.
- Fit Collision Hulls gives a concave mesh several convex colliders for Unreal, Unity and Godot, so hollows, holes and doorways stay open.
- Scatter places assets on a surface by slope, height, a painted mask and distance, in layers that keep apart, with six biome presets.
- Camera Look adds a lens and film look to the camera: distortion, vignette, bloom, halation, a film grade and grain, in every engine.
- The web preview frames the camera, the selection or everything and can follow your selection, and web shaders can share files through #include.
- Gemini 4 Neon is available beside Gemini 4 Carbon on a Gemini API connection, with thinking low, medium or high (high by default); it needs a paid-tier Gemini API key.
- Strict script protection, under Agent permissions in AI Providers, checks every path and link an agent script uses in full and keeps scripts away from Angelo's own pipes and handles. It is off by default, because agent scripts can run slower with it on.

### Improved
- GPT-6.2 Astra and GPT-6.2 Sol are the GPT models Angelo ships; GPT-6 Astra and GPT-6.1 Sol stay selectable while OpenAI serves them.
- When a provider asks Angelo to wait before trying again, the chat counts the wait down instead of going quiet, and Stop ends it at once; a wait while your connection is down says so, and one of more than an hour in all ends the request and says how long the provider asked for.
- Searching your chats also finds what Angelo replied, and the chat list is grouped by day.
- Importing a glTF file with shape keys welds its seams, so it shades smoothly as in other viewers, keeping UVs and hard edges. Scripts keep the importer's default.
- Cycles' Denoise panels say that OpenImageDenoise runs on AMD, Apple, Intel and NVIDIA graphics, and why Use GPU is greyed out when it is.
- The update card names your add-ons not yet known to work on the new version, and what safe start does if one stops Angelo as it starts.
- When Angelo won't start gltfpack for a web export, it says why and how to fix it, instead of reporting that gltfpack failed.
- Ripple Delete no longer cuts clips you didn't select on other channels in new scenes; when it does cut one, it says which, and Undo brings it back.
- Agent scripts can no longer open, load or save through a network name: a network share or WebDAV path, a network folder an automounter mounted after Angelo started, or a URL given to a sound, movie or sequencer strip is refused before anything connects.
- On Windows, when an agent script is refused a network share you haven't connected, the chat names the share to you, never to the agent, and says how to use it: map it to a drive letter or open your project from it.
- Path settings an agent script fills in that name a place, such as an asset library's folder, are checked when they are set, and the bundled FFmpeg now opens only local files, so a URL left in a file doesn't connect later either.

### Fixed
- In the background on a computer without a usable GPU, Angelo now says an EEVEE or Workbench render, a preview or other GPU drawing needs a graphics card, instead of crashing; Cycles still renders.
- The update card shows the newest update found, not an older offer that waited behind another card.
- On macOS, a hidden Angelo that a connected app started becomes your own window when you bring it up yourself.
- Pose mode's Select Mirror no longer swaps a bone's other settings along with its selection (from Blender 5.4).
- On a Gemini API connection, a reply that hasn't started or has stopped arriving for 6 minutes is asked for once more, instead of the request ending with an error after 10 minutes. A reply that breaks off or meets a server error is also retried once.
- On a custom endpoint, a reply that hasn't started after 9½ minutes is asked for once more, instead of the request ending with an error after 10 minutes, so a server that reads a long prompt first has time to answer.
- Building Angelo from source with fluid simulation turned off links again.

### For IT administrators
- A policy file named in Angelo's environment can now only narrow access: keys that grant or redirect, such as UpdateFeedURL, GatewayURL and CustomEndpoints, come only from managed policy.
- In Windows registry policy, environment variables in a path expand only from the computer's own settings, never from the environment Angelo was started with.
- The bundled Codex no longer reads your own ~/.codex/config.toml: proxy and gateway settings there don't apply in Angelo; use the HTTPS proxy environment variables and Angelo's custom endpoints.

### Known issues
- Agent scripts still run inside Angelo's own process until the sandboxed script helper ships: through known routes, code a script leaves behind can still run later with Angelo's access, and a program it starts or a file it deletes is not checked. A confined script itself still starts no programs.
- There is no protection yet against a mass delete made outside a script's confinement.
- With Strict script protection off, an agent script's lookup of a network share or an automounted network folder, or a link already on disk that points to one, can still connect to it. The script confinement guide lists every known limit.
- On Windows, if your own Python code creates a Python sub-interpreter, Angelo can then stop with "Fatal Python error" as it sets up USD, such as when the agent add-on is turned on. Avoid Python sub-interpreters in Angelo on Windows.
- On Windows, if your own Python code leaves a Python sub-interpreter running and an agent script then runs code in it, Angelo closes with a fatal error. Before it closes, that code reaches no network, starts no program and writes nothing to Angelo's private folders.

## 2.0.1 — 2026-11-18
Based on Blender 5.3.0.

Angelo 2.0.1 lets you choose how scripts from Claude Code, Codex and other connected apps are approved, and fixes Save and Restart for updates.

### Highlights
- Script approval cards offer Run once, Allow for this session and Always allow, also for Claude Code, Codex and other connected apps.
- One click on Approve approves, also while the agent or a connected app keeps working.
- Save and Restart now completes an update instead of stopping with "The update could not start".

### Improved
- Allow for this session works like Trust scripts for this chat: this chat's scripts run without asking until Angelo restarts or you start a new chat.
- While scripts run without asking, the chat says so and offers Turn off.
- Always allow still covers only chats set to Approve for me, and your organization's policy still applies. Scripts that touch your preferences or Angelo itself, or that would replace the open file, always ask.

### Fixed
- The Approvals menu opens above its button instead of off to the side, and says how this chat's scripts are approved.

## 2.0.0 — 2026-11-13
Based on Blender 5.3.0.

Angelo 2.0 moves to Blender 5.3, whose compositor effects can now be stacked, and brings everything in Angelo 1.0.11. Your chats and settings from Angelo 1.0 come along by themselves.

### Highlights
- Built on Blender 5.3.0: compositor effects can now be stacked, each one feeding the next.
- On Apple GPUs, the first Cycles render after installing or updating takes about half as long as in Blender 5.3.0 (77 s vs 171 s, M4 Pro).
- Switching to a new world no longer stalls the view: on Windows with an NVIDIA T4, its first draw fell from about 1 s to 71 ms.
- Your chats, snapshots and settings from Angelo 1.0 come along at the first launch, with nothing to set up.
- New chats now start at high reasoning effort where the model offers it, instead of low.

### New
- Updating from Angelo 1.0 moves your chats, snapshots and workspace into 2.0 and copies your Blender settings and add-ons, with no setup screen. One notice says what came along.
- Moving from Angelo 1.0 keeps folders you linked elsewhere leading to the same place, and stops before copying anything if a disk is mounted at a folder it must copy, naming it. Files it still cannot update after several tries are named at startup and under AI Providers in Preferences.
- Learn how to do Angelo's steps yourself: turn on Teach me as you work from the chat bar's + › Learn, and each step Angelo makes in that chat shows the command, its shortcut in your keymap, where it is in the menus and the settings it used, in your language. Off until you turn it on, for each chat.
- Organizations can run Angelo's agent through their own model server: an admin adds an OpenAI Responses, Gemini or Anthropic Messages endpoint in the console, and each member enters their own key in Angelo. Tested with LiteLLM in all three formats, including tool calls and streaming.
- Test connection checks a custom endpoint with the agent's own requests: that it lists the configured models, completes a tool call and its result, and streams, and it warns when a proxy holds the stream back.
- Custom endpoints work only while the member holds a seat; they stop when the seat is removed, or after 10 minutes without reaching the console.
- The agent can download a file from an https link into your project's assets/downloads folder (a temporary folder until the file is saved), after you approve a "File download" card naming the site, size limit and folder, in Ask and Auto. The file's type is checked; it's never opened or run.
- Enhanced Security: agent scripts are confined. They write only to Angelo's folders and places you chose, can't write elsewhere via links or programs, and can't pick your files unless you click. Full protection, covering what your later render or save writes from a script's settings, comes in 2.1.0.

### Improved
- The agent knows Blender 5.3's Python API, including its renamed settings and its layered compositor.
- New chats now start at high reasoning effort where the model offers it, instead of low. Chats you already have keep their effort, and you can change it any time in the model menu.
- On Windows, the viewport now draws with Vulkan, Blender 5.3's default.
- On Windows, choose Vulkan or OpenGL in Preferences › System › Backend.
- On a Mac, an idle window uses a little less processor time: Angelo no longer checks every spare graphics buffer about 160 times a second. That check was about 15% of what an idle stock Blender 5.3 does; most of Angelo's own idle work is its chat, which this does not change.
- Claude chats on an API key or a team keep their prompt cache for an hour, so coming back after a break costs less.
- After a start that crashed, Angelo names the add-on that was loading when it stopped, and the add-ons it turned off stay off until you turn them on. An add-on that fails to load is named at each start with its error and a Turn off button.
- A script that is too long is now refused with its length, the limit (32,768 characters) and how to go on: split the work into steps, or keep large data in a file the script reads. GPT models and connected apps are now also told the limit before writing a script; Claude already had a length target.
- On Windows, Cycles renders with OptiX on NVIDIA drivers from the 580 series onward, as Blender 5.3 does; recent 1.0 releases for Windows needed the 590 series.
- Agent scripts now run confined: they can’t open Angelo’s private settings, keys, approvals or connection records, start other programs, use the network or load native code, and code they leave runs confined later. A blocked step stops with a reason, e.g. “An agent script can’t use the network.”
- A script stored in a file, such as an older rig's interface script, now asks once before it first runs, even when scripts are allowed to run without asking. Once you allow it, that same script runs without asking again.
- Left alone, Angelo no longer redraws the chat, Media Studio and Generation Flows every two seconds. An idle window is not redrawn at all.
- Angelo now uses less memory: the welcome banner, the picture shown before you connect and the start panel's scene previews are kept only on the graphics card while on screen, and freed when they close.
- You can now set when the agent asks before changes, and trust a chat's scripts, from the chat bar's + menu.
- Switching to a new world no longer stalls the view's first draw: its shaders are now prepared in the background. On Windows (NVIDIA T4), that first draw went from about 1 s to 71 ms with Vulkan and from 1.3 s to 211 ms with OpenGL.

### Fixed
- On Windows, renders and other GPU work no longer use more memory each time they run on Vulkan.
- On Windows, Angelo starts on OpenGL when the graphics driver lacks a feature Vulkan needs, instead of failing to start.
- On Windows, if Angelo closes while starting its graphics with Vulkan, the next launch uses OpenGL instead and says so, so a graphics driver that crashes at start no longer keeps Angelo from opening.
- On Windows, Angelo no longer closes when an add-on or script hands it a file that is already closed; it reports the file as unreadable instead.
- Drawing to several layers or mip levels of one texture on Vulkan, and repeated indirect draws on Mac and Windows, now come out right.
- Geometry Nodes bakes to disk report a failed write instead of leaving an incomplete bake, and empty or damaged bake files no longer cause crashes.
- Changing sculpt and paint settings no longer makes the viewport lag, most of all with colour pickers and sliders.
- OBJ import makes a vertex group active again, so weight painting works straight after it, and USD import places objects that reset their parent's transform where the file puts them.
- A world lit by an EXR image shows the right colours in the Cycles viewport, and a change to the anisotropic filtering preference reaches images at once.
- Renaming an item with a long name in a tree list, and node groups whose zones are broken, no longer crash.
- On Windows, a finished image, video or 3D generation no longer stays shown as generating when another program has its file open for a moment.
- More than 100 labels and tooltips that were never translated now follow your interface language.
- Error messages for undo recovery, sculpt programs and failed asset loads now follow your interface language.
- On a multires mesh with hidden faces, the Pose brush's smoothing and Expand's falloff blur now reach every visible vertex instead of only the first few.
- The compositor's viewer no longer keeps showing an old picture when its Viewer node is inside a repeat zone that did not run, and the Format String node in Geometry Nodes is safe to evaluate when every element has its own format.
- A timing fault in how EEVEE builds the depth data for its screen-space effects is fixed, and on Vulkan a GPU buffer too large to allocate is skipped when read back instead of being copied from nothing.
- Undo no longer crashes after a script or add-on adds or removes objects without an undo step of its own.
- Angelo and the apps connected to it no longer read or change your scene in the middle of a tool you're using, such as a move or an edge crease: they wait until you finish, and the chat says so. Before, the tool's edit could be lost.
- Fab models whose materials point to textures the download does not include, such as Megascans plants, now use the texture maps that come with them instead of turning black.
- Roughness, opacity and other single-value maps stored in one colour channel now work, so Megascans plants keep their own cut-out and roughness.
- When a connected app asks again about a call it is still waiting for, Angelo now always gives it that call's own answer, including when saving afterwards failed, instead of a success that never happened.
- An image file saved again at the same size within a few seconds of being loaded now reloads with its new contents on every platform.
- Asset imports read library paths written with either slash, so a file saved on Windows finds its linked libraries on a Mac too. On Windows, a save blocked by a folder in the way says the name is taken instead of reporting a permission error.
- In Cycles, rendering Open Shading Language on OptiX with an NVIDIA driver from the 590 to 609 series now stops at once and says to update the driver to 610 or newer or use a 580 series driver, instead of failing with a link error, often after minutes of compiling.
- Saving objects to the team library now saves only the scene shown in the window, so an object selected in another scene of the file, and the names of its other scenes, no longer go into the saved model.
- When a connection is refused because its security certificate isn't trusted (for example behind a company proxy), Angelo now says so, instead of asking you to check your network.
- When a script the agent runs builds or resizes a mesh so that faces or edges point to vertices it doesn't have, Angelo now repairs that mesh right after the script and tells the agent which one, instead of keeping a broken mesh that could crash Angelo.
- Video cards in Media Studio now show a clip's colours as they look when it plays: cards of clips with more than 8 bits per channel, such as 10-bit video, are no longer far too dark.
- When an agent's edit fails partway and Angelo puts the scene back, a removed modifier now comes back with all it held, such as UV Project's projectors and falloff curve points. The agent can no longer remove or apply a modifier holding data that can't be restored (a bind, Multires levels, a bake).
- Approve, Always allow scripts and a preview's Accept now take only a click you aim at them: a card that appears under your pointer, or the click that brings Angelo's window back to the front, no longer approves a step, so a stray click can't start a paid generation.
- A script that would replace the file you have open (by opening, reverting or recovering a file, or loading the startup file) now always asks first and says why, even when scripts are allowed to run without asking. Before, it could run unasked and discard unsaved work.
- An approval card you're reading no longer expires under you: while its code or details are open, or it's in view with Angelo in front, its waiting time doesn't run, and its “Waits for your answer until” line moves later to match.
- A chat no longer stops accepting work after one save of it fails: a value its file couldn't hold is now stored in a form it can, and a second Angelo running at the same time can no longer stop the open chat. When a save does fail, Angelo says why and what to do next.
- Exported glTF, FBX, USD and Alembic files no longer include Angelo's own internal settings stored on objects.
- The agent can bake a whole texture set again: since 1.0.10 its requests to bake every map at once were refused before they started. Texture sets you bake yourself were not affected.
- A crash, or Angelo asking for Undo recovery, after Redo across an agent's change on a Dyntopo sculpt is fixed. Undoing across such a change keeps your sculpt edits again.
- A use of freed memory that could crash Angelo in files with rigid body constraints is fixed: when undoing or redoing, opening another file, or when a script removed a constrained object or its constraint.
- Live links to a game engine, and the live browser preview, now update after a script that ends by changing the frame, and after a change Angelo does not report on its own, such as a custom property.
- With Angelo linked to Godot, an asset you save while Godot is busy importing now updates once Godot is free, even after you switch the linked asset, instead of staying as it was before the save until Reload Saved Scene. If Godot is still busy after 30 seconds, it says to use Reload Saved Scene.
- Moving a compositor node or a sequencer strip in a scene with no objects no longer crashes.
- Project Edit with a canvas image whose file is missing no longer risks a crash.
- Geometry Nodes XPBD edge friction no longer breaks the simulation when a friction value is negative.
- The compositor's Render Size scaling no longer breaks the image when a scale is zero.
- Opening a file while Angelo is still setting up its tabs no longer moves you to another tab, deletes the Director or Layout tab, or puts your object into Edit Mode.
- A curve, surface or text object that hasn't been evaluated yet (hidden, in an excluded collection, or just appended) now reports its real size in Dimensions and its bounding box, instead of one padded by its radius.
- Requests Angelo makes on its own, shown as notices in the chat (such as goal rounds), now have a Restore button like your own messages.
- On Windows, opening Angelo again while the crash dialog is still showing also starts it with your add-ons turned off.
- A Python script that passes None where an object is needed now gets an error naming the argument instead of crashing Angelo.

### Known issues
- A file saved in Angelo 2.0 opens in Angelo 1.0 with a newer-version warning and keeps only the first of its compositor effects that is turned on.
- After the update, Angelo 1.0 no longer shows your chats: they are in Angelo 2.0. Angelo 1.0.10 and later say so once.
- Cycles on NVIDIA GPUs now needs a 580 series driver or newer, for CUDA as well as OptiX, as in Blender 5.3. Update the driver if GPU rendering doesn't appear.

## 1.0.11 — 2026-11-11
Based on Blender 5.2.4 LTS.

Angelo 1.0.11 adds Fab models in FBX, OBJ, USD and .blend, keeps live links in step while you edit, and moves to Blender 5.2.4 LTS.

### Highlights
- Add Fab models in FBX, OBJ, USD and .blend in one click, as with GLB, and apply Megascans surfaces as materials.
- Built on Blender 5.2.4 LTS, with its fixes for Cycles, Grease Pencil, geometry nodes and the Sequencer.
- Live links keep up while you edit: your web page shows a changing colour about ten times a second, not only once you stop.

### New
- Add Fab models in FBX, OBJ, USD, USDZ, glTF and .blend formats in one click: their textures come along, the model is sized to your scene, and one Undo removes it.
- Apply a Megascans surface or another Fab texture set to the selected objects as a ready material. With nothing selected, it is added to the file's asset library.
- Downloaded files are converted in a separate process that never runs their scripts or brings files from outside the download into your scene, so Angelo stays responsive.

### Improved
- Engine live links update while you keep editing, not only after you stop: a web page shows a dragged or animated change about ten times a second, and a single edit in under 0.1 s instead of 0.4 s. Godot, Unity and Unreal update as fast as they show each change.
- Long chats send the agent less text: after most edits, your next message no longer repeats the full summary of the last edit.

### Fixed
- Applying a transform keeps custom normals correct on mirrored or unevenly scaled meshes, and the agent can now apply transforms to imported meshes that have custom normals.
- If an add-on crashes Angelo while it starts, the next start opens with your add-ons turned off and names them, instead of crashing again.
- On Windows, restarting from the crash dialog after Angelo crashed while starting now opens it with your add-ons turned off, instead of crashing again.
- A GPT model's request to run a script now waits for your approval instead of being cancelled about 30 seconds after the card appears.
- The first Cycles render after an update shows that render kernels are being prepared, no longer counts that one-time wait against the render's time limit, and keeps render time estimates accurate.
- Cycles no longer crashes on materials that combine displacement bump with emission, or while compiling its kernels.
- Changing the denoiser's settings between Cycles renders no longer crashes or gives a wrongly denoised picture.
- Matrix to Rotation gives the same result on the GPU as on the CPU, and Fillet Curve no longer creates huge positions at reversed corners.
- Grease Pencil, curves and drawings loaded from damaged or older files are repaired instead of causing errors.
- Saving data to a library file, blurring an image by a large amount and the Delaunay fill tool on an empty drawing no longer crash.
- The Skin modifier no longer leaves holes, and Flatten works on vertices and edges without faces.

## 1.0.10 — 2026-11-07
Based on Blender 5.2.3 LTS.

Angelo 1.0.10 brings Blender Essentials and Fab assets into your library, adds PDF references, and makes account reconnection and long chat histories easier to use.

### Highlights
- Read earlier messages in long chats and return to the latest messages without losing your place.
- Fewer crashes from add-ons and scripts that keep scene data while it changes.
- Find Blender Essentials and Fab assets through the library tools, with approval before importing.
- Attach PDFs as text references and inspect the objects changed by an agent action.

### New
- Search installed and online Blender Essentials for models, materials, worlds, node groups and brushes, then approve their use in your file.
- Connect Fab, browse available GLB models and approve an exact download and import. Paid suggestions are off by default; Angelo never purchases assets or accepts license terms for you.
- Asset imports capture your unsaved work first and publish success as one Undo step. If recovery cannot complete, Angelo keeps the recovery state and asks you to keep the document open.
- Attach a PDF to give the agent its extractable text without installing a separate PDF reader. Protected or image-only PDFs explain when text cannot be read.

### Improved
- Reconnect a coding account from the affected chat, with cancellation and a retry tied to that chat and connection.
- Open Scene Changes to see the names of added, removed and modified objects.

### Fixed
- Add-ons and scripts that keep removed modifiers, mesh elements, keyframes or custom properties report that the data was removed instead of reading old data or crashing.
- Views of numeric custom-property arrays stay safe when a script resizes, replaces or removes the property.
- Scripts can keep live UI data across layout changes without losing valid references.
- Custom Python constructors report removed data safely when initialization changes the scene or unregisters a class.

## 1.0.9 — 2026-11-03
Based on Blender 5.2.2 LTS.

Angelo 1.0.9 brings your scene's look to the web: the web export and Live Web Preview carry its tone mapping, exposure and World, and game physics reach Godot through standard glTF.

### Highlights
- Web exports carry your scene's tone mapping, exposure and World: 0.5–9% from Angelo's viewport on five test scenes, down from 11–25%.
- Game physics: colliders and rigid, kinematic, static and trigger bodies that Godot 4.4 and newer import from any glTF.
- Engine preflight: what each engine's importer will do with your scene, with fixes you approve, undone in one step.
- The agent can push, save and stop an engine live link you turned on, and says what Godot, Unity or Unreal confirmed.

### New
- The web export and Live Web Preview use the Three.js tone mapping nearest your view transform and look, measured against Angelo's own colour management, and your exposure.
- The World travels with the web export as light and background: a plain colour as it is, an HDRI from an Environment Texture, or a picture baked from any other World.
- The look is saved in the .glb file's scene data, so your own Three.js page can apply the same tone mapping, exposure and environment.
- Compare with Angelo in the web preview draws Angelo's viewport from the browser's camera, beside the web picture as a wipe or as a difference, with the average difference.
- Game Physics, in the Physics properties and the chat bar's + menu: give an object a body and a collision shape fitted to its mesh or sized by hand.
- Every glTF export writes game physics as standard OMI physics, which Godot imports as physics nodes; importing the glTF reads it back.
- Godot's -col and -rigid name suffixes remain a choice for older pipelines, and Angelo warns about setups Godot would import differently.
- Engine preflight for Godot, Unity, Unreal and the web: units, armature transforms, extra and leaf bones, constraints, actions, loop names, shading, hidden objects, local paths, collision names, bone weights and colour spaces, each with the engine version it was checked against.
- Typed fixes you approve on a card: apply transforms, rename the armature, keep unused actions, add Godot loop names, share identical meshes, replace collision empties, limit bone weights and set colour spaces, all in one Undo step.
- Every web export and every engine-link save reads the written file back and reports what changed on the way: sizes, units, bones, dropped weights, materials and local paths. Nothing in your scene changes.
- With the engine live link on, the agent can read what is linked, ask you to open a model from the engine, send the live update now, save the model so the engine re-imports it, and stop editing. Each step asks you first, and turning the link on stays yours.
- Godot, Unity and Unreal Engine now confirm each live update they show and each re-import, so Angelo and its agent know the engine has the change. Add Angelo Link to a project again to update its plugin.
- Apps connected over MCP can read the engine link's state, and with the edit level, push, save and stop it after your approval in Angelo.

### Improved
- What doesn't carry over names the colour management Three.js can't show and how far its nearest tone mapping is. Studio light, in the preview's toolbar, still lights the scene the way it did before.
- A saved file is on the disk before it replaces the old one, so a power cut during a save can't leave a damaged file.
- Voxel remesh refuses a size that wouldn't fit in free memory and offers one that does, and asks before a very large run.
- When a new line of Angelo comes out, moving to it is your choice: the notice lets you update or stay, and the version you're on keeps getting fixes.

## 1.0.8 — 2026-11-01
Based on Blender 5.2.2 LTS.

Angelo 1.0.8 makes video: generate clips through fal or your BytePlus key, or from a camera's shot. It adds the free Angelo Library, installed render engines such as V-Ray, and four of the most-requested features for stock Blender: bake every map, region render, tension maps and a UV checker.

### Highlights
- Bake every map at once: a texture set bakes in 27–40% less time than stock Blender baking one map at a time (2K, GPU).
- Region render: re-render part of the last render, 3.4× faster than a full re-render in Cycles (1.7× in EEVEE) for a fifth of the frame.
- Tension maps show stretch and compression about 8× faster than the Geometry Nodes workaround on a million-vertex mesh.
- Video generation: Seedance, Veo, Kling, MiniMax and Wan through fal, or Seedance on your BytePlus key, priced before you generate.
- The free Angelo Library, powered by ToonLab: models, texture sets, HDRIs and VFX, one click from the 3D view.

### New
- Video generation through fal: in Media Studio's Video tab, make clips from a prompt, a first and last frame, or reference images with Seedance, Veo 3.1, Kling 3.0 and O3, MiniMax H3 and Wan 3.0. The price shows before you generate.
- A finished clip plays in Angelo, goes into the Sequencer as one Undo step, or opens as a file.
- Seedance on BytePlus: your BytePlus ModelArk key, which already makes Seedream images, now also makes Seedance video. Model pickers name each model's provider and account, and video models show their price per second.
- TRELLIS 2 through fal: a textured 3D model from one image or several views, beside Tripo and Meshy in Media Studio's 3D tab.
- Camera to video: Make Video from This Shot renders the camera's first and last frames and opens them in the Video tab; Video from This Camera Move renders the move as a reference video. Both are in the Render menu, the View menu's Cameras submenu and the chat bar's + menu.
- Render jobs can write an animation as an MP4 (H.264) video beside its frames.
- The Angelo Library, powered by ToonLab: free models, texture sets, HDRIs and VFX. Search it from the 3D view and add an item to the scene in one click; the agent can search and import from it too.
- A render engine switcher in Director's top bar: EEVEE, Cycles Preview and Final, ready on the GPU on first use, and every engine an installed add-on adds.
- Installed engines such as V-Ray are set up and signed in from Angelo. The agent can render with them too, asking first, as it does for other add-on code.
- AI Render: a one-click styled render of the camera's view, with the model, the price and the paying account shown before you render.
- Drop a photo on the 3D view to make a 3D model standing where you dropped it, use it as a reference or a material, or add it as a picture. Photo to 3D model… in the chat bar's + menu does the same for a file you pick.
- Select Through, a button beside X-ray in the 3D viewport header: box, lasso and circle selection also select what is hidden behind other geometry, in Edit Mode, the paint vertex mask and Particle Edit. Clicking still picks what you see.
- Bake maps… in the chat bar's + menu bakes every PBR channel a material uses (base color, metallic, roughness, normal, emission, alpha, AO and height) from any node tree into a texture set, packed for Unreal, Unity or glTF, with UDIM tiles.
- Render region: drag a region over the last render and only that region renders again. The last render stays on screen meanwhile, its render passes outside the region are kept as they were (compositing runs again over the whole frame), and a stopped render puts the last one back.
- Tension maps: a new Tension modifier measures where a mesh stretches and compresses against its rest shape, and the 3D view shows it from blue to red. Tension map in the chat bar's + menu sets it up in one click.
- Viewport UV checker: a color grid, checker, texel density or UV stretch pattern over every mesh in the 3D view, without changing any material. Flipped UVs are hatched, and meshes without the UV map are marked.

### Improved
- The chat bar's + menu shows every feature at once: a two-column grid, groups that open as their own page, and a search field that finds any feature or item inside a group.
- The agent's plan tool states which fields each mode of an action takes, so a plan no longer loses a round to a refused field.

### Fixed
- While a script's approval card waits, the agent waits for your answer instead of ending its turn.
- A render that finished while the agent wrote its reply is no longer reported as still running.
- A request sent just before a crash or force quit is kept, with its Restore snapshot link.
- A ChatGPT plan past its weekly limit that is spending purchased credits is no longer shown as included in the plan.
- Live Web Preview no longer sticks at "Updating…".
- Media Studio's pictures show in their files' colours, no longer darker and more saturated.
- The Restore snapshot link fits its label in every language.
- The chat's live tool row keeps its last update when a reply ends.
- The agent's view of Angelo's window shows panels and headers while parallel-edit workers run.
- An agent preview render stopped at its time limit keeps the picture it made instead of saying it was still preparing the scene.
- The start-up screen clears as soon as the layout is ready.
- Tighter glTF URI checks on every glTF import.

## 1.0.7 — 2026-10-30
Based on Blender 5.2.2 LTS.

Angelo 1.0.7 links Angelo to game engines: edit a Godot asset and watch each change live in the Godot editor, or save models back into Unity and Unreal Engine projects. Chats stay with their file across save and reopen, a restore keeps you in your own file, and chat bugs are fixed.

### Highlights
- Godot live link: choose Edit in Angelo on a Godot asset, and every change you make in Angelo shows live in the Godot editor.
- Unity and Unreal Engine links: edit a project's model in Angelo, and saving writes it back for the engine to re-import.
- A chat stays with its file when you save, quit and reopen it.
- After a restore you keep working in your own file, and the first save asks before writing over it.

### New
- Godot live link (tested with Godot 4.7): add the Angelo Link plugin to a project from the File menu's Export or the chat bar's + menu (Add Angelo Link to a Godot Project…). The status bar and Director's top bar show while the link is live or lost.
- A .glb asset from Godot is edited in a working .blend inside the project's .angelo folder and written back when you save; a .blend asset is saved in place.
- Unity link (tested with Unity 6.5): the Angelo Link package adds Edit in Angelo to .blend, .glb and .fbx models. Saving in Angelo writes the model back with the options Unity itself uses, and Unity re-imports it.
- Unreal Engine link (tested with Unreal Engine 5.8): the Angelo Link plugin edits a .glb-sourced asset in Angelo; saving writes the .glb and the plugin re-imports it with the asset's own settings. It needs Unreal's Python Editor Script Plugin.
- Unreal Engine live preview (tested with Unreal Engine 5.8 on macOS): the Angelo Link Live plugin shows your edits on the asset's instances in the open Unreal Editor before you save. It is a source plugin you build yourself; Angelo doesn't install it or ship its binaries yet.
- Live Web Preview: hide the whole report card with the button beside its chevron, or press I. A small button brings it back and still shows when a new export arrives; your choice is kept across live updates and reloads.

### Improved
- Chat replies show Markdown tables as tables. A table too wide for the chat wraps its widest columns, or shows each row as a list, so no word is split.
- A tool row says what is happening: "Running Blender Python" while it runs, the past tense only once it ran, and a declined or queued step never reads as done.
- A script's approval says plainly that the agent will run Blender Python code, and asks you to review it first.
- Escape now ends typing in the chat box, so the next key goes to the editor under the pointer, such as Z for the shading pie.
- Solid view shows a material built from shader nodes in the colour its nodes give it, for the agent's materials, imports and scripts alike.
- When the agent's plan is rejected, the notice lists the problems, not a page of schema text.
- The agent can look up the parameters of every operator, however the operator is registered.
- The agent's job tool says which fields each kind of job takes, so it no longer sends a field a job refuses.
- The Restore confirmation is two short paragraphs.

### Fixed
- Saving, quitting and reopening a file made the chat that built it refuse every request with "The document changed". The chat now continues on the same file; a copy or a different file at the same path is still another document.
- After Restore snapshot or Undo restore, Save wrote into Angelo's private folder and the quit prompt offered a "recovered-…" file. The document is now your own file, marked unsaved.
- A new chat showed "Choose a model to start" even with an account connected and Default selected.
- After a relaunch, a chat could show text written for the model instead of its notice.
- The live web preview no longer ends Edit Mode after each pause: it waits while you edit, and Sculpt and the paint modes keep their mode.

## 1.0.6 — 2026-10-26
Based on Blender 5.2.2 LTS.

Angelo 1.0.6 brings parallel edit: on a capable machine, the agent can split a scene into parts that worker agents build at the same time, then merge them into your scene. It also poses hands, exports scenes for the web and welds imported glTF models with shape keys so they show no seams.

### Highlights
- Parallel edit: ask the agent to split a big scene, and workers build its parts at once, live in the Sessions panel, then merge them in.
- The agent poses hands: a natural closed fist, a curled finger or any hand pose, inside each joint's limits.
- Export for the web in one step: a compressed .glb for Three.js, with a live browser preview and web shaders.
- glTF/GLB models with shape keys added through Media Studio, Flow or the Library no longer show seams when a shape key moves.
- Media Studio models saved without a thumbnail get one in a later session, once the machine can render.

### New
- Parallel edit, on by default on Macs and PCs that can run it: the agent starts worker agents that each build one part of your scene in a file of its own, at the same time.
- The Sessions panel shows each worker live with its progress; open its tile to watch it or send it a message.
- Merging brings each finished part into your scene where it was built, or where the agent places its copies, as one Undo step. In Ask mode, a card shows first.
- When the agent's turn ends while workers still build, Angelo continues the chat once they have all finished, so their parts get merged.
- Settings, Workers at once: how many workers run together. On a machine below what parallel edit needs, Settings says what's missing.
- Media Studio has a Workflows tab of ready-made runs. The first, Character in parts, turns one character image or description into a parts sheet, a 3D model for each part and the assembled character, ready to finish in Angelo. Open it from the chat bar's + menu.
- Character in parts can fit each part to your character image (Fit parts to my image, when AI Enhance uses GPT-6.1 Sol on a ChatGPT subscription), so the parts land where your image shows them: typically about 1 cm off on our test characters.
- Export for the web in one step: a compressed .glb for Three.js, its size budget, and what won't carry over, each with its fix.
- Live browser preview: your scene in your own browser as Three.js draws it, updated after every change, yours or the agent's.
- Web shaders: give a material a toon, rim glow or hologram look, or your own GLSL file; the browser shows it live.
- Choose where the Sessions panel stands (left, top or bottom of the 3D view, under AI Providers in Preferences); its minimize button turns it into a round button at the top right that counts the workers and marks one waiting for your approval.
- Each chat keeps to the scene it works on. Show another scene and the chat pauses and says which scene it's waiting for; switch back and it continues. A voice session ends when you switch away from its scene.
- Work on hands in the chat bar's + menu: Angelo reads the selected rig's hands and gives them to the agent, with how hands bend, before it starts.
- The agent can check a hand rig for anatomy and weight problems, measure where fingers touch, and show each pose beside the rest pose.

### Improved
- Generation Flows start from the same ready-made templates as Media Studio's Workflows.
- Blender's glTF importer warns, in the status bar and the console, when a file with morph targets is imported with Merge Vertices off. Blender's import default is unchanged.
- A render job can write the scene's own image format, including multilayer OpenEXR, with the scene's shot names and frame step.
- The approval for an agent's render shows its estimated time, from earlier renders of the same scene on this device.
- When an agent's Cycles render ends, the agent learns the most memory it used.
- Angelo no longer passes Codex's own sub-agent instructions and tools to GPT models, so every request is smaller (about 8 KB, roughly 2,000 tokens, on GPT-6.1 Sol's first request).
- When a worker stops (its file was replaced, the lead's document changed, or its background Angelo stopped running), its chat says why, stops its model request, and gives back any message it hadn't sent yet.
- A chat paused on another scene no longer holds up the edits of the chat on the scene you're looking at.
- Restoring a checkpoint brings each chat back to its own scene, even if scenes were renamed or added since.
- The lead's tile in the Sessions panel keeps its picture while you look at another scene, and shows the scene camera or your view only when the model fills the frame; otherwise it frames the model.
- The chat box's hint wraps across lines, including Arabic text and Chinese and Japanese line breaking. In very narrow fields, long hints are shortened.
- Parallel edit starts sooner and takes fewer steps: the lead learns when workers finish and merges their parts in the same step.
- The lead's window no longer freezes for seconds when a view first shows new materials: their shaders compile in the background.
- A part's size now counts the point and curve radius that Geometry Nodes gives it.

### Fixed
- Auto Save didn't write while Angelo's chat or panels were open, so work between agent requests had no recovery file. It now saves on schedule, and still waits while a tool such as Move or a sculpt stroke is in progress.
- AI Enhance waits out a busy provider instead of failing.
- Media Studio models saved to the Asset Browser library without a thumbnail, on machines where the background render couldn't use the GPU, get their thumbnail in a later session once the machine can render.
- Imported glTF/GLB models with shape keys no longer show seams when a shape key moves, when you add them through Media Studio, Flow, the Library or the team library: Angelo welds their split seam vertices.
- The agent can edit a full character's armature again; every change to a rig with long finger chains was refused.
- A long error or refusal reason the agent reads is shortened at a word boundary, so it never ends in half a file path.
- On macOS and Linux, apps working on a .blend without Angelo's window (headless MCP) can now apply staged programs and recipes, each as one Undo step, and Angelo reports unsaved changes correctly after their edits are saved.
- An agent's render or texture bake always stops at its time budget, even while the interface is held up or Cycles is still preparing the scene on the GPU.
- Cancelling a Cycles GPU render on a Mac works while it is still building the scene (BVH).
- A render's finished frames are no longer removed when Angelo can't read its hidden render folder for a moment (a disk or permission error); they are kept and published at the next start.
- Media Studio's Blender asset library no longer deletes a model's .blend copy when it can't read the library's records.
- The usage meter keeps your per-chat history: a long history is trimmed to the newest chats instead of being ignored and then replaced.
- A complete OpenEXR frame with a very large header is no longer treated as unfinished.
- Your chat list, job history and saved connections are no longer replaced when their file can't be read; it is kept beside it and read back, and the chat list also lists every chat on disk.
- The agent keeps sight of what an edit did to the World, motion and shared data in long conversations, instead of losing those facts when older results are shortened.
- Angelo never stumbles over a window that is still opening or closing: its panels, cards and timers wait for it instead of failing or acting on it.
- An approved script that opens, reverts or resets the file no longer crashes a headless MCP session (macOS and Linux): the script stops with a clear message, the session's own file is loaded again with nothing of that run saved, and the script adds no Undo step.
- The 1.0.5 notes now say that headless MCP works on macOS and Linux only for now, and that an approved script or one of your add-ons can still write the .blend Angelo opens, since only Angelo's own edits go to a new file.
- An internal failure in a typed program while it is only being prepared no longer ends the agent's turn: it comes back as a correctable refusal naming the operation and saying nothing changed. A material given after a Boolean that adds a slot is refused clearly before anything changes.
- The agent was told the wrong size for curves, outline text and lattices: a thin curve read about 2 m wide, and a lattice read 0. Sizes now come from the geometry Angelo shows.
- Geometry Nodes instancers and collection instances told the agent the wrong size (0, or a padded box around a curve); sizes now include what the instances show.
- Agent file tools can no longer read or list Angelo's private data (settings, account profiles, checkpoint scene maps, background-process folders), even when a project folder sits inside them; such a project gets no file tools.
- A material swap on copies the agent placed is either applied everywhere it shows or refused by name; it no longer silently fails on collection instances. In this version, swaps on parts with Geometry Nodes, instancing, drivers, curves or text are refused.

### Known issues
- The first time a view shows one object with many new materials, or a new world, the window can still pause briefly while their shaders are set up. More of this moves to the background in 1.1.

## 1.0.5 — 2026-10-23
Based on Blender 5.2.2 LTS.

Angelo 1.0.5 puts Media Studio and Generation Flows one click away, lets you drag Media Studio's work into Blender's editors, opens your .blend files to external AI apps without Angelo's window on macOS and Linux, and stops trusting the compromised emSign certificates.

### Highlights
- Drag Media Studio's models and images into the 3D view, the Outliner, node editors, Generation Flows or the chat.
- On macOS and Linux, external AI apps connected over MCP can open and edit a .blend without Angelo's window, saving each edit as a new file.
- Media Studio and Generation Flows are one click away: the chat bar's + menu, Studio and Flows in Director, and the welcome.
- Ready-made Generation Flows to start from (image to 3D, image to reference to 3D), and chat suggestions for images and 3D.
- Angelo starts 2.1× faster than 1.0.4 in the background and in about 40% less time with a window, close to stock Blender.

### New
- Drag Media Studio's models and images into the 3D view, the Outliner, Properties, the Image Editor, node editors, Generation Flows or the chat; every drop also has a menu item, such as Add to Scene, Apply to Selected and Add to Chat.
- On macOS and Linux, external AI apps connected over MCP can now open a .blend without Angelo's window: they read the scene and make Angelo's bounded edits, each saved to a new file beside yours. It follows the “Allow apps on this computer to reach Angelo” switch and your organization's policies.
- Headless MCP sessions use your Angelo preferences read-only: your add-ons, extensions, script folders and GPU device, as in the window. Angelo works on a copy beside your file; in a read-only folder it can't save edits. An approved script or one of your add-ons can still write the file.
- An external AI app can run a script file you choose to always allow while it's unchanged: Angelo reads the file itself and asks again if it changes. The same approval lets that file run when the app opens a .blend without Angelo's window.

### Improved
- The chat bar's + menu groups the base meshes in a list that stays closed until you open it, and remembers your choice.
- Rendered looks finish as soon as their render ends instead of waiting for the next job check, up to 0.25 s sooner per look.
- A new chat shows its usage meter as soon as a connection is chosen, including your plan's usage window.
- The chat's welcome cards sit in the middle of the chat.
- In Manual mode, Media Studio and Generation Flows have their own tabs after Director, each a single editor with no stock header, sidebar or toolbar.
- The Asset Browser and the Object Mode Asset Shelf open Media Studio and Generation Flows, and say when they are empty.
- Step names that Angelo gives a Generation Flow appear in your interface language; names you type stay as you typed them.
- Generation Flows' nodes use Angelo's card style; every other node editor keeps Blender's look.
- Every base mesh in the chat bar's + menu shows its own picture.
- In Object Mode, Angelo's Asset Shelf starts collapsed to its tabs; its chevron button opens and closes it, and Angelo remembers your choice.
- Media Studio's models and images are in Blender's Asset Browser and asset shelves under Angelo Media Studio and drag into a scene like any asset. The library keeps compressed model copies (about 40% of each model); Media Studio shows their size and can turn the library off or free up the space.
- Start-up times were measured on an M4 Pro Mac as medians of 5 launches, against Angelo 1.0.4 and stock Blender 5.2.2.

### Fixed
- When the agent assigns a material to several objects at once, every one of them now takes the new material.
- When one of the agent's steps fails its own check and changes nothing, the agent now gets its own chance to correct it, even after earlier plans were sent back, instead of ending the turn with nothing built.
- If a reply from the bundled Codex agent keeps streaming without finishing, Angelo now stops it within 10 minutes and, if nothing was changed yet, asks again once, instead of waiting up to 30 minutes.
- While the chat is hidden, Angelo moves to the 3D view's corner as soon as you switch tabs, change an editor, load a file or switch modes.
- In Manual mode, showing the chat now works at larger interface scales, such as UI scale 2, and with wider editor borders.
- In Manual mode, hiding the chat gives its room back to your 3D view.
- Blender's Quick Setup form no longer appears in an Angelo window, however Angelo is started.
- The setup card's language list no longer shows the card's controls through it.
- The start panel appears in your interface language.
- When Angelo starts, Blender's default layout no longer shows before Angelo's own.
- After you switch to the Angelo Light or Dark look in Preferences, the chat's cards keep their text.
- The model list opens above the chat's message box instead of covering it.
- Adding a base mesh from the + menu no longer shows a timing in the chat.
- Base mesh names in the + menu are spelled correctly.
- Angelo no longer crashes when an asset library changes while its previews are still loading.
- The Asset Browser's online access card, its All Libraries and Built-In entries and its offline notice appear in your interface language.
- A new, empty chat no longer warns that the document changed when you open a file.
- Angelo and its bundled Codex agent no longer trust emSign ECC Root CA - G3 or the eight eMudhra intermediate certificates whose private keys became public in October 2026, so no one on your network can use them to pose as Angelo's servers or to intercept their connections to your AI providers.
- Claude Sonnet 5.5's cache reads now cost $0.10 per million tokens in Angelo's cost figures, as Anthropic lists them, instead of twice that.

### For IT administrators
- Angelo's bundled root certificates are updated (certifi 2026.10.19, pip 26.2.2; GHSA-6q48-6c7w-9gw2), and the bundled Codex agent is rebuilt with them (webpki-roots 1.0.10, rustls-webpki 0.103.16).
- Angelo refuses certificate chains through the compromised eMudhra keys even when the operating system's certificate store or an ExtraCACertificates root would accept them. Updates were never affected: Angelo verifies its own signature on every update.
- On Windows, two helpers OpenAI ships with Codex still contain emSign ECC Root CA - G3: one makes no TLS connection when Codex runs it; the other sends only setup metrics, when Codex's usage analytics are on, without credentials or content. Both go when Angelo moves to stable Codex 0.164 or later.
- Claude Code, which you install separately, uses its own certificate store; this update doesn't change it.

## 1.0.4 — 2026-10-22
Based on Blender 5.2.2 LTS.

Angelo 1.0.4 keeps Blender's menus in Director, keeps an animation render's finished frames through a crash, shows what each chat uses, and renders on your GPU on every path.

### Highlights
- Director keeps Blender's menus, and the Chat button works in both modes; while the chat is hidden, Angelo waits in the 3D view's corner.
- An animation render job keeps every finished frame through a quit, crash or full disk, and offers to render only the missing frames.
- A meter at the top of the chat shows its tokens, the share that was cached, and an estimated cost or your plan's limit use.
- Cycles renders on your GPU from the first render on every path, background renders included; each render's card shows the device it used.

### Improved
- While the agent works, the chat shows what it is doing, for how long and how many tokens it has used, and says when the model has gone quiet.
- The welcome screen calls the second mode Manual and marks the mode you are in.
- In scenes with many objects, an object the agent has looked up stays editable in later steps, and new copies take the next free number instead of being refused.
- The agent can now look at OpenEXR images in the PIZ, PXR24, B44, B44A, DWAA, DWAB and HTJ2K codecs, and at tiled images.
- Mantaflow smoke, fire and liquid bakes that the agent starts run as background jobs, with progress and a Stop that works.
- On a Mac, Angelo keeps the computer awake while a background job runs, and lets you know when a job of a minute or more ends.

### Fixed
- The chat and Angelo's other panels scroll in your system's scroll direction, as Blender's own views do, and no longer scroll twice as far on high-resolution displays.
- In the chat's message box, the cursor, selections and clicks land on the characters as drawn, including accented, Japanese and emoji text.
- Animation render jobs saved as OpenEXR publish their frames again.

### Known issues
- When the agent assigns a material to several objects at once, the extra objects can keep their old look even though the agent reports its checks passed. This was already the case in 1.0.3; a fix is coming in a 1.0.4 update.

## 1.0.3 — 2026-10-21
Based on Blender 5.2.2 LTS.

Angelo 1.0.3 improves how the agent works in Blender, makes saving safer, and carries fixes from upstream Blender.

### Highlights
- Claude now works from Angelo's own instructions. In our timed tests it cost less, completed more test scenes and was no slower.
- Claude and coding tools that use Angelo over MCP now know Blender 5.2's current Python API, so their scripts avoid removed names.
- Saving a .blend file can no longer overwrite another file through a symbolic link left at its temporary file name.
- Fixes from the upcoming Blender 5.2.3 and 5.3, including crashes in texture painting, Cycles, Geometry Nodes and rendering.
- Scripts that add F-curve modifiers, drivers or driver variables, or bake F-curves, now update the scene at once.

### Improved
- Director and Manual now switch with Ctrl+Option+M, from any editor.
- The Chat button in the top bar now has a label, and a one-time hint under it shows how to show and hide the chat.
- In our tests, when the agent builds a sky, the Sky Texture's sun now lines up with the scene's sunlight.
- Claude knows how to start a render or another background job without looking it up first, as Codex already did.
- Claude and Codex read the same Blender facts, including how the Sky Texture's sun is aimed and how its single- and multiple-scattering skies differ.
- Coding tools that use Angelo over MCP also get these Blender facts.
- Media Studio's Prompt Editor sends only its own text to the model, never the chat agent's instructions.

## 1.0.2 — 2026-10-20
Based on Blender 5.2.2 LTS.

Angelo 1.0.2 connects Claude Code and Codex to Angelo over MCP, and renders on your GPU by default.

### Highlights
- Claude Code and Codex can now use Angelo over MCP: connect them under AI Providers in Preferences.
- Cycles now renders on your GPU by default (Metal on Apple silicon), also when a script or the agent starts a render.
- Start a character from one of 21 base meshes: press + in the chat and pick a head or body.
- On a first launch the chat no longer ignores clicks while the welcome screen or a notice card is open.
- Show or hide the chat from the top bar, or with Ctrl+Option+N.

## 1.0.1 — 2026-10-20
Based on Blender 5.2.2 LTS.

Angelo 1.0.1 updates Angelo's legal notices. Nothing changes in how Angelo works.

### Highlights
- Hyperbond Studio Pte. Ltd. is now named as Angelo's copyright holder, in About and the notices.
- Angelo's trademark policy is final.

## 1.0.0 — 2026-10-19
Based on Blender 5.2.2 LTS.

Angelo 1.0 is the first release: Blender with an AI assistant built in. Describe what you want, see the change as a preview, and approve it. Everything stays undoable, and all of Blender is still there.

### Highlights
- Ask in plain words. Angelo shows each change as a preview you approve, and one Undo takes it back.
- Use the AI you already have: connect Claude or ChatGPT in one click, or bring your own API key.
- Director mode keeps the 3D view and the chat in front. All of Blender is one click away.
- Angelo Teams: sign in with your organization, use the team's AI without handling keys, and share a library.
- Generate images and 3D models in Media Studio, and chain the steps in Generation Flows.

### New
- Angelo runs on Macs with Apple silicon and on 64-bit Windows, with all of Blender 5.2.2 LTS: Cycles, Eevee, physics, video, USD, Alembic and the usual import and export formats.
- Requires macOS 26 or later.
- A welcome screen on first launch shows the two ways to work, Director and the standard editor, and how to switch. Open it again from the Help menu.
- Connect Claude or ChatGPT from the empty chat. ChatGPT needs nothing installed: Angelo includes its Codex runtime. Claude Code is found on your computer. Angelo signs you in through your browser and picks a model for you.
- Or use an API key for Claude, OpenAI, Grok, MiniMax or Kimi. Keys are kept in your computer's secure storage: the Keychain on a Mac, Credential Manager on Windows.
- Claude Opus 5.5, GPT-6 Astra and GPT-6.1 Sol are the launch models.
- Choose how much Angelo does on its own: by default it approves small checked edits automatically; it can also ask before every change, or only look and talk. Chats from earlier builds switch to the new default once. Scripts ask first unless you choose Always allow scripts.
- Angelo works across Blender: modeling, modifiers, materials and node trees, sculpting, cameras and lights, keyframes, the NLA editor, markers, bones, constraints and particles.
- Angelo can look at the 3D view while it works, to check that a change came out as you asked.
- Checkpoints save your scene before larger changes, and you can return to any of them.
- Angelo keeps a short brief of what you are working on, so a long task or a reopened project picks up where it left off.
- Media Studio makes images and 3D models with your own Gemini, Tripo, Meshy or Seedream key. Generation Flows chain those steps in a node tree, with one approval for each run.
- Angelo Teams: sign in with your organization's account and use the team's AI without handling keys. The status bar shows your account, your usage and your signed-in computers.
- A team library: search your team's shared media and worlds, bring assets into a scene and save models back.
- Coding tools on your computer can read your open scene through the angelo command, after you turn it on in Preferences. It is off by default and can only read.
- Angelo keeps itself up to date: a new version downloads in the background, and Restart to Update installs it and opens your file again. It never restarts while the agent or a render is working.
- If Angelo quits unexpectedly, the next launch says so and shows exactly what a crash report contains: technical details only, never your scenes, prompts, chats, files or keys.
- What's New appears once after an update and is always in the Help menu.
- Angelo speaks 21 languages, including Arabic from right to left. Choose yours on first launch or in Preferences; Blender's menus and panels follow it too.

### For IT administrators
- Managed settings, through a macOS configuration profile or Windows Group Policy, can require team sign-in, limit personal AI connections and command-line access, require Ask before changes, turn script auto-approval, voice and collaborators off, name a contact and trust your TLS inspection root.
- RequireAskForEdits makes every chat ask before changes but still allows Trust scripts for this chat; add AllowAutoApproval false to have every script reviewed too.
- DisableUpdateCheck turns update checks and downloads off, UpdateFeedURL points them at your own copy of the signed update file, and DisableCrashReporting turns crash reports off.
- The Windows installer installs Angelo for the current user, with no administrator prompt. Install it for all users with msiexec ALLUSERS=1; that installation then gets its updates from you.

### Known issues
- Translations other than English are machine-made and still being reviewed by native speakers, so some wording may change.
- Crash reports can't be sent from the app yet. Save the report from the crash dialog and attach it on the website's Report a bug page.
