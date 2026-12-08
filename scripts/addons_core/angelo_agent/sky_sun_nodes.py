# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The keyed sun's nodes in Sky and Sun's World (doc/angelo/sky_atmosphere.rst, Keys): the two angle Value nodes the
sun's direction is computed from, keying the sun at a frame on every Sky Texture and both angles together, and the
scene frame-rate variables a drift driver reads. ``t`` is ``sky_nodes``' tree writer.
"""

import math

# The sun's direction is computed from these two angles (radians), the ones the Sky Textures draw the disc at, so a
# key moves the disc and all drawn from the sun's direction together (keys interpolate angles, never XYZ).
SUN_ELEVATION_NODE, SUN_ROTATION_NODE = "Angelo Sun Elevation", "Angelo Sun Rotation"


def sun_direction(t, sky, name):
    """The unit vector to the sun from the two angle Value nodes: (sin r cos e, cos r cos e, sin e), the direction the
    Sky Texture draws its disc at for elevation ``e`` and rotation ``r`` (``sky_spec.sun_direction``); a Combine XYZ
    named ``name``."""
    elevation = t.node("ShaderNodeValue", name=SUN_ELEVATION_NODE)
    t.out(elevation).default_value = math.radians(sky["apparent_elevation"])
    rotation = t.node("ShaderNodeValue", name=SUN_ROTATION_NODE)
    t.out(rotation).default_value = sky["rotation"]
    e, r = t.out(elevation), t.out(rotation)
    flat = t.math("COSINE", e)
    sun = t.node("ShaderNodeCombineXYZ", {"X": t.math("MULTIPLY", t.math("SINE", r), flat),
                                          "Y": t.math("MULTIPLY", t.math("COSINE", r), flat),
                                          "Z": t.math("SINE", e)}, name=name)
    return t.out(sun)


def key_sun(tree, elevation, rotation, frame, add=None):
    """Key the sun at ``frame`` (radians): every Sky Texture's disc and the direction's two angles, together.
    ``add(struct, property, frame, value)`` gathers the keys instead (``sky_keyed``'s bulk keys)."""
    def key(struct, prop, value):
        if add is not None:
            add(struct, prop, frame, value)
            return
        setattr(struct, prop, value)
        struct.keyframe_insert(prop, frame=frame)
    from . import sky_nodes
    for name in sky_nodes.SKY_NODES:
        node = tree.nodes.get(name)
        if node is not None:
            key(node, "sun_elevation", elevation)
            key(node, "sun_rotation", rotation)
    for name, value in ((SUN_ELEVATION_NODE, elevation), (SUN_ROTATION_NODE, rotation)):
        node = tree.nodes.get(name)
        if node is not None:
            key(node.outputs[0], "default_value", value)


def frame_rate_variables(driver, scene):
    """``fps`` and ``fps_base`` of ``scene`` as variables of ``driver`` (29.97 is 30000/1001)."""
    for name, path in (("fps", "render.fps"), ("fps_base", "render.fps_base")):
        var = driver.variables.new()
        var.name, var.type = name, "SINGLE_PROP"
        var.targets[0].id_type, var.targets[0].id = "SCENE", scene
        var.targets[0].data_path = path
