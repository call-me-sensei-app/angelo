# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Terminal Blender 5.3 ``Scene.compositor_effects`` Paper & Dry-Brush Silhouette pass.

Implements Steps 17, 24 & 26 of the painterly pipeline with zero external image textures:
- Resolution-independent UV via ``CompositorNodeImageCoordinates.Uniform`` (matches across 50%, 100%, 4K).
- 2-octave procedural watercolor paper tooth grain (``ShaderNodeTexNoise``).
- Thickness-aware **inward** dry-brush silhouette fray (no slow ``CompositorNodeInpaint``; scales
  erosion by blurred alpha thickness so thin grass blades/twigs stay intact while diorama edges fray
  against the paper canvas!).
- Luminance-aware pigment granulation in paper valleys + bright highlight paper-show + watercolor rim.
- Automatic noon->sunset paper tint driven by ``angelo_painterly_tod`` (C Simple Expression driver).
- Installed via ``studios/_shared/compositor_stack.py`` so ``compositor_effects.active`` is preserved
  and ``lookdev_turntable`` / user effects are never modified or clobbered.
"""

from __future__ import annotations

import math

try:
    import bpy
except ImportError:
    bpy = None

from .._shared.compositor_stack import (
    ensure_owned_effect,
    find_owned_effect,
    is_effect_terminal,
    remove_owned_effect,
)
from .math_layout import srgb_to_linear
from .spec import (
    PAINTERLY_PAPER_EFFECT_NAME,
    PAINTERLY_STUDIO_TAG,
    get_style_preset,
)

_PAPER_GROUP_PREFIX = "Angelo_Painterly_Paper_NG"


def _by_id(sockets, ident: str):
    for s in sockets:
        if getattr(s, "identifier", "") == ident:
            return s
    return sockets[ident]


def _math(nt, op, a=None, b=None, *, clamp=False, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = bool(clamp)
    n.location = loc
    for idx, val in ((0, a), (1, b)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            n.inputs[idx].default_value = float(val)
        else:
            nt.links.new(val, n.inputs[idx])
    return n.outputs["Value"]


def _mix_rgba(nt, fac, a, b, *, blend="MIX", clamp_fac=True, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type = "RGBA"
    n.blend_type = blend
    n.clamp_factor = bool(clamp_fac)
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


def _add_in(iface, name, sock_type, default=None, *, min_val=None, max_val=None):
    s = iface.new_socket(name=name, in_out="INPUT", socket_type=sock_type)
    if default is not None and hasattr(s, "default_value"):
        s.default_value = default
    if min_val is not None and hasattr(s, "min_value"):
        s.min_value = min_val
    if max_val is not None and hasattr(s, "max_value"):
        s.max_value = max_val
    return s


def _set_blur_size(blur_node, px: float):
    """Safely configure ``CompositorNodeBlur`` size across Blender 5.3 vector/scalar socket variants."""
    s_in = blur_node.inputs.get("Size")
    if s_in is not None:
        if getattr(s_in, "type", "") == "VECTOR":
            s_in.default_value = (float(px), float(px))
        else:
            s_in.default_value = float(px)
    t_in = blur_node.inputs.get("Type")
    if t_in is not None and hasattr(t_in, "default_value"):
        try:
            t_in.default_value = "Gaussian"
        except Exception:
            pass


def build_paper_compositor_group(
    scene_name: str,
    *,
    style: str = "GOUACHE",
    paper_cfg: dict | None = None,
    tod: float = 0.0,
    render_height: float = 512.0,
):
    """Build a self-contained Blender 5.3 ``CompositorNodeTree`` for paper grain & dry-brush silhouette."""
    if bpy is None:
        raise RuntimeError("build_paper_compositor_group requires Blender (bpy)")

    preset = get_style_preset(style)
    cfg = dict(paper_cfg or {})
    tooth = float(preset["paper_tooth"] if cfg.get("tooth") is None else cfg["tooth"])
    tooth_scale = float(18.0 if cfg.get("tooth_scale") is None else cfg["tooth_scale"])
    granulation = float(preset["paper_granulation"] if cfg.get("granulation") is None else cfg["granulation"])
    fray = float(preset["paper_fray"] if cfg.get("fray") is None else cfg["fray"])
    fray_angle_deg = float(28.0 if cfg.get("fray_angle_deg") is None else cfg["fray_angle_deg"])
    edge_darken = float(preset["paper_edge_darken"] if cfg.get("edge_darken") is None else cfg["edge_darken"])
    paper_show = float(preset["paper_show"] if cfg.get("paper_show") is None else cfg["paper_show"])
    sky_tint_on = bool(cfg.get("sky_tint", True))
    p_noon_lin = (*srgb_to_linear(cfg.get("paper_noon_srgb") or preset["paper_noon_srgb"]), 1.0)
    p_sunset_lin = (*srgb_to_linear(cfg.get("paper_sunset_srgb") or preset["paper_sunset_srgb"]), 1.0)

    ng_name = f"{_PAPER_GROUP_PREFIX}_{scene_name}"
    ng = bpy.data.node_groups.new(ng_name, "CompositorNodeTree")
    iface = ng.interface
    # Socket 0 = Image (strict chain input), Socket 1 = Time Of Day (drivable!)
    _add_in(iface, "Image", "NodeSocketColor")
    _add_in(iface, "Time Of Day", "NodeSocketFloat", float(tod), min_val=0.0, max_val=1.0)
    _add_in(iface, "Paper Noon", "NodeSocketColor", p_noon_lin)
    _add_in(iface, "Paper Sunset", "NodeSocketColor", p_sunset_lin if sky_tint_on else p_noon_lin)
    _add_in(iface, "Tooth", "NodeSocketFloat", tooth, min_val=0.0, max_val=1.0)
    _add_in(iface, "Tooth Scale", "NodeSocketFloat", tooth_scale, min_val=2.0, max_val=60.0)
    _add_in(iface, "Granulation", "NodeSocketFloat", granulation, min_val=0.0, max_val=1.0)
    _add_in(iface, "Fray", "NodeSocketFloat", fray, min_val=0.0, max_val=1.0)
    _add_in(iface, "Edge Darken", "NodeSocketFloat", edge_darken, min_val=0.0, max_val=1.0)
    _add_in(iface, "Paper Show", "NodeSocketFloat", paper_show, min_val=0.0, max_val=1.0)
    iface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    gi = ng.nodes.new("NodeGroupInput")
    gi.location = (-1600, 0)
    go = ng.nodes.new("NodeGroupOutput")
    go.location = (1700, 0)

    # 1. Separate Image RGBA + unpremultiply to straight RGB (P1-14: zero dark fringe on frayed rims)
    sep_in = ng.nodes.new("CompositorNodeSeparateColor")
    sep_in.location = (-1320, 240)
    ng.links.new(gi.outputs["Image"], sep_in.inputs["Image"])
    a0 = sep_in.outputs["Alpha"]
    a_safe = _math(ng, "MAXIMUM", a0, 1e-4, loc=(-1160, 420))
    straight_comb = ng.nodes.new("CompositorNodeCombineColor")
    straight_comb.location = (-960, 460)
    for ch_idx, ch_nm in enumerate(("Red", "Green", "Blue")):
        ch_div = _math(ng, "DIVIDE", sep_in.outputs[ch_nm], a_safe, loc=(-1060, 560 - ch_idx * 80))
        ng.links.new(ch_div, straight_comb.inputs[ch_nm])
    straight_comb.inputs["Alpha"].default_value = 1.0
    img_straight = straight_comb.outputs["Image"]

    ic = ng.nodes.new("CompositorNodeImageCoordinates")
    ic.location = (-1320, -240)
    ng.links.new(gi.outputs["Image"], ic.inputs["Image"])
    uv_u = ic.outputs["Uniform"]  # Resolution-independent centered aspect-preserving coords!

    # 2. Procedural 2-octave watercolor paper tooth (Step 17)
    n_coarse = ng.nodes.new("ShaderNodeTexNoise")
    n_coarse.inputs["Detail"].default_value = 4.0
    n_coarse.inputs["Roughness"].default_value = 0.62
    n_coarse.location = (-960, -180)
    ng.links.new(uv_u, n_coarse.inputs["Vector"])
    ng.links.new(gi.outputs["Tooth Scale"], n_coarse.inputs["Scale"])

    n_fine = ng.nodes.new("ShaderNodeTexNoise")
    n_fine.inputs["Detail"].default_value = 2.0
    n_fine.inputs["Roughness"].default_value = 0.55
    n_fine.location = (-960, -400)
    ng.links.new(uv_u, n_fine.inputs["Vector"])
    ng.links.new(_math(nt=ng, op="MULTIPLY", a=gi.outputs["Tooth Scale"], b=3.7, loc=(-1120, -420)), n_fine.inputs["Scale"])

    hp = _math(
        ng, "ADD",
        _math(ng, "MULTIPLY", n_coarse.outputs["Fac"], 0.60, loc=(-720, -180)),
        _math(ng, "MULTIPLY", n_fine.outputs["Fac"], 0.40, loc=(-720, -340)),
        clamp=True, loc=(-560, -240),
    )

    # 3. Directional dry-brush stretched noise for outer silhouette fray (Step 24)
    sep_uv = ng.nodes.new("ShaderNodeSeparateXYZ")
    sep_uv.location = (-1100, -640)
    ng.links.new(uv_u, sep_uv.inputs["Vector"])

    ang = math.radians(fray_angle_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    ru = _math(ng, "ADD", _math(ng, "MULTIPLY", sep_uv.outputs["X"], ca, loc=(-920, -580)), _math(ng, "MULTIPLY", sep_uv.outputs["Y"], sa, loc=(-920, -660)), loc=(-760, -620))
    rv = _math(ng, "SUBTRACT", _math(ng, "MULTIPLY", sep_uv.outputs["Y"], ca, loc=(-920, -760)), _math(ng, "MULTIPLY", sep_uv.outputs["X"], sa, loc=(-920, -840)), loc=(-760, -780))

    comb_br = ng.nodes.new("ShaderNodeCombineXYZ")
    comb_br.location = (-560, -680)
    ng.links.new(_math(ng, "MULTIPLY", ru, 3.8, loc=(-660, -620)), comb_br.inputs["X"])
    ng.links.new(_math(ng, "MULTIPLY", rv, 36.0, loc=(-660, -740)), comb_br.inputs["Y"])

    n_fray = ng.nodes.new("ShaderNodeTexNoise")
    n_fray.inputs["Scale"].default_value = 1.0
    n_fray.inputs["Detail"].default_value = 3.0
    n_fray.inputs["Roughness"].default_value = 0.6
    n_fray.location = (-380, -680)
    ng.links.new(comb_br.outputs["Vector"], n_fray.inputs["Vector"])

    # 4. Thickness-aware INWARD dry-brush fray (no Inpaint needed; preserves thin twigs/grass!)
    # Scale blur radius cleanly with render height so 50% preview and 4K final match (P2-1).
    fray_px = max(2.0, min(64.0, 18.0 * (max(64.0, float(render_height)) / 512.0)))
    blur_a = ng.nodes.new("CompositorNodeBlur")
    blur_a.location = (-960, 260)
    _set_blur_size(blur_a, fray_px)
    ng.links.new(a0, blur_a.inputs["Image"])

    blur_bw = ng.nodes.new("CompositorNodeRGBToBW")
    blur_bw.location = (-760, 260)
    ng.links.new(blur_a.outputs["Image"], blur_bw.inputs["Image"])
    a_blur = blur_bw.outputs["Val"]

    # Boundary band e = 4 * a_blur * (1 - a_blur) gated by a0 so we ONLY erode inward (color always valid!)
    edge_band = _math(
        ng, "MULTIPLY",
        _math(ng, "MULTIPLY", a_blur, _math(ng, "SUBTRACT", 1.0, a_blur, clamp=True, loc=(-560, 200)), loc=(-420, 240)),
        4.0, clamp=True, loc=(-280, 240),
    )
    # Thickness guard: tiny isolated twigs have small a_blur (< 0.35), so reduce erosion there
    thick_guard = _map_range(ng, a_blur, 0.20, 0.58, 0.18, 1.0, smooth=True, loc=(-420, 80))
    fray_noise_centered = _math(ng, "SUBTRACT", n_fray.outputs["Fac"], 0.5, loc=(-200, -640))
    tooth_centered = _math(ng, "SUBTRACT", hp, 0.5, loc=(-360, -240))

    # Inward dry-brush erosion threshold: bites ragged dry bristles cleanly along outer silhouette!
    fray_delta = _math(
        ng, "MULTIPLY",
        _math(ng, "MULTIPLY", edge_band, thick_guard, loc=(-120, 140)),
        _math(
            ng, "ADD",
            _math(ng, "MULTIPLY", _math(ng, "ADD", fray_noise_centered, 0.45, loc=(-40, -520)), _math(ng, "MULTIPLY", gi.outputs["Fray"], 2.35, loc=(40, -480)), loc=(160, -480)),
            _math(ng, "MULTIPLY", tooth_centered, _math(ng, "MULTIPLY", gi.outputs["Tooth"], 0.85, loc=(-160, -260)), loc=(120, -260)),
            loc=(280, -320),
        ),
        loc=(420, 80),
    )
    a_frayed = _map_range(
        ng,
        _math(ng, "SUBTRACT", a0, _math(ng, "MAXIMUM", fray_delta, 0.0, loc=(540, 80)), clamp=True, loc=(660, 160)),
        0.38, 0.58, 0.0, 1.0, smooth=True, clamp=True, loc=(800, 160),
    )

    # 5. Sky-matched paper canvas color (Step 26: Noon cream -> Sunset warm peach) + tactile paper tooth
    tod_smooth = _map_range(ng, gi.outputs["Time Of Day"], 0.0, 1.0, 0.0, 1.0, smooth=True, loc=(-760, -980))
    paper_base = _mix_rgba(ng, tod_smooth, gi.outputs["Paper Noon"], gi.outputs["Paper Sunset"], loc=(-460, -980))
    paper_shade = _math(
        ng, "SUBTRACT",
        1.0,
        _math(
            ng, "MULTIPLY",
            _math(ng, "MULTIPLY", gi.outputs["Tooth"], 0.14, loc=(-460, -1120)),
            _math(ng, "SUBTRACT", 1.0, hp, clamp=True, loc=(-460, -1220)),
            loc=(-280, -1140),
        ),
        clamp=True, loc=(-120, -1140),
    )
    paper_comb = ng.nodes.new("CompositorNodeCombineColor")
    paper_comb.location = (60, -1140)
    for ch in ("Red", "Green", "Blue"):
        ng.links.new(paper_shade, paper_comb.inputs[ch])
    paper_comb.inputs["Alpha"].default_value = 1.0
    paper_col = _mix_rgba(ng, 1.0, paper_base, paper_comb.outputs["Image"], blend="MULTIPLY", loc=(280, -1040))

    # 6. Pigment granulation in paper valleys + bright highlight paper-show + watercolor rim darken
    lum_n = ng.nodes.new("CompositorNodeRGBToBW")
    lum_n.location = (-760, 480)
    ng.links.new(img_straight, lum_n.inputs["Image"])
    lum = lum_n.outputs["Val"]

    # Granulation settles darker pigment into paper valleys (1 - hp) on mid/dark tones
    gran_amt = _math(
        ng, "MULTIPLY",
        _math(ng, "MULTIPLY", gi.outputs["Granulation"], _math(ng, "SUBTRACT", 1.0, hp, clamp=True, loc=(-320, 460)), loc=(-140, 460)),
        _map_range(ng, _math(ng, "SUBTRACT", 1.0, lum, clamp=True, loc=(-520, 480)), 0.05, 0.65, 0.0, 1.0, smooth=True, loc=(-320, 560)),
        clamp=True, loc=(60, 480),
    )
    gran_mul = _math(ng, "SUBTRACT", 1.0, _math(ng, "MULTIPLY", gran_amt, 0.45, loc=(200, 480)), clamp=True, loc=(340, 480))
    gran_comb = ng.nodes.new("CompositorNodeCombineColor")
    gran_comb.location = (480, 480)
    for ch in ("Red", "Green", "Blue"):
        ng.links.new(gran_mul, gran_comb.inputs[ch])
    gran_comb.inputs["Alpha"].default_value = 1.0
    c_gran = _mix_rgba(ng, 1.0, img_straight, gran_comb.outputs["Image"], blend="MULTIPLY", loc=(660, 460))

    # Highlight paper-show: brightest painted tones reveal paper canvas naturally
    show_fac = _math(
        ng, "MULTIPLY",
        _map_range(ng, lum, 0.88, 1.0, 0.0, 1.0, smooth=True, loc=(480, 660)),
        gi.outputs["Paper Show"],
        clamp=True, loc=(660, 660),
    )
    c_show = _mix_rgba(ng, show_fac, c_gran, paper_col, loc=(880, 520))

    # Subtle watercolor dried-edge rim darkening along frayed alpha rim
    rim_edge = _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", a_frayed, a_blur, loc=(960, 260)), 0.0, clamp=True, loc=(1100, 260))
    rim_mul = _math(ng, "SUBTRACT", 1.0, _math(ng, "MULTIPLY", rim_edge, gi.outputs["Edge Darken"], loc=(1220, 260)), clamp=True, loc=(1340, 260))
    rim_comb = ng.nodes.new("CompositorNodeCombineColor")
    rim_comb.location = (1220, 420)
    for ch in ("Red", "Green", "Blue"):
        ng.links.new(rim_mul, rim_comb.inputs[ch])
    rim_comb.inputs["Alpha"].default_value = 1.0
    c_rim = _mix_rgba(ng, 1.0, c_show, rim_comb.outputs["Image"], blend="MULTIPLY", loc=(1380, 480))

    # 7. Composite frayed painting over paper canvas, output opaque Alpha=1
    out_rgb = _mix_rgba(ng, a_frayed, paper_col, c_rim, loc=(1520, 200))
    set_a = ng.nodes.new("CompositorNodeSetAlpha")
    set_a.location = (1600, 80)
    ng.links.new(out_rgb, set_a.inputs["Image"])
    set_a.inputs["Alpha"].default_value = 1.0
    ng.links.new(set_a.outputs["Image"], go.inputs["Image"])

    return ng


def apply_paper_effect(
    scene,
    state: dict,
    *,
    style: str = "GOUACHE",
    paper_cfg: dict | None = None,
    tod: float = 0.0,
    input_hash: str = "",
) -> dict:
    """Install or update the terminal ``Angelo Painterly Paper`` compositor effect safely."""
    import bpy

    cfg = dict(paper_cfg or {})
    enabled = bool(cfg.get("enabled", True))
    warnings = []

    if not enabled:
        remove_paper_effect(scene, state)
        return {"enabled": False, "warnings": warnings}

    # Save scene view/film/compositing settings once so REMOVE restores them only if unchanged
    if "saved_use_compositing" not in state and hasattr(scene.render, "use_compositing"):
        state["saved_use_compositing"] = bool(scene.render.use_compositing)
    if "saved_film_transparent" not in state:
        state["saved_film_transparent"] = bool(scene.render.film_transparent)
    if "saved_view_transform" not in state:
        state["saved_view_transform"] = str(scene.view_settings.view_transform)
    if "saved_look" not in state:
        state["saved_look"] = str(scene.view_settings.look)

    # Check coexistence with Lookdev FilmLook (never silently fight AgX)
    if scene.get("angelo_lookdev_state_v1") and str(scene.view_settings.view_transform) != "Standard":
        warnings.append("PS_TONEMAP_CONFLICT: Lookdev filmic state active; Standard view transform applied for cream paper accuracy")

    scene.render.film_transparent = True
    # Cream paper stays crisp & warm under Standard view transform (AgX turns cream grey)
    try:
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
    except Exception:
        pass
    state["applied_view_transform"] = str(scene.view_settings.view_transform)
    state["applied_look"] = str(scene.view_settings.look)

    old_eff = find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
    old_ng = getattr(old_eff, "node_group", None) if old_eff is not None else None

    res_y = float(getattr(scene.render, "resolution_y", 512) or 512)
    res_pct = float(getattr(scene.render, "resolution_percentage", 100) or 100) / 100.0
    ng = build_paper_compositor_group(
        scene.name,
        style=style,
        paper_cfg=cfg,
        tod=tod,
        render_height=max(64.0, res_y * max(0.1, res_pct)),
    )
    eff, created, prev_active = ensure_owned_effect(
        scene,
        PAINTERLY_STUDIO_TAG,
        PAINTERLY_PAPER_EFFECT_NAME,
        ng,
        role="paper",
        input_hash=input_hash,
        enable_render=True,
        enable_preview=True,
        terminal=True,
        sync_inputs=True,
    )
    if old_ng is not None and old_ng != ng and old_ng.users == 0:
        try:
            bpy.data.node_groups.remove(old_ng)
        except Exception:
            pass

    if eff is not None and not is_effect_terminal(scene, eff):
        warnings.append("PS_EFFECT_NOT_TERMINAL: another compositor effect runs after Angelo Painterly Paper")

    return {
        "enabled": True,
        "effect_name": getattr(eff, "name", PAINTERLY_PAPER_EFFECT_NAME),
        "node_group": ng.name,
        "created": bool(created),
        "preserved_active": prev_active,
        "terminal": is_effect_terminal(scene, eff) if eff is not None else True,
        "warnings": warnings,
    }


def remove_paper_effect(scene, state: dict) -> bool:
    """Remove ``Angelo Painterly Paper`` and restore saved film/view_transform/compositing if still unchanged."""
    removed = remove_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
    if "saved_use_compositing" in state and hasattr(scene.render, "use_compositing"):
        saved_uc = bool(state.pop("saved_use_compositing"))
        if not list(getattr(scene, "compositor_effects", ()) or ()):
            scene.render.use_compositing = saved_uc
    if "saved_film_transparent" in state:
        scene.render.film_transparent = bool(state.pop("saved_film_transparent"))
    if "saved_view_transform" in state:
        applied_vt = state.pop("applied_view_transform", None)
        saved_vt = state.pop("saved_view_transform")
        if applied_vt is None or str(scene.view_settings.view_transform) == str(applied_vt):
            try:
                scene.view_settings.view_transform = saved_vt
            except Exception:
                pass
    if "saved_look" in state:
        applied_lk = state.pop("applied_look", None)
        saved_lk = state.pop("saved_look")
        if applied_lk is None or str(scene.view_settings.look) == str(applied_lk):
            try:
                scene.view_settings.look = saved_lk
            except Exception:
                pass
    return removed
