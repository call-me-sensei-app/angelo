# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How the UV inspection overlay is reached (doc/angelo/uv_inspect.rst).

The overlay is native: the UV editor's ``SpaceUVEditor.show_inspect`` and its settings, drawn by the overlay engine
(``overlay_uv_inspect.hh``) from ``ed::uv_inspect``'s analysis, with Select Inspected (``uv.inspect_select``) and the
counts on the same RNA struct. This module only adds the ways to reach it: ``angelo.uv_inspect`` turns it on in a UV
editor of the window (the largest one), or switches to the UV Editing workspace (leaving Director for Manual mode
first, as its mode menu does, and switching only once that has finished) and turns it on there, and the chat bar's
+ menu row under Inspect runs it.

Scripts and the agent read the counts with ``bpy_extras.uv_inspect.inspect`` (no editor needed).
"""

import bpy
from bpy.types import Operator

from .display_text import Text, shown
from .ui_text import n_, rpt_

TITLE = n_("UV Inspection")   # The feature's name, as its operator spells it.
MENU_WHY = n_("Mark overlapping, too-close, flipped and out-of-bounds UVs in the UV editor, with counts")
GLYPH = "uv_inspect"
UV_EDITING = "UV Editing"   # i18n: data, Blender's workspace of that name (from its startup file)
SWITCH_POLL, SWITCH_TRIES = 0.05, 300   # How often and how long (15 s) to wait for Manual mode, its dock and the switch.
UV_EDITOR_MISSING = n_("UV Inspection could not open a UV editor: open one and run UV Inspection again")


def uv_editor_spaces(window):
    """The window's UV editors (Image Editors in UV mode), largest first."""
    from . import live_windows
    areas = [area for area in live_windows.areas(window)
             if area.type == 'IMAGE_EDITOR' and area.spaces.active.mode == 'UV']
    areas.sort(key=lambda area: area.width * area.height, reverse=True)
    return [area.spaces.active for area in areas]


def turn_on(space):
    space.uv_editor.show_inspect = True
    space.overlay.show_overlays = True


class ANGELO_OT_uv_inspect(Operator):
    bl_idname = "angelo.uv_inspect"
    bl_label = TITLE
    bl_description = ("Mark faces whose UVs overlap, sit closer to another island than the padding, are mirrored or "
                      "leave their tile, in the UV editor (the UV Editing workspace when none is open)")
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return context.window is not None

    def execute(self, context):
        window = context.window
        spaces = uv_editor_spaces(window)
        if spaces:
            turn_on(spaces[0])
            return {'FINISHED'}
        workspace = bpy.data.workspaces.get(UV_EDITING)
        if workspace is None:
            self.report({'WARNING'}, rpt_("Open a UV Editor to inspect UVs"))
            return {'CANCELLED'}
        from . import director, live_windows
        if director.is_director(window):
            # Director keeps its own workspace: leave it the way its mode menu does (without changing the startup
            # preference), then open UV Editing once its restore has finished.
            try:
                director.request_mode(window, "MANUAL", persist=False)
            except (RuntimeError, ValueError) as error:
                reason = error.args[0] if error.args else None
                self.report({'WARNING'}, shown(reason) if isinstance(reason, Text) else
                            rpt_("Leave Director Mode to inspect UVs"))
                return {'CANCELLED'}
        pointer = window.session_uid
        bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(pointer),
                                                      open_uv_editing(workspace.name)), first_interval=SWITCH_POLL)
        return {'FINISHED'}


def open_uv_editing(workspace_name, tries=SWITCH_TRIES):
    """A timer step for ``live_windows.deferred``: once no layout change is running (``layout_after.busy``:
    Director's restore, and the chat dock it may start for the Manual workspace, both finish on later events and
    read the window's areas until they do), it asks for the workspace once, then waits for its UV editor and turns
    the inspection on there. A gone window ends it; a switch that never shows a UV editor within ``tries`` steps
    says so in the chat instead of stopping silently."""
    asked = False

    def step(window):
        nonlocal tries, asked
        if window is None:
            return None
        from . import director, layout_after
        if not layout_after.busy() and not director.is_director(window):
            if not asked:
                target = bpy.data.workspaces.get(workspace_name)
                if target is None:
                    return failed()
                window.workspace = target
                asked = True
            elif window.workspace.name == workspace_name:
                spaces = uv_editor_spaces(window)
                if spaces:
                    turn_on(spaces[0])
                    return None
        tries -= 1
        return SWITCH_POLL if tries > 0 else failed()
    return step


def failed():
    """Tell the person the UV Editing workspace did not open with a UV editor (a timer has no operator report)."""
    from . import ui
    from .ui_text import notice
    ui.get_controller().emit("message", {"role": "error", **notice(UV_EDITOR_MISSING)})
    return None


CLASSES = (ANGELO_OT_uv_inspect,)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "uv_inspect", TITLE, MENU_WHY, glyph=GLYPH, order=49, section=n_("Inspect"),
        operator=ANGELO_OT_uv_inspect.bl_idname, owner="uv_inspect", opens=("done", "window")))


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("uv_inspect")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
