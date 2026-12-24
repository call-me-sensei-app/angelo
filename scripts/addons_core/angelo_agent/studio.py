# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio (the console's angelo_genai editor), rendered with Blender's native GPU.

The library belongs to the app, not to a chat or .blend file. Create/Folders/Grid
occupy separate columns; collapsing Create never overlays the Blender viewport.
Only explicit Generate and Enhance confirmations can incur provider usage.
In a right-to-left language the whole editor mirrors about its region (``canvas_rtl``), as the chat does."""

import queue
from pathlib import Path

import bpy
import gpu

from . import card_kit as kit, chat_view as canvas, live_windows, studio_views, ui_tokens as tokens, edit_tool_hold
from . import grant_gestures, studio_workflow_ops, studio_workflow_run as workflow_run, studio_workflows as workflows
from . import scissor_rect
from .studio_state import (StudioLibrary, model_options, studio_layout, setup_text, top_row, FOLDER_ROWS,
                           OPTION_LABELS)
from .studio_generation import StudioJobs
from .provider_registry import PROVIDER_NAMES, SPECS
from .references import ReferenceStore, MIME
from .studio_previews import release_preview
from . import studio_notice
from .display_text import describe_error
from .ui_text import iface_, n_

language_id = "angelo_genai"
# Every colour is a shared design token (doc/angelo/studio_entry_points.rst, "Visual language"; the maintainer, 10-20:
# Media Studio wears the same palette as every route into it), read where it is drawn, so Studio follows the theme
# (ui_tokens.themed). Its own names forward to the roles for the modules that still read them from here.
TOKEN_NAMES = {"BG": "CARD", "PANEL": "PANEL", "FIELD": "CARD", "LINE": "LINE", "HOVER": "PANEL_HOVER",
               "ACCENT": "TEAL", "ACCENT_HOVER": "TEAL_HOVER", "ACCENT_PRESSED": "TEAL_PRESSED", "ACCENT_TEXT": "INK",
               "FOCUS": "FOCUS", "SELECTED": "TEAL_SOFT", "TEXT": "TEXT", "MUTED": "MUTED", "GREEN": "SUCCESS",
               "SCRIM": "SCRIM", "ERROR": "DANGER"}
__getattr__ = tokens.forward(TOKEN_NAMES, __name__)
POPUP_ROW = 43  # A popover entry's pitch, in pixels.

_views, _modals, _textures = {}, set(), {}
_handler, _image_shader = None, None
_library, _jobs, _references = None, None, None
_enabled = False
_input_generation = 0
_enhancement_events = queue.Queue()
_enhancements = {}
_enhancement_connections = {}
_enum_cache = {}
last_error = None
draw_count = 0


def is_studio(area):
    return bool(area and area.type == 'CONSOLE' and area.spaces.active.language == language_id)


def library():
    global _library, _jobs, _references
    if _library is None:
        _library = StudioLibrary()
        _jobs = StudioJobs(_library)
        import uuid
        _references = ReferenceStore(_library.directory, str(uuid.uuid4()), image_limit=20 * 1024 * 1024)
    return _library


def view(area):
    return studio_views.view(_views, area, is_studio)   # A Studio window's state follows the window.


def options(state):
    from . import ui
    return model_options(state["kind"], ui.generation_connections(), ui.generation_health())


def selected(state):
    entries = options(state)
    identity = state["models"].get(state["kind"])
    if identity:
        # An unavailable/removed selected account never silently falls back.
        found = next((m for m in entries if (m["connection"], m["id"]) == tuple(identity)), None)
        if found:
            return found
        return {"id": identity[1], "name": n_("Reconnect selected model"), "connection": identity[0], "ready": False,
                "mode": "", "account": n_("Open AI Providers"), "verified": False}
    return next((m for m in entries if m["ready"]), entries[0] if entries else None)


def redraw():
    for _window, area in live_windows.window_areas(bpy.context.window_manager):
        if is_studio(area):
            area.tag_redraw()


def connection_in_use(identity):
    return bool((_jobs and any(_library.assets.get(a, {}).get("connection") == identity for a in _jobs.active))
                or identity in _enhancement_connections.values())


def setup_area(window, area):
    """A person turns ``area`` into Media Studio (the editor-type menu): refused while a Blender tool is active, as
    changing the editor under it would."""
    from .input_policy import interaction_active
    if interaction_active(window):
        raise RuntimeError(n_("Finish or cancel the active tool before opening Media Studio"))
    from .editor_types import select_console
    select_console(window, area, generative=True)
    prepare_area(window, area)


def prepare_area(window, area):
    """Seed and bind an area that already is Media Studio (no editor change): safe whatever modal runs."""
    area.spaces.active.prompt = ""
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if region:
        # Console banners every draw while scrollback is empty; seeding both buffers once keeps field focus.
        with bpy.context.temp_override(window=window, area=area, region=region):
            if not area.spaces.active.history:
                bpy.ops.console.history_append(text="", current_character=0, remove_duplicates=False)
            if not area.spaces.active.scrollback:
                bpy.ops.console.scrollback_append(text=iface_("Media Studio · images and 3D models"), type='INFO')
    library()
    view(area)
    ensure_input(window, area)
    area.tag_redraw()


def banner(context):
    """Blender's console banner, on a Media Studio area's first draw: its tab or window shown at any time, with the
    startup splash, setup card or welcome open too. The area already is Media Studio, so it is prepared without the
    refusal a person's editor switch gets (that raised from a draw at startup: 1.0.5, "Finish or cancel the active
    Blender tool"), and nothing here ever raises out of the operator."""
    try:
        prepare_area(context.window, context.area)
    except Exception as error:   # noqa: BLE001 - the next draw calls the banner again; one line, no traceback.
        print("Angelo: Media Studio's area will be prepared on its next draw:", error)
        return {'CANCELLED'}
    return {'FINISHED'}


