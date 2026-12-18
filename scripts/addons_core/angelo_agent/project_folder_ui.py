# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preferences and per-project folder picker operators for ``project_folder``.

Setting the default project folder or per-project override changes where Angelo saves renders and project files,
so both picker operators are guarded grants (``grant_guard.guard`` + ``grant_guard.entry``) and can only run from
the person's own click in Angelo's UI. Persistence lives in ``project_folder_store`` (C ledger + private JSON),
never trusting scene custom properties or chat JSON. Clearing an override or default narrows back to standard behavior.
"""

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, StringProperty

from . import grant_guard, project_folder, project_folder_store
from .ui_text import iface_, n_, rpt_

SET_DEFAULT = n_("Default project folder set to {folder}.")
CLEARED_DEFAULT = n_("Default project folder cleared.")
SET_PROJECT = n_("Project folder for this scene set to {folder}.")
CLEARED_PROJECT = n_("Project folder override cleared.")
INVALID_FOLDER = n_("Couldn't use that folder: {reason}")
MENU_TITLE = n_("Project save folder…")
MENU_WHY = n_("Choose where renders and exports for this project are saved")

_HANDLERS_REGISTERED = False


def _active_controller():
    """Return the active controller if already created, without creating one."""
    from . import ui
    sessions = getattr(ui, "_sessions", None)
    controllers = getattr(ui, "_controllers", None) or {}
    if sessions is not None and getattr(sessions, "active", None) in controllers:
        return controllers[sessions.active]
    return getattr(ui, "_controller", None)


def _current_blend_path():
    return str(getattr(getattr(bpy, "data", None), "filepath", "") or "")


def active_override_path(controller=None, *, blend_path=None):
    """Return the verified per-project override path from ``project_folder_store`` (never untrusted scene props)."""
    from . import ui
    ctrl = controller if controller is not None else _active_controller()
    bpath = _current_blend_path() if blend_path is None else str(blend_path or "")
    chat_id = str((getattr(ctrl, "state", None) or {}).get("id") or "")
    try:
        return project_folder_store.store(ui.state_directory()).get_override(blend_path=bpath, chat_id=chat_id)
    except Exception:  # noqa: BLE001
        return ""


def active_default_path(prefs=None):
    """Return the verified default project folder path, syncing a pre-existing Preferences value at startup."""
    from . import ui
    prefs = ui.preferences() if prefs is None else prefs
    prefs_default = str(getattr(prefs, "default_project_folder", "") or "").strip() if prefs is not None else ""
    try:
        st = project_folder_store.store(ui.state_directory())
        stored = st.get_default()
        if stored:
            return stored
        if prefs_default and st.sync_startup_default(prefs_default):
            return st.get_default()
        # If the configured drive is currently unplugged, still surface the Preferences path so
        # resolve_workspace() pauses with drive_unavailable instead of silently falling back to AppData.
        return prefs_default
    except Exception:  # noqa: BLE001
        return prefs_default


def resolve_for_controller(controller, prefs=None, excluded=()):
    """Resolve the active workspace for ``controller`` using verified ``project_folder_store`` state."""
    bpath = _current_blend_path()
    override = active_override_path(controller, blend_path=bpath)
    default_folder = active_default_path(prefs)
    return project_folder.resolve_workspace(
        blend_path=bpath,
        project_override=override,
        default_folder=default_folder,
        chat_workspace=controller.workspace,
        excluded=excluded,
    )


def _sync_write_roots(controller=None):
    try:
        from . import write_roots
        write_roots.refresh_for_studio(bpy, controller or _active_controller())
    except Exception:  # noqa: BLE001
        pass


def bind_workspace(controller, prefs=None):
    """Bind ``controller.files`` and ``controller.project_folder_resolution`` from verified store state."""
    from . import ui
    from .files import FileWorkspace
    from .private_roots import private_roots
    prefs = ui.preferences() if prefs is None else prefs
    excluded = private_roots(ui.state_directory(), ui.connection_directory(), ui.connections().records.values())
    res = resolve_for_controller(controller, prefs, excluded=excluded)
    controller.project_folder_resolution = res
    controller.files = FileWorkspace(res.root, own=controller.workspace, excluded=excluded)


def refresh_active_workspace():
    from . import ui
    for ctrl in list(getattr(ui, "_controllers", {}).values()):
        bind_workspace(ctrl)


def set_default_folder(folder):
    """Store a vetted default project folder in Preferences + C-backed store (only from the person's click)."""
    from . import private_roots, ui
    prefs = ui.preferences()
    if prefs is None:
        raise ValueError("Angelo preferences are unavailable")
    excluded = private_roots.private_roots(
        ui.state_directory(), ui.connection_directory(), ui.connections().records.values(),
    )
    resolved = project_folder.validate_chosen_folder(folder, excluded=excluded)
    st = project_folder_store.store(ui.state_directory())
    st.set_default(resolved)
    prefs.default_project_folder = str(resolved)
    project_folder.invalidate_availability_cache()
    refresh_active_workspace()
    _sync_write_roots()
    return resolved


def set_project_folder(folder, scene=None, controller=None):
    """Store a vetted per-project folder override in the consent-guarded store (only from the person's click)."""
    from . import private_roots, ui
    excluded = private_roots.private_roots(
        ui.state_directory(), ui.connection_directory(), ui.connections().records.values(),
    )
    resolved = project_folder.validate_chosen_folder(folder, excluded=excluded)
    ctrl = controller or _active_controller()
    bpath = _current_blend_path()
    chat_id = str((getattr(ctrl, "state", None) or {}).get("id") or "")
    if not bpath and not chat_id:
        ctrl = ui.get_controller()
        chat_id = str((getattr(ctrl, "state", None) or {}).get("id") or "")
    st = project_folder_store.store(ui.state_directory())
    st.set_override(resolved, blend_path=bpath, chat_id=chat_id)
    project_folder.invalidate_availability_cache()
    refresh_active_workspace()
    _sync_write_roots(ctrl)
    return resolved


class ANGELO_OT_choose_default_project_folder(bpy.types.Operator):
    bl_idname = "angelo.choose_default_project_folder"
    bl_label = "Choose Default Project Folder…"
    bl_description = ("Choose the default folder where Angelo saves renders, exports and files for new projects. "
                      "Only your own click can change this")
    grant_browse = True

    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    def consent_target(self, context):
        return None

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            folder = project_folder.normalize_chosen_directory(self.directory)
            chosen = set_default_folder(folder)
        except (ValueError, PermissionError, OSError) as err:
            self.report({'ERROR'}, rpt_(INVALID_FOLDER, reason=str(err)))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_(SET_DEFAULT, folder=str(chosen)))
        return {'FINISHED'}


