# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pictures into decals: ``angelo.decal_add_images``, the Decals card's **Your Pictures** group (``Pictures``) and a
set of pictures dropped on a mesh (``place_dropped``, the photo drop card's **Use as decals**). doc/angelo/decals.rst,
"Your own pictures".

``angelo.decal_add_images`` picks one or many PNG, JPEG or OpenEXR files (or takes ``directory`` and the leaf names in
``files``, or a ``filepath``, from a script) and adds each as a decal picture of the file, named as its file; with
``use`` and ``mask`` it also keeps those as the pictures' own. Any refusal leaves the file as it was. Placing goes
through ``angelo.decal_place`` itself (``place``): the same decals, checks, reports (how many were placed, each copy
that found no surface), refusal (nothing placed is refused, and leaves nothing) and one Undo step as the library's.
"""

import os

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement

from . import decal_images, decal_preview, decal_props, decal_sources, decal_spec, live_target
from .display_text import Text
from .ui_text import iface_, n_, plural_

NAME_FILES = n_("Name one or more picture files")
CHOOSE_MESH = n_("Choose a mesh to place the pictures on")
NO_VIEW = n_("Open a 3D view to place the pictures")
TOO_MANY = n_("Place All takes up to {limit} pictures at once: remove some, or place them one at a time")
TOO_BIG = n_("That is more decals than one placement makes on this mesh: place fewer pictures at once")
PARTLY = n_("Placed {placed} of {total} pictures: the others found no surface there")
NONE_YET = n_("Add pictures first: Your Pictures is empty")
LEAF_NAMES = n_("files holds file names inside directory, not paths")
PLACED, PARTLY_PLACED, REFUSED = "placed", "partly", "refused"   # i18n: result kinds, never shown
UNDO_SETTINGS = "Decal Picture Settings"   # i18n: undo history entry, named in English
UNDO_PLACE = "Place Decals"   # i18n: undo history entry, named in English
UNDO_REMOVE = "Remove Decal Picture"   # i18n: undo history entry, named in English


class ANGELO_OT_decal_add_images(Operator):
    bl_idname = "angelo.decal_add_images"
    bl_label = "Add Pictures as Decals"
    bl_description = ("Add one or many PNG, JPEG or OpenEXR pictures of your own to Decals, to place on any surface "
                      "like the library's")
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'SKIP_SAVE'})
    filter_glob: StringProperty(default=";".join("*" + ext for ext in decal_sources.EXTENSIONS),
                                options={'HIDDEN', 'SKIP_SAVE'})
    use: EnumProperty(name="Use", items=decal_props.USE_CHOICES, default='AUTO')
    mask: EnumProperty(name="Mask", items=decal_props.MASKS, default='AUTO')
    open_card: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})   # Opened from the card: show the pictures there after.

    def _paths(self):
        names = [item.name for item in self.files if item.name]
        if any(os.path.basename(name) != name for name in names):
            raise decal_spec.Refused(iface_(LEAF_NAMES))
        return [os.path.join(self.directory, name) for name in names] or ([self.filepath] if self.filepath else [])

    def invoke(self, context, event):
        if not self.files and not self.filepath:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        try:
            paths = self._paths()
            if not paths:
                raise decal_spec.Refused(iface_(NAME_FILES))
            if self.use != 'AUTO':   # Checked before anything is read.
                wrong = decal_sources.check_choice(self.use, self.mask)
                if wrong:
                    raise decal_spec.Refused(wrong)
            with decal_images.transaction():
                images = decal_images.load(paths)
                for image in images:
                    if self.use != 'AUTO' or self.mask != 'AUTO':
                        decal_images.choose(image, self.use, self.mask)
        except decal_spec.Refused as error:
            self.report({"ERROR"}, decal_spec.shown_text(error))
            return {"CANCELLED"}
        names = ", ".join(image.name for image in images)
        self.report({"INFO"}, plural_(len(images), "{count} picture added to Decals: {names}",
                                      "{count} pictures added to Decals: {names}", names=names))
        if self.open_card and images:
            open_card(context.window, decal_images.own_item(images[0]).id)
        return {"FINISHED"}


def _view(window):
    """The window's largest 3D view and its main region, or (None, None)."""
    from . import live_windows
    areas = [a for a in live_windows.areas(window) if a.type == 'VIEW_3D'] if window is not None else []
    area = max(areas, key=lambda a: a.width * a.height, default=None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area is not None else None
    return area, region


def open_card(window, item_id=""):
    """The Decals card on its Your Pictures group, ``item_id`` chosen, in ``window`` once the file browser has
    closed (by its pointer: gone, nothing opens)."""
    from . import edit_tool_hold, live_windows
    pointer = window.session_uid if window is not None else 0

    @edit_tool_hold.guarded
    def show(target):
        area, region = _view(target)
        if area is not None:
            with bpy.context.temp_override(window=target, area=area, region=region):
                bpy.ops.angelo.decals('INVOKE_DEFAULT', start=item_id)
        return None
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(pointer), show),
                            first_interval=0.05)