def execute(context, is_interactive=False):
    return {'CANCELLED'}  # Enter edits the prompt; generation is explicit.


def autocomplete(context):
    return {'CANCELLED'}


def copy_as_script(context):
    return {'CANCELLED'}


@scissor_rect.hosted   # All of the callback: Blender's scissor and masks as found, put back (P1-11).
def draw():
    global last_error, draw_count
    with tokens.themed():   # Studio follows the interface theme (ui_kit.rst, "Light and dark").
        area, region = bpy.context.area, bpy.context.region
        if not _enabled or not is_studio(area) or region.type != 'WINDOW': return
        from . import canvas_rtl
        scale = canvas.ui_scale()
        prev_scale, canvas._scale = canvas._scale, scale
        gpu.matrix.push(); gpu.matrix.scale((scale, scale))
        try:
            state = view(area)
            width, height = region.width / scale, region.height / scale
            canvas_rtl.begin(width)   # Mirrored in a right-to-left language; ``end`` in ``finally``.
            state["scale"], state["mirror"] = scale, canvas_rtl.axis()   # Input maps the pointer back with them.
            if width < 300 or height < 150:
                canvas.shape(0, 0, width, height, tokens.CARD)
                canvas.text(iface_("Media Studio · widen this editor"), 12, max(10, height - 24), 11, tokens.TEXT)
                state.update(hits=[], popup_hits=[], geometry={}, covers=[], field_focus=None, focus=None)
                state.pop("popover", None), state.pop("asset_press", None)   # Nothing drawn takes input.
                consent_regions(area, region, state)   # No control drawn: none for C to ticket.
                return
            if state["collapsed"] is None: state["collapsed"] = width < 740
            state["hits"], state["fields"], state["covers"] = [], {}, []
            notice = studio_notice.measure(state, width, height)   # Kept clear below the columns (studio_notice).
            state["geometry"] = studio_layout(width, height, state["collapsed"], studio_notice.reserved(notice))
            gpu.state.blend_set('ALPHA')
            canvas.shape(0, 0, width, height, tokens.CARD)
            # Measured in the interface language, left to right (a translation widens its tab, never cuts it).
            tabs = [(kind, iface_(label)) for kind, label in TABS]
            create = iface_("Create") if state["collapsed"] else iface_("Hide Create")
            placed, end = top_row([(label, False, minimum, 8) for (_kind, label), minimum in zip(tabs, TAB_MINIMUMS)]
                                  + [(create, bool(state["collapsed"]), 112, 14)], canvas.measure)
            for (kind, label), (x, w) in zip(tabs, placed):
                button(state, (x, height - 45, w, 32), label, "tab", kind, active=state["kind"] == kind, primary=state["kind"] == kind)
            x, w = placed[-1]
            button(state, (x, height - 45, w, 32), create, "collapse", icon="plus" if state["collapsed"] else None)
            state["tabs_end"] = end + 8
            top_row_end(state, width, height)
            workflow = state["kind"] == "WORKFLOW"   # Media Studio's Workflows tab (studio_workflows) draws its own columns.
            for name, function in (("create", workflows.card if workflow else create_panel),
                                   ("folders", workflows.runs if workflow else folder_panel),
                                   ("assets", workflows.board if workflow else asset_grid)):
                rect = state["geometry"][name]
                if rect[2] > 0 and rect[3] > 0: function(state, rect)
            if notice: studio_notice.draw(state, width, notice, hit)   # Wrapped whole; a cover over hits beneath.
            popup(state, width, height)
            expanded_prompt(state, width, height)
            focus_ring(state)   # The keyboard's ring, over everything drawn (studio_draw).
            consent_regions(area, region, state)   # Then every control as C's regions (the popover's if open).
            gpu.state.blend_set('NONE')
            draw_count += 1
        except Exception as error:
            last_error = str(error)
            print("Angelo Media Studio draw:", error)
            gpu.state.blend_set('NONE')
        finally:
            canvas_rtl.end()
            gpu.matrix.pop(); canvas._scale = prev_scale


