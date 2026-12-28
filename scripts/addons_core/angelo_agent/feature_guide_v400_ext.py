# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 extended feature guides (CAD/BIM Remodel+Sync & Low-LoD SubD Cages). Model-visible English. No Blender."""

from .feature_guide_types import H, Guide

V400_EXT_GUIDES = (
    Guide(
        "cad_bim_remodel",
        "Agentic CAD/BIM/Revit Remodeling & 3-Way Revision Sync",
        "Remodel sloppy architect Revit/BIM/IFC/CAD exports cleanly once and sync future architect revisions without "
        "losing remodeled work across macOS, Windows, and Linux: welds B-Rep shells, cuts IFC openings, preserves "
        "local origins and Revit Element IDs/Family Types, diagnoses tri-soup/z-fighting/baked origins, dissolves "
        "coplanar CAD triangles while keeping materials/sharps/UVs, resolves coplanar wall/slab z-fighting, runs "
        "transform-invariant PCA family auto-instancing, projects gravity-aligned 1 m architectural UVs, rebuilds "
        "sloppy windows/curtain walls/doors/walls/slabs/columns into clean quad archviz geometry, and performs 3-way "
        "override-preserving Rev 1 -> Rev 2 sync (preserving unchanged/moved remodeled meshes, archiving geometry-changed "
        "remodels, auto-instancing added families, and quarantining deleted elements). Also pairs with Mars HYBRID-SOLID "
        "(unified OCCT B-Rep / Manifold CSG / watertight smooth_union SDF solid algebra), FORGE-JIT mesh kernels "
        "(gear_mesh, lathe_mesh, arch_mesh, tube_mesh), and SILICON-ORACLE <1ms grounding/clearance checks.",
        "Chat bar §1 > Model > CAD & Architecture Studio (Remodel tab); F3 > CAD & Architecture Studio.",
        "angelo_scene_program operation cad_bim_remodel_ops with operation DIAGNOSE|CLEAN_PLANAR|RESOLVE_ZFIGHTING|"
        "AUTO_INSTANCE|METRIC_UV|REBUILD_ARCHITECTURAL|REGISTER_BASELINE|INSPECT_REVISION_DIFF|APPLY_REVISION_SYNC|"
        "CLEAR_DIFF_OVERLAY. Always call REGISTER_BASELINE on raw imported Rev 1 before remodeling; call "
        "INSPECT_REVISION_DIFF (read-only when show_overlay=False) and APPLY_REVISION_SYNC when architect Rev 2 arrives. "
        "Pair with arch_ifc_io (up to 512 MiB IFC), asset_import(profile='ARCH_ASSEMBLY'), cad_import_ops(preserve_assembly=True), "
        "and Mars HYBRID-SOLID / FORGE-JIT APVM verbs (sdf_*, smooth_union, gear_mesh, lathe_mesh, arch_mesh, tube_mesh).",
        paths=(("Model", "CAD & Architecture Studio"),),
        examples=(
            {
                "operation": {
                    "kind": "cad_bim_remodel_ops",
                    "target": H,
                    "parameters": {"operation": "DIAGNOSE"},
                }
            },
            {
                "operation": {
                    "kind": "cad_bim_remodel_ops",
                    "target": H,
                    "parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": "rev2.ifc", "dry_run": True},
                }
            },
        ),
        menu=("arch_cad",),
        doc="cad_bim_remodel",
        heading="CAD/BIM/Revit Remodeling & 3-Way Revision Sync",
        requires=("angelo.arch_cad_card",),
        suggest="The person wants to remodel or clean up Revit, BIM, IFC, DXF, STEP, or CAD architect assets, "
                "auto-instance repeated architectural families, fix z-fighting, sync an updated architect revision, "
                "or author hybrid OCCT/Manifold/smooth-SDF CAD solids (HYBRID-SOLID, FORGE-JIT).",
    ),
    Guide(
        "subd_cage",
        "Low-LoD SubD Control Cages & Bought-Asset Topology Cleanup",
        "Turn sloppy, over-dense bought or AI-generated assets into clean low-LoD quad control cages with proper edge "
        "loops, holding loops, bevel weights/creases, and render-time GPU Subdivision across macOS, Windows, and Linux: "
        "audits curved-region N-gons/triangles, vertex valence poles (3/5/6+ curved hotspots), non-planar quad warp, "
        "coplanar waste, unsupported sharp edges, bevel clamp collapse, live C++ GPU SubD status, and two-sided "
        "Hausdorff fidelity; reconstructs cages via Reverse-SubD (guarded UNSUBDIV) or native C++ quad retopology "
        "(with optional baked-bevel removal); inserts symmetric twin holding loops; writes Blender 5.3 crease_edge and "
        "bevel_weight_edge attributes; and keeps SUBSURF(levels=0, render_levels=2) last in stack for GPU SubD. "
        "Also integrates Mars acceleration: FORGE-JIT bytecode APVM + 7 mesh kernels, CHRONOS streaming/DAG, "
        "SILICON-ORACLE <1ms BVH grounding/clearance/camera audit, ZERO-COPY/BIFROST SHM+delta SSG, GRAMMAR-VAULT "
        "verified macros, INVERSE-APVM GLB decompilation, HYDRA-TREE COW tournaments, and SPECULATIVE-3D drafts.",
        "Chat bar §1 > Model > Scene Groups, Primitives & Splines (SubD & Low-LoD Cage section); F3 > Pro Scene.",
        "angelo_scene_program operation subd_cage_ops with operation AUDIT|RECONSTRUCT_CAGE|ADD_HOLDING_LOOPS|"
        "SET_CREASE|SET_BEVEL_WEIGHT|FLOW_CONNECT|CONVERT_BAKED_BEVEL. Start with read-only AUDIT; use RECONSTRUCT_CAGE "
        "to convert dense/sloppy bought assets into clean low-LoD SubD cages; also use mesh_remesh(mode='RETOPOLOGY'), "
        "mesh_loop_cut(cuts=2, offset=0.8), mesh_profile(subd_caps=True), and Mars APVM script/zones/variants "
        "(FORGE-JIT, CHRONOS, SILICON-ORACLE, GRAMMAR-VAULT vault_use, INVERSE-APVM decompile_glb_to_apvm, BIFROST).",
        paths=(("Model", "Scene Groups, Primitives & Splines"),),
        examples=(
            {
                "operation": {
                    "kind": "subd_cage_ops",
                    "target": H,
                    "parameters": {"operation": "AUDIT"},
                }
            },
            {
                "operation": {
                    "kind": "subd_cage_ops",
                    "target": H,
                    "parameters": {"operation": "RECONSTRUCT_CAGE", "target_faces": 1500, "edge_support": "BEVEL_WEIGHT", "dry_run": True},
                }
            },
        ),
        menu=("pro_scene",),
        doc="subd_cage",
        heading="Low-LoD SubD Control Cages & Bought-Asset Cleanup",
        requires=("angelo.pro_scene_card",),
        suggest="The person wants clean low-LoD SubD control cages, edge loops, holding loops, bevel weights/creases, "
                "reverse-SubD, topology auditing, bought/AI asset cleanup, or Mars acceleration (FORGE-JIT, CHRONOS, "
                "SILICON-ORACLE, ZERO-COPY, BIFROST, GRAMMAR-VAULT, INVERSE-APVM, HYDRA-TREE, SPECULATIVE-3D).",
    ),
    Guide(
        "vfx_shot_studio",
        "VFX Shot Studio (OCIO/ACES, STMap/Overscan, LookDev Rig, Shadow Catcher Pro, Nuke/Fusion & Dailies)",
        "Cross-platform native VFX production suite across macOS, Windows, and Linux: OCIO/ACES 1.3 & 2.0 color "
        "audit/auto-fix, ARRI LogC4/LogC3, Sony S-Log3, REDLog3G10, Canon Log 2 & Apple Log plate ingest with .cube "
        "LUT/ASC CDL & Macbeth 24 linear calibration; native camera overscan, Brown-Conrady lens-grid calibration, "
        "paired 32-bit float OpenEXR undistort/redistort STMaps & Nuke/Houdini/Maya/AE camera export; calibrated "
        "LookDev reference rig (18% grey, mirror/rough chrome, Macbeth 24), turntable wedge & clipped-HDRI sun "
        "unclipper; Shadow Catcher Pro (zero background brightening), sampled plate grain match & optical light wrap; "
        "declarative VFX View Layers/holdouts/indirect-only/light-linking, multi-layer EXR AOV presets, beauty-parity "
        "validation & 1-click Nuke .nk / Fusion .comp / Blender Compositor rebuild scripts; 2.5D feathered camera "
        "projection, temporal-median clean-plate extractor, 3DGS set extension, OTIO/EDL shot ingest, bitmap VFX "
        "slate/burn-in dailies, Kitsu/AYON/ShotGrid manifest & VFX VRAM preflight; paired with Mars AETHER-TRACE "
        "fast 2-8 spp adaptive GPU Cycles agent preview (preserving bit-exact F12 Cycles parity) and DIFF-LOOKDEV "
        "closed-loop lighting mood sweeps, Principled BRDF fit_mat, and analytic auto_camera framing.",
        "Chat bar §1 (VFX tab), Chat bar §2 (VFX Layers tab), Chat bar §3 (VFX Pipeline tab), or Ctrl+Shift+K / F3 > Light Mixer & Camera, Takes & Render Queue, or Pipeline, USD & VFX.",
        "angelo_scene_program operation vfx_shot_ops (31 operations: HELP, INSPECT, AUDIT_COLOR, FIX_COLOR, "
        "SET_OCIO_PROFILE, INGEST_PLATE, CALIBRATE_MACBETH, SET_OVERSCAN, CLEAR_OVERSCAN, SOLVE_LENS_GRID, "
        "GENERATE_STMAPS, VERIFY_STMAP_ROUNDTRIP, EXPORT_VFX_CAMERA, SPAWN_LOOKDEV_RIG, REMOVE_LOOKDEV_RIG, "
        "BUILD_LOOKDEV_WEDGE, UNCLIP_HDRI, SETUP_SHADOW_CATCHER_PRO, MATCH_PLATE_GRAIN, TUNE_INTEGRATION, "
        "MANAGE_LAYERS, APPLY_AOV_PRESET, VALIDATE_AOVS, EXPORT_COMP_SCRIPT, SETUP_PROJECTION, BAKE_PROJECTION, "
        "EXTRACT_CLEAN_PLATE, SETUP_GSPLAT_SET_EXT, INGEST_TIMELINE, EXPORT_DAILIES, PREFLIGHT_VFX_QUEUE); "
        "hosted across light_mixer_card (VFX tab), takes_card (VFX_LAYERS tab), and v30_pipeline_card (VFX_PIPE tab). "
        "Mars AETHER-TRACE accelerates angelo_view previews while keeping F12/RENDER_STILL bit-exact; DIFF-LOOKDEV offers auto_camera/fit_mat/mood sweeps.",
        paths=(
            ("Render", "Light Mixer & Camera"),
            ("Render", "Takes & Render Queue"),
            ("Render", "Pipeline, USD & Deep EXR"),
        ),
        examples=(
            {
                "operation": {
                    "kind": "vfx_shot_ops",
                    "target": H,
                    "parameters": {"operation": "AUDIT_COLOR"},
                }
            },
            {
                "operation": {
                    "kind": "vfx_shot_ops",
                    "target": H,
                    "parameters": {"operation": "SETUP_SHADOW_CATCHER_PRO"},
                }
            },
        ),
        menu=("light_mixer", "takes", "v30_pipeline"),
        doc="vfx_shot_studio",
        heading="VFX Shot Studio",
        requires=("angelo.light_mixer_card", "angelo.takes_card", "angelo.v30_pipeline_card"),
        suggest="The person works on VFX shots, OCIO/ACES color management, camera overscan or lens STMaps, LookDev "
                "chrome/grey balls or HDRI unclipping, Shadow Catcher plate integration, film grain matching, multi-layer "
                "EXR AOVs, Foundry Nuke .nk or Fusion .comp scripts, 2.5D camera projection, clean plates, OTIO/EDL "
                "timelines, VFX dailies, or Mars AETHER-TRACE fast previews & DIFF-LOOKDEV auto framing/lighting/BRDF fit.",
    ),
    Guide(
        "crowd_studio",
        "Procedural Crowd Studio (Formations, Sidewalks & GPU RVO2)",
        "Native cross-platform Blender 5.3 Geometry Nodes instanced crowd system (zero Python per-frame handlers, "
        "up to 10,000 agents / 2,000 GPU RVO2 agents on Metal/CUDA/HIP/oneAPI/C++17): supports 10 formation & "
        "behavior modes (AUDIENCE with Focus look-at, CIRCLE equal-area ring/arc, FOLLOW_CURVE, 1-click SIDEWALK "
        "extraction from roads_facades_ops networks, MARCH phalanx, STADIUM stepped bleachers, SURFACE Poisson-disk, "
        "WEIGHT_PAINT mask, GROUPS social clusters, and obstacle-aware RVO2_SIM with Dijkstra flow fields); built-in "
        "articulated 2-bone IK foot-locked human actors (zero bloat, 6 builds/headwear, 5 clips, 3 LOD tiers) or "
        "custom rigged character collections; Instancer-attribute Teams/wardrobe/skin variation; camera frustum "
        "culling & 3-tier distance LOD; keyed per-agent OVERRIDE_INSTANCE (swap/rotate/scale/hide surviving rebuilds); "
        "single-Undo REALIZE; and engine-ready EXPORT_CROWD (crowd.json, agents.csv, binary tracks.bin, actor .glb "
        "with UV2 + EXR VAT + Unreal/Unity/Godot/Three.js shaders). Pairs with Mars MYCELIUM parallel spatial zones, "
        "SILVA-GPU obstacle-avoiding TreeGen groves & climbing vines, and AUTO-SETTLE rigid stacking & XPBD cloth drape.",
        "Chat bar §1 > Model > Scene Groups, Primitives & Splines (Procedural Crowds); View > Angelo > Model > Procedural Crowds; F3.",
        "angelo_scene_program operation crowd_studio_ops with operation INSPECT|CREATE_CROWD|UPDATE_CROWD|"
        "SIMULATE_RVO|OVERRIDE_INSTANCE|BAKE_ANIMATION_BANK|EXPORT_CROWD|REALIZE|REMOVE. "
        "Use CREATE_CROWD with formation AUDIENCE|CIRCLE|FOLLOW_CURVE|SIDEWALK|MARCH|STADIUM|SURFACE|WEIGHT_PAINT|"
        "GROUPS|RVO2_SIM (built-in 2-bone IK actors by default or pass actors='<Collection>'). Use UPDATE_CROWD for "
        "partial updates (omitted keys stay unchanged; LOOK-only edits skip layout/sim). Use OVERRIDE_INSTANCE by "
        "agent_id or at_location to swap/rotate/scale/hide individual extras. Use EXPORT_CROWD for glTF+VAT+tracks.bin. "
        "Pair with Mars MYCELIUM zones, SILVA-GPU grove/vine, and AUTO-SETTLE settle_objects (GROUND/STACK/DRAPE).",
        paths=(("Model", "Scene Groups, Primitives & Splines"),),
        examples=(
            {
                "operation": {
                    "kind": "crowd_studio_ops",
                    "target": H,
                    "parameters": {
                        "operation": "CREATE_CROWD",
                        "formation": "SIDEWALK",
                        "path": "Angelo_Road_Network",
                        "count": 120,
                        "palette": "CASUAL",
                    },
                }
            },
            {
                "operation": {
                    "kind": "crowd_studio_ops",
                    "target": H,
                    "parameters": {
                        "operation": "CREATE_CROWD",
                        "formation": "RVO2_SIM",
                        "surface": "PlazaTerrain",
                        "obstacles": "PlazaObstacles",
                        "count": 100,
                        "frame_start": 1,
                        "frame_end": 120,
                    },
                }
            },
        ),
        menu=("pro_scene",),
        doc="crowd_studio",
        heading="Procedural Crowd Studio",
        requires=("angelo.pro_scene_card",),
        suggest="The person asks about populating a city, street, sidewalk, concert, stadium, plaza, or environment "
                "with animated 3D people, pedestrians, extras, audiences, marching formations, boids/RVO2 crowd "
                "simulation, Mars MYCELIUM multi-zone scenes, SILVA-GPU groves/vines, AUTO-SETTLE stacking/draping, "
                "or exporting animated crowds to Unreal/Unity/Godot/Three.js.",
    ),
    Guide(
        "painterly_studio",
        "3D Painterly Brushstroke & Watercolor/Gouache/Oil Studio",
        "Relightable 3D surface-anchored brushstroke lookdev studio (Rest-Bound Stroke Shell, zero external weights, "
        "exact EEVEE 5.3 & Cycles parity across macOS/Windows/Linux): turns clay, sculpted, rigged, or UV-less meshes "
        "into multi-pass 3-point curved brush ribbons (wide base, gap fill, noise-shaped lichen, damp-ledge moss, "
        "cavity/convex tonal dabs, pale grain flecks, standing foliage cards) with a shared 16-tile procedural bristle "
        "atlas, clustered silhouette overhangs, self-validating barycentric + rest_position deformation skinning, "
        "opaque depth-tinted painterly water (GN raycast depth + 2-phase warped Voronoi caustics + flow reflections), "
        "terminal Blender 5.3 Paper & Dry-Brush Silhouette compositor effect, C Simple Expression noon-to-sunset "
        "relighting (angelo_painterly_tod), and instant GLB REALIZED_CARDS / UV_TEXTURE export.",
        "Chat bar §1 > Create > Render > Anime & Stylized (Painterly tab); Material Properties > Surface Effects > 3D Painterly Brushstrokes; F3.",
        "angelo_scene_program operation painterly_studio_ops with operation INSPECT|ESTIMATE|APPLY_LOOK|PAINT_PASSES|"
        "SET_FLOW|PAINT_WATER|RELIGHT|SET_PAPER|REBIND|BAKE_EXPORT|REMOVE. Use APPLY_LOOK with style "
        "GOUACHE|WATERCOLOR|OIL_IMPASTO|DRY_BRUSH|INK_WASH, passes [BASE,FILL,LICHEN,MOSS,DABS,FLECKS,FOLIAGE], "
        "optional water_objects + terrain_object + flow_curves, and lighting_mode PAINTED (exact EEVEE/Cycles parity) "
        "or SCENE_LIT. Call RELIGHT(time_of_day=0..1, animate={frame_start,frame_end}) to relight identical strokes "
        "from noon to sunset with automatic sky-tinted paper; SET_PAPER to tune tooth/fray; BAKE_EXPORT for game-ready "
        "REALIZED_CARDS GLB or UV_TEXTURE PNG.",
        paths=(("Create", "Render", "Anime & Stylized"),),
        examples=(
            {
                "operation": {
                    "kind": "painterly_studio_ops",
                    "target": H,
                    "parameters": {
                        "operation": "APPLY_LOOK",
                        "target_object": "Rock",
                        "style": "GOUACHE",
                        "passes": ["BASE", "FILL", "LICHEN", "MOSS", "DABS", "FLECKS"],
                        "time_of_day": 0.0,
                    },
                }
            },
            {
                "operation": {
                    "kind": "painterly_studio_ops",
                    "target": H,
                    "parameters": {"operation": "RELIGHT", "time_of_day": 1.0},
                }
            },
        ),
        menu=("anime_toolkit",),
        doc="painterly_studio",
        heading="3D Painterly Brushstroke Studio",
        requires=("angelo.anime_card",),
        suggest="The person asks for a painterly, watercolor, gouache, oil impasto, dry-brush, Ghibli, Arcane, or "
                "hand-painted brushstroke 3D look, relightable painted strokes, stylized caustic water, or watercolor "
                "paper frayed silhouettes.",
    ),
    Guide(
        "rig_anim_studio",
        "Modular Procedural Rig, Reference Layers, Layered Skinning, Shot Sculpt & Live Cage",
        "Non-destructive procedural rigging and shot-finaling studio across macOS, Windows, and Linux: composable "
        "modular rig templates (spine, empirically calibrated IK/FK limbs, fingers, hooked curve-based facial "
        "skeleton, quadrupeds, wings/tails) with mid-production Reference Layers preserving Blender 5.3 Action/Slot "
        "animation, unified layered bone + matrix-curve skinning, global Delta Mush / RBF / Voronoi deformers, "
        "direct geometry ('selection-less') surface posing, per-shot rest-space Shot Sculpt & multi-frame crossfaded "
        "Sticky Pin layers, zero-mutation cached playback, multi-shot Sequence Viewer (muted safe VSE strips & "
        "Takes), real-time Unreal AGCT/AGCD pre-Subsurf cage streaming with Loop subdivision (preserving UVs & "
        "boundaries), and portable coordinate-converted .agcd/Alembic/USD cage exports for Unreal, Godot, Unity, "
        "and Three.js.",
        "Chat bar §1 (Pose Library, Physics & Rig/Cage > Rig & Cage tab), "
        "F3 > Animator Pack, or Live Puppet Pose modal (D toggles Direct Surface Posing, Shift+Drag twists hit bone).",
        "angelo_scene_program operation rig_anim_studio_ops with operation INSPECT|DIRECT_MESH_POSE|"
        "SHOT_SCULPT_CAPTURE|SHOT_SCULPT_RETIME|SHOT_SCULPT_REMOVE|STICKY_PIN_APPLY|RIG_BLUEPRINT_BUILD|"
        "RIG_BLUEPRINT_REBUILD|RIG_REF_LAYER_ADD|RIG_REF_LAYER_REMOVE|SKIN_LAYER_SET|SKIN_LAYER_COMPILE|"
        "DEFORMER_APPLY|CAGE_STREAM_CONFIG|CAGE_CACHE_EXPORT|PLAYBACK_CACHE_OP|SEQUENCE_SHOT_OP. "
        "Use RIG_BLUEPRINT_BUILD/REBUILD + RIG_REF_LAYER_ADD for editable mid-production rigs; DIRECT_MESH_POSE for "
        "selection-less surface posing with active-IK bridging; SHOT_SCULPT_CAPTURE & STICKY_PIN_APPLY for feathered "
        "per-shot rest-space sculpt/multi-frame pin layers; SKIN_LAYER_SET/COMPILE & DEFORMER_APPLY for layered "
        "bone+curve skinning and Delta Mush/RBF/Voronoi; CAGE_STREAM_CONFIG/EXPORT for live Unreal cage streaming "
        "and multi-engine cache export; PLAYBACK_CACHE_OP & SEQUENCE_SHOT_OP for zero-mutation cached playback and "
        "multi-shot editorial context.",
        paths=(("Rig", "Animator Pack"),),
        examples=(
            {
                "operation": {
                    "kind": "rig_anim_studio_ops",
                    "target": H,
                    "parameters": {"operation": "RIG_BLUEPRINT_BUILD", "preset": "HUMANOID_FACE_CURVES"},
                }
            },
            {
                "operation": {
                    "kind": "rig_anim_studio_ops",
                    "target": H,
                    "parameters": {"operation": "CAGE_STREAM_CONFIG", "engine": "UNREAL", "subdiv_level": 1, "enabled": True},
                }
            },
        ),
        menu=("animator_pack",),
        doc="rig_anim_studio",
        heading="Modular Procedural Rig, Shot Sculpt & Live Cage",
        requires=("angelo.animator_pack_card",),
        suggest="The person asks about Rumba-style procedural rigging, Reference Layers, face curves, "
                "layered bone/matrix-curve skinning, direct surface pose / dragging mesh to pose, per-shot "
                "sculpt layer or Sticky Pin / pin mesh deformers, Delta Mush / corrective smooth / Voronoi / RBF "
                "deformers, live Unreal / UE5 cage streaming with subdivision, zero-mutation cached playback, or "
                "multi-shot sequences.",
    ),
)
