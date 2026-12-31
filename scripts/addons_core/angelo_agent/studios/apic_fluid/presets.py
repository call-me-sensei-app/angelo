# SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Physical SI presets for Sparse-Tiled GPU APIC Liquids & Containers (NO_NUMPY_OK)."""

LIQUID_PRESETS = {
    "CUSTOM": {
        "label": "Custom Liquid",
        "surface_tension": 0.0,
        "kinematic_viscosity": 1.0e-6,
        "foam_viscosity": 1.0e-6,
        "foam_drag_linear": 0.0,
        "foam_drag_quad": 0.0,
        "foam_reach_m": 0.003,
        "rest_density": 1000.0,
        "default_emitter_mode": "BLOCK",
        "default_container_profile": "NONE",
        "default_domain_bounds": [-0.6, -0.6, 0.0, 0.6, 0.6, 1.2],
        "default_inflow_pos": [0.0, 0.0, 0.85],
        "default_inflow_radius_m": 0.04,
        "default_inflow_vel": [0.0, 0.0, -0.6],
        "default_flow_rate_ml_s": 250.0,
        "default_flutter": 0.0,
        "default_frames": 24,
        "default_particle_count": 4096,
        "default_cell_size_m": 0.025,
        "default_bubbles": False,
        "default_steam": False,
        "shader_kind": "WATER",
        "base_color": (0.78, 0.92, 0.99),
        "roughness": 0.03,
        "ior": 1.333,
        "transmission": 0.95,
        "sss_weight": 0.0,
        "sss_scale_m": 0.0,
    },
    "WATER_SPLASH": {
        "label": "Clear Water Splash",
        "surface_tension": 0.0728,
        "kinematic_viscosity": 1.0e-6,
        "foam_viscosity": 1.2e-6,
        "foam_drag_linear": 0.0,
        "foam_drag_quad": 0.0,
        "foam_reach_m": 0.004,
        "rest_density": 998.0,
        "default_emitter_mode": "BLOCK",
        "default_container_profile": "BOWL",
        "default_domain_bounds": [-0.09, -0.09, 0.0, 0.09, 0.09, 0.16],
        "default_inflow_pos": [0.0, 0.0, 0.12],
        "default_inflow_radius_m": 0.012,
        "default_inflow_vel": [0.0, 0.0, -0.55],
        "default_flow_rate_ml_s": 45.0,
        "default_flutter": 0.04,
        "default_frames": 24,
        "default_particle_count": 12000,
        "default_cell_size_m": 0.0038,
        "default_bubbles": False,
        "default_steam": False,
        "shader_kind": "WATER",
        "base_color": (0.82, 0.94, 1.0),
        "roughness": 0.02,
        "ior": 1.333,
        "transmission": 0.98,
        "sss_weight": 0.0,
        "sss_scale_m": 0.0,
    },
    "ESPRESSO_POUR": {
        "label": "Espresso Pour & Crema",
        "surface_tension": 0.046,
        "kinematic_viscosity": 6.0e-6,
        "foam_viscosity": 5.5e-5,
        "foam_drag_linear": 25.0,
        "foam_drag_quad": 300.0,
        "foam_reach_m": 0.003,
        "rest_density": 1010.0,
        "default_emitter_mode": "POUR_STREAM",
        "default_container_profile": "ESPRESSO_CUP",
        "default_domain_bounds": [-0.034, -0.034, 0.0, 0.034, 0.034, 0.165],
        "default_inflow_pos": [0.0, 0.0, 0.155],
        "default_inflow_radius_m": 0.0023,
        "default_inflow_vel": [0.0, 0.0, -0.35],
        "default_flow_rate_ml_s": 3.2,
        "default_flutter": 0.06,
        "default_frames": 36,
        "default_particle_count": 32000,
        "default_cell_size_m": 0.0018,
        "default_bubbles": True,
        "default_steam": True,
        "shader_kind": "ESPRESSO_CREMA",
        "base_color": (0.56, 0.31, 0.12),
        "dark_color": (0.14, 0.06, 0.02),
        "roughness": 0.14,
        "ior": 1.34,
        "transmission": 0.0,
        "sss_weight": 0.85,
        "sss_scale_m": 0.0004,
    },
    "HONEY_DRIP": {
        "label": "Viscous Honey Drip",
        "surface_tension": 0.055,
        "kinematic_viscosity": 4.5e-4,
        "foam_viscosity": 6.0e-4,
        "foam_drag_linear": 6.0,
        "foam_drag_quad": 40.0,
        "foam_reach_m": 0.005,
        "rest_density": 1420.0,
        "default_emitter_mode": "POUR_STREAM",
        "default_container_profile": "BOWL",
        "default_domain_bounds": [-0.09, -0.09, 0.0, 0.09, 0.09, 0.16],
        "default_inflow_pos": [0.0, 0.0, 0.145],
        "default_inflow_radius_m": 0.0045,
        "default_inflow_vel": [0.0, 0.0, -0.22],
        "default_flow_rate_ml_s": 8.5,
        "default_flutter": 0.03,
        "default_frames": 30,
        "default_particle_count": 24000,
        "default_cell_size_m": 0.0032,
        "default_bubbles": False,
        "default_steam": False,
        "shader_kind": "HONEY",
        "base_color": (0.86, 0.50, 0.06),
        "roughness": 0.05,
        "ior": 1.49,
        "transmission": 0.82,
        "sss_weight": 0.25,
        "sss_scale_m": 0.002,
    },
    "MILK_POUR": {
        "label": "Creamy Milk Pour",
        "surface_tension": 0.050,
        "kinematic_viscosity": 2.1e-6,
        "foam_viscosity": 2.8e-5,
        "foam_drag_linear": 14.0,
        "foam_drag_quad": 120.0,
        "foam_reach_m": 0.004,
        "rest_density": 1030.0,
        "default_emitter_mode": "POUR_STREAM",
        "default_container_profile": "TUMBLER_GLASS",
        "default_domain_bounds": [-0.048, -0.048, 0.0, 0.048, 0.048, 0.19],
        "default_inflow_pos": [0.0, 0.0, 0.178],
        "default_inflow_radius_m": 0.0036,
        "default_inflow_vel": [0.0, 0.0, -0.42],
        "default_flow_rate_ml_s": 12.0,
        "default_flutter": 0.05,
        "default_frames": 30,
        "default_particle_count": 32000,
        "default_cell_size_m": 0.0025,
        "default_bubbles": True,
        "default_steam": False,
        "shader_kind": "MILK",
        "base_color": (0.96, 0.94, 0.89),
        "roughness": 0.08,
        "ior": 1.35,
        "transmission": 0.0,
        "sss_weight": 0.95,
        "sss_scale_m": 0.004,
    },
    "CHAMPAGNE_FIZZ": {
        "label": "Champagne & Foam Fizz",
        "surface_tension": 0.048,
        "kinematic_viscosity": 1.5e-6,
        "foam_viscosity": 3.5e-5,
        "foam_drag_linear": 18.0,
        "foam_drag_quad": 180.0,
        "foam_reach_m": 0.005,
        "rest_density": 995.0,
        "default_emitter_mode": "POUR_STREAM",
        "default_container_profile": "TUMBLER_GLASS",
        "default_domain_bounds": [-0.048, -0.048, 0.0, 0.048, 0.048, 0.19],
        "default_inflow_pos": [0.0, 0.0, 0.178],
        "default_inflow_radius_m": 0.0032,
        "default_inflow_vel": [0.0, 0.0, -0.45],
        "default_flow_rate_ml_s": 10.5,
        "default_flutter": 0.06,
        "default_frames": 30,
        "default_particle_count": 32000,
        "default_cell_size_m": 0.0025,
        "default_bubbles": True,
        "default_steam": False,
        "shader_kind": "CHAMPAGNE",
        "base_color": (0.95, 0.84, 0.52),
        "roughness": 0.03,
        "ior": 1.335,
        "transmission": 0.92,
        "sss_weight": 0.15,
        "sss_scale_m": 0.001,
    },
}