def consent_regions(area, region, state):
    """Tell C where Studio draws its controls now (``studio.<action>``): the person's press on one mints its ticket and
    the click runs in that scope (``studio_input.activate``); Generate, Enhance and a workflow's run, check and fit."""
    from . import canvas_focus, grant_guard   # Focus: the keyboard's control, else the field typed in (its Return).
    hits = ([(rect, "popup", value) for rect, value in state.get("popup_hits", [])] if state.get("popover")
            else state.get("hits", []))
    focus = canvas_focus.reported_focus(state) or (state.get("field_focus") and ("focus", state["field_focus"]))
    grant_guard.canvas_regions(bpy.context.window, region, "studio:%d" % area.session_uid, hits,
                               state.get("scale") or canvas.ui_scale(), state.get("mirror") is not None,
                               prefix="studio.", focus=focus)


# Media Studio's Asset Browser library row (studio_draw.library_rows): action -> operator.
LIBRARY_ACTIONS = {"library_off": "studio_library_off", "library_on": "studio_library_on",
                   "library_free": "studio_library_free"}

# Studio's top row: actions there are never clipped to the Create column (studio_draw.create_panel).
TOP_ROW_ACTIONS = frozenset({"tab", "collapse", "to_flow"})
TABS = (("IMAGE", n_("Image")), ("3D", n_("3D")), ("VIDEO", n_("Video")), ("WORKFLOW", n_("Workflows")))
TAB_MINIMUMS = (95, 73, 82, 116)   # The English widths: a longer translation only widens a tab.


def top_row_end(state, width, height):
    """The right end of Studio's top row: "Turn into a flow" (Part A's ``studio_to_flow.draw_pill(state, width,
    height, canvas=canvas)``; its action "to_flow" is handled in ``click``), else the muted "Local media library" label.
    The one hook for that pill."""
    try:
        from . import studio_to_flow
    except ImportError:
        studio_to_flow = None
    if studio_to_flow is not None and not studio_to_flow.converts(state["kind"]):
        return   # Workflows (a run already is a flow) and Video (no flow step): no pill that could only fail.
    if studio_to_flow is None and state["kind"] == "WORKFLOW":
        return   # Without the module, the label: never on Workflows (Open in Generation Flow is on its card).
    if studio_to_flow is not None:
        # Drawn only where it clears the tabs and Create on its left (a narrow Studio shows the tabs whole).
        if width - studio_to_flow.pill_width(lambda text, size: canvas.measure(text, size)) - 14 >= state.get("tabs_end", width):
            studio_to_flow.draw_pill(state, width, height, canvas=canvas)   # Its pill draws with the canvas's primitives.
    elif width > 600:
        canvas.text(iface_("Local media library"), width - 144, height - 34, 11, tokens.MUTED)


