# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRChat / Social-Avatar preflight rules (stdlib-only, NO_NUMPY_OK; matches ``engine_roblox_rules`` contract).

Separates PC and Quest/Android hair-budget advisory thresholds and explicitly distinguishes
hair-only estimates from full-avatar VRChat performance ranks.
"""

VRCHAT_RULES_VERSION = "2026.1"

VRCHAT_BUDGETS = {
    "pc": {
        "hair_tris_advisory": 35000,         # Full PC Good avatar = 70,000 tris; hair typically <= 50%
        "physbone_components_good": 8,       # PC Good avatar PhysBone components
        "physbone_transforms_good": 64,      # PC Good avatar PhysBone affected transforms
        "hair_material_slots_advisory": 3,
    },
    "quest": {
        "hair_tris_advisory": 8000,          # Full Quest Good = 10,000 / Medium = 15,000 tris
        "physbone_components_medium": 4,     # Quest Medium PhysBone components
        "physbone_transforms_medium": 16,    # Quest Medium PhysBone affected transforms
        "hair_material_slots_advisory": 2,
    },
}

VRCHAT_SOURCES = {
    "vrchat_perf_pc": "VRChat Docs, Avatar Performance Ranking System (PC: Good <= 70,000 tris, 8 PhysBone components, 64 transforms)",
    "vrchat_perf_quest": "VRChat Docs, Avatar Performance Ranking System (Android/Quest: Good <= 10,000 / Medium <= 15,000 tris, 4 PhysBones, 16 transforms)",
    "vrchat_fbx": "Unity/VRChat Avatar FBX convention (FBX All scale, -Z Forward, Y Up, Add Leaf Bones OFF, max 4 bone influences per vertex)",
}

VRCHAT_RULES = {
    "vrchat_tris_pc": (
        "warn",
        "Hair export {subject} has {tris:,} triangles (PC hair-only advisory <= {limit:,}; full PC Good avatar budget is 70,000 — standalone hair cannot prove full-avatar rank)",
        "Run Optimize Hair Strands to lower triangle density before exporting for VRChat PC",
        "vrchat_perf_pc",
        ("VRCHAT",),
        None,
    ),
    "vrchat_tris_quest": (
        "info",
        "Hair export {subject} has {tris:,} triangles (Quest/Android hair-only advisory <= {limit:,}; full Quest Good/Medium avatar budget is 10,000–15,000)",
        "Create a lower-poly Quest LOD with Optimize Hair Strands if targeting Quest/Android",
        "vrchat_perf_quest",
        ("VRCHAT",),
        None,
    ),
    "vrchat_material_slots": (
        "warn",
        "Hair export {subject} uses {slots} material slots (recommended <= {limit} to minimize VRChat draw calls)",
        "Merge shared hair materials into one atlas slot and isolate accessories onto at most one secondary slot",
        "vrchat_perf_pc",
        ("VRCHAT",),
        None,
    ),
    "vrchat_physbone_budget": (
        "warn",
        "Armature {subject} defines ~{chains} hair physics chains ({transforms} bones); exceeds {platform} Good/Medium hair-only advisory ({max_chains} chains / {max_transforms} bones)",
        "Re-run Auto-Rig Hair Physics with a tighter Bone Budget to cluster thin adjacent strands",
        "vrchat_perf_pc",
        ("VRCHAT",),
        None,
    ),
    "vrchat_missing_uv": (
        "error",
        "Mesh {subject} has no UV map: VRChat shaders (lilToon/MToon) require valid UVs for hair textures and Matcap masks",
        "Run Rectify Hair Strip UVs before exporting",
        "vrchat_fbx",
        ("VRCHAT",),
        None,
    ),
}


def vrchat_rules(rules, facts, exported):
    """Evaluate VRChat PC/Quest hair-budget advisory rules against ``engine_facts``."""
    if rules.target != "VRCHAT":
        return
    objs = facts.get("objects") or ()
    total_tris = 0
    total_slots = 0
    mesh_names = []
    for obj in objs:
        name = obj.get("name", "")
        if name not in exported:
            continue
        if obj.get("type") == "MESH":
            mesh_names.append(name)
            tris = obj.get("triangles")
            if isinstance(tris, int):
                total_tris += tris
            mats = obj.get("materials")
            if isinstance(mats, (list, tuple)):
                total_slots += max(1, len(mats))
            uvs = obj.get("uv_maps")
            if uvs is not None and len(uvs) == 0 and rules.applies("vrchat_missing_uv"):
                rules.add("vrchat_missing_uv", name, "at least 1 UV map", "0 UV maps", fixable=False)
        elif obj.get("type") == "ARMATURE":
            bones = obj.get("bones") or ()
            hair_bones = [
                b for b in bones
                if any(tok in str(b).lower() for tok in ("hair", "twin", "bang", "ahoge", "ponytail"))
            ]
            max_tr = VRCHAT_BUDGETS["pc"]["physbone_transforms_good"]
            max_ch = VRCHAT_BUDGETS["pc"]["physbone_components_good"]
            if len(hair_bones) > max_tr and rules.applies("vrchat_physbone_budget"):
                est_chains = max(1, len(hair_bones) // 4)
                rules.add(
                    "vrchat_physbone_budget", name,
                    "<= %d transforms (PC Good advisory)" % max_tr,
                    "%d hair bones (~%d chains)" % (len(hair_bones), est_chains),
                    fixable=False, chains=est_chains, transforms=len(hair_bones),
                    platform="PC", max_chains=max_ch, max_transforms=max_tr,
                )

    subject = mesh_names[0] if len(mesh_names) == 1 else "scene"
    pc_lim = VRCHAT_BUDGETS["pc"]["hair_tris_advisory"]
    q_lim = VRCHAT_BUDGETS["quest"]["hair_tris_advisory"]
    if total_tris > pc_lim and rules.applies("vrchat_tris_pc"):
        rules.add(
            "vrchat_tris_pc", subject,
            "<= %d triangles (PC hair-only advisory)" % pc_lim,
            "%d triangles" % total_tris,
            fixable=False, tris=total_tris, limit=pc_lim,
        )
    elif total_tris > q_lim and rules.applies("vrchat_tris_quest"):
        rules.add(
            "vrchat_tris_quest", subject,
            "<= %d triangles (Quest hair-only advisory)" % q_lim,
            "%d triangles" % total_tris,
            fixable=False, tris=total_tris, limit=q_lim,
        )

    slot_lim = VRCHAT_BUDGETS["pc"]["hair_material_slots_advisory"]
    if total_slots > slot_lim and rules.applies("vrchat_material_slots"):
        rules.add(
            "vrchat_material_slots", subject,
            "<= %d material slots" % slot_lim,
            "%d material slots" % total_slots,
            fixable=False, slots=total_slots, limit=slot_lim,
        )
