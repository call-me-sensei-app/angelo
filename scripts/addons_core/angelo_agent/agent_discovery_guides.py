# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-source agent discovery guides, MCP resources, and FEATURE catalog search (NO_NUMPY_OK).

Pure standard library (no ``bpy``, ``bmesh``, ``mathutils``, or ``numpy``); identical across
macOS, Windows, and Linux. Feeds:
* built-in runtime instructions (``claude_text``, ``codex_text``, ``antigravity_turns``);
* External MCP & Headless Server MCP instructions + ``resources/list`` / ``resources/read``;
* ``action_signature_card`` studio chooser lines;
* ``angelo_action_catalog_search(scope="FEATURE")`` and ``family_index=true`` priorities.
"""

import json
import re

from .blender_release import RELEASE

# Concise studio-first overview injected into built-in runtimes and MCP instructions.
# Only names read-only discovery tools available to every chat/worker/collaborator.
BUILTIN_STUDIO_SUMMARY = (
    "Angelo Studios beyond stock Blender (prefer studio actions): "
    "Anime (anime_character_base, eyes, SDF/normals, cel/NPR, outlines/LineArt, puppet_25d_ops 2.5D/.psd, painterly_studio_ops, painterly_foliage_ops), "
    "Hair (hair_salon_ops, stylized_hair_*, v3.3 hair_* VRoid/UV/tex/phys/HM, create_hair_cards, groom_stack_ops/Alembic), "
    "Chars/VRoid/VRM/VTuber (vrm_studio_ops, character_conform, rig_transfer, gnm_head_studio, rig_anim_studio_ops, cornea_eye_ops, body_jiggle_ops, char_*, avatar_optimize_ops, garment_pattern_graph, cloth_refit_*), "
    "Unreal 5.9 (ANGELO_UNREAL Lumen/PT; no Epic binaries) + engine_link, "
    "OpenPBR/Paint/Weathering(weathering_ops,decal_place)/TreeGen(treegen_studio 2,137sp)/3DGS(gsplat_rig_ops)/Crowds(crowd_studio_ops)/VFX(vfx_shot_ops)/CineCam(cine_camera_ops)/ProcMotion(proc_motion_ops)/RefDeck(motion_ref_deck_ops)/MoCap(mocap_studio_ops,TTO)/.blend/.angelo(blend_compact_ops)/Sculpt/Retopo/CAD/BIM/Jewelry/Fluids/ExactIPC(deformable_physics_sim)/Jolt5.6(multiphysics_coupled_sim)/Fracture. "
    "Discover: angelo_action_catalog_search(scope=ACTION|TOOL|NODE_TYPE|FEATURE,family_index=true), angelo_agent_capabilities(family=FEATURES)."
)

MCP_RESOURCES_NOTE = (
    "MCP guides (resources/list, resources/read): angelo://guides/beyond-blender (+ anime-and-vroid, vrm-vrma, hair-studio, unreal-and-engines, cad-bim-remodeling, subd-lowlod-modeling, heavy-scene, sparse-apic-fluid, jolt-physics, tailor-airflow-ipc, visual-diagnostics, system-readiness)."
)

SERVER_MCP_INSTRUCTIONS = (
    "Angelo (Hyperbond Studio) headless server on Blender %s.\n"
    "%s\n"
    "Use angelo_server_catalog (scope='ACTION'|'TOOL'|'NODE_TYPE'|'FEATURE', family_index=true) to discover all "
    "310+ native studio actions and tools before running angelo_server_submit_job / angelo_server_session_tool. "
    "Read-only guides are available via resources/read (angelo://guides/beyond-blender, "
    "angelo://guides/anime-and-vroid, angelo://guides/vrm-vrma, angelo://guides/hair-studio, angelo://guides/unreal-and-engines, "
    "angelo://guides/cad-bim-remodeling, angelo://guides/subd-lowlod-modeling, angelo://guides/heavy-scene, "
    "angelo://guides/sparse-apic-fluid, angelo://guides/jolt-physics, angelo://guides/tailor-airflow-ipc, angelo://guides/visual-diagnostics, angelo://guides/system-readiness)."
) % (RELEASE, BUILTIN_STUDIO_SUMMARY)

# Compact single-source studio summaries for --mode headless & --mode unified (<= 1 KB instructions, <= 4 KB Tier-1 card).
HEADLESS_STUDIO_LINE = (
    "Angelo Studios beyond stock Blender: Anime/VRoid/VRM, 4-track Hair (hair_salon_ops, stylized_hair_*, hair_*), "
    "Cloth/Garment, Unreal 5.9 (ANGELO_UNREAL), OpenPBR/CAD/Sim (FEATURES)."
)

HEADLESS_CARD_STUDIO_FOOTER = (
    "Studios(catalog|FEATURE|angelo://guides/*):\n"
    "Anime/VRoid: vrm_studio_ops,anime_character_base,anime_eye_kit,anime_face_sdf_shader,anime_cel_shader,character_conform,rig_transfer\n"
    "Hair: stylized_hair_spec,hair_salon_ops,hair_analyze_strands,hair_strip_uv,hair_texture_studio,hair_hm_studio,create_hair_cards,groom_stack_ops\n"
    "Cloth/IPC/Jolt/UE: garment_pattern_graph,deformable_physics_sim,multiphysics_coupled_sim,proc_motion_ops,cine_camera_ops,gnm_head_studio,ANGELO_UNREAL"
)

# High-signal studio chooser lines appended to action_signature_card.TASK_VERB_CHOOSER.
EXTRA_TASK_VERB_CHOOSER = (
    "- Anime/2.5D/Painterly character & lookdev -> anime_character_base, anime_eye_kit, anime_face_sdf_shader, anime_face_normals, anime_cel_shader, anime_outline, anime_lineart, anime_garment_fit, anime_lighting, anime_character_check, puppet_25d_ops, painterly_studio_ops",
    "- Hair Track 1 (author stylized/anime hair) -> hair_salon_ops(Guide Cage+Salon), stylized_hair_spec, stylized_hair_panel, stylized_hair_wall, stylized_hair_braid, stylized_hair_highlight, stylized_hair_texture, anime_hair_style, anime_hair_strand, hair_multiview_trace, hair_turnaround_compare",
    "- Hair Track 2 (upgrade VRoid/existing hair & strand dynamics) -> hair_analyze_strands, hair_strip_uv, hair_optimize_strands, hair_rhythm_vary, hair_texture_studio, hair_physics_rig, hair_dynamics_sim, hair_refit_avatar, hair_custom_shapekeys, hair_hm_studio",
    "- Hair Track 3 & 4 (AAA Hair Cards & UE5 Groom) -> create_hair_cards, edit_hair_cards, view_hair_cards, inspect_hair_cards; groom_stack_ops, mesh_to_hair_groom",
    "- Characters/VRoid/VRM/VTuber & twist/corrective bones -> vrm_studio_ops, character_conform, rig_transfer, twist_corrective_ops, char_measure, char_proportion_sculpt, char_extremity_detail, char_foot_contact, char_skin_reduce, char_portrait_skin_bake, cornea_eye_ops, char_lod_chain, face_eye_motion, shape_key_sync, shape_key_cleanup, shape_key_batch, avatar_optimize_ops, gltf_conformance_check",
    "- Modular procedural rigs, Reference Layers, layered bone/curve skinning, direct surface posing, Shot Sculpt/Sticky Pin, Delta Mush/RBF/Voronoi, live cage streaming & sequences -> rig_anim_studio_ops (FEATURES: rig_anim_studio, animator_pack)",
    "- Unreal 5.9 RenderEngine (local UE 5.9) & engine links -> property_set(render.engine='ANGELO_UNREAL'), angelo_query(SYSTEM_READINESS/SCENE_SETTINGS), engine_asset_link, vat_livelink_ops, rig_anim_studio_ops(CAGE_STREAM_CONFIG), game_ready_pipeline (FEATURES: unreal_render, engine_link, rig_anim_studio)",
    "- Multi-Person MoCap & Phone VCam (Live, Doctor, C3D, Video->GNM Body/GLR face/tongue/VRM springs, TTO) -> mocap_studio_ops, gnm_head_studio, rig_retarget, pose_library_ops, anim_leg_antipop",
    "- Procedural Humanoid Traversal (exact-time curved arrival, scene-BVH stairs/ramps, ballistic jumps, Traversal Critic, 15 MIT clips, gestures & sparse solver) & Weighted Cinematic Camera (18 rigs, framing ECU..WS/OTS, kerb lift, 96 Hz BVH & cut continuity critic) -> proc_motion_ops, cine_camera_ops (FEATURES: procedural_motion, cine_camera)",
    "- Animation polish (Multi-Pivot, Offset-Layer Anti-Pop, 3-OS Motion Ref Deck) -> anim_motion_tools (MULTI_PIVOT_APPLY/INSPECT, TEMP_PIVOT), anim_leg_antipop (OFFSET_LAYER, KEYFRAMES_ONLY, CURRENT_FRAME), motion_ref_deck_ops",
    "- VFX Shot Studio (OCIO/ACES, Log plates, overscan, 32-bit STMaps, LookDev rig, Shadow Catcher Pro, grain/light wrap, EXR AOVs, Nuke/Fusion bridge, 2.5D projection, clean plate, OTIO/EDL & dailies) -> vfx_shot_ops, camera_studio_ops, render_queue_ops, light_mixer_adjust, scene_take_manage (FEATURES: vfx_shot_studio)",
    "- Wave 3 studios -> vfx_matchmove_ops, bake_skew_cage_ops, cad_sketcher_ops, vehicle_mech_rig_ops, vram_relink_ops, botanical_growth_ops, roads_facades_ops, storyboard_previs_ops, lidar_scan_ops, lookdev_turntable_ops, shader_translate_ops, gsplat_studio_ops",
    "- 3D/4D Gaussian Splats -> gsplat_rig_ops, gsplat_studio_ops (FEATURES: gsplat_rig, splat_mesh)",
    "- Procedural Crowds (10K GN agents, 10 formations incl. Road Sidewalks/Stadium/GPU RVO2, IK actors, Teams, LOD & glTF/VAT) -> crowd_studio_ops (FEATURES: crowd_studio, pro_scene)",
    "- Weathering, Anisotropic Scratches, Decay & Conform Decals -> weathering_ops, decal_place(projection='CONFORM'), fracture_edge_damage (FEATURES: weathering, anisotropic_scratches, decals)",
    "- 3D Painterly brushstrokes (watercolor/gouache/oil/dry-brush, caustic water, paper) & Painterly anime trees -> painterly_studio_ops, painterly_foliage_ops, foliage_studio, anime_cel_shader (FEATURES: painterly_studio, painterly_foliage, foliage_studio, anime_toolkit)",
    "- Procedural 2,137-species trees/shrubs/flowers/ferns/crops/fungi/rocks, turf/soil & ocean wave PBR -> treegen_studio (FEATURES: treegen_botany, foliage_studio)",
    "- Body Jiggle (Mesh GN / Bone Action-layer + VRM/VRChat/Godot/UE5 / Coupled IPC cloth<->tissue) -> body_jiggle_ops (FEATURES: body_jiggle, exact_ipc_physics, flesh, animator_pack)",
    "- Compact .blend & .angelo Codec (profile, bit-exact .angelo single/bundle, stock .blend, `angelo convert` CLI) -> blend_compact_ops (FEATURES: blend_compact, takes)",
    "- CAD/BIM/Revit Remodel & 3-Way Sync (planar clean, z-fighting, PCA instancing, metric UVs, Rev1->Rev2 sync) -> cad_bim_remodel_ops, arch_ifc_io, cad_import_ops(preserve_assembly=True), asset_import(profile='ARCH_ASSEMBLY') (FEATURES: cad_bim_remodel, arch_cad)",
    "- Low-LoD SubD Cages, Bought Assets & Heavy-Scene Stabilizer (SubD audit/retopo/holding loops/bevel-wt/creases + VRAM/light guard) -> subd_cage_ops, mesh_remesh(mode='RETOPOLOGY'), mesh_loop_cut(cuts=2), vram_relink_ops(STABILIZE_SCENE/LIGHT_AUDIT) (FEATURES: subd_cage, takes)",
    "- Edge-native Manifold CSG CAD (zero Blender/Python/GPU -> .glb in ms) -> `angelo lite cad <spec.json> -o <out.glb>` / `angelo_lite_cad`; single-call headless pipelines -> `angelo_scene_program(post={save,preview,measure,assert,checkpoint,export,render}, on_error='COMMIT_PREFIX'|'SKIP')`",
    "- Visual Diagnostics & OpenCV-free QA (2-12 angle turnaround contact sheets, B&W SILHOUETTE + IoU, isolate part inspection, before/after diff heatmap/strip, auto HOTSPOT defect zoom, axis+reference HEATMAP) -> `angelo_view(sheet, shading='SILHOUETTE'|'MATCAP'|'CURVATURE'|'DEPTH', isolate, against, crop='HOTSPOT')` (FEATURES: visual_diagnostics; `angelo://guides/visual-diagnostics`)",
    "- Coding-agent DevX & Mars Acceleration (all 3 OSes) -> APVM-Lite bytecode JIT + native C++17/Metal/CUDA Mars Silicon kernels (`gpu_sim_mars_forge`/`gpu_sim_mars_spatial`) + 9 mesh/RPN kernels (`gear_mesh`/`lathe_mesh`/`arch_mesh`/`tube_mesh`/`loft_mesh`/`stair_mesh`/`radial_tile_mesh`/`heightfield`/`parametric`), `CHRONOS` live token-stream & DAG, `MYCELIUM` detached-Main parallel `zones`, `HYDRA-TREE` in-worker RAM-COW persistent Cycles `variants` tournament, `SILICON-ORACLE` `<1ms` SAH-BVH `ground_object`/`check_clearances`/`auto_frame_camera`, `AUTO-SETTLE` `settle_objects` (`GROUND`/`STACK`/`DRAPE` XPBD), `AETHER-TRACE` fast preview (preserving bit-exact F12 Cycles), `DIFF-LOOKDEV` live GPU mood sweep/`auto_camera`/`fit_mat`, `HYBRID-SOLID` OCCT/Manifold/Metal-CUDA `sdf_*`/`smooth_union` MC, `SILVA-GPU` `grove`/`vine`/`colonize_tree_skeleton`, `ZERO-COPY` UMA GPU heap & `BIFROST` SHM+delta SSG, `GRAMMAR-VAULT` `vault_search`/`vault_use`, `INVERSE-APVM` native RANSAC `decompile_glb_to_apvm`, `SPECULATIVE-3D` local draft LLM + RLVR `blueprint`, zero-lifecycle auto-open, RAM-resident `defer_save`, persistent Cycles `post.render:[...]`, C++20 GLB & O(1) cached digests, TreeGen detail tiers, Studio Profiles, `.ang.json`, `angelo_sdk`, `VALIDATE`, `detail='delta'`/`SLICE`, `post.assert`, `angelo_view(annotate,crop)`, `SCENE_DIFF`/checkpoints, `part` workers, `angelo init-agent`/`schema`, Codex Persistent Mode (`effort='persistent'`)",
    "- Jupitershot Silicon & AI Engine (`JUPITER-01`..`JUPITER-10`, all 3 OSes) -> `PHOTON-ADJOINT` path-replay differentiable PBR/light backprop (`adjoint_match`), `NEURAL-RADIANCE-CACHE` Instant-NGP hash-grid MLP + ReSTIR (`nrc_cache`), `GAUSSIAN-HYBRID-PROXY` bidirectional Mesh<->Relightable 2D/3D Surfels + `.ply` (`surfel_proxy`), `NANITE-DAG-CORE` 128-tri QEM cluster-DAG crack-free LOD (`nanite_lod`), `NVRTC-METAL-GEOM-JIT` live Metal MSL / dynamic NVRTC CUDA fused-SSA kernel JIT (`jit_surface`), `NEURAL-QUAD-RETOPO` 4-RoSy all-quad retopo + ABF++ UV (`retopo_quad`), `DIFF-XPBD-ENGINEERING` implicit adjoint cloth/truss physics (`diff_drape`), `GRAMMAR-LOCKED-RLVR` XGrammar/Outlines CFG bitmask + GBNF + GRPO (`jupiter_grammar_rlvr`), `WORLD-MODEL-TO-APVM` RGB-D/point-cloud -> parametric APVM (`world_compile`), `SWARM-CRDT-SCENE` lock-free Kleppmann Replicated Tree Move + JSON + Peritext CRDT (`jupiter_swarm_crdt`)",
)

# Representative showcase verbs prioritized inside compact family_index (< 2 KB) so studio
# differentiators surface first instead of alphabetical ties.
DOMAIN_REPRESENTATIVE_VERBS = {
    "Cloth, Garment & Hair": (
        "stylized_hair_spec", "hair_salon_ops", "hair_analyze_strands", "create_hair_cards",
        "groom_stack_ops", "garment_pattern_graph", "cloth_refit_avatar", "flex_folds_ops",
    ),
    "Creation & Procedural": (
        "mesh_from_data", "mesh_profile", "generate",
        "scene_assemble", "anime_character_base", "jewelry_ring_build",
    ),
    "Rigging, Bones & Weights": (
        "vrm_studio_ops", "armature_create", "skin_voxel_bind", "twist_corrective_ops",
        "character_conform", "rig_transfer", "rig_anim_studio_ops", "gnm_head_studio", "puppet_25d_ops",
    ),
    "Materials, Shaders & Compositor": (
        "material_pbr_setup", "openpbr_material", "image_to_pbr",
        "photo_peel_ops", "pbr_paint_layer", "anime_cel_shader",
    ),
    "Animation, Keyframes & NLA": (
        "proc_motion_ops", "mocap_studio_ops", "anim_leg_antipop",
        "anim_motion_tools", "pose_library_ops", "motion_ref_deck_ops",
    ),
    "Camera, Lights, World & Render": (
        "cine_camera_ops", "camera_studio_ops", "vfx_shot_ops", "light_mixer_adjust",
        "world_configure", "render_queue_ops",
    ),
    "Physics & Fluids": (
        "multiphysics_coupled_sim", "material_fracture_sim", "fluid_liquid_sim",
        "fluid_whitewater_sim", "fluid_vdb_sequence", "sim_cache_manage",
    ),
    "Scene, Pipeline & Utility": (
        "scene_hygiene_ops", "engine_asset_link", "vat_livelink_ops",
        "game_preflight_export", "usd_stage_edit", "asset_import",
    ),
}

GUIDE_RESOURCES = (
    {"uri": "angelo://guides/beyond-blender", "name": "Angelo Studios Beyond Stock Blender",
     "description": "High-level map of Angelo's built-in 3D studios, Unreal 5.9 RenderEngine, and studio-first routing.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/anime-and-vroid", "name": "Anime, VRoid, VRM & VTuber Character Pipeline",
     "description": "End-to-end Angelo workflow for anime series, VRoid/VRM/PMX imports, shaders, outfits, expressions, and export.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/hair-studio", "name": "Angelo Hair Studio (4 Tracks, 24 Actions)",
     "description": "Decision tree across Stylized Hair authoring, v3.3 Existing/VRoid Hair Upgrade, AAA Hair Cards, and UE5 Groom.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/unreal-and-engines", "name": "Unreal 5.9 RenderEngine (ANGELO_UNREAL) & Game Engine Links",
     "description": "Exact Unreal 5.9 RenderEngine bridge setup, readiness checks, Lumen/Path Tracer, Live Link, Unity, Godot, and Web.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/system-readiness", "name": "Live System Readiness Snapshot",
     "description": "Side-effect-free JSON readiness report for Unreal 5.9 binary detection, GPU backends, packs, voice, and MoCap.", "mimeType": "application/json"},
    {"uri": "angelo://guides/cad-bim-remodeling", "name": "CAD, BIM & Revit Remodeling + 3-Way Revision Sync",
     "description": "Agentic workflow for cleaning Revit/IFC/CAD exports, auto-instancing families, resolving z-fighting, and syncing architect Rev 2 updates without redoing remodeled assets.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/subd-lowlod-modeling", "name": "Low-LoD SubD Control Cages, Bought-Asset Cleanup & Massive-Scene Stability",
     "description": "SubD topology auditing, reverse-SubD & C++ quad retopology cages, holding loops/bevel weights/GPU SubD, and heavy-scene VRAM/light stabilization.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/heavy-scene", "name": "Massive-Scene Stability, OOM Prevention & Lighting Guard",
     "description": "VRAM profiling, EEVEE 4096-tilemap & Cycles Light Tree stabilization, .tx cache, camera-adaptive UDIM downscale, and C++ modifier explosion guards.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/sparse-apic-fluid", "name": "Sparse GPU APIC Liquids, 3-Part Surface Bubbles & BFECC Steam",
     "description": "Preset-first GPU APIC liquid pours (up to 5M particles, Metal/CUDA/HIP + CPU), same-program $alias chaining to Fresnel bubbles and BFECC OpenVDB steam.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/vrm-vrma", "name": "Native VRM 1.0/0.x & VRMA Avatar Studio",
     "description": "Typed vrm_studio_ops and headless .vrm/.vrma import/export workflow covering 55-bone Humanoid starter, lossless MToon, SpringBone physics/baking, expressions, LookAt, and verification.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/jolt-physics", "name": "Jolt 5.6 Multi-Threaded Rigid Bodies & Bonded Destruction",
     "description": "Drop-in multi-threaded double-precision Jolt 5.6.0 Rigid Body World baking (.bphys / playable keyframes), all 8 constraint types, concave auto-decomposition, and bonded fracture.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/tailor-airflow-ipc", "name": "Two-Way Coupled Airflow, Tailor Craft & Multi-Pass IPC",
     "description": "Native Metal/CUDA/HIP/CPU two-way coupled airflow & nozzles, Garment Studio Tailor Craft + Finished View, and multi-pass adaptive Exact IPC refinement.", "mimeType": "text/markdown"},
    {"uri": "angelo://guides/visual-diagnostics", "name": "Native Visual Diagnostics (angelo_view QA)",
     "description": "Zero-OpenCV visual QA on angelo_view: 1-image 2-12 angle contact sheets, 45-deg axes, pure B&W SILHOUETTE, read-only isolate, before/after diff heatmaps, and auto-hotspot zoom.", "mimeType": "text/markdown"},
)

_TOPIC_TO_URI = {
    "beyond-blender": "angelo://guides/beyond-blender",
    "overview": "angelo://guides/beyond-blender",
    "studios": "angelo://guides/beyond-blender",
    "anime-and-vroid": "angelo://guides/anime-and-vroid",
    "anime": "angelo://guides/anime-and-vroid",
    "vroid": "angelo://guides/anime-and-vroid",
    **{k: "angelo://guides/vrm-vrma" for k in ("vrm-vrma", "vrm", "vrma", "mtoon", "springbone", "vrm-humanoid", "vtuber")},
    "hair-studio": "angelo://guides/hair-studio",
    "hair": "angelo://guides/hair-studio",
    "unreal-and-engines": "angelo://guides/unreal-and-engines",
    "unreal": "angelo://guides/unreal-and-engines",
    "engines": "angelo://guides/unreal-and-engines",
    "system-readiness": "angelo://guides/system-readiness",
    "readiness": "angelo://guides/system-readiness",
    "mocap": "angelo://guides/beyond-blender",
    "cad-bim-remodeling": "angelo://guides/cad-bim-remodeling",
    "cad-bim": "angelo://guides/cad-bim-remodeling",
    "revit": "angelo://guides/cad-bim-remodeling",
    "bim": "angelo://guides/cad-bim-remodeling",
    "subd-lowlod-modeling": "angelo://guides/subd-lowlod-modeling",
    "subd": "angelo://guides/subd-lowlod-modeling",
    "low-lod": "angelo://guides/subd-lowlod-modeling",
    "bought-assets": "angelo://guides/subd-lowlod-modeling",
    "heavy-scene": "angelo://guides/heavy-scene",
    "oom": "angelo://guides/heavy-scene",
    "vram": "angelo://guides/heavy-scene",
    "lights": "angelo://guides/heavy-scene",
    "stability": "angelo://guides/heavy-scene",
    "vfx": "angelo://guides/beyond-blender",
    "nuke": "angelo://guides/beyond-blender",
    "fusion": "angelo://guides/beyond-blender",
    "stmap": "angelo://guides/beyond-blender",
    "ocio": "angelo://guides/beyond-blender",
    "aces": "angelo://guides/beyond-blender",
    "dailies": "angelo://guides/beyond-blender",
    "workspace-focus": "angelo://guides/beyond-blender",
    "painterly": "angelo://guides/beyond-blender",
    "watercolor": "angelo://guides/beyond-blender",
    "node-layout": "angelo://guides/beyond-blender",
    "node-auto-layout": "angelo://guides/beyond-blender",
    "nodes": "angelo://guides/beyond-blender",
    "traversal": "angelo://guides/beyond-blender",
    "procedural-motion": "angelo://guides/beyond-blender",
    "stairs": "angelo://guides/beyond-blender",
    "cine-camera": "angelo://guides/beyond-blender",
    "cinematography": "angelo://guides/beyond-blender",
    "cut-continuity": "angelo://guides/beyond-blender",
    **{k: "angelo://guides/beyond-blender" for k in ("mars", "apvm", "forge", "mycelium", "hydra", "oracle", "jupiter", "nanite", "adjoint", "nrc", "restir", "crdt", "rlvr", "abfpp", "xpbd", "ipc", "exact-ipc", "physika", "cosserat", "soft-body", "session-continuity", "session-inherit", "continue-in-new-chat", "crash-recovery")},
    **{k: "angelo://guides/jolt-physics" for k in ("jolt", "jolt-physics", "rigid-body", "bonded-destruction")},
    **{k: "angelo://guides/sparse-apic-fluid" for k in ("sparse-apic-fluid", "apic", "sparse-apic", "espresso-pour", "surface-bubbles", "bfecc-steam", "fluids")},
    **{k: "angelo://guides/tailor-airflow-ipc" for k in (
        "tailor-airflow-ipc", "airflow", "coupled-airflow", "tailor", "tailor-mode", "seam-picker",
        "finished-view", "multipass-ipc", "refine-shells", "sim-pipeline", "sim-nodes", "pipeline-graph",
    )},
    **{k: "angelo://guides/visual-diagnostics" for k in ("visual-diagnostics", "visual-qa", "contact-sheet", "diff-heatmap", "silhouette", "hotspot-crop")},
}

_FEATURE_SYNONYMS = {
    "unreal": ("unreal_render", "engine_link", "rig_anim_studio", "game_dev", "render_engine", "bake_maps"),
    "ue5": ("unreal_render", "engine_link", "rig_anim_studio", "game_dev", "v27_char"),
    "lumen": ("unreal_render", "render_engine"),
    "pathtracer": ("unreal_render", "render_engine"),
    "vroid": ("vrm_export", "anime_toolkit", "stylized_hair", "cloth_refit", "char_studio", "shape_keys"),
    "vrm": ("vrm_export", "anime_toolkit", "char_studio", "shape_keys", "cloth_refit", "face_expressions"),
    "vrma": ("vrm_export", "animator_pack", "anime_toolkit"), "mtoon": ("vrm_export", "anime_toolkit"),
    "springbone": ("vrm_export", "body_jiggle", "animator_pack"),
    "vtuber": ("vrm_export", "anime_toolkit", "puppet_25d", "char_studio", "shape_keys", "face_expressions"),
    "anime": ("anime_toolkit", "puppet_25d", "painterly_foliage", "stylized_hair", "cloth_refit", "char_studio", "shape_keys"),
    "live2d": ("puppet_25d", "anime_toolkit", "face_expressions", "shape_keys"),
    "euclid": ("puppet_25d", "anime_toolkit"),
    "cubism": ("puppet_25d", "anime_toolkit"),
    "spine": ("puppet_25d", "anime_toolkit"),
    "inochi2d": ("puppet_25d", "anime_toolkit"),
    "2_5d": ("puppet_25d", "anime_toolkit"),
    "puppet": ("puppet_25d", "anime_toolkit", "animator_pack"),
    "psd": ("puppet_25d", "anime_toolkit"),
    "2d_look": ("puppet_25d", "anime_toolkit"),
    "guilty_gear": ("puppet_25d", "anime_toolkit"),
    "hair": ("stylized_hair", "hair_card_studio", "anime_toolkit", "v27_char"),
    "angel_ring": ("stylized_hair", "anime_toolkit"),
    "garment": ("garment_studio", "cloth_refit", "char_studio"),
    "cloth": ("cloth_refit", "garment_studio", "v27_physics"),
    "character": ("char_studio", "anime_toolkit", "rig_from_markers", "shape_keys", "flesh", "char_precision"),
    "face": ("face_expressions", "anime_toolkit", "char_studio", "cornea_eye", "shape_keys"),
    **{k: ("cornea_eye", "char_studio") for k in ("cornea", "iris", "pupil", "slit", "eyeshine", "tapetum")},
    "eye": ("cornea_eye", "char_studio", "anime_toolkit", "face_expressions"),
    "eyeball": ("cornea_eye", "char_studio", "anime_toolkit"),
    **{k: ("cornea_eye", "openpbr_fx") for k in ("refraction", "caustics")},
    "vrchat": ("cornea_eye", "char_studio", "vrm_export"),
    "rig": ("rig_anim_studio", "rig_from_markers", "skin_voxel", "twist_corrective", "animator_pack", "hand_grab", "v27_char"),
    "twist": ("twist_corrective", "skin_voxel", "rigging"),
    "forearm_twist": ("twist_corrective", "skin_voxel"),
    "corrective_bone": ("twist_corrective", "skin_voxel", "flesh"),
    "candy_wrapper": ("twist_corrective", "skin_voxel"),
    "crotch": ("twist_corrective", "skin_voxel"),
    "rumba": ("rig_anim_studio", "animator_pack", "engine_link"),
    "procedural_rig": ("rig_anim_studio", "rig_from_markers"),
    "reference_layers": ("rig_anim_studio", "takes"),
    "ref_layer": ("rig_anim_studio", "takes"),
    "face_curves": ("rig_anim_studio", "face_expressions"),
    "direct_surface": ("rig_anim_studio", "animator_pack"),
    "drag_mesh": ("rig_anim_studio", "animator_pack"),
    "shot_sculpt": ("rig_anim_studio", "char_precision", "animator_pack"),
    "sculpt_layer": ("rig_anim_studio", "char_precision"),
    "sticky_pin": ("rig_anim_studio", "animator_pack"),
    "pin_mesh": ("rig_anim_studio", "animator_pack"),
    "delta_mush": ("rig_anim_studio", "char_precision"),
    "corrective_smooth": ("rig_anim_studio", "char_precision"),
    "layered_skinning": ("rig_anim_studio", "skin_voxel"),
    "cage_stream": ("rig_anim_studio", "engine_link", "game_dev"),
    "unreal_cage": ("rig_anim_studio", "engine_link"),
    "sequence": ("rig_anim_studio", "takes"),
    "pbr": ("openpbr_fx", "pbr_paint", "image_to_pbr", "bake_maps"),
    **{k: ("pbr_paint",) for k in (
        "abr", "photoshop_brush", "dual_brush", "wet_edges", "brush_dynamics", "painterly", "spex",
        "eraser", "erase", "buildup", "airbrush", "impasto", "smoothing", "watercolor", "chalk",
        "brush_preset", "brush_pack", "texture_paint", "hand_painted",
    )},
    "peel": ("image_to_pbr", "pbr_paint", "bake_maps"),
    "photo_peel": ("image_to_pbr", "pbr_paint"),
    "photo_texture": ("image_to_pbr", "pbr_paint"),
    "pbr_atlas": ("image_to_pbr", "bake_maps"),
    "atlas": ("image_to_pbr", "bake_maps", "char_studio"),
    "perspective_crop": ("image_to_pbr",),
    "quad_unwarp": ("image_to_pbr",),
    "surface_paint": ("image_to_pbr", "pbr_paint"),
    "render": ("unreal_render", "render_engine", "takes", "light_mixer", "camera_look", "ai_render"),
    "unity": ("engine_link", "game_dev", "bake_maps"),
    "godot": ("engine_link", "game_physics", "game_dev", "bake_maps"),
    **{k: ("animator_pack", "face_expressions", "light_mixer") for k in ("mocap", "motion_capture")},
    **{k: ("animator_pack", "char_studio") for k in ("video_mocap", "dance_video")},
    **{k: ("char_studio", "animator_pack") for k in ("gnm_body", "green_man", "tongue", "glr")},
    "vrm_springs": ("vrm_export", "animator_pack", "anime_toolkit"),
    **{k: ("animator_pack",) for k in ("tto", "triangulate", "c3d", "xsens", "optitrack", "rokoko", "vehicle")},
    "vcam": ("light_mixer", "animator_pack"),
    **{k: ("light_mixer",) for k in ("matchmove", "tracking", "halation", "turntable")},
    "lookdev": ("vfx_shot_studio", "light_mixer", "openpbr_fx"),
    "bake_cage": ("game_dev", "bake_maps"),
    **{k: ("game_dev",) for k in ("skew", "shader_translate")},
    **{k: ("arch_cad",) for k in ("sketcher", "lidar", "las_file")},
    **{k: ("takes",) for k in ("vram", "relink", "storyboard", "previs")},
    **{k: ("foliage_studio",) for k in ("vines", "ivy", "pivot_painter")},
    **{k: ("pro_scene",) for k in ("roads", "facade")},
    **{k: ("gsplat_rig", "v30_pipeline", "splat_mesh") for k in ("splat", "splats", "gaussian_splat")},
    "gsplat": ("v30_pipeline", "gsplat_rig", "splat_mesh"),
    "3dgs": ("gsplat_rig", "v30_pipeline", "splat_mesh", "game_dev"),
    "4dgs": ("gsplat_rig", "splat_mesh", "game_dev"),
    "gaussianavatars": ("gsplat_rig", "gnm_head"),
    **{k: ("gsplat_rig", "splat_mesh") for k in ("splatting", "kiri", "spz", "ply", "playcanvas", "niantic", "nerf")},
    **{k: ("blend_compact", "takes") for k in ("compact", "compress", "file_size", "blend_size", "shrink", "angelo_format", "angelo_bundle", "angelo_file", "unpack_angelo", "concurrent_bundle", "lossless_blend", "zstd")},
    "weathering": ("weathering", "pbr_paint", "fracture_damage"), "damage_control": ("weathering", "fracture_damage", "decals"), "decal_control": ("decals", "weathering"),
    **{k: ("decals",) for k in ("decal", "decals", "sticker", "stickers", "tattoo", "label", "logo", "panel_line", "wrap_decal", "curved_decal", "conform_decal")},
    **{k: ("weathering", "pbr_paint") for k in ("rust", "grime")}, "moss": ("weathering", "foliage_studio", "treegen_botany"), "scatter_around": ("weathering", "scatter"), "shell_decay": ("weathering", "fracture_damage"),
    **{k: ("motion_ref_deck", "animator_pack") for k in ("movespirit", "ref_deck", "video_reference", "reference_video", "contact_sheet", "draw_over")},
    **{k: ("animator_pack",) for k in ("multi_pivot", "rotate_pivot", "knee_pop", "anti_pop")},
    "ghibli": ("painterly_studio", "painterly_foliage", "foliage_studio", "anime_toolkit"),
    **{k: ("painterly_foliage", "foliage_studio", "anime_toolkit") for k in ("painterly_foliage", "anime_tree")},
    **{k: ("painterly_foliage", "foliage_studio") for k in ("stylized_tree", "canopy", "leaf_cards")},
    "painterly": ("painterly_studio", "painterly_foliage", "pbr_paint", "anime_toolkit"), "sakura": ("painterly_foliage", "treegen_botany", "anime_toolkit"), "foliage": ("foliage_studio", "treegen_botany", "painterly_foliage"),
    **{k: ("treegen_botany", "foliage_studio") for k in ("treegen", "procthreetree", "botany", "procedural_tree", "tree", "turf", "soil", "ocean_water", "shrub", "fern", "wildflower", "oak", "birch", "pine", "bamboo")},
    **{k: ("body_jiggle", "flesh") for k in ("breast", "butt", "soft_tissue")},
    "glute": ("body_jiggle", "twist_corrective", "flesh", "skin_voxel"),
    "jiggle": ("body_jiggle", "flesh", "animator_pack"), "physbone": ("body_jiggle", "vrm_export", "stylized_hair"), "wiggle_bone": ("body_jiggle", "animator_pack"),
    "coupled_ipc": ("body_jiggle", "exact_ipc_physics"), "cloth_tissue": ("body_jiggle", "exact_ipc_physics"), "neckline": ("body_jiggle", "exact_ipc_physics", "garment_studio"),
    **{k: ("cad_bim_remodel", "arch_cad") for k in ("revit", "rvt", "bim", "ifc", "bim_sync", "revision_sync", "cad_remodel", "z_fighting", "auto_instance", "metric_uv")},
    **{k: ("subd_cage", "pro_scene") for k in ("subd", "subdivision", "low_lod", "control_cage", "edge_loops", "holding_loops", "support_loops", "reverse_subd", "bought_asset", "retopo", "topology_audit", "crease", "bevel_weight")},
    **{k: ("takes",) for k in ("heavy_scene", "stabilize_scene", "light_audit", "shadow_atlas", "texture_cache", "tx_cache", "oom", "out_of_memory", "too_many_lights")},
    "vfx": ("vfx_shot_studio", "light_mixer", "takes", "v30_pipeline"),
    **{k: ("vfx_shot_studio", "takes", "v30_pipeline") for k in ("nuke", "fusion")},
    **{k: ("vfx_shot_studio", "light_mixer") for k in ("stmap", "overscan", "shadow_catcher")},
    **{k: ("vfx_shot_studio", "v30_pipeline") for k in ("ocio", "aces", "clean_plate")},
    **{k: ("vfx_shot_studio", "takes") for k in ("dailies", "otio")},
    **{k: ("shelves_migrator",) for k in ("workspace_focus", "discipline")},
    **{k: ("crowd_studio", "pro_scene", "v27_physics") for k in ("crowd", "crowds")},
    **{k: ("crowd_studio", "pro_scene") for k in ("pedestrians", "audience", "stadium", "sidewalk")},
    "rvo2": ("crowd_studio", "v27_physics"), "boids": ("crowd_studio",),
    **{k: ("painterly_studio", "anime_toolkit") for k in ("watercolor", "gouache", "impasto", "brushstroke", "brushstrokes", "dry_brush", "ink_wash", "arcane", "kuwahara")},
    **{k: ("takes", "pro_scene") for k in ("ang_json", "angelo_sdk", "preflight", "scene_diff", "checkpoint", "init_agent", "assertions", "context_budget")},
    "mars": ("subd_cage", "pro_scene", "v30_pipeline", "takes", "render_engine", "treegen_botany"),
    **{k: ("subd_cage", "pro_scene", "v30_pipeline", "takes") for k in ("apvm", "forge", "forge_jit", "chronos", "grammar_vault", "vault", "inverse_apvm", "speculative_3d")},
    **{k: ("subd_cage", "v30_pipeline", "takes", "crowd_studio") for k in ("mycelium", "hydra", "hydra_tree", "bifrost", "zero_copy")},
    **{k: ("subd_cage", "cad_bim_remodel", "pro_scene") for k in ("silicon_oracle", "rt_oracle", "oracle")},
    "auto_settle": ("crowd_studio", "v27_physics", "garment_studio", "pro_scene"),
    **{k: ("vfx_shot_studio", "render_engine", "takes") for k in ("aether_preview", "aether")},
    "diff_lookdev": ("vfx_shot_studio", "light_mixer", "openpbr_fx", "render_engine"),
    "hybrid_solid": ("cad_bim_remodel", "arch_cad", "pro_scene"),
    **{k: ("treegen_botany", "foliage_studio", "crowd_studio") for k in ("silva", "silva_gpu")},
    **{k: ("render_engine", "vfx_shot_studio", "subd_cage", "pro_scene", "takes") for k in ("jupiter", "photon_adjoint", "nrc", "restir", "nanite_dag", "geom_jit", "quad_retopo", "abfpp", "diff_xpbd", "grammar_rlvr", "world_apvm", "swarm_crdt")},
}
from .agent_discovery_guides_v410 import V410_FEATURE_SYNONYMS as _V410_FSYN  # noqa: E402
_FEATURE_SYNONYMS.update(_V410_FSYN)


def _guide_system_readiness():
    from . import system_readiness
    return json.dumps(system_readiness.snapshot(), indent=2, sort_keys=True)


def list_resources():
    """Return MCP ``resources/list`` entries for Angelo's read-only studio guides."""
    return [dict(item) for item in GUIDE_RESOURCES]


