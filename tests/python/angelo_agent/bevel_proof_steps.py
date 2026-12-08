# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures, window input and exact state reads for test_blender_bevel_edit_proof_gui."""

import math
import time
from unittest.mock import patch

import bmesh
import bpy
from mathutils import Matrix, Vector

import bevel_card_qa as qa
import bevel_scenes
import qa_hit
import qa_input
import qa_plus_menu
import qa_waits

CRATE, CARD_CRATE, BOX, TANK = "Crate", "Card Crate", "Sharp Box", "Tank"
WIDTH, SEGMENTS = 0.12, 3
BEVEL_FACTS, INSERT_FACTS = "_angelo_bevel_edit", "_angelo_insert_detail"
GEOMETRY_FIELDS = ("vertices", "edges", "faces")


def wait_for(probe, description, seconds=15):
    """Yield to the window until the required UI is drawn, returning the observation that was ready."""
    deadline = time.monotonic() + seconds * qa_waits.timeout_scale()
    while not (observed := probe()):
        if time.monotonic() >= deadline:
            raise AssertionError(f"Timed out waiting for {description}")
        yield f"waiting for {description}"
    return observed


def view_point(dx=0, dy=0):
    _, region = qa.view3d()
    return qa_hit.ipoint(qa_hit.RAW, region, (region.width // 2 + dx, region.height // 2 + dy, 0, 0))


def drag_points():
    _, region = qa.view3d()
    distance = min(region.width, region.height) // 10
    # The drag's profile sensitivity scales with the interface. Stay clear of its upper limit on tall views.
    rise = min(distance, round(32 * qa_hit.ui_scale()))
    return view_point(distance), view_point(2 * distance), view_point(2 * distance, rise)


def move(point=None):
    x, y = point or view_point()
    qa.main_window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)


def tap(kind, point=None):
    x, y = point or view_point()
    for value in ('PRESS', 'RELEASE'):
        qa.main_window().event_simulate(type=kind, value=value, x=x, y=y)


def centre(rect):
    x, y, w, h = rect
    return int(x + w / 2), int(y + h / 2)


def native_menu(menu, operator):
    """Open the stock menu in the viewport and find the actual item drawn by Blender."""
    move()
    yield "move into the viewport"
    with qa.override():
        bpy.ops.wm.call_menu(name=menu)
    return (yield from wait_for(lambda: qa_input.popup_button(qa.main_window(), operator), f"{menu} > {operator}"))


def _chat_region_and_view():
    from angelo_agent import chat_view, console, live_windows

    area = next((area for area in live_windows.areas(qa.main_window()) if console.is_chat(area)), None)
    if area is None:
        return None, {}
    return next(r for r in area.regions if r.type == 'WINDOW'), chat_view._views.get(area.session_uid, {})


def _plus_point():
    region, view = _chat_region_and_view()
    rect = next((rect for rect, action, _ in view.get("hits", ()) if action == "attach"), None)
    return qa_input.chat_point(region, rect) if rect else None


def click_card(action, value=None):
    def drawn():
        plan = qa.plan()
        return plan is not None and any(a == action and (value is None or v == value) for _, a, v in plan.hits)

    yield from wait_for(drawn, f"the card's {action} control")
    qa.click(action, value)  # bevel_card_qa.click uses qa_hit.CARD at the current scale and direction.
    yield f"click the card's {action} control"


def open_card():
    """Click +, the Model tile and the Edit Bevels row, using the current composer draw."""
    from angelo_agent import chat_destinations

    feature = "bevel_edit"
    action = "popup_add_open"
    group = chat_destinations.MODEL_GROUP
    point = yield from wait_for(_plus_point, "the chat's + button")
    qa_input.press(qa.main_window(), *point)
    yield from wait_for(lambda: qa_plus_menu.at_top(_chat_region_and_view()[1]), "the + menu's tiles")
    route = []
    for _ in range(40):
        region, view = _chat_region_and_view()
        kind, rect = qa_plus_menu.step(view, action, feature, group=group)
        if kind != "wait":
            route.append(kind)
        if kind == "missing":
            raise AssertionError(qa_plus_menu.miss(view, action, feature, group=group))
        if kind in ("open", "back", "click"):
            qa_input.press(qa.main_window(), *qa_input.chat_point(region, rect))
        if kind in ("scroll", "scroll_up"):
            tap('WHEELDOWNMOUSE' if kind == "scroll" else 'WHEELUPMOUSE', qa_input.chat_point(region, rect))
        if kind == "click":
            break
        yield f"navigate the Model page ({kind})"
    else:
        raise AssertionError(f"The + menu never reached Edit Bevels: {route}")

    yield from wait_for(lambda: qa.card() and qa.plan(), "the Edit Bevels card")
    if qa.card().fold.folded:
        yield from click_card("collapse")
        yield from wait_for(lambda: qa.card() and not qa.card().fold.folded, "the card's chevron to unfold it")
    return route


def follow_button():
    """The Follow Surface checkbox of Adjust Last Operation, translated using its RNA property."""
    from _bpy import _angelo_jobs

    prop = bpy.ops.angelo.insert_detail.get_rna_type().properties["conform"]
    label = bpy.app.translations.pgettext_iface(prop.name, prop.translation_context)
    pointer = qa.main_window().as_pointer()
    return next(((x, y, w, h) for window, block, text, operator, x, y, w, h in _angelo_jobs.popup_buttons()
                 if window == pointer and block == "wm_block_create_redo" and not operator
                 and text == label and w > 0 and h > 0), None)


def operator_settings(idname, fields, *, modal=False):
    """Copy values before the next native event or Undo can invalidate the RNA operator."""
    operators = qa.main_window().modal_operators if modal else bpy.context.window_manager.operators
    op = next((op for op in reversed(list(operators)) if op.bl_idname == idname), None)
    return {field: getattr(op.properties, field) for field in fields} if op is not None else {}


def last_operator():
    operators = bpy.context.window_manager.operators
    return operators[-1].bl_idname if operators else None


def build_scene():
    """Use stock bevel face provenance as the oracle, including the corner fill and excluding supports."""
    for obj in list(qa.main_window().scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if not mesh.users:
            bpy.data.meshes.remove(mesh)

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.normal_update()
    made = bmesh.ops.bevel(bm, geom=list(bm.edges), offset=WIDTH, segments=SEGMENTS, profile=0.5,
                          offset_type='OFFSET', affect='EDGES', clamp_overlap=True)["faces"]
    bm.faces.index_update()
    bevel_faces = tuple(sorted(f.index for f in made))
    assert 0 < len(bevel_faces) < len(bm.faces), "the crate must contain bevel faces and supports"
    qa.make(CRATE, bm)
    qa.author_values(qa.make(CARD_CRATE, qa.crate_bm(width=WIDTH, segments=SEGMENTS), location=(5, 0, 0)))
    bevel_scenes.box(bpy, BOX, (2, 2, 2), (0, 5, 0))

    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=32, radius1=1, radius2=1, depth=2)
    upright = [e for e in bm.edges if e.verts[0].co.z != e.verts[1].co.z]
    bmesh.ops.subdivide_edges(bm, edges=upright, cuts=16, use_grid_fill=True)
    bm.normal_update()
    for face in bm.faces:
        face.smooth = face.normal.z == 0.0
    qa.author_values(qa.make(TANK, bm, location=(5, 5, 0)))
    return bevel_faces


def frame(name, *others, zoom=-2):
    """Arrange the fixture in Object Mode and leave the intended input objects selected."""
    with qa.override():
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
    objects = [bpy.data.objects[name], *(bpy.data.objects[other] for other in others)]
    qa.frame(objects, zoom=zoom)
    qa.main_window().view_layer.objects.active = objects[0]
    qa.view3d()[0].spaces.active.shading.type = 'SOLID'
    return objects[0]


def edit(name, *, active_face=False, measure=False):
    obj = frame(name, zoom=0)
    with qa.override():
        if measure:
            # Measure changes no geometry, so it pushes no Undo step (CANCELLED); its receipt is on the object.
            bpy.ops.mesh.bevel_edit(action='MEASURE')
            assert obj.get("_angelo_bevel_edit", {}).get("action") == "MEASURE"
            # Establish the object receipt before entering Edit Mode, whose steps store the live BMesh.
            bpy.ops.ed.undo_push(message="Measure the starting bevels")
        assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
        bpy.context.scene.tool_settings.mesh_select_mode = (False, False, True)
        bpy.ops.mesh.select_all(action='DESELECT')
    if active_face:
        bm = bmesh.from_edit_mesh(obj.data)
        face = next(iter(bm.faces))
        face.select_set(True)
        bm.faces.active = face
        bm.select_history.add(face)
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)


