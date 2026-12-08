# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers for the Edit Bevels card's GUI suites (test_blender_bevel_edit_card_gui,
test_blender_bevel_edit_card_states_gui): the 3D view, simulated clicks at the card's drawn rectangles, crates
beveled by Blender's own bevel, and how much of a mesh the card covers on screen (card-kit rule CK-1).
"""

import bmesh
import bpy

import qa_hit

COVER_LIMIT = 0.15   # card_keep_clear.COVER_LIMIT: a card may cover at most this share of what it acts on.


def main_window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in main_window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def override(**extra):
    area, region = view3d()
    return bpy.context.temp_override(window=main_window(), area=area, region=region, **extra)


def capture(folder, shots, name, *, redraw=True):
    path = folder / name
    with bpy.context.temp_override(window=main_window()):
        if redraw:
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    shots.append(str(path))
    return path


def card():
    from angelo_agent import card_host
    shown = card_host.active_card()
    return shown if shown is not None and shown.kind == "bevel_edit" else None


def plan():
    from angelo_agent import card_host
    return card_host._active.plan if card_host._active else None


def click(action, value=None):
    """Click the card's control for ``action`` (and ``value``) where it is drawn (mirrored in Arabic)."""
    drawn = plan()
    assert drawn is not None, "no card drawn"
    _area, region = view3d()
    rect = next((r for r, a, v in drawn.hits if a == action and (value is None or v == value)), None)
    assert rect is not None, "no %s %r on the card" % (action, value)
    x, y = qa_hit.point(qa_hit.CARD, region, rect)
    for kind, event_value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        main_window().event_simulate(type=kind, value=event_value, x=int(x), y=int(y))


