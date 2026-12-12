# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Add an editable strand-oriented sheen to an owned material. No scripted expressions."""

from hair_construction.schema import _fields, _range, _text


def validate(settings):
    _fields(settings, {"key", "strength", "color_linear", "width"})
    _text(settings["key"])
    _range(settings["strength"], 0., 10., "strength")
    _range(settings["width"], .001, 1., "width")
    color = settings["color_linear"]
    if not isinstance(color, list) or len(color) != 3:
        raise ValueError("Expected a linear RGB triple")
    for component in color:
        _range(component, 0., 1., "color_linear")


def add_sheen(material, scene, settings):
    """Connect a stylized highlight to a material with the sweep's UVMap."""
    validate(settings)
    key = scene.objects.get(settings["key"])
    if key is None:
        raise ValueError(f"Missing sheen key object {settings['key']!r}")
    tree = material.node_tree
    output = tree.get_output_node('ALL') if tree else None
    if not output or not output.inputs['Surface'].is_linked:
        raise ValueError("Sheen requires a material with a connected surface output")
    base = output.inputs['Surface'].links[0].from_socket
    link = tree.links.new
    x, y = output.location
    frame = tree.nodes.new("NodeFrame")
    frame.label = "Strand sheen • " + key.name

    def node(kind, dx, dy):
        item = tree.nodes.new("ShaderNode" + kind)
        item.parent = frame
        item.location = x + dx, y + dy
        return item

    def math(kind, op, first, second, dx, dy):
        item = node(kind, dx, dy)
        item.operation = op
        for port, value in zip(item.inputs, (first, second)):
            if isinstance(value, (int, float)):
                port.default_value = value
            elif value is not None:
                link(value, port)
        return item.outputs[1 if op == 'DOT_PRODUCT' else 0]

    # Transform variables read the key in world space, including parent motion.
    position = node("CombineXYZ", -1880, -690)
    for axis in 'XYZ':
        driver = position.inputs[axis].driver_add("default_value").driver
        driver.type = 'AVERAGE'
        var = driver.variables.new()
        var.type = 'TRANSFORMS'
        target = var.targets[0]
        target.id = key
        target.transform_type = "LOC_" + axis
        target.transform_space = 'WORLD_SPACE'
    geom = node("NewGeometry", -1880, -960)
    tangent = node("Tangent", -1680, -1360)
    tangent.direction_type = 'UV_MAP'
    tangent.uv_map = "UVMap"
    light = math("VectorMath", 'SUBTRACT', position.outputs[0], geom.outputs['Position'], -1670, -690)
    light = math("VectorMath", 'NORMALIZE', light, None, -1480, -690)
    half = math("VectorMath", 'ADD', light, geom.outputs['Incoming'], -1280, -690)
    half = math("VectorMath", 'NORMALIZE', half, None, -1070, -690)
    # U wraps across each lock. Its perpendicular in the tangent plane runs along the fibers.
    fiber = math("VectorMath", 'CROSS_PRODUCT', geom.outputs['Normal'], tangent.outputs[0], -1240, -1280)
    alignment = math("VectorMath", 'DOT_PRODUCT', fiber, half, -875, -690)
    squared = math("Math", 'MULTIPLY', alignment, alignment, -680, -690)
    scale = math("Math", 'DIVIDE', squared, settings["width"]**2, -490, -690)
    band = math("Math", 'SUBTRACT', 1., scale, -300, -690)
    band.node.use_clamp = True
    facing = math("VectorMath", 'DOT_PRODUCT', geom.outputs["Normal"], half, -865, -1070)
    lit = math("Math", 'MAXIMUM', facing, 0., -650, -1070)
    lit = math("Math", 'POWER', lit, 3., -450, -1070)
    weight = math("Math", 'MULTIPLY', lit, band, -95, -690)
    gain = math("Math", 'MULTIPLY', weight, settings["strength"], 110, -690)
    gloss = node("Emission", 310, -690)
    gloss.inputs[0].default_value = (*settings["color_linear"], 1.)
    link(gain, gloss.inputs['Strength'])
    combined = tree.nodes.new("ShaderNodeAddShader")
    combined.location = x + 530, y
    output.location.x = x + 760
    link(base, combined.inputs[0])
    link(gloss.outputs[0], combined.inputs[1])
    link(combined.outputs[0], output.inputs['Surface'])