def open_popup(state, action, anchor):
    entries, title = [], ""
    if action == "model":
        from . import model_routes
        title = n_("Select model")
        current = selected(state)
        for model in options(state):
            entries.append({"label": model["name"], "description": model_routes.picker_description(model, state),
                "value": (model["connection"], model["id"]), "selected": bool(current and (current["connection"], current["id"]) == (model["connection"], model["id"]))})
    elif action == "folder_picker":
        title = n_("Folders")
        entries = [{"label": name, "value": identity, "selected": state["folder"] == identity, "ui": identity in {"ALL", "UNFILED"}}
            for identity, name in list(FOLDER_ROWS) + [(r["id"], r["name"]) for r in library().folders.values()]]
        status, actions = library_rows()   # The narrow layout has no Folders column: its library row is here.
        entries += [{"label": iface_("Asset Browser: {action} ({status})", action=text, status=status), "value": action}
                    for text, action in actions]
    else:
        title = n_("Quality") if action == "quality" else n_("Background")
        choices = ("auto", "low", "medium", "high", "xhigh", "max") if action == "quality" else ("auto", "opaque", "transparent")
        entries = [{"label": OPTION_LABELS[c], "value": c, "selected": state[action] == c, "ui": True} for c in choices]
    state["popover"] = {"action": action, "kind": state["kind"], "title": title, "entries": entries, "anchor": (anchor[0], anchor[1] + anchor[3]), "scroll": 0}


def select_tab(state, kind):
    """Show Studio's ``kind`` tab: its own click, and an opener's (studio_toggle), which never reaches a grant."""
    for key in ("popover", "popup_rect", "popup_hover"):
        state.pop(key, None)
    state.update(kind=kind, create_scroll=0, grid_scroll=0, field_focus=None, selection=None, popup_hits=[])


def click(context, state, action, value, rect):
    from . import studio_provider_ui, studio_video_ui
    if action.startswith("wf_"):
        workflow_run.click(context, state, action, value, rect)
    elif action.startswith("video_"):
        studio_video_ui.click(context, state, action, value, rect)
    elif action.startswith("sp_"):
        studio_provider_ui.click(context, state, action, value, rect)
    elif action == "tab":
        select_tab(state, value)
    elif action == "collapse":
        state["collapsed"] = not state["collapsed"]
        state["field_focus"] = None
    elif action == "focus":
        state.update(field_focus=value, caret=len(state[value]), selection=None)
    elif action in {"model", "quality", "background", "folder_picker"}:
        state["field_focus"] = None
        open_popup(state, action, rect)
    elif action in {"aspect", "resolution"}:
        state[action] = value
    elif action == "texture":
        state["texture"] = not state["texture"]
    elif action == "folder":
        state.update(folder=value, grid_scroll=0)
    elif action in LIBRARY_ACTIONS:
        state["field_focus"] = None
        getattr(bpy.ops.angelo, LIBRARY_ACTIONS[action])('INVOKE_DEFAULT')
    elif action == "settings":
        bpy.ops.angelo.settings('INVOKE_DEFAULT')
    elif action == "refresh":
        library().reload()
    elif action in {"reference", "import"}:
        bpy.ops.angelo.studio_files('INVOKE_DEFAULT', purpose="REFERENCE" if action == "reference" else "IMPORT", area_pointer=str(context.area.session_uid))
    elif action == "url":
        bpy.ops.angelo.studio_url('INVOKE_DEFAULT', area_pointer=str(context.area.session_uid))
    elif action == "remove_reference":
        state["references"] = [r for r in state["references"] if r["id"] != value]
    elif action == "folder_new":
        bpy.ops.angelo.studio_folder('INVOKE_DEFAULT', area_pointer=str(context.area.session_uid))
    elif action == "generate":
        bpy.ops.angelo.studio_generate('INVOKE_DEFAULT', area_pointer=str(context.area.session_uid))
    elif action == "enhance":
        bpy.ops.angelo.studio_enhance('INVOKE_DEFAULT', area_pointer=str(context.area.session_uid))
    elif action == "expand":
        bpy.ops.angelo.studio_prompt('INVOKE_DEFAULT', area_pointer=str(context.area.session_uid), prompt=state["prompt"])
    elif action == "review_enhance":
        bpy.ops.angelo.studio_prompt('INVOKE_DEFAULT', area_pointer=str(context.area.session_uid), prompt=state["enhanced"], enhanced=True)
    elif action == "discard_enhance":
        state["enhanced"] = None
    elif action == "undo_enhance":
        state["prompt"] = state.pop("original_prompt")
    elif action == "prompt_apply":
        if state["prompt_dialog"].get("enhanced"):
            state["original_prompt"] = state["prompt"]
            state["enhanced"] = None
        state["prompt"] = state["expanded_prompt"]
        state.pop("prompt_dialog", None)
        state["field_focus"] = None
    elif action == "prompt_cancel":
        state.pop("prompt_dialog", None)
        state["field_focus"] = None
    elif action == "asset":
        bpy.ops.angelo.studio_asset('INVOKE_DEFAULT', asset_id=value, area_pointer=str(context.area.session_uid))
    elif action == "to_flow":
        from . import studio_to_flow
        studio_to_flow.turn_into_flow(context, state)
    elif action == "clear_notice":
        state["notice"] = ""
    redraw()