def place(window, host, parameters, area=None, region=None, facing=None, layer=None):
    """Every decal ``parameters`` describe on ``host``, by ``angelo.decal_place``'s own route (``decal_tool.run``:
    its checks, its refusal that leaves nothing, nothing placed refused), selected, shown as they render in
    ``window``'s 3D view, one Undo step. Returns ``(PLACED | PARTLY_PLACED | REFUSED, text for the person or "")``:
    why nothing was placed, or how many were when some found no surface. ``layer``: the view layer it selects in (a
    card's launch layer, ``card_scene.layer_of``), else ``window``'s."""
    from . import decal_ops, decal_tool
    from .refusal_codes import RefusalError
    if area is None:
        area, region = _view(window)
    where = {"window": window, "area": area, "region": region} if area is not None else {}   # Background: no view.
    # Its window outside, the scene and view layer it places in inside: a card's launch layer, else the window's
    # (W-20 r2 MUST-2: never the window's own layer when the card was launched in another).
    if layer is None:
        layer = window.view_layer if window is not None else bpy.context.view_layer
    scene = layer.id_data
    with bpy.context.temp_override(**where), bpy.context.temp_override(
            scene=scene, view_layer=layer, active_object=host, object=host, selected_objects=[host]):
        try:
            decals, _checks, missed = decal_tool.run(host, dict(decal_ops.PARAMETERS_DEFAULTS, **parameters), facing)
        except decal_spec.Refused as error:
            return REFUSED, decal_spec.shown_text(error)
        except RefusalError:   # Over the copies one placement makes (decal_ops.BOUND).
            return REFUSED, iface_(TOO_BIG)
        for obj in layer.objects.selected:
            obj.select_set(False, view_layer=layer)
        for obj in decals:
            if live_target.holds(layer.objects, obj):
                obj.select_set(True, view_layer=layer)
        if live_target.holds(layer.objects, decals[-1]):
            layer.objects.active = decals[-1]
        if area is not None:
            decal_tool.show_as_rendered(area.spaces.active)
        bpy.ops.ed.undo_push(message=UNDO_PLACE)   # One step for the placement.
    if missed:
        return PARTLY_PLACED, iface_(PARTLY, placed=len(decals), total=len(decals) + len(missed))
    return PLACED, ""


def _facing(point, region):
    """From ``point`` toward the eye of the 3D view region the drop landed in (that region's own view: in Quad View,
    the quadrant that received it), or None without one."""
    view = getattr(region, "data", None) if region is not None else None
    if view is None or not hasattr(view, "view_rotation"):
        return None
    from mathutils import Vector
    if view.is_perspective:
        return tuple(view.view_matrix.inverted().translation - Vector(point))
    return tuple(view.view_rotation @ Vector((0.0, 0.0, 1.0)))


def place_dropped(window, paths, host, point, area=None, region=None, ready=None, layer=None):
    """Pictures dropped on ``host`` at ``point`` in that view: added, then placed there as one set (one picture: one
    decal), rows as near square as the count allows. ``ready()`` runs once the pictures are read, right before they
    are placed (a drop leaves Edit Mode only then), and returns what puts that back (or None). Returns (status, text)
    as ``place`` does; a refusal of either step raises ``ValueError`` with the person's text and leaves the file as it
    was: the pictures go too, and the mode ``ready`` changed is put back."""
    if len(paths) > decal_spec.MAX_IMAGES:   # Counted before anything is read.
        raise ValueError(Text(iface_(TOO_MANY, limit=decal_spec.MAX_IMAGES)))
    restore = None
    try:
        with decal_images.transaction():
            images = decal_images.load(paths)
            if ready is not None:
                restore = ready()
            from . import decal_card
            sess_proj = decal_card.SESSION.get("projection", "PLANAR")
            drop_params = {"images": [image.name for image in images], "use_at": True,
                           "at": list(point), "rows": decal_sources.auto_rows(len(images))}
            if sess_proj == "CONFORM":
                drop_params["projection"] = "CONFORM"
                drop_params["angle"] = float(decal_card.SESSION.get("angle", 175.0))
                drop_params["crease"] = float(decal_card.SESSION.get("crease", 75.0))
                drop_params["fade"] = min(float(decal_card.SESSION.get("fade", 0.0)), drop_params["angle"])
            status, text = place(window, host, drop_params, area, region, _facing(point, region), layer)
            if status == REFUSED:
                raise ValueError(Text(text))
    except Exception as error:   # Any failure after the mode changed (a refusal, Blender's own): mode put back.
        if restore is not None:
            restore()
        if isinstance(error, decal_spec.Refused):   # Its sentence as the person reads it (a file name may lead).
            raise ValueError(Text(decal_spec.shown_text(error))) from error
        raise
    return status, text


