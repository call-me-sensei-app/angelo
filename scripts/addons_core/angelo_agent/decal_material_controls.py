# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-decal shader controls (facing fade, roughness, normal strength) and picture tone mask nodes.

Split from ``decal_material`` to stay within the 500-line limit. Default decals (``fade == 0``,
``roughness == 0.35`` within float32 tolerance, ``normal_strength == 1.0``, and no F-curves/drivers
on those properties) keep legacy material keys and sharing untouched. Non-default or animated decals
use the ``|controls`` material variant, shared across decals of the same item/host because every
control reads its value per-object or per-corner.
"""

FADE_ATTR = "Angelo Decal Fade"
ROUGHNESS_ATTR = "angelo_decal.roughness"
NORMAL_STRENGTH_ATTR = "angelo_decal.normal_strength"
DEFAULT_ROUGHNESS = 0.35
DEFAULT_NORMAL_STRENGTH = 1.0
DEFAULT_TOL = 1e-4

_ANIMATED_PATHS = frozenset({
    "angelo_decal.roughness",
    "angelo_decal.normal_strength",
})


def _iter_fcurves(action, slot=None):
    """Yield F-curves for ``slot`` (when bound) from a Blender 5.x layered/slotted action or legacy action."""
    if action is None:
        return
    fcurves = getattr(action, "fcurves", None)
    if fcurves is not None:
        yield from fcurves
        return
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            if slot is not None and hasattr(strip, "channelbag"):
                bag = strip.channelbag(slot)
                if bag is not None:
                    yield from getattr(bag, "fcurves", ())
                continue
            for bag in getattr(strip, "channelbags", ()):
                yield from getattr(bag, "fcurves", ())


def is_animated(obj):
    """Whether ``obj`` keyframes or drives any live look-control property (forces ``|controls`` shader wiring)."""
    anim = getattr(obj, "animation_data", None) if obj is not None else None
    if anim is None:
        return False
    for driver in getattr(anim, "drivers", ()):
        if getattr(driver, "data_path", "") in _ANIMATED_PATHS:
            return True
    action = getattr(anim, "action", None)
    slot = getattr(anim, "action_slot", None)
    for fcurve in _iter_fcurves(action, slot):
        if getattr(fcurve, "data_path", "") in _ANIMATED_PATHS:
            return True
    return False


def wanted(settings, item, obj=None):
    """Whether a decal needs the ``|controls`` shader variant (float32-tolerant + animation-aware)."""
    if float(getattr(settings, "fade", 0.0)) > DEFAULT_TOL:
        return True
    if item.kind == "IMAGE" and getattr(settings, "finish", "HOST") == "OWN":
        if abs(float(getattr(settings, "roughness", DEFAULT_ROUGHNESS)) - DEFAULT_ROUGHNESS) > DEFAULT_TOL:
            return True
    if item.kind == "NORMAL":
        if abs(float(getattr(settings, "normal_strength", DEFAULT_NORMAL_STRENGTH)) - DEFAULT_NORMAL_STRENGTH) > DEFAULT_TOL:
            return True
    if obj is not None and is_animated(obj):
        return True
    return False


def shown_mask(tree, item, texture):
    """Where the decal shows, before its opacity: alpha or tone-range mask (Rec. 709 display tone)."""
    from .decal_sources import WEIGHTS
    if item.mask == "NONE":
        return None
    if item.mask not in ("LUMINANCE", "DARK"):
        return texture.outputs["Alpha"]
    clamp = tree.nodes.new("ShaderNodeMix")
    clamp.data_type = 'RGBA'
    clamp.clamp_result = True
    clamp.inputs["Factor"].default_value = 0.0
    tree.links.new(texture.outputs["Color"], clamp.inputs[6])
    gamma = tree.nodes.new("ShaderNodeGamma")
    gamma.inputs["Gamma"].default_value = 1 / 2.2
    tree.links.new(clamp.outputs[2], gamma.inputs["Color"])
    weigh = tree.nodes.new("ShaderNodeVectorMath")
    weigh.operation = 'DOT_PRODUCT'
    weigh.inputs[1].default_value = WEIGHTS
    tree.links.new(gamma.outputs["Color"], weigh.inputs[0])
    levels = tree.nodes.new("ShaderNodeMapRange")
    levels.clamp = True
    low, high = item.levels
    levels.inputs["From Min"].default_value = low if item.mask == "LUMINANCE" else high
    levels.inputs["From Max"].default_value = high if item.mask == "LUMINANCE" else low
    tree.links.new(weigh.outputs["Value"], levels.inputs["Value"])
    times = tree.nodes.new("ShaderNodeMath")
    times.operation = 'MULTIPLY'
    tree.links.new(levels.outputs["Result"], times.inputs[0])
    tree.links.new(texture.outputs["Alpha"], times.inputs[1])
    for index, node in enumerate((clamp, gamma, weigh, levels, times)):
        node.location = (-1180 + 220 * index, -1120)
        node.label = "Angelo Decal"
    return times.outputs[0]


def fade_mask(tree, mask_socket):
    """Multiply ``mask_socket`` by ``(1 - Attribute(GEOMETRY 'Angelo Decal Fade'))`` (missing attr -> 0 -> visible)."""
    fade_attr = tree.nodes.new("ShaderNodeAttribute")
    fade_attr.attribute_type = 'GEOMETRY'
    fade_attr.attribute_name = FADE_ATTR
    fade_attr.location = (-740, -1120)
    fade_attr.label = "Angelo Decal"
    keep = tree.nodes.new("ShaderNodeMath")
    keep.operation = 'SUBTRACT'
    keep.use_clamp = True
    keep.inputs[0].default_value = 1.0
    keep.location = (-520, -1120)
    keep.label = "Angelo Decal"
    tree.links.new(fade_attr.outputs["Fac"], keep.inputs[1])
    mul = tree.nodes.new("ShaderNodeMath")
    mul.operation = 'MULTIPLY'
    mul.use_clamp = True
    mul.location = (-300, -900)
    mul.label = "Angelo Decal"
    tree.links.new(mask_socket, mul.inputs[0])
    tree.links.new(keep.outputs["Value"], mul.inputs[1])
    return mul.outputs["Value"]


def wire_roughness(tree, bsdf):
    """Drive an OWN-finish Principled BSDF's Roughness from ``angelo_decal.roughness`` (clamped 0..1)."""
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_type = 'OBJECT'
    attr.attribute_name = ROUGHNESS_ATTR
    attr.location = (-740, -680)
    attr.label = "Angelo Decal"
    clamp = tree.nodes.new("ShaderNodeClamp")
    clamp.inputs["Min"].default_value = 0.0
    clamp.inputs["Max"].default_value = 1.0
    clamp.location = (-520, -680)
    clamp.label = "Angelo Decal"
    tree.links.new(attr.outputs["Fac"], clamp.inputs["Value"])
    tree.links.new(clamp.outputs["Result"], bsdf.inputs["Roughness"])


def wire_normal_strength(tree, normal_map):
    """Drive a relief decal's Normal Map Strength from ``angelo_decal.normal_strength`` (clamped 0..10)."""
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_type = 'OBJECT'
    attr.attribute_name = NORMAL_STRENGTH_ATTR
    attr.location = (-740, -1320)
    attr.label = "Angelo Decal"
    clamp = tree.nodes.new("ShaderNodeClamp")
    clamp.inputs["Min"].default_value = 0.0
    clamp.inputs["Max"].default_value = 10.0
    clamp.location = (-520, -1320)
    clamp.label = "Angelo Decal"
    tree.links.new(attr.outputs["Fac"], clamp.inputs["Value"])
    tree.links.new(clamp.outputs["Result"], normal_map.inputs["Strength"])
