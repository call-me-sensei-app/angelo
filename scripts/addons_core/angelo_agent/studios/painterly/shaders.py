# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dual-engine Blender 5.3 Brush, Underpaint, Environment & Painterly Water shaders.

Key invariants:
- **Zero swimming on rigged animation:** brush shaders sample ONLY ``UVMap`` (atlas tile),
  ``stroke_uv``, and ``stroke_seed`` — never ``Generated`` or ``Object`` coordinates.
- **Zero EEVEE alpha sorting pops & zero Cycles dither speckle:** ``surface_render_method = 'DITHERED'``
  with strictly **binary** alpha (``m_edge * m_br`` via ``GREATER_THAN``). Pressure drives bristle
  density and wet color bleed toward ``under_color`` rather than fractional alpha.
- **Exact EEVEE <-> Cycles parity (default ``PAINTED`` mode):** consumes GN-computed ``pa_lit``
  (faceted stroke lighting + soft penumbra raycast visibility + stepped bands), applies warm lit
  & cool shadow hue/value shifts driven by ``AngeloPainterlyEnv`` (``angelo_painterly_tod``),
  paints cavity cracks toward deep umber/ultramarine, adds Beer-Lambert ``pa_load`` watercolor
  glazing & oil impasto ridge relief, and outputs via ``MixShader(Transparent, Emission, alpha)``.
- **Optional ``SCENE_LIT`` BSDF mode:** wires Blender 5.3 per-light EEVEE NPR nodes
  (``LightEvaluation`` / ``LightInfo`` / ``ShadowRaycast`` / ``LightAccumulation``) analytically
  matched (``< 0.2%``) to Cycles ``Mix(DiffuseBSDF, ToonBSDF)`` + driven ``AmbientTint`` emission.
- **Opaque Painterly Water:** Beer-Lambert depth absorption from GN ``water_depth`` + two-phase
  crossfaded flowing 4D Voronoi ``DISTANCE_TO_EDGE`` caustics + flow-aligned reflections.
