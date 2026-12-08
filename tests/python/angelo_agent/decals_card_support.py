# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decals card GUI suite's stateless helpers (test_blender_decals_card.py): the window and its 3D view, input
sent like a person's, the chat's canvas state, the card's hits and the crate's place on screen. Split from the suite
to keep it under the repo's 500 lines; it keeps the suite's state, phases and reports."""

import bpy
from bpy_extras import view3d_utils

import qa_hit


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def pixels_around(path, x, y, half=40):
    """RGB samples of a window screenshot in a square around window pixel (x, y) (vision: did it change there)."""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        data = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    sx, sy = width / window().width, height / window().height
    cx, cy, h = int(x * sx), int(y * sy), int(half * sx)
    return [tuple(round(data[(py * width + px) * 4 + c], 2) for c in range(3))
            for py in range(max(0, cy - h), min(height, cy + h), 3) for px in range(max(0, cx - h), min(width, cx + h), 3)]


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def key(kind, **modifiers):
    area, region = view3d()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y, **modifiers)


def move(x, y):
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=int(x), y=int(y))


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def at(rect):
    from qa_input import chat_point
    return chat_point(chat()[1], rect)


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == action and (value is None or found == value):
            # The card's surface: mirrored about its own rectangle right to left (card_room.axis), never the view.
            return qa_hit.point(qa_hit.CARD, region, rect)
    raise AssertionError("No %s %s on the card" % (action, value))


def has_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    return active is not None and active.plan is not None and any(
        name == action and (value is None or found == value) for _rect, name, found in active.plan.hits)


def build_scene():
    """A crate at the default view's centre, a tenth of the view's distance across, with Blender's cube UVs."""
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    area, region = view3d()
    rv3d = area.spaces.active.region_3d
    size = max(rv3d.view_distance * 0.25, 0.2)
    bpy.ops.mesh.primitive_cube_add(size=size, location=rv3d.view_location)
    crate = bpy.context.active_object
    crate.name = "Crate"
    paint = bpy.data.materials.new("Crate paint")
    paint.diffuse_color = (0.25, 0.4, 0.3, 1)
    crate.data.materials.append(paint)
    bpy.context.view_layer.update()
    with bpy.context.temp_override(window=window()):   # Built from a timer: an Undo step of its own, as a person's
        bpy.ops.ed.undo_push(message="Crate")            # modelling would leave on the stack before placing decals.
    return crate


def crate_point(fraction=(0.5, 0.5)):
    """Window pixels where the crate's surface is under a point of the view, and the hit (ray from the view)."""
    area, region = view3d()
    rv3d = area.spaces.active.region_3d
    crate = bpy.data.objects["Crate"]
    centre = view3d_utils.location_3d_to_region_2d(region, rv3d, crate.matrix_world.translation)
    rx, ry = centre if centre is not None else (region.width * fraction[0], region.height * fraction[1])
    return qa_hit.xy(qa_hit.RAW, region, rx, ry)   # A 3D view projection: region pixels, never mirrored.


def decals():
    return [obj for obj in bpy.data.objects if obj.angelo_decal.is_decal]
