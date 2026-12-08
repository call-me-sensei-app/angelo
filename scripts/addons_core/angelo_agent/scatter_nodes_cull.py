# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera culling in a scatter system's Geometry Nodes (``scatter_nodes``; split from it, 500-line rule): ``culled``
is true for a point the camera does not see, with the matrix helpers it is built from."""

from . import scatter_nodes


def _vector(t, x, y, z):
    return t.out(t.node("ShaderNodeCombineXYZ", {"X": x, "Y": y, "Z": z}))


def _columns(t, matrix):
    """A matrix's three axis columns and its translation, as vectors (Separate Matrix lists column by column)."""
    parts = t.node("FunctionNodeSeparateMatrix", {"Matrix": matrix})
    return [_vector(t, *(t.out(parts, column * 4 + row) for row in range(3))) for column in range(4)]


def _vector_math(t, operation, a, b=None, output="Vector"):
    node = t.node("ShaderNodeVectorMath", operation=operation)
    t.set(node, 0, a)
    if b is not None:
        t.set(node, 1, b)
    return t.out(node, output)


def _normalized(t, matrix):
    """``matrix`` with unit axes and its translation kept: how Blender places a camera's view (its object's scale
    never changes what it sees)."""
    axes = _columns(t, matrix)
    values = {}
    for column, axis in enumerate(axes):
        unit = axis if column == 3 else _vector_math(t, "NORMALIZE", axis)
        xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": unit})
        for row, name in enumerate(("X", "Y", "Z")):
            values[column * 4 + row] = t.out(xyz, name)
        values[column * 4 + 3] = 1.0 if column == 3 else 0.0
    return t.out(t.node("FunctionNodeCombineMatrix", values))


def _stretch(t, matrix):
    """An upper bound on how far ``matrix`` stretches any length: the square root of the largest row sum of |A^T A|
    (Gershgorin), exact for axes at right angles (their largest length) and larger, never smaller, under shear."""
    axes = _columns(t, matrix)[:3]
    dot = {(i, j): t.math("ABSOLUTE", _vector_math(t, "DOT_PRODUCT", axes[i], axes[j], "Value"))
           for i in range(3) for j in range(i, 3)}
    rows = [t.math("ADD", t.math("ADD", dot[(i, i)], dot[tuple(sorted((i, (i + 1) % 3)))]),
                   dot[tuple(sorted((i, (i + 2) % 3)))]) for i in range(3)]
    return t.math("SQRT", t.math("MAXIMUM", t.math("MAXIMUM", rows[0], rows[1]), rows[2]))