def attach(state, paths):
    if state["kind"] == "WORKFLOW":
        return workflow_run.attach(state, paths)
    if any(Path(p).suffix.lower() not in MIME for p in paths):
        raise ValueError(n_("Media Studio references must be PNG, JPEG or WebP images"))
    if state["kind"] == "VIDEO" and not state["references"]:
        from . import studio_video_ui   # A dropped image is a frame (studio_video_ui.drop says which).
        return studio_video_ui.drop(state, paths)
    state["references"].extend(_references.import_images(paths, state["references"]))
    state["notice"] = n_("References added. Images are sent only when you confirm Generate.")


def defer_drop(window, area):
    line = area.spaces.active.history[-1] if area.spaces.active.history else None
    before = line.body if line else ""
    pointer, wp = area.session_uid, window.session_uid

    def finish(current_window):   # The live window (live_windows.deferred waits while it is between screens), or None.
        target = next((a for a in live_windows.areas(current_window) if a.session_uid == pointer and is_studio(a)), None)
        if not target or not target.spaces.active.history:
            return None
        history = target.spaces.active.history[-1]
        inserted = history.body[len(before):]
        history.body = before
        if inserted.startswith('"') and inserted.endswith('"'):
            try:
                attach(view(target), [inserted[1:-1]])
            except (OSError, ValueError) as error:
                view(target)["notice"] = describe_error(error)
        redraw()
        return None
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(wp), finish), first_interval=.03)


def cancel_requests():
    """Before a file loads (``studio_views.on_load``): AI Enhance requests in flight stop, and a reply already sent is
    dropped by the pump, so nothing from the file going away lands in the next one."""
    for cancel in _enhancements.values():
        cancel.set()
    _enhancements.clear()
    _enhancement_connections.clear()


@edit_tool_hold.ticked   # Its views, input and redraws keep moving; its jobs' data work waits (break-it review 3 S9).
def pump():
    if not _enabled:
        return None
    held = edit_tool_hold.running()
    if held and (not _enhancement_events.empty() or _jobs and not _jobs.events.empty()):
        edit_tool_hold.note_waiting()   # A fit's or a generation's result waits to land.
    changed = _jobs.pump() if _jobs and not held else False
    if _jobs and not held:
        from . import studio_provider_ui, studio_video, ui
        changed = studio_video.tick(_library, _jobs, ui.generation_binding) or changed
        changed = studio_provider_ui.tick(_views, _library) or changed
    while not held and not _enhancement_events.empty():   # A fit writes a node group and an Undo step: it waits.
        pointer, result = _enhancement_events.get_nowait()
        if _enhancements.pop(pointer, None) is None:
            continue   # Cancelled (a file load or unregister): it answers to nothing shown now.
        _enhancement_connections.pop(pointer, None)
        grant_gestures.landed()   # A fit writes a node group; a check's result changes its area.
        state = _views.get(int(pointer))
        changed = studio_workflow_ops.keep_fit(state, result.pop("workflow_fit", None)) or bool(state) or changed  # A fit is kept even with no view.
        if state:
            state.update(result, enhancing=False)
    has_studio = False
    for window, area in live_windows.window_areas(bpy.context.window_manager):
        if is_studio(area):
            has_studio = True; view(area); ensure_input(window, area)
    studio_views.track(_views, {int(p) for p in _enhancements if str(p).isdigit()})   # Closed windows', freed areas' states go.
    if changed:
        redraw()
    return .1 if (changed or has_studio or _enhancements or (_jobs and (_jobs.active or not _jobs.events.empty()))) else 1.0


