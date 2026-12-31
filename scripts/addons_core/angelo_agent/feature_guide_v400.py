# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 feature guide entries (appended to ``feature_guide.GUIDES``). Model-visible English. No Blender."""

from .feature_guide_types import H, Guide
from .feature_guide_v400_ext import V400_EXT_GUIDES
from .feature_guide_v410 import V410_GUIDES

V400_GUIDES = (
    Guide(
        "unreal_render",
        "Unreal 5.9 Render Engine (ANGELO_UNREAL: real-time Lumen & Path Tracer)",
        "Built-in Unreal Engine 5.9 RenderEngine (ANGELO_UNREAL) and MIT AngeloRender bridge shipped inside Angelo "
        "(zero Epic binaries bundled): drives a local UE 5.9 AgentEditor or UnrealEditor out-of-process over "
        "stdin/stdout JSON-RPC 2.0 pipes (Metal on macOS, D3D12 on Windows, Vulkan on Linux) for real-time Lumen "
        "GI/Reflections and unbiased Path Tracer in the 3D Viewport, F12, and Render Animation.",
        "Director's top bar engine button; chat bar §1; Render > Render Engine; Properties > Render (Unreal 5.9).",
        "Inspect readiness with angelo_scene_settings (available_engines) or angelo_query(kind='SYSTEM_READINESS'); "
        "switch via angelo_scene_program property_set (render.engine: 'ANGELO_UNREAL'); render via angelo_job_start "
        "(RENDER_STILL / RENDER_ANIMATION) or angelo_view(shading='RENDERED'). Tune scene.angelo_unreal_render "
        "(quality_mode LUMEN_REALTIME|LUMEN_HIGH|PATH_TRACER, view_mode, viewport_scale, graphics_rhi, "
        "executable_path) or set ANGELO_UNREAL_RENDER_BIN / ANGELO_UNREAL_ROOT. For live project-asset editing with "
        "Unreal Editor, use engine_link (AngeloLink / AngeloLinkLive).",
        paths=(("Create", "Render Engine"),),
        examples=(
            {
                "operation": {
                    "kind": "property_set",
                    "target": H,
                    "parameters": {"values": {"render.engine": "ANGELO_UNREAL"}},
                }
            },
        ),
        menu=("render_engine",),
        doc="unreal_render",
        heading="Render engines and AI render",
        requires=("angelo.unreal_render_restart",),
        suggest="The person asks about Unreal Engine inside Angelo, real-time Lumen GI/reflections, Unreal Path "
                "Tracer, or switching render engines.",
    ),
    Guide(
        "puppet_25d",
        "2.5D Layered Puppet, Hybrid Head, 2D-Look Cheats & Wide-Angle Camera Flattening",
        "3D-native 2.5D anime puppet & hybrid 3D+2D studio (zero proprietary Live2D SDK required): decomposes single "
        "portraits or imports/exports pure-Python Unicode layered .psd files, builds concentric curved Z-stratified "
        "cutout cards with dynamic sclera-anchored eye-iris clipping, spherical-shell Head-Turn FFD + core ARKit-named "
        "facial expression keys, spring hair bones, upright 2.5D-head-on-3D-body attachment (neck collar bridge + "
        "glTF-excluded 3D shadow proxy), full-360° camera-driven 2D-look corrective shape keys in C Simple "
        "Expressions, AND dynamic 360° Camera-Axis Perspective Flattening (Guilty Gear wide-angle distortion "
        "correction via compiled Blender 5.3 Geometry Nodes Angelo_CameraFlatten_GN: compresses head+hair with "
        "smooth neck/collar masking or whole body along the live active camera's view axis with Auto-FOV telephoto "
        "equivalence, multi-mesh hair/eye lockstep, bit-exact CORNER shading normal preservation, instant Before/After "
        "toggle & MIT Unity/UE5/Godot/Three.js vertex shaders).",
        "Chat bar §1 > Create > Render > Anime & Stylized (2.5D Puppet and 2D-Look 3D tabs); F3 > Anime & Stylized.",
        "angelo_scene_program operation puppet_25d_ops with operation INSPECT|DECOMPOSE_IMAGE|BUILD_PUPPET|"
        "ATTACH_TO_BODY|SETUP_3D_VIEW_CHEAT|SETUP_CAMERA_FLATTEN|TOGGLE_CAMERA_FLATTEN|SET_PARAMS|"
        "BAKE_TURN_PREVIEW|EXPORT_PSD|EXPORT_ENGINE_SCRIPTS|REMOVE. "
        "Use BUILD_PUPPET (from psd_path, image_path, layers_dir, or preset ANIME_PORTRAIT/CHIBI_PUPPET/HYBRID_HEAD_ONLY) "
        "for a 2.5D rigged character; ATTACH_TO_BODY for an upright 2.5D head on a 3D body or armature; "
        "SETUP_3D_VIEW_CHEAT on any real 3D anime head or full-body character for full-360° camera-driven 2D-look "
        "cheats; SETUP_CAMERA_FLATTEN (flatten_mode=AUTO_FOV|MANUAL, target_focal_mm=85, region_mode=HEAD|WHOLE|"
        "CUSTOM_VGROUP, axis_mode=CAMERA_Z|TO_CAMERA, auto_link_parts=True, preserve_normals=True) to eliminate "
        "wide-angle facial distortion in real time across head+hair+eyes; TOGGLE_CAMERA_FLATTEN for instant Before/"
        "After comparison; EXPORT_PSD for Live2D Cubism/Spine/Inochi2D; and EXPORT_ENGINE_SCRIPTS for Unity/Godot/"
        "Three.js/Unreal scripts & MIT camera-flatten vertex shaders.",
        paths=(("Create", "Render", "Anime & Stylized"),),
        examples=(
            {
                "operation": {
                    "kind": "puppet_25d_ops",
                    "target": H,
                    "parameters": {"operation": "BUILD_PUPPET", "preset": "ANIME_PORTRAIT", "shading_mode": "CEL_LIT"},
                }
            },
            {
                "operation": {
                    "kind": "puppet_25d_ops",
                    "target": H,
                    "parameters": {"operation": "SETUP_CAMERA_FLATTEN", "flatten_mode": "AUTO_FOV", "target_focal_mm": 85.0, "region_mode": "HEAD"},
                }
            },
        ),
        menu=("anime_toolkit",),
        doc="puppet_25d",
        heading="2.5D Layered Puppet & 2D-Look Anime",
        requires=("angelo.anime_card",),
        suggest="The person asks about Live2D, Live2D Euclid, 2.5D puppets, layered PSD character rigs, attaching a "
                "2D/2.5D head to a 3D body, Guilty Gear wide-angle perspective flattening / uso-parse face distortion "
                "correction, or camera-driven 2D-look cheats on 3D anime characters.",
    ),
    Guide(
        "gsplat_rig",
        "Animated Mesh-to-3DGS & Triangle-Bound Gaussian Splat Studio",
        "Native Blender 5.3 PointCloudType::GSplat pipeline with compiled C++ Geometry Nodes triangle binding (zero "
        "Python per-frame handlers, cross-platform across macOS/Windows/Linux, full Cycles motion_gsplat motion blur): "
        "converts static or rigged/deforming UV-textured meshes into sharp-silhouette Gaussian Splats with Sobel "
        "texture-detail + curvature + silhouette-boundary adaptive density clustering and edge clamping; binds "
        "imported captured 3DGS scans (.ply/.spz) onto proxy or rigged meshes with elbow-bend anisotropic stretch "
        "clamping and real-time Wigner-D L1 SH rotation; toggles blue-to-red density cluster heatmaps; optimizes "
        "splat counts while protecting detail/silhouettes; and bakes 4DGS sequences in compact SPZ v2 or PLY.",
        "Chat bar §1 > Inspect > Game Dev Studio (3DGS Splats tab); View > Angelo > Model > Gaussian Splats (3DGS / 4DGS); F3.",
        "angelo_scene_program operation gsplat_rig_ops with operation INSPECT|MESH_TO_ANIMATED_SPLATS|"
        "BIND_CAPTURED_SPLATS|UPDATE_RIG_PARAMS|DENSITY_HEATMAP|OPTIMIZE_SPLATS|BAKE_4DGS_SEQUENCE|UNBIND_RIG|REMOVE. "
        "Call INSPECT with no target for a scene-wide 3DGS summary. Use MESH_TO_ANIMATED_SPLATS on any rigged/animated/"
        "UV-textured mesh with sampling_mode=ADAPTIVE, silhouette_sharpness=0.75, hide_source=True; use BIND_CAPTURED_SPLATS "
        "to rig an imported 3DGS cloud onto a proxy/character mesh with live Wigner-D L1 SH rotation; use UPDATE_RIG_PARAMS "
        "for partial live rig updates; use DENSITY_HEATMAP to inspect clustering; use OPTIMIZE_SPLATS (keep_ratio=0.5) to thin "
        "flat regions; and use BAKE_4DGS_SEQUENCE for Blender-compatible RUB SPZ v2 or PLY sequences + 4dgs_manifest.json.",
        paths=(("Inspect", "Game Dev Studio"),),
        examples=(
            {
                "operation": {
                    "kind": "gsplat_rig_ops",
                    "target": H,
                    "parameters": {
                        "operation": "MESH_TO_ANIMATED_SPLATS",
                        "target_object": "CharacterHead",
                        "target_splats": 35000,
                        "sampling_mode": "ADAPTIVE",
                        "silhouette_sharpness": 0.75,
                        "attach_rig": True,
                    },
                }
            },
            {
                "operation": {
                    "kind": "gsplat_rig_ops",
                    "target": H,
                    "parameters": {
                        "operation": "BIND_CAPTURED_SPLATS",
                        "target_object": "CapturedScan",
                        "source_mesh": "ProxyRigMesh",
                        "deform_scale_mode": "ANISOTROPIC",
                        "rotate_sh_l1": True,
                    },
                }
            },
        ),
        menu=("game_dev",),
        doc="gsplat_rig",
        heading="Animated Mesh-to-3DGS & Triangle-Bound Splats",
        requires=("angelo.game_dev_card",),
        suggest="The person asks about converting an animated or textured mesh into Gaussian Splats (3DGS), sharp "
                "splat silhouettes, binding or rigging captured 3DGS scans to an armature/mesh, density heatmaps, "
                "optimizing splat counts, or exporting 4DGS SPZ/PLY sequences.",
    ),
    Guide(
        "weathering",
        "Live Procedural Weathering, Proximity Masks, Thin-Shell Decay & Curved Conform Decals",
        "UV-free Geometry Nodes procedural weathering across EEVEE Next and Cycles (identical results on macOS, "
        "Windows and Linux): writes deterministic ground-damp, object-proximity, hemisphere-raycast crevice, "
        "convex edge-wear, upward-slope and overhang-drip masks (angelo_w_*) with adaptive low-poly subdivision; "
        "splices a single lossless reversible Principled BSDF weathering group safe on shared materials (zero "
        "recompiles); drives Scatter Around debris/moss and masked climbing ivy; handles non-manifold thin-shell "
        "dents and rust-hole erosion; and pairs with isometric Conform Wrap decals (decal_place projection='CONFORM') "
        "that wrap pipes, bottles, limbs and corrugated walls up to 180 deg without stretching.",
        "Chat bar §1 > Model > Materials & Paint (Weathering tab); Properties > Object > Angelo Weathering; Decals card (Conform Wrap); F3.",
        "angelo_scene_program operation weathering_ops with operation INSPECT|DIAGNOSE|ADD_MASKS|APPLY_SHADER|"
        "SCATTER_AROUND|GROW_AROUND|SHELL_DECAY|BAKE (bake_mode='MASK_ATLAS'|'PBR')|FREEZE|REMOVE|RECIPE. Presets: RUSTED_CORRUGATED, MOSSY_RUIN, "
        "URBAN_GRIME, DAMP_FLOODLINE, DUSTY_INTERIOR, PEELING_PAINT, SOOT_SCORCH, POST_APOC_SHACK. For stretch-free "
        "curved decals on pipes, bottles or corrugated sheets, call decal_place with projection='CONFORM', angle=175, "
        "crease=75.",
        paths=(("Model", "Materials & Paint"),),
        examples=(
            {
                "operation": {
                    "kind": "weathering_ops",
                    "target": H,
                    "parameters": {
                        "operation": "RECIPE",
                        "preset": "POST_APOC_SHACK",
                        "target_objects": ["Shack_Walls"],
                        "ground_object": "Terrain",
                        "contact_objects": ["Barrel"],
                        "dent_depth_m": 0.01,
                    },
                }
            },
            {
                "operation": {
                    "kind": "weathering_ops",
                    "target": H,
                    "parameters": {
                        "operation": "SHELL_DECAY",
                        "target_objects": ["Corrugated_Roof"],
                        "dent_depth_m": 0.012,
                        "erosion": 0.25,
                    },
                }
            },
        ),
        menu=("pbr_paint",),
        doc="weathering",
        heading="Live Procedural Weathering & Thin-Shell Decay",
        requires=("angelo.pbr_paint_card",),
        suggest="The person asks about procedural weathering, Damage Control / Decal Control style workflows, rust, "
                "moss, grime, smudge masks, scatter-around debris, aging a scene/shack, thin-shell sheet dents or "
                "rust holes, or curved non-stretching decals on pipes, bottles and corrugated walls.",
    ),
    Guide(
        "motion_ref_deck",
        "Motion Video Reference Deck (MoveSpirit-grade multi-clip video grid, sync & draw-over)",
        "Cross-platform (macOS/Windows/Linux) multi-clip video and image reference deck hosted inside Animator Pack: "
        "organizes tabbed 1X1/2X1/2X2/3X3 reference boards with tag filtering, timeline-synced or independent playback "
        "(REAL_TIME / FRAME_FOR_FRAME, speed, in/out A-B scrub strip, H/V flip, Rec.709 grayscale, composition & "
        "balance plumb guides, zoom/pan, hover hotkeys), frame-bound & onion-skinned draw-over annotations "
        "(FREEHAND, LINE, ARROW, ARC, TRAJECTORY, TEXT beat notes), passive 2D GPU viewport deck, and headless "
        "CONTACT_SHEET (in-memory Image readable via angelo_view) & EXPORT_FRAMES.",
        "Chat bar §1 > Rig > Animator Pack (Trails / Ref Deck tab); F3 > Animator Pack.",
        "angelo_scene_program operation motion_ref_deck_ops with operation INSPECT|BOARD_EDIT|CLIP_ADD|CLIP_SET|"
        "CLIP_REMOVE|PLAYBACK_SET|ANNOTATE|CONTACT_SHEET|EXPORT_FRAMES; or bpy.ops.angelo.motion_ref_deck_overlay / "
        "angelo.motion_ref_deck_add_file. Use CONTACT_SHEET to inspect video reference frames headless via "
        "angelo_view(image='IMAGE:Angelo_RefDeck_Sheet').",
        paths=(("Rig", "Animator Pack"),),
        examples=(
            {
                "operation": {
                    "kind": "motion_ref_deck_ops",
                    "target": H,
                    "parameters": {"operation": "INSPECT"},
                }
            },
            {
                "operation": {
                    "kind": "motion_ref_deck_ops",
                    "target": H,
                    "parameters": {"operation": "CLIP_SET", "clip_id": "clip_1", "grayscale": True, "guide_mode": "PLUMB_LINE", "plumb_x": 0.5},
                }
            },
            {
                "operation": {
                    "kind": "motion_ref_deck_ops",
                    "target": H,
                    "parameters": {"operation": "CONTACT_SHEET", "columns": 4, "tile_size": 256},
                }
            },
        ),
        menu=("animator_pack",),
        doc="animator_pack",
        heading="Motion Video Reference Deck",
        requires=("angelo.animator_pack_card",),
        suggest="The person asks for MoveSpirit, a video reference grid, side-by-side motion reference playback, "
                "frame-stepping or flipping reference video, draw-over annotations on footage, or contact sheets.",
    ),
    Guide(
        "cornea_eye",
        "Real-Time Cornea & Eye Studio (Refraction, Iris Caustics & Eyeshine)",
        "Clean-room real-time eye studio delivering analytical single-mesh Snell cornea refraction onto a recessed "
        "concave iris bowl, refraction-folded per-light iris caustics, tapetum-lucidum retro-reflection eyeshine "
        "(EEVEE Light Accumulation + Cycles Toon/Glossy dual output, zero OSL), closed-form round/slit pupils, "
        "seamless procedural stroma + portrait iris image binding, parametric eyeball pairs, GNM/avatar eye upgrades, "
        "glTF/VRM/Quest fallback baking, and MIT runtime shaders for VRChat Built-in, Unity URP, Godot 4, UE5 & Three.js TSL.",
        "Chat bar §1 (Cornea & Eyes tab), View > Angelo, or F3 > Character Studio.",
        "angelo_scene_program operation cornea_eye_ops with operation INSPECT|DETECT|BUILD_PAIR|APPLY_MATERIAL|"
        "UPGRADE|SET_IRIS_IMAGE|BAKE_FALLBACK|EXPORT_RUNTIME|RESTORE. Use BUILD_PAIR for anatomical eyeballs, "
        "UPGRADE to add non-destructive cornea refraction & gaze UVs to GNM/VRChat/VRM eyes, SET_IRIS_IMAGE to bind "
        "char_portrait_skin_bake's polar iris texture, BAKE_FALLBACK for glTF/VRM/VRChat Quest maps, and "
        "EXPORT_RUNTIME for MIT VRChat/URP/Godot/UE5/Three.js shaders.",
        paths=(("Model", "Character Studio"),),
        examples=(
            {
                "operation": {
                    "kind": "cornea_eye_ops",
                    "target": H,
                    "parameters": {"operation": "BUILD_PAIR", "preset": "HUMAN_BLUE"},
                }
            },
            {
                "operation": {
                    "kind": "cornea_eye_ops",
                    "target": H,
                    "parameters": {"operation": "EXPORT_RUNTIME", "targets": ["VRCHAT_BUILTIN", "UNITY_URP"], "dry_run": True},
                }
            },
        ),
        menu=("char_studio",),
        doc="cornea_eye",
        heading="Cornea & Eye Studio",
        requires=("angelo.char_studio_card",),
        suggest="The person asks about realistic or VRChat cornea shaders, eyeball refraction, iris parallax, "
                "iris caustics, tapetum eyeshine / retro-reflection, feline/reptile slit pupils, or cross-engine eye shaders.",
    ),
    Guide(
        "twist_corrective",
        "Limb Twist Ramp & Game-Ready Corrective Bones",
        "Splits or adopts limb twist bones (Forearm, UpperArm, Thigh, Shin; N=2..6) as sibling deform children preserving "
        "UE5/Unity/Godot direct parent hierarchies, drives them gimbal-free in pure C Simple Expressions (SWING_TWIST_Y / "
        "projected quaternion twist), redistributes skin weights via an anisotropic harmonic Laplace solver into monotonic "
        "'coil-spring' edge-loop ramps (<=4 influences, preserving neighboring joint blends), and builds volume-preserving "
        "game-ready corrective bones (HIP_GLUTE, HIP_FRONT_CROTCH, SHOULDER_DELTOID, SHOULDER_AXILLA, ELBOW, KNEE, WRIST, "
        "FULL_BODY, CUSTOM) with roll-invariant C drivers, donor-only geodesic weight carving, LBS validation, visual baking, "
        "and exact reversible removal.",
        "Chat bar §1 > Rig > Geodesic Skinning & Playback (Twist & Correctives tab); F3 > Geodesic Skinning & Playback.",
        "angelo_scene_program operation twist_corrective_ops with operation INSPECT|DIAGNOSE|PLAN|BUILD_TWIST|ADOPT_TWIST|"
        "SMOOTH_RAMP|BUILD_CORRECTIVES|VALIDATE_DEFORM|BAKE|REMOVE. Use BUILD_TWIST (or ADOPT_TWIST on Rigify/UE5 twist chains) "
        "with limbs=['FOREARM'|'UPPER_ARM'|'THIGH'|'SHIN'|'ALL'], twist_count=2..6 (or omit for auto 97% LBS radius retention), "
        "twist_mode='AUTO'|'DISTAL'|'PROXIMAL'|'BOTH', and basis='LINEAR'|'SMOOTHSTEP'. Use BUILD_CORRECTIVES with "
        "presets=['FULL_BODY'|'HIP_GLUTE'|'HIP_FRONT_CROTCH'|'SHOULDER_DELTOID'|'SHOULDER_AXILLA'|'ELBOW'|'KNEE'|'WRIST'|'CUSTOM']. "
        "Use VALIDATE_DEFORM to measure LBS ring uniformity, linearity, cross-section radius retention, joint volume, and UE5/Unity/Godot "
        "hierarchy compliance; BAKE to bake visual deform keys; REMOVE for exact reversible teardown.",
        paths=(("Rig", "Geodesic Skinning & Playback"),),
        examples=(
            {
                "operation": {
                    "kind": "twist_corrective_ops",
                    "target": H,
                    "parameters": {"operation": "BUILD_TWIST", "limbs": ["FOREARM"], "twist_count": 3, "basis": "LINEAR"},
                }
            },
            {
                "operation": {
                    "kind": "twist_corrective_ops",
                    "target": H,
                    "parameters": {"operation": "BUILD_CORRECTIVES", "presets": ["HIP_GLUTE", "HIP_FRONT_CROTCH", "ELBOW", "KNEE"]},
                }
            },
        ),
        menu=("skin_voxel",),
        doc="twist_corrective",
        heading="Limb Twist Ramp & Game-Ready Corrective Bones",
        requires=("angelo.skin_voxel_card",),
        suggest="The person asks about forearm twist weight painting, candy-wrapper pinch fixes, coil-spring edge-loop "
                "twist ramps, upper-arm/thigh counter-twist bones, or game-ready corrective bones for glutes, hips, crotch, "
                "elbows, knees, shoulders, or wrists.",
    ),
    Guide(
        "painterly_foliage",
        "Painterly Foliage & Stylized Canopy Studio",
        "End-to-end stylized anime/painterly 3D trees, bushes, hedges, and painted clouds (zero ML weights, "
        "identical across macOS/Windows/Linux): generates multi-lobe stylized trees (space-colonized S-bend trunks "
        "with pipe-model branching and metaball-unioned canopy volumes) or dresses any user-sculpted canopy proxy "
        "mesh with cupped 9-vertex chamfered brush-cutout cards via a live Geometry Nodes modifier "
        "(ANGELO_PAINTERLY_FOLIAGE) that transfers smooth proxy surface normals onto every leaf card, paired with "
        "deterministic defringed 2x2 brushstroke alpha atlases, an OKLCh warm-lit/cool-shadow dual EEVEE 5.3 "
        "NPR/Cycles Toon foliage shader with backface normal un-flipping and Cycles bounce auto-tuning, non-destructive "
        "restyling of existing trees (RESTYLE_MESH), and game-ready LOD0-LOD3 baking with baked custom split normals, "
        "per-card pivot UVs, vertex colors, and portable glTF MASK/FBX export.",
        "Chat bar §1 (Painterly Foliage tab); Foliage Studio (Biomes tab); "
        "View > Angelo > Model > Painterly Foliage; F3.",
        "angelo_scene_program operation painterly_foliage_ops with operation INSPECT|CREATE_TREE|DRESS_PROXY|"
        "RESTYLE_MESH|SET_PARAMS|BAKE_GAME_READY|REMOVE. Call INSPECT with no target for a scene-wide painterly "
        "foliage summary and diagnostics. Use CREATE_TREE with preset BROADLEAF|SAKURA|PINE_TIERS|CYPRESS|BUSH|CLOUD, "
        "brush_style GOUACHE_CLUSTER|ANIME_CRISP|SAKURA_BLOSSOM|PINE_DAB|CLOUD_PUFF|CUSTOM, and palette "
        "SUMMER_MEADOW|SPRING_SAKURA|AUTUMN_MAPLE|ALPINE_PINE|GOLDEN_HOUR|ANIME_CLOUD; use DRESS_PROXY on any "
        "sculpted or metaball proxy mesh; use RESTYLE_MESH to upgrade an existing tree mesh with smooth canopy-lobe "
        "normals and painterly NPR shading; use SET_PARAMS for partial live updates; and use BAKE_GAME_READY to "
        "produce custom-normal LOD0-LOD3 meshes and portable .glb/.fbx exports.",
        paths=(("Create", "Render", "Anime & Stylized"),),
        examples=(
            {
                "operation": {
                    "kind": "painterly_foliage_ops",
                    "target": H,
                    "parameters": {
                        "operation": "CREATE_TREE",
                        "preset": "BROADLEAF",
                        "brush_style": "GOUACHE_CLUSTER",
                        "palette": "SUMMER_MEADOW",
                        "height_m": 6.5,
                    },
                }
            },
            {
                "operation": {
                    "kind": "painterly_foliage_ops",
                    "target": H,
                    "parameters": {
                        "operation": "DRESS_PROXY",
                        "proxy_object": "CanopyProxy",
                        "brush_style": "ANIME_CRISP",
                        "palette": "SPRING_SAKURA",
                    },
                }
            },
        ),
        menu=("anime_toolkit",),
        doc="painterly_foliage",
        heading="Painterly Foliage & Stylized Canopies",
        requires=("angelo.anime_card",),
        suggest="The person asks for anime, painterly, hand-painted, or gouache-style 3D trees, bushes, "
                "hedges, or clouds, smooth canopy normal transfer on leaf cards, dressing a sculpted proxy volume "
                "with stylized foliage, restyling an existing tree as painterly, or baking game-ready stylized trees.",
    ),
    Guide(
        "body_jiggle",
        "Body Jiggle (Breast & Butt Soft-Tissue Secondary Motion)",
        "One-click anatomically grounded breast and butt jiggle physics (cross-platform macOS/Windows/Linux, zero "
        "Python per-frame handlers, deterministic scrubbing & Cycles/EEVEE motion blur): anisotropic piecewise damped "
        "oscillator with exact periodic loops, cut clamping, gravity compensation, asymmetric ribcage/pelvis/cleavage "
        "limits, multi-axis volume-preserving squash-and-stretch, and Flesh coexistence. Three modes: MESH (default "
        "AUTO; zero rig edits via Empties + Geometry Nodes keeping fitted garments in lockstep), BONE (reuses Rigify/"
        "VRM/VRoid/MMD/DAZ/CC4 bones or injects zero-drift leaf bones, Action OFFSET-layer baking, and VRM 1.0/VRChat/"
        "Godot 4.6+/UE5 export), and COUPLED_IPC (two-way Exact IPC frictional contact between volumetric FLESH_TISSUE "
        "and loose/multi-zone garments on Metal/CUDA/CPU with free neckline draping and gap/cushioning telemetry).",
        "Chat bar §1 (Body Jiggle tab); View > Angelo > Rig > Set Up Body Jiggle; F3 > Set Up Body Jiggle.",
        "angelo_scene_program body_jiggle_ops: INSPECT|SETUP|UPDATE|ADJUST_REGIONS|TEST_BOUNCE|EXPORT_PHYSICS|REMOVE. "
        "SETUP mode='AUTO' (MESH), 'BONE' (engine runtime export), or 'COUPLED_IPC' (cloth_fabric, fabric_zone_mode="
        "UNIFORM|ANATOMICAL, fabric_zones, ipc_substeps), preset=FIRM|NATURAL|SOFT|STYLIZED, support=NONE|LIGHT|FITTED|"
        "TIGHT, amount=0..2, loop=True/False; EXPORT_PHYSICS (VRM|VRCHAT|GODOT|UNREAL|ALL, RUNTIME|BAKED); REMOVE restores weights.",
        paths=(("Rig", "Animator Pack"),),
        examples=(
            {
                "operation": {
                    "kind": "body_jiggle_ops",
                    "target": H,
                    "parameters": {
                        "operation": "SETUP",
                        "mode": "AUTO",
                        "preset": "NATURAL",
                        "support": "NONE",
                    },
                }
            },
            {
                "operation": {
                    "kind": "body_jiggle_ops",
                    "target": H,
                    "parameters": {
                        "operation": "EXPORT_PHYSICS",
                        "export_target": "VRM",
                        "export_mode": "RUNTIME",
                    },
                }
            },
        ),
        menu=("animator_pack",),
        doc="body_jiggle",
        heading="Body Jiggle Studio (Breast & Butt Secondary Motion)",
        requires=("angelo.animator_pack_card",),
        suggest="The person asks about breast jiggle, butt or glute physics, chest bounce, soft-tissue secondary "
                "motion, wiggle bones, spring bones, VRCPhysBone, KawaiiPhysics, or AnimDynamics on a character.",
    ),
    Guide(
        "blend_compact",
        "Compact .blend & Reversible .angelo Scene / Bundle Codec",
        "Profile scene size in memory (with named top assets) and shrink files across macOS, Windows, and Linux in "
        "two safe, non-destructive formats: stock-Blender-compatible .blend (default LOSSLESS = zero quality loss: "
        "orphan purge, full-attribute Mesh/Image dedup, CORNER->POINT, pixel-exact WebP/EXR-PIZ + seekable/LDM Zstd; "
        "optional PERCEPTUAL/AGGRESSIVE: safe ORM pack, lossless Normal/ORM/Displacement, WebP/AVIF albedo, 16-bit "
        "EXR-DWAA HDRIs, origin-safe BitRound, LINEAR-only F-curve cleanup), OR Angelo's smallest reversible .angelo "
        "format (default RAW = 100% bit-exact single scene ANGELO01 or multi-file concurrent bundle ANGBDL01 / .angelo "
        "workspace directory with embedded SHA-256 verification and Save Back to .angelo; optional PERCEPTUAL/AGGRESSIVE). "
        "Includes zero-Blender Angelo Lite converter (`angelo convert`, `angelo lite convert`, `angelo_convert.py`).",
        "File > Export > Compact .blend / .angelo Scene (or Save Back to .angelo); File > Import > Open / Unpack .angelo Scene; "
        "Chat bar §1 (Doctor tab); View > Angelo > Inspect & Export; F3.",
        "angelo_scene_program operation blend_compact_ops with operation ANALYZE|COMPACT_BLEND|ENCODE_ANGELO|"
        "DECODE_ANGELO|VERIFY_ANGELO. Call ANALYZE (zero-side-effect in-memory profile, or exact_scan=True) on the "
        "active scene or on-disk .blend/.angelo/folder. Use ENCODE_ANGELO (default preset=AUTO -> bit-exact RAW; "
        "bundle_mode AUTO|SINGLE|BUNDLE|DIRECTORY, include_linked_libraries=True, main_member=...) for reversible "
        ".angelo archives, or COMPACT_BLEND (default AUTO -> LOSSLESS; optional PERCEPTUAL|AGGRESSIVE, seekable=True, "
        "seek_frame_mb=1..15) for plain stock .blend. Refuses overwriting existing targets unless overwrite=True. "
        "Use DECODE_ANGELO (unpack_mode BLEND|ANGELO_DIR) or VERIFY_ANGELO for SHA-256 verified restore.",
        paths=(("Render", "Takes & Render Queue"),),
        examples=(
            {"operation": {"kind": "blend_compact_ops", "target": H, "parameters": {"operation": "ANALYZE"}}},
            {"operation": {"kind": "blend_compact_ops", "target": H,
                           "parameters": {"operation": "ENCODE_ANGELO", "output_path": "scene.angelo", "preset": "RAW"}}},
        ),
        menu=("takes",),
        doc="blend_compact",
        heading="Compact .blend & .angelo Scene Codec",
        requires=("angelo.takes_card", "angelo.save_compact_blend", "angelo.open_angelo_scene"),
        suggest="The person wants to reduce .blend file size, compress or shrink a Blender scene, save or open a "
                "compact .angelo file or multi-file concurrent .angelo bundle, or convert between .blend and .angelo.",
    ),
    Guide(
        "treegen_botany",
        "TreeGen Native Botany (2,137 Procedural Species, Turf, Soil & Ocean PBR)",
        "Native C++23 procedural botany, ground turf/soil, and tiling Phillips/Tessendorf ocean water PBR studio "
        "(vendored MIT extern/treegen matching ProcThreeTree v2.25.0, fused into bf_intern_angelo_treegen across "
        "macOS, Windows, and Linux): grows 2,137 deterministic species (trees, shrubs, flowers, ferns, crops, grasses, "
        "fungi, water plants, and rocks — including southern African trees and New Zealand flora with diacritic-tolerant "
        "ASCII lookup), 3-part broken/pollarded cut-wood rings, bamboo stem/blade overrides, Level-0 PBR finishing "
        "(delighted albedo, OpenGL +Y normals, glTF ORM, backlit leaf/soil/water scatter), geometry-only texture reuse, "
        "parametric LOD1/LOD2 + textured octahedral impostors, .treegen recipe import, and 1-click Foliage Studio sync.",
        "Chat bar §1 (Botany tab); 3D Viewport sidebar (N) > Foliage > Botany; F3 > Grow Botanical Asset.",
        "angelo_scene_program operation treegen_studio with operation CATALOG|GROW_PLANT|EDIT_PLANT|BAKE_LODS|"
        "GROW_GROUND|GENERATE_WATER|IMPORT_TREEGEN. Use CATALOG (read-only) to search 2,137 species by query/kind "
        "(diacritics optional: 'Pohutukawa' matches 'Pōhutukawa'); GROW_PLANT for Z-up meshes with hierarchical "
        "wind_mask/wind_rgba, Portable glTF/OpenPBR or Stylized shaders, optional add_lods/include_impostor/add_to_palette; "
        "EDIT_PLANT for fast geometry-only texture reuse; BAKE_LODS for parametric LODs; GROW_GROUND for 9 turf/soil "
        "presets; GENERATE_WATER for tiling ocean PBR; and IMPORT_TREEGEN for .treegen JSON files.",
        paths=(("Model", "Foliage Studio"),),
        examples=(
            {"operation": {"kind": "treegen_studio", "target": H, "parameters": {"operation": "CATALOG", "query": "Oak", "kind": "tree"}}},
            {"operation": {"kind": "treegen_studio", "target": H, "parameters": {"operation": "GROW_PLANT", "species": "English Oak", "height": 11.0, "habit": "old", "add_lods": True}}},
        ),
        menu=("foliage_studio",), doc="scatter", heading="TreeGen Native Botany", requires=("angelo.foliage_studio", "angelo.treegen_grow"),
        suggest="The person wants procedural realistic or stylized trees, shrubs, flowers, ferns, crops, grasses, "
                "fungi, rocks, ground turf, tiling soil, ocean wave PBR, or to import a TreeGen/ProcThreeTree .treegen recipe.",
    ),
    *V400_EXT_GUIDES,
    *V410_GUIDES,
)