class ANGELO_OT_clear_default_project_folder(bpy.types.Operator):
    bl_idname = "angelo.clear_default_project_folder"
    bl_label = "Clear Default Project Folder"
    bl_description = "Stop using a custom default project folder"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        from . import ui
        project_folder_store.store(ui.state_directory()).clear_default()
        prefs = ui.preferences()
        if prefs is not None:
            prefs.default_project_folder = ""
        project_folder.invalidate_availability_cache()
        refresh_active_workspace()
        _sync_write_roots()
        self.report({'INFO'}, rpt_(CLEARED_DEFAULT))
        return {'FINISHED'}


class ANGELO_OT_choose_project_folder(bpy.types.Operator):
    bl_idname = "angelo.choose_project_folder"
    bl_label = "Choose Project Folder…"
    bl_description = ("Override where Angelo saves renders and exports for this project. "
                      "Only your own click can change this")
    grant_browse = True

    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    def consent_target(self, context):
        return None

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            folder = project_folder.normalize_chosen_directory(self.directory)
            chosen = set_project_folder(folder, scene=getattr(context, "scene", None))
        except (ValueError, PermissionError, OSError) as err:
            self.report({'ERROR'}, rpt_(INVALID_FOLDER, reason=str(err)))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_(SET_PROJECT, folder=str(chosen)))
        return {'FINISHED'}


