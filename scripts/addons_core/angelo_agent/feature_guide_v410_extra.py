# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extended Angelo v4.1.0 feature guide entries (unpacked into ``feature_guide_v410_more.V410_MORE_GUIDES``). NO_NUMPY_OK."""

from .feature_guide_types import H, U, Guide

V410_EXTRA_GUIDES = (
    Guide(
        "jolt_rigid_body",
        "Jolt 5.6 Multi-Threaded Rigid Bodies & Bonded Structural Destruction",
        "Native cross-platform multi-threaded double-precision Jolt 5.6.0 rigid-body, constraint & bonded structural "
        "destruction engine compiled inside bf_intern_angelo_jolt across macOS, Windows, and Linux (including "
        "angelo-server:cpu): drop-in Rigid Body World baking directly into native Blender 5.3 .bphys point caches "
        "(POINT_CACHE, zero disk writes during staged PREVIEW) or non-destructive playable 6-DOF keyframe Actions "
        "(KEYFRAMES, preserving existing drivers/NLA/Actions and reversible via Reset Rest), automatic multi-hull "
        "convex decomposition for concave dynamic MESH bodies, exact static MeshShape colliders, animated kinematic "
        "impactors & kinematic-to-dynamic handoffs, negative-scale winding correction, 20-bit collision collections "
        "(including mask 0), lock_location/lock_rotation DOF locks, all 8 Blender Rigid Body Constraint types "
        "(FIXED/POINT/HINGE/SLIDER/PISTON/GENERIC/GENERIC_SPRING linear+angular/MOTOR) with substep-invariant "
        "momentum-conserving breaking, continuous collision detection (CCD), and calibrated notched-interface bonded "
        "structural destruction graphs in multiphysics_coupled_sim and material_fracture_sim.",
        "Properties > Scene > Rigid Body World > Angelo Jolt Physics (Options + Bake with Angelo Jolt / Keyframes); "
        "Properties > Physics > Rigid Body; Chat bar §1 (Jolt Bake / Reset Rest inside Multi-Physics, Fracture & "
        "World); F3 > Bake Rigid Body World with Angelo Jolt.",
        "Use multiphysics_coupled_sim with operation='INSPECT_JOLT' (read-only world/backend diagnostics), "
        "operation='BAKE_WORLD' (drop-in Rigid Body World bake with bake_mode='POINT_CACHE'|'KEYFRAMES'|'APPLY_FRAME', "
        "use_ccd, decompose_concave, bonded_destruction, glue_strength_mpa), or operation='SIMULATE', solver_mode='JOLT' "
        "(with rigid_objects=[...], frames, substeps, bonded_destruction=True, impact_point, impact_impulse_ns); "
        "or material_fracture_sim(solver_mode='AUTO'|'JOLT', material_type='CONCRETE_RUBBLE'|'GLASS_RADIAL'|"
        "'WOOD_SPLINTERS'|'VORONOI_UNIFORM', separate_shards=True, bake_keyframes=True).",
        paths=(("Model", "Multi-Physics, Fracture & World"),),
        examples=(
            {"operation": {"kind": "multiphysics_coupled_sim", "target": H,
                           "parameters": {"operation": "INSPECT_JOLT"}}},
            {"operation": {"kind": "multiphysics_coupled_sim", "target": H,
                           "parameters": {"operation": "BAKE_WORLD", "bake_mode": "POINT_CACHE", "decompose_concave": True}}},
            {"operation": {"kind": "material_fracture_sim", "target": H,
                           "parameters": {"material_type": "CONCRETE_RUBBLE", "solver_mode": "JOLT",
                                          "shard_count": 20, "sim_frames": 24, "impact_impulse_ns": 600.0}}},
        ),
        menu=("v27_physics",),
        doc="features",
        heading="Jolt 5.6 Multi-Threaded Rigid Bodies & Bonded Structural Destruction",
        requires=("angelo.jolt_bake_world",),
        suggest="The person wants fast multi-threaded Jolt rigid-body simulation or baking instead of single-threaded "
                "Bullet, stable tall stacks or domino chains, concave rigid-body collision without explosions, "
                "breakable constraints, or bonded structural destruction (concrete/glass/wood walls cracking on impact).",
    ),
    Guide(
        "hair_guide_cage",
        "Coupled 6-Group Hair Guide Cage & Overlap-Order Solver",
        "Clean-room, cross-platform (macOS/Windows/Linux) pure-NumPy procedural hairstyle guide rig hosted inside "
        "Stylized Hair and hair_salon_ops (zero new floating cards, zero net-new top-level MCP verbs): organizes "
        "37 color-coded 3D hair guides into 6 anatomical, DAG layer-ordered groups (SIDEBURNS < BACK_L1 < SIDE_L1 < "
        "BACK_L2 < SIDE_L2 < BANGS) parameterized by bounded coupled millimeter/percentage deltas from a canonical "
        "head-adapted bob baseline (part_x_mm continuous crown parting re-fan, front_edge_mm coupled bangs+side "
        "hairline shift, root_lift_pct, side_back_length_mm, bangs_length_mm, layer_spacing_mm, curl_inward_pct, "
        "volume_pct, plus bounded per-group overrides and visibility-invariant group toggles). Enforces acyclic "
        "cross-group inter-layer & longitudinal swept-ribbon clearance across the 6 presets and standard working "
        "ranges coupled with evaluated-head BVH clearance before meshing (auto_overlap_order=True, reporting "
        "cross-group collision telemetry at extreme boundaries), supports 3D curve preview + root origin dots + "
        "translucent baseline ghost + 2x2 Front/Right/Back/Top orthographic 4-view sheets, and compiles cleanly "
        "into StylizedHairSpec quad locks (with outward cranial ribbon frames and seam-safe strip UVs), Hair Salon "
        "armature chains, and Hair Card Studio glTF recipes.",
        "Chat bar §1 (Stylized Hair > Production Pipeline > Guide Cage (6-Group Coupled): Preset, Build Cage, "
        "5 core bounded mm/% sliders (+ 9 in F9), 6 group visibility chips, Both/Guides/Mesh, diagnostic toggles, 4-View Sheet…); "
        "F3 > angelo.hair_guide_cage_build / angelo.hair_guide_cage_adjust / angelo.hair_guide_cage_4view.",
        "Use hair_salon_ops(operation='GUIDE_CAGE_INSPECT', target=...) for bounds, live_metrics, base telemetry "
        "and salon_telemetry after styling (read-only). "
        "Build coupled 6-group cage (supports same-program alias): hair_salon_ops(operation='GUIDE_CAGE_BUILD', "
        "head_object='AnimeHead', alias='hair', guide_cage_preset='ANIME_BOB'|'SIDE_SWEPT_BOB'|'HIME_CUT'|"
        "'LONG_STRAIGHT'|'SHORT_LAYERED'|'WOLF_SHAG', emit_mode='BOTH'|'GUIDES_ONLY'|'MESH', "
        "auto_overlap_order=True, show_roots=False, overlay_baseline=False, guide_cage={part_x_mm, front_edge_mm, "
        "root_lift_pct, side_back_length_mm, bangs_length_mm, layer_spacing_mm, curl_inward_pct, volume_pct, "
        "groups:{...}}). Non-destructively adjust or toggle group visibility: hair_salon_ops("
        "operation='GUIDE_CAGE_PATCH', target='$hair', guide_cage={...}, group_visibility={'SIDE_L2': False}). "
        "Render 2x2 Front/Right/Back/Top sheet: hair_salon_ops(operation='GUIDE_CAGE_RENDER_4VIEW', target='$hair', "
        "output_path='/path/to/hair_4view.png', resolution=1024).",
        paths=(("Model", "Stylized Hair"),),
        examples=(
            {"operation": {"kind": "hair_salon_ops", "target": H,
                           "parameters": {"operation": "GUIDE_CAGE_INSPECT"}}},
            {"operation": {"kind": "hair_salon_ops", "target": H,
                           "parameters": {"operation": "GUIDE_CAGE_BUILD", "head_object": "AnimeHead",
                                          "alias": "hair", "guide_cage_preset": "ANIME_BOB",
                                          "emit_mode": "BOTH", "auto_overlap_order": True,
                                          "guide_cage": {"part_x_mm": -18.0, "front_edge_mm": 3.0,
                                                         "root_lift_pct": 110.0, "layer_spacing_mm": 2.0}}}},
            {"operation": {"kind": "hair_salon_ops", "target": H,
                           "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "$hair",
                                          "group_visibility": {"SIDE_L2": False},
                                          "guide_cage": {"side_back_length_mm": 40.0}}}},
            {"operation": {"kind": "hair_salon_ops", "target": H,
                           "parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "$hair",
                                          "output_path": "hair_4view.png", "resolution": 1024}}},
        ),
        menu=("stylized_hair",),
        doc="features",
        heading="Coupled 6-Group Hair Guide Cage & Overlap-Order Solver",
        requires=("angelo.stylized_hair_card",),
        suggest="The person wants procedural anime/stylized hairstyle generation driven by coupled anatomical guide "
                "groups (bangs, sideburns, side L1/L2, back L1/L2) with bounded parameters (crown part mm, front "
                "edge hairline shift, root lift, layer spacing), automatic overlap-order correction so hair layers "
                "never clip, 4-view orthographic inspection sheets, or a structured base for Hair Salon updos.",
    ),
    Guide(
        "tailor_airflow_ipc",
        "Two-Way Coupled Airflow, Tailor Mode Craft & Multi-Pass Adaptive IPC",
        "Cross-platform (macOS Metal+CPU, Windows/Linux CUDA+HIP+oneAPI+CPU) "
        "clean-room physics & garment-tailoring upgrade extending existing verbs with zero new floating cards: "
        "(1) Native Two-Way Coupled Eulerian Airflow (multiphysics_coupled_sim, deformable_physics_sim, hair_dynamics_sim "
        "with airflow={preset, nozzles[CONE|DISK|SLOT|MESH], recipes, flow_view_mode}) featuring staggered-MAC BFECC/RK2 "
        "advection, Fedkiw vorticity, thin-sheet permeability, post-clamp conservative cloth/hair momentum exchange with "
        "post-coupling Helmholtz projection, seekable CRC32 AGAF cache, Viewport Flow View / BAKE_FLOW_VIEW streamlines "
        "& slices, and safe declarative AST recipes (wind_speed/wind_vec/air_density/vorticity/nozzle_strength); "
        "(2) Garment Studio Tailor Mode Craft (garment_pattern_graph SUGGEST_SEAMS with GREEN/AMBER/RED ease bands, "
        "allowance_mode=NONE|PRESSED_OPEN|TO_ONE_SIDE|FELLED, allowance_side=BOTH|A|B & signed seam_fold_deg "
        "preserving 0 deg; deformable_physics_sim START_FROM_FRAME / BACK_TO_FIRST_START keeping immutable flat pattern "
        "rest / CHECK_FIT_SLIDE / HOLD_WAIST; garment_procedural_shell TOPSTITCH_ADD elastic IPC struts, TRIM_TACK_ADD "
        "barycentric-weighted rigid trims, and non-destructive Blender 5.3 GeometryNodeMergePoints FINISHED_VIEW_BUILD/"
        "REMOVE/INSPECT welding only authorized seams with transitive exclusion safety); "
        "(3) Multi-Pass Adaptive Exact IPC Cloth Refinement (deformable_physics_sim refine_passes=1..4, REFINE_SHELLS, "
        "RESTORE_COARSE_MESH) with conforming red-green subdivision (zero T-junctions), full-diagonal IPC minimum "
        "edge-length + cloth/collider clearance & float32 quantization certification, automatic Finished View "
        "suspend/rebuild, mandatory pass certification, and tamper-checked reversible compressed coarse backup; "
        "(4) Unified Versioned Simulation Pipeline Graph IR & Native Blender 5.3 AngeloSimNodeTree (16 typed nodes "
        "synced 1:1 with Studio Cards & multiphysics_coupled_sim INSPECT_PIPELINE/VALIDATE_PIPELINE/PATCH_PIPELINE/"
        "PLAN_SIMULATION/INSPECT_RESULT/COMPARE_RESULTS/RESTORE_RESULT).",
        "Chat bar §1 (Multi-Physics, Fracture & World > Cloth, Airflow & Bake > Open Node Graph) or §2 "
        "(Garment Studio > Patterns > Tailor Craft & Adaptive IPC Passes, Trim > Finished View); Node Editor > "
        "Angelo Simulation Pipeline; F3 > Tailor Seam Picker.",
        "Airflow, Flow View & Pipeline IR: multiphysics_coupled_sim(operation='SIMULATE'|'CONFIGURE'|'DOMAIN_PREVIEW'|"
        "'INSPECT_FLOW'|'INSPECT_RECIPE'|'BAKE_FLOW_VIEW'|'CLEAR_FLOW_VIEW'|'INSPECT_PIPELINE'|'VALIDATE_PIPELINE'|"
        "'PATCH_PIPELINE'|'PLAN_SIMULATION'|'INSPECT_RESULT'|'COMPARE_RESULTS'|'RESTORE_RESULT', airflow={...}). "
        "Tailor Craft & Finished View: garment_pattern_graph(operation='SUGGEST_SEAMS'|'APPLY_SEAM'|'TAILOR_INSPECT'|"
        "'ADD_SEAM', allowance_mode='NONE'|'PRESSED_OPEN'|'TO_ONE_SIDE'|'FELLED'|'FRENCH', seam_fold_deg=...); "
        "deformable_physics_sim(operation='START_FROM_FRAME'|'BACK_TO_FIRST_START'|'CHECK_FIT_SLIDE'|'HOLD_WAIST'); "
        "garment_procedural_shell(operation='FINISHED_VIEW_BUILD'|'FINISHED_VIEW_REMOVE'|'FINISHED_VIEW_INSPECT'|"
        "'SEAM_ALLOWANCE_SET'|'TOPSTITCH_ADD'|'TOPSTITCH_REMOVE'|'TRIM_TACK_ADD'|'TRIM_TACK_REMOVE'|'TAILOR_INSPECT'). "
        "Multi-Pass IPC: deformable_physics_sim(operation='SIMULATE_TIMELINE', solver_mode='IPC_EXACT', refine_passes=2, "
        "refine_max_increase=2.0) or operation='REFINE_SHELLS'|'RESTORE_COARSE_MESH'.",
        paths=(("Model", "Multi-Physics, Fracture & World"), ("Model", "Garment Studio")),
        examples=(
            {"operation": {"kind": "multiphysics_coupled_sim", "target": H,
                           "parameters": {"operation": "INSPECT_RECIPE",
                                          "airflow": {"preset": "HAIR_DRYER", "two_way": True}}}},
            {"operation": {"kind": "garment_pattern_graph", "target": H,
                           "parameters": {"operation": "SUGGEST_SEAMS", "garment_object": H}}},
            {"operation": {"kind": "garment_procedural_shell", "target": H,
                           "parameters": {"operation": "FINISHED_VIEW_BUILD", "fv_smoothness": 1, "fv_thickness_mm": 2.0}}},
            {"operation": {"kind": "deformable_physics_sim", "target": H,
                           "parameters": {"operation": "SIMULATE_TIMELINE", "solver_mode": "IPC_EXACT",
                                          "frames": 12, "refine_passes": 2, "refine_max_increase": 2.0}}},
        ),
        menu=("v27_physics", "garment_studio"),
        doc="features",
        heading="Two-Way Coupled Airflow, Tailor Mode Craft & Multi-Pass Adaptive IPC",
        requires=("angelo.v27_physics_card", "angelo.garment_studio_card"),
        suggest="The person wants two-way coupled air/wind/fan/hair-dryer simulation affecting cloth or hair with "
                "equal-and-opposite reaction, mesh-shaped wind nozzles, Flow View streamlines/heatmaps, safe declarative "
                "physics recipes, Tailor Mode seam auto-matching/ease/allowances/topstitching/trim tacks, layered "
                "dressing (Start From Frame), non-destructive Finished View seam welding, or multi-pass adaptive IPC "
                "cloth fold refinement with reversible coarse restore.",
    ),
    Guide(
        "session_inherit",
        "Session continuity and Continue in New Chat",
        "Cross-platform (macOS, Windows, Linux) post-crash document continuity and safe session inheritance: rebinds "
        "chats automatically across crashes, Auto Saves, and Recover Last Session (even for .blend files opened before "
        "their first save in Angelo, and across multi-chat saves via a verified predecessor-chain ledger), and lets "
        "the person carry a redacted, bounded summary of their requests, Project Brief, active goal, planned steps, "
        "and any interrupted turn into a fresh chat on the open file without carrying stale handles, folder grants, "
        "attachments, or script consent.",
        "Conversations popover, live recovery banner on waiting/unsaved/switched chats, notice cards, Chat Settings, "
        "Chats menu, or F3. Also chat bar §1.",
        "User-initiated only (angelo.inherit_chat): the agent never triggers it automatically. When a chat continues "
        "from an earlier one, Angelo injects an untrusted background summary and arms a durable inspection barrier "
        "requiring a live scene read tool (such as angelo_inspect_scene or angelo_view) before any scene edit. If the "
        "person asks how to recover after a crash or carry progress into a new chat, point them to Continue in new "
        "chat (or Recover Auto Save for unsaved scenes).",
        paths=(("Share", "Apps and settings", "Continue in new chat"),),
        menu=("apps_settings",),
        doc="agent_chat",
        heading="Session continuity and Continue in New Chat",
        requires=("angelo.inherit_chat",),
        suggest="The person asks how to recover after a crash, resume a chat on the same .blend file, or continue "
                "a conversation in a new chat with inherited context.",
    ),
    Guide(
        "volumetric_mesh_to_hair",
        "Native C++20 Volumetric Mesh-to-Hair, Beard Groom, Anime Blades & Maya XGen",
        "Cross-platform (macOS/Windows/Linux, deterministic CPU BVH4) native C++20 volumetric hair groom, sculpted "
        "facial-hair/beard solver, Hair Cards v2, Realistic Curves-to-Anime-Blades converter, Prefab Quad Scalp, "
        "and Maya XGen + 5 um cubic UE5 Alembic exporter hosted inside Creature Rig, Groom, Flesh & Time and Hair "
        "Card Studio (zero new floating cards, zero net-new top-level MCP verbs): "
        "(1) Volumetric Head Hair (mesh_to_hair_groom solver_backend='AUTO'|'NATIVE_VOLUMETRIC', groom_preset=DRAFT|"
        "STANDARD|HIGH|ULTRA up to 64k curves, hair_style_preset, parting_mode, flow_precision, under_scalp_root_cap) "
        "emitting Blender 5.3 CURVES bound directly to a UV-mapped scalp mesh with full UE5 Groom v1.5 and Angelo "
        "Hair Dynamics (XPBD/Cosserat) attributes; "
        "(2) Sculpted Beard & Facial-Hair Solver (groom_mode='FACIAL_HAIR', facial_preset=STUBBLE|SHORT_BEARD|"
        "FULL_BEARD|GOATEE|MUSTACHE|BROW_LASH, facial_topology_mode=AUTO|OPEN_SHELL|CLOSED_VOLUME); "
        "(3) Hair Cards v2 (create_hair_cards / mesh_to_hair_groom card_style='ANIME_BLADES' closed 3D VRoid opaque "
        "foil blades with knife-edge crease normals or 'REALISTIC_LAYERS' MetaHuman 16-tile alpha atlas strips, plus "
        "FROM_CURVES + ANIME_BLADES converting realistic hair curves directly into stylized anime 3D hair cards); "
        "(4) Procedural Prefab Quad Scalp (groom_stack_ops groom_type='FIT_PREFAB_SCALP', angelo.fit_prefab_scalp) & "
        "Maya XGen Classic cubic B-spline guides / Interactive Groom cache export (export_xgen_path, "
        "groom_stack_ops groom_type='EXPORT_XGEN', angelo.export_groom_xgen) + 5 um cubic UE5 .abc (export_abc_cubic=True).",
        "Chat bar §1 (Rig, Groom & Flesh > Volumetric Groom, Beard & XGen disclosure) or §2 (Hair Card Studio > "
        "From Mesh / From Curves > Card Style: Anime 3D Blades / Realistic Atlas); F3 > Fit Prefab Quad Scalp / "
        "Export Maya XGen Groom.",
        "Volumetric head hair or sculpted beard mesh: mesh_to_hair_groom(target=hair_mesh, solver_backend='NATIVE_VOLUMETRIC', "
        "groom_mode='HEAD_HAIR'|'FACIAL_HAIR', groom_preset='DRAFT'|'STANDARD'|'HIGH'|'ULTRA', hair_style_preset='DEFAULT'|"
        "'FINE_ASIAN'|'WAVY_WESTERN'|'COARSE_CURLY'|'ANIME_STYLIZED', facial_preset='SHORT_BEARD'|'FULL_BEARD'|'LONG_BEARD'|"
        "'STUBBLE'|'SCRUFFY'|'GOATEE'|'MUSTACHE'|'BROW_LASH', parting_mode='AUTO'|..., "
        "under_scalp_root_cap=False, export_abc_path=..., export_abc_cubic=True, export_xgen_path=..., xgen_profile='GUIDES'|'INTERACTIVE'). "
        "Anime 3D hair blades or realistic alpha hair cards from sculpted mesh: create_hair_cards("
        "source_mode='FROM_MESH', source_object=hair_mesh, head_object=head_mesh, card_style='ANIME_BLADES'|'REALISTIC_LAYERS', "
        "tri_budget=16000, atlas_resolution=1024). Realistic hair curves to anime 3D blades: create_hair_cards("
        "source_mode='FROM_CURVES', source_object=curves_obj, head_object=head_mesh, card_style='ANIME_BLADES'|'STANDARD'; "
        "REALISTIC_LAYERS is FROM_MESH-only). Typed scalp/XGen scene-program ops: groom_stack_ops("
        "groom_type='FIT_PREFAB_SCALP'|'EXPORT_XGEN', ...). Operators: bpy.ops.angelo.fit_prefab_scalp, bpy.ops.angelo.export_groom_xgen.",
        paths=(("Rig", "Creature Rig, Groom, Flesh & Time"), ("Model", "Hair Card Studio")),
        examples=(
            {"operation": {"kind": "mesh_to_hair_groom", "target": H,
                           "parameters": {"solver_backend": "NATIVE_VOLUMETRIC", "groom_preset": "STANDARD",
                                          "parting_mode": "AUTO", "export_abc_cubic": True}}},
            {"operation": {"kind": "mesh_to_hair_groom", "target": H,
                           "parameters": {"groom_mode": "FACIAL_HAIR", "facial_preset": "SHORT_BEARD"}}},
            {"operation": {"kind": "create_hair_cards", "target": None,
                           "parameters": {"source_mode": "FROM_CURVES", "source_object": H,
                                          "card_style": "ANIME_BLADES", "tri_budget": 16000, "alias": "anime_cards"}}},
            {"operation": {"kind": "groom_stack_ops", "target": H,
                           "parameters": {"groom_type": "FIT_PREFAB_SCALP", "prefab_preset": "ANIME", "facing_axis": "-Y"}}},
            {"operation": {"kind": "groom_stack_ops", "target": H,
                           "parameters": {"groom_type": "EXPORT_XGEN", "export_xgen_path": "Exports/XGen/hero_xgen.abc", "xgen_profile": "GUIDES"}}},
        ),
        menu=("v27_char", "hair_card_studio"),
        doc="hair_card_studio",
        heading="Native C++20 Volumetric Mesh-to-Hair, Beard Groom, Anime 3D Blades & Maya XGen",
        requires=("angelo.v27_char_card", "angelo.hair_card_studio_card"),
        suggest="The person wants to convert any sculpted or AI-generated hair/beard mesh into dense volumetric "
                "Blender Hair Curves (up to 64k strands), convert realistic hair curves or hair meshes into stylized "
                "opaque 3D anime hair cards/blades (VRoid foil style) or MetaHuman alpha-atlas hair cards, fit a "
                "quad-disk scalp mesh, or export a groom to Maya XGen or 5 um cubic UE5 Alembic.",
    ),
    Guide(
        "visual_diagnostics",
        "Native Visual Diagnostics (Contact Sheets, Silhouettes, Diff Heatmaps & Target Isolation)",
        "Cross-platform pure-NumPy + native GPU visual QA built directly into read-only angelo_view across macOS, "
        "Windows, and Linux (zero OpenCV dependency, zero new top-level MCP tools): "
        "(1) 1-image labeled Multi-Angle Turnaround Contact Sheets (sheet=True, 2-12 views including eye-level 45-deg "
        "FRONT_LEFT/FRONT_RIGHT/BACK_LEFT/BACK_RIGHT with uniform turnaround scale and letterboxed tiles, 1 vision slot); "
        "(2) Pure B&W geometric SILHOUETTE mask shading (0/255 masks, 0 scene writes, area_px/foreground_share/bbox_px/"
        "centroid_px/touches_border, plus directional silhouette_diff IoU with against); "
        "(3) Read-only Target Isolation (isolate=True with targets temporarily hides non-target geometry while keeping "
        "scene lights/probes/cameras and restoring & verifying visibility, selection, and active object); "
        "(4) False-Color Pixel Diff Heatmaps & Before/After comparison (against=<prior view_id> or "
        "{view_id, mode:'STRIP'|'HEATMAP'|'PAIR'} using lossless cached baselines across multi-turn & headless sessions, "
        "tile-identity matching on sheets, inline Turbo legend, changed_pct/mean_abs_diff/p95_abs_diff and deterministic "
        "#1-#3 defect hotspots, plus alpha-masked compare='HEATMAP' and axis+reference against attached references); "
        "(5) Automatic Defect Hotspot Magnification (crop='HOTSPOT'|'HOTSPOT:1-3'|{hotspot, pad}).",
        "Chat bar §1 (Turnaround PNG / Silhouette PNG & 5-View Audit inside Character Precision), or direct read-only "
        "angelo_view calls from built-in chats, external MCP, headless MCP, and post.preview / post_views.",
        "Use read-only angelo_view with sheet=True (2-12 views incl. FRONT_LEFT/FRONT_RIGHT/BACK_LEFT/BACK_RIGHT), "
        "shading='SILHOUETTE' (pure B&W mask), isolate=True (with targets), against='<prior view_id>' or "
        "{view_id, mode:'STRIP'|'HEATMAP'|'PAIR'}, compare='HEATMAP' (with axis+reference or free camera), and "
        "crop='HOTSPOT' / 'HOTSPOT:1'..'HOTSPOT:3'. Pair with angelo_measure for exact 3D BVH checks and "
        "ref_board_audit for 5-view silhouette IoU.",
        paths=(("Model", "Character Precision"),),
        examples=(
            {"tool": "angelo_view", "arguments": {
                "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"], "shading": "MATCAP", "sheet": True}},
            {"tool": "angelo_view", "arguments": {
                "targets": [H], "views": ["FRONT", "RIGHT"], "shading": "SILHOUETTE", "sheet": True}},
            {"tool": "angelo_view", "arguments": {
                "targets": [H], "views": ["FRONT"], "shading": "MATCAP", "isolate": True}},
            {"tool": "angelo_view", "arguments": {
                "targets": [H], "views": [U], "shading": "MATCAP", "against": U, "crop": "HOTSPOT"}},
        ),
        menu=("char_precision",),
        doc="view_sources",
        heading="Native Visual Diagnostics (Contact Sheets, Silhouettes, Diff Heatmaps & Target Isolation)",
        requires=("angelo.char_precision_card",),
        suggest="The person or agent wants OpenCV-style automated visual QA on a 3D model without external packages: "
                "multi-angle turnaround contact sheets in one image, pure black-and-white silhouette masks, "
                "before/after pixel difference heatmaps, automatic zoomed defect crops, or isolated part inspection.",
    ),
)
