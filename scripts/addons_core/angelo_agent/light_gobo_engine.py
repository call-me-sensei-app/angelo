# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Gobo & real IESNA:LM-63-2002 photometric light projector builder for Blender 5.3."""

import json
import math

try:
    import bpy
except ImportError:
    bpy = None

from .light_mixer_spec import GOBO_PATTERNS, GOBO_PROP

_VERTICAL_STEP_DEG = 2.5


def _ies_candela_curve(profile_kind, angle_deg, ies_falloff=2.2):
    """Analytic photometric candela curve (0..180 deg) for Angelo IES profiles."""
    falloff = max(0.5, min(8.0, float(ies_falloff)))
    if profile_kind == "WALL_WASH_IES":
        if angle_deg >= 82.0:
            return 0.0
        width = max(8.0, 26.0 / math.sqrt(falloff))
        batwing = 0.30 + 0.70 * math.exp(-0.5 * ((angle_deg - 38.0) / width) ** 2)
        cos_term = max(0.0, math.cos(math.radians(angle_deg))) ** max(0.3, 0.35 * falloff)
        return batwing * cos_term
    if profile_kind == "SPOT_FRESNEL":
        if angle_deg >= 75.0:
            return 0.0
        sigma = max(4.0, 24.0 / falloff)
        return math.exp(-0.5 * (angle_deg / sigma) ** 2) * max(0.0, math.cos(math.radians(angle_deg)))
    if angle_deg >= 85.0:
        return 0.0
    return max(0.0, math.cos(math.radians(angle_deg))) ** falloff


def ies_peak_candela(profile_kind="WALL_WASH_IES", ies_falloff=2.2, peak_candela=1000.0):
    """Return the peak candela value produced by ``build_ies_lm63_text`` for normalization."""
    verticals = [i * _VERTICAL_STEP_DEG for i in range(int(180.0 / _VERTICAL_STEP_DEG) + 1)]
    peak = max((float(peak_candela) * _ies_candela_curve(profile_kind, v, ies_falloff) for v in verticals), default=1.0)
    return max(1e-6, float(peak))


def ies_normalized_strength(profile_kind="WALL_WASH_IES", ies_falloff=2.2, peak_candela=1000.0):
    """Return the ShaderNodeTexIES Strength factor normalizing peak emission to 1.0 (no 1000x blowout)."""
    return 1.0 / ies_peak_candela(profile_kind, ies_falloff=ies_falloff, peak_candela=peak_candela)


def build_ies_lm63_text(profile_kind="WALL_WASH_IES", ies_falloff=2.2, peak_candela=1000.0):
    """Generate a valid IESNA:LM-63-2002 Type C photometric text block."""
    verticals = [i * _VERTICAL_STEP_DEG for i in range(int(180.0 / _VERTICAL_STEP_DEG) + 1)]
    candelas = [float(peak_candela) * _ies_candela_curve(profile_kind, v, ies_falloff) for v in verticals]
    lines = [
        "IESNA:LM-63-2002",
        "[TEST] Angelo photometric profile",
        "[MANUFAC] Angelo",
        f"[LUMCAT] {profile_kind}",
        f"[LUMINAIRE] Analytic {profile_kind.lower()} distribution (falloff={float(ies_falloff):.2f})",
        "TILT=NONE",
        f"1 -1 1 {len(verticals)} 1 1 2 0 0 0",
        "1 1 100",
        " ".join(f"{v:g}" for v in verticals),
        "0",
        " ".join(f"{c:.3f}" for c in candelas),
    ]
    return "\n".join(lines) + "\n"


def _ensure_ies_text_block(light_obj, pattern, ies_falloff, track_id=None, light_label=None):
    """Create or update an internal Blender Text datablock holding IESNA:LM-63-2002 photometry."""
    label = str(light_label).strip() if light_label else light_obj.name
    txt_name = f"Angelo_IES_{label}_{pattern}"
    if callable(track_id):
        txt = bpy.data.texts.new(txt_name)
        track_id(txt)
    else:
        txt = bpy.data.texts.get(txt_name)
        if txt is None:
            txt = bpy.data.texts.new(txt_name)
    txt.from_string(build_ies_lm63_text(pattern, ies_falloff=ies_falloff))
    return txt


def _math_node(tree, op, loc, a=None, b=None, *, clamp=False):
    nd = tree.nodes.new("ShaderNodeMath")
    nd.operation, nd.location = op, loc
    if clamp:
        nd.use_clamp = True
    for idx, val in ((0, a), (1, b)):
        if val is not None:
            if isinstance(val, (int, float)):
                nd.inputs[idx].default_value = float(val)
            else:
                tree.links.new(val, nd.inputs[idx])
    return nd


