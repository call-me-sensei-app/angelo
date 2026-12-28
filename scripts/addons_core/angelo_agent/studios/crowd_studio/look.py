# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic hashing, linear wardrobe/team/skin palettes, and Instancer shaders for Crowd Studio."""

from __future__ import annotations

import numpy as np

from .spec import ATTR_BOTTOM, ATTR_SKIN, ATTR_TOP

# 64-bit SplitMix deterministic hashing so changing crowd count NEVER reshuffles earlier agents.
_MASK64 = (1 << 64) - 1
_MASK32 = (1 << 32) - 1


def stable_hash_u64(seed, *keys):
    """Deterministic 64-bit hash from integer seed and integer/string keys (OS- & run-independent)."""
    h = (int(seed) & _MASK64) ^ 0x9E3779B97F4A7C15
    for k in keys:
        if isinstance(k, str):
            kv = 0xCBF29CE484222325
            for b in k.encode("utf-8"):
                kv = ((kv ^ b) * 0x100000001B3) & _MASK64
        else:
            kv = int(k) & _MASK64
        h = (h ^ ((kv + 0x9E3779B97F4A7C15) & _MASK64)) & _MASK64
        h = ((h ^ (h >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        h = ((h ^ (h >> 27)) * 0x94D049BB133111EB) & _MASK64
        h = (h ^ (h >> 31)) & _MASK64
    return h


def stable_hash_u32(seed, *keys):
    return int(stable_hash_u64(seed, *keys) & _MASK32)


def stable_float01(seed, *keys):
    """Deterministic uniform float in [0.0, 1.0)."""
    return float((stable_hash_u64(seed, *keys) >> 11) * (1.0 / (1 << 53)))


def hash_keys_u32_vec(seed, keys_arr, salt=0):
    """Vectorized deterministic uint32 hash for a 1D uint64/int64 key array (NumPy)."""
    k = np.asarray(keys_arr, dtype=np.uint64)
    h = np.bitwise_xor(k, np.uint64((int(seed) + int(salt) * 0x9E3779B9) & _MASK64))
    h = (h + np.uint64(0x9E3779B97F4A7C15))
    h = np.bitwise_xor(h, np.right_shift(h, np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    h = np.bitwise_xor(h, np.right_shift(h, np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    h = np.bitwise_xor(h, np.right_shift(h, np.uint64(31)))
    return (h & np.uint64(_MASK32)).astype(np.uint32)


def hash_keys_float01_vec(seed, keys_arr, salt=0):
    """Vectorized deterministic uniform float32 in [0.0, 1.0) from stable agent IDs."""
    u = hash_keys_u32_vec(seed, keys_arr, salt=salt).astype(np.float64)
    return (u * (1.0 / 4294967296.0)).astype(np.float32)


def _srgb_to_linear(c):
    c = max(0.0, min(1.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _hex_to_lin_rgba(hex_str):
    s = hex_str.lstrip("#")
    r = int(s[0:2], 16) / 255.0
    g = int(s[2:4], 16) / 255.0
    b = int(s[4:6], 16) / 255.0
    return (_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b), 1.0)


# Realistic diverse linear-RGB skin tones.
SKIN_TONES = tuple(
    _hex_to_lin_rgba(h)
    for h in (
        "#F3D2BD", "#E8BFA3", "#DCA987", "#C98F6B",
        "#B27450", "#955A3B", "#77442B", "#5A3320",
    )
)

# High-contrast team jersey colors (for STADIUM_TEAMS or multi-team events).
TEAM_COLORS = tuple(
    _hex_to_lin_rgba(h)
    for h in (
        "#D62828", "#1D4ED8", "#15803D", "#EAB308",
        "#7E22CE", "#EA580C", "#0891B2", "#DB2777",
    )
)

# Curated linear-space wardrobe palettes (tops, bottoms).
PALETTE_SWATCHES = {
    "CASUAL": (
        tuple(_hex_to_lin_rgba(h) for h in ("#2F5D8C", "#B84A39", "#3B7A57", "#D9A441", "#5E548E", "#C86D51", "#EAEAEA", "#333842")),
        tuple(_hex_to_lin_rgba(h) for h in ("#263445", "#3B4252", "#4B3E35", "#2B2D30", "#5C5346", "#1F2937")),
    ),
    "BUSINESS": (
        tuple(_hex_to_lin_rgba(h) for h in ("#1F2937", "#2C353F", "#374151", "#1E3A5F", "#4B5563", "#CBD5E1", "#27272A")),
        tuple(_hex_to_lin_rgba(h) for h in ("#18181B", "#1F2937", "#2E3440", "#33363D", "#252B36")),
    ),
    "STADIUM_TEAMS": (
        tuple(_hex_to_lin_rgba(h) for h in ("#D62828", "#1D4ED8", "#EAB308", "#15803D", "#F4F4F5", "#27272A")),
        tuple(_hex_to_lin_rgba(h) for h in ("#263445", "#1F2937", "#33363D", "#44403C")),
    ),
    "SUMMER": (
        tuple(_hex_to_lin_rgba(h) for h in ("#F59E0B", "#10B981", "#38BDF8", "#F472B6", "#FB7185", "#FEF08A", "#FFFFFF", "#FB923C")),
        tuple(_hex_to_lin_rgba(h) for h in ("#64748B", "#C2B280", "#3B82F6", "#94A3B8", "#D6C6A5", "#475569")),
    ),
    "MONOCHROME": (
        tuple(_hex_to_lin_rgba(h) for h in ("#18181B", "#27272A", "#3F3F46", "#52525B", "#71717A", "#A1A1AA", "#D4D4D8", "#F4F4F5")),
        tuple(_hex_to_lin_rgba(h) for h in ("#111113", "#1F1F23", "#2D2D32", "#3A3A40")),
    ),
    "NIGHTLIFE": (
        tuple(_hex_to_lin_rgba(h) for h in ("#9D174D", "#4C1D95", "#1E1B4B", "#0F766E", "#BE123C", "#18181B", "#CA8A04", "#312E81")),
        tuple(_hex_to_lin_rgba(h) for h in ("#09090B", "#18181B", "#1E1B4B", "#27272A")),
    ),
}


def resolve_agent_colors(agent_ids, *, seed=42, palette="CASUAL", teams=1, team_ratio=0.65):
    """Resolve deterministic linear RGBA colors per agent (skin, top, bottom, team_idx)."""
    ids = np.asarray(agent_ids, dtype=np.uint64)
    n = len(ids)
    pal_key = str(palette or "CASUAL").upper()
    tops_sw, bots_sw = PALETTE_SWATCHES.get(pal_key, PALETTE_SWATCHES["CASUAL"])

    skin_arr = np.asarray(SKIN_TONES, dtype=np.float32)
    top_arr = np.asarray(tops_sw, dtype=np.float32)
    bot_arr = np.asarray(bots_sw, dtype=np.float32)
    team_arr = np.asarray(TEAM_COLORS, dtype=np.float32)

    h_skin = hash_keys_u32_vec(seed, ids, salt=101) % len(skin_arr)
    h_top = hash_keys_u32_vec(seed, ids, salt=202) % len(top_arr)
    h_bot = hash_keys_u32_vec(seed, ids, salt=303) % len(bot_arr)
    jitter_s = (hash_keys_float01_vec(seed, ids, salt=404) - 0.5) * 0.10
    jitter_t = (hash_keys_float01_vec(seed, ids, salt=505) - 0.5) * 0.14
    jitter_b = (hash_keys_float01_vec(seed, ids, salt=606) - 0.5) * 0.10

    skin = np.clip(skin_arr[h_skin] * (1.0 + jitter_s[:, None]), 0.0, 1.0)
    skin[:, 3] = 1.0
    top = np.clip(top_arr[h_top] * (1.0 + jitter_t[:, None]), 0.0, 1.0)
    top[:, 3] = 1.0
    bottom = np.clip(bot_arr[h_bot] * (1.0 + jitter_b[:, None]), 0.0, 1.0)
    bottom[:, 3] = 1.0

    n_teams = max(1, min(8, int(teams or 1)))
    team_idx = np.zeros(n, dtype=np.int32)
    if n_teams > 1 or pal_key == "STADIUM_TEAMS":
        eff_teams = max(2, n_teams) if pal_key == "STADIUM_TEAMS" else n_teams
        assigned = (hash_keys_u32_vec(seed, ids, salt=707) % eff_teams).astype(np.int32)
        u_team = hash_keys_float01_vec(seed, ids, salt=808)
        in_team = u_team < float(max(0.0, min(1.0, team_ratio)))
        team_idx = np.where(in_team, assigned + 1, 0).astype(np.int32)
        if np.any(in_team):
            tc = team_arr[assigned[in_team]]
            tc = np.clip(tc * (1.0 + jitter_t[in_team, None] * 0.5), 0.0, 1.0)
            tc[:, 3] = 1.0
            top[in_team] = tc

    return skin.astype(np.float32), top.astype(np.float32), bottom.astype(np.float32), team_idx


def _build_instancer_material(name, attr_name, fallback_rgba, roughness=0.65, subsurface=0.0):
    import bpy

    mat = bpy.data.materials.get(name)
    if mat is not None and mat.get("angelo_crowd_mat_v1") == attr_name:
        return mat
    mat = bpy.data.materials.new(name)
    mat["angelo_crowd_mat_v1"] = attr_name
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (420, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (140, 0)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    if subsurface > 0.0 and "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = float(subsurface)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    if attr_name:
        attr = nt.nodes.new("ShaderNodeAttribute")
        attr.location = (-320, 40)
        attr.attribute_type = "INSTANCER"
        attr.attribute_name = attr_name
        # Blend fallback when Alpha == 0 (e.g., bank preview outside crowd) vs live attribute when Alpha > 0.
        mix = nt.nodes.new("ShaderNodeMix")
        mix.location = (-80, 40)
        mix.data_type = "RGBA"
        mix.inputs["A"].default_value = tuple(float(c) for c in fallback_rgba)
        nt.links.new(attr.outputs["Alpha"], mix.inputs["Factor"])
        nt.links.new(attr.outputs["Color"], mix.inputs["B"])
        nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = tuple(float(c) for c in fallback_rgba)
    return mat


def ensure_builtin_crowd_materials():
    """Return the 5 shared Instancer-attribute PBR materials for built-in crowd actors."""
    return (
        _build_instancer_material("AngeloCrowd_Skin", ATTR_SKIN, SKIN_TONES[2], roughness=0.52, subsurface=0.12),
        _build_instancer_material("AngeloCrowd_Top", ATTR_TOP, PALETTE_SWATCHES["CASUAL"][0][0], roughness=0.72),
        _build_instancer_material("AngeloCrowd_Bottom", ATTR_BOTTOM, PALETTE_SWATCHES["CASUAL"][1][0], roughness=0.78),
        _build_instancer_material("AngeloCrowd_Shoes", "", _hex_to_lin_rgba("#23252A"), roughness=0.58),
        _build_instancer_material("AngeloCrowd_HairHat", "", _hex_to_lin_rgba("#2E231D"), roughness=0.66),
    )


def clone_and_tint_actor_materials(mesh_data, bank_tag, tint_strength=0.22):
    """Clone materials on a bank-owned mesh copy and add subtle per-instance tinting without touching source mats."""
    import hashlib
    import bpy

    if not getattr(mesh_data, "materials", None):
        return
    for idx, src_mat in enumerate(list(mesh_data.materials)):
        if src_mat is None or src_mat.get("angelo_crowd_mat_v1") is not None:
            continue
        m_full = str(getattr(src_mat, "name_full", None) or src_mat.name)
        m_hash = hashlib.sha256(m_full.encode("utf-8")).hexdigest()[:10]
        copy_name = f"_ACMat_{bank_tag}_{m_hash}"
        mat = bpy.data.materials.get(copy_name)
        if mat is None:
            mat = src_mat.copy()
            mat.name = copy_name
            mat["angelo_crowd_bank_mat"] = bank_tag
            nt = getattr(mat, "node_tree", None)
            if nt is not None:
                bsdf = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
                if bsdf is not None and "Base Color" in bsdf.inputs:
                    bc = bsdf.inputs["Base Color"]
                    attr = nt.nodes.new("ShaderNodeAttribute")
                    attr.attribute_type = "INSTANCER"
                    attr.attribute_name = ATTR_TOP
                    attr.location = (bsdf.location.x - 420, bsdf.location.y + 180)
                    mix = nt.nodes.new("ShaderNodeMix")
                    mix.data_type = "RGBA"
                    mix.blend_type = "MIX"
                    mix.location = (bsdf.location.x - 180, bsdf.location.y + 120)
                    mul = nt.nodes.new("ShaderNodeMath")
                    mul.operation = "MULTIPLY"
                    mul.inputs[1].default_value = float(tint_strength)
                    mul.location = (bsdf.location.x - 280, bsdf.location.y + 240)
                    nt.links.new(attr.outputs["Alpha"], mul.inputs[0])
                    nt.links.new(mul.outputs["Value"], mix.inputs["Factor"])
                    if bc.is_linked:
                        src_sock = bc.links[0].from_socket
                        nt.links.remove(bc.links[0])
                        nt.links.new(src_sock, mix.inputs["A"])
                    else:
                        mix.inputs["A"].default_value = tuple(bc.default_value)
                    nt.links.new(attr.outputs["Color"], mix.inputs["B"])
                    nt.links.new(mix.outputs["Result"], bc)
        mesh_data.materials[idx] = mat
