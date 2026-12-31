# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Additional Angelo v4.1.0 feature guide entries (re-exported by ``feature_guide_v410.V410_GUIDES``). NO_NUMPY_OK."""

from .feature_guide_types import H, Guide
from .feature_guide_v410_extra import V410_EXTRA_GUIDES

V410_MORE_GUIDES = (
    Guide(
        "face_temporal_smooth",
        "Adaptive Zero-Phase Facial Temporal Smoothing & GNM Capture Stabilization",
        "Pure-NumPy, zero-phase, region-adaptive facial capture stabilizer (zero SciPy, zero GPU, identical across "
        "macOS, Windows, and Linux) damping idle forehead/brow/cheek/lip/gaze/head jitter across 24-120 fps while "
        "preserving fast blinks, single-eye winks, eye saccades, and speech plosives: runs automatically on GLR-Small "
        "GNM video capture (gnm_head_studio VIDEO_FACE_CAPTURE & mocap_studio_ops VIDEO), imports & stabilizes "
        "external Google GNM OpenXR parameter .npz sequences (params_npz_path, including head rotation), adds "
        "non-destructive STABILIZE_FACE (with Raw/Smooth A-B preview & revert_raw) on gnm_head_studio and "
        "FACE_ADAPTIVE / REVERT_FACE / include_face=True on MoCap Doctor (mocap_studio_ops CLEAN) across OpenXR 68, "
        "ARKit 52, VRM/VRoid/VRChat/MMD shape keys, Face Control Boards, and Quaternion/Euler eye bones, and upgrades "
        "angelo.face_capture & live face recording with Adaptive (Blink-Safe) smoothing.",
        "Chat bar §1 (MoCap > Clean > Stabilize Face / Raw | Smooth / Revert Raw; MoCap > Video > Face Smoothing) or "
        "§2 (Realistic Human Head & Body > Head or Body > Stabilize Face / Raw | Smooth / Revert Raw); Face "
        "Expressions card (Stabilize Face / Import Face Capture > Adaptive); F3 > Animator Pack / Character Studio.",
        "GNM Head/Body: gnm_head_studio(operation='STABILIZE_FACE', head_name|body_object, smoothing='ADAPTIVE'|"
        "'LIGHT'|'STRONG'|'NONE', source='AUTO'|'RAW'|'ACTIVE', revert_raw=False) or VIDEO_FACE_CAPTURE(video_path|"
        "params_npz_path). Other rigs/meshes/boards: mocap_studio_ops(operation='CLEAN', target=..., args={'mode':"
        "'FACE_ADAPTIVE'|'CHECK'|'REVERT_FACE'|'FIX'}). On mocap_studio_ops(VIDEO) pass args.face_smoothing and "
        "args.face_smoothing_strength. Receipts report jitter_reduction_pct, blink_peaks_preserved, "
        "max_blink_peak_drift_frames, eye_bones_smoothed, raw_action, and can_revert; partial frame_start..frame_end "
        "ranges splice non-destructively while preserving outside keys.",
        paths=(("Rig", "Animator Pack"), ("Model", "Character Studio")),
        examples=(
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "STABILIZE_FACE", "head_name": "Angelo_GNM_Head",
                                          "smoothing": "ADAPTIVE"}}},
            {"operation": {"kind": "mocap_studio_ops", "target": H,
                           "parameters": {"operation": "CLEAN", "target": "FaceHero",
                                          "args": {"mode": "FACE_ADAPTIVE", "face_preset": "ADAPTIVE"}}}},
        ),
        menu=("animator_pack", "char_studio"),
        doc="features",
        heading="Adaptive Facial Temporal Smoothing & GNM Capture Stabilization",
        requires=("angelo.animator_pack_card",),
        suggest="The person wants to remove jitter or flicker from Google GNM Head/Body or facial mocap animations "
                "without losing blinks, winks, eye saccades, or subtle brow/lip movements, revert or A/B compare "
                "smoothed facial Actions, stabilize noisy shape-key/control-board F-curves in MoCap Doctor, or "
                "import and smooth external GNM OpenXR .npz captures.",
    ),
    Guide(
        "sparse_apic_fluid",
        "Sparse-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam",
        "Native cross-platform sparse 8x8x8-tiled GPU/CPU APIC liquid simulator (up to 5M particles across macOS "
        "Apple Metal, Windows/Linux NVIDIA CUDA & AMD HIP, and parallel C++17 CPU; Intel oneAPI runs CPU in AUTO and "
        "refuses explicit ONEAPI; zero NVIDIA Warp dependency): zero-sync GPU SSOR-PCG / CPU MGPCG pressure coupled "
        "with ghost-fluid capillary surface tension, adaptive CFL/capillary/viscosity substepping, continuous pour "
        "stream inflow, composed union of scene mesh SDF & analytic lathe vessel colliders (ESPRESSO_CUP/TUMBLER_GLASS/"
        "BOWL), zero-lag watertight Marching Cubes meshing into animated .usdc MeshSequenceCache (with native USD "
        "velocities for Cycles motion blur) + Geometry Nodes pool smoothing, EEVEE=Cycles liquid shaders (ESPRESSO_POUR "
        "crema SSS + 3-scale Voronoi pores, WATER_SPLASH, HONEY_DRIP, MILK_POUR, CHAMPAGNE_FIZZ), outward-normal 3-part "
        "Fresnel surface bubbles & micro-foam specks (fluid_whitewater_sim bubble_mode='SURFACE_BUBBLES'), and native "
        "GPU/CPU BFECC/MacCormack white steam & smoke plumes coupled via same-program $alias to rising liquid pools "
        "with Undo-journaled Cycles volume shading (fluid_vdb_sequence advection_mode='BFECC').",
        "Chat bar §1 (Fluids, Particles & Expressions > Simulation tab); F3 > Fluids, Particles & Expressions.",
        "Use fluid_liquid_sim with operation='INSPECT_APIC' (read-only backend/capabilities/presets check) or "
        "operation='SIMULATE' with preset-first defaults: preset=ESPRESSO_POUR|WATER_SPLASH|HONEY_DRIP|MILK_POUR|"
        "CHAMPAGNE_FIZZ|CUSTOM, quality_tier=DRAFT|PREVIEW|FINAL|HERO, solver_mode='APIC_SPARSE'|'AUTO', "
        "emitter_mode='POUR_STREAM'|'BLOCK', container_profile=ESPRESSO_CUP|TUMBLER_GLASS|BOWL|NONE, spawn_container=True, "
        "particle_count (up to 5000000), frames (up to 600), surface_tension, kinematic_viscosity, cache_sequence=True "
        "(animated .usdc), alias='cup', and backend='AUTO'|'METAL'|'CUDA'|'HIP'|'CPU'. Chain in the same program via "
        "alias: fluid_whitewater_sim(liquid_object='$cup', bubble_mode='SURFACE_BUBBLES') and "
        "fluid_vdb_sequence(sim_mode='STEAM_PLUME', advection_mode='BFECC', liquid_object='$cup', fast_volume_shading=True).",
        paths=(("Model", "Fluids, Particles & Expressions"),),
        examples=(
            {"operation": {"kind": "fluid_liquid_sim", "target": H,
                           "parameters": {"operation": "INSPECT_APIC"}}},
            {"operation": {"kind": "fluid_liquid_sim", "target": H,
                           "parameters": {"preset": "ESPRESSO_POUR", "quality_tier": "PREVIEW",
                                          "cache_sequence": True, "alias": "cup"}}},
            {"operation": {"kind": "fluid_whitewater_sim", "target": H,
                           "parameters": {"liquid_object": "$cup", "bubble_mode": "SURFACE_BUBBLES",
                                          "bubble_count": 95, "speck_count": 320}}},
            {"operation": {"kind": "fluid_vdb_sequence", "target": H,
                           "parameters": {"sim_mode": "STEAM_PLUME", "advection_mode": "BFECC",
                                          "liquid_object": "$cup", "frames": 48, "fast_volume_shading": True}}},
        ),
        menu=("v30_fluids",),
        doc="features",
        heading="Sparse-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam",
        requires=("angelo.v30_fluids_card",),
        suggest="The person wants high-resolution liquid pouring (espresso, water, honey, milk, champagne) with "
                "surface tension, millions of GPU particles, animated USD liquid caches, realistic 3-part foam/crema "
                "surface bubbles, or detailed BFECC steam/smoke rising from a liquid cup.",
    ),
    Guide(
        "gnm_portrait_head",
        "Portrait-to-Head PBR Bake, 31-mm Sliders & Anchored 3D Facial Hair",
        "100% clean-room, commercial-safe portrait-to-3D-head studio hosted inside Character Studio (Realistic Human "
        "Head & Body) across macOS, Windows, and Linux on Apache-2.0 Google GNM v4.0 (17.8K all-quad UDIM 1001-1007 "
        "head with OpenXR 68 + ARKit 52 + oral anatomy) and built-in CC0 heads — zero non-commercial weights or new "
        "model downloads: 1-5 photo multi-view PHOTO_TO_HEAD (frontal + side/3/4 profiles solved jointly via "
        "Schur-complement GLR-Small with outlier view rejection & expression neutralization), relightable 4-map "
        "BAKE_SKIN_PBR (Base Color + Tangent Normal + Roughness + glTF-ready AO on skin UDIM 1001 via CIE Lab "
        "exposure matching, 3-band spatial frequency fusion, bilateral fill & seamless 3D tri-planar micro-pores), "
        "31 calibrated millimeter anatomical sliders (EDIT_SLIDERS_MM across skull/eyes/ears/nose/cheeks/mouth/"
        "jaw/chin/neck with 10 unilateral _left/_right variants = 51 controls, coupled keep_sliders cross-influence "
        "decoupling, rigid eyeball tracking & non-destructive versioned HISTORY_REVERT), and standalone barycentric-"
        "anchored 3D GROOM_FACIAL_HAIR (eyebrows, eyelashes, mustache, beard, stubble in Blender Hair Curves or "
        "GLB-ready MESH_STRANDS that lock 0.00 mm to skin across every head reshape).",
        "Chat bar §1 (Realistic Human Head & Body inside Character Studio); F3 > Character Studio.",
        "angelo_scene_program operation gnm_head_studio with operation PHOTO_TO_HEAD (photo_paths=[front, left, "
        "right], neutralize_expression=True, bake_pbr=True, pbr_resolution=1024), BAKE_SKIN_PBR (re-bake 4-map "
        "Base Color/Normal/Roughness/AO on UDIM 1001), LIST_SLIDERS (read-only 31-slider mm catalog), "
        "EDIT_SLIDERS_MM (sliders_mm={'jaw_width': -10, 'chin_length': 6, 'ear_size_left': 4}, "
        "keep_sliders=['chin_width'], relative=False), HISTORY_REVERT (version_id='v001'|'PREV'|'BASE'), "
        "INSPECT_HEAD (read-only sliders/history/PBR/facial hair telemetry), and GROOM_FACIAL_HAIR "
        "(facial_hair_preset=BROWS_LASHES|STUBBLE|MUSTACHE|GOATEE|SHORT_BEARD|FULL_BEARD|LONG_BEARD|NONE, "
        "facial_hair_regions={...}, facial_hair_output='CURVES'|'MESH_STRANDS').",
        paths=(("Model", "Character Studio"),),
        examples=(
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "LIST_SLIDERS"}}},
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "INSPECT_HEAD", "head_name": "Angelo_GNM_Head"}}},
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "PHOTO_TO_HEAD", "head_name": "PortraitHero",
                                          "photo_paths": ["/tmp/front.jpg", "/tmp/left_profile.jpg", "/tmp/right_profile.jpg"],
                                          "neutralize_expression": True, "bake_pbr": True, "pbr_resolution": 1024}}},
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "EDIT_SLIDERS_MM", "head_name": "Angelo_GNM_Head",
                                          "sliders_mm": {"jaw_width": -8.0, "chin_length": 5.0, "ear_size_left": 3.0},
                                          "keep_sliders": ["chin_width"]}}},
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "HISTORY_REVERT", "head_name": "Angelo_GNM_Head",
                                          "version_id": "PREV"}}},
            {"operation": {"kind": "gnm_head_studio", "target": H,
                           "parameters": {"operation": "GROOM_FACIAL_HAIR", "head_name": "Angelo_GNM_Head",
                                          "facial_hair_preset": "SHORT_BEARD", "facial_hair_output": "CURVES"}}},
        ),
        menu=("char_studio",),
        doc="features",
        heading="Portrait-to-Head PBR Bake, 31-mm Sliders & Anchored 3D Facial Hair",
        requires=("angelo.char_studio_card",),
        suggest="The person wants to build a textured 3D head from 1-5 portrait/side photos with base-color, normal, "
                "roughness and AO maps, sculpt realistic facial anatomy in exact millimeters (jaw, chin, nose, ears, "
                "cheeks, eyes, neck) with L/R asymmetry, keep constraints and version rollback, or add 3D eyebrows, "
                "eyelashes, mustache, beard or stubble that follow head edits automatically.",
    ),
    Guide(
        "anisotropic_scratches",
        "Anisotropic Micro-Scratches & Directional Surface Imperfections (Native Shader Node & Weathering)",
        "Clean-room infinite-resolution directional micro-scratches across macOS, Windows, and Linux: native "
        "C++/EEVEE-BSL/Cycles-SVM/OSL ShaderNodeTexAngeloScratches node (5 patterns: FINE_WIPE, BRUSHED_FINISH, "
        "RANDOM_HANDLING, CIRCULAR_POLISH, TURNED_METAL with correlated crossing winners, pixel-footprint "
        "anti-aliasing, and canonical highlight-spread tangent H = N x S), reversible shared-material-safe "
        "weathering_ops scratches splice (8 presets, per-object zero-recompile knobs, independent REMOVE "
        "effect='SCRATCHES', honest Cycles vs EEVEE capability badges, explicit Coat approximation with exact "
        "Principled->Glossy sign conversion), and filter-safe double-angle external RGB EXR / glTF anisotropy "
        "import.",
        "Chat bar §1 (Materials & Paint > Weathering > Scratches); Shader Editor > Add > Texture > Angelo Scratches; "
        "Properties > Object > Angelo Weathering.",
        "Use weathering_ops with operation='APPLY_SHADER' and scratches={preset: 'FINE_WIPE'|'BRUSHED_FINISH'|"
        "'RANDOM_HANDLING'|'CIRCULAR_POLISH'|'TURNED_METAL'|'HEAVY_SCUFF'|'CLEARCOAT_SWIRLS'|'WIPED_GLASS', "
        "source: 'PROCEDURAL'|'SCRATCH_RGB'|'GLTF_ANISOTROPY', surface: 'AUTO'|'BASE'|'COAT'|'GLASS', "
        "amount, density, width_m, length_m, direction_deg, anisotropy, roughness, relief, fallback: 'REFUSE'|"
        "'ALLOW_APPROXIMATION'}; inspect engine/tangent/coat telemetry via operation='INSPECT'; remove only "
        "scratches via operation='REMOVE', effect='SCRATCHES'; or wire TEX_ANGELO_SCRATCHES directly in shader_nodes.",
        paths=(("Model", "Materials & Paint"),),
        examples=(
            {"operation": {"kind": "weathering_ops", "target": H,
                           "parameters": {"operation": "APPLY_SHADER", "target_objects": ["WatchCase"],
                                          "scratches": {"preset": "CIRCULAR_POLISH", "surface": "BASE", "amount": 0.55}}}},
            {"operation": {"kind": "weathering_ops", "target": H,
                           "parameters": {"operation": "REMOVE", "effect": "SCRATCHES", "target_objects": ["WatchCase"]}}},
        ),
        menu=("pbr_paint",),
        doc="features",
        heading="Anisotropic Micro-Scratches & Directional Surface Imperfections",
        requires=("angelo.pbr_paint_card",),
        suggest="The person wants realistic directional micro-scratches, brushed or turned metal streaks, polish "
                "swirl marks, wiped glass hairlines, anisotropic surface imperfections, or importing packed RGB "
                "anisotropic scratch EXR or glTF anisotropy maps.",
    ),
    Guide(
        "yarn_tailoring",
        "True Folded Pleats, Render-Time 3D Yarn Weave & Cloth Physics Sweep",
        "Production-grade digital tailoring hosted inside Garment Studio across macOS, Windows, and Linux: "
        "(1) True overlapping 2D-flat-strip folded pleats on garment_pattern_create (PLEATED_SKIRT / ALINE_SKIRT "
        "with pleat_style=KNIFE|BOX|INVERTED_BOX|ACCORDION|WAVE and pleat_depth_ratio, exact 1:1 unfolded metric "
        "UVMap, zero initial self-crossings, waistband pinning, and per-edge fold_edge_angles) paired with "
        "localized Exact IPC crease-only fold_memory and stiffness_scale (deformable_physics_sim); "
        "(2) Non-destructive render-time 3D Yarn Weave (garment_procedural_shell YARN_WEAVE_ADD/REMOVE/INSPECT) "
        "binding UV-calibrated warp/weft woven or knit polylines (PLAIN, TWILL_2_2, TWILL_3_1, SATIN_4, BASKET_2_2, "
        "JERSEY_KNIT, RIB_KNIT, woven hem_stripes, plaid, micro-fuzz) live onto simulated cloth via native Blender "
        "5.3 GeometryNodeSampleUVSurface with GeometryNodeIsViewport LOD and CURVES/TUBE_MESH rendering; "
        "(3) Multi-variant Cloth Physics Parameter Sweep (deformable_physics_sim PARAM_SWEEP / APPLY_SWEEP_VARIANT / "
        "CLEAR_SWEEP) running 2-9 stiffness x fold_memory or fabric drapes with quantitative pleat_retention_pct / "
        "hem_flare_radius_mm telemetry and optional labeled 3D side-by-side comparison grid.",
        "Chat bar §1 (Garment Studio: Pleat Style, Patterns > Sweep 2x3 Grid / Exact IPC Bake, Trim > 3D Yarn Weave); "
        "F3 > Garment Studio.",
        "Use garment_pattern_create(block='PLEATED_SKIRT', pleat_count=12, pleat_style='KNIFE'|'BOX'|'INVERTED_BOX'|"
        "'ACCORDION', pleat_depth_ratio=0.7) for true overlapping flat-strip pleats; simulate with "
        "deformable_physics_sim(operation='SIMULATE_TIMELINE', solver_mode='IPC_EXACT', fold_memory=0.75, "
        "stiffness_scale=1.0) or run operation='PARAM_SWEEP' (sweep_stiffness=[0.4,1.0,2.5], sweep_fold_memory=[0.15,0.8], "
        "spawn_grid=True), inspect via read-only operation='INSPECT_SWEEP', then APPLY_SWEEP_VARIANT(variant_index=...); "
        "and attach hero macro 3D fibers via garment_procedural_shell(operation='YARN_WEAVE_ADD', weave_pattern='TWILL_2_2', "
        "coverage='ROI_PATCH'|'FULL', hem_stripes=2, fuzz_density=0.25, render_mode='CURVES'|'TUBE_MESH') or read-only YARN_WEAVE_INSPECT.",
        paths=(("Model", "Garment Studio"),),
        examples=(
            {"operation": {"kind": "garment_pattern_create", "target": None,
                           "parameters": {"alias": "skirt", "body_object": H, "block": "PLEATED_SKIRT",
                                          "pleat_count": 12, "pleat_style": "KNIFE", "pleat_depth_ratio": 0.7}}},
            {"operation": {"kind": "deformable_physics_sim", "target": "$skirt",
                           "parameters": {"operation": "SIMULATE_TIMELINE", "solver_mode": "IPC_EXACT",
                                          "colliders": [H], "pin_group": "angelo_pin", "frames": 12,
                                          "fold_memory": 0.75, "bake_mode": "SHAPE_KEYS"}}},
            {"operation": {"kind": "garment_procedural_shell", "target": "$skirt",
                           "parameters": {"operation": "YARN_WEAVE_ADD", "weave_pattern": "TWILL_2_2",
                                          "coverage": "ROI_PATCH", "hem_stripes": 2, "fuzz_density": 0.25}}},
        ),
        menu=("garment_studio",),
        doc="features",
        heading="True Folded Pleats, Render-Time 3D Yarn Weave & Cloth Physics Sweep",
        requires=("angelo.garment_studio_card",),
        suggest="The person wants real overlapping knife/box/accordion pleated skirts with crease fold memory in "
                "Exact IPC cloth physics, fiber-level 3D woven/knitted warp & weft yarn curves bound to animated "
                "cloth without simulating millions of polygons, or a side-by-side stiffness vs fold-memory cloth sweep.",
    ),
    Guide(
        "toumeikan_anime",
        "Translucent Anime Film Look, Through-Bangs Transparency & Bone-Radial Normals",
        "Clean-room translucent ('Toumeikan' / lineless film) anime character pipeline across macOS, Windows, and "
        "Linux (EEVEE Next = Cycles, zero Goo Engine patches, zero Python frame handlers): "
        "(1) Native Through-Bangs eye/lash/brow transparency (puppet_25d_ops SETUP_THROUGH_BANGS / TOGGLE_THROUGH_BANGS) "
        "using compiled Blender 5.3 Geometry Nodes (Angelo_ThroughBangs_GN) raycasting against live hair/bangs along "
        "the active camera ray (0.0 px perspective shift) with head-angle profile fade, camera-ray-only shadowless "
        "overlay shading, and MIT Unity URP / UE5 / Godot 4 / Three.js stencil & depth shaders; "
        "(2) Deformation-immune Bone-Radial GN smooth normals (anime_face_normals mode='BONE_RADIAL', "
        "Angelo_BoneRadialNormals_GN) anchored to the posed Head bone plus CORNER angelo_smooth_normal storage "
        "feeding ridge-safe rim lighting (zero polygon-crease spikes); "
        "(3) TOUMEIKAN translucent anime cel style (soft pastel terminator, backlit forward-scatter wrap, ridge-safe "
        "rim), TOUMEIKAN_POM layered tangent-space parallax hair luster + bang-tip skin bleed (stylized_hair_highlight), "
        "and 3-elevation RGB Face SDF (R=eye-level, G=overhead, B=under-lit in anime_face_sdf_shader).",
        "Chat bar §1 (Anime & Stylized > Shading & Hair: Translucent Film + Bone-Radial GN; 2D-Look 3D > Through-Bangs) "
        "and §2 (Stylized Hair > Highlight Preset: Translucent POM); F3 > Anime & Stylized.",
        "Use puppet_25d_ops(operation='SETUP_THROUGH_BANGS', through_bangs_parts='LASHES_BROWS'|'LASHES_ONLY'|"
        "'EYES_AND_BROWS', through_bangs_opacity=0.48, hair_object=..., eye_object=...) + TOGGLE_THROUGH_BANGS + "
        "EXPORT_ENGINE_SCRIPTS(include_through_bangs_shaders=True); anime_face_normals(mode='BONE_RADIAL', "
        "armature=..., bone_name='Head', store_smooth_rim=True); anime_cel_shader(style='TOUMEIKAN', "
        "ridge_safe_rim=True, backlit_strength=0.45); stylized_hair_highlight(preset='TOUMEIKAN_POM', "
        "parallax_depth=0.045, skin_bleed_strength=0.35); and anime_face_sdf_shader(multi_elevation=True, "
        "look_preset='TOUMEIKAN').",
        paths=(("Create", "Render", "Anime & Stylized"), ("Model", "Stylized Hair")),
        examples=(
            {"operation": {"kind": "puppet_25d_ops", "target": H,
                           "parameters": {"operation": "SETUP_THROUGH_BANGS", "through_bangs_parts": "LASHES_BROWS",
                                          "through_bangs_opacity": 0.48}}},
            {"operation": {"kind": "anime_face_normals", "target": H,
                           "parameters": {"mode": "BONE_RADIAL", "store_smooth_rim": True}}},
            {"operation": {"kind": "anime_cel_shader", "target": H,
                           "parameters": {"style": "TOUMEIKAN", "bands": 3, "ridge_safe_rim": True, "backlit_strength": 0.45}}},
            {"operation": {"kind": "stylized_hair_highlight", "target": H,
                           "parameters": {"preset": "TOUMEIKAN_POM"}}},
            {"operation": {"kind": "anime_face_sdf_shader", "target": H,
                           "parameters": {"multi_elevation": True, "look_preset": "TOUMEIKAN"}}},
        ),
        menu=("anime_toolkit", "stylized_hair"),
        doc="features",
        heading="Translucent Anime Film Look, Through-Bangs Transparency & Bone-Radial Normals",
        requires=("angelo.anime_card",),
        suggest="The person wants anime eyes, lashes, or eyebrows visible through front hair/bangs, a soft "
                "translucent/lineless anime film shader ('toumeikan'), deformation-immune bone-driven smooth hair/face "
                "normals without Data Transfer creases, ridge-safe rim lighting, parallax layered hair highlights with "
                "skin-bleed bangs, or overhead/under-lit multi-elevation anime face SDF shading.",
    ),
    Guide(
        "parametric_character",
        "Coupled Parametric Character Recipe, Face Curves, Multi-Tier Skirts & Secondary Chains",
        "Cross-platform (macOS/Windows/Linux) coupled parametric anime/stylized character workflow hosted inside "
        "Character Studio, Garment Studio, Anime & Stylized, and Animator Pack (zero net-new top-level MCP verbs, zero new floating "
        "cards): "
        "(1) Live Coupled Character Parameter Graph & Millimeter Cross-Section Spec (char_measure "
        "include_cross_sections=True with ARM_L/ARM_R & facing_axis support -> char_proportion_sculpt with body_fat (-1..1), "
        "cross_section_table_mm fitting, owned _Angelo_ParamBase rest key preventing compounding drift, BVH normal-aware garment "
        "clearance, Darboux-anchored trims/face curves, rest-RGB hair hue shift, and deform-only non-compounding cascade_armature); "
        "(2) Art-Traced Parametric 2D Face Curves & Idol Pupil Shapes (anime_eye_kit face_curve_preset=IDOL_STAR|"
        "SHARP_CAT|SOFT_SHOJO|COOL_ALMOND, face_curves_mm with custom colors, all-quad pupil_shape=CIRCLE|STAR|HEART|DIAMOND with "
        "dedicated accent material, landmark anchoring & barycentric Darboux surface tracking); "
        "(3) 3D-Verified Crossing-Free Coaxial Multi-Tier Pleated Bell Skirts (garment_pattern_create block='PLEATED_SKIRT' "
        "tier_preset=IDOL_4_TIER|PETTICOAT_2_TIER|GOTHIC_3_TIER|ASYMMETRIC_PEPLUM or garment_procedural_shell MULTI_TIER_SKIRT, "
        "continuous unfolded closing-seam UVs, per-tier materials, angelo_pin/angelo_hem/angelo_spring_hem weights) + watertight "
        "Darboux-anchored Costume Haberdashery Trims (garment_procedural_shell COSTUME_TRIM_ADD/INSPECT/REMOVE or garment_trim_shade "
        "costume_trim=RIBBON_BOW|BRAIDED_CORD|EPAULETTE_FRINGE|LACE_RUFFLE|STAR_ORNAMENT); "
        "(4) One-Click Radial Skirt, Coat-Tail, Ribbon & Ponytail Secondary Spring-Bone Chains + Thigh/Pelvis "
        "Colliders (rig_anim_studio_ops SECONDARY_CHAIN_BUILD/INSPECT/REMOVE with verified <=4-influence normalized weights, "
        "per-target bone namespacing, live angelo_vrm.springs & VRM 1.0 Y-up angelo_vrm.colliders, and VRChat/Godot/UE5 descriptors).",
        "Chat bar §1 (Character Studio > Proportions: Coupled Cascade), §2 (Garment Studio > Patterns & Trim: "
        "Multi-Tier Skirt, Costume Trim, Secondary Bones), §3 (Anime & Stylized > Face Curves & Pupils), or §4 "
        "(Animator Pack > Rig & Sculpt > Secondary Spring Chains).",
        "Measure millimeter profile: char_measure(include_cross_sections=True). Build multi-tier skirt with $alias: "
        "garment_pattern_create(alias='idol_skirt', block='PLEATED_SKIRT', tier_preset='IDOL_4_TIER', body_object=...). "
        "Add/inspect/remove trims with $alias: garment_procedural_shell(operation='COSTUME_TRIM_ADD'|'COSTUME_TRIM_INSPECT'|"
        "'COSTUME_TRIM_REMOVE', trim_kind='RIBBON_BOW'|'BRAIDED_CORD'|'EPAULETTE_FRINGE'|'LACE_RUFFLE'|'STAR_ORNAMENT', "
        "trim_zone=..., alias='chest_bow') or garment_trim_shade(costume_trim='RIBBON_BOW'). Add art-traced face curves + "
        "star pupils: anime_eye_kit(face_curve_preset='IDOL_STAR', pupil_shape='STAR'). Apply coupled sculpt + cascade: "
        "char_proportion_sculpt(body_fat=0.4, skirt_length_scale=1.15, cascade_garments=['$idol_skirt'], cascade_trims=['$chest_bow']). "
        "Build/inspect/remove radial spring chains: rig_anim_studio_ops(operation='SECONDARY_CHAIN_BUILD'|"
        "'SECONDARY_CHAIN_INSPECT'|'SECONDARY_CHAIN_REMOVE', target_mesh='$idol_skirt', armature=..., body_object=..., "
        "chain_layout='AUTO'|'RADIAL_SKIRT'|'COAT_TAIL'|'RIBBON_TAILS'|'HAIR_PONYTAIL', chain_count=8).",
        paths=(
            ("Model", "Character Studio"),
            ("Model", "Garment Studio"),
            ("Create", "Render", "Anime & Stylized"),
            ("Rig", "Animator Pack"),
        ),
        examples=(
            {"operation": {"kind": "char_measure", "target": H,
                           "parameters": {"include_cross_sections": True, "cross_section_rings": 48}}},
            {"operation": {"kind": "anime_eye_kit", "target": H,
                           "parameters": {"face_curve_preset": "IDOL_STAR", "pupil_shape": "STAR"}}},
            {"operation": {"kind": "garment_pattern_create", "target": None,
                           "parameters": {"alias": "idol_skirt", "body_object": H, "block": "PLEATED_SKIRT",
                                          "tier_preset": "IDOL_4_TIER", "pleat_count": 12}}},
            {"operation": {"kind": "garment_procedural_shell", "target": H,
                           "parameters": {"operation": "COSTUME_TRIM_ADD", "trim_kind": "RIBBON_BOW",
                                          "trim_zone": "CHEST_CENTER", "alias": "chest_bow"}}},
            {"operation": {"kind": "char_proportion_sculpt", "target": H,
                           "parameters": {"body_fat": 0.4, "skirt_length_scale": 1.15,
                                          "cascade_garments": ["$idol_skirt"], "cascade_trims": ["$chest_bow"]}}},
            {"operation": {"kind": "rig_anim_studio_ops", "target": H,
                           "parameters": {"operation": "SECONDARY_CHAIN_BUILD", "target_mesh": "$idol_skirt",
                                          "body_object": H, "alias": "skirt_rig",
                                          "chain_layout": "RADIAL_SKIRT", "chain_count": 8, "segments_per_chain": 4}}},
        ),
        menu=("char_studio", "garment_studio", "anime_toolkit", "animator_pack"),
        doc="features",
        heading="Coupled Parametric Character Recipe, Face Curves, Multi-Tier Skirts & Secondary Chains",
        requires=("angelo.char_studio_card",),
        suggest="The person wants live coupled body_fat / proportion sliders that cascade cleanly onto clothes, "
                "trims, hair, and rig without drift, millimeter cross-section body measurement/fitting from 2D art, "
                "art-traced parametric anime face curves or star/heart pupils, multi-tier pleated idol/maid/gothic "
                "bell skirts, barycentric-anchored costume ribbons/cords/epaulettes/lace/stars, or one-click radial "
                "skirt/coat/ribbon spring-bone chains with thigh colliders for VRM/VRChat/Godot/UE5.",
    ),
    Guide(
        "robust_weight_transfer",
        "Robust Skin Weight Transfer via Harmonic Weight Inpainting",
        "Clean-room, cross-platform (macOS/Windows/Linux) native C++17 Eigen + NumPy harmonic skin weight "
        "transfer (no external SciPy/libigl wheels) hosted inside Geodesic Skinning & Playback (Transfer tab), "
        "Clothing Refit (Robust Inpaint mode & Transfer Weights button), Weight Paint > Weights > Robust Weight "
        "Transfer (Angelo), and F3 > angelo.weight_transfer: transfers bone weights from a rigged body to complex "
        "multi-layered, double-walled, open, or loose garments (vests with inner linings, lapels, thick jackets, "
        "fur trims, detached accessories) without modifying target geometry. Combines positive-conductance "
        "cotangent harmonic inpainting (Eigen SimplicialLDLT + equilibrated PCG/NumPy fallback), Cross-Shell "
        "double-wall coupling (1-to-1 hard inner/outer lining ties reducing relative lining drift + soft bridges "
        "+ detached-shell bridging), 3-stage Humanoid Anatomy Guard (AUTO/ON/OFF stopping armpit/thigh bleed), "
        "non-destructive Transfer Mask & Inpaint Mask vertex groups (with invert), locked/garment-only bone "
        "preservation, boundary soft-anchor smoothing, rigid trim preservation, and configurable 0-8 bone influence caps (default 4).",
        "Chat bar §1 (Transfer tab), §2 (Weight Transfer: Robust Inpaint / Transfer Weights button), 3D View > Weight "
        "Paint > Weights > Robust Weight Transfer (Angelo), or F3 > Robust Weight Transfer.",
        "Standalone transfer without geometry edits: skin_weight_layer(operation='TRANSFER', target=garment, "
        "source_object=body, inpaint_mode='POINT'|'SURFACE', anatomy_guard='AUTO'|'ON'|'OFF', transfer_mask='', "
        "invert_transfer_mask=False, inpaint_mask='', invert_inpaint_mask=False, inpaint_threshold=0.5, "
        "max_distance=None, max_normal_angle=60.0, smooth_strength=0.25, max_influences=4, "
        "preserve_rigid_islands=True, bind_armature='AUTO'|'MATCH_SOURCE'|'WEIGHTS_ONLY'). Integrated garment "
        "refit: cloth_refit_avatar / cloth_refit_multilayer with weight_transfer_mode='ROBUST_INPAINT' (plus the same "
        "mask/inpaint params). Direct operator: bpy.ops.angelo.weight_transfer.",
        paths=(
            ("Rig", "Geodesic Skinning & Playback"),
            ("Rig", "Clothing Refit"),
        ),
        examples=(
            {"operation": {"kind": "skin_weight_layer", "target": H,
                           "parameters": {"operation": "TRANSFER", "source_object": H[:-1] + "2",
                                          "inpaint_mode": "POINT", "anatomy_guard": "AUTO",
                                          "smooth_strength": 0.25, "max_influences": 4}}},
            {"operation": {"kind": "cloth_refit_avatar", "target": H,
                           "parameters": {"body_object": H[:-1] + "2", "weight_transfer_mode": "ROBUST_INPAINT",
                                          "inpaint_mode": "POINT", "anatomy_guard": "AUTO"}}},
        ),
        menu=("skin_voxel", "cloth_refit"),
        doc="clothing_refit",
        heading="Robust Skin Weight Transfer via Harmonic Weight Inpainting",
        requires=("angelo.weight_transfer",),
        suggest="The person wants clean one-click skin weight transfer from a rigged body to thick, double-walled, "
                "lined, open, or loose clothing (jackets, vests, collars, fur trims, accessories) without spiky "
                "artifacts, inner/outer lining interpenetration, armpit bleed, or destructive geometry edits, or wants "
                "Transfer Mask / Inpaint Mask vertex-group control over weight transfer.",
    ),
    Guide(
        "pose_gallery_3d",
        "3D Pose Gallery, Reference Pack (Clay/Line Art/Depth) & Photo-to-Pose",
        "Built-in cross-platform (macOS/Windows/Linux) 3D pose authoring, reference pack export, and single-photo "
        "pose lifting across Reference Studio, Animator Pack, MoCap Studio, Photo Drop, and Media Studio Flows: "
        "(1) 84-pose biomechanical 3D Starter Pose Bank (72 single-character poses across 9 categories + 12 "
        "two-character Duo poses with verified <= 0.5 mm hand clasps, 0 intra-body & 0 14x14 inter-character Duo "
        "collisions, runtime target-mesh capsule + BVHTree limb push-out, AAOS ROM clamping, live toggleable "
        "Angelo_PoseROM LIMIT_ROTATION & IK constraints, contrapposto weight balance, automatic finger posing, "
        "mirror symmetry, 0-100% blend, and evaluated-mesh floor locking) working on any Rigify/VRM/Mixamo/UE5/MMD/GNM "
        "armature or full-body sculpted Reference Studio mannequin (Female/Male/Duo); "
        "(2) Non-destructive DEPTH shading pass (linear camera View Z Depth, white near to black far, EEVEE=Cycles), "
        "THREE_QUARTER (3/4) & SIDE views, 1-click PASS_PACK (Clay+LineArt+Depth) and MULTI_ANGLE_PACK "
        "(Front+3/4+Side x 3 passes + pose_pack_manifest.json), and the bundled 'pose_my_character' AI render Flow; "
        "(3) Single-image PHOTO_TO_POSE in mocap_studio_ops & Photo Drop ('Pose character from photo') lifting "
        "any still photo (or offline single-frame keypoints JSON) into an editable 3D body + 42-joint hand pose "
        "with automatic ROM clamping, target-mesh collision push-out, and live joint limits.",
        "Chat bar §1 (Poses tab) and §2 (Pose Library > Starter 3D Pose Bank); "
        "Drop photo onto rigged character > Pose character from photo; Media Studio > Flows > Pose My Character.",
        "Use pose_library_ops(operation='SEARCH_BANK', category=..., query=...) and APPLY_BANK(pose_id=..., "
        "partner_armature=..., mirror=..., blend_factor=..., apply_hands=True, lock_ground=True, enforce_limits=True, "
        "avoid_collisions=True, install_constraints=True), SET_LIMITS(enable_limits=True|False) to toggle live "
        "Angelo_PoseROM constraints & repair arbitrary manual poses, and read-only INSPECT_POSE (ROM, mesh/Duo "
        "collisions, CoM balance, ground gap); ref_sandbox_stage(subject='POSES', pose_id=...) / "
        "ref_sandbox_pose(subject='POSES', pose_id=...) to stage single or Duo mannequins; "
        "ref_sandbox_look(shading='DEPTH'|'LINE_ART'|'DEFAULT', camera_view='FRONT'|'THREE_QUARTER'|'SIDE', "
        "export_pack='PASS_PACK'|'MULTI_ANGLE_PACK', output_dir=...) for multi-pass Control reference packs; "
        "and mocap_studio_ops(operation='PHOTO_TO_POSE', args={'filepath': ..., 'include_hands': True, "
        "'lock_ground': True, 'enforce_limits': True, 'avoid_collisions': True, 'spawn_mannequin': False}).",
        paths=(("Model", "Reference Studio"), ("Rig", "Animator Pack")),
        examples=(
            {"operation": {"kind": "pose_library_ops", "target": H,
                           "parameters": {"operation": "APPLY_BANK", "pose_id": "contrapposto_classic",
                                          "lock_ground": True}}},
            {"operation": {"kind": "ref_sandbox_stage", "target": None,
                           "parameters": {"alias": "pose_mannequin", "subject": "POSES",
                                          "pose_id": "editorial_s_curve", "shading": "DEFAULT"}}},
            {"operation": {"kind": "ref_sandbox_look", "target": H,
                           "parameters": {"shading": "DEPTH", "camera_view": "THREE_QUARTER",
                                          "export_pack": "MULTI_ANGLE_PACK", "output_dir": "pose_pack"}}},
            {"operation": {"kind": "mocap_studio_ops", "target": H,
                           "parameters": {"operation": "PHOTO_TO_POSE",
                                          "args": {"filepath": "pose_ref.png", "include_hands": True,
                                                   "lock_ground": True}}}},
        ),
        menu=("ref_sandbox", "animator_pack"),
        doc="features",
        heading="3D Pose Gallery, Reference Pack & Photo-to-Pose",
        requires=("angelo.ref_sandbox_card", "angelo.animator_pack_card"),
        suggest="The person wants 3D character pose presets (standing, fashion, anime, action, seated, kneeling, "
                "dance, lying, or two-character duo poses), a poseable 3D reference mannequin, Clay + Line Art + "
                "Depth control-pass packs for AI image/video generation, posing their character from a reference "
                "photo (Photo-to-Pose), or auditing pose balance and joint limits.",
    ),
    *V410_EXTRA_GUIDES,
)