def read_resource(uri):
    """Return MCP ``resources/read`` payload ``{'contents': [...]}`` or raise ``KeyError``."""
    u = str(uri or "").strip()
    if u == "angelo://guides/system-readiness":
        text, mime = _guide_system_readiness(), "application/json"
    elif u == "angelo://guides/sparse-apic-fluid":
        from .agent_discovery_guides_v410 import guide_sparse_apic_fluid
        text, mime = guide_sparse_apic_fluid(), "text/markdown"
    elif u == "angelo://guides/vrm-vrma":
        from .agent_discovery_guides_v410 import guide_vrm_vrma
        text, mime = guide_vrm_vrma(), "text/markdown"
    elif u == "angelo://guides/jolt-physics":
        from .agent_discovery_guides_v410 import guide_jolt_physics
        text, mime = guide_jolt_physics(), "text/markdown"
    elif u == "angelo://guides/tailor-airflow-ipc":
        from .agent_discovery_guides_v410 import guide_tailor_airflow_ipc
        text, mime = guide_tailor_airflow_ipc(), "text/markdown"
    elif u == "angelo://guides/visual-diagnostics":
        from .agent_discovery_guides_v410 import guide_visual_diagnostics
        text, mime = guide_visual_diagnostics(), "text/markdown"
    else:
        from . import agent_discovery_guides_v400 as _g400
        _md = {
            "angelo://guides/beyond-blender": _g400.guide_beyond_blender,
            "angelo://guides/anime-and-vroid": _g400.guide_anime_and_vroid,
            "angelo://guides/hair-studio": _g400.guide_hair_studio,
            "angelo://guides/unreal-and-engines": _g400.guide_unreal_and_engines,
            "angelo://guides/cad-bim-remodeling": _g400.guide_cad_bim_remodeling,
            "angelo://guides/subd-lowlod-modeling": _g400.guide_subd_lowlod_modeling,
            "angelo://guides/heavy-scene": _g400.guide_heavy_scene,
        }
        fn = _md.get(u)
        if fn is None:
            raise KeyError(u)
        text, mime = fn(), "text/markdown"
    return {"contents": [{"uri": u, "mimeType": mime, "text": text}]}