# The split modules (their 500-line limit): imported last, as they import what is defined above. Every name
# stays reachable as ``studio.<name>``.
from .studio_draw import (  # noqa: E402,F401
    asset_grid, button, create_panel, expanded_prompt, field, focus_ring, folder_panel, heading, hit, label, library_rows,
    paragraph, popup, thumbnail)
from .studio_input import (  # noqa: E402,F401
    ANGELO_OT_studio_input, ensure_input, point_to_caret, state_for)
from .studio_ops import (  # noqa: E402,F401
    ANGELO_FH_studio, ANGELO_OT_studio_enhance, ANGELO_OT_studio_files, ANGELO_OT_studio_folder,
    ANGELO_OT_studio_generate, ANGELO_OT_studio_prompt, ANGELO_OT_studio_url, enhancement_binding)
from .studio_asset_ops import (  # noqa: E402,F401
    ANGELO_OT_enhancer_refresh, ANGELO_OT_enhancer_settings, ANGELO_OT_studio_asset,
    ANGELO_OT_studio_asset_action, ANGELO_OT_studio_export, ANGELO_OT_studio_import_3d, asset_folders,
    draw_enhancer_settings, enhancer_account_changed, enhancer_accounts, enhancer_models)
from .studio_library_ops import classes as LIBRARY_CLASSES  # noqa: E402
from .studio_video import CLASSES as VIDEO_CLASSES  # noqa: E402
from .media_drop import classes as MEDIA_CLASSES  # noqa: E402
CLASSES = (ANGELO_OT_studio_input, ANGELO_OT_studio_files, ANGELO_FH_studio, ANGELO_OT_studio_url,
           ANGELO_OT_studio_folder, ANGELO_OT_studio_prompt, ANGELO_OT_studio_generate, ANGELO_OT_studio_enhance,
           ANGELO_OT_enhancer_settings, ANGELO_OT_enhancer_refresh, ANGELO_OT_studio_asset, ANGELO_OT_studio_asset_action,
           ANGELO_OT_studio_import_3d, ANGELO_OT_studio_export) + LIBRARY_CLASSES + MEDIA_CLASSES + VIDEO_CLASSES + \
    studio_workflow_ops.CLASSES


def register():
    global _enabled, _handler, _image_shader, _input_generation
    _input_generation += 1
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    from . import media_menus, studio_item_menu
    media_menus.register()
    studio_item_menu.register()   # The grid's right-click menu (1.0.5).
    _enabled = True
    studio_views.on_load(cancel_requests)
    if not bpy.app.background:
        # Pictures are textures from gpu.texture.from_image, which hold scene-linear texels (an sRGB file is
        # decoded): back to sRGB as they are drawn, or every picture shows darker and more saturated than its file.
        _image_shader = gpu.shader.from_builtin('IMAGE_SCENE_LINEAR_TO_REC709_SRGB')
        _handler = bpy.types.SpaceConsole.draw_handler_add(draw, (), 'WINDOW', 'POST_PIXEL')
        bpy.app.timers.register(pump, first_interval=.1, persistent=True)   # A file load must not stop it.


def unregister():
    global _enabled, _handler, _library, _jobs, _references
    _enabled = False
    if bpy.app.timers.is_registered(pump):
        bpy.app.timers.unregister(pump)
    if _handler:
        bpy.types.SpaceConsole.draw_handler_remove(_handler, 'WINDOW')
        _handler = None
    if _jobs:
        _jobs.close()
    for cancel in _enhancements.values():
        cancel.set()
    _enhancements.clear()
    _enhancement_connections.clear()
    for entry in _textures.values():
        release_preview(entry, bpy.data.images)
    _textures.clear()
    from . import media_menus, studio_item_menu, studio_tile_previews
    studio_tile_previews.clear()
    studio_item_menu.unregister()
    media_menus.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    _enum_cache.clear()
    studio_views.clear(_views)
    _modals.clear()
    _library = _jobs = _references = None
