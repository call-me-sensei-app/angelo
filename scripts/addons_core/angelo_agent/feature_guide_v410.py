# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.1.0 feature guide entries (appended to ``feature_guide_v400.V400_GUIDES``). Pure Python, NO_NUMPY_OK."""

from .feature_guide_types import H, Guide
from .feature_guide_v410_more import V410_MORE_GUIDES

V410_GUIDES = (
    Guide(
        "procedural_motion",
        "Procedural Humanoid Motion, Traversal, Stairs, Jump & Gesture Composer",
        "100% local, zero-download pure-NumPy humanoid animation & traversal composer: exact-arrival curved "
        "path locomotion (arrive waypoints + arrival_seconds + centripetal turn banking), scene-BVH terrain & "
        "discrete stair tread foot placement with riser-clearing swing arcs, ballistic takeoff/flight/landing "
        "jumps validated against Player Metrics, multi-segment choreography chaining (COMPOSE_TRAVERSAL: "
        "arrive -> stairs -> jump -> turn -> pause) with Traversal Critic & footstep timeline markers, "
        "analytical walk/run/sprint gaits, declarative timed gestures + 7 ARKit facial channels, 15 MIT "
        "full-body tracks with props, and Pose Connector 'Procedural Lite' sparse PhaseNetwork solver.",
        "Chat bar §1 (Procedural Motion tab inside Animator Pack); F3 > Animator Pack.",
        "angelo_scene_program operation proc_motion_ops with operation INSPECT|LIST_BANK|GENERATE_GAIT|"
        "COMPOSE_GESTURE|COMPOSE_TRAVERSAL|APPLY_BANK_CLIP|SOLVE_SPARSE_POSES. Use COMPOSE_TRAVERSAL to chain "
        "arrive/stairs/jump/turn/pause segments across real scene meshes (terrain_mode=AUTO_SCENE|OBJECTS|FLAT, "
        "ground_objects, stairs/platforms/ramps, emit_footsteps, dry_run) with built-in Traversal Critic; "
        "GENERATE_GAIT for analytical walk/run/sprint or goal-directed waypoints + arrival_seconds; LIST_BANK "
        "& APPLY_BANK_CLIP for 15 curated MIT clips (+ props/facial); COMPOSE_GESTURE for timed gestures; "
        "and SOLVE_SPARSE_POSES for 3..21 keyframe PhaseNetwork in-betweening.",
        paths=(("Rig", "Animator Pack"),),
        examples=(
            {"operation": {"kind": "proc_motion_ops", "target": H,
                           "parameters": {"operation": "COMPOSE_TRAVERSAL", "target": "HeroRig",
                                          "segments": [{"kind": "arrive", "gait": "run", "waypoints": [[0, -5, 0], [1.5, -2.5, 0], [0, 0, 0]], "arrival_seconds": 2.5},
                                                       {"kind": "jump", "landing": [0, 2.2, 0.4]}]}}},
            {"operation": {"kind": "proc_motion_ops", "target": H,
                           "parameters": {"operation": "GENERATE_GAIT", "target": "HeroRig", "gait": "walk", "seconds": 3.0}}},
        ),
        menu=("animator_pack",),
        doc="features",
        heading="Procedural Humanoid Motion & Gesture Composer",
        requires=("angelo.animator_pack_card",),
        suggest="The person wants procedural humanoid walk/run/sprint, curved path arrival on time, climbing stairs "
                "or uneven terrain with accurate foot placement, ballistic jumps across gaps/platforms, offline "
                "gestures with ARKit facial animation, or sparse keyframe in-betweening.",
    ),
    Guide(
        "matsynth_pbr",
        "Infinite-Resolution Procedural PBR Shaders (Matsynth Native Nodes & Image-to-PBR Infinite-Zoom)",
        "Four zero-binding native C++/EEVEE-BSL/Cycles-SVM/OSL procedural PBR shader nodes ported from "
        "Matsynth (MPL-2.0, identical across macOS, Windows, and Linux): ShaderNodeTexAngeloSolid (27 woods, "
        "brick, concrete, stone, metals & fittings with Finished/Sawn/Broken interior faces and live burn/wet/wear), "
        "ShaderNodeTexAngeloEarth (6 soils with pebbles, mud cracks, roots, moss & water film), "
        "ShaderNodeTexAngeloSnow (two-stream radiative snow/glacial ice + rest-space chromatic crystal glints), "
        "and ShaderNodeTexAngeloCloth (28 woven/knitted fabrics incl. Fair Isle/denim/chainmail, 5 piles, 4 hides). "
        "Image to PBR also adds infinite-zoom Detail Grain overlays, exact Toksvig slope-variance mipmaps, "
        "and 64-ray radial stone/tile contour vector tracing.",
        "Shader Editor > Add > Texture > Angelo Solid/Earth/Snow/Cloth PBR; Chat bar §1 (Materials & Paint); "
        "Image to PBR Studio.",
        "Use material_pbr_preset with any ANGELO_* infinite-zoom preset (ANGELO_PINE, ANGELO_OAK, ANGELO_BRICK, "
        "ANGELO_CONCRETE, ANGELO_GRANITE, ANGELO_MARBLE, ANGELO_STEEL, ANGELO_RUSTED_IRON, ANGELO_FOREST_SOIL, "
        "ANGELO_SNOW_POWDER, ANGELO_GLACIAL_ICE, ANGELO_DENIM, ANGELO_CABLE_KNIT, ANGELO_VELVET, ANGELO_OLD_LEATHER) "
        "and optional face_mode/burn/wet/wear/matter/earth_type/cloth_family/cloth_preset overrides; or wire "
        "TEX_ANGELO_SOLID/EARTH/SNOW/CLOTH directly in shader_nodes; or pass detail_grain_strength/toksvig_mips/"
        "trace_contours on image_to_pbr.",
        paths=(("Model", "Materials & Paint"),),
        examples=(
            {"operation": {"kind": "material_pbr_preset", "target": H,
                           "parameters": {"preset": "ANGELO_OAK", "face_mode": "SAWN", "wear": 0.25}}},
            {"operation": {"kind": "image_to_pbr", "target": H,
                           "parameters": {"operation": "GENERATE", "image_name": "stone.png",
                                          "detail_grain_strength": 0.35, "toksvig_mips": True}}},
        ),
        menu=("pbr_paint",),
        doc="features",
        heading="Infinite-Resolution Procedural PBR Shaders & Image-to-PBR Infinite-Zoom",
        requires=("angelo.pbr_paint_card",),
        suggest="The person wants infinite-resolution procedural PBR wood/brick/stone/metal/soil/snow/cloth "
                "without texture tiling or VRAM limits, broken/sawn fracture interiors, Toksvig mipmaps, or "
                "close-up micro-grain detail on Image to PBR.",
    ),
    Guide(
        "hair_salon",
        "Composable Virtual Hairdressing Pipeline (Salon Action Graph & Zone Dye)",
        "Declarative salon-operation hairstyle authoring studio: build, edit, and replay composable "
        "hairdressing graphs (scalp parting, guide-strand cut/layering/fringe, helical/wavy/coily/braid "
        "curl-perm, aerodynamic blow-dry airflow, ribbon/twin-tail/bun tying, and zone/bleach/highlight dyeing) "
        "into clean stylized quad-ribbon hair meshes with optional spring-ready bone rigs, deterministic "
        "presets, and non-destructive history replay.",
        "Chat bar §1 (Salon tab inside Stylized Hair); F3 > Stylized Hair.",
        "angelo_scene_program operation hair_salon_ops with operation INSPECT|LIST_PRESETS|COMPILE|"
        "PATCH_STEP|ZONE_DYE|BLOW_DRY|GUIDE_CAGE_INSPECT|GUIDE_CAGE_BUILD|GUIDE_CAGE_PATCH|GUIDE_CAGE_RENDER_4VIEW. "
        "Start from GUIDE_CAGE_BUILD (coupled 6-group anatomical guide cage with auto overlap-order solver) or "
        "LIST_PRESETS / COMPILE (preset=BRAIDED_PONYTAIL|TWIN_BRAIDS|HALF_UP_BUN|TWIN_BUNS|CROWN_FRENCH_BRAID|"
        "TOPSY_TAIL_HALF_UP|TRADITIONAL_UPDO), edit steps via PATCH_STEP or guide params via GUIDE_CAGE_PATCH, "
        "color semantic hair zones via ZONE_DYE (WHOLE/INNER/TIPS/STREAKS, 0..3 bleach lift), or sculpt airflow via BLOW_DRY.",
        paths=(("Model", "Stylized Hair"),),
        examples=(
            {"operation": {"kind": "hair_salon_ops", "target": H, "parameters": {"operation": "LIST_PRESETS"}}},
            {"operation": {"kind": "hair_salon_ops", "target": H,
                           "parameters": {"operation": "COMPILE", "preset": "TWIN_BRAIDS"}}},
        ),
        menu=("stylized_hair",),
        doc="features",
        heading="Composable Virtual Hairdressing Pipeline",
        requires=("angelo.stylized_hair_card",),
        suggest="The person wants to style a character's hair through intuitive salon operations (cut, fringe, "
                "perm/curl, blow-dry, ponytail/twin-tails/bun tying, or ombré/root/highlight dyeing).",
    ),
    Guide(
        "hair_semantic_diff",
        "Closed-Loop Concept-Art Hair Matching, Semantic cm² Diff & Isolated Strand Editing",
        "Iterative concept-art hair-matching workflow: renders per-lock LOCK_ID flat pastel viewport inspection "
        "and SEMANTIC_DIFF turnaround comparisons reporting calibrated physical missing_cm2, excess_cm2, and "
        "per-lock weighted shift vectors; applies surgical in-place single-lock patch_ops on stylized_hair_spec "
        "(UPDATE_LOCK, MOVE_LOCK, ADD_LOCK, DELETE_LOCK, RENAME_LOCK) without touching sibling lock meshes; "
        "and includes interactive 3D viewport strand gizmo & epipolar rail-pair reconstruction.",
        "Chat bar §1 (Stylized Hair Inspect/Turnaround modes); 3D Viewport > Hair Strand Gizmo.",
        "Use hair_turnaround_compare with render_mode='SEMANTIC_DIFF' (or 'LOCK_ID') to get physical cm² "
        "mismatch telemetry and per-lock correction vectors, then patch only the offending locks in place via "
        "stylized_hair_spec(target_root=..., patch_ops=[...]) so all untouched locks preserve exact Mesh UIDs.",
        paths=(("Model", "Stylized Hair"),),
        examples=(
            {"operation": {"kind": "hair_turnaround_compare", "target": H,
                           "parameters": {"render_mode": "SEMANTIC_DIFF"}}},
        ),
        menu=("stylized_hair",),
        doc="features",
        heading="Closed-Loop Concept-Art Hair Matching & Isolated Strand Editing",
        requires=("angelo.stylized_hair_card",),
        suggest="The person wants to match stylized hair accurately to concept art or reference turnarounds, "
                "measure hair silhouette error in cm², inspect per-lock IDs, or tweak individual hair locks without "
                "rebuilding the whole hairstyle.",
    ),
    Guide(
        "snow_environment",
        "Layered Realistic Snow & Winter Environment System (12 Layers & GPU Snow Tracks)",
        "Complete 12-layer winter environment studio combining optical ShaderNodeTexAngeloSnow (two-stream "
        "subsurface reach + EEVEE/Cycles chromatic crystal glints), pure-shader 22-degree atmospheric ice halo "
        "(parhelia sundogs + vertical sun pillar) and WHITEOUT sky look, Aeolian wind-aligned snowdrifts/"
        "sastrugi/tree-wells, cross-platform dirty-tile GPU/CPU heightfield tracks (Metal/CUDA/HIP/oneAPI/CPU "
        "boot sole SDF, swept spheres/wheels, raised rims, angle-of-repose slumping & wind-sheltered refill "
        "driving 32-bit float RGBA GN displacement), non-destructive GN Snow Caps & WINTER_SNOWFALL weathering, "
        "and zero-bake Scene-Time GN Snowfall & Spindrift.",
        "Chat bar §1 (Winter Snow tab inside Fluids, Particles & Expressions); Sky & Sun (Ice Halo / Whiteout); Weathering (Winter Snowfall).",
        "angelo_scene_program operation snow_env_ops with operation SETUP|STAMP_TRACKS|STEP_REFILL|SNOW_CAP|"
        "TOGGLE_LAYERS|INSPECT. Use SETUP (preset=ALPINE_POWDER|ARCTIC_ICE_HALO|BLIZZARD_WHITEOUT|SKI_CORDUROY|"
        "THAWING_SLUSH) to create or dress a winter scene; STAMP_TRACKS with BOOT_RIGHT/BOOT_LEFT/SPHERE/WHEEL "
        "stamps; STEP_REFILL for wind-sheltered refill; SNOW_CAP for prop snow blankets; and TOGGLE_LAYERS for "
        "any of the 12 layers.",
        paths=(("Model", "Fluids, Particles & Expressions"),),
        examples=(
            {"operation": {"kind": "snow_env_ops", "target": H,
                           "parameters": {"operation": "SETUP", "preset": "ARCTIC_ICE_HALO"}}},
            {"operation": {"kind": "snow_env_ops", "target": H,
                           "parameters": {"operation": "STAMP_TRACKS",
                                          "stamps": [{"kind": "BOOT_RIGHT", "start": [0, 0, -0.06]}]}}},
        ),
        menu=("v30_fluids",),
        doc="features",
        heading="Layered Realistic Snow & Winter Environment System",
        requires=("angelo.v30_fluids_card",),
        suggest="The person wants realistic snow, footprints/tire tracks in snow, snowdrifts/sastrugi, snow caps "
                "on roofs/rocks, falling snow/spindrift, blizzard whiteout, or a 22-degree arctic ice halo sky.",
    ),
    Guide(
        "level_blockout",
        "Game Level Design & Greybox Blockout Toolkit (12 Parametric Shapes & Traversal Audit)",
        "Metric-locked game level design & greybox blockout studio hosted inside Game Dev Studio: 12 live "
        "parametric LD primitives (Ramp with auto smooth Ramp Collision proxy, Straight/Curved/Spiral Stairs, "
        "Arch, Barrel Vault, Dome, Tiered Arc, Mitred Room, Railing, Ladder, River/Canal), 3+1 Player Metric "
        "profiles (FPS_STANDARD, THIRD_PERSON, PLATFORMER, CUSTOM) with 6 traversal verdicts (WALKABLE, STEP_UP, "
        "JUMPABLE, MANTLE, TOO_STEEP, UNREACHABLE) & parabolic jump-arc checks (also via angelo_measure "
        "kind='TRAVERSAL'), auto-healing Solid/Cutter/Room MANIFOLD Booleans, EEVEE=Cycles triplanar metric "
        "grid shaders in 8 semantic LD categories, viewport walkability/sightline overlays, and glTF "
        "extras.angelo_ld_marker export across Unreal, Unity, Godot, and Three.js.",
        "Chat bar §1 (Blockout tab inside Game Dev Studio); F3 > Game Dev Studio.",
        "angelo_scene_program operation level_blockout_ops with action SET_PLAYER_METRICS|SPAWN_SCALE_DUMMY|"
        "CHECK_TRAVERSAL|CREATE_SHAPE|UPDATE_SHAPE|BAKE_SHAPE|RESTORE_LIVE_SHAPE|SET_VOLUME_ROLE|SYNC_BOOLEANS|"
        "APPLY_GRID_MATERIAL|PLACE_MARKER|CREATE_FLOW_PATH|CALIBRATE_FLOORPLAN|TOGGLE_OVERLAY|INSPECT. "
        "Also supports read-only angelo_measure(kind='TRAVERSAL', from_object=..., to_object=...).",
        paths=(("Inspect", "Game Dev Studio"),),
        examples=(
            {"operation": {"kind": "level_blockout_ops", "target": H,
                           "parameters": {"action": "CREATE_SHAPE", "shape": "STAIRS_STRAIGHT", "player_profile": "FPS_STANDARD"}}},
            {"operation": {"kind": "level_blockout_ops", "target": H,
                           "parameters": {"action": "PLACE_MARKER", "marker_type": "PLAYER_SPAWN"}}},
        ),
        menu=("game_dev",),
        doc="features",
        heading="Game Level Design & Greybox Blockout Toolkit",
        requires=("angelo.game_dev_card",),
        suggest="The person is greyboxing or blocking out a game level, building stairs/ramps/corridors/rooms "
                "to player metrics, checking jump/mantle/slope traversal, cutting CSG room booleans, or placing "
                "spawn/cover/objective markers for Unreal, Unity, or Godot.",
    ),
    Guide(
        "flex_folds",
        "Dynamic Flex Folds & Stretch Shading (Pose-Driven Creases & MIT Engine Shaders)",
        "Clean-room zero-mesh-edit pose-driven clothing creases and sheer fabric stretching hosted inside "
        "Garment Studio across macOS, Windows, and Linux (use wrinkle_tension_maps instead for facial rigs or "
        "baked-normal-map texture packs): post-armature Geometry Nodes live anisotropic compression/stretch "
        "strain & per-zone pure-C SWING_TWIST_Y drivers (zero UV hijacking), EEVEE Next = Cycles recessed "
        "Pinch-Points & Rolls creases across 8 fabric/skin presets (Stockings, Denim, Latex, Cotton, Leather, "
        "Loose Cloth, Soft Knit, Skin), DARKEN/MULTIPLY/REPLACE shadow blend + Sheen (legible creases even on "
        "pure black cloth), opposite-side sheer-tights stretch translucency + denser bunched folds, 3D fold-zone "
        "gizmos & click-drag placement, drawn crease strokes (UV or OBJECT_REST), non-destructive resting-wrinkle "
        "suppression, safe multi-joint bend preview, verbatim 1-click removal, and standalone MIT runtime shader "
        "export (VRChat Built-in + Editor UV2 helper, Unity URP, UE5, Godot 4, Three.js TSL, and Quest/VRM bakes).",
        "Chat bar §1 (Dynamic Flex Folds section inside Garment Studio); F3 > Garment Studio / Place Flex Folds Zone.",
        "angelo_scene_program operation flex_folds_ops with operation INSPECT|LIST_PRESETS|QUICK_SETUP|"
        "CONFIGURE|ADD_ZONE|UPDATE_ZONE|REMOVE_ZONE|STAMP_DRAWN_CREASES|RESTING_WRINKLES|PREVIEW_BEND|"
        "EXPORT_RUNTIME|REMOVE. Start with LIST_PRESETS (includes per-operation field list) or QUICK_SETUP "
        "(target_object=..., fabric_preset=STOCKINGS|DENIM|LATEX|COTTON|LEATHER|LOOSE_CLOTH|SOFT_KNIT|SKIN, "
        "shadow_blend=DARKEN|MULTIPLY|REPLACE), tune via CONFIGURE (preserves omitted fields) or ADD_ZONE/"
        "STAMP_DRAWN_CREASES/RESTING_WRINKLES, test safely via PREVIEW_BEND (SET/STOP/RESET), export standalone "
        "MIT runtime shaders via EXPORT_RUNTIME (requires output_dir or dry_run=True; VRCHAT_BUILTIN|UNITY_URP|"
        "UE5|GODOT_4|THREE_TSL|QUEST_BAKE|ALL), or restore original materials verbatim with REMOVE.",
        paths=(("Model", "Garment Studio"),),
        examples=(
            {"operation": {"kind": "flex_folds_ops", "target": H,
                           "parameters": {"operation": "QUICK_SETUP", "target_object": H, "fabric_preset": "STOCKINGS", "shadow_blend": "DARKEN"}}},
            {"operation": {"kind": "flex_folds_ops", "target": H,
                           "parameters": {"operation": "EXPORT_RUNTIME", "target_object": H, "runtime_target": "ALL", "dry_run": True}}},
        ),
        menu=("garment_studio",),
        doc="features",
        heading="Dynamic Flex Folds & Stretch Shading",
        requires=("angelo.garment_studio_card",),
        suggest="The person wants real-time pose-driven clothing creases or bending wrinkles without cloth simulation "
                "or mesh edits, sheer stockings/tights stretching over knees, creases visible on black or latex outfits, "
                "hiding baked static wrinkles when straight, or exporting dynamic crease shaders to VRChat/Unity/UE5/Godot/Three.js.",
    ),
    Guide(
        "cine_camera",
        "Weighted Cinematic Camera Studio (18 Physical Rigs, 96 Hz & Cut Critic, Shot Framing)",
        "100% local, zero-download pure-NumPy weighted cinematography solver hosted inside Light Mixer & Camera "
        "(Camera tab) across macOS, Windows, and Linux: compiles declarative shots at 120 Hz across 18 physical "
        "camera supports (LOCK, HEAD, SLIDER, DOLLY, PEDESTAL, JIB, CRANE, SHOULDER, HIP, STABILIZER, "
        "LOW_STABILIZER, TRINITY, GIMBAL, VEHICLE, ARM_CAR, DRONE, FPV banking, VIRTUAL) with mass scaling, "
        "gentle kerb elevation lifting, 4-layer operator dynamics, mid-shot pass handoffs, C2 spatial-temporal "
        "paths, reversal auto-stops, overshooting whip pans, diopter focus pulls, log-focal zooms, declarative "
        "shot-size framing (ECU..WIDE/OTS), and lagged trail/follow; audits ANY camera (or whole Storyboard "
        "Previs sequence) at 96 Hz+ with pan-stutter, native BVH mesh clearance, frustum framing & CoC focus "
        "checks, multi-shot cut continuity critic (180-deg cut.line, 30-deg cut.jump, cut.eyeline, cut.direction) "
        "+ verified bisection AUTO_FIX; applies 7 Cinema Lens Kits wired to Camera Look focus breathing, emits "
        "footstep markers, and spawns behind-the-scenes rig proxies.",
        "Chat bar §1 (Camera tab > Weighted Cinematic Camera inside Light Mixer & Camera); F3 > Light Mixer & Camera.",
        "angelo_scene_program operation cine_camera_ops with operation INSPECT|LIST_CATALOG|COMPILE_SHOT|"
        "AUDIT_CAMERA|AUTO_FIX|APPLY_LENS_KIT|EXPORT_FOOTSTEPS|SPAWN_GEAR_PROXY|REMOVE_GEAR_PROXY|BAKE_SHOT|"
        "REMOVE_SHOT|AUDIT_STORYBOARD. Start with LIST_CATALOG or COMPILE_SHOT (support=SHOULDER|STABILIZER|"
        "LOW_STABILIZER|TRINITY|ARM_CAR|DOLLY|CRANE|FPV|VEHICLE|... or preset=STREET_HANDOFF|SHOULDER_FOLLOW|"
        "..., framing=EXTREME_CLOSE_UP..WIDE|OVER_SHOULDER, kerb_smooth, marks, passes, whips, pulls, zooms, "
        "lens_kit), verify any camera via AUDIT_CAMERA (BVH clearance, pan.stutter, framing/CoC), auto-fix "
        "timing via AUTO_FIX, or audit every Storyboard cut + 180-deg/jump-cut continuity via AUDIT_STORYBOARD.",
        paths=(("Create", "Render", "Light Mixer & Camera"),),
        examples=(
            {"operation": {"kind": "cine_camera_ops", "target": H,
                           "parameters": {"operation": "COMPILE_SHOT", "preset": "STREET_HANDOFF", "emit_footsteps": True}}},
            {"operation": {"kind": "cine_camera_ops", "target": H,
                           "parameters": {"operation": "AUDIT_STORYBOARD", "subject_object": "Hero", "check_continuity": True}}},
        ),
        menu=("light_mixer",),
        doc="features",
        heading="Weighted Cinematic Camera Studio",
        requires=("angelo.light_mixer_card",),
        suggest="The person wants physically grounded cinematic camera motion (shoulder rig, Steadicam, Trinity, "
                "Arm Car, gimbal, dolly, crane, FPV drone banking, mid-shot rig handoffs, shot-size framing, "
                "whip pans, diopter focus pulls, cinema lens kits, footstep foley cues) or wants to audit and "
                "auto-fix camera motion, pan stutter, 180-degree/jump-cut continuity, wall collisions, or focus.",
    ),
    Guide(
        "sewing_gather_folds",
        "Sewing-Driven Gather Folds (Gathered Skirts, Rim Bridges & Pinch Tucks)",
        "Pattern-free and 2D-pattern sewing-driven fold generator inside Garment Studio (Gather & Sew section) across "
        "macOS, Windows, and Linux: bridges a wider gathered skirt/panel to any garment rim (SKIRT_GATHER), sews two "
        "detached garment rims together across one mesh or two objects via garment_object (BRIDGE_RIMS), or inserts "
        "non-overlapping pinch/ruching sewing tucks on a rim, mid-band, selection, or vertex group (SURFACE_TUCKS). "
        "Uses world-space transforms and loop normals, tags threads with angelo_sew_thread (preserving user wires), "
        "simulates with unilateral tension-only progressive seam ramping on native CPU/Metal/CUDA/Accelerate/NumPy, "
        "bridges watertight seam faces (seam_finish=BRIDGE_FACES) or hands off pinned threads to Live Cloth Drape "
        "(angelo.garment_live_drape) for real-time sculpting, and supports planned_ba_ratio with gather-safe welding "
        "in garment_pattern_graph.",
        "Chat bar §1 (Gather & Sew section inside Garment Studio); F3 > Garment Studio or Procedural Garment Shell & Details.",
        "angelo_scene_program operation garment_procedural_shell with operation=SEW_GATHER_FOLDS (gather_mode=AUTO|"
        "SKIRT_GATHER|BRIDGE_RIMS|SURFACE_TUCKS, opening=BOTTOM|TOP|LEFT|RIGHT|FRONT|BACK|LOOP_NORMAL, tuck_target="
        "OPENING|MID_BAND|SELECTION|VERTEX_GROUP, gather_ratio=1.05..3.0, panel_length_mm, panel_resolution_mm, "
        "tuck_pattern=RADIAL|STAGGERED_TUCKS|DIRECTIONAL_PLEATS, seam_finish=AUTO|BRIDGE_FACES|KEEP_THREADS|REMOVE, "
        "anchor_pin_mode=ANCHOR_ISLAND|TOP_BAND|EXISTING_ONLY|NONE, simulate_gather, sim_frames, garment_object, "
        "body_object, has_floor=AUTO|ON|OFF); deformable_physics_sim with ramp_seams=True, loose_edge_filter="
        "TAGGED_FIRST|ALL|TAGGED_ONLY, has_floor=AUTO|ON|OFF, remove_loose_edges; or garment_pattern_graph seams "
        "with planned_ba_ratio (0.25..4.0). Chain with garment_stylized_folds(PHYSICS_PLANAR_FINISH) or "
        "angelo.garment_live_drape.",
        paths=(("Model", "Garment Studio"),),
        examples=(
            {"operation": {"kind": "garment_procedural_shell", "target": H,
                           "parameters": {"operation": "SEW_GATHER_FOLDS", "gather_mode": "AUTO",
                                          "gather_ratio": 1.85, "panel_length_mm": 340.0,
                                          "tuck_pattern": "STAGGERED_TUCKS", "seam_finish": "BRIDGE_FACES",
                                          "simulate_gather": True, "sim_frames": 18}}},
            {"operation": {"kind": "deformable_physics_sim", "target": H,
                           "parameters": {"operation": "SIMULATE_TIMELINE", "frames": 16,
                                          "ramp_seams": True, "has_floor": "AUTO", "remove_loose_edges": True}}},
        ),
        menu=("garment_studio",),
        doc="features",
        heading="Sewing-Driven Gather Folds",
        requires=("angelo.garment_studio_card",),
        suggest="The person wants fast organic or stylized gathered skirt folds, ruffles, peplums, ruching, shirring, "
                "pinch tucks, waist/cuff cinching, or bridging a wider detached panel to a bodice rim via loose sewing "
                "edges and cloth simulation.",
    ),
    Guide(
        "node_auto_layout",
        "Node Editor Auto-Layout (Left-to-Right)",
        "Default size-aware, non-overlapping left-to-right node graph distribution across native Blender "
        "Shader (Object, World, Light, Line Style), Geometry Nodes (grouping Repeat/Simulation/Foreach/Closure "
        "zones), Compositor (5.3 compositor_effects stack), and Texture editors on macOS, Windows, and Linux "
        "(excluding ANGELO_GenerationFlowTree). Automatically arranges newly created or overlapping graphs "
        "synchronously inside the originating Undo step across node_graph_patch, material_pbr_setup, "
        "material_pbr_preset (incl. Matsynth), shader_nodes, geometry_nodes, WORLD_SETUP, world_configure, "
        "node_edit, angelo_execute_python, studio programs, and corner cards while preserving existing artist "
        "layouts and NodeFrames.",
        "Node Editor header (Arrange icon with Auto-Arrange state & Node Layout popover, ON by default); "
        "Node menu & Right-Click context menu > Arrange Left-to-Right / Arrange Selected / Tidy with Frames & Reroutes...; "
        "Chat bar §1 (3D View > View > Angelo); F3 > Arrange Nodes Left-to-Right; Preferences > Auto-arrange node graphs left-to-right.",
        "New agent-created node graphs are automatically arranged left-to-right; omit manual node.location "
        "coordinates unless the user requests a specific layout. Enabled by default on node_graph_patch "
        "(auto_layout=true; pass auto_layout=false to keep exact manual coordinates or step "
        "{'op': 'layout', 'frames': false, 'reroutes': false} on an existing target), material_pbr_setup, "
        "material_pbr_preset, shader_nodes, geometry_nodes, WORLD_SETUP, world_configure, node_edit, studio "
        "programs, and angelo_execute_python (ScriptPass, returning node_graphs_auto_arranged & layout readback). "
        "From Python or UI, call bpy.ops.angelo.node_graph_arrange(selected_only=False) or "
        "bpy.ops.angelo.node_graph_coauthor_tidy(add_frames=True, add_reroutes=True).",
        paths=(("Model", "Quick Helpers"),),
        examples=(
            {"operation": {"kind": "node_graph_patch", "target": H,
                           "parameters": {"domain": "MATERIAL", "auto_layout": True,
                                          "steps": [{"op": "layout", "frames": False, "reroutes": False}]}}},
        ),
        menu=("helpers",),
        doc="features",
        heading="Node Editor Auto-Layout (Left-to-Right)",
        requires=("angelo.node_graph_arrange",),
        suggest="The person wants node graphs automatically spread left-to-right without overlapping nodes in "
                "Shader, Geometry Nodes, Compositor, World, or Texture editors, or wants to tidy/arrange an "
                "existing cluttered node tree.",
    ),
    Guide(
        "exact_ipc_physics",
        "Exact IPC Cloth, Volumetric Soft Bodies, Inflatables & Cosserat Hair",
        "Zero-self-intersection Incremental Potential Contact (IPC) deformable physics & direct banded O(N) Cosserat "
        "rod hair compiled natively inside bf_intern_angelo_deformable across macOS (Apple Metal GPU + CPU for cloth/"
        "soft bodies; multi-threaded CPU SIMD for Cosserat hair), Windows (NVIDIA CUDA + CPU), and Linux (NVIDIA CUDA "
        "+ CPU): exact CCD + Newton barrier cloth simulation (all 16 Kawabata KES presets + 6 measured/SI fabrics and "
        "sharp-edge N/m tearing), Volumetric Finite-Cell soft bodies on closed OR open-hole triangle meshes "
        "(GUMMY_BEAR, FLESH_TISSUE, PLUSH_CUSHION, BOUNCY_BALL, SQUISHY_RUBBER, SOFT_JELLY, FIRM_FOAM, STIFF_SILICONE), "
        "closed-shell ideal-gas inflatables (CUSHION_SOFT, PILLOW_PLUMP, BALLOON_LATEX, INFLATABLE_MATTRESS, custom "
        "pressure_pa), drop-in Blender Cloth/Soft Body modifier .bphys point-cache baking (BAKE_MODIFIER / "
        "MODIFIER_CACHE / angelo.ipc_bake_modifier), two-way cloth + soft-body coupling in multiphysics_coupled_sim, "
        "and Cosserat rod hair with 8 measured keratin fibres (HUMAN_HAIR..BRISTLE) in hair_dynamics_sim(operation='BAKE_COSSERAT').",
        "Chat bar §1 (Exact IPC Drape / Bake Anim) or §2 (Exact IPC Soft Body / Inflate / Bake Cloth/Soft Modifier); "
        "Character & Hair Studio > Hair Sim > Cosserat Rod Bake; "
        "Properties > Physics > Cloth / Soft Body > Bake with Angelo Exact IPC; F3 > Bake with Angelo Exact IPC.",
        "Use deformable_physics_sim with solver_mode='IPC_EXACT' (or 'AUTO' for pneumatic/MODIFIER_CACHE/MEASURED_* "
        "fabrics), role='CLOTH'|'SOFT_BODY', soft_body_preset=GUMMY_BEAR|FLESH_TISSUE|PLUSH_CUSHION|BOUNCY_BALL|"
        "SQUISHY_RUBBER|SOFT_JELLY|FIRM_FOAM|STIFF_SILICONE, pressure_preset=CUSHION_SOFT|PILLOW_PLUMP|BALLOON_LATEX|"
        "INFLATABLE_MATTRESS (or pressure_pa / gas_stiffness_pa), tear_strength_nm, operation='BAKE_MODIFIER' "
        "(drop-in Blender Cloth/Soft Body modifier baker) or read-only operation='INSPECT_IPC'; use "
        "multiphysics_coupled_sim(solver_mode='IPC_EXACT', cloth_objects=[...], soft_body_objects=[...], armature=..., "
        "fabric_zone_mode='UNIFORM'|'ANATOMICAL', fabric_zones=[...], measure_gap_metrics=True) for two-way cloth + "
        "volumetric soft-body coupling (including animated rigged characters with side/center gap & cushioning telemetry) "
        "or body_jiggle_ops(operation='SETUP', mode='COUPLED_IPC'); and use hair_dynamics_sim(operation='BAKE_COSSERAT', "
        "groom_object=..., fibre_preset='HUMAN_HAIR'|..., frames=...) for direct O(N) Cosserat rod hair.",
        paths=(("Model", "Garment Studio"), ("Model", "Multi-Physics, Fracture & World")),
        examples=(
            {"operation": {"kind": "deformable_physics_sim", "target": H,
                           "parameters": {"operation": "INSPECT_IPC"}}},
            {"operation": {"kind": "deformable_physics_sim", "target": H,
                           "parameters": {"operation": "SIMULATE_TIMELINE", "role": "SOFT_BODY",
                                          "solver_mode": "IPC_EXACT", "soft_body_preset": "GUMMY_BEAR", "frames": 16}}},
            {"operation": {"kind": "deformable_physics_sim", "target": H,
                           "parameters": {"operation": "BAKE_MODIFIER", "modifier_kind": "AUTO"}}},
            {"operation": {"kind": "hair_dynamics_sim", "target": H,
                           "parameters": {"operation": "BAKE_COSSERAT", "groom_object": H, "fibre_preset": "HUMAN_HAIR", "frames": 16}}},
        ),
        menu=("garment_studio", "v27_physics"),
        doc="features",
        heading="Exact IPC Cloth, Volumetric Soft Bodies, Inflatables & Cosserat Hair",
        requires=("angelo.ipc_bake_modifier",),
        suggest="The person wants zero-self-intersection cloth draping, volumetric squishy soft bodies (even on open "
                "or messy meshes without tet meshing), inflated cushions/balloons/pillows, a fast drop-in replacement "
                "for baking Blender's Cloth or Soft Body modifiers, two-way cloth+soft-body coupling, or Cosserat rod hair physics.",
    ),
    Guide(
        "interactive_lessons",
        "Offline Interactive Guided Lessons & Card Control Spotlighting",
        "Zero-LLM, offline interactive 'Watch, or take over at any moment' tutorial mode built into Learn across "
        "macOS, Windows, and Linux: ships 6 declarative starter-scene lessons (Stylized Hair Panels & Marker, "
        "Virtual Hair Salon, Dynamic Flex Folds, Game Level Blockout, Weighted Cine Camera, Layered Winter Snow) "
        "with live animated 3D ghost stroke playback, seamless instant user takeover on first viewport click or "
        "hotkey, automatic scene-predicate step verification, crisp '< Back' checkpoint rewind, and glowing "
        "studio-card control spotlighting with 1-line inline micro-hints (usable both by offline lessons and by "
        "AI Coach Mode via angelo_coach_guide).",
        "Chat bar §1 (Learn card > built-in interactive lesson rows); F3 > Start Interactive Lesson / Control Interactive Lesson.",
        "Use read-only angelo_coach_guide(action='LIST_LESSONS') or angelo_coach_guide(action='LIST_CONTROLS') to "
        "discover built-in offline lessons and validated '<card_kind>:<action>' spotlight targets (works in both GUI "
        "and headless/external MCP), or angelo_coach_guide(action='SHOW', highlight_control='<card_kind>:<action>', "
        "spotlight_hint='...', ...) in GUI mode to spotlight an exact button on an open Angelo studio card with live "
        "visibility status (VISIBLE|SECTION_CLOSED|CARD_CLOSED|UNKNOWN_CONTROL + did_you_mean). Users launch or "
        "control offline tutorials via angelo.learn_lesson_start, angelo.learn_lesson_step, and angelo.learn_lesson_stop.",
        paths=(("Learn",),),
        examples=(
            {"tool": "angelo_coach_guide", "arguments": {"action": "LIST_LESSONS"}},
            {"tool": "angelo_coach_guide", "arguments": {"action": "LIST_CONTROLS"}},
            {"tool": "angelo_coach_guide", "arguments": {
                "action": "SHOW", "title": "Add Bangs Panel",
                "highlight_control": "stylized_hair:add_panel",
                "spotlight_hint": "Click Add Drawing Panel to place a bangs sheet",
            }},
        ),
        menu=("learn",),
        doc="features",
        heading="Offline Interactive Guided Lessons & Card Control Spotlighting",
        requires=("angelo.learn_lesson_start",),
        suggest="The person wants an interactive step-by-step hands-on tutorial they can watch or take over at any "
                "moment offline, wants to practice Angelo studios on starter scenes, or needs a specific studio card "
                "button spotlighted during coaching.",
    ),
    Guide(
        "hair_panel_workflow",
        "Shapeable Hair Drawing Panels, Panel Marker Painting & Sub-Assembly Migration",
        "Artist-ergonomic stylized hair workflow inside Stylized Hair across macOS, Windows, and Linux: sketch thin "
        "white 3D hairstyle planning lines directly over the head (SKETCH_PLAN, hotkey T), pull curved Drawing Panel "
        "green control vertices with smooth C1 soft-falloff reach circles & live X-symmetry (SHAPE_POINTS, hotkey S), "
        "paint rainbow Lock-ID strands directly in panel UV space — single root-to-tip strokes, closed outline + "
        "right-click interior flood-fill for wide locks, Ctrl-eraser, live symmetry, and Trunk/Branch/Twig tree "
        "hierarchy (PAINT_STRAND / ERASE_STRAND, hotkey A) — review all panels' silhouettes together in 3D, compile "
        "directly into thickened quad hair locks with Strip UVs & angelo_hair_spec_json writeback (COMPILE_LOCKS), "
        "migrate reusable hair/tail sub-assembly cards or .blend parts with auto-refit (MIGRATE_SUBASSEMBLY), and "
        "optionally check centered Anime/Realistic/Chibi head proxy patch overlap (HEAD_PROXY).",
        "Chat bar §1 (Panels, Crown & Inspect section inside Stylized Hair); F3 > Stylized Hair / Draw Stylized Hair Guides (S/A/T).",
        "angelo_scene_program operation stylized_hair_panel with operation=CREATE|SHAPE_POINTS|PAINT_STRAND|"
        "ERASE_STRAND|COMPILE_LOCKS|SKETCH_PLAN|MIGRATE_SUBASSEMBLY|HEAD_PROXY|INSPECT (INSPECT is read-only). "
        "Chain CREATE(alias='$p') -> SHAPE_POINTS(panel_object='$p') -> PAINT_STRAND(panel_object='$p') -> "
        "COMPILE_LOCKS(panel_objects=['$p']) in one staged program (mutating an existing panel requires it in write_set). "
        "Supports multi-island SIDE_LOCKS(island=0|1), outline_fill + fill_seed_uv, tier=TRUNK|BRANCH|TWIG, "
        "SKETCH_PLAN(ANIME_BOB|LONG_STRAIGHT|TWIN_TAILS|SHORT_LAYERED), MIGRATE_SUBASSEMBLY(FLUFFY_TAIL|TWIN_TAILS|"
        "ANIME_BANGS|SIDE_BRAID_ACCENT|AHOGE_CREST or source_blend), and HEAD_PROXY(ANIME_HEAD|REALISTIC_HEAD|CHIBI_HEAD).",
        paths=(("Model", "Stylized Hair"),),
        examples=(
            {"operation": {"kind": "stylized_hair_panel", "target": None,
                           "parameters": {"operation": "CREATE", "head_object": H, "preset": "FRONT_BANGS", "alias": "$bangs"}}},
            {"operation": {"kind": "stylized_hair_panel", "target": None,
                           "parameters": {"operation": "PAINT_STRAND", "panel_object": "$bangs",
                                          "points_uv": [[0.25, 0.08], [0.22, 0.50], [0.26, 0.92]],
                                          "mirror_x": True, "tier": "TRUNK"}}},
            {"operation": {"kind": "stylized_hair_panel", "target": None,
                           "parameters": {"operation": "COMPILE_LOCKS", "head_object": H, "panel_objects": ["$bangs"]}}},
            {"operation": {"kind": "stylized_hair_panel", "target": None,
                           "parameters": {"operation": "MIGRATE_SUBASSEMBLY", "head_object": H,
                                          "subassembly_preset": "FLUFFY_TAIL"}}},
        ),
        menu=("stylized_hair",),
        doc="features",
        heading="Shapeable Hair Drawing Panels, Panel Marker Painting & Sub-Assembly Migration",
        requires=("angelo.hair_panel_compile",),
        suggest="The person wants to sketch a 3D hair plan directly on a head, shape curved hair drawing panels with "
                "soft falloff, paint or outline-fill colored strands on panels, compile painted locks into quad hair, "
                "migrate a reusable hair/tail sub-assembly onto a character, or align a head proxy sphere.",
    ),
    *V410_MORE_GUIDES,
)