class ANGELO_OT_clear_project_folder(bpy.types.Operator):
    bl_idname = "angelo.clear_project_folder"
    bl_label = "Clear Project Folder Override"
    bl_description = "Use the saved .blend folder or default project folder again for this project"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        from . import ui
        ctrl = _active_controller()
        bpath = _current_blend_path()
        chat_id = str((getattr(ctrl, "state", None) or {}).get("id") or "")
        project_folder_store.store(ui.state_directory()).clear_override(blend_path=bpath, chat_id=chat_id)
        project_folder.invalidate_availability_cache()
        refresh_active_workspace()
        _sync_write_roots(ctrl)
        self.report({'INFO'}, rpt_(CLEARED_PROJECT))
        return {'FINISHED'}


@persistent
def _on_document_change(_dummy=None):
    project_folder.invalidate_availability_cache()
    refresh_active_workspace()


def register_hooks():
    """Register load/save workspace rebind handlers and the chat + menu entry."""
    global _HANDLERS_REGISTERED
    if not _HANDLERS_REGISTERED:
        for hlist in (bpy.app.handlers.load_post, bpy.app.handlers.save_post):
            if _on_document_change not in hlist:
                hlist.append(_on_document_change)
        _HANDLERS_REGISTERED = True
    try:
        from . import chat_destinations
        chat_destinations.register(chat_destinations.Feature(
            "project_folder", MENU_TITLE, MENU_WHY, glyph="folder", order=55, section=n_("Manage"),
            operator=ANGELO_OT_choose_project_folder.bl_idname, owner="project_folder_ui", opens="files",
        ))
    except Exception:  # noqa: BLE001
        pass


def unregister_hooks():
    global _HANDLERS_REGISTERED
    if _HANDLERS_REGISTERED:
        for hlist in (bpy.app.handlers.load_post, bpy.app.handlers.save_post):
            if _on_document_change in hlist:
                hlist.remove(_on_document_change)
        _HANDLERS_REGISTERED = False
    try:
        from . import chat_destinations
        chat_destinations.unregister("project_folder")
    except Exception:  # noqa: BLE001
        pass


def draw_preferences(layout, prefs):
    """Fallback Preferences controls for default project folder and per-project override (browse-only)."""
    box = layout.box()
    box.label(text=iface_("Project folder"), icon='FILE_FOLDER', translate=False)
    default_path = active_default_path(prefs)
    box.label(text=iface_("Default: {folder}", folder=default_path) if default_path
              else iface_("Default: Not set (unsaved scenes use chat folder)"), translate=False)
    row = box.row(align=True)
    row.operator(ANGELO_OT_choose_default_project_folder.bl_idname, icon='FILE_FOLDER')
    if default_path:
        row.operator(ANGELO_OT_clear_default_project_folder.bl_idname, icon='X')
    override_path = active_override_path()
    box.label(text=iface_("This project: {folder}", folder=override_path) if override_path
              else iface_("This project: Using default / .blend folder"), translate=False)
    row2 = box.row(align=True)
    row2.operator(ANGELO_OT_choose_project_folder.bl_idname, icon='FILE_FOLDER')
    if override_path:
        row2.operator(ANGELO_OT_clear_project_folder.bl_idname, icon='X')


set_default_folder = grant_guard.entry(set_default_folder)
set_project_folder = grant_guard.entry(set_project_folder)
grant_guard.guard(ANGELO_OT_choose_default_project_folder)
grant_guard.guard(ANGELO_OT_choose_project_folder)

CLASSES = (
    ANGELO_OT_choose_default_project_folder,
    ANGELO_OT_clear_default_project_folder,
    ANGELO_OT_choose_project_folder,
    ANGELO_OT_clear_project_folder,
)
