# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Launch viewport admission and the Edit Bevels card's opening Edit Mode session."""

from contextlib import contextmanager

from . import live_windows
from .bevel_edit_revision import hooks_at_rest, identity
from .detail_insert_users import _collection_parents
from .live_target import Gone, SceneAttribute, ViewLayerAttribute, WindowAttribute
from .ui_text import n_

STALE = n_("Edit Bevels closed because the object or its mesh changed")
NO_VIEW = n_("Open Edit Bevels in a 3D viewport.")
HIDDEN_VIEW = n_("The object is hidden in the viewport where Edit Bevels opened.")
UNSUPPORTED_VIEW = n_("Use Solid shading or an EEVEE viewport to preview bevel changes.")
UNSUPPORTED_MODIFIERS = n_("Apply or disable viewport modifiers before previewing bevel changes.")
SHARED_MESH = n_("Make this mesh single-user before previewing bevel changes.")
INSTANCED_MESH = n_("Edit Bevels cannot preview this mesh and the objects that use it as a geometry source.")


def launch_area(context):
    shown = live_windows.areas(context.window)
    if context.area is not None and context.area.type == 'VIEW_3D':
        return context.area if context.area in shown else None
    return max((area for area in shown if area.type == 'VIEW_3D'),
               key=lambda area: area.width * area.height, default=None)


class LaunchView:
    window = WindowAttribute()
    scene = SceneAttribute()
    layer = ViewLayerAttribute()

    def __init__(self, context, area, scope):
        # The launch's one scene, its view layer and active object (card_scene.resolve), never the window's own.
        self.window, self.scene, self.layer = context.window, scope.scene, scope.view_layer()
        self.area_pointer = area.session_uid
        self.space_key = area.spaces.active.session_uid   # This editor (Space.session_uid), wherever it is shown.
        obj = scope.active()
        self.object_identity = identity(obj)
        self.mesh_identity = identity(obj.data) if obj is not None else None
        self.mode = obj.mode if obj is not None else None

    def target_area(self, window):
        if window != self.window or window is None:
            return None
        if window.scene != self.scene or window.view_layer != self.layer:
            return None
        return next((area for area in live_windows.areas(window) if area.session_uid == self.area_pointer and
                     area.type == 'VIEW_3D' and area.spaces.active.session_uid == self.space_key), None)

    def matches(self, window, area):
        return area is not None and area == self.target_area(window)

    def opening_object(self):
        layer = self.layer
        obj = layer.objects.active if layer is not None else None
        if (identity(obj) != self.object_identity or (obj is not None and
                (identity(obj.data) != self.mesh_identity or obj.mode != self.mode))):
            raise Gone(STALE)
        return obj

    @contextmanager
    def override(self, **kwargs):
        import bpy

        window = self.window
        area = self.target_area(window)
        region = next((reg for reg in area.regions if reg.type == 'WINDOW'), None) if area else None
        if region is None:
            raise Gone(STALE)
        # A window override resets the scene: pair the scene and view layer in a nested override.
        with bpy.context.temp_override(window=window, area=area, region=region, blend_data=bpy.data):
            with bpy.context.temp_override(scene=self.scene, view_layer=self.layer, **kwargs):
                yield

    def shading_available(self):
        area = self.target_area(self.window)
        if area is None:
            return False
        shading = area.spaces.active.shading.type
        engine = self.scene.render.engine
        return (shading == 'SOLID' or (shading == 'RENDERED' and engine in {'BLENDER_EEVEE', 'BLENDER_WORKBENCH'}) or
                (shading == 'MATERIAL' and engine in {'BLENDER_EEVEE', 'BLENDER_WORKBENCH', 'CYCLES'}))

    def visible(self, obj):
        area = self.target_area(self.window)
        return area is not None and obj.visible_get(view_layer=self.layer, viewport=area.spaces.active)


def editable_mesh(obj):
    return obj.is_editable and obj.data.is_editable and obj.data.override_library is None


def view_space(area):
    return area.spaces.active if area is not None and area.type == 'VIEW_3D' else None


def report(launch, message, title):
    import bpy

    window = launch.window if launch is not None else bpy.context.window
    if window is None or window.screen is None:
        window = live_windows.first(bpy.context.window_manager)
    if not bpy.app.background and window is not None:
        try:
            with bpy.context.temp_override(window=window, area=None, region=None):
                bpy.context.window_manager.popup_menu(lambda menu, _: menu.layout.label(text=message),
                                                      title=title, icon='ERROR')
            return
        except (ReferenceError, RuntimeError, TypeError):
            pass
    print(message)


def set_mode(obj, mode):
    import bpy

    try:
        with bpy.context.temp_override(active_object=obj, object=obj):
            bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode=mode)
        return obj.mode == mode
    except (ReferenceError, RuntimeError):
        return False


@contextmanager
def _mode_context(scene, layer, window, area=None):
    import bpy

    region = next((region for region in area.regions if region.type == 'WINDOW'), None) if area else None
    # Setting a window clears the scene override. Pair the scene and view layer inside it.
    with bpy.context.temp_override(window=window, area=area, region=region, blend_data=bpy.data):
        with bpy.context.temp_override(scene=scene, view_layer=layer):
            yield


def _mode_views(scene, layer, launch, fallback):
    import bpy

    window = launch.window if launch is not None else bpy.context.window
    origin = launch.target_area(window) if launch is not None else bpy.context.area
    if view_space(origin) is not None:
        yield window, origin
    if fallback:
        windows = live_windows.windows(bpy.context.window_manager)
        for candidate in windows:
            if candidate.scene == scene and candidate.view_layer == layer:
                for area in live_windows.areas(candidate):
                    if area != origin and view_space(area) is not None:
                        yield candidate, area
        if windows:
            yield next((w for w in windows if w.scene == scene and w.view_layer == layer), windows[0]), None
    elif launch is None:
        yield window, None


