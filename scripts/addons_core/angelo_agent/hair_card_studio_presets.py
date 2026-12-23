# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative production presets & natural melanin color palettes for Hair Card Studio (NO_NUMPY_OK)."""

import copy

from .hair_card_studio_spec import STYLE_PRESETS, validate_recipe

# Natural pigment presets (melanin, redness, root_darkness, tip_lightening, streaks, grey)
# Mapped deterministically to linear root/mid/tip RGB in hair_card_encode_math.py.
COLOR_PALETTES = {
    "ESPRESSO": {
        "label": "Espresso",
        "melanin": 0.86, "redness": 0.18, "root_darkness": 0.34,
        "tip_lightening": 0.14, "streaks_pct": 0.06, "streaks_shift": 0.14, "grey_pct": 0.0,
        "variation": 0.11, "swatch_rgba": (0.14, 0.09, 0.07, 1.0),
    },
    "CHESTNUT": {
        "label": "Chestnut",
        "melanin": 0.64, "redness": 0.42, "root_darkness": 0.30,
        "tip_lightening": 0.18, "streaks_pct": 0.10, "streaks_shift": 0.18, "grey_pct": 0.0,
        "variation": 0.13, "swatch_rgba": (0.34, 0.18, 0.11, 1.0),
    },
    "AUBURN": {
        "label": "Auburn",
        "melanin": 0.50, "redness": 0.78, "root_darkness": 0.28,
        "tip_lightening": 0.22, "streaks_pct": 0.12, "streaks_shift": 0.20, "grey_pct": 0.0,
        "variation": 0.14, "swatch_rgba": (0.50, 0.21, 0.10, 1.0),
    },
    "BLONDE": {
        "label": "Honey Blonde",
        "melanin": 0.24, "redness": 0.34, "root_darkness": 0.36,
        "tip_lightening": 0.20, "streaks_pct": 0.16, "streaks_shift": 0.18, "grey_pct": 0.0,
        "variation": 0.14, "swatch_rgba": (0.78, 0.62, 0.36, 1.0),
    },
    "RAVEN": {
        "label": "Raven Black",
        "melanin": 0.96, "redness": 0.08, "root_darkness": 0.26,
        "tip_lightening": 0.08, "streaks_pct": 0.04, "streaks_shift": 0.10, "grey_pct": 0.0,
        "variation": 0.09, "swatch_rgba": (0.06, 0.06, 0.07, 1.0),
    },
    "SILVER": {
        "label": "Silver Ash",
        "melanin": 0.22, "redness": 0.08, "root_darkness": 0.24,
        "tip_lightening": 0.12, "streaks_pct": 0.12, "streaks_shift": -0.14, "grey_pct": 0.85,
        "variation": 0.11, "swatch_rgba": (0.72, 0.74, 0.78, 1.0),
    },
}


def _color_block(preset_name):
    c = dict(COLOR_PALETTES[preset_name])
    c.pop("label", None)
    c.pop("swatch_rgba", None)
    c["preset"] = preset_name
    return c


def _base_recipe(preset, color_preset, *, tri_budget=25000, seed=19, hairline=None, anchors=None, accessories=None, layers=()):
    return {
        "version": 1,
        "preset": preset,
        "seed": seed,
        "tri_budget": tri_budget,
        "atlas_resolution": 1024,
        "shader_profile": "PORTABLE",
        "asymmetry": 0.28,
        "macros": {
            "length": 1.0, "volume": 1.0, "clump": 1.0,
            "wave": 1.0, "frizz": 1.0, "hairline_softness": 1.0,
        },
        "color": _color_block(color_preset),
        "hairline": hairline or {
            "forehead": 0.0, "temple_L": -0.02, "temple_R": -0.015,
            "sideburn_L": 0.0, "sideburn_R": 0.0,
            "ear_back_L": 0.0, "ear_back_R": 0.0, "nape": 0.0,
        },
        "anchors": anchors or {},
        "accessories": accessories or [],
        "layers": list(layers),
    }