def render_guide(topic="beyond-blender"):
    """CLI / human helper: render one guide by short topic name or full ``angelo://`` URI."""
    raw = str(topic or "beyond-blender").strip().lower()
    uri = raw if raw.startswith("angelo://") else _TOPIC_TO_URI.get(raw)
    if not uri:
        available = ", ".join(sorted(r["uri"].rsplit("/", 1)[-1] for r in GUIDE_RESOURCES))
        raise KeyError(f"Unknown guide topic {topic!r}; choose one of: {available}")
    return read_resource(uri)["contents"][0]["text"]


def search_feature_catalog(query="", category="", limit=6, *, include_schema=False):
    """Search all ``feature_guide.GUIDES`` entries (``scope='FEATURE'``)."""
    from . import feature_guide
    q_raw = str(query or "").strip().lower()
    tokens = [t for t in re.split(r"(?:[^\w]|_)+", q_raw) if t]
    cat_low = str(category or "").strip().lower()
    synonym_boost = {}
    for tok in tokens:
        for rank, fid in enumerate(_FEATURE_SYNONYMS.get(tok, ())):
            synonym_boost[fid] = max(synonym_boost.get(fid, 0.0), max(300.0, 900.0 - rank * 60.0))
    q_slug = "_".join(tokens)
    phrases = [q_slug] if q_slug else []
    for n in (3, 2):
        phrases.extend("_".join(tokens[i:i + n]) for i in range(max(0, len(tokens) - n + 1)) if len(tokens) >= n)
    for pi, phrase in enumerate(phrases):
        base = 1200.0 if pi == 0 else (1050.0 if phrase.count("_") >= 2 else 950.0)
        for rank, fid in enumerate(_FEATURE_SYNONYMS.get(phrase, ())):
            synonym_boost[fid] = max(synonym_boost.get(fid, 0.0), max(400.0, base - rank * 60.0))
    if q_raw and not q_raw.isascii():
        # Match continuous non-ASCII / CJK concept synonyms inside natural unspaced sentences.
        cjk_counts = {}
        for sk, fids in _FEATURE_SYNONYMS.items():
            if len(sk) >= 2 and not sk.isascii() and sk in q_raw:
                bonus = min(220.0, len(sk) * 40.0)
                for rank, fid in enumerate(fids):
                    cjk_counts[fid] = cjk_counts.get(fid, 0) + 1
                    cand = max(380.0, 760.0 - rank * 60.0) + bonus + min(360.0, 120.0 * (cjk_counts[fid] - 1))
                    if cand > synonym_boost.get(fid, 0.0):
                        synonym_boost[fid] = cand

    scored = []
    for guide in feature_guide.GUIDES:
        gid = guide.id.lower()
        name_low = guide.name.lower()
        what_low = guide.what.lower()
        agent_low = guide.agent.lower()
        suggest_low = (guide.suggest or "").lower()
        doc_low = (guide.doc or "").lower()
        head_low = (guide.heading or "").lower()
        hay = " ".join((gid, name_low, what_low, agent_low, suggest_low, doc_low, head_low))
        if cat_low and cat_low not in hay:
            continue
        if not tokens:
            score = 1.0
        else:
            score = synonym_boost.get(guide.id, 0.0)
            if q_raw == gid or (q_slug and q_slug == gid):
                score += 10000.0
            elif q_slug and gid.startswith(q_slug):
                score += 600.0
            for tok in tokens:
                if tok in gid.split("_"):
                    score += 35.0
                elif tok in gid:
                    score += 15.0
                if tok in name_low:
                    score += 18.0
                if tok in suggest_low:
                    score += 8.0
                if tok in agent_low:
                    score += 6.0
                if tok in what_low or tok in head_low or tok in doc_low:
                    score += 4.0
        if score > 0.0:
            scored.append((score, guide))
    scored.sort(key=lambda item: (-item[0], item[1].id))
    lim = max(1, min(25, int(limit)))
    matches = []
    for _sc, guide in scored[:lim]:
        entry = {
            "id": guide.id,
            "kind": guide.id,
            "title": guide.name,
            "what": guide.what[:280],
            "where": guide.reach,
            "agent": guide.agent[:360] if not include_schema else guide.agent,
        }
        if guide.suggest:
            entry["suggest_when"] = guide.suggest
        if guide.doc:
            entry["doc"] = f"doc/angelo/{guide.doc}.rst"
        if include_schema and guide.examples:
            entry["examples"] = list(guide.examples)
        matches.append(entry)
    return {
        "ok": True,
        "scope": "FEATURE",
        "total_features": len(feature_guide.GUIDES),
        "query": str(query or ""),
        "matches": matches,
    }