def _map_range(tree, loc, inp, fmin, fmax, tmin=None, tmax=None):
    mr = tree.nodes.new("ShaderNodeMapRange")
    mr.location = loc
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = fmin, fmax
    if tmin is not None:
        mr.inputs["To Min"].default_value = tmin
    if tmax is not None:
        mr.inputs["To Max"].default_value = tmax
    tree.links.new(inp, mr.inputs["Value"])
    return mr


def _ies_node(tree, light_obj, pattern, ies_falloff, ies_mapping, track_id, light_label):
    ies_txt = _ensure_ies_text_block(light_obj, pattern, ies_falloff, track_id=track_id, light_label=light_label)
    ies = tree.nodes.new("ShaderNodeTexIES")
    ies.location, ies.mode, ies.ies = (-160, 100), "INTERNAL", ies_txt
    ies.inputs["Strength"].default_value = ies_normalized_strength(pattern, ies_falloff=ies_falloff)
    tree.links.new(ies_mapping.outputs["Vector"], ies.inputs["Vector"])
    return ies, ies_txt.name


def _build_arch_window(tree, mapping, softness):
    """Build a real connected arched-window mask from SeparateXYZ X/Y coordinates."""
    sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-220, 0)
    tree.links.new(mapping.outputs["Vector"], sep.inputs["Vector"])
    w, h_rect, h_bot = 0.42, 0.12, -0.45
    feather = max(0.01, 0.12 * float(softness))
    # |X| <= w, Y >= h_bot, rect body Y <= h_rect, semicircular arch top hypot(X, Y - h_rect) <= w
    abs_x = _math_node(tree, "ABSOLUTE", (-40, 220), sep.outputs["X"])
    mr_w = _map_range(tree, (120, 220), abs_x.outputs["Value"], max(0.0, w - feather), w + feather, 1.0, 0.0)
    mr_bot = _map_range(tree, (-40, 40), sep.outputs["Y"], h_bot - feather, h_bot + feather, 0.0, 1.0)
    mr_rect = _map_range(tree, (-40, -140), sep.outputs["Y"], h_rect - feather, h_rect + feather, 1.0, 0.0)
    dy = _math_node(tree, "SUBTRACT", (-40, -320), sep.outputs["Y"], h_rect)
    x_sq = _math_node(tree, "MULTIPLY", (100, -240), sep.outputs["X"], sep.outputs["X"])
    dy_sq = _math_node(tree, "MULTIPLY", (100, -360), dy.outputs["Value"], dy.outputs["Value"])
    r_sq = _math_node(tree, "ADD", (240, -300), x_sq.outputs["Value"], dy_sq.outputs["Value"])
    dist = _math_node(tree, "SQRT", (380, -300), r_sq.outputs["Value"])
    mr_arch = _map_range(tree, (520, -300), dist.outputs["Value"], max(0.0, w - feather), w + feather, 1.0, 0.0)
    # Combine: (Y <= h_rect OR dist <= w) AND |X| <= w AND Y >= h_bot
    rect_out = mr_rect.outputs["Value" if "Value" in mr_rect.outputs else "Result"]
    arch_or_rect = _math_node(tree, "MAXIMUM", (680, -140), rect_out, mr_arch.outputs["Result"])
    wb = _math_node(tree, "MULTIPLY", (680, 120), mr_w.outputs["Result"], mr_bot.outputs["Result"])
    return _math_node(tree, "MULTIPLY", (840, 0), wb.outputs["Value"], arch_or_rect.outputs["Value"]).outputs["Value"]


_GOBO_TAG = "angelo_gobo_node"
_GOBO_ORIG_PROP = "angelo_gobo_orig_links"
_GOBO_OWNED_USE_NODES = "angelo_gobo_owned_use_nodes"