PRESET_DEFINITIONS = {
    "WAVY_PONYTAIL": {
        "label": "Wavy Ponytail",
        "tags": ("long", "ponytail", "wavy", "updo", "accessories"),
        "summary": "Sleek gathered crown, soft baby-hair hairline, high cascading S-wave ponytail, ear wisps & flower pins.",
        "recipe": _base_recipe(
            "WAVY_PONYTAIL", "ESPRESSO", tri_budget=26000, seed=19,
            anchors={"tie": {"az": 180.0, "el": 44.0, "offset_hu": 0.055, "radius_hu": 0.068}},
            accessories=[
                {"kind": "tie_band", "anchor": "tie", "radius_hu": 0.078, "color_hex": "#2A1F1A"},
                {"kind": "flower_pin", "anchor": "tie", "az_offset": -58.0, "el_offset": 8.0, "scale_hu": 0.068, "color_hex": "#F4E2C6"},
                {"kind": "flower_pin", "anchor": "tie", "az_offset": -76.0, "el_offset": -4.0, "scale_hu": 0.060, "color_hex": "#F0C5CF"},
                {"kind": "flower_pin", "anchor": "tie", "az_offset": 58.0, "el_offset": 6.0, "scale_hu": 0.062, "color_hex": "#E6C775"},
            ],
            layers=[
                {
                    "id": "scalp_cap", "name": "Scalp Cap", "tier": "cap", "shell": 0, "color_hex": "#F5A3B5",
                    "intent": "Opaque dark scalp base with soft hairline fade so no skin shows through gathered strands.",
                    "region": {"band": [0.0, None], "fade_start": 0.015, "fade_end": 0.095},
                    "flow": {"type": "cap"}, "shape": {"length_hu": 0.05},
                    "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.05, "density": 1.0},
                },
                {
                    "id": "hairline_baby", "name": "Hairline Baby Hair", "tier": "hairline", "shell": 1, "color_hex": "#F79BB4",
                    "intent": "Feathered forehead, temple & nape baby-hair transition dissolving the wig edge.",
                    "region": {"band": [0.0, 0.075]},
                    "flow": {"type": "gather", "to": "tie", "lift": 0.004},
                    "shape": {"length_hu": 0.11, "tip_stagger": 0.35, "frizz": 0.008},
                    "cards": {"slot": "BABY_A", "profile": "FLAT", "width_hu": 0.036, "count": 96, "segments": 5, "root_embed_hu": 0.006},
                },
                {
                    "id": "crown_gather", "name": "Crown Gather", "tier": "undercoat", "shell": 1, "color_hex": "#CBE38B",
                    "intent": "Tight combed scalp cards converging smoothly onto the finite ponytail tie ring.",
                    "region": {"band": [0.010, None]},
                    "flow": {"type": "gather", "to": "tie", "lift": 0.022},
                    "shape": {"length_hu": 0.42, "tip_stagger": 0.08, "clump_count": 18, "clump_strength": 0.45, "wave_amp": 0.004, "wave_freq": 1.2},
                    "cards": {"slot": "DENSE_A", "profile": "ARCH", "width_hu": 0.095, "count": 110, "overlap": 0.58, "segments": 8, "arch_height": 0.08, "root_embed_hu": 0.010},
                },
                {
                    "id": "crown_sheen", "name": "Crown Sheen Layer", "tier": "structural", "shell": 2, "color_hex": "#F5D97E",
                    "intent": "Mid-density top sheen ribbons over the gather to break up uniformity and catch crown highlights.",
                    "region": {"band": [0.05, None]},
                    "flow": {"type": "gather", "to": "tie", "lift": 0.032},
                    "shape": {"length_hu": 0.44, "tip_stagger": 0.12, "clump_count": 14, "clump_strength": 0.55, "wave_amp": 0.006, "wave_freq": 1.4},
                    "cards": {"slot": "MID_A", "profile": "ARCH", "width_hu": 0.068, "count": 72, "overlap": 0.48, "segments": 8, "arch_height": 0.10},
                },
                {
                    "id": "tail_core", "name": "Ponytail Core", "tier": "undercoat", "shell": 1, "color_hex": "#7AD4E6",
                    "intent": "Dense inner ponytail volume cascading from the tie with coherent S-waves.",
                    "region": {"band": [0.0, None]},
                    "flow": {"type": "tail", "from": "tie", "drop": 0.88, "lift": 0.18},
                    "shape": {"length_hu": 1.38, "tip_stagger": 0.24, "wave_amp": 0.052, "wave_freq": 2.4, "wave_coherence": 0.82, "clump_count": 12, "clump_strength": 0.65, "bloom": 0.18, "taper": 0.72},
                    "cards": {"slot": "DENSE_B", "profile": "CROSS", "width_hu": 0.115, "count": 48, "segments": 14, "cross_angle_deg": 42.0, "twist_deg": 28.0},
                },
                {
                    "id": "tail_waves", "name": "Ponytail Outer Waves", "tier": "detail", "shell": 2, "color_hex": "#8EE8DC",
                    "intent": "Layered cascading outer S-wave clumps with distinct negative-space silhouette rhythm.",
                    "region": {"band": [0.0, None]},
                    "flow": {"type": "tail", "from": "tie", "drop": 0.84, "lift": 0.24},
                    "shape": {"length_hu": 1.48, "tip_stagger": 0.34, "wave_amp": 0.072, "wave_freq": 2.8, "wave_coherence": 0.76, "clump_count": 16, "clump_strength": 0.58, "bloom": 0.24, "taper": 0.65},
                    "cards": {"slot": "MID_B", "profile": "ARCH", "width_hu": 0.088, "count": 88, "segments": 14, "arch_height": 0.14, "twist_deg": 42.0},
                },
                {
                    "id": "ear_wisps", "name": "Ear & Sideburn Wisps", "tier": "detail", "shell": 2, "color_hex": "#B79AF2",
                    "intent": "Delicate tucked sideburn tendrils softly framing the cheekbones.",
                    "region": {"band": [0.0, 0.07], "zones": ["sideburn_L", "sideburn_R"]},
                    "flow": {"type": "fall", "lift": 0.008, "tuck_ears": True},
                    "shape": {"length_hu": 0.24, "tip_stagger": 0.30, "wave_amp": 0.018, "wave_freq": 1.6, "wave_coherence": 0.72, "clump_count": 4, "clump_strength": 0.55},
                    "cards": {"slot": "WISPY", "profile": "ARCH", "width_hu": 0.036, "count": 12, "segments": 8, "arch_height": 0.10},
                },
                {
                    "id": "flyaways", "name": "Silhouette Flyaways", "tier": "flyaway", "shell": 3, "color_hex": "#F49F6B",
                    "intent": "Sparse wispy strands breaking the crown crest and ponytail outline.",
                    "region": {"band": [0.0, None]},
                    "flow": {"type": "tail", "from": "tie", "drop": 0.78, "lift": 0.28},
                    "shape": {"length_hu": 1.32, "tip_stagger": 0.42, "wave_amp": 0.092, "wave_freq": 3.1, "wave_coherence": 0.55, "frizz": 0.022, "bloom": 0.28},
                    "cards": {"slot": "WISPY", "profile": "FLAT", "width_hu": 0.062, "count": 32, "segments": 12, "twist_deg": 55.0},
                },
            ],
        ),
    },
    "CURLY_FADE": {
        "label": "Curly Taper Fade",
        "tags": ("short", "curly", "coily", "fade", "taper"),
        "summary": "Dropped behind-ear buzz fade cap transitioning smoothly through short upright hairs into tight crown coils.",
        "recipe": _base_recipe(
            "CURLY_FADE", "RAVEN", tri_budget=32000, seed=31,
            hairline={
                "forehead": 0.03, "temple_L": 0.01, "temple_R": 0.015,
                "sideburn_L": 0.04, "sideburn_R": 0.035,
                "ear_back_L": -0.02, "ear_back_R": -0.02, "nape": 0.04,
            },
            layers=[
                {
                    "id": "fade_cap", "name": "Taper Fade Cap", "tier": "cap", "shell": 0, "color_hex": "#F2B66D",
                    "intent": "Dropped behind-ear scalp fade shell smoothly ramping from bare skin into dark buzzed hair.",
                    "region": {"band": [0.0, None], "fade_start": 0.0, "fade_end": 0.18, "drop_behind_ear": 0.14},
                    "flow": {"type": "cap"}, "shape": {"length_hu": 0.04},
                    "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.04, "density": 1.0},
                },
                {
                    "id": "fade_transition", "name": "Fade Transition Cards", "tier": "transition", "shell": 1, "color_hex": "#E8A258",
                    "intent": "Short directional tapered cards bridging the buzz fade into the upper curls with zero hard step.",
                    "region": {"band": [0.14, 0.34], "drop_behind_ear": 0.14},
                    "flow": {"type": "fall", "lift": 0.015},
                    "shape": {"length_hu": 0.058, "tip_stagger": 0.35, "curl_amp": 0.010, "curl_turns": 0.7, "frizz": 0.006},
                    "cards": {"slot": "BABY_B", "profile": "FLAT", "width_hu": 0.036, "count": 190, "segments": 4, "root_embed_hu": 0.004},
                },
                {
                    "id": "curl_mass", "name": "Crown Curl Mass", "tier": "undercoat", "shell": 1, "color_hex": "#6BAED6",
                    "intent": "Dense inner textured CURL cards building opaque coily crown volume inside the triangle budget.",
                    "region": {"band": [0.22, None], "drop_behind_ear": 0.14},
                    "flow": {"type": "radial", "lift": 0.18},
                    "shape": {"length_hu": 0.21, "tip_stagger": 0.26, "curl_amp": 0.028, "curl_turns": 1.6, "clump_count": 48, "clump_strength": 0.48, "frizz": 0.008},
                    "cards": {"slot": "CURL_A", "profile": "ARCH", "width_hu": 0.084, "count": 320, "segments": 8, "arch_height": 0.18, "twist_deg": 88.0, "root_embed_hu": 0.004},
                },
                {
                    "id": "curl_coils", "name": "Outer Helical Coils", "tier": "detail", "shell": 2, "color_hex": "#8FD3F4",
                    "intent": "True helical silhouette coils breaking up the crown outline with crisp specular curl glints.",
                    "region": {"band": [0.26, None], "drop_behind_ear": 0.14},
                    "flow": {"type": "radial", "lift": 0.22},
                    "shape": {"length_hu": 0.21, "tip_stagger": 0.34, "curl_amp": 0.032, "curl_turns": 2.1, "clump_count": 60, "clump_strength": 0.42, "frizz": 0.012},
                    "cards": {"slot": "CURL_B", "profile": "ARCH", "width_hu": 0.064, "count": 340, "segments": 9, "arch_height": 0.20, "twist_deg": 110.0, "root_embed_hu": 0.008},
                },
                {
                    "id": "curl_flyaways", "name": "Coily Halo Wisps", "tier": "flyaway", "shell": 3, "color_hex": "#BCE6FA",
                    "intent": "Light sparse outer fuzz softening the coily silhouette under rim lighting.",
                    "region": {"band": [0.30, None], "drop_behind_ear": 0.14},
                    "flow": {"type": "radial", "lift": 0.26},
                    "shape": {"length_hu": 0.20, "tip_stagger": 0.40, "curl_amp": 0.034, "curl_turns": 1.8, "frizz": 0.018},
                    "cards": {"slot": "WISPY", "profile": "FLAT", "width_hu": 0.044, "count": 48, "segments": 6, "twist_deg": 90.0},
                },
            ],
        ),
    },
    "LAYERED_BOB": {
        "label": "Layered Wavy Bob",
        "tags": ("medium", "short", "wavy", "bob", "shag", "layered"),
        "summary": "Shingled roof-tile wavy bob with nape/temple undercoat, 3 nested length tiers, face-framing locks & wispy tips.",
        "recipe": _base_recipe(
            "LAYERED_BOB", "CHESTNUT", tri_budget=26000, seed=43,
            layers=[
                {
                    "id": "scalp_cap", "name": "Scalp Cap", "tier": "cap", "shell": 0, "color_hex": "#6BC3EB",
                    "intent": "Dark scalp base with subtle nape & temple fade preventing any gray scalp bleed.",
                    "region": {"band": [0.0, None], "fade_start": 0.0, "fade_end": 0.06},
                    "flow": {"type": "cap"}, "shape": {"length_hu": 0.05},
                    "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.05, "density": 1.0},
                },
                {
                    "id": "nape_undercoat", "name": "Nape & Sideburn Undercoat", "tier": "undercoat", "shell": 1, "color_hex": "#72C8F0",
                    "intent": "Short dense nape & temple under-layer hugging the lower skull and framing the ears.",
                    "region": {"band": [0.0, 0.22]},
                    "flow": {"type": "fall", "lift": 0.015, "tuck_ears": True},
                    "shape": {"length_hu": 0.28, "tip_stagger": 0.26, "tip_bevel": -0.18, "wave_amp": 0.022, "wave_freq": 1.4, "wave_coherence": 0.78, "clump_count": 20, "clump_strength": 0.50},
                    "cards": {"slot": "DENSE_A", "profile": "ARCH", "width_hu": 0.082, "count": 96, "rows": 3, "overlap": 0.56, "segments": 8, "arch_height": 0.10, "root_embed_hu": 0.010},
                },
                {
                    "id": "mid_shingles", "name": "Mid Volume Shingles", "tier": "structural", "shell": 2, "color_hex": "#F09DC2",
                    "intent": "Shingled mid-head C/S-wave cards building rounded volume and layered silhouette depth.",
                    "region": {"band": [0.16, 0.58]},
                    "flow": {"type": "part", "part_x": 0.06, "lift": 0.038, "tuck_ears": False},
                    "shape": {"length_hu": 0.44, "tip_stagger": 0.28, "tip_bevel": -0.22, "wave_amp": 0.038, "wave_freq": 1.8, "wave_coherence": 0.78, "clump_count": 26, "clump_strength": 0.58},
                    "cards": {"slot": "DENSE_B", "profile": "ARCH", "width_hu": 0.112, "count": 150, "rows": 4, "overlap": 0.58, "segments": 10, "arch_height": 0.14, "twist_deg": 20.0, "root_embed_hu": 0.010},
                },
                {
                    "id": "crown_waves", "name": "Outer Crown Waves", "tier": "detail", "shell": 3, "color_hex": "#F7D982",
                    "intent": "Overlapping wavy outer shingle ribbons with bold C-curls and seamless crown coverage.",
                    "region": {"band": [0.30, None]},
                    "flow": {"type": "part", "part_x": 0.07, "lift": 0.068, "whorl_az": 155.0, "whorl_el": 62.0},
                    "shape": {"length_hu": 0.52, "tip_stagger": 0.32, "tip_bevel": 0.12, "wave_amp": 0.048, "wave_freq": 2.1, "wave_coherence": 0.76, "clump_count": 30, "clump_strength": 0.55},
                    "cards": {"slot": "MID_A", "profile": "ARCH", "width_hu": 0.096, "count": 180, "rows": 5, "overlap": 0.56, "segments": 11, "arch_height": 0.15, "twist_deg": 26.0},
                },
                {
                    "id": "face_frame_bangs", "name": "Face-Framing Bangs", "tier": "detail", "shell": 3, "color_hex": "#F5B87A",
                    "intent": "Swept feathered forehead fringe and cheekbone locks opening naturally around the brows.",
                    "region": {"band": [0.02, 0.38], "zones": ["forehead", "temple_L", "temple_R"]},
                    "flow": {"type": "part", "part_x": 0.08, "lift": 0.048},
                    "shape": {"length_hu": 0.27, "tip_stagger": 0.34, "tip_bevel": -0.15, "wave_amp": 0.032, "wave_freq": 1.6, "wave_coherence": 0.78, "clump_count": 12, "clump_strength": 0.60},
                    "cards": {"slot": "SPARSE_A", "profile": "ARCH", "width_hu": 0.060, "count": 56, "rows": 2, "segments": 9, "arch_height": 0.12},
                },
                {
                    "id": "bob_flyaways", "name": "Wispy Silhouette Breakup", "tier": "flyaway", "shell": 4, "color_hex": "#FADCA0",
                    "intent": "Sparse high-noise wispy curls breaking the bob crown and jaw outline.",
                    "region": {"band": [0.16, None]},
                    "flow": {"type": "part", "part_x": 0.06, "lift": 0.082},
                    "shape": {"length_hu": 0.46, "tip_stagger": 0.45, "wave_amp": 0.068, "wave_freq": 2.5, "wave_coherence": 0.50, "frizz": 0.022},
                    "cards": {"slot": "WISPY", "profile": "FLAT", "width_hu": 0.056, "count": 44, "segments": 10, "twist_deg": 45.0},
                },
            ],
        ),
    },
    "LONG_WAVES": {
        "label": "Long Flowing Waves",
        "tags": ("long", "wavy", "parted", "layered"),
        "summary": "Center-parted long flowing waves draping past the shoulders with inner volume core and wispy flyaways.",
        "recipe": _base_recipe(
            "LONG_WAVES", "AUBURN", tri_budget=28000, seed=57,
            layers=[
                {
                    "id": "scalp_cap", "name": "Scalp Cap", "tier": "cap", "shell": 0, "color_hex": "#72C8F0",
                    "intent": "Dark scalp base with subtle hairline transition.",
                    "region": {"band": [0.0, None], "fade_start": 0.0, "fade_end": 0.05},
                    "flow": {"type": "cap"}, "shape": {"length_hu": 0.05},
                    "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.05, "density": 1.0},
                },
                {
                    "id": "hairline_baby", "name": "Hairline Baby Hair", "tier": "hairline", "shell": 1, "color_hex": "#F79BB4",
                    "intent": "Soft forehead & temple wisps.",
                    "region": {"band": [0.0, 0.07]},
                    "flow": {"type": "part", "part_x": 0.02, "lift": 0.012},
                    "shape": {"length_hu": 0.14, "tip_stagger": 0.35, "frizz": 0.009},
                    "cards": {"slot": "BABY_A", "profile": "FLAT", "width_hu": 0.036, "count": 72, "segments": 5},
                },
                {
                    "id": "under_drape", "name": "Inner Drape Core", "tier": "undercoat", "shell": 1, "color_hex": "#F09DC2",
                    "intent": "Opaque inner shoulder-length curtains establishing silhouette mass.",
                    "region": {"band": [0.04, 0.45]},
                    "flow": {"type": "part", "part_x": 0.02, "lift": 0.026},
                    "shape": {"length_hu": 1.32, "tip_stagger": 0.22, "wave_amp": 0.045, "wave_freq": 2.4, "wave_coherence": 0.84, "clump_count": 20, "clump_strength": 0.62},
                    "cards": {"slot": "DENSE_A", "profile": "ARCH", "width_hu": 0.105, "count": 105, "rows": 3, "overlap": 0.56, "segments": 14, "arch_height": 0.12, "root_embed_hu": 0.010},
                },
                {
                    "id": "outer_waves", "name": "Outer Cascading Waves", "tier": "structural", "shell": 2, "color_hex": "#F7D982",
                    "intent": "Primary flowing S-wave ribbons parting cleanly over the crown and shoulders.",
                    "region": {"band": [0.22, None]},
                    "flow": {"type": "part", "part_x": 0.02, "lift": 0.052},
                    "shape": {"length_hu": 1.48, "tip_stagger": 0.30, "wave_amp": 0.064, "wave_freq": 2.8, "wave_coherence": 0.78, "clump_count": 26, "clump_strength": 0.56},
                    "cards": {"slot": "MID_B", "profile": "ARCH", "width_hu": 0.084, "count": 145, "rows": 4, "overlap": 0.52, "segments": 15, "arch_height": 0.15, "twist_deg": 30.0},
                },
                {
                    "id": "long_flyaways", "name": "Long Flyaways", "tier": "flyaway", "shell": 3, "color_hex": "#FADCA0",
                    "intent": "Wispy outer silhouette breakup along part and wave crests.",
                    "region": {"band": [0.18, None]},
                    "flow": {"type": "part", "part_x": 0.02, "lift": 0.068},
                    "shape": {"length_hu": 1.36, "tip_stagger": 0.42, "wave_amp": 0.082, "wave_freq": 3.0, "wave_coherence": 0.52, "frizz": 0.024},
                    "cards": {"slot": "WISPY", "profile": "FLAT", "width_hu": 0.060, "count": 38, "segments": 13, "twist_deg": 48.0},
                },
            ],
        ),
    },
    "SHORT_CROP": {
        "label": "Textured Short Crop",
        "tags": ("short", "crop", "textured", "mens"),
        "summary": "Clean tapered sides and nape with choppy textured forward-swept crown and fringe.",
        "recipe": _base_recipe(
            "SHORT_CROP", "CHESTNUT", tri_budget=20000, seed=71,
            layers=[
                {
                    "id": "scalp_cap", "name": "Tapered Scalp Cap", "tier": "cap", "shell": 0, "color_hex": "#F2B66D",
                    "intent": "Close-cropped scalp base with gentle side/nape fade.",
                    "region": {"band": [0.0, None], "fade_start": 0.0, "fade_end": 0.14, "drop_behind_ear": 0.08},
                    "flow": {"type": "cap"}, "shape": {"length_hu": 0.04},
                    "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.04, "density": 1.0},
                },
                {
                    "id": "sides_sweep", "name": "Swept Sides & Nape", "tier": "undercoat", "shell": 1, "color_hex": "#72C8F0",
                    "intent": "Short downward-swept side and nape layers hugging the cranium.",
                    "region": {"band": [0.06, 0.36]},
                    "flow": {"type": "fall", "lift": 0.018, "tuck_ears": True},
                    "shape": {"length_hu": 0.14, "tip_stagger": 0.32, "wave_amp": 0.010, "wave_freq": 1.2, "clump_count": 20, "clump_strength": 0.48},
                    "cards": {"slot": "DENSE_A", "profile": "ARCH", "width_hu": 0.056, "count": 135, "rows": 3, "segments": 6, "arch_height": 0.10, "root_embed_hu": 0.008},
                },
                {
                    "id": "crown_crop", "name": "Textured Crown", "tier": "structural", "shell": 2, "color_hex": "#F7D982",
                    "intent": "Choppy forward-swept layered crown tufts with lively texture.",
                    "region": {"band": [0.30, None]},
                    "flow": {"type": "sweep", "comb_az": 12.0, "lift": 0.065},
                    "shape": {"length_hu": 0.24, "tip_stagger": 0.38, "wave_amp": 0.024, "wave_freq": 1.8, "wave_coherence": 0.65, "clump_count": 26, "clump_strength": 0.50, "frizz": 0.012},
                    "cards": {"slot": "MID_A", "profile": "ARCH", "width_hu": 0.058, "count": 165, "rows": 4, "segments": 8, "arch_height": 0.14, "twist_deg": 24.0},
                },
                {
                    "id": "crop_fringe", "name": "Choppy Fringe", "tier": "detail", "shell": 3, "color_hex": "#F5B87A",
                    "intent": "Separated forehead tufts softening the brow silhouette.",
                    "region": {"band": [0.06, 0.44], "zones": ["forehead", "temple_L", "temple_R"]},
                    "flow": {"type": "sweep", "comb_az": 18.0, "lift": 0.055},
                    "shape": {"length_hu": 0.20, "tip_stagger": 0.42, "wave_amp": 0.020, "wave_freq": 1.6, "clump_count": 12, "clump_strength": 0.58},
                    "cards": {"slot": "SPARSE_B", "profile": "ARCH", "width_hu": 0.048, "count": 58, "segments": 7, "arch_height": 0.12},
                },
            ],
        ),
    },
    "SIDE_PART": {
        "label": "Swept Side Part",
        "tags": ("medium", "side-part", "classic", "swept"),
        "summary": "Asymmetric deep side part with lifted swept crown, neat tapered side and soft hairline baby-hairs.",
        "recipe": _base_recipe(
            "SIDE_PART", "BLONDE", tri_budget=24000, seed=89,
            layers=[
                {
                    "id": "scalp_cap", "name": "Scalp Cap", "tier": "cap", "shell": 0, "color_hex": "#72C8F0",
                    "intent": "Soft-edged scalp base concealing the part seam.",
                    "region": {"band": [0.0, None], "fade_start": 0.0, "fade_end": 0.06},
                    "flow": {"type": "cap"}, "shape": {"length_hu": 0.05},
                    "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.05, "density": 1.0},
                },
                {
                    "id": "hairline_baby", "name": "Hairline Baby Hair", "tier": "hairline", "shell": 1, "color_hex": "#F79BB4",
                    "intent": "Natural temple & forehead softness around the deep part.",
                    "region": {"band": [0.0, 0.07]},
                    "flow": {"type": "part", "part_x": -0.22, "lift": 0.010},
                    "shape": {"length_hu": 0.11, "tip_stagger": 0.36, "frizz": 0.008},
                    "cards": {"slot": "BABY_A", "profile": "FLAT", "width_hu": 0.036, "count": 76, "segments": 5},
                },
                {
                    "id": "part_undercoat", "name": "Side-Part Undercoat", "tier": "undercoat", "shell": 1, "color_hex": "#F09DC2",
                    "intent": "Smooth base volume hugging sides and nape cleanly.",
                    "region": {"band": [0.04, 0.42]},
                    "flow": {"type": "part", "part_x": -0.22, "lift": 0.025, "tuck_ears": True},
                    "shape": {"length_hu": 0.36, "tip_stagger": 0.24, "wave_amp": 0.024, "wave_freq": 1.5, "wave_coherence": 0.80, "clump_count": 20, "clump_strength": 0.56},
                    "cards": {"slot": "DENSE_B", "profile": "ARCH", "width_hu": 0.084, "count": 110, "rows": 3, "segments": 9, "arch_height": 0.11, "root_embed_hu": 0.010},
                },
                {
                    "id": "swept_crown", "name": "Lifted Swept Crown", "tier": "structural", "shell": 2, "color_hex": "#F7D982",
                    "intent": "Voluminous asymmetric side-swept top ribbons arcing cleanly across the brow.",
                    "region": {"band": [0.24, None]},
                    "flow": {"type": "part", "part_x": -0.22, "lift": 0.072},
                    "shape": {"length_hu": 0.56, "tip_stagger": 0.30, "wave_amp": 0.042, "wave_freq": 1.9, "wave_coherence": 0.78, "clump_count": 24, "clump_strength": 0.55},
                    "cards": {"slot": "MID_A", "profile": "ARCH", "width_hu": 0.078, "count": 150, "rows": 4, "segments": 11, "arch_height": 0.14, "twist_deg": 24.0},
                },
                {
                    "id": "part_flyaways", "name": "Crown Flyaways", "tier": "flyaway", "shell": 3, "color_hex": "#FADCA0",
                    "intent": "Delicate stray hairs along the part crest and swept silhouette.",
                    "region": {"band": [0.22, None]},
                    "flow": {"type": "part", "part_x": -0.22, "lift": 0.088},
                    "shape": {"length_hu": 0.50, "tip_stagger": 0.44, "wave_amp": 0.056, "wave_freq": 2.3, "wave_coherence": 0.52, "frizz": 0.020},
                    "cards": {"slot": "WISPY", "profile": "FLAT", "width_hu": 0.054, "count": 34, "segments": 10},
                },
            ],
        ),
    },
}