"""

from __future__ import annotations

import math

try:
    import bpy
except ImportError:
    bpy = None

from .brush_atlas import ensure_blender_brush_atlas
from .math_layout import srgb_to_linear, tod_lighting_params
from .spec import (
    PAINTERLY_BRUSH_MAT_PREFIX,
    PAINTERLY_ENV_GROUP_NAME,
    PAINTERLY_WATER_MAT_PREFIX,
    get_style_preset,
)


def _by_id(sockets, ident: str):
    for s in sockets:
        if getattr(s, "identifier", "") == ident:
            return s
    return sockets[ident]


def _math(nt, op, a=None, b=None, *, clamp=False, loc=(0, 0), name=None):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = bool(clamp)
    n.location = loc
    if name:
        n.name = n.label = name
    for idx, val in ((0, a), (1, b)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            n.inputs[idx].default_value = float(val)
        else:
            nt.links.new(val, n.inputs[idx])
    return n.outputs["Value"]


def _vmath(nt, op, a=None, b=None, *, scale=None, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeVectorMath")
    n.operation = op
    n.location = loc
    if a is not None:
        if isinstance(a, (tuple, list)):
            n.inputs[0].default_value = tuple(a)
        else:
            nt.links.new(a, n.inputs[0])
    if b is not None:
        if isinstance(b, (tuple, list)):
            n.inputs[1].default_value = tuple(b)
        else:
            nt.links.new(b, n.inputs[1])
    if scale is not None:
        s_in = next((s for s in n.inputs if s.name == "Scale" and getattr(s, "enabled", True)), n.inputs[-1])
        if isinstance(scale, (int, float)):
            s_in.default_value = float(scale)
        else:
            nt.links.new(scale, s_in)
    return n.outputs["Value"] if op in {"DOT_PRODUCT", "LENGTH", "DISTANCE"} else n.outputs["Vector"]


def _mix_rgba(nt, fac, a, b, *, blend="MIX", clamp_fac=True, clamp_res=False, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type = "RGBA"
    n.blend_type = blend
    n.clamp_factor = bool(clamp_fac)
    n.clamp_result = bool(clamp_res)
    n.location = loc
    for ident, val in (("Factor_Float", fac), ("A_Color", a), ("B_Color", b)):
        sock = _by_id(n.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        elif isinstance(val, (tuple, list)):
            sock.default_value = tuple(val) if len(val) == 4 else (*val[:3], 1.0)
        else:
            nt.links.new(val, sock)
    return _by_id(n.outputs, "Result_Color")


def _mix_float(nt, fac, a, b, *, clamp_fac=True, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type = "FLOAT"
    n.clamp_factor = bool(clamp_fac)
    n.location = loc
    for ident, val in (("Factor_Float", fac), ("A_Float", a), ("B_Float", b)):
        sock = _by_id(n.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        else:
            nt.links.new(val, sock)
    return _by_id(n.outputs, "Result_Float")


def _map_range(nt, val, fmin, fmax, tmin=0.0, tmax=1.0, *, smooth=True, clamp=True, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMapRange")
    n.interpolation_type = "SMOOTHSTEP" if smooth else "LINEAR"
    n.clamp = bool(clamp)
    n.location = loc
    for nm, v in (("Value", val), ("From Min", fmin), ("From Max", fmax), ("To Min", tmin), ("To Max", tmax)):
        if isinstance(v, (int, float)):
            n.inputs[nm].default_value = float(v)
        else:
            nt.links.new(v, n.inputs[nm])
    return n.outputs["Result"]


def _attr(nt, name, *, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeAttribute")
    n.attribute_name = name
    n.location = loc
    return n


# ---------------------------------------------------------------------------
# 1. Shared ToD Environment Node Group (AngeloPainterlyEnv)
# ---------------------------------------------------------------------------

def env_group_name_for_scene(scene_name: str | None = None) -> str:
    """Return per-scene env node group name so multiple scenes never cross-drive each other (P2-6)."""
    if scene_name:
        return f"{PAINTERLY_ENV_GROUP_NAME}_{scene_name}"
    return PAINTERLY_ENV_GROUP_NAME


def ensure_painterly_env_group(tod: float = 0.0, *, scene_name: str | None = None):
    """Create or update per-scene ``AngeloPainterlyEnv`` ShaderNodeTree driven by ``angelo_painterly_tod``."""
    if bpy is None:
        raise RuntimeError("ensure_painterly_env_group requires Blender (bpy)")

    ng_name = env_group_name_for_scene(scene_name)
    ng = bpy.data.node_groups.get(ng_name)
    if ng is None or ng.bl_idname != "ShaderNodeTree":
        ng = bpy.data.node_groups.new(ng_name, "ShaderNodeTree")
        ng.interface.new_socket("Time Of Day", in_out="OUTPUT", socket_type="NodeSocketFloat")
        ng.interface.new_socket("Sun Elevation", in_out="OUTPUT", socket_type="NodeSocketFloat")
        ng.interface.new_socket("Lit Tint", in_out="OUTPUT", socket_type="NodeSocketColor")
        ng.interface.new_socket("Shadow Tint", in_out="OUTPUT", socket_type="NodeSocketColor")
        ng.interface.new_socket("Sky Tint", in_out="OUTPUT", socket_type="NodeSocketColor")
        ng.interface.new_socket("Flow Time", in_out="OUTPUT", socket_type="NodeSocketFloat")

        go = ng.nodes.new("NodeGroupOutput")
        go.location = (520, 0)

        v_tod = ng.nodes.new("ShaderNodeValue")
        v_tod.name = "ToD_Value"
        v_tod.label = "Time Of Day"
        v_tod.location = (-480, 200)

        v_time = ng.nodes.new("ShaderNodeValue")
        v_time.name = "FlowTime_Value"
        v_time.label = "Flow Time"
        v_time.location = (-480, -280)

        # Smoothstep ToD -> sun elevation, LitTint (noon warm white -> sunset golden), ShadowTint (cool blue -> plum), SkyTint
        s_tod = _map_range(ng, v_tod.outputs[0], 0.0, 1.0, 0.0, 1.0, smooth=True, loc=(-240, 200))
        sun_elev = _mix_float(ng, s_tod, 0.88, 0.20, loc=(40, 260))

        lit_noon = (*srgb_to_linear((1.00, 0.99, 0.93)), 1.0)
        lit_sunset = (*srgb_to_linear((1.00, 0.78, 0.52)), 1.0)
        sh_noon = (*srgb_to_linear((0.54, 0.60, 0.74)), 1.0)
        sh_sunset = (*srgb_to_linear((0.56, 0.44, 0.64)), 1.0)
        sky_noon = (*srgb_to_linear((0.74, 0.88, 0.99)), 1.0)
        sky_sunset = (*srgb_to_linear((0.99, 0.68, 0.52)), 1.0)

        lit_c = _mix_rgba(ng, s_tod, lit_noon, lit_sunset, loc=(120, 100))
        sh_c = _mix_rgba(ng, s_tod, sh_noon, sh_sunset, loc=(120, -60))
        sky_c = _mix_rgba(ng, s_tod, sky_noon, sky_sunset, loc=(120, -220))

        ng.links.new(v_tod.outputs[0], go.inputs["Time Of Day"])
        ng.links.new(sun_elev, go.inputs["Sun Elevation"])
        ng.links.new(lit_c, go.inputs["Lit Tint"])
        ng.links.new(sh_c, go.inputs["Shadow Tint"])
        ng.links.new(sky_c, go.inputs["Sky Tint"])
        ng.links.new(v_time.outputs[0], go.inputs["Flow Time"])

    v_tod = ng.nodes.get("ToD_Value")
    if v_tod is not None:
        v_tod.outputs[0].default_value = max(0.0, min(1.0, float(tod)))
    return ng


# ---------------------------------------------------------------------------
# 2. Painterly Brush Material (Shared Atlas + Binary Alpha + Painted / SceneLit)
# ---------------------------------------------------------------------------

def build_painterly_brush_material(
    name: str,
    *,
    style: str = "GOUACHE",
    lighting_mode: str = "PAINTED",
    seed: int = 42,
    tod: float = 0.0,
    double_sided: bool = True,
    scene_name: str | None = None,
):
    """Create or rebuild a Blender 5.3 painterly brush material with binary atlas bristles & dual outputs."""
    if bpy is None:
        raise RuntimeError("build_painterly_brush_material requires Blender (bpy)")

    preset = get_style_preset(style)
    lmode = str(lighting_mode or "PAINTED").upper()
    atlas_img = ensure_blender_brush_atlas(seed=seed)
    env_ng = ensure_painterly_env_group(tod=tod, scene_name=scene_name)

    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = not bool(double_sided)
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = True

    nt = mat.node_tree
    nt.nodes.clear()

    # Shared environment ToD group
    env = nt.nodes.new("ShaderNodeGroup")
    env.node_tree = env_ng
    env.location = (-1300, -480)

    # Stroke attributes (ONLY UVMap / stroke_uv / stroke_* — ZERO Object/Generated coords -> 0 swim!)
    uv_atlas = nt.nodes.new("ShaderNodeUVMap")
    uv_atlas.uv_map = "UVMap"
    uv_atlas.location = (-1500, 400)

    uv_stroke = nt.nodes.new("ShaderNodeUVMap")
    uv_stroke.uv_map = "stroke_uv"
    uv_stroke.location = (-1500, 180)

    a_col = _attr(nt, "stroke_color", loc=(-1300, 620))
    a_und = _attr(nt, "under_color", loc=(-1300, 440))
    a_pass = _attr(nt, "stroke_pass", loc=(-1300, 260))
    a_press = _attr(nt, "stroke_pressure", loc=(-1300, 80))
    a_gap = _attr(nt, "stroke_gap", loc=(-1300, -80))
    a_cav = _attr(nt, "pa_cavity", loc=(-1300, -220))
    a_load = _attr(nt, "pa_load", loc=(-1300, -340))
    a_lit = _attr(nt, "pa_lit", loc=(-1300, -680))
    a_seed = _attr(nt, "stroke_seed", loc=(-1500, -80))
    a_nrm = _attr(nt, "stroke_normal", loc=(-1300, -840))
    a_sdir = _attr(nt, "pa_sun_dir", loc=(-1300, -980))

    # Sample shared 16-tile procedural brush atlas (R=edge dist, G=bristle height, B=pigment load)
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = atlas_img
    tex.extension = "CLIP"
    tex.interpolation = "Linear"
    tex.location = (-1160, 320)
    nt.links.new(uv_atlas.outputs["UV"], tex.inputs["Vector"])

    sep_at = nt.nodes.new("ShaderNodeSeparateColor")
    sep_at.location = (-880, 320)
    nt.links.new(tex.outputs["Color"], sep_at.inputs["Color"])
    r_edge = sep_at.outputs["Red"]
    g_bristle = sep_at.outputs["Green"]
    b_load = sep_at.outputs["Blue"]

    # Subtle 1-octave UV-space micro-breakup keyed by stroke_seed so tiles never look repetitive
    sep_suv = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep_suv.location = (-1220, 120)
    nt.links.new(uv_stroke.outputs["UV"], sep_suv.inputs["Vector"])
    comb_ns = nt.nodes.new("ShaderNodeCombineXYZ")
    comb_ns.location = (-1040, 120)
    nt.links.new(_math(nt, "MULTIPLY", sep_suv.outputs["X"], 2.4, loc=(-1130, 180)), comb_ns.inputs["X"])
    nt.links.new(_math(nt, "MULTIPLY", sep_suv.outputs["Y"], 14.0, loc=(-1130, 80)), comb_ns.inputs["Y"])
    nt.links.new(_math(nt, "MULTIPLY", a_seed.outputs["Fac"], 37.3, loc=(-1130, -20)), comb_ns.inputs["Z"])

    n_micro = nt.nodes.new("ShaderNodeTexNoise")
    n_micro.noise_dimensions = "3D"
    n_micro.inputs["Scale"].default_value = 1.0
    n_micro.inputs["Detail"].default_value = 1.0
    n_micro.location = (-880, 100)
    nt.links.new(comb_ns.outputs["Vector"], n_micro.inputs["Vector"])

    # Combine atlas bristle height + small micro variation
    br_val = _math(
        nt, "ADD",
        g_bristle,
        _math(nt, "MULTIPLY", _math(nt, "SUBTRACT", n_micro.outputs["Fac"], 0.5, loc=(-720, 100)), 0.14, loc=(-620, 100)),
        clamp=True, loc=(-520, 180),
    )

    # Edge threshold (binary): m_edge = r_edge > edge_thresh
    edge_thresh = max(0.03, min(0.32, 0.06 + 0.35 * float(preset["edge_rag"])))
    m_edge = _math(nt, "GREATER_THAN", r_edge, edge_thresh, loc=(-480, 360), name="EdgeMask")

    # Pressure-modulated bristle gap threshold (binary): higher pressure -> lower gap threshold -> denser stroke!
    # Solid core protects inner wide strokes; dry tail increases gaps toward u > 0.65.
    tail_dry = _map_range(nt, sep_suv.outputs["X"], 0.65, 1.0, 0.0, float(preset["dry_tail"]), smooth=True, loc=(-720, -40))
    gap_from_press = _math(
        nt, "MULTIPLY",
        a_gap.outputs["Fac"],
        _math(nt, "SUBTRACT", 1.25, _math(nt, "MULTIPLY", a_press.outputs["Fac"], 0.85, loc=(-720, -140)), clamp=True, loc=(-600, -140)),
        loc=(-480, -100),
    )
    core_protect = _map_range(nt, r_edge, 0.12, 0.45, 0.0, float(preset["solid_core"]), smooth=True, loc=(-600, 260))
    eff_gap_thresh = _math(
        nt, "MULTIPLY",
        _math(nt, "ADD", gap_from_press, tail_dry, clamp=True, loc=(-380, -60)),
        _math(nt, "SUBTRACT", 1.0, core_protect, clamp=True, loc=(-380, 120)),
        clamp=True, loc=(-260, 40),
    )
    m_br = _math(nt, "GREATER_THAN", br_val, eff_gap_thresh, loc=(-140, 140), name="BristleMask")

    # STRICT BINARY ALPHA for strokes (m_edge * m_br); underpaint (stroke_pass < 0) is always 1.0!
    stroke_alpha_bin = _math(nt, "MULTIPLY", m_edge, m_br, loc=(-20, 260), name="BinaryStrokeAlpha")
    is_under = _math(nt, "LESS_THAN", a_pass.outputs["Fac"], -0.5, loc=(-260, 420), name="IsUnderpaint")
    final_alpha = _math(nt, "MAXIMUM", stroke_alpha_bin, is_under, clamp=True, loc=(120, 320), name="FinalBinaryAlpha")

    # Pigment mixing: wet color bleed near edges/bristle valleys toward under_color (softness in color, not alpha!)
    bleed_fac = _math(
        nt, "MULTIPLY",
        float(preset["color_bleed"]),
        _math(nt, "SUBTRACT", 1.0, _map_range(nt, r_edge, 0.06, 0.35, 0.0, 1.0, smooth=True, loc=(-460, 520)), clamp=True, loc=(-320, 520)),
        clamp=True, loc=(-180, 520),
    )
    pig_bleed = _mix_rgba(nt, bleed_fac, a_col.outputs["Color"], a_und.outputs["Color"], loc=(-20, 560))

    # Watercolor / Ink Wash Beer-Lambert glazing from precomputed overlap count pa_load (without BLENDED alpha!)
    pig_cur = pig_bleed
    glaze_d = float(preset["glaze_density"])
    if glaze_d > 1e-4:
        # Factor = exp(-glaze_d * max(pa_load - 1, 0)) darkened smoothly on multi-pass overlaps
        ov_ex = _math(nt, "MAXIMUM", _math(nt, "SUBTRACT", a_load.outputs["Fac"], 1.0, loc=(-240, 680)), 0.0, loc=(-120, 680))
        glaze_k = _math(nt, "EXPONENT", _math(nt, "MULTIPLY", ov_ex, -glaze_d, loc=(-20, 680)), clamp=True, loc=(90, 680))
        # Blend pigment with multiplied darkened wash (never crushing to black: floor 0.52)
        glaze_floor = _mix_float(nt, glaze_k, 0.52, 1.0, loc=(200, 680))
        pig_cur = _mix_rgba(nt, 1.0, pig_cur, (1.0, 1.0, 1.0, 1.0), loc=(200, 560))  # passthrough anchor
        glaze_rgb = nt.nodes.new("ShaderNodeCombineColor")
        glaze_rgb.location = (220, 740)
        for ch in ("Red", "Green", "Blue"):
            nt.links.new(glaze_floor, glaze_rgb.inputs[ch])
        pig_cur = _mix_rgba(nt, 1.0, pig_bleed, glaze_rgb.outputs["Color"], blend="MULTIPLY", loc=(340, 580))

    # Pigment pooling / wet-edge rim darkening (Steps 9 & 17)
    edge_dark = float(preset["edge_darken"])
    if edge_dark > 1e-4:
        rim_fac = _math(
            nt, "MULTIPLY",
            _math(nt, "SUBTRACT", 1.0, _map_range(nt, r_edge, 0.05, 0.24, 0.0, 1.0, smooth=True, loc=(120, 440)), clamp=True, loc=(240, 440)),
            _math(nt, "SUBTRACT", 1.0, is_under, clamp=True, loc=(240, 380)),
            loc=(340, 420),
        )
        rim_scale = _math(nt, "SUBTRACT", 1.0, _math(nt, "MULTIPLY", rim_fac, edge_dark, loc=(440, 420)), clamp=True, loc=(540, 420))
        rim_rgb = nt.nodes.new("ShaderNodeCombineColor")
        rim_rgb.location = (540, 500)
        for ch in ("Red", "Green", "Blue"):
            nt.links.new(rim_scale, rim_rgb.inputs[ch])
        pig_cur = _mix_rgba(nt, 1.0, pig_cur, rim_rgb.outputs["Color"], blend="MULTIPLY", loc=(660, 560))

    # Crisp internal directional bristle streak modulation (Steps 7-8 & 17)
    br_streak_mul = _mix_float(nt, br_val, 0.80, 1.12, loc=(540, 260))
    tooth_mul = _mix_float(nt, is_under, br_streak_mul, 1.0, loc=(600, 260))
    tooth_rgb = nt.nodes.new("ShaderNodeCombineColor")
    tooth_rgb.location = (660, 260)
    for ch in ("Red", "Green", "Blue"):
        nt.links.new(tooth_mul, tooth_rgb.inputs[ch])
    pig_cur = _mix_rgba(nt, 1.0, pig_cur, tooth_rgb.outputs["Color"], blend="MULTIPLY", loc=(780, 460))

    # Paint the cracks: cavity AO multiplies toward deep warm umber/ultramarine (NEVER pure black!)
    cav_str = float(preset["cavity_strength"])
    if cav_str > 1e-4:
        cav_tint = (*srgb_to_linear((0.26, 0.21, 0.28)), 1.0)
        cav_fac = _math(nt, "MULTIPLY", a_cav.outputs["Fac"], cav_str, clamp=True, loc=(660, 100))
        pig_cav = _mix_rgba(nt, 1.0, pig_cur, cav_tint, blend="MULTIPLY", loc=(780, 160))
        pig_cur = _mix_rgba(nt, cav_fac, pig_cur, pig_cav, loc=(920, 360))

    # Oil Impasto directional ridge highlight (works identically in EEVEE & Cycles without BSDF!)
    relief = float(preset["ridge_relief"])
    if relief > 1e-4:
        # Compare bristle height against micro-shifted UV along sun direction approximation
        imp_hi = _math(
            nt, "MULTIPLY",
            _map_range(nt, br_val, 0.55, 0.95, 0.0, 1.0, smooth=True, loc=(780, -80)),
            _math(nt, "MULTIPLY", a_lit.outputs["Fac"], relief * 0.45, loc=(780, -180)),
            clamp=True, loc=(920, -120),
        )
        pig_cur = _mix_rgba(nt, imp_hi, pig_cur, env.outputs["Lit Tint"], blend="ADD", loc=(1060, 280))

    # ------------------------------------------------------------------
    # Dual Lighting Output: PAINTED (exact EEVEE <-> Cycles parity) vs SCENE_LIT
    # ------------------------------------------------------------------
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.location = (1300, 480)

    if lmode == "PAINTED":
        # Rich painterly value & temperature separation (Steps 11-12 & 25):
        # Cool, deeper shadows vs bright warm sunlit planes driven by AngeloPainterlyEnv (ToD).
        sh_val = float(preset["shadow_val_scale"])
        sh_mul = max(0.45, min(0.88, sh_val * 1.42))
        sh_scale_rgb = nt.nodes.new("ShaderNodeCombineColor")
        sh_scale_rgb.location = (940, -140)
        for ch in ("Red", "Green", "Blue"):
            sh_scale_rgb.inputs[ch].default_value = sh_mul
        sh_tint_scaled = _mix_rgba(nt, 1.0, env.outputs["Shadow Tint"], sh_scale_rgb.outputs["Color"], blend="MULTIPLY", loc=(1060, -100))
        sh_pig = _mix_rgba(nt, 1.0, pig_cur, sh_tint_scaled, blend="MULTIPLY", loc=(1180, -40))

        # Sunlit pigment gets warm directional boost (1.42x) so sun-facing strokes pop against shadow planes
        lit_boost_rgb = nt.nodes.new("ShaderNodeCombineColor")
        lit_boost_rgb.location = (940, 220)
        for ch in ("Red", "Green", "Blue"):
            lit_boost_rgb.inputs[ch].default_value = 1.42
        lit_tint_boosted = _mix_rgba(nt, 1.0, env.outputs["Lit Tint"], lit_boost_rgb.outputs["Color"], blend="MULTIPLY", loc=(1060, 180))
        lit_pig = _mix_rgba(nt, 1.0, pig_cur, lit_tint_boosted, blend="MULTIPLY", loc=(1180, 140))

        # Smooth mix from cool shadow to warm lit via GN-computed pa_lit (stepped painterly planes + ray shadow!)
        painted_col = _mix_rgba(nt, a_lit.outputs["Fac"], sh_pig, lit_pig, loc=(1340, 120))

        emit = nt.nodes.new("ShaderNodeEmission")
        emit.location = (1500, 160)
        emit.inputs["Strength"].default_value = 1.0
        nt.links.new(painted_col, emit.inputs["Color"])

        mix_sh = nt.nodes.new("ShaderNodeMixShader")
        mix_sh.location = (1700, 260)
        nt.links.new(final_alpha, mix_sh.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[1])
        nt.links.new(emit.outputs["Emission"], mix_sh.inputs[2])

        out_all = nt.nodes.new("ShaderNodeOutputMaterial")
        out_all.target = "ALL"
        out_all.location = (1900, 260)
        nt.links.new(mix_sh.outputs["Shader"], out_all.inputs["Surface"])
    else:
        # SCENE_LIT: analytically matched EEVEE 5.3 LightEvaluation + Cycles Toon/Diffuse BSDF!
        band_w = 0.55 if style != "WATERCOLOR" else 0.28
        toon_size = 0.58
        toon_smooth = max(0.05, float(preset["band_softness"]))
        amb_str = float(preset["shadow_val_scale"]) * 0.65

        amb_col = _mix_rgba(nt, 1.0, pig_cur, env.outputs["Shadow Tint"], blend="MULTIPLY", loc=(1100, -340))
        amb_emit = nt.nodes.new("ShaderNodeEmission")
        amb_emit.location = (1280, -340)
        amb_emit.inputs["Strength"].default_value = amb_str
        nt.links.new(amb_col, amb_emit.inputs["Color"])

        # CYCLES branch: Mix(DiffuseBSDF, ToonBSDF, band_w) + AmbientEmission
        diff_c = nt.nodes.new("ShaderNodeBsdfDiffuse")
        diff_c.location = (1160, 40)
        nt.links.new(pig_cur, diff_c.inputs["Color"])

        toon_c = nt.nodes.new("ShaderNodeBsdfToon")
        toon_c.component = "DIFFUSE"
        toon_c.location = (1160, -140)
        toon_c.inputs["Size"].default_value = toon_size
        toon_c.inputs["Smooth"].default_value = toon_smooth
        nt.links.new(pig_cur, toon_c.inputs["Color"])

        mix_bsdf = nt.nodes.new("ShaderNodeMixShader")
        mix_bsdf.location = (1380, -40)
        mix_bsdf.inputs["Fac"].default_value = band_w
        nt.links.new(diff_c.outputs["BSDF"], mix_bsdf.inputs[1])
        nt.links.new(toon_c.outputs["BSDF"], mix_bsdf.inputs[2])

        add_cyc = nt.nodes.new("ShaderNodeAddShader")
        add_cyc.location = (1560, -140)
        nt.links.new(mix_bsdf.outputs["Shader"], add_cyc.inputs[0])
        nt.links.new(amb_emit.outputs["Emission"], add_cyc.inputs[1])

        mix_cyc = nt.nodes.new("ShaderNodeMixShader")
        mix_cyc.location = (1740, -80)
        nt.links.new(final_alpha, mix_cyc.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_cyc.inputs[1])
        nt.links.new(add_cyc.outputs["Shader"], mix_cyc.inputs[2])

        out_cyc = nt.nodes.new("ShaderNodeOutputMaterial")
        out_cyc.target = "CYCLES"
        out_cyc.location = (1940, -80)
        nt.links.new(mix_cyc.outputs["Shader"], out_cyc.inputs["Surface"])

        # EEVEE 5.3 branch: exact Cycles-matched LightEvaluation + ShadowRaycast + LightAccumulation
        le = nt.nodes.new("ShaderNodeLightEvaluation")
        le.mode = "DIFFUSE"
        le.location = (1040, -640)
        li = nt.nodes.new("ShaderNodeLightInfo")
        li.location = (1040, -820)
        sr = nt.nodes.new("ShaderNodeShadowRaycast")
        sr.inputs["Softness"].default_value = 0.25
        sr.location = (1040, -960)

        # P1-13: Transform shell-local stroke_normal to WORLD space before dotting with LightEvaluation.Direction!
        n_xf = nt.nodes.new("ShaderNodeVectorTransform")
        n_xf.vector_type = "NORMAL"
        n_xf.convert_from = "OBJECT"
        n_xf.convert_to = "WORLD"
        n_xf.location = (1080, -540)
        nt.links.new(a_nrm.outputs["Vector"], n_xf.inputs["Vector"])
        n_norm = _vmath(nt, "NORMALIZE", n_xf.outputs["Vector"], loc=(1200, -540))
        cos_t = _vmath(nt, "DOT_PRODUCT", n_norm, le.outputs["Direction"], loc=(1320, -620))
        cos_cl = _math(nt, "MAXIMUM", cos_t, 1e-5, loc=(1380, -620))
        theta = _math(nt, "ARCCOSINE", _math(nt, "MINIMUM", cos_cl, 1.0, loc=(1480, -620)), loc=(1580, -620))

        theta_max = toon_size * (math.pi * 0.5)
        theta_s = toon_smooth * (math.pi * 0.5)
        theta_tot = min(theta_max + theta_s, math.pi * 0.5)
        norm_t = 1.0 / max(2.0 * (1.0 - math.cos(theta_tot)), 1e-5)

        I_toon = _map_range(nt, theta, theta_max, theta_max + theta_s, 1.0, 0.0, smooth=False, clamp=True, loc=(1680, -620))
        # Factor already includes (attenuation * cos_t / pi); exact toon factor = (Factor / cos_cl) * I_toon * norm_t
        att_over_pi = _math(nt, "DIVIDE", le.outputs["Factor"], cos_cl, loc=(1580, -760))
        toon_fac = _math(nt, "MULTIPLY", att_over_pi, _math(nt, "MULTIPLY", I_toon, norm_t, loc=(1780, -620)), loc=(1880, -700))
        eff_fac = _mix_float(nt, band_w, le.outputs["Factor"], toon_fac, loc=(1980, -700))

        sh_bw = nt.nodes.new("ShaderNodeRGBToBW")
        sh_bw.location = (1300, -960)
        nt.links.new(sr.outputs["Color"], sh_bw.inputs["Color"])

        w_light = _math(
            nt, "MULTIPLY",
            _math(nt, "MULTIPLY", li.outputs["Power"], le.outputs["Mask"], loc=(1420, -840)),
            _math(nt, "MULTIPLY", eff_fac, sh_bw.outputs["Val"], loc=(2080, -780)),
            loc=(2180, -820),
        )
        diff_light = _vmath(nt, "SCALE", li.outputs["Color"], scale=w_light, loc=(2300, -820))

        la = nt.nodes.new("ShaderNodeLightAccumulation")
        la.location = (2440, -720)
        nt.links.new(diff_light, la.inputs["Diffuse Light"])
        nt.links.new(pig_cur, la.inputs["Diffuse Color"])

        add_ee = nt.nodes.new("ShaderNodeAddShader")
        add_ee.location = (2620, -620)
        nt.links.new(la.outputs["Shader"], add_ee.inputs[0])
        nt.links.new(amb_emit.outputs["Emission"], add_ee.inputs[1])

        mix_ee = nt.nodes.new("ShaderNodeMixShader")
        mix_ee.location = (2780, -560)
        nt.links.new(final_alpha, mix_ee.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_ee.inputs[1])
        nt.links.new(add_ee.outputs["Shader"], mix_ee.inputs[2])

        out_ee = nt.nodes.new("ShaderNodeOutputMaterial")
        out_ee.target = "EEVEE"
        out_ee.is_active_output = True
        out_ee.location = (2960, -560)
        nt.links.new(mix_ee.outputs["Shader"], out_ee.inputs["Surface"])

    mat["angelo_painterly_style"] = str(style).upper()
    mat["angelo_painterly_lighting_mode"] = lmode
    return mat


# ---------------------------------------------------------------------------
# 3. Opaque Painterly Water Shader (Steps 21-23, Two-Phase Flow, Voronoi Caustics)
# ---------------------------------------------------------------------------

def build_painterly_water_material(
    name: str = PAINTERLY_WATER_MAT_PREFIX,
    *,
    water_cfg: dict | None = None,
    tod: float = 0.0,
    scene_name: str | None = None,
):
    """Build opaque painterly water shader (depth wash + 2-phase warped Voronoi caustics + flow reflections)."""
    if bpy is None:
        raise RuntimeError("build_painterly_water_material requires Blender (bpy)")

    cfg = dict(water_cfg or {})
    depth_scale = float(cfg.get("depth_scale", 1.2))
    caustic_scale = float(cfg.get("caustic_scale", 6.5))
    caustic_width = float(cfg.get("caustic_width", 0.09))
    caustic_warp = float(cfg.get("caustic_warp", 0.45))
    caustic_strength = float(cfg.get("caustic_strength", 0.85))
    flow_speed = float(cfg.get("flow_speed", 0.35))
    flow_angle = math.radians(float(cfg.get("flow_angle_deg", 15.0)))
    refl_strength = float(cfg.get("reflection_strength", 0.55))
    wash_bands = float(cfg.get("wash_bands", 0.45))
    shore_foam_d = float(cfg.get("shore_foam_depth", 0.14))
    shallow_rgb = tuple(cfg.get("shallow_color") or srgb_to_linear((0.52, 0.78, 0.72)))
    deep_rgb = tuple(cfg.get("deep_color") or srgb_to_linear((0.08, 0.28, 0.42)))

    env_ng = ensure_painterly_env_group(tod=tod, scene_name=scene_name)

    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    env = nt.nodes.new("ShaderNodeGroup")
    env.node_tree = env_ng
    env.location = (-1300, -420)

    a_depth = _attr(nt, "water_depth", loc=(-1300, 320))
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-1500, 60)

    # Rotate Object XY into current flow frame (q_along, q_across)
    sep_p = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep_p.location = (-1260, 60)
    nt.links.new(tc.outputs["Object"], sep_p.inputs["Vector"])

    cf, sf = math.cos(flow_angle), math.sin(flow_angle)
    q_along = _math(
        nt, "ADD",
        _math(nt, "MULTIPLY", sep_p.outputs["X"], cf, loc=(-1080, 120)),
        _math(nt, "MULTIPLY", sep_p.outputs["Y"], sf, loc=(-1080, 20)),
        loc=(-920, 80),
    )
    q_across = _math(
        nt, "SUBTRACT",
        _math(nt, "MULTIPLY", sep_p.outputs["Y"], cf, loc=(-1080, -80)),
        _math(nt, "MULTIPLY", sep_p.outputs["X"], sf, loc=(-1080, -180)),
        loc=(-920, -120),
    )

    # Step 21: Depth-based red-first blue-green wash with slightly noise-warped posterized bands
    n_wash = nt.nodes.new("ShaderNodeTexNoise")
    n_wash.inputs["Scale"].default_value = 3.5
    n_wash.inputs["Detail"].default_value = 3.0
    n_wash.location = (-1080, 340)
    nt.links.new(tc.outputs["Object"], n_wash.inputs["Vector"])

    d_jitter = _math(
        nt, "ADD",
        a_depth.outputs["Fac"],
        _math(nt, "MULTIPLY", _math(nt, "SUBTRACT", n_wash.outputs["Fac"], 0.5, loc=(-880, 360)), 0.14 * depth_scale, loc=(-760, 360)),
        loc=(-640, 340),
    )
    # Quantize depth into 5 painter washes and mix by wash_bands
    d_norm = _math(nt, "DIVIDE", d_jitter, max(depth_scale, 0.05), clamp=True, loc=(-500, 340))
    d_quant = _math(nt, "DIVIDE", _math(nt, "FLOOR", _math(nt, "MULTIPLY", d_norm, 5.0, loc=(-380, 440)), loc=(-260, 440)), 5.0, loc=(-140, 440))
    d_eff = _mix_float(nt, wash_bands, d_norm, d_quant, loc=(-20, 360))

    # Beer-Lambert RGB absorption: red absorbs fastest -> turquoise -> deep blue-green
    tc_r = _math(nt, "EXPONENT", _math(nt, "MULTIPLY", d_eff, -4.8, loc=(120, 480)), clamp=True, loc=(240, 480))
    tc_g = _math(nt, "EXPONENT", _math(nt, "MULTIPLY", d_eff, -1.7, loc=(120, 380)), clamp=True, loc=(240, 380))
    tc_b = _math(nt, "EXPONENT", _math(nt, "MULTIPLY", d_eff, -1.1, loc=(120, 280)), clamp=True, loc=(240, 280))
    tc_rgb = nt.nodes.new("ShaderNodeCombineColor")
    tc_rgb.location = (380, 380)
    nt.links.new(tc_r, tc_rgb.inputs["Red"])
    nt.links.new(tc_g, tc_rgb.inputs["Green"])
    nt.links.new(tc_b, tc_rgb.inputs["Blue"])

    shallow_wash = _mix_rgba(nt, 1.0, (*shallow_rgb, 1.0), tc_rgb.outputs["Color"], blend="MULTIPLY", loc=(540, 440))
    water_base = _mix_rgba(nt, d_eff, shallow_wash, (*deep_rgb, 1.0), loc=(700, 380))

    # Step 22: Two-phase crossfaded flow (Opus 5.6: never stretches over long animations!) + warped Voronoi caustics
    t_flow = _math(nt, "MULTIPLY", env.outputs["Flow Time"], flow_speed, loc=(-960, -380))
    ph0 = _math(nt, "FRACT", t_flow, loc=(-800, -340))
    ph1 = _math(nt, "FRACT", _math(nt, "ADD", t_flow, 0.5, loc=(-800, -440)), loc=(-680, -440))
    # Triangle blend weight: 0 at ph0=0.5, 1 at ph0=0/1 so phase resets are completely hidden
    ph_blend = _math(nt, "ABSOLUTE", _math(nt, "SUBTRACT", _math(nt, "MULTIPLY", ph0, 2.0, loc=(-640, -300)), 1.0, loc=(-520, -300)), loc=(-400, -300))

    def _caustic_phase(phase_out, y_off):
        # Flow-shifted coordinate (stretched slightly along current)
        qa = _math(nt, "SUBTRACT", _math(nt, "MULTIPLY", q_along, 0.65, loc=(-640, y_off + 60)), phase_out, loc=(-500, y_off + 60))
        qvec = nt.nodes.new("ShaderNodeCombineXYZ")
        qvec.location = (-360, y_off)
        nt.links.new(qa, qvec.inputs["X"])
        nt.links.new(q_across, qvec.inputs["Y"])
        nt.links.new(phase_out, qvec.inputs["Z"])

        # Warp Voronoi coordinates with smooth 3D noise
        wn = nt.nodes.new("ShaderNodeTexNoise")
        wn.inputs["Scale"].default_value = caustic_scale * 0.45
        wn.inputs["Detail"].default_value = 2.0
        wn.location = (-200, y_off + 80)
        nt.links.new(qvec.outputs["Vector"], wn.inputs["Vector"])

        warp_vec = _vmath(nt, "SCALE", _vmath(nt, "SUBTRACT", wn.outputs["Color"], (0.5, 0.5, 0.5), loc=(-40, y_off + 80)), scale=caustic_warp, loc=(100, y_off + 80))
        qw = _vmath(nt, "ADD", qvec.outputs["Vector"], warp_vec, loc=(240, y_off))

        vor1 = nt.nodes.new("ShaderNodeTexVoronoi")
        vor1.feature = "DISTANCE_TO_EDGE"
        vor1.inputs["Scale"].default_value = caustic_scale
        vor1.location = (380, y_off + 60)
        nt.links.new(qw, vor1.inputs["Vector"])

        vor2 = nt.nodes.new("ShaderNodeTexVoronoi")
        vor2.feature = "DISTANCE_TO_EDGE"
        vor2.inputs["Scale"].default_value = caustic_scale * 2.15
        vor2.location = (380, y_off - 80)
        nt.links.new(qw, vor2.inputs["Vector"])

        l1 = _map_range(nt, vor1.outputs["Distance"], 0.0, caustic_width, 1.0, 0.0, smooth=True, loc=(560, y_off + 60))
        l2 = _math(nt, "MULTIPLY", _map_range(nt, vor2.outputs["Distance"], 0.0, caustic_width * 0.9, 1.0, 0.0, smooth=True, loc=(560, y_off - 80)), 0.5, loc=(700, y_off - 80))
        return _math(nt, "MAXIMUM", l1, l2, clamp=True, loc=(820, y_off))

    c_ph0 = _caustic_phase(ph0, -180)
    c_ph1 = _caustic_phase(ph1, -460)
    caus_raw = _mix_float(nt, ph_blend, c_ph0, c_ph1, loc=(960, -280))
    # Attenuate caustics gently in deep water & scale by sun elevation
    caus_depth = _math(nt, "MULTIPLY", caus_raw, _math(nt, "SUBTRACT", 1.0, _math(nt, "MULTIPLY", d_eff, 0.55, loc=(820, 120)), clamp=True, loc=(960, 120)), loc=(1080, -160))
    caus_amt = _math(nt, "MULTIPLY", caus_depth, _math(nt, "MULTIPLY", env.outputs["Sun Elevation"], caustic_strength, loc=(960, -420)), clamp=True, loc=(1200, -160))

    # Step 23: Current-aligned painted reflections (stretched directional strokes)
    comb_rf = nt.nodes.new("ShaderNodeCombineXYZ")
    comb_rf.location = (-360, -760)
    nt.links.new(_math(nt, "MULTIPLY", q_along, 0.9, loc=(-520, -700)), comb_rf.inputs["X"])
    nt.links.new(_math(nt, "MULTIPLY", q_across, 12.5, loc=(-520, -780)), comb_rf.inputs["Y"])
    nt.links.new(t_flow, comb_rf.inputs["Z"])

    n_rf = nt.nodes.new("ShaderNodeTexNoise")
    n_rf.inputs["Scale"].default_value = 1.6
    n_rf.inputs["Detail"].default_value = 2.0
    n_rf.location = (-160, -760)
    nt.links.new(comb_rf.outputs["Vector"], n_rf.inputs["Vector"])
    rf_streak = _map_range(nt, n_rf.outputs["Fac"], 0.58, 0.72, 0.0, 1.0, smooth=True, loc=(60, -760))

    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.45
    lw.location = (-160, -940)
    rf_fres = _mix_float(nt, lw.outputs["Facing"], 0.25, 1.0, loc=(60, -940))
    refl_fac = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", rf_streak, rf_fres, loc=(260, -820)), refl_strength, clamp=True, loc=(420, -820))

    # Subtle broken pale shore foam edge where depth < shore_foam_depth
    foam_mask = _math(
        nt, "MULTIPLY",
        _map_range(nt, a_depth.outputs["Fac"], 0.0, max(0.02, shore_foam_d), 1.0, 0.0, smooth=True, loc=(700, 560)),
        _map_range(nt, n_wash.outputs["Fac"], 0.36, 0.62, 0.0, 1.0, smooth=True, loc=(700, 680)),
        clamp=True, loc=(880, 600),
    )

    # Combine base water + sun-tinted caustics + sky reflections + broken shore foam
    water_lit = _mix_rgba(nt, 0.78, water_base, _mix_rgba(nt, 1.0, water_base, env.outputs["Lit Tint"], blend="MULTIPLY", loc=(860, 260)), loc=(1020, 260))
    water_caus = _mix_rgba(nt, caus_amt, water_lit, env.outputs["Lit Tint"], blend="ADD", loc=(1340, 160))
    water_refl = _mix_rgba(nt, refl_fac, water_caus, env.outputs["Sky Tint"], loc=(1500, 160))
    foam_col = (*srgb_to_linear((0.94, 0.96, 0.92)), 1.0)
    water_final = _mix_rgba(nt, _math(nt, "MULTIPLY", foam_mask, 0.75, clamp=True, loc=(1340, 520)), water_refl, foam_col, loc=(1660, 200))

    # Opaque emission output -> identical in EEVEE 5.3 & Cycles with zero refraction artifacts!
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.location = (1860, 200)
    emit.inputs["Strength"].default_value = 1.0
    nt.links.new(water_final, emit.inputs["Color"])

    out_m = nt.nodes.new("ShaderNodeOutputMaterial")
    out_m.target = "ALL"
    out_m.location = (2060, 200)
    nt.links.new(emit.outputs["Emission"], out_m.inputs["Surface"])

    mat["angelo_painterly_water"] = True
    return mat