LIQUID_PRESET_NAMES = tuple(LIQUID_PRESETS.keys())

QUALITY_TIERS = {
    "DRAFT": {
        "label": "Draft",
        "particle_count": 24000,
        "frames": 24,
        "cell_size_scale": 1.18,
        "mgpcg_iters": 16,
        "max_tiles": 2048,
        "hint": "Fast timing & silhouette test (~1-3 s)",
    },
    "PREVIEW": {
        "label": "Preview",
        "particle_count": 120000,
        "frames": 48,
        "cell_size_scale": 1.0,
        "mgpcg_iters": 24,
        "max_tiles": 4096,
        "hint": "Balanced lookdev & foam preview",
    },
    "FINAL": {
        "label": "Final",
        "particle_count": 480000,
        "frames": 96,
        "cell_size_scale": 0.72,
        "mgpcg_iters": 32,
        "max_tiles": 10240,
        "hint": "Production shot resolution",
    },
    "HERO": {
        "label": "Hero",
        "particle_count": 2400000,
        "frames": 180,
        "cell_size_scale": 0.48,
        "mgpcg_iters": 40,
        "max_tiles": 24576,
        "hint": "Macro close-up GPU hero pour",
    },
}

QUALITY_TIER_NAMES = ("CUSTOM", "DRAFT", "PREVIEW", "FINAL", "HERO")

