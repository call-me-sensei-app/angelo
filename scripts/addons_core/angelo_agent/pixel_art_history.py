# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Paint bindings at Pixel Art's memfile Undo boundary.

Blender preserves ToolSettings across global Undo, including paint mode, interpolation and surviving IDs.
The scene's small record follows memfile history. A transition across Make rebinds these four values by
session UID. Unrelated undo steps keep Blender's normal ToolSettings behavior.
"""

from contextlib import ExitStack
from uuid import uuid4

import bpy

from . import live_windows

STEP = "_angelo_pixel_art_paint_step"
KEPT_PALETTES = "_angelo_pixel_art_kept_palettes"
KEPT_MATERIALS = "_angelo_pixel_art_kept_materials"
_leaving = {}
PENCIL_TOOL = "angelo.pixel_pencil"   # pixel_art_ui.ANGELO_TL_pixel_pencil.bl_idname


def settings(scene):
    paint = scene.tool_settings.image_paint
    return paint.mode, paint.interpolation, paint.canvas, paint.palette


def apply(scene, values):
    paint = scene.tool_settings.image_paint
    mode, interpolation, canvas, palette = values
    paint.mode, paint.interpolation, paint.palette = mode, interpolation, palette
    if paint.canvas == canvas:
        return
    # The canvas setter syncs every unpinned Image Editor, including inactive spaces in open areas.
    with ExitStack() as restore:
        for window in live_windows.windows(bpy.context.window_manager):
            for area in live_windows.areas(window):
                for space in area.spaces:
                    if space.type == "IMAGE_EDITOR" and not space.use_image_pin:
                        restore.callback(setattr, space, "use_image_pin", False)
                        space.use_image_pin = True
        paint.canvas = canvas


def _encoded(values):
    mode, interpolation, canvas, palette = values
    return dict(mode=mode, interpolation=interpolation, canvas=canvas.session_uid if canvas else 0,
                palette=palette.session_uid if palette else 0)


def _id_of(ids, uid):
    return next((item for item in ids if item.session_uid == uid), None) if uid else None


def _decoded(record):
    return (record["mode"], record["interpolation"], _id_of(bpy.data.images, record["canvas"]),
            _id_of(bpy.data.palettes, record["palette"]))


def _record(scene):
    value = scene.get(STEP)
    return value.to_dict() if hasattr(value, "to_dict") else {}


def _restore_record(scene, previous):
    if previous:
        scene[STEP] = previous
    else:
        scene.pop(STEP, None)


def keep(scene, key, losing, rollback):
    """Keep each person's ID that Pixel Art's change takes ``losing[id]`` users from and that would then have none
    (and no fake user), so an ordinary save never drops it: held in ``scene[key]`` (an ID property, one user), undone
    with the rollback. The person can delete them from the Blender File view or clear the scene property."""
    for datablock, count in losing.items():
        if datablock is None or datablock.use_fake_user or datablock.users - count > 0:
            continue
        if key not in scene:
            scene[key] = {}
            rollback.callback(scene.pop, key, None)
        kept = scene[key]
        name = uuid4().hex
        kept[name] = datablock
        rollback.callback(kept.pop, name)


def bind(scene, before, image, palette, rollback):
    """Make a paint binding and record both sides of this transition before setting any ToolSettings value."""
    previous = _record(scene)
    old_palette = before[3]
    if old_palette is not None:
        keep(scene, KEPT_PALETTES, {old_palette: 1}, rollback)
    after = ("IMAGE", "CLOSEST", image, palette)
    prior = _encoded(before)
    rollback.callback(_restore_record, scene, previous)
    scene[STEP] = dict(token=uuid4().hex, previous=previous.get("token", ""), before=prior,
                       initial=previous.get("initial", prior), after=_encoded(after))
    rollback.callback(apply, scene, before)
    apply(scene, after)
    scene.update_tag()


@bpy.app.handlers.persistent
def _before(*_args):
    _leaving.clear()
    for scene in bpy.data.scenes:
        current = _record(scene)
        if current:
            _leaving[scene.session_uid] = current


def _restore(redo):
    crossed = False
    try:
        for scene in bpy.data.scenes:
            leaving = _leaving.get(scene.session_uid, {})
            arriving = _record(scene)
            if leaving.get("token", "") == arriving.get("token", ""):
                continue
            if not redo and leaving.get("previous") == arriving.get("token", ""):
                binding = leaving["before"]
            elif arriving:
                binding = arriving["after"]
            else:
                binding = leaving["initial"]
            apply(scene, _decoded(binding))
            crossed = True
    finally:
        _leaving.clear()
    manager = bpy.context.window_manager
    if crossed and manager is not None and hasattr(manager, "angelo_pixel_art_receipt"):
        manager.angelo_pixel_art_receipt = ""


@bpy.app.handlers.persistent
def _undo(*_args):
    _restore(redo=False)


@bpy.app.handlers.persistent
def _redo(*_args):
    _restore(redo=True)


@bpy.app.handlers.persistent
def _load(*_args):
    # Saved bindings load through ToolSettings. Session UIDs in old history records are no longer live.
    _leaving.clear()
    for scene in bpy.data.scenes:
        if scene.is_editable:
            scene.pop(STEP, None)


_HANDLERS = ((bpy.app.handlers.undo_pre, _before), (bpy.app.handlers.redo_pre, _before),
             (bpy.app.handlers.undo_post, _undo), (bpy.app.handlers.redo_post, _redo),
             (bpy.app.handlers.load_post, _load))


def register():
    for handlers, fn in _HANDLERS:
        if fn not in handlers:
            handlers.append(fn)


def start_painting(context, obj):
    """Texture Paint with the Pixel Pencil, the viewport showing the texture (nearest texel)."""
    if obj.mode != "TEXTURE_PAINT":
        bpy.ops.paint.texture_paint_toggle()
    area = context.area if context.area and context.area.type == "VIEW_3D" else None
    shading = area.spaces.active.shading if area else None
    if shading is not None and shading.type == "SOLID":
        shading.color_type = "TEXTURE"
    try:
        bpy.ops.wm.tool_set_by_id(name=PENCIL_TOOL, space_type="VIEW_3D")
    except RuntimeError:
        pass   # No 3D view in this context: the mode is set, the person picks the tool.


def editors_kept(context, area):
    """What entering Texture Paint for Start Painting changes besides the mode: the image every unpinned Image or UV
    Editor shows (Texture Paint puts the canvas in them; they stay unpinned), the 3D view's Solid colour and the
    Texture Paint tool. Returns the function that puts them back for a Make refused after Start Painting ran. Call
    it while still in Texture Paint (the tool it restores is that mode's); used within the one Make call, never
    kept."""
    # As Blender's own sync walks them (image_edit.cc, ED_space_image_sync): every unpinned image space of every area
    # of every live window, an inactive one in an area now showing another editor included.
    shown = [(space, space.image) for _window, each in live_windows.window_areas(context.window_manager)
             for space in each.spaces if space.type == "IMAGE_EDITOR" and not space.use_image_pin]
    shading = area.spaces.active.shading if area is not None and area.type == "VIEW_3D" else None
    colour = shading.color_type if shading is not None else None
    tools = context.workspace.tools if context.workspace else None
    tool = tools.from_space_view3d_mode("PAINT_TEXTURE", create=False) if tools is not None else None
    # No tool recorded for Texture Paint yet: Blender would give the mode its default (wm_toolsystem.cc,
    # toolsystem_default_tool), so a refusal leaves that one, never the Pixel Pencil.
    tool_id = tool.idname if tool is not None else "builtin.brush"

    def put_back():
        for space, image in shown:
            try:
                if space.image != image:
                    space.image = image   # RNA's setter pins a UV Editor (ED_space_image_set with automatic=false):
                    space.use_image_pin = False   # it follows the active face's image again, as before Make.
            except ReferenceError:   # Its area closed meanwhile: nothing to show it in.
                pass
        if shading is not None and shading.color_type != colour:
            shading.color_type = colour
        if bpy.context.mode == "PAINT_TEXTURE":
            try:
                bpy.ops.wm.tool_set_by_id(name=tool_id, space_type="VIEW_3D")
            except RuntimeError:
                pass   # No 3D view in this context: the mode's tool stays as it is.
    return put_back


def unregister():
    for handlers, fn in _HANDLERS:
        if fn in handlers:
            handlers.remove(fn)
    _leaving.clear()