def _clear_managed_gobo_nodes(ldata, tree):
    """Remove ONLY Angelo-managed Gobo nodes and restore any pre-existing user shader links."""
    removed = 0
    for nd in list(tree.nodes):
        if nd.get(_GOBO_TAG):
            tree.nodes.remove(nd)
            removed += 1
    raw_orig = ldata.get(_GOBO_ORIG_PROP)
    if raw_orig:
        try:
            saved = json.loads(str(raw_orig))
        except (ValueError, TypeError):
            saved = {}
        orig_links = saved.get("links") if isinstance(saved, dict) else ()
        existing = {
            (lk.from_node.name, lk.from_socket.name, lk.to_node.name, lk.to_socket.name)
            for lk in tree.links
        }
        for entry in orig_links or ():
            if not isinstance(entry, (list, tuple)) or len(entry) != 4:
                continue
            fn, fs, tn, ts = entry
            if (fn, fs, tn, ts) in existing:
                continue
            src = tree.nodes.get(fn)
            dst = tree.nodes.get(tn)
            if src is not None and dst is not None and fs in src.outputs and ts in dst.inputs:
                tree.links.new(src.outputs[fs], dst.inputs[ts])
        if isinstance(saved, dict):
            orig_color = saved.get("emit_color")
            orig_strength = saved.get("emit_strength")
            emit_name = saved.get("emit_node")
            emit_nd = tree.nodes.get(emit_name) if emit_name else None
            if emit_nd is not None:
                if orig_color is not None and "Color" in emit_nd.inputs and not emit_nd.inputs["Color"].is_linked:
                    emit_nd.inputs["Color"].default_value = tuple(orig_color)
                if orig_strength is not None and "Strength" in emit_nd.inputs and not emit_nd.inputs["Strength"].is_linked:
                    emit_nd.inputs["Strength"].default_value = float(orig_strength)
        del ldata[_GOBO_ORIG_PROP]
    return removed