class EditSession:
    """The original Edit Mode objects and mesh IDs, independent of the launch area."""

    def __init__(self, obj, layer):
        import bmesh

        self.participants = self._editing(layer)
        self.uv_sync = bmesh.from_edit_mesh(obj.data).uv_select_sync_valid

    @staticmethod
    def _editing(layer):
        return frozenset((identity(obj), identity(obj.data)) for obj in layer.objects
                         if obj.type == 'MESH' and obj.mode == 'EDIT')

    def matches_selection(self, obj, layer, viewport):
        # The native operator enters the active base first, then the selected visible bases in layer order.
        # Only the first base for a shared mesh enters Edit Mode.
        participants = {}
        for candidate in (obj, *layer.objects):
            if (candidate.type == 'MESH' and (candidate == obj or candidate.select_get(view_layer=layer)) and
                    editable_mesh(candidate) and candidate.visible_get(view_layer=layer, viewport=viewport)):
                participants.setdefault(identity(candidate.data), identity(candidate))
        return frozenset((ob, mesh) for mesh, ob in participants.items()) == self.participants

    def adopt(self, obj, layer, select_mode):
        """The opening participants re-entered Edit Mode outside the card (Tab in another viewport): keep that
        session, with the opening synced UV selection when the selection mode is still the opening one."""
        import bmesh
        import bpy

        if obj.mode != 'EDIT' or self._editing(layer) != self.participants:
            return False
        if self.uv_sync and tuple(bpy.context.scene.tool_settings.mesh_select_mode) == select_mode:
            bmesh.from_edit_mesh(obj.data).uv_select_sync_valid = True
        return True

    def restore(self, obj, scene, layer, launch, select_mode, *, fallback=False):
        if obj is None or scene is None or layer is None:
            return False
        for window, area in _mode_views(scene, layer, launch, fallback):
            try:
                with _mode_context(scene, layer, window, area):
                    viewport = view_space(area)
                    if layer.objects.active != obj or not obj.visible_get(view_layer=layer, viewport=viewport):
                        continue
                    if obj.mode == 'EDIT':
                        return self._editing(layer) == self.participants
                    if obj.mode != 'OBJECT' or not self.matches_selection(obj, layer, viewport):
                        continue
                    if not set_mode(obj, 'EDIT'):
                        return False
                    if layer.objects.active != obj or self._editing(layer) != self.participants:
                        if layer.objects.active == obj:
                            set_mode(obj, 'OBJECT')
                        return False
                    if self.uv_sync and tuple(scene.tool_settings.mesh_select_mode) == select_mode:
                        import bmesh

                        bmesh.from_edit_mesh(obj.data).uv_select_sync_valid = True
                    return True
            except (ReferenceError, RuntimeError, TypeError, ValueError):
                return False
        return False


def leave_mesh_edit_mode(mesh, scene, layer):
    """Release an Edit BMesh created during commit before restoring the validated Mesh ID."""
    import bpy

    if not mesh.is_editmode:
        return True
    windows = live_windows.windows(bpy.context.window_manager)
    if not windows and not bpy.app.background:
        return False
    # The opening layer may have lost the object or the window. Find the real edit owner of this mesh.
    layers = [(scene, layer)] if scene is not None and layer is not None else []
    layers.extend((owner, candidate) for owner in bpy.data.scenes for candidate in owner.view_layers
                  if candidate != layer)
    for owner, candidate in layers:
        edit_obj = next((obj for obj in candidate.objects if obj.mode == 'EDIT' and obj.data == mesh), None)
        if edit_obj is None:
            continue
        window = next((w for w in windows if w.scene == owner and w.view_layer == candidate),
                      next(iter(windows), None))
        with _mode_context(owner, candidate, window):
            active = candidate.objects.active
            if active is not None and active.type == 'MESH' and active.mode == 'EDIT':
                set_mode(active, 'OBJECT')
            else:
                # The toggle uses the layer's actual active base. A context member alone cannot choose it.
                candidate.objects.active = edit_obj
                try:
                    set_mode(edit_obj, 'OBJECT')
                finally:
                    if candidate.objects.active == edit_obj:
                        candidate.objects.active = active
        return not mesh.is_editmode
    return False


def preview_refusal(obj, launch):
    import bpy

    if not launch.shading_available() or obj.display_type in {'WIRE', 'BOUNDS'}:
        return UNSUPPORTED_VIEW
    if obj.data.users - int(obj.data.use_fake_user) != 1:
        return SHARED_MESH
    if not hooks_at_rest(obj, render=False):   # The card shows the viewport: render-only modifiers don't matter.
        return UNSUPPORTED_MODIFIERS
    if obj.is_instancer or (obj.parent is not None and obj.parent.instance_type in {'VERTS', 'FACES'}):
        return INSTANCED_MESH
    collections, _parents = _collection_parents(bpy.data, set(obj.users_collection))
    for used, users in bpy.data.user_map(subset={obj, *collections}).items():
        if any(_geometry_user(owner, obj, used) for owner in users):
            return INSTANCED_MESH
    return ""


def _geometry_user(owner, obj, used):
    import bpy

    if isinstance(owner, bpy.types.GeometryNodeTree):
        return True
    if not isinstance(owner, bpy.types.Object):
        return False
    if used != obj:
        return owner.instance_collection == used and owner.instance_type == 'COLLECTION'
    # A child uses the object's transform, or vertex indices the native bevel operator protects.
    return owner != obj and not (owner.parent == obj and owner.user_of_id(obj) == 1)
