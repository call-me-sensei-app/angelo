# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal pictures background suite's review r9 cases (test_blender_decal_pictures.py): Change Decal and Host edits
that are refused or cannot apply never leave a decal emptied, re-parented or waiting forever. Split from
decal_pictures_suite_later.py for the repo's 500 lines."""

import bpy
import numpy as np

from angelo_agent import decal, decal_images
from decals_suite_support import check
from decal_pictures_suite_support import PICTURES, _DEFAULTS, _plate, _save, fresh_keep_images


def _faces(obj):
    return len(obj.data.polygons)


def review_r9():
    """Each class on the result: a refused Change Decal with Follow off leaves no refit that would empty the decal; a
    menu row replayed after its image was renamed and its old name given to another picture still means its image; a
    Host that misses the decal, or one parented under it, is put back with the decal's mesh and parent kept; a decal in
    Edit Mode keeps its pending refit until Object Mode."""
    from angelo_agent import decal_panel, decal_props, decal_tool
    if not hasattr(bpy.types, decal_panel.ANGELO_OT_decal_set_item.__name__):
        bpy.utils.register_class(decal_panel.ANGELO_OT_decal_set_item)
    fresh_keep_images()
    plate = _plate("R9 plate", size=1.0)
    _save("r9_square.png", np.dstack([np.zeros((16, 16))] * 3 + [np.ones((16, 16))]), 'PNG')
    _save("r9_wide.png", np.dstack([np.zeros((16, 48))] * 3 + [np.ones((16, 48))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r9_square.png"}, {"name": "r9_wide.png"}])
    square, wide = bpy.data.images["r9_square.png"], bpy.data.images["r9_wide.png"]

    def row(image):
        return "image:%s|%s|%d" % (image[decal_images.SOURCE]["id"], image.name, image.session_uid)

    def change(obj, item):
        with bpy.context.temp_override(object=obj, active_object=obj):
            try:
                return bpy.ops.angelo.decal_set_item(item=item)
            except RuntimeError:   # Its ERROR report, raised in a background run: the refusal.
                return {'CANCELLED'}

    def run(*objs):
        decal_props._dirty_decals.update(o.session_uid for o in objs)
        decal_props._run()

    still = decal_tool.run(plate, dict(_DEFAULTS(), images=["r9_wide.png"], size=[0.6, 0.2]))[0][0]
    still.angelo_decal.follow = False
    still.location.x += 0.68   # Its centre off the plate: the narrower picture would find nothing there.
    bpy.context.view_layer.update()
    decal_props._run()   # The work these edits queued (a decal partly over its host), done first.
    faces = _faces(still)
    refused = change(still, row(square))
    decal_props._run()   # Whatever the attempt queued.
    check("a_refused_change_decal_with_follow_off_leaves_the_decal_as_it_was", refused == {'CANCELLED'}
          and _faces(still) == faces and still.angelo_decal.image == wide)

    replay = decal_tool.run(plate, dict(_DEFAULTS(), images=["r9_square.png"], offset=[0.25, 0.25]))[0][0]
    recorded = row(wide)
    wide_name = wide.name
    wide.name = "R9 renamed"
    square.name = wide_name   # Another picture now has the old name.
    change(replay, recorded)
    check("a_replayed_menu_row_still_means_its_own_image", replay.angelo_decal.image == wide)

    far = _plate("R9 far", size=1.0)
    far.location.x = 5.0
    bpy.context.view_layer.update()
    held = decal_tool.run(plate, dict(_DEFAULTS(), images=[square.name], offset=[-0.25, -0.25]))[0][0]
    faces = _faces(held)
    held.angelo_decal.host = far   # A Host that misses the decal.
    run(held)
    check("a_host_that_misses_the_decal_is_put_back", held.angelo_decal.host == plate and held.parent == plate
          and _faces(held) == faces)

    child = _plate("R9 child", size=0.2)
    child.parent = held
    held.angelo_decal.host = child   # A Host parented under the decal.
    run(held)
    check("a_host_parented_under_the_decal_is_put_back", held.angelo_decal.host == plate and held.parent == plate
          and child.parent == held)

    bpy.context.view_layer.objects.active = held
    with bpy.context.temp_override(active_object=held, object=held, selected_objects=[held]):
        bpy.ops.object.mode_set(mode='EDIT')
    editing = held.mode == 'EDIT'
    run(held)
    waiting = held.session_uid in decal_props._dirty_decals
    with bpy.context.temp_override(active_object=held, object=held, selected_objects=[held]):
        bpy.ops.object.mode_set(mode='OBJECT')
    decal_props._run()
    check("a_decal_in_edit_mode_keeps_its_refit_until_object_mode", editing and waiting
          and held.session_uid not in decal_props._dirty_decals and _faces(held) == faces)
    decal.forget()


def review_r10():
    """Review r10's classes, each on the result: a refused Host change with Follow off, the decal moved off its host,
    keeps its mesh and parent through two timer passes; Project Decals Again right after a Host edit that would miss
    puts the host back and keeps the mesh; a refused Change Decal keeps a refit that was already pending."""
    from angelo_agent import decal_props, decal_tool
    fresh_keep_images()
    plate = _plate("R10 plate", size=1.0)
    far = _plate("R10 far", size=1.0)
    far.location.x = 5.0
    bpy.context.view_layer.update()
    _save("r10_square.png", np.dstack([np.zeros((16, 16))] * 3 + [np.ones((16, 16))]), 'PNG')
    _save("r10_wide.png", np.dstack([np.zeros((16, 48))] * 3 + [np.ones((16, 48))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r10_square.png"},
                                                                    {"name": "r10_wide.png"}])
    off = decal_tool.run(plate, dict(_DEFAULTS(), images=["r10_square.png"]))[0][0]
    faces = _faces(off)
    off.angelo_decal.follow = False
    off.location.x += 2.0   # Off its host, its mesh kept (Follow off).
    bpy.context.view_layer.update()
    off.angelo_decal.host = far   # A Host that misses too.
    for _ in range(2):
        bpy.context.view_layer.update()
        decal_props._run()
    check("a_refused_host_change_off_its_host_keeps_mesh_and_parent", _faces(off) == faces and off.parent == plate
          and off.angelo_decal.host == plate)

    kept = decal_tool.run(plate, dict(_DEFAULTS(), images=["r10_square.png"], offset=[0.25, 0.25]))[0][0]
    faces = _faces(kept)
    kept.angelo_decal.host = far
    decal_props._dirty_decals.discard(kept.session_uid)   # Its refit not run yet (Edit Mode, or not due).
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == kept)
    bpy.context.view_layer.objects.active = kept
    bpy.ops.angelo.decal_project_again()
    check("project_again_after_a_missing_host_edit_puts_the_host_back", kept.angelo_decal.host == plate
          and kept.parent == plate and _faces(kept) == faces)

    wide = bpy.data.images["r10_wide.png"]
    narrow = decal_tool.run(plate, dict(_DEFAULTS(), images=["r10_wide.png"], size=[0.6, 0.2]))[0][0]
    narrow.location.x += 0.68
    bpy.context.view_layer.update()
    decal_props._dirty_decals.add(narrow.session_uid)   # Work queued before the attempt (an earlier edit).
    square = bpy.data.images["r10_square.png"]
    with bpy.context.temp_override(object=narrow, active_object=narrow):
        try:
            bpy.ops.angelo.decal_set_item(item="image:%s|%s|%d" % (square[decal_images.SOURCE]["id"], square.name,
                                                                    square.session_uid))
        except RuntimeError:   # The refusal (no surface there), raised in a background run.
            pass
    check("a_refused_change_decal_keeps_pending_work", narrow.session_uid in decal_props._dirty_decals
          and narrow.angelo_decal.image == wide)