def fresh_card_crate():
    """The card crate as build_scene made it: an earlier step's last state (Remove's Redo) has no bevels left."""
    with qa.override():
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
    old = bpy.data.objects.get(CARD_CRATE)
    if old is not None:
        bpy.data.objects.remove(old, do_unlink=True)
    qa.author_values(qa.make(CARD_CRATE, qa.crate_bm(width=WIDTH, segments=SEGMENTS), location=(5, 0, 0)))


def card_in_edit_mode(trial, action):
    fresh_card_crate()
    edit(CARD_CRATE, measure=True)
    if action == "tab_elsewhere":
        from bevel_edit_mixed_scene import set_uv_selection, uv_selection

        obj = bpy.data.objects[CARD_CRATE]
        with qa.override():
            bpy.context.scene.tool_settings.mesh_select_mode = (True, False, False)
            uv_before = set_uv_selection(obj)
    yield "enter Edit Mode with the card fixture"
    trial.begin()
    yield from open_card()
    yield from click_card("shape", 0.5)
    yield from click_card("segments", 1)
    source = qa.card().source
    trial.check("edit_mode_preview", source.was_edit and source.changed,
                "The card starts in Edit Mode and produces a detached preview.",
                {"opened_in_edit_mode": source.was_edit, "preview": source.changed,
                 "preview_faces": len(qa.preview_geometry()[2])})
    if action == "tab_elsewhere":
        yield from tab_in_other_view()
        uv_after = uv_selection(bpy.data.objects[CARD_CRATE])
        trial.check("deferred_tab_preserves_uv_sync", uv_before == uv_after,
                    "Return to Edit Mode in the second viewport with the original synced UV selection.",
                    {"expected": repr(uv_before)[:400], "observed": repr(uv_after)[:400], "same": uv_before == uv_after})
    elif action == "tab":
        tap('TAB')
        yield "cancel through Tab"
    else:
        yield from click_card(action)
    after = trial.after()
    result = after["meshes"][CARD_CRATE]
    trial.check("returned_to_edit_mode", qa.card() is None and result["mode"] == 'EDIT',
                "The card closes in Edit Mode.", {"closed": qa.card() is None, "mode": result["mode"]})
    if action == "remove":
        trial.check("removed_bevel_geometry", len(result["geometry"][2]) == 6,
                    "Remove leaves the six original faces.", geometry_counts(result["geometry"]))
        yield from trial.round_trip(after)
    elif action == "apply":
        original = trial.before["meshes"][CARD_CRATE]
        before_normals = original["authored_values"]["normals"]
        applied_normals = result["authored_values"]["normals"]
        trial.check("apply_with_authored_edit_normals",
                    bool(before_normals and applied_normals) and result["geometry"] != original["geometry"],
                    "Apply changes the bevel and both Edit Mode checkpoints contain authored corner normals.",
                    {"before_normals": before_normals, "applied_normals": applied_normals,
                     "geometry_changed": result["geometry"] != original["geometry"]})
        yield from trial.round_trip(after)
    elif action == "tab":
        trial.no_change(after)