def key(kind):
    _area, region = view3d()
    x, y = (int(v) for v in qa_hit.xy(qa_hit.RAW, region, region.width // 2, region.height // 2))
    for value in ('PRESS', 'RELEASE'):
        main_window().event_simulate(type=kind, value=value, x=x, y=y)


def crate_bm(width=0.12, segments=3, profile=0.5, offset=(0, 0, 0)):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    if width:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=width, offset_type="OFFSET", segments=segments,
                        profile=profile, affect="EDGES", clamp_overlap=True)
    bmesh.ops.translate(bm, vec=offset, verts=bm.verts)
    return bm


def make(name, bm, location=(0, 0, 0)):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def positions(mesh):
    return sorted(tuple(round(c, 4) for c in v.co) for v in mesh.vertices)


def bind_vertices(obj, parent_indices=None, hook_indices=None):
    """Bind every original vertex (or ``hook_indices``) to a Hook, with an optional three-point vertex parent."""
    hook = obj.modifiers.new("Vertex Hook", 'HOOK')
    hook.vertex_indices_set(list(range(len(obj.data.vertices))) if hook_indices is None else list(hook_indices))
    hook.center = (0.25, 0.5, 0.75)
    if parent_indices is None:
        return None
    child = bpy.data.objects.new(obj.name + " vertex child", None)
    bpy.context.scene.collection.objects.link(child)
    child.parent = obj
    child.parent_type = 'VERTEX_3'
    child.parent_vertices = parent_indices
    return child


def geometry_and_bindings(obj):
    """Ordered geometry and vertex-dependent state, including the current Edit Mode mesh."""
    if obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.index_update()
        verts = tuple(tuple(v.co) for v in bm.verts)
        edges = tuple(tuple(v.index for v in edge.verts) for edge in bm.edges)
        faces = tuple(tuple(v.index for v in face.verts) for face in bm.faces)
    else:
        verts = tuple(tuple(v.co) for v in obj.data.vertices)
        edges = tuple(tuple(edge.vertices) for edge in obj.data.edges)
        faces = tuple(tuple(face.vertices) for face in obj.data.polygons)
    hooks = tuple((mod.name, tuple(mod.vertex_indices), tuple(mod.center))
                  for mod in obj.modifiers if mod.type == 'HOOK')
    children = sorted((child.name, child.parent_type, tuple(child.parent_vertices)) for child in obj.children)
    return verts, edges, faces, hooks, children


def preview_geometry():
    preview = card().source.preview
    if preview is None:
        return (), (), ()
    return (tuple(tuple(v.co) for v in preview.vertices), tuple(tuple(e.vertices) for e in preview.edges),
            tuple(tuple(face.vertices) for face in preview.polygons))


def spatial_geometry(geometry):
    """Compare independent native runs by the coordinates of each edge and face."""
    vertices, edges, faces = geometry
    points = [tuple(round(value, 6) for value in co) for co in vertices]

    def face_cycle(face):
        cycle = tuple(points[i] for i in face)
        offset = min(range(len(cycle)), key=cycle.__getitem__)
        return cycle[offset:] + cycle[:offset]

    return (sorted(points), sorted(tuple(sorted(points[i] for i in edge)) for edge in edges),
            sorted(face_cycle(face) for face in faces))


def author_values(obj):
    from mathutils import Vector

    mesh = obj.data
    for name in ("Proof base paint", "Proof second paint"):
        mesh.materials.append(bpy.data.materials.get(name) or bpy.data.materials.new(name))
    uv = mesh.uv_layers.new(name="Proof UV")
    weights = obj.vertex_groups.new(name="Proof weights")
    for face in mesh.polygons:
        face.material_index = face.index % 2
    for loop in mesh.loops:
        uv.uv[loop.index].vector = ((loop.index % 21) / 21, (loop.index % 13) / 13)
    for vertex in mesh.vertices:
        weights.add([vertex.index], (vertex.index % 7 + 1) / 8, 'REPLACE')
    normal = Vector((0.11, -0.23, 0.17))
    mesh.normals_split_custom_set(
        [tuple((corner.vector + normal).normalized()) for corner in mesh.corner_normals])


def authored_values(obj, bm):
    """Actual values at evenly spread elements, including edit-mesh values before conversion."""
    mesh = obj.data

    def sampled(items):
        return tuple(items[i] for i in sorted({0, len(items) // 2, len(items) - 1})) if len(items) else ()

    if bm is not None:
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        faces = sampled(bm.faces)
        uv = bm.loops.layers.uv.active
        deform = bm.verts.layers.deform.active
        return {"uv": [tuple(loop[uv].uv) for face in faces for loop in face.loops] if uv is not None else [],
                "material_indices": [face.material_index for face in faces],
                "weights": [list(vert[deform].items()) for vert in sampled(bm.verts)] if deform is not None else [],
                "normals": _edit_corner_normals(bm, sampled) if mesh.has_custom_normals else []}
    uv = mesh.uv_layers.active
    return {"uv": [tuple(value.vector) for value in sampled(uv.uv)] if uv is not None else [],
            "material_indices": [face.material_index for face in sampled(mesh.polygons)],
            "normals": [tuple(corner.vector) for corner in sampled(mesh.corner_normals)] if mesh.has_custom_normals else [],
            "weights": [[(group.group, group.weight) for group in vert.groups] for vert in sampled(mesh.vertices)]}


def _edit_corner_normals(bm, sampled):
    # BMesh.to_mesh can write a no-Main Object.to_mesh() result even in an assertions build.
    from angelo_agent.detail_insert_stage import private_mesh

    copy = bm.copy()
    try:
        with bpy.data.temp_data() as stage, bpy.context.temp_override(blend_data=stage, view_layer=None):
            mesh = private_mesh(stage, copy)
            return [tuple(corner.vector) for corner in sampled(mesh.corner_normals)] if mesh.has_custom_normals else []
    finally:
        copy.free()


def equals_bevel(obj, width, segments, profile):
    bm = crate_bm(width, segments, profile)
    mesh = bpy.data.meshes.new("expected")
    bm.to_mesh(mesh)
    bm.free()
    if obj is None:
        vertices, _, faces = preview_geometry()
        actual = sorted(tuple(round(c, 4) for c in point) for point in vertices)
    else:
        actual, faces = positions(obj.data), obj.data.polygons
    same = len(mesh.polygons) == len(faces) and len(mesh.vertices) == len(actual) and all(
        max(abs(a - b) for a, b in zip(p, q)) <= 2e-4 for p, q in zip(positions(mesh), actual))
    bpy.data.meshes.remove(mesh)
    return same


def undo_with_previews(obj, other):
    """A foreign Undo push, then both Undo and Redo, each with a live card preview."""
    before = geometry_and_bindings(obj)
    facts = obj.get("_angelo_bevel_edit")
    before_facts = facts.to_dict() if facts is not None else None
    ids = tuple(sorted(mesh.name for mesh in bpy.data.meshes))
    name, other_name, mesh_name = obj.name, other.name, obj.data.name
    original_location = other.location.x
    moved_location = original_location + 0.25
    activate(obj)
    with override():
        bpy.ops.ed.undo_push(message="Before the unrelated move")
    open_card(obj)
    source = card().source
    source.set(segments=1, profile=0.5)
    first_preview = source.changed and preview_geometry() != before[:3]
    other.location.x = moved_location
    with override():
        bpy.ops.ed.undo_push(message="Move a different object while previewing")
        stayed_open = card() is not None and not source.closed
        undo = bpy.ops.ed.undo()

    def matches():
        current = bpy.data.objects[name]
        receipt = current.get("_angelo_bevel_edit")
        return (current.data.name == mesh_name and geometry_and_bindings(current) == before and
                (receipt.to_dict() if receipt is not None else None) == before_facts and
                tuple(sorted(mesh.name for mesh in bpy.data.meshes)) == ids)

    undo_read = (card() is None, source.closed, matches(), bpy.data.objects[other_name].location.x)
    open_card(bpy.data.objects[name])
    source = card().source
    source.set(segments=5, profile=0.5)
    second_preview = source.changed and preview_geometry() != before[:3]
    with override():
        redo = bpy.ops.ed.redo()
    redo_read = (card() is None, source.closed, matches(), bpy.data.objects[other_name].location.x)
    expected_undo = True, True, True, original_location
    expected_redo = True, True, True, moved_location
    return (first_preview and second_preview and stayed_open and undo == redo == {'FINISHED'} and
            undo_read == expected_undo and redo_read == expected_redo,
            {"expected": [expected_undo, expected_redo], "observed": [undo_read, redo_read],
             "previews": [first_preview, second_preview], "unrelated_push_kept_card_open": stayed_open,
             "status": [sorted(undo), sorted(redo)]})


def apply_after_active_change(obj, other):
    """An Edit Mode card cannot finish on a different active base."""
    activate(obj)
    with override():
        bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='EDIT')
    open_card(obj)
    source = card().source
    source.set(segments=1, profile=0.5)
    before = geometry_and_bindings(obj)
    previewed = source.changed
    activate(other)
    with override():
        status = bpy.ops.angelo.bevel_edit_commit('EXEC_DEFAULT', True)
    same = geometry_and_bindings(obj) == before
    return (previewed and status == {'CANCELLED'} and same and source.closed and bool(source.error) and
            main_window().view_layer.objects.active == other,
            {"expected": "refusal with original mesh and active base", "previewed": previewed,
             "status": sorted(status), "unchanged": same, "message": source.error, "closed": source.closed})


def activate(obj):
    layer = main_window().view_layer
    layer.update()
    for other in layer.objects:
        other.select_set(other == obj, view_layer=layer)
    layer.objects.active = obj


def open_card(obj):
    activate(obj)
    with override():
        bpy.ops.angelo.bevel_edit_tool('EXEC_DEFAULT')


FIT_MARGIN = 0.06   # Share of the 3D view kept clear on every side when a mesh is framed whole.


def frame(objects, zoom=-4):
    """A three-quarter view of ``objects``, all of them in view (``fit_whole``), then zoomed out by ``zoom`` steps
    so the card has room beside them."""
    activate(None)
    for obj in objects:
        obj.select_set(True, view_layer=main_window().view_layer)
    with override():
        bpy.ops.view3d.view_axis(type='FRONT')
        bpy.ops.view3d.view_orbit(angle=0.5, type='ORBITUP')
        bpy.ops.view3d.view_orbit(angle=0.6, type='ORBITLEFT')
        bpy.ops.view3d.view_selected()
    fit_whole(objects)
    if zoom:
        with override():
            bpy.ops.view3d.zoom(delta=zoom)


def fit_whole(objects):
    """Back the view off until every corner of ``objects``' bounding boxes is inside the 3D view.

    View Selected sizes the view by the bounding box's longest side, not its diagonal, so from a three-quarter angle
    a compact mesh (a cube, a crate) spills past the view's edges and the bevels along its silhouette are cut off,
    while a long one (two crates side by side) fits. The captures must show the whole mesh, whatever its shape."""
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from mathutils import Vector
    area, region = view3d()
    rv3d = area.spaces.active.region_3d
    corners = [obj.matrix_world @ Vector(c) for obj in objects for c in obj.bound_box]
    lo_x, hi_x = region.width * FIT_MARGIN, region.width * (1 - FIT_MARGIN)
    lo_y, hi_y = region.height * FIT_MARGIN, region.height * (1 - FIT_MARGIN)
    for _step in range(40):
        rv3d.update()
        points = [location_3d_to_region_2d(region, rv3d, corner) for corner in corners]
        if all(p is not None and lo_x <= p.x <= hi_x and lo_y <= p.y <= hi_y for p in points):
            return
        rv3d.view_distance *= 1.1


def mesh_rect(obj):
    """Window pixels (x, y, width, height) of ``obj``'s bounding box as the 3D view draws it, or None off screen."""
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from mathutils import Vector
    area, region = view3d()
    rv3d = area.spaces.active.region_3d
    points = [location_3d_to_region_2d(region, rv3d, obj.matrix_world @ Vector(c)) for c in obj.bound_box]
    points = [p for p in points if p is not None]
    if not points:
        return None
    x0, y0 = max(min(p.x for p in points), 0), max(min(p.y for p in points), 0)
    x1, y1 = min(max(p.x for p in points), region.width), min(max(p.y for p in points), region.height)
    if x1 <= x0 or y1 <= y0:
        return None
    return qa_hit.rect(qa_hit.RAW, region, (x0, y0, x1 - x0, y1 - y0))   # The 3D view is never mirrored.


def cover(obj):
    """The share of ``obj``'s drawn bounding box the card covers on screen (0 none, 1 all), with both rects."""
    drawn, target = plan(), mesh_rect(obj)
    if drawn is None or target is None:
        return None, None, target
    _area, region = view3d()
    box = qa_hit.rect(qa_hit.CARD, region, drawn.card)
    w = min(box[0] + box[2], target[0] + target[2]) - max(box[0], target[0])
    h = min(box[1] + box[3], target[1] + target[3]) - max(box[1], target[1])
    share = max(w, 0) * max(h, 0) / (target[2] * target[3])
    return round(share, 3), tuple(round(v) for v in box), tuple(round(v) for v in target)