def culled(t, inputs, radius, render_open=False):
    """True for a point the camera does not see, when culling is on for this evaluation (viewport or render) and a
    camera is set. A point stays while a sphere about it of its layer's reach (``radius``, in the system's own space,
    grown by how far the system's transform can stretch it: ``_stretch``) touches the camera's view: inside every
    plane of the frustum, each measured in scene units square to the plane, and within the cull distance of the
    camera. The frustum is the camera's own projection as it renders the scene now (the Camera Info node's
    Projection Matrix: lens, sensor fit, the render's shape, shift, orthographic scale and clip distances, read at
    every evaluation, so changing the camera or the render culls by the new frame); its planes are the matrix's rows
    combined (``row 4 +/- row 1``, ``row 4 +/- row 2``: the sides) and its clip start and end (depth along the
    view). The point goes through the system's full transform into the camera's view as Blender places it (unit
    axes: ``_normalized``), and each plane's distance through the same transform, so a sheared or scaled system or
    camera culls nothing in view. For a panoramic camera (Camera Info's Is Panoramic, read at every evaluation, so
    switching the camera's kind takes effect at once) or with **Cull Frame** off, only the distance culls. With
    ``render_open`` (an asset whose render can differ from the viewport, ``scatter_bounds.render_differs``, so its
    viewport size says nothing of its render) nothing is culled in renders."""
    camera_input = t.out(inputs, "Cull Camera")
    # Relative: the camera in the system's own space; with the camera's world matrix that gives the system's.
    relative = t.out(t.node("GeometryNodeObjectInfo", {"Object": camera_input}, transform_space="RELATIVE"),
                     "Transform")
    world = t.out(t.node("GeometryNodeObjectInfo", {"Object": camera_input}, transform_space="ORIGINAL"),
                  "Transform")
    system = t.out(t.node("FunctionNodeMatrixMultiply", {0: world, 1: t.out(t.node("FunctionNodeInvertMatrix",
                                                                                     {"Matrix": relative}))}))
    view = t.out(t.node("FunctionNodeInvertMatrix", {"Matrix": _normalized(t, world)}))
    normals = t.out(t.node("FunctionNodeTransposeMatrix", {"Matrix": view}))   # Carries plane normals to the world.
    to_view = t.out(t.node("FunctionNodeMatrixMultiply", {0: view, 1: system}))
    position = t.out(t.node("GeometryNodeInputPosition"))
    point = t.out(t.node("FunctionNodeTransformPoint", {"Vector": position, "Transform": to_view}))
    reach = t.math("MULTIPLY", _stretch(t, system), radius)
    camera_info = t.node("GeometryNodeCameraInfo", {"Camera": camera_input})
    projection = t.node("FunctionNodeSeparateMatrix", {"Matrix": t.out(camera_info, "Projection Matrix")})
    row = [[t.out(projection, column * 4 + r) for column in range(4)] for r in range(4)]   # row[r][column]
    seen = True
    for r, sign in ((0, 1.0), (0, -1.0), (1, 1.0), (1, -1.0)):   # The sides, from the projection's rows.
        # Inside: (row 4 + sign * row r) . (q, 1) >= 0.
        plane = [t.math("MULTIPLY_ADD", row[r][c], sign, row[3][c]) for c in range(4)]
        normal = _vector(t, plane[0], plane[1], plane[2])
        value = t.math("ADD", _vector_math(t, "DOT_PRODUCT", normal, point, "Value"), plane[3])
        scale = _vector_math(t, "LENGTH", t.out(t.node("FunctionNodeTransformDirection",
                                                      {"Direction": normal, "Transform": normals})), output="Value")
        inside = t.compare("GREATER_EQUAL", value, t.math("MULTIPLY", t.math("MULTIPLY", reach, scale), -1.0))
        seen = inside if seen is True else t.boolean("AND", seen, inside)
    # Near and far from the camera's own clip distances (subtracting the projection's rows loses them to rounding:
    # clip 0.01 to 1000 put the far plane 1.35 m short), along the view's unit axes, so in scene units.
    # The view's depth axis is a unit axis only while the camera's frame is square: a sheared one (a rotated camera
    # under a parent scaled unevenly) stretches it, so the reach goes to depth as it goes to the sides.
    depth = t.math("MULTIPLY", t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": point}), "Z"), -1.0)
    depth_scale = _vector_math(t, "LENGTH", t.out(t.node("FunctionNodeTransformDirection",
                                                        {"Direction": (0.0, 0.0, 1.0), "Transform": normals})),
                               output="Value")
    depth_reach = t.math("MULTIPLY", reach, depth_scale)
    past_start = t.compare("GREATER_EQUAL", t.math("ADD", depth, depth_reach), t.out(camera_info, "Clip Start"))
    before_end = t.compare("LESS_EQUAL", t.math("SUBTRACT", depth, depth_reach), t.out(camera_info, "Clip End"))
    seen = t.boolean("AND", seen, t.boolean("AND", past_start, before_end))
    # A panoramic camera sees all around: its projection matrix (computed as a perspective one) is no frame.
    no_frame = t.boolean("OR", t.boolean("NOT", t.out(inputs, "Cull Frame")), t.out(camera_info, "Is Panoramic"))
    seen = t.boolean("OR", seen, no_frame)
    in_world = t.out(t.node("FunctionNodeTransformPoint", {"Vector": position, "Transform": system}))
    eye = _columns(t, world)[3]
    distance = _vector_math(t, "DISTANCE", in_world, eye, "Value")
    limit = t.out(inputs, "Cull Distance")
    near = t.boolean("OR", t.compare("LESS_EQUAL", limit, 0.0),
                     t.compare("LESS_EQUAL", t.math("SUBTRACT", distance, reach), limit))
    seen = t.boolean("AND", seen, near)
    no_camera = t.out(t.node("FunctionNodeCompare", {"A": camera_input}, data_type="OBJECT", operation="EQUAL"))
    viewport = t.out(t.node("GeometryNodeIsViewport", label=scatter_nodes.VIEWPORT_LABEL))
    if render_open:
        seen = t.boolean("OR", seen, t.boolean("NOT", viewport))
    wanted = t.out(t.node("GeometryNodeSwitch", {"Switch": viewport, "False": t.out(inputs, "Cull Render"),
                                                 "True": t.out(inputs, "Cull Viewport")}, input_type="BOOLEAN"))
    active = t.boolean("AND", wanted, t.boolean("NOT", no_camera))
    return t.boolean("AND", active, t.boolean("NOT", seen))