def tab_in_other_view():
    """Send Tab to a separate editor so the card host defers to Blender's actual mode switch."""
    window = qa.main_window()
    owner, _region = qa.view3d()
    other = next(area for area in window.screen.areas if area != owner and area.type == 'CONSOLE')
    previous = other.ui_type
    other.type = 'VIEW_3D'
    try:
        yield "open a second 3D viewport"
        region = next(r for r in other.regions if r.type == 'WINDOW')
        x, y = region.x + region.width // 2, region.y + region.height // 2
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
        for value in ('PRESS', 'RELEASE'):
            window.event_simulate(type='TAB', value=value, x=x, y=y)
        yield from wait_for(lambda: qa.card() is None and bpy.data.objects[CARD_CRATE].mode == 'EDIT',
                            "the deferred Tab close")
    finally:
        other.ui_type = previous


def rail_hook(obj):
    """Bind a vertex on the rim of a broad support face of the beveled box."""
    mesh = obj.data
    support = max(mesh.polygons, key=lambda face: face.area)
    rail = max(support.vertices)
    target = bpy.data.objects.new("Hook Handle", None)
    qa.main_window().scene.collection.objects.link(target)
    target.location = obj.location
    target.empty_display_size = WIDTH
    hook = obj.modifiers.new("Rail Hook", 'HOOK')
    hook.object = target
    hook.center = mesh.vertices[rail].co
    hook.vertex_indices_set([rail])
    # Bound at rest, as Blender's own Hook operators bind (Ctrl H): the inverse cancels the handle's placement, so
    # the hook moves nothing until the handle moves. Without it the rail vertex was dragged away.
    bpy.context.view_layer.update()
    hook.matrix_inverse = target.matrix_world.inverted() @ obj.matrix_world
    return rail