class Pictures:
    """The Decals card's view of the person's pictures (``decal_card.DecalCard(pictures=...)``)."""

    def __init__(self, window=None, scope=None):
        self.window = window.session_uid if window is not None else 0   # For live_windows.deferred.
        self._held = live_target.window_ref(window) if window is not None else None   # By identity (live_target).
        self.scope = scope   # The card's launch (card_scene.resolve): Place All selects in its view layer.

    def _window(self):
        return self._held() if self._held is not None else bpy.context.window

    def listed(self):
        """[(item, chosen mask)] of every listed picture; one whose pixels can't be read now comes as a ``missing``
        item (shown, removable, never placed)."""
        found = []
        for image in decal_images.own_images():
            marks = image[decal_images.SOURCE]
            try:
                found.append((decal_images.own_item(image), decal_images.chosen(image)[1]))
            except decal_spec.Refused:
                found.append((decal_spec.Item("image:" + marks["id"], "IMAGE", image.name, (), image=image.name,
                                              use=marks.get("use", "COLOR"), mask="NONE", image_key=marks["id"],
                                              missing=True), marks.get("chosen_mask", "AUTO")))
        return found

    def choose(self, item_id, use, mask):
        image = decal_images.by_key(item_id[len("image:"):])
        if image is not None:
            decal_images.choose(image, use, mask)
            bpy.ops.ed.undo_push(message=UNDO_SETTINGS)
        return self.listed()

    def remove(self, item_id):
        """Take a picture out of Your Pictures, readable or not (its decals keep drawing it; the file keeps it while
        they do)."""
        image = decal_images.by_key(item_id[len("image:"):])
        if image is not None:
            decal_images.listed(image, keep=False)
            bpy.ops.ed.undo_push(message=UNDO_REMOVE)
        return self.listed()

    @staticmethod
    def painter(item):
        try:
            return decal_preview.painter(item)
        except (RuntimeError, ValueError, KeyError, decal_spec.Refused):   # No GPU in a background run.
            return None

    def add(self):
        from . import edit_tool_hold, live_windows

        @edit_tool_hold.guarded
        def pick(target):
            area, region = _view(target)
            if target is not None:
                with bpy.context.temp_override(window=target, area=area, region=region):
                    bpy.ops.angelo.decal_add_images('INVOKE_DEFAULT', open_card=True)
            return None
        bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(self.window), pick),
                                first_interval=0.0)

    def place_all(self, host, projection="PLANAR", angle=None, crease=None, fade=None):
        """``host``: the mesh (the card holds it by identity), or a name read now (a stand-in)."""
        host = bpy.data.objects.get(host) if isinstance(host, str) else host
        if host is None or host.type != 'MESH':
            return REFUSED, iface_(CHOOSE_MESH)
        # Saved membership, read only (nothing is marked before the placement's own transaction); missing pictures
        # too: the placement names them.
        names = [image.name for image in decal_images.own_images()]
        if not names:
            return REFUSED, iface_(NONE_YET)
        if len(names) > decal_spec.MAX_IMAGES:
            return REFUSED, iface_(TOO_MANY, limit=decal_spec.MAX_IMAGES)
        # The window the click came from while it shows the host's scene (Place All is a scene action), else the
        # one the card was opened from.
        here = bpy.context.window
        window = here if here is not None and live_target.holds(here.scene.objects, host) else self._window()
        area, _region = _view(window)
        if area is None:
            return REFUSED, iface_(NO_VIEW)
        # Placed, selected and made active in one layer: the launch's (never the window's other one), else the window's.
        layer = self.scope.layer_ref() if self.scope is not None else window.view_layer   # Never another (W-20).
        if layer is None:
            from . import launch_view
            return REFUSED, iface_(launch_view.LAYER_GONE)
        if layer.id_data != window.scene or not live_target.holds(layer.objects, host):
            return REFUSED, iface_(CHOOSE_MESH)
        from mathutils import Vector
        towards = area.spaces.active.region_3d.view_rotation @ Vector((0.0, 0.0, 1.0))   # Seen from the view.
        params = {"images": names, "towards": list(towards), "rows": decal_sources.auto_rows(len(names))}
        if projection in ("PLANAR", "CONFORM"):
            params["projection"] = projection
            if angle is not None:
                params["angle"] = float(angle)
            if crease is not None:
                params["crease"] = float(crease)
            if fade is not None:
                params["fade"] = float(fade)
        return place(window, host, params, layer=layer)


CLASSES = (ANGELO_OT_decal_add_images,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