# Clean-room revolved container profiles in SI metres: [(r_inner_m, r_outer_m, z_m), ...]
CONTAINER_PROFILES = {
    "NONE": (),
    "ESPRESSO_CUP": (
        (0.0175, 0.0230, 0.0070),
        (0.0205, 0.0255, 0.0180),
        (0.0240, 0.0278, 0.0360),
        (0.0265, 0.0292, 0.0520),
        (0.0275, 0.0295, 0.0650),
    ),
    "TUMBLER_GLASS": (
        (0.0320, 0.0360, 0.0100),
        (0.0345, 0.0380, 0.0450),
        (0.0375, 0.0405, 0.0850),
        (0.0395, 0.0420, 0.1150),
    ),
    "BOWL": (
        (0.0380, 0.0440, 0.0080),
        (0.0580, 0.0630, 0.0280),
        (0.0720, 0.0760, 0.0550),
        (0.0780, 0.0820, 0.0750),
    ),
}

CONTAINER_PROFILE_NAMES = tuple(CONTAINER_PROFILES.keys())


def resolve_liquid_preset(name):
    key = str(name or "CUSTOM").upper()
    return dict(LIQUID_PRESETS.get(key, LIQUID_PRESETS["CUSTOM"]))


def resolve_container_profile(name):
    key = str(name or "NONE").upper()
    return CONTAINER_PROFILES.get(key, ())


def resolve_quality_tier(tier_name):
    key = str(tier_name or "CUSTOM").upper()
    return dict(QUALITY_TIERS[key]) if key in QUALITY_TIERS else None


def estimate_apic_vram_mb(domain_bounds, cell_size_m, particle_count, max_tiles=6500):
    """Estimate approximate GPU/RAM working set in MB for UI telemetry & pre-flight guidance."""
    import math

    dx = max(0.0002, float(cell_size_m))
    spans = [max(dx, float(domain_bounds[i + 3]) - float(domain_bounds[i])) for i in range(3)]
    dims = [min(512, max(8, int(math.ceil(s / dx)))) for s in spans]
    bx, by, bz = [max(1, (d + 7) // 8) for d in dims]
    tiles = min(int(max(64, max_tiles)), bx * by * bz)
    # 64 bytes/particle (pos, vel, C[9], age) + ~108 bytes/active cell (512 cells/tile) + solid SDF if <=256^3
    p_bytes = int(max(0, particle_count)) * 64
    t_bytes = tiles * 512 * 108
    n_dense = dims[0] * dims[1] * dims[2]
    s_bytes = (n_dense * 8) if n_dense <= (256 ** 3) else 0
    return {
        "grid_dims": dims,
        "est_mb": round((p_bytes + t_bytes + s_bytes) / (1024.0 * 1024.0), 1),
        "max_tiles_cap": tiles,
    }