def build_detail(placement):
    """Put a closed button across the tank side or cap, or outside the tank's footprint."""
    surface = bpy.data.objects[TANK]
    location = surface.location.copy()
    if placement == "side":
        normal = Vector((math.cos(-0.8), math.sin(-0.8), 0))
        location += normal
    else:
        normal = Vector((0, 0, 1))
        location += normal   # The cap, one radius above the cylinder centre.
        if placement == "clear":
            location.x += surface.dimensions.x
    name = f"{placement.capitalize()} Button"
    detail = bevel_scenes.box(bpy, name, (0.4, 0.25, 0.2), (0, 0, 0))
    detail.matrix_world = Matrix.Translation(location) @ normal.to_track_quat('Z', 'Y').to_matrix().to_4x4()
    qa.author_values(detail)
    frame(TANK, name)
    return name


def disjoint_insert():
    """Read the operator return and warning key without intercepting the union or changing its report."""
    from angelo_agent import detail_insert, detail_insert_tool

    with patch.object(detail_insert_tool, "rpt_", wraps=detail_insert_tool.rpt_) as translate, qa.override():
        try:
            result = sorted(bpy.ops.angelo.insert_detail('INVOKE_DEFAULT', True, conform=False))
        except RuntimeError as error:
            result = str(error)  # bpy.ops raises for an ERROR report. The disjoint warning returns CANCELLED.
    reason = translate.call_args.args[0] if translate.called else None
    return result == ['CANCELLED'] and reason == detail_insert.DISJOINT, {
        "result": result, "expected_reason": detail_insert.DISJOINT, "reason": reason,
        "displayed_reason": detail_insert_tool.rpt_(reason) if reason is not None else None,
    }


def object_state(obj, layer):
    return {
        "mode": obj.mode, "selected": obj.select_get(view_layer=layer),
        "visibility": (obj.hide_get(view_layer=layer), obj.hide_viewport, obj.hide_render),
        "transform": tuple(tuple(row) for row in obj.matrix_basis),
        "collections": tuple(sorted(collection.name for collection in obj.users_collection)),
    }


