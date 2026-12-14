# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Surface detail for the garment version of the procedural leather shader."""

from .action_pbr_ops import _add_node, _map_range, _math, _noise

# Specular level, coat weight, bump strength, grain distortion, crease fraction.
# The soft hide has a diffuse finish. Printed faux grain is more uniform.
_FINISH = {
    "LEATHER_SOFT": (0.28, 0.01, 0.74, 0.095, 0.38),
    "JACKET_LEATHER": (0.33, 0.05, 0.92, 0.078, 0.32),
    "LEATHER_HEAVY": (0.30, 0.03, 0.98, 0.085, 0.27),
    "FAUX_LEATHER": (0.38, 0.12, 0.78, 0.036, 0.16),
}


def refine_leather(tree, key):
    """Use recessed grain and creases to break up the dye, gloss and surface normal."""
    specular, coat, strength, warp, folds = _FINISH[key]
    nodes, link = tree.nodes, tree.links.new
    mapping = nodes["PBR_Mapping"]
    mapping.inputs["Vector"].links[0].from_node.location = (-1860, 0)
    mapping.location = (-1650, 0)
    coords = mapping.outputs["Vector"]

    # Break the straight Voronoi cell edges with a continuous distortion in
    # pattern space. This keeps the grain attached to the cloth as it bends.
    pores = _noise(tree, "LeatherGrain", (-1440, 320), coords, 6.5, detail=3.5, roughness=0.54)
    distort = _add_node(tree, "ShaderNodeVectorMath", "GrainDistortion", (-1220, 240))
    distort.operation = "MULTIPLY_ADD"
    link(pores.outputs["Color"], distort.inputs[0])
    distort.inputs[1].default_value = (warp, warp, warp)
    link(coords, distort.inputs[2])
    grain = nodes["LeatherPebble"]
    grain.location = (-1000, 300)
    grain.feature = "DISTANCE_TO_EDGE"
    grain.inputs["Scale"].default_value = 19.0
    grain.inputs["Randomness"].default_value = 1.0
    link(distort.outputs["Vector"], grain.inputs["Vector"])
    # High values indicate recesses. Preserve the existing distance link on input 1.
    dome = nodes["PebbleDome"]
    dome.location = (-760, 300)
    dome.operation = "MULTIPLY_ADD"
    dome.inputs[0].default_value = -4.5
    dome.inputs[2].default_value = 1.0

    # Fold the noise about its midpoint to form narrow, meandering grooves.
    crease = nodes["LeatherCrease"]
    crease.location = (-1220, -180)
    crease.inputs["Scale"].default_value = 2.6
    crease.inputs["Detail"].default_value = 3.5
    crease.inputs["Roughness"].default_value = 0.52
    crease.inputs["Distortion"].default_value = 0.3
    ridge = _math(tree, "CreaseRidge", (-1000, -220), "PINGPONG")
    ridge.inputs[1].default_value = 0.5
    link(crease.outputs["Fac"], ridge.inputs[0])
    groove = _map_range(tree, "CreaseDepth", (-780, -220), 0.42, 0.5, 0.0, 1.0)
    groove.interpolation_type = "SMOOTHSTEP"
    link(ridge.outputs[0], groove.inputs["Value"])
    weight = nodes["LeatherHeightScale"]
    weight.location = (-550, -220)
    link(groove.outputs["Result"], weight.inputs[0])
    weight.inputs[1].default_value = folds
    nodes["LeatherHeight"].location = (-340, 0)
    nodes["LeatherHeight"].inputs[1].default_value = 1.0 - folds

    # Less polish in the recesses. The thin finish follows the same relief.
    nodes["LeatherColor"].location = (-110, 300)
    rough = nodes["LeatherRough"]
    rough.location = (-110, -60)
    surface = nodes["Principled BSDF"].inputs
    base = surface["Roughness"].default_value
    rough.inputs["To Min"].default_value = base - 0.055
    rough.inputs["To Max"].default_value = base + 0.175
    surface["Specular IOR Level"].default_value = specular
    surface["Coat Weight"].default_value = coat
    bump = nodes["PBR_Bump"]
    bump.invert = True
    bump.inputs["Strength"].default_value = strength
    link(rough.outputs["Result"], surface["Coat Roughness"])
    link(bump.outputs["Normal"], surface["Coat Normal"])