def build_preset_recipe(preset_name, *, color_preset=None, seed=None, tri_budget=None,
                        atlas_resolution=None, shader_profile=None, include_accessories=True):
    """Return a validated deep copy of a named Hair Card Studio preset with optional overrides."""
    key = str(preset_name or "LAYERED_BOB").upper()
    if key not in PRESET_DEFINITIONS:
        raise ValueError(f"Unknown Hair Card Studio preset '{preset_name}'; allowed: {', '.join(STYLE_PRESETS)}")
    rec = copy.deepcopy(PRESET_DEFINITIONS[key]["recipe"])
    if color_preset:
        ck = str(color_preset).upper()
        if ck not in COLOR_PALETTES:
            raise ValueError(f"Unknown color preset '{color_preset}'")
        rec["color"] = _color_block(ck)
    if seed is not None:
        rec["seed"] = int(seed)
    if tri_budget is not None:
        rec["tri_budget"] = int(tri_budget)
    if atlas_resolution is not None:
        rec["atlas_resolution"] = int(atlas_resolution)
    if shader_profile is not None:
        rec["shader_profile"] = str(shader_profile).upper()
    if not include_accessories:
        rec["accessories"] = []
    return validate_recipe(rec)


def preset_catalog_summary():
    """Return structured metadata + recipes for ``inspect_hair_cards(include=['presets'])``."""
    out = []
    for key in STYLE_PRESETS:
        d = PRESET_DEFINITIONS[key]
        out.append({
            "preset": key,
            "label": d["label"],
            "tags": list(d["tags"]),
            "summary": d["summary"],
            "layer_ids": [l["id"] for l in d["recipe"]["layers"]],
            "default_color": d["recipe"]["color"]["preset"],
            "default_tri_budget": d["recipe"]["tri_budget"],
            "recipe": copy.deepcopy(d["recipe"]),
        })
    return out