def apply_gobo_ies_projector(
    light_obj, pattern="WINDOW_BLINDS", scale=2.0, contrast=0.75, rotation_deg=0.0,
    softness=0.2, ies_falloff=2.2, enable=True, track_id=None, light_label=None,
):
    """Install or clear a non-destructive shader-node Gobo / IESNA LM-63 projector preserving user light shaders."""
    if light_obj is None or light_obj.type != "LIGHT" or light_obj.data is None:
        raise ValueError("Gobo/IES projector requires a LIGHT object")
    if pattern not in GOBO_PATTERNS:
        raise ValueError(f"Unsupported Gobo/IES pattern: {pattern!r}")

    ldata = light_obj.data
    # Guard shared light datablocks: copy before mutating so sibling light objects are unaffected.
    if getattr(ldata, "users", 1) > 1 and hasattr(ldata, "copy"):
        light_obj.data = ldata.copy()
        ldata = light_obj.data

    clearing = (not enable) or (pattern == "NONE")
    if clearing:
        tree = getattr(ldata, "node_tree", None)
        if tree is not None:
            _clear_managed_gobo_nodes(ldata, tree)
            if ldata.get(_GOBO_OWNED_USE_NODES) and len(tree.nodes) <= 2:
                try:
                    ldata.use_nodes = False
                except Exception:
                    pass
                del ldata[_GOBO_OWNED_USE_NODES]
        ldata[GOBO_PROP] = "NONE"
        return {
            "light": light_obj.name, "pattern": "NONE", "enabled": False,
            "node_count": len(tree.nodes) if tree is not None else 0,
        }

    had_use_nodes = bool(getattr(ldata, "use_nodes", True))
    if hasattr(ldata, "use_nodes") and not ldata.use_nodes:
        ldata.use_nodes = True
        ldata[_GOBO_OWNED_USE_NODES] = True
    tree = ldata.node_tree
    if tree is None:
        raise RuntimeError("Light datablock has no shader node tree")

    # Remove only prior Angelo Gobo nodes and restore any previously spliced user links before re-applying.
    _clear_managed_gobo_nodes(ldata, tree)

    prior_nodes = set(tree.nodes)
    out = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputLight"), None)
    if out is None:
        out = tree.nodes.new("ShaderNodeOutputLight")
        out[_GOBO_TAG] = True
        out.location = (1120, 0)

    # Locate existing Emission node connected to OutputLight (preserving user light shader graph if present).
    emit = None
    orig_links = []
    if out.inputs["Surface"].is_linked:
        src_nd = out.inputs["Surface"].links[0].from_node
        if src_nd.bl_idname == "ShaderNodeEmission":
            emit = src_nd
    if emit is None:
        emit = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeEmission"), None)
    if emit is None:
        emit = tree.nodes.new("ShaderNodeEmission")
        emit[_GOBO_TAG] = True
        emit.location = (940, 0)
        emit.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        emit.inputs["Strength"].default_value = 1.0
        if not out.inputs["Surface"].is_linked:
            tree.links.new(emit.outputs["Emission"], out.inputs["Surface"])

    # Snapshot original links into emit.Color / emit.Strength so Clear restores the user's shader verbatim.
    for sock_name in ("Color", "Strength"):
        sock = emit.inputs.get(sock_name)
        if sock is not None:
            for lk in list(sock.links):
                orig_links.append([lk.from_node.name, lk.from_socket.name, emit.name, sock_name])
    saved_meta = {
        "links": orig_links,
        "emit_node": emit.name,
        "emit_color": list(emit.inputs["Color"].default_value) if "Color" in emit.inputs else None,
        "emit_strength": float(emit.inputs["Strength"].default_value) if "Strength" in emit.inputs else None,
        "had_use_nodes": had_use_nodes,
    }
    ldata[_GOBO_ORIG_PROP] = json.dumps(saved_meta)

    is_area = getattr(ldata, "type", "") == "AREA"
    if is_area:
        geom = tree.nodes.new("ShaderNodeNewGeometry")
        geom.location = (-860, 0)
        vtrans = tree.nodes.new("ShaderNodeVectorTransform")
        vtrans.location = (-660, 0)
        vtrans.vector_type = "VECTOR"
        vtrans.convert_from = "WORLD"
        vtrans.convert_to = "OBJECT"
        tree.links.new(geom.outputs["Incoming"], vtrans.inputs["Vector"])
        dir_sock = vtrans.outputs["Vector"]
    else:
        tex_coord = tree.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-660, 0)
        dir_sock = tex_coord.outputs["Normal"]

    rot_rad = math.radians(float(rotation_deg))
    mapping = None
    if pattern != "WALL_WASH_IES":
        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.location = (-440, 0)
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, rot_rad)
        mapping.inputs["Scale"].default_value = (float(scale), float(scale), float(scale))
        tree.links.new(dir_sock, mapping.inputs["Vector"])

    ies_mapping = None
    if pattern in ("SPOT_FRESNEL", "WALL_WASH_IES"):
        ies_mapping = tree.nodes.new("ShaderNodeMapping")
        ies_mapping.location = (-440, 220 if mapping is not None else 0)
        ies_mapping.inputs["Rotation"].default_value = (0.0, 0.0, rot_rad)
        ies_mapping.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
        tree.links.new(dir_sock, ies_mapping.inputs["Vector"])

    lo = max(0.0, min(0.49, 0.5 * (1.0 - float(softness)) * float(contrast)))
    hi = max(lo + 0.02, min(1.0, 1.0 - 0.5 * (1.0 - float(softness)) * float(contrast)))

    mask_out = None
    ies_text_name = None

    if pattern == "WINDOW_BLINDS":
        wave = tree.nodes.new("ShaderNodeTexWave")
        wave.location, wave.wave_type, wave.bands_direction = (-160, 0), "BANDS", "X"
        wave.inputs["Scale"].default_value, wave.inputs["Distortion"].default_value = 3.5, 0.0
        tree.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])
        mask_out = _map_range(tree, (120, 0), wave.outputs["Fac"], lo, hi).outputs["Result"]

    elif pattern == "LEAF_CANOPY":
        vor = tree.nodes.new("ShaderNodeTexVoronoi")
        vor.location, vor.inputs["Scale"].default_value = (-160, 100), 5.5
        noi = tree.nodes.new("ShaderNodeTexNoise")
        noi.location, noi.inputs["Scale"].default_value, noi.inputs["Detail"].default_value = (-160, -120), 4.0, 6.0
        tree.links.new(mapping.outputs["Vector"], vor.inputs["Vector"])
        tree.links.new(mapping.outputs["Vector"], noi.inputs["Vector"])
        mul = _math_node(tree, "MULTIPLY", (40, 0), vor.outputs["Distance"], noi.outputs["Fac"])
        mask_out = _map_range(tree, (220, 0), mul.outputs["Value"], lo * 0.7, max(lo * 0.7 + 0.05, hi * 0.85)).outputs["Result"]

    elif pattern == "WINDOW_GRID":
        brick = tree.nodes.new("ShaderNodeTexBrick")
        brick.location, brick.offset = (-140, 0), 0.0
        brick.inputs["Scale"].default_value = 2.5
        brick.inputs["Mortar Size"].default_value = 0.08 + 0.06 * (1.0 - float(contrast))
        brick.inputs["Mortar Smooth"].default_value = float(softness)
        brick.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
        brick.inputs["Color2"].default_value = (1.0, 1.0, 1.0, 1.0)
        brick.inputs["Mortar"].default_value = (0.0, 0.0, 0.0, 1.0)
        tree.links.new(mapping.outputs["Vector"], brick.inputs["Vector"])
        mask_out = brick.outputs["Color"]

    elif pattern == "ARCH_WINDOW":
        mask_out = _build_arch_window(tree, mapping, softness)

    elif pattern == "STRIP_SOFTBOX":
        mapping.inputs["Scale"].default_value = (float(scale) * 2.4, float(scale) * 0.6, float(scale))
        grad = tree.nodes.new("ShaderNodeTexGradient")
        grad.gradient_type, grad.location = "QUADRATIC_SPHERE", (-140, 0)
        tree.links.new(mapping.outputs["Vector"], grad.inputs["Vector"])
        mask_out = _map_range(tree, (120, 0), grad.outputs["Fac"], lo * 0.5, max(lo * 0.5 + 0.05, hi)).outputs["Result"]

    elif pattern == "SPOT_FRESNEL":
        ies, ies_text_name = _ies_node(tree, light_obj, pattern, ies_falloff, ies_mapping, track_id, light_label)
        wave = tree.nodes.new("ShaderNodeTexWave")
        wave.wave_type, wave.rings_direction, wave.location = "RINGS", "Z", (-160, -120)
        wave.inputs["Scale"].default_value = 3.0
        tree.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])
        mask_out = _math_node(tree, "MULTIPLY", (140, 0), ies.outputs[0], wave.outputs["Fac"]).outputs["Value"]

    elif pattern == "CAUSTIC_RIPPLE":
        vor = tree.nodes.new("ShaderNodeTexVoronoi")
        vor.feature, vor.location, vor.inputs["Scale"].default_value = "DISTANCE_TO_EDGE", (-140, 0), 6.0
        tree.links.new(mapping.outputs["Vector"], vor.inputs["Vector"])
        mask_out = _map_range(
            tree, (120, 0), vor.outputs["Distance"], 0.0, max(0.08, 0.35 + 0.3 * float(softness)),
            1.0, max(0.0, 1.0 - float(contrast)),
        ).outputs["Result"]

    elif pattern == "WALL_WASH_IES":
        ies, ies_text_name = _ies_node(tree, light_obj, pattern, ies_falloff, ies_mapping, track_id, light_label)
        sep = tree.nodes.new("ShaderNodeSeparateXYZ")
        sep.location = (-160, -120)
        tree.links.new(ies_mapping.outputs["Vector"], sep.inputs["Vector"])
        abs_z = _math_node(tree, "ABSOLUTE", (20, -120), sep.outputs["Z"])
        pwr = _math_node(tree, "POWER", (180, -120), abs_z.outputs["Value"], float(ies_falloff), clamp=True)
        mask_out = _math_node(tree, "MULTIPLY", (360, 0), ies.outputs[0], pwr.outputs["Value"]).outputs["Value"]

    if mask_out is not None:
        if mask_out.type == "RGBA":
            if emit.inputs["Color"].is_linked:
                prev_sock = emit.inputs["Color"].links[0].from_socket
                mix = tree.nodes.new("ShaderNodeMix")
                mix.data_type, mix.blend_type, mix.location = "RGBA", "MULTIPLY", (760, 120)
                mix.inputs[0].default_value = 1.0
                tree.links.new(prev_sock, mix.inputs[6])
                tree.links.new(mask_out, mix.inputs[7])
                tree.links.new(mix.outputs[2], emit.inputs["Color"])
            else:
                tree.links.new(mask_out, emit.inputs["Color"])
        else:
            if emit.inputs["Strength"].is_linked:
                mul_s = _math_node(tree, "MULTIPLY", (760, -80), emit.inputs["Strength"].links[0].from_socket, mask_out)
                tree.links.new(mul_s.outputs["Value"], emit.inputs["Strength"])
            else:
                base_str = float(emit.inputs["Strength"].default_value)
                if abs(base_str - 1.0) > 1e-4:
                    mul_s = _math_node(tree, "MULTIPLY", (760, -80), base_str, mask_out)
                    tree.links.new(mul_s.outputs["Value"], emit.inputs["Strength"])
                else:
                    tree.links.new(mask_out, emit.inputs["Strength"])

    # Tag every node created during this call so Clear removes strictly Angelo's Gobo nodes.
    for nd in tree.nodes:
        if nd not in prior_nodes:
            nd[_GOBO_TAG] = True

    ldata[GOBO_PROP] = pattern
    res = {
        "light": light_obj.name, "pattern": pattern, "enabled": True, "scale": float(scale),
        "contrast": float(contrast), "ies_falloff": float(ies_falloff), "node_count": len(tree.nodes),
    }
    if ies_text_name:
        res["ies_text"] = ies_text_name
    return res