def mesh_state(obj):
    verts, edges, faces, hooks, parents = qa.geometry_and_bindings(obj)
    mesh = obj.data
    layer = qa.main_window().view_layer
    active, history = None, ()
    bm = None
    if obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(mesh)
        domains = bm.verts, bm.edges, bm.faces
        for domain in domains:
            domain.index_update()
        active = bm.faces.active.index if bm.faces.active is not None else None
        history = tuple((type(elem).__name__, elem.index) for elem in bm.select_history)
    else:
        domains = mesh.vertices, mesh.edges, mesh.polygons
    selection = tuple(tuple(elem.index for elem in domain if elem.select) for domain in domains)
    hidden = tuple(tuple(elem.index for elem in domain if elem.hide) for domain in domains)
    return {
        **object_state(obj, layer),
        "geometry": (verts, edges, faces), "mesh": mesh.name,
        "selection": selection, "hidden_elements": hidden, "active_face": active, "selection_history": history,
        "materials": tuple((slot.link, slot.material.name if slot.material else None) for slot in obj.material_slots),
        "attributes": tuple(sorted((attr.name, attr.domain, attr.data_type) for attr in mesh.attributes)),
        "authored_values": qa.authored_values(obj, bm),
        "hooks": hooks, "vertex_parents": parents,
        "hook_targets": tuple((mod.name, mod.object.name if mod.object else None) for mod in obj.modifiers
                              if mod.type == 'HOOK'),
        "bevel_facts": obj[BEVEL_FACTS].to_dict() if BEVEL_FACTS in obj else None,
        "insert_facts": obj[INSERT_FACTS].to_dict() if INSERT_FACTS in obj else None,
    }


def snapshot():
    window = qa.main_window()
    active = window.view_layer.objects.active
    return {
        "active_object": active.name if active is not None else None,
        "select_mode": tuple(window.scene.tool_settings.mesh_select_mode),
        "object_ids": tuple(sorted(obj.name for obj in bpy.data.objects)),
        "mesh_ids": tuple(sorted(mesh.name for mesh in bpy.data.meshes)),
        "meshes": {obj.name: mesh_state(obj) for obj in window.scene.objects if obj.type == 'MESH'},
        "other_objects": {obj.name: object_state(obj, window.view_layer) for obj in window.scene.objects
                          if obj.type != 'MESH'},
    }


def geometry_counts(geometry):
    return dict(zip(GEOMETRY_FIELDS, map(len, geometry)))


def differences(expected, observed):
    """Describe mismatches without rounding, sorting or dumping the ordered geometry arrays."""
    diffs = {field: {"expected": value, "observed": observed[field]} for field, value in expected.items()
             if field != "meshes" and value != observed[field]}
    for name, old in expected["meshes"].items():
        new = observed["meshes"].get(name)
        if new is None:
            diffs[name] = "mesh object missing"
            continue
        fields = {field: {"expected": value, "observed": new[field]} for field, value in old.items()
                  if field != "geometry" and value != new[field]}
        for field, old_items, new_items in zip(GEOMETRY_FIELDS, old["geometry"], new["geometry"]):
            if old_items == new_items:
                continue
            index = next((i for i, (a, b) in enumerate(zip(old_items, new_items)) if a != b),
                         min(len(old_items), len(new_items)))
            fields[field] = {"first_difference": index,
                             "expected": old_items[index:index + 1], "observed": new_items[index:index + 1],
                             "expected_count": len(old_items), "observed_count": len(new_items)}
        if fields:
            diffs[name] = fields
    added = observed["meshes"].keys() - expected["meshes"].keys()
    if added:
        diffs["unexpected_mesh_objects"] = sorted(added)
    return diffs


def undo_stack():
    stack = bpy.context.window_manager.undo_stack
    assert stack is not None, "the window has no Undo stack"
    return stack.active_index, tuple((step.name, step.type, step.is_substep) for step in stack.steps)


def undo_position(history):
    active, steps = history
    return {"length": len(steps), "active_index": active, "active_step": steps[active][0] if active >= 0 else None,
            "visible_through_active": sum(not substep for _, _, substep in steps[:active + 1])}


def topology(mesh):
    """Read the live mesh independently of Insert Detail's reported union statistics."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        remaining = set(bm.faces)
        shells = 0
        while remaining:
            shells += 1
            pending = [remaining.pop()]
            while pending:
                face = pending.pop()
                for edge in face.edges:
                    adjacent = remaining.intersection(edge.link_faces)
                    remaining.difference_update(adjacent)
                    pending.extend(adjacent)
        return {"shells": shells, "non_manifold": sum(not edge.is_manifold for edge in bm.edges),
                "volume": bm.calc_volume(), "faces": len(bm.faces)}
    finally:
        bm.free()
