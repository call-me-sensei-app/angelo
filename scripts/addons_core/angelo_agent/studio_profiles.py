# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Curated On-Demand Studio Profiles for Zero-Bloat Headless & Server MCP Discovery (NO_NUMPY_OK).

Pure standard library + live ``action_schemas.OPERATION_SCHEMAS`` derivation (cross-platform across
macOS, Windows, and Linux; zero ``bpy``). Keeps one-shot ``angelo_open_file`` sessions ultra-lean
(~4 KB) while letting multi-studio sessions hydrate exact, non-truncated action signatures for
only the needed domain pack(s) in a single call — either on ``angelo_open_file(studios=[...])``
or via ``angelo_action_catalog_search(studios=[...])`` / ``--profile``. All 319+ actions remain
100% callable at all times regardless of active profile.
"""

import functools
import os

from . import action_signature_card

PROFILE_ORDER = (
    "cad",
    "anime",
    "environment",
    "lookdev",
    "rig_anim",
    "vfx",
    "arch_bim",
    "game_dev",
    "subd_sculpt",
)
PROFILE_SET = frozenset(PROFILE_ORDER)

# Single source of truth mapping each studio profile -> (summary, ordered action kinds, workflow tips).
# Every kind is filtered live against action_schemas.OPERATION_SCHEMAS so signatures never drift.
STUDIO_PROFILES = {
    "cad": {
        "title": "CAD, CSG & Precision Modeling",
        "kinds": (
            "create_primitive", "mesh_boolean", "mesh_bevel", "mesh_profile", "mesh_from_data",
            "mesh_parametric", "modifier_add", "modifier_configure", "modifier_apply",
            "repeat", "generate", "cad_sketcher_ops", "print_prep_ops", "subd_cage_ops",
        ),
        "tips": (
            "Booleans: mesh_boolean(operation='DIFFERENCE',cutter='$cyl'|cutters=[...],solver='MANIFOLD').",
            "Cylinders use segments (not vertices) + radius + depth; bevel uses modifier_add(type='BEVEL',settings={width,segments}).",
        ),
    },
    "anime": {
        "title": "Anime, VRoid/VRM, Stylized Hair & Outfits",
        "kinds": (
            "anime_character_base", "anime_eye_kit", "char_measure", "char_proportion_sculpt",
            "garment_pattern_create", "garment_trim_shade", "anime_garment_fit", "garment_procedural_shell",
            "deformable_physics_sim", "hair_dynamics_sim", "rig_anim_studio_ops",
            "stylized_hair_spec", "hair_salon_ops", "stylized_hair_wall", "stylized_hair_panel", "stylized_hair_highlight", "anime_hair_style",
            "hair_analyze_strands", "hair_texture_studio", "anime_cel_shader", "anime_face_normals", "anime_face_sdf_shader",
            "anime_outline", "anime_lineart", "puppet_25d_ops", "character_conform", "rig_transfer", "painterly_studio_ops", "vrm_studio_ops",
        ),
        "tips": (
            "Prefer anime_* studio ops over raw mesh_from_data for fast clean topology; compose with custom mesh_from_data accessories.",
            "Character: {kind:'anime_character_base',target:null,parameters:{style:'GENSHIN_TALL'|'SHONEN'|'SHOJO'|'CHIBI',body_type:'FEMALE'|'MALE',height_m:1.65,pose:'A_POSE',alias:'hero'}} -> anime_eye_kit(target:'$hero',face_curve_preset:'IDOL_STAR',pupil_shape:'STAR') -> garment_pattern_create(body_object:'$hero',block:'PLEATED_SKIRT',tier_preset:'IDOL_4_TIER',alias:'skirt').",
            "Coupled Recipe, Trims & Skirt Bones: char_proportion_sculpt(body_fat:0.4,skirt_length_scale:1.15,cascade_garments:['$skirt'],cascade_trims:['$bow']), garment_procedural_shell(operation:'COSTUME_TRIM_ADD',trim_kind:'RIBBON_BOW',alias:'bow'), rig_anim_studio_ops(operation:'SECONDARY_CHAIN_BUILD',target_mesh:'$skirt',armature:'$rig',chain_layout:'RADIAL_SKIRT').",
            "Hair & Cloth Physics: hair_salon_ops(operation='GUIDE_CAGE_BUILD',head_object='$hero',guide_cage_preset='ANIME_BOB',alias='hair'), stylized_hair_spec(head_object='$hero',construction_method:'HYBRID_SHEETS'), hair_dynamics_sim(operation='BAKE_COSSERAT',groom_object='$hair'), deformable_physics_sim(solver_mode='IPC_EXACT'|'AUTO',bake_mode='SHAPE_KEYS').",
        ),
    },
    "environment": {
        "title": "Botanical Trees/Foliage, Architecture Kits, Weathering & Crowds",
        "kinds": (
            "treegen_studio", "painterly_foliage_ops", "weathering_ops", "generate", "repeat",
            "material_pbr_preset", "material_pbr_setup", "mesh_heightfield", "fracture_edge_damage",
            "roads_facades_ops", "crowd_studio_ops",
        ),
        "tips": (
            "Prefer 1-op native studios over 100+ mesh_from_data/object_duplicate calls (faster, cleaner, fewer tokens).",
            "TreeGen (2,137 native species): {kind:'treegen_studio',target:null,parameters:{operation:'GROW_PLANT',species:'Japanese Maple'|'English Oak'|'Silver Birch'|'Scots Pine',kind:'tree'|'shrub',height:4.5,seed:1,detail:'SCENE'|'LOW'|'HERO',alias:'oak',location:[-4,3,0],rotation_deg:[0,0,25]}}.",
            "Weathering: {kind:'weathering_ops',target:null,parameters:{operation:'ADD_MASKS',target_objects:['$wall'],ground_object:'$floor',preset:'MOSSY_RUIN'}} then APPLY_SHADER (targets must not overlap contact_objects).",
            "Arch & instancing: generate(generator:'STAIRS'|'ARCH'|'WALL'|'FENCE'|'ROCK'|'SCATTER',params:{...}); repeat(source:'$leaf',mode:'RADIAL'|'GRID'|'SCATTER',count:32) instead of manual object_duplicate loops.",
        ),
    },
    "lookdev": {
        "title": "PBR/OpenPBR Materials, Shader Graphs, Sky, Lighting & Render",
        "kinds": (
            "material_principled", "material_pbr_setup", "material_pbr_preset", "openpbr_material",
            "weathering_ops", "node_graph_patch", "world_configure", "light_create", "camera_create",
            "property_set", "camera_studio_ops", "light_mixer_adjust", "lookdev_turntable_ops", "render_queue_ops",
        ),
        "tips": (
            "Sky (angles in radians; use aerosol_density not dust_density): world_configure(sky:{type:'MULTIPLE_SCATTERING',sun_elevation:0.25,sun_rotation:0.8,sun_disc:true,aerosol_density:1.5},strength:1.0).",
            "Shader graph: node_graph_patch(domain:'MATERIAL',material:'M',steps:[{op:'add',node:'Chk',type:'ShaderNodeTexChecker'},{op:'set',node:'Chk',socket:'Scale',value:10},{op:'link',from_node:'Chk',from_socket:'Color',to_node:'Principled BSDF',to_socket:'Base Color'}]).",
            "Cycles GPU: property_set(values:{'render.engine':'CYCLES','cycles.device':'GPU','cycles.samples':64,'cycles.use_denoising':true}).",
        ),
    },
    "rig_anim": {
        "title": "Rigging, Skinning, Posing, Keyframes, Body Jiggle & MoCap",
        "kinds": (
            "armature_create", "skin_voxel_bind", "skin_bind", "bone_set", "ik_setup",
            "rig_anim_studio_ops", "twist_corrective_ops", "body_jiggle_ops", "vrm_studio_ops",
            "keyframes_set", "pose_library_ops", "mocap_studio_ops", "gnm_head_studio",
        ),
        "tips": (
            "Bind & pose: armature_create -> skin_voxel_bind(armature='$rig') -> bone_set(pose rotations).",
            "Modular rigs/Shot Sculpt/Sticky Pin/Cage stream & radial skirt/coat/ribbon spring chains (SECONDARY_CHAIN_BUILD + VRM 1.0 colliders): rig_anim_studio_ops; soft-tissue jiggle: body_jiggle_ops.",
        ),
    },
    "vfx": {
        "title": "VFX Shot Studio, Matchmove, Sparse GPU APIC Fluids, Fracture & 3DGS Splats",
        "kinds": (
            "vfx_shot_ops", "vfx_matchmove_ops", "fluid_liquid_sim", "fluid_whitewater_sim",
            "fluid_vdb_sequence", "sim_cache_manage", "fracture_edge_damage", "material_fracture_sim",
            "deformable_physics_sim", "multiphysics_coupled_sim",
            "gsplat_rig_ops", "gsplat_studio_ops", "node_graph_patch", "camera_studio_ops", "scene_take_manage",
        ),
        "tips": (
            "VFX shots (OCIO/ACES, overscan, STMap, LookDev rig, EXR AOVs, Nuke/Fusion): vfx_shot_ops.",
            "Sparse GPU APIC liquids + bubbles + BFECC steam (same-program $alias): fluid_liquid_sim(preset='ESPRESSO_POUR',quality_tier='PREVIEW',cache_sequence=true,alias='cup') -> fluid_whitewater_sim(liquid_object='$cup',bubble_mode='SURFACE_BUBBLES') -> fluid_vdb_sequence(sim_mode='STEAM_PLUME',advection_mode='BFECC',liquid_object='$cup').",
            "Exact IPC cloth/soft-body/inflatables/modifier bake: deformable_physics_sim(solver_mode='IPC_EXACT'|operation='BAKE_MODIFIER'|'INSPECT_IPC'); Jolt 5.6 multi-threaded rigid bodies & bonded destruction: multiphysics_coupled_sim(operation='BAKE_WORLD'|'INSPECT_JOLT'|solver_mode='JOLT') and material_fracture_sim(solver_mode='JOLT').",
            "3DGS/4DGS rigging & cleanup: gsplat_rig_ops, gsplat_studio_ops.",
        ),
    },
    "arch_bim": {
        "title": "CAD/BIM/Revit Remodel, 3-Way Sync, IFC & Interiors",
        "kinds": (
            "cad_bim_remodel_ops", "arch_ifc_io", "arch_interior_suite", "arch_sun_study",
            "cad_import_ops", "generate", "repeat", "roads_facades_ops", "vram_relink_ops",
        ),
        "tips": (
            "BIM sync: cad_bim_remodel_ops(operation='REGISTER_BASELINE') before CLEAN_PLANAR/AUTO_INSTANCE/RESOLVE_ZFIGHTING; APPLY_REVISION_SYNC keeps remodels.",
        ),
    },
    "game_dev": {
        "title": "Game-Ready Pipeline, Cage Bake, LODs, Avatar Optimize & Engine Links",
        "kinds": (
            "game_ready_pipeline", "game_preflight_export", "bake_skew_cage_ops", "engine_asset_link",
            "vat_livelink_ops", "avatar_optimize_ops", "char_lod_chain", "gltf_conformance_check", "shader_translate_ops",
        ),
        "tips": (
            "Engine export: angelo_export_file(target='UNITY'|'UNREAL'|'GODOT'|'ROBLOX') runs preflight + preset + readback.",
        ),
    },
    "subd_sculpt": {
        "title": "Low-LoD SubD Cages, Retopology, Sculpt & PBR Layer Painting",
        "kinds": (
            "subd_cage_ops", "mesh_remesh", "mesh_loop_cut", "mesh_bevel", "mesh_subdivide",
            "pbr_paint_layer", "photo_peel_ops", "image_to_pbr", "vram_relink_ops",
        ),
        "tips": (
            "SubD cage: subd_cage_ops(operation='AUDIT') -> RECONSTRUCT_CAGE / ADD_HOLDING_LOOPS / SET_BEVEL_WEIGHT; keep SUBSURF last.",
        ),
    },
}

PROFILE_ALIASES = {
    "env": "environment",
    "nature": "environment",
    "foliage": "environment",
    "trees": "environment",
    "weathering": "environment",
    "character": "anime",
    "vroid": "anime",
    "vrm": "anime",
    "vrma": "anime",
    "mtoon": "anime",
    "hair": "anime",
    "toumeikan": "anime",
    "through_bangs": "anime",
    "materials": "lookdev",
    "lighting": "lookdev",
    "render": "lookdev",
    "rig": "rig_anim",
    "rigging": "rig_anim",
    "animation": "rig_anim",
    "anim": "rig_anim",
    "bim": "arch_bim",
    "arch": "arch_bim",
    "revit": "arch_bim",
    "game": "game_dev",
    "unreal": "game_dev",
    "unity": "game_dev",
    "godot": "game_dev",
    "subd": "subd_sculpt",
    "sculpt": "subd_sculpt",
    "retopo": "subd_sculpt",
    "csg": "cad",
    "fluids": "vfx",
    "liquid": "vfx",
    "apic": "vfx",
    "steam": "vfx",
    "jolt": "vfx",
    "rigid_body": "vfx",
    "fracture": "vfx",
    "destruction": "vfx",
}

PROFILE_INDEX_LINE = (
    "Studio packs (pass studios:[...] on open_file or catalog_search for full pack sigs in 1 call): "
    + ",".join(PROFILE_ORDER)
)


def parse_profile_names(raw):
    """Normalize a string (comma-separated) or list of studio profile names; returns ``(names, unknown)``."""
    if raw is None:
        return [], []
    if isinstance(raw, str):
        tokens = [t.strip().lower() for t in raw.replace(";", ",").split(",") if t.strip()]
    elif isinstance(raw, (list, tuple)):
        tokens = []
        for item in raw:
            if not isinstance(item, str):
                raise ValueError("studios/profile entries must be strings")
            for sub in item.replace(";", ",").split(","):
                s = sub.strip().lower()
                if s:
                    tokens.append(s)
    else:
        raise ValueError("studios/profile must be a string or list of profile names")
    resolved, unknown, seen = [], [], set()
    for tok in tokens:
        canon = PROFILE_ALIASES.get(tok, tok)
        if canon in PROFILE_SET:
            if canon not in seen:
                seen.add(canon)
                resolved.append(canon)
        else:
            unknown.append(tok)
    return resolved, unknown


def env_default_profiles(environ=None):
    """Read optional ``ANGELO_MCP_PROFILE`` comma-separated profile list."""
    env = os.environ if environ is None else environ
    raw = str(env.get("ANGELO_MCP_PROFILE", "") or "").strip()
    if not raw:
        return []
    names, _unk = parse_profile_names(raw)
    return names


@functools.lru_cache(maxsize=32)
def _cached_profile_card(studios_tuple, kinds_key):
    from . import action_schemas
    op_schemas = action_schemas.OPERATION_SCHEMAS
    create_kinds, scene_kinds, dual_kinds = action_signature_card._target_sets()
    lines = []
    emitted = set()
    for name in studios_tuple:
        spec = STUDIO_PROFILES.get(name)
        if not spec:
            continue
        lines.append(f"[{name}: {spec['title']}]")
        for kind in spec["kinds"]:
            if kind in emitted or kind not in op_schemas:
                continue
            emitted.add(kind)
            tag = action_signature_card._target_tag_for(kind, create_kinds, scene_kinds, dual_kinds)
            lines.append(action_signature_card.format_action_signature(
                kind, op_schemas[kind], target_tag=tag, max_params=7, max_enums=5, sep=",",
            ))
        for tip in spec.get("tips") or ():
            lines.append("  Tip: " + tip)
    return "\n".join(lines)


def build_studio_profile_card(studios):
    """Build compact exact action signatures + tips for 1+ curated studio profiles (live-derived)."""
    names, unknown = parse_profile_names(studios)
    if unknown:
        raise ValueError(f"Unknown studio profile(s): {', '.join(unknown)}. Valid: {', '.join(PROFILE_ORDER)}")
    if not names:
        return ""
    from . import action_schemas
    return _cached_profile_card(tuple(names), tuple(sorted(action_schemas.OPERATION_SCHEMAS.keys())))


def catalog_search_profiles(studios):
    """Execute ``angelo_action_catalog_search(profile=...|studios=[...])`` in one compact read-only call."""
    names, unknown = parse_profile_names(studios)
    if unknown:
        raise ValueError(f"Unknown studio profile(s): {', '.join(unknown)}. Valid: {', '.join(PROFILE_ORDER)}")
    if not names:
        return {
            "ok": True,
            "scope": "PROFILE",
            "profiles": [
                {"profile": p, "title": STUDIO_PROFILES[p]["title"], "action_count": len(STUDIO_PROFILES[p]["kinds"])}
                for p in PROFILE_ORDER
            ],
            "hint": "Pass studios:[...] on angelo_open_file or angelo_action_catalog_search for exact signatures in 1 call.",
        }
    from . import action_schemas
    op_schemas = action_schemas.OPERATION_SCHEMAS
    card = build_studio_profile_card(names)
    action_kinds = []
    seen = set()
    for name in names:
        for k in STUDIO_PROFILES[name]["kinds"]:
            if k in op_schemas and k not in seen:
                seen.add(k)
                action_kinds.append(k)
    return {
        "ok": True,
        "scope": "PROFILE",
        "profiles": names,
        "total_actions": len(op_schemas),
        "action_count": len(action_kinds),
        "kinds": action_kinds,
        "signatures": card,
    }


def extract_requested_profiles(arguments, *, default_profiles=()):
    """Extract and validate ``studios`` / ``profile`` args merged with optional server defaults."""
    raw_list = []
    if default_profiles:
        raw_list.extend(default_profiles)
    if isinstance(arguments, dict):
        if arguments.get("profile") is not None:
            p = arguments["profile"]
            if isinstance(p, str):
                raw_list.append(p)
            else:
                raise ValueError("'profile' must be a studio profile name string")
        if arguments.get("studios") is not None:
            s = arguments["studios"]
            if isinstance(s, str):
                raw_list.append(s)
            elif isinstance(s, list):
                if len(s) > len(PROFILE_ORDER):
                    raise ValueError(f"'studios' accepts at most {len(PROFILE_ORDER)} profile names")
                raw_list.extend(s)
            else:
                raise ValueError("'studios' must be a list of studio profile names")
    names, unknown = parse_profile_names(raw_list)
    if unknown:
        raise ValueError(f"Unknown studio profile(s): {', '.join(unknown)}. Valid: {', '.join(PROFILE_ORDER)}")
    return names


def attach_open_file_signatures(payload, arguments, *, default_profiles=()):
    """Attach Tier-1 core card (when requested) and optional studio-pack signatures onto ``angelo_open_file``."""
    from . import headless_mcp_contract
    if arguments.get("include_signatures", True) is not False:
        payload["action_signatures"] = headless_mcp_contract.build_core_signature_card()
    studios = extract_requested_profiles(arguments, default_profiles=default_profiles)
    if studios:
        payload["active_studios"] = studios
        payload["studio_signatures"] = build_studio_profile_card(studios)
    return payload
